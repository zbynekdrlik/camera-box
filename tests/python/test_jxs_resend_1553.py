"""issue 1553 (finding 7521634550; owner rule 30.11.2026; ROZHODNUTE 7522032124, 8.12.2026: the reserve uses
the A/V-alignment slack) -- the strih -> stream JPEG XS program link's resend reserve, DERIVED from the stream
box's program pin: R = pin - one frame - decode + margin (stream-snv 893 -> 800 ms), the same R on both
ends, switched by the ONE box fact STRIH_JXS_PROGRAM_RESEND: on | off on the stream box (the receiver), `none`
on the strih (it follows its venue stream box's switch the way it reads its pin, so the ends never disagree).

obs v0.4.70 (obs#120, vstack v0.1.25) carries both halves: the strih output's jxs-output.json keys
`resend_hold_ms` / `resend_cap` and the stream source's `jxs_hold_ms`. camera-box never wrote them, so the
live stream-snv window line read `hold_ms=0 ... requests_sent=0`. These tests pin the facts, the
provisioning (setup-strih step 6 + the launch seed manifest) and the two verify-strih rows. Every bash call
runs under the callers' `set -euo pipefail`; values are passed as ARGUMENTS.
"""
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BASELINE = SCRIPTS / "lib" / "obs-box-baseline.sh"
FACTS_DIR = SCRIPTS / "strih-boxes"
VERIFY_LIB = SCRIPTS / "lib" / "strih-jxs-verify.sh"
LIVE_OUTPUT = (f'{{"enabled": true, "jxs_target": "{STREAM_SNV}:7100", "jxs_stream_id": 100, "jxs_bpp_min": 0, '
               '"jxs_bpp_max": 0, "jxs_cores": "", "jxs_pace_mbps": 0}\n')
STRIHS, STREAMS = ("strih-snv", "strih-pp"), ("stream-snv", "stream-pp")
RESEND_KEY = "STRIH_JXS_PROGRAM_RESEND"
RETIRED = ("STRIH_JXS_OUTPUT_RESEND_HOLD_MS", "STRIH_JXS_OUTPUT_RESEND_CAP", "STRIH_JXS_PROGRAM_HOLD_MS")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


oji = _load("obs_jxs_inputs_1553", SCRIPTS / "obs_jxs_inputs.py")


def _bash(body, *args, env=None, baseline=False, lib=PROVISION):
    pre = "set -euo pipefail\n" + f'. "{lib}"\n'
    if baseline:
        pre += f'fail() {{ echo "FAIL: $*" >&2; exit 1; }}\n. "{BASELINE}"\n'
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", pre + body, "harness", *map(str, args)], capture_output=True,
                          text=True, cwd=str(REPO), env=e, timeout=120)


def _fact(box, key):
    for line in (FACTS_DIR / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(f"{box}: {key}")


# --- the facts: ONE on/off switch, the hold DERIVED from the program pin -----------------------------

def test_every_stream_box_switches_the_program_resend_on_and_no_strih_carries_a_switch():
    for box in STREAMS:
        assert _fact(box, RESEND_KEY) == "on", box
    for box in STRIHS:
        assert _fact(box, RESEND_KEY) == "none", box


def test_the_retired_raw_ms_facts_are_gone():
    r = _bash("strih_box_fact_keys")
    keys = r.stdout.split()
    assert RESEND_KEY in keys
    for key in RETIRED:
        assert key not in keys, key
    for f in FACTS_DIR.glob("*.env"):
        for key in RETIRED:
            assert key + "=" not in f.read_text(), (f.name, key)


def test_every_fact_file_still_loads():
    for box in STRIHS + STREAMS:
        r = _bash('strih_box_load "$1"\nstrih_box_fact "$2"', box, RESEND_KEY)
        want = "none" if box in STRIHS else "on"
        assert r.returncode == 0 and r.stdout.strip() == want, (box, r.stderr)


@pytest.mark.parametrize("value, role, ok", [
    ("on", "stream", True), ("off", "stream", True), ("none", "stream", False), ("", "stream", False),
    ("On", "stream", False), ("33", "stream", False), ("yes", "stream", False),
    ("none", "strih", True), ("on", "strih", False), ("off", "strih", False), ("", "strih", False)])
def test_the_resend_fact_validator_is_role_aware(value, role, ok):
    r = _bash('strih_box_jxs_resend_facts_ok "$1" "$2" "T: "', value, role)
    assert (r.returncode == 0) == ok, (value, role, r.stderr)
    if not ok:
        assert RESEND_KEY in r.stderr and r.stderr.startswith("T: "), r.stderr


@pytest.mark.parametrize("box, old, new", [("stream-snv", "on", "33"), ("strih-snv", "none", "on"),
                                           ("strih-snv", "none", "off")])
def test_a_fact_file_with_a_bad_resend_fact_refuses_to_load(tmp_path, box, old, new):
    env = _boxes(tmp_path, [(box, f"{RESEND_KEY}={old}", f"{RESEND_KEY}={new}")])
    r = _bash('strih_box_load "$1"', box, env=env)
    assert r.returncode != 0 and RESEND_KEY in r.stderr, r.stderr


# R = pin - one frame (33.333 ms at 30 fps) - decode + margin (60 ms), rounded to the ms, inside 0..1000
# (obs clamps resend_hold_ms and jxs_hold_ms at 1000: cb_jxs_out_resend_hold_ms / cb_jxs_hold_ms).
@pytest.mark.parametrize("pin, hold", [("893", "800"), ("163", "70"), ("100", "7"), ("94", "1"), ("93", "0"), ("50", "0"),
                                       ("0", "0"), ("1093", "1000"), ("5000", "1000")])
def test_the_hold_is_derived_from_the_program_pin(pin, hold):
    r = _bash('strih_jxs_resend_hold_from_pin "$1"', pin)
    assert r.returncode == 0 and r.stdout.strip() == hold, (pin, r.stdout, r.stderr)


@pytest.mark.parametrize("pin", ["", "none", "-5", "8.5", "0893", "\u0663\u0663", "1e3", "12345678901234567"])
def test_an_unreadable_pin_derives_nothing(pin):
    r = _bash('strih_jxs_resend_hold_from_pin "$1"', pin, env={"LC_ALL": "C.UTF-8"})
    assert r.returncode != 0 and r.stdout == "", (pin, r.stdout)


def _hold(box, env=None):
    r = _bash('strih_box_load "$1"\nstrih_jxs_program_resend_hold', box, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_the_box_hold_follows_the_venue_stream_pin():
    assert _hold("stream-snv") == "800" and _hold("strih-snv") == "800"
    assert _hold("stream-pp") == "70" and _hold("strih-pp") == "70"


def _boxes(tmp_path, edits):
    for f in FACTS_DIR.glob("*.env"):
        t = f.read_text()
        for box, old, new in edits:
            if f.name == f"{box}.env":
                assert t.count(old) == 1, (box, old)
                t = t.replace(old, new)
        (tmp_path / f.name).write_text(t)
    return {"STRIH_BOXES_DIR": str(tmp_path)}


def test_the_strih_reads_the_hold_from_its_venue_stream_fact_file(tmp_path):
    env = _boxes(tmp_path, [("stream-snv", "STRIH_JXS_PROGRAM_PIN_MS=893", "STRIH_JXS_PROGRAM_PIN_MS=493")])
    assert _hold("strih-snv", env) == "400" and _hold("stream-snv", env) == "400"


@pytest.mark.parametrize("pin, ok", [("126", False), ("127", True), ("100", False), ("93", False)])
def test_a_reserve_under_one_frame_is_refused(tmp_path, pin, ok):
    """Owner 16.12.2026: stream-pp ran the resend ON with R = 7 ms, so 1567 of 1564 asked slices came too late and
    631 pictures stayed damaged in an hour. A resend that is on needs at least one program frame (33.3 -> 34 ms)."""
    env = _boxes(tmp_path, [("stream-pp", "STRIH_JXS_PROGRAM_PIN_MS=163", f"STRIH_JXS_PROGRAM_PIN_MS={pin}")])
    for box in ("stream-pp", "strih-pp"):
        r = _bash('strih_box_load "$1"\nstrih_jxs_program_resend_hold', box, env=env)
        assert (r.returncode == 0) is ok, (box, pin, r.stdout, r.stderr)
        if not ok:
            assert r.stdout == "" and "one program frame" in r.stderr, (box, r.stdout, r.stderr)


def test_the_program_cap_covers_a_burst_and_the_camera_cap_stays():
    """stream-pp, 16.12.2026 18:08-19:20: 679 of 743 damaged pictures were in windows where one frame missed more than
    64 datagrams (a 4 bpp frame has about 770). The camera link keeps vstack's 64."""
    r = _bash('printf "%s %s\\n" "$STRIH_JXS_PROGRAM_RESEND_CAP" "$STRIH_JXS_RESEND_CAP"')
    assert r.stdout.split() == ["512", "64"], r.stdout


def test_the_stream_switch_alone_turns_both_ends_off(tmp_path):
    # ONE switch on the receiver: the strih reads it from its venue's stream fact file (review finding 1:
    # a strih switch of its own could hold 800 against a stream at 0, or the reverse).
    env = _boxes(tmp_path, [("stream-snv", f"{RESEND_KEY}=on", f"{RESEND_KEY}=off")])
    assert _hold("strih-snv", env) == "0" and _hold("stream-snv", env) == "0"
    assert _hold("strih-pp", env) == "70" and _hold("stream-pp", env) == "70"


def test_no_program_link_manages_nothing(tmp_path):
    env = _boxes(tmp_path, [("stream-snv", "STRIH_JXS_PROGRAM_PORT=7100", "STRIH_JXS_PROGRAM_PORT=none"),
                            ("stream-snv", "STRIH_JXS_PROGRAM_PIN_MS=893", "STRIH_JXS_PROGRAM_PIN_MS=none")])
    assert _hold("strih-snv", env) == "none" and _hold("stream-snv", env) == "none"


# --- the seed manifest: jxs_hold_ms on the program input only ------------------------------------------

def _manifest(box):
    r = _bash('strih_box_load "$1"\nstrih_jxs_seed_manifest_json', box)
    assert r.returncode == 0, r.stderr
    return oji.parse_manifest(r.stdout)


def test_the_program_input_holds_the_derived_reserve_for_the_senders_resends():
    for box, hold in (("stream-snv", 800), ("stream-pp", 70)):
        (s,) = _manifest(box)
        assert s.name == "JXS PGM src" and s.settings["jxs_hold_ms"] == hold, (box, s.settings)


def test_the_camera_inputs_hold_the_camera_links_own_reserve():
    # issue 1553 (vstack#64, vstack v0.1.40): the cambox sender resends; the camera inputs hold the camera link's
    # reserve derived from the camera pin (tests/python/test_jxs_camera_resend_1553.py), never the program one
    specs = _manifest("strih-snv")
    assert specs and {s.settings["jxs_hold_ms"] for s in specs} == {27}


def test_the_seeder_declares_jxs_hold_ms_an_integer_setting():
    assert "jxs_hold_ms" in oji.INT_KEYS
    eff = {"jxs_port": 7100, "jxs_camera": 100, "jxs_max_bpp": 0, "genlock_latency_ms_src": 893,
           "genlock_fifo": True, "genlock_grid": False, "jxs_hold_ms": 0, "jxs_sender": "10.77.9.202"}
    want = dict(eff, jxs_hold_ms=800)
    assert oji.setting_diffs(eff, want) == [("jxs_hold_ms", 0, 800)]


# --- the sender's settings file ------------------------------------------------------------------------

def test_the_render_writes_the_resend_keys_and_keeps_the_operators(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text('{"jxs_pace_mbps": 900, "x": 1, "resend_hold_ms": 0}')
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100 "" "" 33 64', f).stdout)
    assert out["resend_hold_ms"] == 33 and out["resend_cap"] == 512
    assert out["jxs_pace_mbps"] == 900 and out["x"] == 1 and out["enabled"] is True


def test_the_render_without_resend_facts_leaves_the_file_as_before(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT)
    assert _bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100', f).stdout == LIVE_OUTPUT
    r = _bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100 "" "" none none', f)
    assert r.stdout == LIVE_OUTPUT, r.stderr


def test_disable_mode_does_not_write_the_resend_keys(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT)
    out = json.loads(_bash('strih_jxs_output_render "$1" none 0 disable "" 33 64', f).stdout)
    assert out["enabled"] is False and "resend_hold_ms" not in out and "resend_cap" not in out


def _seams(tmp_path):
    return {"STRIH_JXS_SEED_MANIFEST": str(tmp_path / "opt" / "jxs-seed.json"),
            "STRIH_JXS_SEEDER_BIN": str(tmp_path / "bin" / "obs_jxs_inputs.py"),
            "STRIH_JXS_OBS_MASK_FILE": str(tmp_path / "etc" / "strih-isolated-cpus.conf"),
            # issue 1553: the sender's RLIMIT_NICE grant (a temp limits.d, no user manager to raise)
            "STRIH_JXS_LIMITS_DIR": str(tmp_path / "limits.d"), "STRIH_JXS_USER_MANAGER_PID": "0",
            "STRIH_JXS_GRANT_OWNER": "%s:%s" % (subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
                                                subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip())}


def _provision(tmp_path, box):
    home = tmp_path / "home"
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    r = _bash('strih_box_load "$1"\nstrih_jxs_provision "$2/.config/obs-studio" "$3" "$2" "$4"',
              box, home, user, REPO, env=_seams(tmp_path), baseline=True)
    return r, home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"


def test_step6_on_strih_snv_turns_the_sender_reserve_on(tmp_path):
    r, out = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads(out.read_text())
    assert (d["resend_hold_ms"], d["resend_cap"]) == (800, 512), d
    assert d["jxs_target"] == f"{STREAM_SNV}:7100"
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0 and "written" not in r.stdout, r.stdout


def test_step6_turning_the_resend_off_writes_hold_0_and_drops_the_cap(tmp_path):
    # on -> off on a provisioned box (review finding 2): the cap the "on" run wrote must go, not stay behind.
    _, out = _provision(tmp_path, "strih-snv")
    assert json.loads(out.read_text())["resend_cap"] == 512
    env_dir = tmp_path / "boxes"
    env_dir.mkdir()
    env = _boxes(env_dir, [("stream-snv", f"{RESEND_KEY}=on", f"{RESEND_KEY}=off")])
    home = tmp_path / "home"
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    r = _bash('strih_box_load "$1"\nstrih_jxs_provision "$2/.config/obs-studio" "$3" "$2" "$4"',
              "strih-snv", home, user, REPO, env=dict(_seams(tmp_path), **env), baseline=True)
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads(out.read_text())
    assert d["resend_hold_ms"] == 0 and "resend_cap" not in d, d
    v = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load strih-snv\n_strih_jxs_resend_row "$1"', out, env=env)
    assert v.stdout.startswith("PASS (jxs-resend)") and "off" in v.stdout, v.stdout + v.stderr


def test_the_render_drop_sentinel_removes_a_key(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT.replace("}", ', "resend_hold_ms": 800, "resend_cap": 512}'))
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100 "" "" 0 drop', f).stdout)
    assert out["resend_hold_ms"] == 0 and "resend_cap" not in out, out


# --- verify-strih item 49: (jxs-resend) on the strih, (jxs-hold) on the stream -------------------------

def _resend_row(tmp_path, body):
    f = tmp_path / "jxs-output.json"
    f.write_text(body)
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load strih-snv\n_strih_jxs_resend_row "$1"', f)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_verify_fails_a_sender_file_without_the_resend_keys(tmp_path):
    out = _resend_row(tmp_path, LIVE_OUTPUT)
    assert out.startswith("FAIL (jxs-resend)") and "resend_hold_ms" in out, out


def test_verify_fails_a_sender_file_with_another_hold(tmp_path):
    for hold in (0, 33):
        out = _resend_row(tmp_path, LIVE_OUTPUT.replace("}", f', "resend_hold_ms": {hold}, "resend_cap": 512}}'))
        assert out.startswith("FAIL (jxs-resend)") and "800" in out, out


def test_verify_fails_an_off_sender_that_still_carries_a_cap(tmp_path):
    boxes = tmp_path / "boxes"
    boxes.mkdir()
    env = _boxes(boxes, [("stream-snv", f"{RESEND_KEY}=on", f"{RESEND_KEY}=off")])
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT.replace("}", ', "resend_hold_ms": 0, "resend_cap": 512}'))
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load strih-snv\n_strih_jxs_resend_row "$1"', f, env=env)
    assert r.stdout.startswith("FAIL (jxs-resend)"), r.stdout + r.stderr


def test_verify_passes_the_derived_sender_reserve(tmp_path):
    out = _resend_row(tmp_path, LIVE_OUTPUT.replace("}", ', "resend_hold_ms": 800, "resend_cap": 512}'))
    assert out.startswith("PASS (jxs-resend)"), out


def test_the_config_rows_of_a_provisioned_strih_pass_the_resend_row(tmp_path):
    _, out = _provision(tmp_path, "strih-snv")
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    env = dict(_seams(tmp_path), STRIH_JXS_OBS_PORT=str(port), STRIH_OPERATOR_OBS_RUNNING_CMD="false")
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load strih-snv\nstrih_jxs_config_verify_row "$1"', tmp_path / "home", env=env)
    assert any(ln.startswith("PASS (jxs-resend)") for ln in r.stdout.splitlines()), r.stdout


# The window line of obs v0.4.70+ (zbynekdrlik/obs vendor/distroav/src/jxs-source.cpp jxs_log_status, the
# tail from link_mbps= as v0.4.82 logs it), the live stream-snv shape of 8.12.2026.
def _pgm_line(t, hold="0"):
    tail = f" hold_ms={hold}" if hold is not None else ""
    return (f"{t}: [distroav] jxs-source 'JXS PGM src': fps=30.00 frames=150 lost_slices=0 concealed=0 "
            f"undecodable=0 reopens=0 decoder_reopens=0 bpp=8.00 reports=5 report_errors=0 dropped_unread=0 "
            f"foreign=0 foreign_sender=0 camera=100 link_mbps=1000 jumbo_dgrams=0 probes=0{tail} "
            f"max_missing_dgrams=0 asked_datagrams=0 asked_slices=0 asked_again=0 recovered=0 too_late=0 "
            f"requests_sent=0 frames_skipped=0 decoder_opens=1 fec_repaired=0 (issue 1387)")


def _hold_row(tmp_path, lines, hold="33"):
    log = tmp_path / "obs.txt"
    log.write_text("\n".join(lines) + "\n")
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_jxs_hold_verify_row "$1" "$2"', log, hold, lib=VERIFY_LIB)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_verify_fails_the_live_program_input_at_hold_ms_0(tmp_path):
    out = _hold_row(tmp_path, [_pgm_line("16:20:00.000", "800"), _pgm_line("16:20:05.000", "0")], hold="800")
    assert out.startswith("FAIL (jxs-hold)") and "hold_ms=0" in out and "800" in out, out


def test_verify_passes_the_live_program_input_at_the_derived_hold(tmp_path):
    out = _hold_row(tmp_path, [_pgm_line("16:20:00.000", "0"), _pgm_line("16:20:05.000", "800")], hold="800")
    assert out.startswith("PASS (jxs-hold)"), out


def test_verify_fails_an_obs_that_logs_no_hold(tmp_path):
    out = _hold_row(tmp_path, [_pgm_line("16:20:05.000", None)])
    assert out.startswith("FAIL (jxs-hold)") and "v0.4.70" in out, out


def test_verify_notes_a_log_without_the_program_input(tmp_path):
    out = _hold_row(tmp_path, ["16:20:05.000: [distroav] something else"])
    assert out.startswith("NOTE (jxs-hold)"), out


def test_verify_grades_nothing_where_no_hold_is_declared(tmp_path):
    assert _hold_row(tmp_path, [_pgm_line("16:20:05.000", "0")], hold="none") == ""
    assert _hold_row(tmp_path, [_pgm_line("16:20:05.000", "0")], hold="") == ""


def test_the_hold_row_is_silent_on_the_strih_role():
    # review finding 3: the strih's own OBS has no `JXS PGM src`; its reserve is graded by (jxs-resend).
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              f'. "{VERIFY_LIB}"\nstrih_box_load strih-snv\nstrih_jxs_hold_verify_row /dev/null 800')
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr


def test_the_pp_fact_comments_carry_the_pp_numbers():
    for box in ("strih-pp", "stream-pp"):
        t = (FACTS_DIR / f"{box}.env").read_text()
        i = t.index(f"{RESEND_KEY}=")
        block = t[t.rindex("\n#", 0, t.rindex("issue 1553", 0, i)):i]
        assert "stream-pp" in block and "70 ms" in block and "893" not in block, (box, block)


def test_verify_strih_runs_the_hold_row_with_the_derived_hold():
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert 'strih_jxs_hold_verify_row "$LOG" "$(strih_jxs_program_resend_hold' in v
