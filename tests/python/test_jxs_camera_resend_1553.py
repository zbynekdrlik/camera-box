"""issue 1553 (owner rule 30.11.2026: lost data on a link with an approved reserve is re-requested and resent; a feature
counts as working only with a LIVE counter showing it ON and a gate that FAILs when it is off) -- the camera -> strih
JPEG XS link's RESEND, the program link's design (tests/python/test_jxs_resend_1553.py) on the camera link.

vstack v0.1.40 (vstack#64) lets the cambox sender resend: `JxsSender::start_from_env` reads
CAMERA_BOX_JXS_RESEND_HOLD_MS (0 / unset = off) and CAMERA_BOX_JXS_RESEND_CAP, and the `jxs send:` status line's
resend_* counters are numbers while it resends, `-` while it does not. camera-box:
  * ONE box fact STRIH_JXS_CAMERA_RESEND (on | off on a strih that declares STRIH_JXS_CAMERAS, none otherwise;
    a rig-layout fact, so strih-pp follows its cameras);
  * the reserve is DERIVED from the strih's camera pin by the program link's rule, never a number: the camera
    inputs run the per-second genlock grid, whose stamp-to-present floor is GENLOCK_N2_AGE_BASE (50 ms, the
    vendored libobs define) + the pin, so R = age base + pin - one frame - decode + margin (70 -> 27 ms; the old
    36 gave nothing, so the owner's one more frame of 2.12.2026 is this reserve);
  * the strih's `JXS camN src` inputs get jxs_hold_ms = R (the seed manifest), graded live by verify-strih item 49
    `(jxs-hold)` on the camera inputs' window lines;
  * each cambox's drop-in carries CAMERA_BOX_JXS_RESEND_HOLD_MS = R + CAMERA_BOX_JXS_RESEND_CAP, read from its
    venue strih fact file; verify-device (ay) grades the file, the loaded + running env and the LIVE `jxs send:`
    counters (numbers = ON; `-` or no line FAILs a camera whose venue declares the resend);
  * the E2E burn unit copies the loaded hold + cap, so the measured link resends like production.
Every bash call runs under the callers' `set -euo pipefail`; values are passed as ARGUMENTS.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_cambox_jxs_jumbo_1543 as jumbo  # noqa: E402  (its fake box: loaded + running env from the drop-ins)
import vstack_src  # noqa: E402
from ro_window_fakes_1407 import build, index, log, root, run_text, starts_on_rw  # noqa: E402

REPO = HERE.parents[1]
SCRIPTS = REPO / "scripts"
FACTS_DIR = SCRIPTS / "strih-boxes"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
RESEND_LIB = SCRIPTS / "lib" / "strih-box-jxs-resend-facts.sh"
CAMBOX_LIB = SCRIPTS / "lib" / "cambox-jxs-target.sh"
PROGRAM_INPUTS = SCRIPTS / "lib" / "program-inputs.sh"
CAMSET = SCRIPTS / "camera-set.sh"
SETUP = SCRIPTS / "setup-device.sh"
VERIFY = SCRIPTS / "verify-device.sh"
VERIFY_STRIH = SCRIPTS / "verify-strih.sh"
KEY = "STRIH_JXS_CAMERA_RESEND"
OPTIONS_RS = "jxs/link/src/jxs_send/options.rs"
SEND_RS = "jxs/link/src/jxs_send.rs"
LINK_RS = "jxs/link/src/jxs_link.rs"
T = "strih.lan:7003"
HOLD = "CAMERA_BOX_JXS_RESEND_HOLD_MS"
CAP = "CAMERA_BOX_JXS_RESEND_CAP"
LIVE_ON = "resend_requests=3 resent=17 resend_missed=0 resend_capped=0 resend_fails=0"
LIVE_OFF = "resend_requests=- resent=- resend_missed=- resend_capped=- resend_fails=-"


def _bash(body, *args, env=None, libs=(PROVISION,)):
    pre = "set -euo pipefail\n" + "".join(f'. "{lib}"\n' for lib in libs)
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", pre + body, "harness", *map(str, args)], capture_output=True,
                          text=True, cwd=str(REPO), env=e, timeout=120)


def _fact(box, key):
    for line in (FACTS_DIR / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(f"{box}: {key}")


def _boxes(tmp_path, edits):
    tmp_path.mkdir(parents=True, exist_ok=True)
    for f in FACTS_DIR.glob("*.env"):
        t = f.read_text()
        for box, old, new in edits:
            if f.name == f"{box}.env":
                assert t.count(old) == 1, (box, old)
                t = t.replace(old, new)
        (tmp_path / f.name).write_text(t)
    return {"STRIH_BOXES_DIR": str(tmp_path)}


def _strihs_with_cameras():
    return [b for b in ("strih-snv", "strih-pp") if _fact(b, "STRIH_JXS_CAMERAS") != "none"]


# --- the fact ----------------------------------------------------------------------------------------------

def test_every_strih_with_jpeg_xs_cameras_switches_the_camera_resend_on_and_every_other_box_carries_none():
    assert _strihs_with_cameras(), "the committed layout puts the cameras on some strih"
    for f in sorted(FACTS_DIR.glob("*.env")):
        want = "on" if _fact(f.stem, "STRIH_JXS_CAMERAS") != "none" else "none"
        assert _fact(f.stem, KEY) == want, f.stem


def test_the_key_is_required_and_every_box_loads():
    r = _bash("strih_box_fact_keys")
    assert r.returncode == 0 and KEY in r.stdout.split(), r.stdout[-200:]
    for f in sorted(FACTS_DIR.glob("*.env")):
        r = _bash('strih_box_load "$1" >/dev/null\nstrih_box_fact "$2"', f.stem, KEY)
        assert r.returncode == 0 and r.stdout.strip() == _fact(f.stem, KEY), (f.stem, r.stderr)


@pytest.mark.parametrize("value, cams, ok", [
    ("on", "2:7002 3:7003", True), ("off", "2:7002", True), ("none", "none", True),
    ("on", "none", False), ("off", "none", False), ("none", "2:7002", False), ("", "2:7002", False),
    ("On", "2:7002", False), ("27", "2:7002", False), ("yes", "2:7002", False)])
def test_the_camera_switch_validator_follows_the_camera_link(value, cams, ok):
    r = _bash('strih_box_jxs_camera_resend_facts_ok "$1" "$2" "T: "', value, cams, libs=(RESEND_LIB,))
    assert (r.returncode == 0) == ok, (value, cams, r.stderr)
    if not ok:
        assert KEY in r.stderr and r.stderr.startswith("T: "), r.stderr


def test_a_fact_file_with_a_wrong_camera_switch_refuses_to_load(tmp_path):
    box = _strihs_with_cameras()[0]
    for i, (b, old, new) in enumerate([(box, f"{KEY}=on", f"{KEY}=none"), (box, f"{KEY}=on", f"{KEY}=27"),
                                       ("stream-snv", f"{KEY}=none", f"{KEY}=on")]):
        env = _boxes(tmp_path / str(i), [(b, old, new)])
        r = _bash('strih_box_load "$1"', b, env=env)
        assert r.returncode != 0 and KEY in r.stderr, (b, new, r.stderr)


def test_the_switch_is_a_rig_layout_fact():
    sys.path.insert(0, str(SCRIPTS))
    import rig_layout
    assert KEY in rig_layout.KEYS
    assert rig_layout.SEPARATE["strih-snv"][KEY] == "on" and rig_layout.SEPARATE["strih-pp"][KEY] == "on"
    joint = rig_layout.LAYOUTS["joint"]
    assert joint["strih-snv"][KEY] == "on" and joint["strih-pp"][KEY] == "none"


# --- the derivation ----------------------------------------------------------------------------------------

# R = 50 ms (the grid's age base) + pin - one frame (33.333 ms) - decode + margin (60 ms), rounded, 0..1000.
@pytest.mark.parametrize("pin, hold", [("70", "27"), ("36", "0"), ("3", "0"), ("43", "0"), ("44", "1"),
                                       ("100", "57"), ("1000", "957"), ("1043", "1000"), ("2000", "1000")])
def test_the_camera_reserve_is_derived_from_the_camera_pin(pin, hold):
    r = _bash('strih_jxs_camera_resend_hold_of "$1" "$2" on', "2:7002", pin, libs=(RESEND_LIB,))
    assert r.returncode == 0 and r.stdout == hold + "\n", (pin, r.stdout, r.stderr)


def test_the_switch_off_is_zero_and_no_camera_link_is_none():
    for args, want in ((("2:7002", "70", "off"), "0\n"), (("none", "none", "none"), "none\n"),
                       (("none", "70", "on"), "none\n")):
        r = _bash('strih_jxs_camera_resend_hold_of "$1" "$2" "$3"', *args, libs=(RESEND_LIB,))
        assert r.returncode == 0 and r.stdout == want, (args, r.stdout, r.stderr)


@pytest.mark.parametrize("pin, sw", [("", "on"), ("none", "on"), ("-5", "on"), ("070", "on"), ("7.5", "on"),
                                     ("٧٠", "on"), ("70", ""), ("70", "none"), ("70", "On")])
def test_an_unreadable_pin_or_switch_derives_nothing(pin, sw):
    r = _bash('strih_jxs_camera_resend_hold_of "$1" "$2" "$3"', "2:7002", pin, sw, libs=(RESEND_LIB,),
              env={"LC_ALL": "C.UTF-8"})
    assert r.returncode != 0 and r.stdout == "", (pin, sw, r.stdout)


def test_the_age_base_is_the_grid_twins():
    spec = importlib.util.spec_from_file_location("genlock_n2_grid_1553", SCRIPTS / "genlock_n2_grid.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    r = _bash('printf "%s\\n" "$STRIH_JXS_CAMERA_AGE_BASE_MS"', libs=(RESEND_LIB,))
    assert int(r.stdout) * 1_000_000 == g.AGE_BASE_NS, r.stdout


def test_every_strih_box_derives_its_camera_reserve_from_its_own_pin():
    for b in ("strih-snv", "strih-pp", "stream-snv", "stream-pp"):
        r = _bash('strih_box_load "$1" >/dev/null\nstrih_jxs_camera_resend_hold', b)
        assert r.returncode == 0, (b, r.stderr)
        want = "none"
        if _fact(b, "STRIH_JXS_CAMERAS") != "none":
            want = str(round(50 + int(_fact(b, "STRIH_JXS_CAMERA_PIN_MS")) - 1000 / 30 - 60))
        assert r.stdout.strip() == want, (b, r.stdout)


# --- the receiver: the strih's camera inputs ----------------------------------------------------------------

def _manifest(box, env=None):
    r = _bash('strih_box_load "$1" >/dev/null\nstrih_jxs_seed_manifest_json', box, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["inputs"]


def test_the_camera_inputs_hold_the_derived_reserve():
    box = _strihs_with_cameras()[0]
    cams = [i for i in _manifest(box) if i["name"] != "JXS PGM src"]
    assert cams and {i["settings"]["jxs_hold_ms"] for i in cams} == {27}, cams


def test_the_strih_switch_off_holds_nothing_on_the_camera_inputs(tmp_path):
    box = _strihs_with_cameras()[0]
    env = _boxes(tmp_path, [(box, f"{KEY}=on", f"{KEY}=off")])
    assert {i["settings"]["jxs_hold_ms"] for i in _manifest(box, env)} == {0}


def _cam_line(t, name, hold="27"):
    tail = f" hold_ms={hold}" if hold is not None else ""
    return (f"{t}: [distroav] jxs-source '{name}': fps=30.00 frames=150 lost_slices=0 concealed=0 "
            f"undecodable=0 reopens=0 decoder_reopens=0 bpp=4.00 reports=5 report_errors=0 dropped_unread=0 "
            f"foreign=0 foreign_sender=0 camera=3 link_mbps=10000 jumbo_dgrams=0 probes=0{tail} "
            f"max_missing_dgrams=0 asked_datagrams=0 asked_slices=0 asked_again=0 recovered=0 too_late=0 "
            f"requests_sent=0 frames_skipped=0 decoder_opens=1 fec_repaired=0 (issue 1387)")


def _cam_rows(tmp_path, lines, box=None, env=None):
    log_ = tmp_path / "obs.txt"
    log_.write_text("\n".join(lines) + "\n")
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load "$1" >/dev/null\nstrih_jxs_camera_hold_verify_row "$2"',
              box or _strihs_with_cameras()[0], log_, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def _cam_names():
    return [f"JXS cam{e.split(':')[0]} src" for e in _fact(_strihs_with_cameras()[0], "STRIH_JXS_CAMERAS").split()]


def test_verify_passes_every_camera_input_holding_the_derived_reserve(tmp_path):
    names = _cam_names()
    rows = _cam_rows(tmp_path, [_cam_line("16:20:00.000", n, "0") for n in names]
                     + [_cam_line("16:20:05.000", n, "27") for n in names])
    assert len(rows) == len(names) and all(r.startswith("PASS (jxs-hold)") for r in rows), rows


def test_verify_fails_a_camera_input_at_hold_0_and_one_without_a_hold(tmp_path):
    a, b = _cam_names()[:2]
    rows = _cam_rows(tmp_path, [_cam_line("16:20:05.000", a, "0"), _cam_line("16:20:05.000", b, None)])
    assert any(r.startswith(f"FAIL (jxs-hold) '{a}': hold_ms=0, not 27") for r in rows), rows
    assert any(r.startswith(f"FAIL (jxs-hold) '{b}': its window line carries no hold_ms=") for r in rows), rows
    assert sum(r.startswith("NOTE (jxs-hold)") for r in rows) == len(_cam_names()) - 2, rows


def test_verify_with_the_switch_off_wants_hold_0(tmp_path):
    box = _strihs_with_cameras()[0]
    env = _boxes(tmp_path / "facts", [(box, f"{KEY}=on", f"{KEY}=off")])
    a = _cam_names()[0]
    rows = _cam_rows(tmp_path, [_cam_line("16:20:05.000", a, "27")], env=env)
    assert any(r.startswith(f"FAIL (jxs-hold) '{a}': hold_ms=27, not 0") for r in rows), rows


def test_verify_grades_no_camera_hold_on_a_stream_box(tmp_path):
    assert _cam_rows(tmp_path, [_cam_line("16:20:05.000", "JXS PGM src", "800")], box="stream-snv") == []


def test_verify_strih_runs_the_camera_hold_row_on_item_49():
    v = VERIFY_STRIH.read_text()
    assert v.count('strih_jxs_camera_hold_verify_row "$LOG"') == 1
    line = next(ln for ln in v.splitlines() if 'strih_jxs_verify_row "$LOG"' in ln)
    assert 'strih_jxs_camera_hold_verify_row "$LOG"' in line, line
    assert len(v.splitlines()) <= 1000


# --- the sender: vstack's switch, and camera-box's resolution per camera --------------------------------------

def test_the_resend_variables_and_counters_are_vstacks_own():
    o = vstack_src.read(OPTIONS_RS)
    assert 'pub const RESEND_HOLD_ENV: &str = "CAMERA_BOX_JXS_RESEND_HOLD_MS";' in o
    assert 'pub const RESEND_CAP_ENV: &str = "CAMERA_BOX_JXS_RESEND_CAP";' in o
    assert "pub const MAX_RESEND_PER_FRAME: u32 = 64;" in o
    s = vstack_src.read(SEND_RS)
    # since v1.9.25 the variables are read apart from their use (a saved config may replace the hold); since v2.4.2
    # EnvSettings::from_box reads them and env_settings hands it the process's environment
    def body(fn):
        start = s.index(f"pub fn {fn}(")
        return s[start:s.index("\n    }\n", start)]
    read = body("from_box")
    assert "env(RESEND_HOLD_ENV)" in read and "env(RESEND_CAP_ENV)" in read, read
    given = body("env_settings")
    assert "EnvSettings::from_box(" in given and "std::env::var(k).ok()" in given, given
    assert ".with_resend(resend_hold_ms, self.resend_cap)" in s
    link = vstack_src.read(LINK_RS)
    assert '"resend_requests={} resent={} resend_missed={} resend_capped={} resend_fails={}"' in link
    assert '"resend_requests=- resent=- resend_missed=- resend_capped=- resend_fails=-"' in link
    r = _bash('printf "%s %s %s\\n" "$CAMBOX_JXS_RESEND_HOLD_ENV" "$CAMBOX_JXS_RESEND_CAP_ENV" "$STRIH_JXS_RESEND_CAP"',
              libs=(CAMBOX_LIB,))
    assert r.stdout.split() == [HOLD, CAP, "64"], r.stdout


def test_every_camera_resolves_its_venue_strihs_camera_reserve():
    seen = set()
    for box in ("strih-snv", "strih-pp"):
        jc = _fact(box, "STRIH_JXS_CAMERAS")
        for n in _fact(box, "STRIH_CAMERAS").replace("none", "").split():
            seen.add(n)
            r = _bash('cambox_jxs_resend_hold "$1"', f"cam{n}", libs=(CAMBOX_LIB,))
            want = "27" if jc != "none" and any(e.startswith(f"{n}:") for e in jc.split()) else "none"
            assert r.returncode == 0 and r.stdout == want + "\n", (n, r.stdout, r.stderr)
    for n in sorted(set("1234567") - seen):  # on no strih (the joint layout's JOINT_OFF): no target, no reserve
        r = _bash('cambox_jxs_resend_hold "$1"', f"cam{n}", libs=(CAMBOX_LIB,))
        assert r.returncode == 0 and r.stdout == "none\n", (n, r.stdout)
    for bad in ("camx", "cam0", ""):
        assert _bash('cambox_jxs_resend_hold "$1"', bad, libs=(CAMBOX_LIB,)).returncode == 1, bad


def test_the_strih_switch_turns_its_cameras_off_and_a_pin_change_moves_them(tmp_path):
    box = _strihs_with_cameras()[0]
    n = _fact(box, "STRIH_JXS_CAMERAS").split()[0].split(":")[0]
    env = _boxes(tmp_path / "off", [(box, f"{KEY}=on", f"{KEY}=off")])
    assert _bash('cambox_jxs_resend_hold "$1"', f"cam{n}", libs=(CAMBOX_LIB,), env=env).stdout == "0\n"
    env = _boxes(tmp_path / "pin", [(box, "STRIH_JXS_CAMERA_PIN_MS=70", "STRIH_JXS_CAMERA_PIN_MS=100")])
    assert _bash('cambox_jxs_resend_hold "$1"', f"cam{n}", libs=(CAMBOX_LIB,), env=env).stdout == "57\n"
    r = _bash("strih_box_load \"$1\" >/dev/null\nstrih_jxs_camera_resend_hold", box, env=env)
    assert r.stdout == "57\n", "the strih and its camboxes read ONE reserve"


def test_the_cli_prints_the_reserve_and_the_program_carries_it():
    box = _strihs_with_cameras()[0]
    cam = "cam" + _fact(box, "STRIH_JXS_CAMERAS").split()[0].split(":")[0]
    r = subprocess.run(["bash", str(CAMBOX_LIB), "--resend-hold", cam], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout == "27\n", r.stderr
    r = subprocess.run(["bash", str(CAMBOX_LIB), "--apply-program", cam], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "_cjx_wanth=27" in r.stdout and "_cjx_wantc=64" in r.stdout, r.stderr


# --- the drop-in ------------------------------------------------------------------------------------------------

def _content(t, d="", h="", n="none"):
    return build(f'. "{CAMBOX_LIB}"\nprintf "%s\\n" "$(cambox_jxs_dropin_content "$1" "$2" "$3" "$4")"', t, d, h, n)


def test_a_camera_with_a_reserve_gets_exactly_the_two_resend_lines():
    base = _content(T)
    got = _content(T, "", "27")
    assert got.startswith(base.rstrip("\n") + "\n# issue 1553: ")
    assert got.endswith(f"\nEnvironment={HOLD}=27\nEnvironment={CAP}=64\n"), got
    assert got.count("\n") == base.count("\n") + 3
    jumbo_ = _content(T, "8972", "27")
    assert "CAMERA_BOX_JXS_DATAGRAM=8972" in jumbo_ and jumbo_.endswith(f"Environment={CAP}=64\n")


def test_no_reserve_keeps_the_issue_1387_and_1543_files_byte_for_byte():
    assert _content(T, "", "0") == _content(T) == _content(T, "", "none")
    assert _content(T, "8972", "0") == _content(T, "8972")


def test_a_bad_hold_is_refused():
    for bad in ("-1", "1001", "27ms", "027", "٢٧"):
        r = jumbo._bash('cambox_jxs_dropin_content "$1" "" "$2"', T, bad)
        assert r.returncode == 1 and r.stdout == "", bad
        r = jumbo._bash('cambox_jxs_dropin_install "" "$1" 1472 "$2"', T, bad,
                        env={"CAMBOX_JXS_DROPIN": "/nonexistent/x.conf"})
        assert r.returncode == 1 and "resend hold" in r.stderr, bad


def test_dropin_install_writes_the_resend_lines(tmp_path):
    path = tmp_path / "jxs.conf"
    r = jumbo._bash('cambox_jxs_dropin_install "" "$1" 1472 27', T, env={"CAMBOX_JXS_DROPIN": str(path)})
    assert r.returncode == 0 and "resend hold 27 ms cap 64" in r.stdout, r.stdout + r.stderr
    assert path.read_text() == _content(T, "", "27")


# --- verify-device (ay): the fake box with a live `jxs send:` journal --------------------------------------------

_INVOCATION = r'''
import os, sys
st = os.environ["FAKE_STATE"]
if sys.argv[1:] == ["show", "-p", "InvocationID", "--value", "vcapture"]:
    p = os.path.join(st, "invocation")
    print(open(p).read().strip() if os.path.exists(p) else "")
    sys.exit(0)
os.execv(os.path.join(os.path.dirname(sys.argv[0]), "systemctl-jumbo"), [sys.argv[0]] + sys.argv[1:])
'''

_JOURNALCTL = r'''
import os, sys
st = os.environ["FAKE_STATE"]
p = os.path.join(st, "journal")
inv = open(os.path.join(st, "invocation")).read().strip() if os.path.exists(os.path.join(st, "invocation")) else ""
if f"_SYSTEMD_INVOCATION_ID={inv}" in sys.argv and os.path.exists(p):
    sys.stdout.write(open(p).read())
'''


def _send_line(fields):
    return ("2026-12-09T15:00:00.000000Z  INFO camera_box_jxs::jxs_send::handoff: jxs send: fps=30.0 bpp=4 auto=on "
            "bpp_reason=- frames=150 slices=10350 bytes=5184000 dropped_busy=0 in_flight=1/2 "
            f"fec_sent=900 fec_repaired=0 slot_fills=0 probe_us_avg/max=-/- {fields} pace_credit_sends=- "
            "pace_restarts=- pace_late_us_max=- pace_train_bytes_max=- datagram=1472 jumbo=off jumbo_ups=0 "
            "jumbo_downs=0 jumbo_down=- probes=0/0 (issue 1387)\n")


def _box(tmp_path, etc=None, run=None, running=None, live=None):
    """jumbo's fake cambox + an InvocationID and a journal whose newest `jxs send:` line carries LIVE (None =
    no such line)."""
    box = jumbo._box(tmp_path, etc=etc, run=run, running=running)
    stub, state = box["stub"], box["state"]
    (stub / "systemctl").rename(stub / "systemctl-jumbo")
    for name, body in (("systemctl", _INVOCATION), ("journalctl", _JOURNALCTL)):
        (stub / name).unlink(missing_ok=True)
        (stub / name).write_text(f"#!{sys.executable}\n{body}")
        (stub / name).chmod(0o755)
    (state / "invocation").write_text("0123456789abcdef0123456789abcdef\n")
    lines = "INFO camera_box: Streaming: 30.0 fps emitted / 60.0 fps captured\n"
    if live is not None:
        lines = _send_line(LIVE_OFF) + lines + _send_line(live) + lines
    (state / "journal").write_text(lines)
    return box


def _verdict(block, want, wantd="", wanth=""):
    return jumbo._bash('cambox_jxs_verdict "$1" "$2" "$3" "$4"', block, want, wantd, wanth).stdout


TGT = f"CAMERA_BOX_JXS_TARGET={T}"
ON = [TGT, f"{HOLD}=27", f"{CAP}=64"]


def test_ay_passes_a_resending_camera_with_live_counters(tmp_path):
    box = _box(tmp_path, etc=_content(T, "", "27"), running=ON, live=LIVE_ON)
    block = jumbo._gather(box)
    assert f"JXS_LOADED_RHOLD=27\nJXS_LOADED_RCAP=64\n" in block and "JXS_RUNNING_RHOLD=27" in block, block
    assert f"JXS_SEND_RESEND={LIVE_ON}\n" in block, block
    assert _verdict(block, T, "1472", "27") == "ok\n"


def test_ay_fails_a_declared_resend_whose_live_counters_read_off(tmp_path):
    box = _box(tmp_path, etc=_content(T, "", "27"), running=ON, live=LIVE_OFF)
    v = _verdict(jumbo._gather(box), T, "1472", "27")
    assert "the sender does NOT resend although the hold 27 ms is declared" in v and v.count("FAIL:") == 1, v


def test_ay_fails_a_declared_resend_with_no_live_line(tmp_path):
    box = _box(tmp_path, etc=_content(T, "", "27"), running=ON, live=None)
    v = _verdict(jumbo._gather(box), T, "1472", "27")
    assert "no live 'jxs send:' status line read from this camera-box run (__NOLINE__)" in v, v
    (box["state"] / "invocation").unlink()
    v = _verdict(jumbo._gather(box), T, "1472", "27")
    assert "(__UNREAD__)" in v, v


def test_ay_fails_a_camera_provisioned_but_not_restarted_onto_the_resend(tmp_path):
    box = _box(tmp_path, etc=_content(T, "", "27"), running=[TGT], live=LIVE_OFF)
    v = _verdict(jumbo._gather(box), T, "1472", "27")
    assert (f"the running camera-box has {HOLD}=0 {CAP}=<unset>, not 27 64 -- it was not restarted onto the "
            "declared resend reserve") in v, v
    assert "the sender does NOT resend" in v, v
    box = _box(tmp_path / "b", etc=_content(T), running=[TGT], live=LIVE_OFF)
    v = _verdict(jumbo._gather(box), T, "1472", "27")
    assert "differs from the declared target" in v and f"loads {HOLD}=<unset> {CAP}=<unset>, not 27 64" in v, v


def test_ay_fails_a_hand_resend_on_a_camera_declared_off(tmp_path):
    box = _box(tmp_path, etc=_content(T), run=[f"{HOLD}=27"], running=[TGT, f"{HOLD}=27"], live=LIVE_ON)
    v = _verdict(jumbo._gather(box), T, "1472", "0")
    assert f"loads {HOLD}=27 {CAP}=<unset>, not 0 <unset>" in v, v
    assert f"has {HOLD}=27 {CAP}=<unset>, not 0 <unset>" in v, v
    assert "the sender resends although the venue strih declares the camera link's resend off" in v, v
    assert "a runtime drop-in sets CAMERA_BOX_JXS_TARGET or CAMERA_BOX_JXS_DATAGRAM or a resend variable" in v, v


def test_ay_resend_facets_fail_closed():
    base = f"JXS_DROPIN_SHA=x\nJXS_LOADED_READ=1\nJXS_LOADED={T}\nJXS_LOADED_DGRAM=\nJXS_RUNNING={T}\n" \
           "JXS_RUNNING_DGRAM=__NONE__\nJXS_RUNTIME_DROPINS=\n"
    v = _verdict(base, T, "1472", "27")
    assert f"the loaded camera-box {HOLD} / {CAP} were not read" in v, v
    assert f"the running camera-box's {HOLD} / {CAP} could not be read" in v, v
    assert "(not gathered)" in v, v
    assert _verdict(base, T, "1472", "unparsed").startswith("FAIL: no JPEG XS resend hold resolved")
    assert _verdict(base, T, "1472", "none").startswith("FAIL: no JPEG XS resend hold resolved")
    # a camera with no target is never graded on the resend (camera-box starts no sender without one)
    none = ("JXS_DROPIN_SHA=__ABSENT__\nJXS_LOADED_READ=1\nJXS_LOADED=\nJXS_LOADED_DGRAM=\n"
            "JXS_RUNNING=__NONE__\nJXS_RUNNING_DGRAM=__NONE__\nJXS_RUNTIME_DROPINS=\n")
    assert _verdict(none, "none", "1472", "27") == "ok\n"


def test_verify_device_ay_grades_the_declared_resend_and_documents_it():
    s = VERIFY.read_text()
    ay = s.find("\n# (ay) ")
    block = s[ay:s.find("\n# (", ay + 10)]
    assert 'JXS_WANTR="$(cambox_jxs_resend_hold "$CAMERA_NAME")" || JXS_WANTR=""' in block
    assert 'cambox_jxs_verdict "$JXS_BLOCK" "$JXS_WANT" "${JXS_WANTD:-unparsed}" "${JXS_WANTR:-unparsed}"' in block
    head = s[:s.find("set -euo pipefail")]
    usage = s[s.find("usage()"):]
    usage = usage[:usage.find("\nEOF")]
    for part in (head[head.find("#   (ay) "):head.find("#   (az) ")], usage[usage.find("(ay)"):usage.find("(az)")]):
        assert "issue 1553" in part.lower() and "jxs send:" in part, part


def test_the_ay_block_runs_with_the_live_counters_of_a_real_venue_camera(tmp_path):
    box_name = _strihs_with_cameras()[0]
    n, port = _fact(box_name, "STRIH_JXS_CAMERAS").split()[0].split(":")
    t = f"strih.lan:{port}"
    s = VERIFY.read_text()
    ay = s.find("\n# (ay) ")
    block = s[ay:s.find("\n# (", ay + 10)]
    prelude = ('ok() { echo "OK $1"; }\nfail() { echo "FAIL $1"; }\n'
               'ssh_box() { printf "%s" "$AY_BLOCK"; return "${AY_RC:-0}"; }\n' f"CAMERA_NAME=cam{n}\n")
    on = _box(tmp_path / "on", etc=_content(t, "", "27", box_name), running=[f"CAMERA_BOX_JXS_TARGET={t}", f"{HOLD}=27",
                                                                   f"{CAP}=64"], live=LIVE_ON)
    r = jumbo._bash(prelude + block, env={"AY_BLOCK": jumbo._gather(on)})
    assert r.returncode == 0 and r.stdout.startswith(f"OK JPEG XS link target {t}"), r.stdout + r.stderr
    assert "resend hold 27 ms, live counters on" in r.stdout, r.stdout
    off = _box(tmp_path / "off", etc=_content(t, "", "27", box_name), running=[f"CAMERA_BOX_JXS_TARGET={t}", f"{HOLD}=27",
                                                                     f"{CAP}=64"], live=LIVE_OFF)
    r = jumbo._bash(prelude + block, env={"AY_BLOCK": jumbo._gather(off)})
    assert r.stdout.startswith("FAIL JPEG XS link target:") and "does NOT resend" in r.stdout, r.stdout


# --- the live-box apply ------------------------------------------------------------------------------------------

def _program(box, t, d="", h=""):
    return build(f'. "{CAMBOX_LIB}"\ncambox_jxs_apply_program "$1" "$2" "$3"', t, d, h, env=box["env"])


def test_apply_puts_a_running_camera_on_the_resend_after_the_close_and_is_idempotent(tmp_path):
    box = _box(tmp_path, etc=_content(T), running=[TGT], live=LIVE_ON)
    r = run_text(box, _program(box, T, "", "27"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "resend hold+cap 27 64 (camera-box runs 0 -)" in r.stdout, r.stdout
    lines = log(box)
    ro = index(lines, "mount -o remount,ro /")
    restart = index(lines, "systemctl restart vcapture", ro)
    assert index(lines, "systemctl daemon-reload", ro) < restart
    assert starts_on_rw(lines) == [] and root(box) == "ro"
    assert f"restarted camera-box ({T} -> {T}) (datagram 1472 -> 1472) (resend hold+cap 0 - -> 27 64)" in r.stdout
    assert "resend hold+cap 27 64 (running 27 64)" in r.stdout and "READBACK" in r.stdout, r.stdout
    assert pathlib.Path(box["env"]["CAMBOX_JXS_DROPIN"]).read_text() == _content(T, "", "27")
    assert _verdict(jumbo._gather(box), T, "1472", "27") == "ok\n"
    (box["state"] / "log").write_text("")
    r = run_text(box, _program(box, T, "", "27"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stderr
    assert not any(ln.startswith(("mount", "systemctl restart")) for ln in log(box)), log(box)
    assert "not restarted" in r.stdout


def test_apply_takes_a_hand_resend_off_a_camera_declared_off(tmp_path):
    box = _box(tmp_path, etc=_content(T), run=[f"{HOLD}=27", "CAMERA_BOX_JXS_BPP=8"], running=[TGT, f"{HOLD}=27"])
    r = run_text(box, _program(box, T, "", "0"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    note = r.stdout.split("also sets")[1].split("\n")[0]
    assert "CAMERA_BOX_JXS_BPP=8" in note and HOLD not in note, note
    assert "(resend hold+cap 27 - -> 0 -)" in r.stdout, r.stdout
    assert _verdict(jumbo._gather(box), T, "1472", "0") == "ok\n"


def test_apply_refuses_a_bad_hold_and_a_none_camera_ignores_one(tmp_path):
    r = jumbo._bash('cambox_jxs_apply_program "$1" 1472 1001', T)
    assert r.returncode == 1 and r.stdout == "" and "resend hold" in r.stderr
    box = _box(tmp_path, running=["NDI_RUNTIME_DIR_V6=/usr/lib/ndi"])
    r = run_text(box, _program(box, "none", "", "27"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(ln.startswith("systemctl restart") for ln in log(box)), log(box)


# --- the callers -------------------------------------------------------------------------------------------------

def test_setup_device_resolves_the_reserve_before_any_write_and_writes_it_in_step7():
    s = SETUP.read_text()
    code = "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("#"))
    dgram = code.index('CAMBOX_JXS_DATAGRAM="$(cambox_jxs_datagram "$CAMERA_NAME")"')
    hold = code.index('CAMBOX_JXS_RESEND_HOLD="$(cambox_jxs_resend_hold "$CAMERA_NAME")"')
    assert dgram < hold < code.index("\nensure_root_writable\n")
    step7 = s[s.index("# STEP 7: Create systemd service"):s.index("# STEP 8")]
    assert 'cambox_jxs_dropin_install "" "$CAMBOX_JXS_TARGET" "$CAMBOX_JXS_DATAGRAM" "$CAMBOX_JXS_RESEND_HOLD"' in step7


def _burn_setenv(tmp_path, env_line):
    b = tmp_path / "bin"
    b.mkdir(exist_ok=True)
    (b / "systemctl").write_text(f"#!/bin/bash\nprintf '%s\\n' {json.dumps(env_line)}\n")
    (b / "systemctl").chmod(0o755)
    (b / "hostname").write_text("#!/bin/bash\necho cam3\n")
    (b / "hostname").chmod(0o755)
    return _bash('eval "$(cambox_jxs_burn_setenv_resolve_cmd)"; printf "[%s]" "$CAMBOX_JXS_BURN_SETENV"',
                 libs=(CAMSET, PROGRAM_INPUTS), env={"PATH": f"{b}:{os.environ['PATH']}"})


def test_the_burn_unit_resends_like_the_production_unit(tmp_path):
    r = _burn_setenv(tmp_path, f"CAMERA_BOX_JXS_TARGET={T} {HOLD}=27 {CAP}=64")
    assert r.stdout.endswith(f"[--setenv=CAMERA_BOX_JXS_TARGET={T} --setenv={HOLD}=27 --setenv={CAP}=64]"), r.stdout
    assert "the burn unit resends what the strih asks for (hold 27 ms" in r.stdout
    for line in (f"CAMERA_BOX_JXS_TARGET={T} {HOLD}=0", f"CAMERA_BOX_JXS_TARGET={T} {HOLD}=2x", f"{HOLD}=27"):
        r = _burn_setenv(tmp_path, line)
        assert "RESEND" not in r.stdout.rsplit("[", 1)[1], (line, r.stdout)


def test_apply_restarts_a_camera_whose_running_program_lacks_the_strih_name_and_only_once(tmp_path):
    # issue 1599 / vstack#98: vcapture reads CAMERA_BOX_JXS_TARGET_NAME at its start; the PP cameras kept running
    # without it after the drop-in was written (18.12.2026), so the apply restarts on the name alone too
    box = _box(tmp_path, etc=_content(T, "", "27"), running=[TGT, f"{HOLD}=27", f"{CAP}=64"], live=LIVE_ON)
    prog = build(f'. "{CAMBOX_LIB}"\ncambox_jxs_apply_program "$1" "$2" "$3" "$4"', T, "", "27", "strih-snv",
                 env=box["env"])
    r = run_text(box, prog, strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "(target name __NONE__ -> strih-snv)" in r.stdout, r.stdout
    assert "CAMERA_BOX_JXS_TARGET_NAME=strih-snv" in pathlib.Path(box["env"]["CAMBOX_JXS_DROPIN"]).read_text()
    (box["state"] / "log").write_text("")
    r = run_text(box, prog, strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0 and "already runs the declared target -- not restarted" in r.stdout, r.stdout + r.stderr
    assert not any(ln.startswith("systemctl restart") for ln in log(box))
