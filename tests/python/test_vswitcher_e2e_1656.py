"""issue 1656: the release test with vswitcher cutting -- its judge, and that it puts everything back on every exit.

The real script beside small stand-ins for the shared libraries, the two boxes and the tools it calls; each of them
writes its call into one log, so the order and the way back can be read.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import vswitcher_e2e_judge as judge  # noqa: E402

CAMS = ["cam2", "cam3"]
ARGS = ["2", "300"] + CAMS   # two phones, 300 seconds


def evidence(d, **change):
    cam = {"received": 10, "damaged": 0, "lost": 0, "repeated": 0, "dropped": 0, "offClock": 0, "tooLate": 0}
    sound = {"packets": 10, "lost": 0, "gaps": 0, "underruns": 0}
    files = {"cameras-0": [dict(cam, camera=c) for c in CAMS], "sound-0": sound,
             "cameras-1": [dict(cam, camera=c, received=99) for c in CAMS], "sound-1": dict(sound, packets=99),
             "verdict": {"overall_pass": True, "program_audio_tones": {"pass": True}, "dante_loss": {"pass": True}}}
    files.update(change)
    load = files.pop("load", "phone=1 pictures=11000 skipped=0 reconnects=0\nphone=2 pictures=11000 skipped=1 reconnects=0\n")
    (d / "e2e-load.txt").write_text("cam3 monitor: 30.0 fps\nstream box x:\n" + load)
    for name, doc in files.items():
        if doc is not None:
            (d / (name + ".json")).write_text(json.dumps(doc))
    return d


def test_a_whole_run_passes(tmp_path):
    assert judge.main([str(evidence(tmp_path))] + ARGS) == 0
    doc = json.loads((tmp_path / "verdict.json").read_text())
    assert doc["overall_pass"] is True and doc["vswitcher"] == {"pass": True, "reasons": []}


@pytest.mark.parametrize("change, why", [
    ({"verdict": None}, "no verdict"),
    ({"verdict": {"overall_pass": False, "program_audio_tones": {"pass": True}, "dante_loss": {"pass": True}}}, "recordings"),
    ({"verdict": {"overall_pass": True, "dante_loss": {"pass": True}}}, "tones"),
    ({"verdict": {"overall_pass": True, "program_audio_tones": {"pass": True}, "dante_loss": {"pass": False, "verdict": "FAIL"}}}, "mbc and FOH: FAIL"),
    ({"cameras-1": None}, "cam2: its counts"),
    ({"sound-1": {"packets": 99, "lost": 0, "gaps": 2, "underruns": 0}}, "sound: gaps +2"),
    ({"sound-1": {"packets": 10, "lost": 0, "gaps": 0, "underruns": 0}}, "sound: packets did not grow"),
    ({"load": "phone=1 pictures=11000 reconnects=0\n"}, "1 of 2 phones"),
    ({"load": "phone=1 pictures=11000 reconnects=0\nphone=2 pictures=7000 reconnects=0\n"}, "phone 2: 7000 pictures"),
    ({"load": "phone=1 pictures=11000 reconnects=3\nphone=2 pictures=11000 reconnects=0\n"}, "phone 1: 11000 pictures in at least 300 s, 3 reconnects"),
    ({"load": "phone=1 reconnects=0\nphone=2 pictures=11000 reconnects=0\n"}, "phone 1: its counts"),
])
def test_every_fault_and_every_missing_part_fails(tmp_path, capsys, change, why):
    assert judge.main([str(evidence(tmp_path, **change))] + ARGS) == 1
    assert why in capsys.readouterr().out
    assert json.loads((tmp_path / "verdict.json").read_text())["overall_pass"] is False


@pytest.mark.parametrize("fault", judge.CAMERA_FAULTS)
def test_a_lost_picture_of_one_camera_fails(tmp_path, capsys, fault):
    evidence(tmp_path)
    cams = json.loads((tmp_path / "cameras-1.json").read_text())
    cams[1][fault] = 1
    (tmp_path / "cameras-1.json").write_text(json.dumps(cams))
    assert judge.main([str(tmp_path)] + ARGS) == 1 and "cam3: %s +1" % fault in capsys.readouterr().out


LIBS = {
    "camera-set": 'CAMERA_ACTIVE_SET="cam2 cam3"\ncamera_resolve() { CAMERA_IP=cam2.test; }\ncamera_active_sweep_pairs() { echo "Cam 2:CAM2 Cam 3:CAM3"; }',
    "lib/obs-fleet": "obs_fleet_host() { echo $1.test; }", "lib/strih-platform": "", "lib/cambox-offline-ack": "",
    "lib/stream-lx-verdict": "stream_lx_push_file() { log push $5; }",
    "lib/rig-lease": 'rig_lease_acquire() { log lease; [ "${FAIL:-}" != lease ]; }\nrig_lease_release() { log lease-back; }',
    "lib/av-soak": """av_soak_painter_probe_cmd() { echo probe; }
av_soak_kv() { echo 7; }
av_soak_painter_ok() { [ "${FAIL:-}" != painter ]; }
av_soak_marker_snapshot_cmd() { echo markers; }
av_soak_marker_rows() { echo 9; }
av_soak_strih_extract_argv() { local -n v="$1"; v=(log decode "$6"); }
av_soak_stream_lx_extract_argv() { local -n v="$1"; v=(log decode "$6"); }
av_soak_merge_argv() { local -n v="$1"; log "merge away=$9 av=${13}"; v=(cp "$EVIDENCE/verdict.json" "${12}"); }""",
    "lib/stray-session-check": "", "lib/stream-box": "",
    # issue 1676: the pinned programs come on the cameras and are read back before anything is measured
    "lib/camera-box-parity-align": 'cambox_parity_align_before_gate() { log "align cameras $1"; }\ncambox_align_candidate_version() { echo 2.1.0; }',
    "lib/frame-probe-parity-align": 'frame_probe_parity_align_before_gate() { log "align painter $1"; }',
    "lib/relay-parity-align": 'relay_parity_align_before_gate() { log "align relay $1"; }',
    "lib/rig-pin-conformance": 'rig_pin_conformance_gate() { log pins; [ "${FAIL:-}" != pins ]; }',
    "lib/program-audio-continuity": 'program_audio_session_gate() { log session; [ "${FAIL:-}" != session ]; }',
    "lib/youtube-leg": """youtube_leg_enabled() { [ "${E2E_EXECUTE_VERDICT:-0}" = 1 ]; }
youtube_leg_start() { ! youtube_leg_enabled || log youtube on; }
youtube_leg_stop() { ! youtube_leg_enabled || log youtube off "$6"; }
youtube_leg_cleanup_stop() { log youtube cleanup; }
youtube_leg_late_purge() { :; }
youtube_leg_handover() { log youtube handover; }
youtube_leg_gate() { log youtube gate; python3 -c 'import json,os,sys; p=sys.argv[1]; d=json.load(open(p)); d["youtube_leg"]={"pass": os.environ.get("FAIL") != "youtube", "verdict": "X"}; json.dump(d,open(p,"w"))' "$6"; }""",
    "lib/rig-test-feed": "rig_test_feed_av_expected_ms() { echo -46; }",
    "lib/program-audio-tones": 'program_audio_tones_on() { log tones on; }\nprogram_audio_tones_off() { log tones off; }\n'
                               'dante_loss_mark() { log dante $3; }\nprogram_audio_tones_gate() { log gate; }',
    "lib/e2e-production-load": 'e2e_production_load_start() { log load on phones=$E2E_LOAD_PHONES by $("$E2E_LOAD_PHONE_BIN"); cp "$EVIDENCE/e2e-load.txt" "$1/"; [ "${FAIL:-}" != load ]; }\n'
                               'e2e_production_load_stop() { log load off; }',
}
SSH = r'''#!/bin/bash
c="${@: -1}"
case "$c" in
  *is-enabled*) echo "${CHOSEN:-disabled}" ;;
  *strih-cutter*) echo "strih-cutter ${c##* }" >> "$LOG"; [ "${FAIL:-}" != "${c##* }" ] ;;
  *POST*) p="${c##*/v1/}"; echo "post ${p#cg/} $(sed -E "s/.*-d '([^']*)'.*/\1/" <<<"$c")" >> "$LOG"
          case "${FAIL:-}" in cut) [[ "$c" != *cam3* ]] ;; esac ;;
  */api/v1/state) echo "{\"recording\":{\"file\":\"a.mkv\"}${CG-,\"cg\":{\"presenter\":{\"state\":\"off\"\},\"sp-program\":{\"state\":\"off\"\}\}}}" ;;
  */api/v1/cameras | */api/v1/sound) n="${c##*/}"; k="$(cat "$EVIDENCE/$n.n" 2>/dev/null || echo 0)"
          echo 1 > "$EVIDENCE/$n.n"; cat "$EVIDENCE/$n-$k.json" ;;
esac
'''


@pytest.fixture
def run(tmp_path):
    here, tools, ev = tmp_path / "scripts", tmp_path / "bin", tmp_path / "evidence"
    for d in (here / "lib", tools, ev, tmp_path / "probe"):
        d.mkdir(parents=True)
    for name, body in LIBS.items():
        (here / (name + ".sh")).write_text('log() { echo "$*" >> "$LOG"; }\n' + body + "\n")
    shutil.copy(SCRIPTS / "vswitcher-e2e.sh", here)
    shutil.copy(SCRIPTS / "vswitcher_e2e_judge.py", here)
    (here / "obs_phase2.py").write_text("import os,sys\na=' '.join(sys.argv[1:])\nopen(os.environ['LOG'],'a').write('obs '+a+'\\n')\nprint('/rec/b.mp4')\n")
    (here / "obs_burn_filter.py").write_text("import os,sys\nopen(os.environ['LOG'],'a').write('burn '+sys.argv[1]+'\\n')\nprint('burn_on=False')\n")
    (here / "switch_schedule.py").write_text("print('{}')\n")
    (here / "camera-box-version-gate.sh").write_text('#!/bin/bash\necho "versions $*" >> "$LOG"\n[ "${FAIL:-}" != versions ]\n')
    (here / "camera-box-version-gate.sh").chmod(0o755)
    # the release of the intercom: its archive and the pin that proves it
    rel = tmp_path / "release"
    rel.mkdir()
    (rel / "intercom-phone").write_text("#!/bin/bash\necho the-phone\n")
    (rel / "intercom-phone").chmod(0o755)
    subprocess.run(["tar", "-czf", "p.tar.gz", "intercom-phone"], cwd=rel, check=True)
    sha = hashlib.sha256((rel / "p.tar.gz").read_bytes()).hexdigest()
    (here / "intercom-vswitcher-release.pin").write_text("INTERCOM_RELEASE_TAG=v9\nINTERCOM_PHONE_SHA256=%s\n" % sha)
    gh = '#!/bin/bash\n[ "$3" = v9 ] || exit 1\nwhile [ "$1" != -D ]; do [ "$1" != -p ] || n="$2"; shift; done\ncp "%s/p.tar.gz" "$2/$n"\n' % rel
    for name, body in {"gh": gh, "sshpass": '#!/bin/bash\nshift 2; exec "%s/ssh" "$@"\n' % tools, "ssh": SSH, "sleep": "#!/bin/bash\n"}.items():
        (tools / name).write_text(body)
        (tools / name).chmod(0o755)
    (tmp_path / "probe/recording-verdict").write_text("#!/bin/bash\n")
    (tmp_path / "probe/recording-verdict").chmod(0o755)
    evidence(ev)

    def go(**env):
        r = subprocess.run(["bash", str(here / "vswitcher-e2e.sh")], capture_output=True, text=True, timeout=60, env=dict(
            os.environ, PATH="%s:%s" % (tools, os.environ["PATH"]), LOG=str(tmp_path / "log"), EVIDENCE=str(ev), SEG="75", PHONES="2",
            OUTDIR=str(tmp_path / "out"), PROBE_BIN_DIR=str(tmp_path / "probe"), CAM_PW="x", STRIH_USER="u", STRIH_PW="x",
            STREAM_USER="u", STREAM_PW="x", **env))
        log = tmp_path / "log"
        return r, log.read_text().splitlines() if log.exists() else []
    return go


def test_a_full_run_measures_puts_back_and_passes(run):
    r, log = run()
    assert r.returncode == 0, r.stdout + r.stderr
    order = ["lease", "strih-cutter vswitcher", "load on phones=2 by the-phone", "tones on", "dante before",
             "obs record --host stream-snv.test --action start", 'post recording {"active":true}',
             'post program {"source":"cam3","kind":"cut"}', "obs record --host stream-snv.test --action stop",
             'post recording {"active":false}', "tones off", "dante after", "load off", "burn remove",
             'post measurement-code {"active":false}', "strih-cutter obs", "lease-back", "decode /srv/_REC/a.mkv", "gate"]
    at = [log.index(x) for x in order]
    assert at == sorted(at), log
    assert "merge away=cam1 cam4 cam5 cam6 cam7 av=-46" in log and "decode /rec/b.mp4" in log


def test_a_strih_where_vswitcher_already_cuts_stays_on_it(run):
    r, log = run(CHOSEN="enabled")
    assert r.returncode == 0 and not [x for x in log if x.startswith("strih-cutter")]


SLIDE = ',"cg":{"presenter":{"state":"on"},"sp-program":{"state":"off"}}'


def test_a_graphic_over_the_program_is_off_while_it_records_and_back_after(run):
    """issue 1599: presenter's welcome slide lay over the codes for a whole release test (27.12.2026)."""
    r, log = run(CG=SLIDE)
    assert r.returncode == 0, r.stdout + r.stderr
    at = [log.index(x) for x in ('post presenter {"on":false}', 'post recording {"active":true}',
                                 'post recording {"active":false}', 'post presenter {"on":true}', "lease-back")]
    assert at == sorted(at), log
    assert not [x for x in log if x.startswith("post sp-program")], "a layer that was off is not touched"


def test_the_graphic_comes_back_after_a_failure(run):
    r, log = run(CG=SLIDE, FAIL="load")
    assert r.returncode != 0 and log.index('post presenter {"on":false}') < log.index('post presenter {"on":true}')


def test_no_graphic_nothing_to_put_back(run):
    r, log = run()
    assert r.returncode == 0 and not [x for x in log if x.startswith(("post presenter", "post sp-program"))]


def test_a_program_that_does_not_say_its_graphics_is_not_measured(run):
    r, log = run(CG="")
    assert r.returncode != 0 and 'post recording {"active":true}' not in log and "lease-back" in log


def test_another_phone_program_than_the_pinned_one_touches_nothing(run, tmp_path):
    pin = tmp_path / "scripts/intercom-vswitcher-release.pin"
    pin.write_text("INTERCOM_RELEASE_TAG=v9\nINTERCOM_PHONE_SHA256=%s\n" % ("0" * 64))
    r, log = run()
    assert r.returncode == 1 and "is not the pinned one" in r.stderr and log == []


def test_a_refused_lease_touches_nothing(run):
    r, log = run(FAIL="lease")
    assert r.returncode == 1 and log == ["lease"]


@pytest.mark.parametrize("fail, back", [
    ("painter", ["lease-back"]),
    ("vswitcher", ["strih-cutter obs", "lease-back"]),
    ("load", ["load off", "burn remove", "strih-cutter obs", "lease-back"]),
    ("cut", ["obs record --host stream-snv.test --action stop", 'post recording {"active":false}', "tones off",
             "load off", "burn remove", 'post measurement-code {"active":false}', "strih-cutter obs", "lease-back"]),
])
def test_a_step_that_fails_puts_everything_back(run, fail, back):
    r, log = run(FAIL=fail)
    assert r.returncode == 1
    at = [len(log) - 1 - log[::-1].index(x) for x in back]
    assert at == sorted(at) and log[-1] == "lease-back" and "gate" not in log


def test_obs_that_does_not_come_back_fails_the_run_loudly(run):
    r, log = run(FAIL="obs")
    assert r.returncode == 1 and "OBS IS NOT BACK" in r.stdout and log[-1] == "lease-back"


def test_the_whole_release_test_goes_to_youtube_and_names_its_verdict(run, tmp_path):
    r, log = run(E2E_EXECUTE_VERDICT="1", RUN_ID="77")
    assert r.returncode == 0, r.stdout + r.stderr
    order = ["youtube on", "load on phones=2 by the-phone", "obs record --host stream-snv.test --action start", "obs record --host stream-snv.test --action stop",
             "youtube off /rec/b.mp4", "lease-back", "gate", "youtube handover", "youtube gate"]
    at = [log.index(x) for x in order]
    assert at == sorted(at), log
    assert json.loads((tmp_path / "out/verdict-77.json").read_text())["overall_pass"] is True


def test_the_whole_release_test_measures_the_pinned_programs(run):
    """25.12.2026: the run of 2.1.2 measured vcapture 2.0.4 on the cameras while the pin said 2.1.0."""
    r, log = run(E2E_EXECUTE_VERDICT="1")
    nodes = "cam2=root@cam2.test cam3=root@cam2.test"
    order = ["align cameras " + nodes, "versions --linux %s --other-venues --candidate-pin 2.1.0" % nodes,
             "align painter cam2=root@cam2.test", "align relay " + nodes, "pins", "session", "strih-cutter vswitcher"]
    assert r.returncode == 0, r.stdout + r.stderr
    at = [log.index(x) for x in order]
    assert at == sorted(at), log


@pytest.mark.parametrize("fail", ["versions", "pins", "session"])
def test_a_rig_off_its_pins_is_not_measured(run, fail):
    r, log = run(E2E_EXECUTE_VERDICT="1", FAIL=fail)
    assert r.returncode == 1 and "strih-cutter vswitcher" not in log and "tones on" not in log
    assert "lease-back" in log


def test_a_run_without_its_verdict_leaves_the_programs_of_the_cameras_alone(run):
    r, log = run()
    assert r.returncode == 0 and not [x for x in log if x.startswith(("align", "versions", "pins"))]


def test_a_red_youtube_fails_the_run(run):
    r, _ = run(E2E_EXECUTE_VERDICT="1", FAIL="youtube")
    assert r.returncode == 1 and "FAIL the video on YouTube: X" in r.stdout


def test_a_run_without_its_verdict_never_asks_youtube(run):
    _, log = run()
    assert not [x for x in log if x in ("youtube on", "youtube gate", "youtube handover")]


@pytest.mark.parametrize("ci", ["", "9"])
def test_a_lease_that_the_caller_holds_is_used_and_only_the_ci_gives_it_back(run, tmp_path, ci):
    (tmp_path / "scripts/rig-lease-release.sh").write_text('echo ci-lease-back >> "$LOG"\n')
    r, log = run(VSWITCHER_E2E_LEASE="9", GITHUB_RUN_ID=ci)
    assert r.returncode == 0 and "lease" not in log and "lease-back" not in log
    assert log.count("ci-lease-back") == (1 if ci else 0)


def take_over(tmp_path, chosen, **env):
    """recording-e2e.sh's own line, with a strih that answers CHOSEN."""
    tools, here = tmp_path / "bin", tmp_path / "here"
    tools.mkdir(), here.mkdir()
    (tools / "sshpass").write_text("#!/bin/bash\n%s\n" % (chosen and "echo " + chosen or "exit 255"))
    (tools / "sshpass").chmod(0o755)
    (here / "vswitcher-e2e.sh").write_text('echo "vswitcher test run=$RUN_ID lease=$VSWITCHER_E2E_LEASE tools=$PROBE_BIN_DIR"\n')
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "%s/lib/vswitcher-chosen.sh"; capture_release_fetch() { echo "fetch $3"; }\n'
                           'RUN_ID=5; vswitcher_e2e_take_over "%s" strih u p; echo "OBS test"' % (SCRIPTS, here)],
                          capture_output=True, text=True, env=dict({k: v for k, v in os.environ.items() if not k.startswith(("RIG_LEASE", "GITHUB_"))},
                                                                   PATH="%s:%s" % (tools, os.environ["PATH"]), GITHUB_RUN_ID="9", **env))


def test_the_release_test_goes_on_as_vswitchers_where_vswitcher_is_chosen(tmp_path):
    r = take_over(tmp_path, "enabled", E2E_EXECUTE_VERDICT="1")
    assert r.returncode == 0 and "fetch target/release" in r.stdout and "OBS test" not in r.stdout
    assert "vswitcher test run=5 lease=9 tools=target/release" in r.stdout


@pytest.mark.parametrize("chosen, verdict", [("disabled", "1"), ("", "1"), ("enabled", "0")])
def test_every_other_run_stays_the_obs_one(tmp_path, chosen, verdict):
    r = take_over(tmp_path, chosen, E2E_EXECUTE_VERDICT=verdict)
    assert r.returncode == 0 and r.stdout == "OBS test\n"


def test_recording_e2e_asks_before_it_touches_the_rig():
    s = (SCRIPTS / "recording-e2e.sh").read_text()
    assert s.index('\n. "$HERE/lib/vswitcher-chosen.sh"; vswitcher_e2e_take_over') < s.index("\ntrap cleanup EXIT")


def test_it_holds_the_rig_under_the_name_of_the_project():
    """issue 1599: the gateway refuses mediabox's calls to a box whose holder has another name (remoteos-mcp#206)."""
    s = (REPO / "scripts" / "vswitcher-e2e.sh").read_text()
    assert "\nLEASE_REPO=mediabox" in s
    assert 'rig_lease_acquire "$LEASE_REPO" "$RID"' in s and 'export RIG_LEASE_REPO="$LEASE_REPO"' in s
    assert "rig_lease_acquire camera-box" not in s and "RIG_LEASE_REPO=camera-box" not in s
