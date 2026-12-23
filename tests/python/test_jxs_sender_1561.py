"""Issue 1561 (owner 28.11.2026: "a teiz by to malo ist zo strih do stream nie zo vzduchu nejaka cudna camera
100") + the issue-1553 line "jxs_sender filter on every JXS input + gate on foreign_sender": every JPEG XS input
takes datagrams only from its DECLARED sender, from the box facts.

- the seed manifest's program entry carries `settings.jxs_sender` = the venue strih's STRIH_IP (the address its
  program output sends from); the seeder heals it, keeps it with the operator's pick, `--enforce-mapping` puts it
  back with the pair, and `(jxs-inputs)` FAILs a missing / wrong one;
- verify item 49's `(jxs-sender)` row is the LIVE counter + gate (owner 8.12.2026: a feature works only with a
  live counter showing it ON and a gate that FAILs when it is off): the newest binding line of the running OBS
  log must name the declared sender, and foreign_sender over the input's last minute must be 0;
- the bundle-state node read sums foreign_sender (`jxs_foreign_sender`).

The obs log lines are the obs v0.4.82 format strings (jxs-source.cpp `jxs_apply_sender` + `jxs_log_status`, read
at the pinned tag 9.12.2026; the vendored copy predates obs#134, so they cannot be rendered from vendor/)."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
BOXES = SCRIPTS / "strih-boxes"
sys.path.insert(0, str(SCRIPTS))
import bundle_state_video as bsv  # noqa: E402

_spec = importlib.util.spec_from_file_location("oji_sender_1561", SCRIPTS / "obs_jxs_inputs.py")
oji = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oji)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_obs_jxs_inputs_1387 import CAM2, DEFAULTS, PGM, FakeObs  # noqa: E402
# issue 1584: the live row grades stream-snv's REAL facts, whose program sender is strih-snv's address (read
# from its fact, the SNV renumber); the manifest fixtures above keep their own literal.
from snv_facts_1584 import STRIH_SNV  # noqa: E402


def _fact(box, key):
    for line in (BOXES / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise AssertionError((box, key))


def _render(box, boxes_dir=None):
    env = None
    if boxes_dir is not None:
        env = {"PATH": "/usr/bin:/bin", "STRIH_BOXES_DIR": str(boxes_dir)}
    return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1/lib/strih-box-facts.sh"\n. "$1/lib/strih-jxs-provision.sh"\n'
                           'strih_box_load "$2" >/dev/null\nstrih_jxs_seed_manifest_json', "h", str(SCRIPTS), box],
                          capture_output=True, text=True, timeout=60, env=env)


# --- the manifest: the program input's sender is its venue strih -----------------------------------------

def test_the_stream_program_takes_only_its_venue_strih():
    for stream, strih in (("stream-snv", "strih-snv"), ("stream-pp", "strih-pp")):
        r = _render(stream)
        assert r.returncode == 0, r.stderr
        (ent,) = json.loads(r.stdout)["inputs"]
        assert ent["name"] == "JXS PGM src" and ent["settings"]["jxs_sender"] == _fact(strih, "STRIH_IP"), ent
        (spec,) = oji.parse_manifest(r.stdout)
        assert spec.settings["jxs_sender"] == _fact(strih, "STRIH_IP")


def test_every_manifest_entry_declares_a_sender_and_parses():
    for box in ("strih-snv", "stream-snv", "stream-pp"):
        r = _render(box)
        assert r.returncode == 0, r.stderr
        for ent in json.loads(r.stdout)["inputs"]:
            assert isinstance(ent["settings"]["jxs_sender"], str), ent
        oji.parse_manifest(r.stdout)


def _boxes_without(tmp_path, *drop, extra=None):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        if f.stem not in drop:
            shutil.copy(f, d / f.name)
    if extra:
        src, name, edits = extra
        t = (BOXES / f"{src}.env").read_text()
        for old, new in edits:
            assert t.count(old) == 1, old
            t = t.replace(old, new)
        (d / f"{name}.env").write_text(t)
    return d


def test_a_venue_without_a_strih_renders_no_manifest_by_name(tmp_path):
    r = _render("stream-pp", _boxes_without(tmp_path, "strih-pp"))
    assert r.returncode != 0 and not r.stdout.strip()
    assert "venue pp has no strih box" in r.stderr, r.stderr


def test_a_venue_with_two_strihs_renders_no_manifest_by_name(tmp_path):
    d = _boxes_without(tmp_path, extra=("strih-pp", "strih-pp2", [
        ("STRIH_HOSTNAME=strih-pp\n", "STRIH_HOSTNAME=strih-pp2\n"),
        ("STRIH_IP=10.77.8.202\n", "STRIH_IP=10.77.8.203\n"),
        ("STRIH_NDI_PREFIX=STRIH-PP\n", "STRIH_NDI_PREFIX=STRIH-PP2\n"),
        ("STRIH_OBS_PROFILE=strih-pp\n", "STRIH_OBS_PROFILE=strih-pp2\n"),
        ("STRIH_OBS_COLLECTION=strih-pp\n", "STRIH_OBS_COLLECTION=strih-pp2\n")]))
    r = _render("stream-pp", d)
    assert r.returncode != 0 and not r.stdout.strip()
    assert "two strih boxes" in r.stderr and "strih-pp.env" in r.stderr and "strih-pp2.env" in r.stderr, r.stderr


# --- the seeder ---------------------------------------------------------------------------------------------

def _man(*ents):
    return json.dumps({"issue": 1387, "inputs": list(ents)})


@pytest.mark.parametrize("bad", ["10.77.9", "0.0.0.0", "10.77.9.256", "a.b.c.d", " 10.77.9.202", "10.77.9.202 ",
                                 "١٠.77.9.202", "10.077.9.202", None, 7])
def test_a_sender_that_is_not_an_ipv4_or_empty_is_refused(bad):
    with pytest.raises(oji.ManifestError) as e:
        oji.parse_manifest(_man(dict(PGM, settings=dict(PGM["settings"], jxs_sender=bad))))
    assert "jxs_sender" in str(e.value)


def test_a_manifest_without_the_sender_key_is_refused():
    st = {k: v for k, v in PGM["settings"].items() if k != "jxs_sender"}
    with pytest.raises(oji.ManifestError) as e:
        oji.parse_manifest(_man(dict(PGM, settings=st)))
    assert "exactly" in str(e.value)


def _live_pgm(**over):
    st = {k: v for k, v in PGM["settings"].items() if k != "jxs_sender"}
    st.update(over)
    return st


def test_the_bootstrap_writes_the_declared_sender_onto_the_program_input():
    obs = FakeObs({"JXS PGM src": (oji.INPUT_KIND, _live_pgm())}, {"JXS PGM": [("JXS PGM src", True)]})
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_man(PGM)))
    assert ok, lines
    assert ("SetInputSettings", {"inputName": "JXS PGM src", "inputSettings": {"jxs_sender": "10.77.9.202"},
                                 "overlay": True}) in obs.writes(), obs.writes()
    assert 'jxs_sender "" -> "10.77.9.202"' in lines[0], lines


def test_verify_fails_a_wrong_or_missing_sender_and_passes_the_declared_one():
    specs = oji.parse_manifest(_man(PGM))
    for live, want_fail in ((_live_pgm(), True), (_live_pgm(jxs_sender="10.77.9.99"), True),
                            (_live_pgm(jxs_sender="10.77.9.202"), False)):
        obs = FakeObs({"JXS PGM src": (oji.INPUT_KIND, live)}, {"JXS PGM": [("JXS PGM src", True)]})
        rows = [r for r in oji.verify_rows(obs.rpc, specs) if "(jxs-inputs)" in r[1]]
        assert rows[0][0] == ("FAIL" if want_fail else "PASS"), rows
        if want_fail:
            assert "jxs_sender" in rows[0][1] and '!= "10.77.9.202"' in rows[0][1], rows
        else:
            assert rows[0][1].endswith("sender 10.77.9.202"), rows
        assert obs.writes() == []


CAM3 = dict(CAM2, name="JXS cam3 src", scene="JXS cam3",
            settings=dict(CAM2["settings"], jxs_port=7003, jxs_camera=3, jxs_sender="10.77.9.63"))
CAM2S = dict(CAM2, settings=dict(CAM2["settings"], jxs_sender="10.77.9.62"))


def test_the_sender_follows_the_operators_pick():
    # the Kamera list writes only the pair (jxs-source.cpp jxs_pick_modified): an input that shows cam3 must take
    # cam3's sender, or its picture is dropped as foreign_sender
    specs = oji.parse_manifest(_man(CAM2S, CAM3))
    live = {"jxs_port": 7003, "jxs_camera": 3, "genlock_latency_ms_src": 36, "jxs_sender": "10.77.9.62"}
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, live),
                   "JXS cam3 src": (oji.INPUT_KIND, {"jxs_port": 7003, "jxs_camera": 3, "genlock_latency_ms_src": 36,
                                                       "jxs_sender": "10.77.9.63"})})
    lines, ok = oji.bootstrap(obs.rpc, specs)
    assert ok, lines
    assert obs.inputs["JXS cam2 src"][1]["jxs_sender"] == "10.77.9.63", lines
    assert (obs.inputs["JXS cam2 src"][1]["jxs_port"], obs.inputs["JXS cam2 src"][1]["jxs_camera"]) == (7003, 3)
    rows = oji.verify_rows(obs.rpc, specs)
    (row,) = [r for r in rows if r[1].startswith("(jxs-inputs) 'JXS cam2 src'")]
    assert row[0] == "PASS" and "port 7003 camera 3" in row[1] and row[1].endswith("sender 10.77.9.63"), rows


def test_enforce_mapping_puts_the_declared_pair_and_sender_back():
    specs = oji.parse_manifest(_man(CAM2S, CAM3))
    live = {"jxs_port": 7003, "jxs_camera": 3, "genlock_latency_ms_src": 36, "jxs_sender": "10.77.9.63"}
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, dict(live)),
                   "JXS cam3 src": (oji.INPUT_KIND, dict(live))})
    lines, ok = oji.enforce_mapping(obs.rpc, specs)
    assert ok, lines
    st = obs.inputs["JXS cam2 src"][1]
    assert (st["jxs_port"], st["jxs_camera"], st["jxs_sender"]) == (7002, 2, "10.77.9.62"), st
    assert lines[0] == ("jxs mapping: put 'JXS cam2 src' back on CAM2 (UDP 7002) from 10.77.9.62 (it showed CAM3 "
                        "(UDP 7003) from 10.77.9.63), read back"), lines
    assert lines[1] == "jxs mapping: 'JXS cam3 src' already on CAM3 (UDP 7003) from 10.77.9.63", lines


def test_enforce_mapping_fixes_a_sender_alone():
    specs = oji.parse_manifest(_man(PGM))
    obs = FakeObs({"JXS PGM src": (oji.INPUT_KIND, _live_pgm(jxs_sender="10.77.9.99"))})
    lines, ok = oji.enforce_mapping(obs.rpc, specs)
    assert ok, lines
    assert [w for w in obs.writes() if w[0] == "SetInputSettings"] == [
        ("SetInputSettings", {"inputName": "JXS PGM src", "inputSettings": {"jxs_sender": "10.77.9.202"},
                              "overlay": True})]
    with_air = FakeObs({"JXS PGM src": (oji.INPUT_KIND, _live_pgm())}, streaming=True)
    lines, ok = oji.enforce_mapping(with_air.rpc, specs, live=oji.obs_live(with_air.rpc))
    assert not ok and lines[0].startswith("FAIL jxs mapping: REFUSED to put 'JXS PGM src' back") and \
        with_air.writes() == [], lines


def test_the_default_sender_of_the_kind_is_any():
    assert DEFAULTS["jxs_sender"] == ""
    assert "jxs_sender" in oji.STRING_KEYS and "jxs_sender" in oji.MAPPING_KEYS


# --- verify item 49: the live binding + the foreign_sender gate ------------------------------------------------

WIN = ("{t}: [distroav] jxs-source 'JXS PGM src': fps=30.00 frames=150 lost_slices=0 concealed=0 undecodable=0 "
       "reopens=0 decoder_reopens=0 bpp=6.00 reports=5 report_errors=0 dropped_unread=0 foreign=0 "
       "foreign_sender={fs} camera=100 link_mbps=2500 jumbo_dgrams=0 probes=0 hold_ms=800 max_missing_dgrams=0 "
       "asked_datagrams=0 asked_slices=0 asked_again=0 recovered=0 too_late=0 requests_sent=0 frames_skipped=0 "
       "decoder_opens=1 fec_repaired=0 (issue 1387)")
WIN_OLD = ("{t}: [distroav] jxs-source 'JXS PGM src': fps=30.00 frames=150 lost_slices=0 concealed=0 undecodable=0 "
           "reopens=0 decoder_reopens=0 bpp=6.00 reports=5 report_errors=0 dropped_unread=0 foreign=0 camera=100 "
           "link_mbps=2500 decoder_opens=1 fec_repaired=0 (issue 1387)")
ONLY = "{t}: [distroav] jxs-source 'JXS PGM src': takes datagrams only from {ip} (vstack#47, obs#134)"
ANY = "{t}: [distroav] jxs-source 'JXS PGM src': takes datagrams from any sender (vstack#47, obs#134)"
REFUSED = ("{t}: [distroav] jxs-source 'JXS PGM src': sender \"x\" refused (-2): not an IPv4 address -- keeps "
           "taking datagrams only from 10.77.9.202 (obs#134)")


def _log(tmp_path, *lines):
    p = tmp_path / "obs.txt"
    p.write_text("".join(ln + "\n" for ln in lines))
    return p


def _windows(n=12, fs=0, start=0):
    return [WIN.format(t=f"10:{(start + i * 5) // 60:02d}:{(start + i * 5) % 60:02d}.000", fs=fs) for i in range(n)]


def _row(box, log, extra="", boxes_dir=None):
    script = ('set -euo pipefail\n'
              'ok() { printf "PASS %s\\n" "$*"; }; bad() { printf "FAIL %s\\n" "$*"; }; note() { printf "NOTE %s\\n" "$*"; }\n'
              '. "$1/lib/strih-box-facts.sh"\n. "$1/lib/strih-jxs-provision.sh"\n'
              'strih_box_load "$2" >/dev/null\n' + extra + 'strih_jxs_sender_verify_row "$3"\necho DONE\n')
    env = dict(os.environ, STRIH_BOXES_DIR=str(boxes_dir)) if boxes_dir is not None else None
    r = subprocess.run(["bash", "-c", script, "h", str(SCRIPTS), box, str(log)], capture_output=True, text=True,
                       timeout=60, env=env)
    assert r.returncode == 0 and r.stdout.rstrip().endswith("DONE"), (r.stdout, r.stderr)
    assert "unbound variable" not in r.stderr, r.stderr
    return [ln for ln in r.stdout.splitlines() if "(jxs-sender)" in ln]


def test_the_live_row_passes_the_declared_binding_with_no_foreign_datagram(tmp_path):
    log = _log(tmp_path, ONLY.format(t="09:59:59.000", ip=STRIH_SNV), *_windows())
    (row,) = _row("stream-snv", log)
    assert row.startswith(f"PASS (jxs-sender) 'JXS PGM src': takes datagrams only from {STRIH_SNV}"), row
    assert "foreign_sender=0 over its last 12 window(s)" in row


@pytest.mark.parametrize("bind, why", [
    (ANY.format(t="09:59:59.000"), "any sender (the filter is OFF)"),
    (ONLY.format(t="09:59:59.000", ip="10.77.9.99"), f"from 10.77.9.99, not only from {STRIH_SNV}"),
    (None, "no binding line"),
])
def test_the_live_row_fails_a_filter_that_is_off_or_elsewhere(tmp_path, bind, why):
    log = _log(tmp_path, *([bind] if bind else []), *_windows())
    (row,) = _row("stream-snv", log)
    assert row.startswith("FAIL (jxs-sender) 'JXS PGM src'") and why in row, row


def test_the_newest_binding_line_decides(tmp_path):
    log = _log(tmp_path, ANY.format(t="09:59:58.000"), ONLY.format(t="09:59:59.000", ip=STRIH_SNV), *_windows())
    assert _row("stream-snv", log)[0].startswith("PASS"), log.read_text()
    log = _log(tmp_path, ONLY.format(t="09:59:58.000", ip=STRIH_SNV), REFUSED.format(t="09:59:59.000"),
               *_windows())
    (row,) = _row("stream-snv", log)
    assert row.startswith("FAIL") and "a refused sender value" in row, row


def test_a_foreign_datagram_in_the_last_minute_fails_the_gate(tmp_path):
    wins = _windows()
    wins[7] = WIN.format(t="10:00:35.000", fs=3)
    log = _log(tmp_path, ONLY.format(t="09:59:59.000", ip=STRIH_SNV), *wins)
    (row,) = _row("stream-snv", log)
    assert row.startswith("FAIL") and "foreign_sender=3 over its last 12 window(s)" in row, row
    # an older foreign burst, out of the last 12 windows, is history
    log = _log(tmp_path, ONLY.format(t="09:59:59.000", ip=STRIH_SNV),
               WIN.format(t="09:59:59.500", fs=9), *_windows(start=1))
    assert _row("stream-snv", log)[0].startswith("PASS"), log.read_text()


def test_a_window_line_without_the_counter_fails_as_an_old_obs(tmp_path):
    log = _log(tmp_path, ONLY.format(t="09:59:59.000", ip=STRIH_SNV),
               *[WIN_OLD.format(t=f"10:00:{i * 5:02d}.000") for i in range(3)])
    (row,) = _row("stream-snv", log)
    assert row.startswith("FAIL") and "no foreign_sender=" in row and "v0.4.77" in row, row


def test_an_input_that_writes_no_window_is_a_note(tmp_path):
    log = _log(tmp_path, ONLY.format(t="09:00:00.000", ip=STRIH_SNV), WIN.format(t="09:00:05.000", fs=0),
               "10:00:00.000: [distroav] something else")
    (row,) = _row("stream-snv", log)
    assert row.startswith("NOTE") and "not running" in row, row
    assert _row("stream-snv", tmp_path / "absent.txt")[0].startswith("NOTE"), "no log"


def test_a_box_without_jpeg_xs_inputs_prints_no_row(tmp_path):
    # strih-pp declares no JPEG XS input in the joint layout (its cameras move to strih-snv), in either committed one
    from rig_layout_tree_1569 import boxes_as
    assert _row("strih-pp", _log(tmp_path, *_windows()), boxes_dir=boxes_as("joint", tmp_path / "boxes")) == []


def test_unrendered_facts_fail_the_row(tmp_path):
    rows = _row("stream-snv", _log(tmp_path, *_windows()),
                extra="strih_jxs_program_sender() { return 1; }\n")
    assert rows and rows[0].startswith("FAIL (jxs-sender) the box facts do not render"), rows


def test_verify_strih_calls_the_row_once_on_item_49():
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert v.count('strih_jxs_sender_verify_row "$LOG"') == 1
    line = [ln for ln in v.splitlines() if "strih_jxs_sender_verify_row" in ln][0]
    assert line.startswith("strih_jxs_config_verify_row ") and "# 49)" in line
    assert len(v.splitlines()) <= 1000


# --- the node read: a live foreign_sender counter ----------------------------------------------------------

def test_the_node_read_sums_foreign_sender(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "2026-12-09 10-00-00.txt").write_text("".join(
        ln + "\n" for ln in (WIN.format(t="10:00:05.000", fs=2), WIN.format(t="10:00:10.000", fs=5))))
    f = bsv.VideoFollower("stream-snv", seed_path=str(tmp_path / "absent.json"))
    f.update(str(logs))
    (c,) = [x for x in f.snapshot()["connections"] if x["sink_input"] == "JXS PGM src"]
    assert c["jxs_foreign_sender"] == 7 and c["jxs_frames"] == 300, c
    assert "foreign_sender" in bsv.JXS_SRC_SUMMED


# --- the camera inputs: the switch STRIH_JXS_CAMERA_SENDER_BIND (supervisor decision 10.12.2026) -------------------
#
# The obs Kamera pick writes only jxs_port + jxs_camera (obs v0.4.82 jxs_pick_modified), so with a camera bound to its
# cambox a LIVE pick in OBS keeps the old sender and the camera input stays black until an OBS restart or rig-mode
# enforce. Before the 12.12.2026 service the camera binding ships OFF (the fact, every box `off`) until obs's pick
# writes jxs_sender; the stream's program input has no operator pick and keeps its binding whatever the fact says.

BIND = "STRIH_JXS_CAMERA_SENDER_BIND"


def _boxes_bind(tmp_path, value):
    """A copy of the committed fact files with every box's camera binding switch set to VALUE."""
    d = tmp_path / f"boxes-bind-{value}"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        t = f.read_text()
        assert t.count(f"{BIND}=on\n") == 1, (f.name, "every box ships the camera binding on")
        (d / f.name).write_text(t.replace(f"{BIND}=on\n", f"{BIND}={value}\n"))
    return d


def _camera_ip(n):
    r = subprocess.run(["bash", "-c", 'CAMERA_ACTIVE_SET=cam1\n. "$1/camera-set.sh"\ncamera_resolve "cam$2" >/dev/null\n'
                        'printf "%s" "$CAMERA_IP"', "h", str(SCRIPTS), str(n)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_every_box_ships_the_camera_binding_on_and_the_switch_closes_the_fact_list():
    for f in sorted(BOXES.glob("*.env")):
        assert _fact(f.stem, BIND) == "on", f.stem
    r = subprocess.run(["bash", "-c", '. "$1/lib/strih-box-facts.sh"\nstrih_box_fact_keys', "h", str(SCRIPTS)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.split()[-4] == BIND, r.stdout[-200:]  # -4: issue 1424 appended one key, issue 1656 two


@pytest.mark.parametrize("value, ok", [("on", True), ("off", True), ("none", False), ("ON", False), ("1", False),
                                       ("", False)])
def test_the_switch_is_on_or_off_and_a_bad_value_refuses_to_load(tmp_path, value, ok):
    d = _boxes_bind(tmp_path, "off")
    t = (d / "strih-snv.env").read_text()
    (d / "strih-snv.env").write_text(t.replace(f"{BIND}=off\n", f"{BIND}={value}\n"))
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1/lib/strih-box-facts.sh"\nstrih_box_load strih-snv',
                        "h", str(SCRIPTS)], capture_output=True, text=True, timeout=30,
                       env=dict(os.environ, STRIH_BOXES_DIR=str(d)))
    assert (r.returncode == 0) == ok, (value, r.stderr)
    if not ok:
        # an empty value is refused by the loader's own generic check first, which names the key the same way
        want = f"{BIND} is empty" if value == "" else f"{BIND} '{value}' must be on or off"
        assert want in r.stderr, r.stderr


def test_off_gives_the_camera_inputs_no_sender_and_keeps_the_program_binding(tmp_path):
    off = _boxes_bind(tmp_path, "off")
    r = _render("strih-snv", off)
    assert r.returncode == 0, r.stderr
    ents = json.loads(r.stdout)["inputs"]
    assert ents and all(e["settings"]["jxs_sender"] == "" for e in ents), ents
    for stream, strih in (("stream-snv", "strih-snv"), ("stream-pp", "strih-pp")):
        (ent,) = json.loads(_render(stream, off).stdout)["inputs"]
        assert ent["settings"]["jxs_sender"] == _fact(strih, "STRIH_IP"), ent  # the program: bound whatever the fact


def test_the_switch_never_moves_the_program_input(tmp_path):
    for value in ("on", "off"):
        sub = tmp_path / value
        sub.mkdir()
        (ent,) = json.loads(_render("stream-snv", _boxes_bind(sub, value)).stdout)["inputs"]
        assert ent["settings"]["jxs_sender"] == _fact("strih-snv", "STRIH_IP"), (value, ent)


def test_off_disarms_a_stale_camera_sender_and_never_touches_the_program(tmp_path):
    off = _boxes_bind(tmp_path, "off")
    # a box a previous seed armed (each camera bound to its cambox): the launch seed under `off` writes "" (any
    # sender) onto every camera input, so the live filter disarms; the stream's program input is a pure read
    specs = oji.parse_manifest(_render("strih-snv", off).stdout)
    armed = {s.name: (oji.INPUT_KIND, dict(s.settings, jxs_sender=_camera_ip(s.settings["jxs_camera"])))
             for s in specs}
    obs = FakeObs(armed)
    lines, ok = oji.bootstrap(obs.rpc, specs)
    assert ok, lines
    for s in specs:
        assert obs.inputs[s.name][1]["jxs_sender"] == "", (s.name, lines)
        assert ("SetInputSettings", {"inputName": s.name, "inputSettings": {"jxs_sender": ""}, "overlay": True}) \
            in obs.writes(), obs.writes()
    pspecs = oji.parse_manifest(_render("stream-snv", off).stdout)
    (pgm,) = pspecs
    stream = FakeObs({pgm.name: (oji.INPUT_KIND, dict(pgm.settings))})
    lines, ok = oji.bootstrap(stream.rpc, pspecs)
    assert ok and not [w for w in stream.writes() if w[1].get("inputName") == pgm.name], (lines, stream.writes())
    assert stream.inputs[pgm.name][1]["jxs_sender"] == _fact("strih-snv", "STRIH_IP")
    # rig-mode's enforce under `off` disarms the cameras too (the declared triple carries "")
    obs = FakeObs({s.name: (oji.INPUT_KIND, dict(s.settings, jxs_sender="192.0.2.9")) for s in specs})
    lines, ok = oji.enforce_mapping(obs.rpc, specs)
    assert ok and all(obs.inputs[s.name][1]["jxs_sender"] == "" for s in specs), lines


CAMWIN = WIN.replace("'JXS PGM src'", "'JXS {cam} src'").replace("camera=100", "camera={n}")
CAMONLY = ONLY.replace("'JXS PGM src'", "'JXS {cam} src'")
CAMANY = ANY.replace("'JXS PGM src'", "'JXS {cam} src'")


def _camera_lines(ents, bind, fs=0):
    lines = [bind(e["settings"]["jxs_camera"]) for e in ents]
    lines += [CAMWIN.format(t=f"10:00:{i * 5:02d}.000", fs=fs, cam=f"cam{e['settings']['jxs_camera']}",
                            n=e["settings"]["jxs_camera"]) for i in range(3) for e in ents]
    return lines


def test_off_grades_a_disarmed_camera_input_as_a_note(tmp_path):
    off = _boxes_bind(tmp_path, "off")
    ents = json.loads(_render("strih-snv", off).stdout)["inputs"]
    lines = _camera_lines(ents, lambda n: CAMANY.format(t="09:59:59.000", cam=f"cam{n}"), fs=4)
    rows = _row("strih-snv", _log(tmp_path, *lines), boxes_dir=off)
    assert len(rows) == len(ents), rows
    for r in rows:
        assert r.startswith("NOTE (jxs-sender)") and "camera sender binding off (fact STRIH_JXS_CAMERA_SENDER_BIND)" in r \
            and "any sender" in r, r
    # no binding line at all (an OBS that never armed one) is the same NOTE
    rows = _row("strih-snv", _log(tmp_path, *_camera_lines(ents, lambda n: "09:59:59.000: [distroav] other")), boxes_dir=off)
    assert all(r.startswith("NOTE (jxs-sender)") and "binding off" in r for r in rows), rows


def test_off_fails_a_camera_input_whose_filter_is_still_armed(tmp_path):
    off = _boxes_bind(tmp_path, "off")
    # the disarm is graded too: a running OBS that still takes one address only (seeded before the switch) is the
    # black-on-pick risk the switch removes, so it FAILs until the next launch seed disarms it
    ents = json.loads(_render("strih-snv", off).stdout)["inputs"]
    lines = _camera_lines(ents, lambda n: CAMONLY.format(t="09:59:59.000", cam=f"cam{n}", ip=_camera_ip(n)))
    rows = _row("strih-snv", _log(tmp_path, *lines), boxes_dir=off)
    assert all(r.startswith("FAIL (jxs-sender)") and "still takes datagrams only from" in r
               and "camera sender binding off" in r for r in rows), rows


def test_off_keeps_grading_the_program_input(tmp_path):
    off = _boxes_bind(tmp_path, "off")
    log = _log(tmp_path, ONLY.format(t="09:59:59.000", ip=_fact("strih-snv", "STRIH_IP")), *_windows())
    (row,) = _row("stream-snv", log, boxes_dir=off)
    assert row.startswith("PASS (jxs-sender) 'JXS PGM src': takes datagrams only from "), row
    (row,) = _row("stream-snv", _log(tmp_path, ANY.format(t="09:59:59.000"), *_windows()), boxes_dir=off)
    assert row.startswith("FAIL (jxs-sender) 'JXS PGM src'") and "any sender" in row, row


# --- `on` = the camera binding as the lane built it (what every box ships since obs v0.4.86) ------------------

def test_on_binds_every_strih_camera_input_to_its_cambox(tmp_path):
    on = _boxes_bind(tmp_path, "on")
    r = _render("strih-snv", on)
    assert r.returncode == 0, r.stderr
    ents = json.loads(r.stdout)["inputs"]
    assert ents, "strih-snv declares camera inputs"
    for ent in ents:
        n = ent["settings"]["jxs_camera"]
        assert ent["settings"]["jxs_sender"] == _camera_ip(n), ent
        # the cambox's own address (setup-device STEP 2's static IP), never dev1's 10.76.x NAT view
        assert ent["settings"]["jxs_sender"].startswith("10.77.9.6"), ent
    assert r.stderr == "", r.stderr  # camera-set.sh is sourced with an explicit set: no NOTE leaks into setup


def test_on_a_camera_camera_resolve_does_not_know_has_no_sender(tmp_path):
    on = _boxes_bind(tmp_path, "on")
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1/lib/strih-box-facts.sh"\n. "$1/lib/strih-jxs-provision.sh"\n'
                        'strih_box_load strih-snv >/dev/null\nstrih_jxs_camera_sender 99', "h", str(SCRIPTS)],
                       capture_output=True, text=True, timeout=30, env=dict(os.environ, STRIH_BOXES_DIR=str(on)))
    assert r.returncode != 0 and r.stdout == "" and "cam99 is unknown to camera_resolve" in r.stderr, (r.stdout, r.stderr)


def test_on_the_live_row_grades_every_strih_camera_against_its_cambox(tmp_path):
    on = _boxes_bind(tmp_path, "on")
    ents = json.loads(_render("strih-snv", on).stdout)["inputs"]
    lines = _camera_lines(ents, lambda n: CAMONLY.format(t="09:59:59.000", cam=f"cam{n}", ip=_camera_ip(n)))
    rows = _row("strih-snv", _log(tmp_path, *lines), boxes_dir=on)
    assert len(rows) == len(ents) and all(r.startswith("PASS (jxs-sender)") for r in rows), rows
    # foreign datagrams on a camera port FAIL the gate
    first = ents[0]["settings"]["jxs_camera"]
    lines.append(CAMWIN.format(t="10:00:20.000", fs=150, cam=f"cam{first}", n=first))
    rows = _row("strih-snv", _log(tmp_path, *lines), boxes_dir=on)
    assert rows[0].startswith(f"FAIL (jxs-sender) 'JXS cam{first} src': foreign_sender=150"), rows


def _pick_log(tmp_path, on, bind_ip, fs):
    """strih-snv's first camera input showing its SECOND declared camera (the operator's Kamera pick)."""
    ents = json.loads(_render("strih-snv", on).stdout)["inputs"]
    a, b = ents[0]["settings"]["jxs_camera"], ents[1]["settings"]["jxs_camera"]
    lines = [CAMONLY.format(t="09:59:59.000", cam=f"cam{e['settings']['jxs_camera']}",
                            ip=_camera_ip(e["settings"]["jxs_camera"])) for e in ents[1:]]
    lines.append(CAMONLY.format(t="09:59:59.500", cam=f"cam{a}", ip=bind_ip))
    for i in range(3):
        t = f"10:00:{i * 5:02d}.000"
        lines.append(CAMWIN.format(t=t, fs=fs, cam=f"cam{a}", n=b))  # the input shows camera b
        lines += [CAMWIN.format(t=t, fs=0, cam=f"cam{e['settings']['jxs_camera']}", n=e["settings"]["jxs_camera"])
                  for e in ents[1:]]
    return _log(tmp_path, *lines), a, b


def test_on_a_pick_the_launch_seed_healed_passes_on_the_picked_cameras_sender(tmp_path):
    # the seeder gives a pick the picked camera's sender (obs_jxs_inputs.wanted_settings): the filter is ON and right
    on = _boxes_bind(tmp_path, "on")
    b = json.loads(_render("strih-snv", on).stdout)["inputs"][1]["settings"]["jxs_camera"]
    log, a, b = _pick_log(tmp_path, on, _camera_ip(b), 0)
    rows = _row("strih-snv", log, boxes_dir=on)
    assert rows[0].startswith(f"PASS (jxs-sender) 'JXS cam{a} src': takes datagrams only from {_camera_ip(b)} "
                              f"(it shows the operator's pick CAM{b}"), rows
    assert all(r.startswith("PASS") for r in rows), rows


def test_on_a_live_pick_that_kept_its_own_sender_fails_naming_the_pick(tmp_path):
    # a pick made in OBS keeps the input's own sender (the Kamera list writes only the pair): the picture is black
    on = _boxes_bind(tmp_path, "on")
    a0 = json.loads(_render("strih-snv", on).stdout)["inputs"][0]["settings"]["jxs_camera"]
    log, a, b = _pick_log(tmp_path, on, _camera_ip(a0), 150)
    rows = _row("strih-snv", log, boxes_dir=on)
    assert rows[0].startswith(f"FAIL (jxs-sender) 'JXS cam{a} src': the running OBS takes datagrams from "
                              f"{_camera_ip(a)}, not only from {_camera_ip(b)} (it shows the operator's pick CAM{b}"), rows
    assert "an obs before v0.4.86 leaves a Kamera pick black" in rows[0], rows


def test_the_summarys_sender_mode_appends_foreign_binding_and_camera(tmp_path):
    log = _log(tmp_path, ANY.format(t="09:59:58.000"), ONLY.format(t="09:59:59.000", ip="192.0.2.7"),
               WIN.format(t="10:00:00.000", fs=2), WIN.format(t="10:00:05.000", fs=3),
               "10:00:06.000: [distroav] jxs-source 'JXS cam9 src': fps=30.00 frames=150 lost_slices=1 camera=9 (issue 1387)")
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1/lib/strih-jxs-verify.sh"\n'
                        'strih_jxs_lost_summary 12 30 sender < "$2"\nstrih_jxs_lost_summary 12 30 frames < "$2"\n'
                        'strih_jxs_lost_summary 12 30 < "$2"', "h", str(SCRIPTS), str(log)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "running|JXS PGM src|2|0|150|5|192.0.2.7|100", "running|JXS cam9 src|1|1|150|-|-|9",
        "running|JXS PGM src|2|0|150", "running|JXS cam9 src|1|1|150",  # the frames mode and the plain one unchanged
        "running|JXS PGM src|2|0", "running|JXS cam9 src|1|1"], r.stdout
