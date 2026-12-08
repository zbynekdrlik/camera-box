"""issue 1553 (finding 7521634550; owner rule 30.11.2026, vstack#38 rollout 1.12.2026: R = 33 ms on both
ends) -- the strih -> stream JPEG XS program link's resend reserve, from the box FACTS.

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

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BASELINE = SCRIPTS / "lib" / "obs-box-baseline.sh"
FACTS_DIR = SCRIPTS / "strih-boxes"
VERIFY_LIB = SCRIPTS / "lib" / "strih-jxs-verify.sh"
LIVE_OUTPUT = ('{"enabled": true, "jxs_target": "10.77.9.204:7100", "jxs_stream_id": 100, "jxs_bpp_min": 0, '
               '"jxs_bpp_max": 0, "jxs_cores": "", "jxs_pace_mbps": 0}\n')
STRIHS, STREAMS = ("strih-snv", "strih-pp"), ("stream-snv", "stream-pp")
OUT_KEYS = ("STRIH_JXS_OUTPUT_RESEND_HOLD_MS", "STRIH_JXS_OUTPUT_RESEND_CAP")
PGM_KEY = "STRIH_JXS_PROGRAM_HOLD_MS"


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


# --- the facts ----------------------------------------------------------------------------------------

def test_the_strih_boxes_declare_the_33_ms_sender_reserve_with_the_vstack_default_cap():
    for box in STRIHS:
        assert (_fact(box, OUT_KEYS[0]), _fact(box, OUT_KEYS[1])) == ("33", "64"), box
        assert _fact(box, PGM_KEY) == "none", box


def test_the_stream_boxes_declare_the_33_ms_receiver_hold():
    for box in STREAMS:
        assert _fact(box, PGM_KEY) == "33", box
        for key in OUT_KEYS:
            assert _fact(box, key) == "none", (box, key)


def test_every_fact_file_still_loads_and_lists_the_new_facts():
    r = _bash("strih_box_fact_keys")
    keys = r.stdout.split()
    for key in OUT_KEYS + (PGM_KEY,):
        assert key in keys, key
    for box in STRIHS + STREAMS:
        r = _bash('strih_box_load "$1"\nfor k in "$2" "$3" "$4"; do strih_box_fact "$k"; done', box, *OUT_KEYS,
                  PGM_KEY)
        assert r.returncode == 0, (box, r.stderr)


@pytest.mark.parametrize("args, ok, why", [
    (("strih", "33", "64", "none", "none"), True, ""),
    (("strih", "0", "0", "none", "none"), True, ""),
    (("strih", "1000", "4096", "none", "none"), True, ""),
    (("strih", "none", "none", "none", "none"), True, ""),
    (("stream", "none", "none", "33", "7100"), True, ""),
    (("stream", "none", "none", "none", "none"), True, ""),
    (("strih", "1001", "64", "none", "none"), False, "STRIH_JXS_OUTPUT_RESEND_HOLD_MS"),
    (("strih", "033", "64", "none", "none"), False, "STRIH_JXS_OUTPUT_RESEND_HOLD_MS"),
    (("strih", "33", "4097", "none", "none"), False, "STRIH_JXS_OUTPUT_RESEND_CAP"),
    (("strih", "33", "none", "none", "none"), False, "STRIH_JXS_OUTPUT_RESEND_CAP"),
    (("strih", "none", "64", "none", "none"), False, "must be none while STRIH_JXS_OUTPUT_RESEND_HOLD_MS"),
    (("stream", "33", "64", "33", "7100"), False, "none on the stream role"),
    (("strih", "33", "64", "33", "none"), False, "STRIH_JXS_PROGRAM_HOLD_MS"),
    (("stream", "none", "none", "33", "none"), False, "must be none while STRIH_JXS_PROGRAM_PORT"),
    (("stream", "none", "none", "none", "7100"), False, "STRIH_JXS_PROGRAM_HOLD_MS"),
    (("stream", "none", "none", "1001", "7100"), False, "STRIH_JXS_PROGRAM_HOLD_MS"),
    (("stream", "none", "none", "٣٣", "7100"), False, "STRIH_JXS_PROGRAM_HOLD_MS"),
])
def test_the_resend_facts_validator(args, ok, why):
    r = _bash('strih_box_jxs_resend_facts_ok "$1" "$2" "$3" "$4" "$5" "T: "', *args,
              env={"LC_ALL": "C.UTF-8"})
    assert (r.returncode == 0) == ok, (args, r.stderr)
    if why:
        assert why in r.stderr, r.stderr


def test_a_fact_file_with_a_bad_resend_fact_refuses_to_load(tmp_path):
    for f in FACTS_DIR.glob("*.env"):
        (tmp_path / f.name).write_text(f.read_text())
    p = tmp_path / "strih-snv.env"
    p.write_text(p.read_text().replace(f"{OUT_KEYS[0]}=33", f"{OUT_KEYS[0]}=5000"))
    r = _bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(tmp_path)})
    assert r.returncode != 0 and OUT_KEYS[0] in r.stderr, r.stderr


# --- the seed manifest: jxs_hold_ms on the program input only ------------------------------------------

def _manifest(box):
    r = _bash('strih_box_load "$1"\nstrih_jxs_seed_manifest_json', box)
    assert r.returncode == 0, r.stderr
    return oji.parse_manifest(r.stdout)


def test_the_program_input_holds_33_ms_for_the_senders_resends():
    for box in STREAMS:
        (s,) = _manifest(box)
        assert s.name == "JXS PGM src" and s.settings["jxs_hold_ms"] == 33, (box, s.settings)


def test_the_camera_inputs_hold_nothing():
    specs = _manifest("strih-snv")
    assert specs and {s.settings["jxs_hold_ms"] for s in specs} == {0}


def test_the_seeder_declares_jxs_hold_ms_an_integer_setting():
    assert "jxs_hold_ms" in oji.INT_KEYS
    eff = {"jxs_port": 7100, "jxs_camera": 100, "jxs_max_bpp": 0, "genlock_latency_ms_src": 893,
           "genlock_fifo": True, "genlock_grid": False, "jxs_hold_ms": 0}
    want = dict(eff, jxs_hold_ms=33)
    assert oji.setting_diffs(eff, want) == [("jxs_hold_ms", 0, 33)]


# --- the sender's settings file ------------------------------------------------------------------------

def test_the_render_writes_the_resend_keys_and_keeps_the_operators(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text('{"jxs_pace_mbps": 900, "x": 1, "resend_hold_ms": 0}')
    out = json.loads(_bash('strih_jxs_output_render "$1" 10.77.9.204:7100 100 "" "" 33 64', f).stdout)
    assert out["resend_hold_ms"] == 33 and out["resend_cap"] == 64
    assert out["jxs_pace_mbps"] == 900 and out["x"] == 1 and out["enabled"] is True


def test_the_render_without_resend_facts_leaves_the_file_as_before(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT)
    assert _bash('strih_jxs_output_render "$1" 10.77.9.204:7100 100', f).stdout == LIVE_OUTPUT
    r = _bash('strih_jxs_output_render "$1" 10.77.9.204:7100 100 "" "" none none', f)
    assert r.stdout == LIVE_OUTPUT, r.stderr


def test_disable_mode_does_not_write_the_resend_keys(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT)
    out = json.loads(_bash('strih_jxs_output_render "$1" none 0 disable "" 33 64', f).stdout)
    assert out["enabled"] is False and "resend_hold_ms" not in out and "resend_cap" not in out


def _seams(tmp_path):
    return {"STRIH_JXS_SEED_MANIFEST": str(tmp_path / "opt" / "jxs-seed.json"),
            "STRIH_JXS_SEEDER_BIN": str(tmp_path / "bin" / "obs_jxs_inputs.py"),
            "STRIH_JXS_OBS_MASK_FILE": str(tmp_path / "etc" / "strih-isolated-cpus.conf")}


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
    assert (d["resend_hold_ms"], d["resend_cap"]) == (33, 64), d
    assert d["jxs_target"] == "10.77.9.204:7100"
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0 and "written" not in r.stdout, r.stdout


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
    out = _resend_row(tmp_path, LIVE_OUTPUT.replace("}", ', "resend_hold_ms": 0, "resend_cap": 64}'))
    assert out.startswith("FAIL (jxs-resend)"), out


def test_verify_passes_the_declared_sender_reserve(tmp_path):
    out = _resend_row(tmp_path, LIVE_OUTPUT.replace("}", ', "resend_hold_ms": 33, "resend_cap": 64}'))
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
    out = _hold_row(tmp_path, [_pgm_line("16:20:00.000", "33"), _pgm_line("16:20:05.000", "0")])
    assert out.startswith("FAIL (jxs-hold)") and "hold_ms=0" in out and "33" in out, out


def test_verify_passes_the_live_program_input_at_the_declared_hold(tmp_path):
    out = _hold_row(tmp_path, [_pgm_line("16:20:00.000", "0"), _pgm_line("16:20:05.000", "33")])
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


def test_verify_strih_runs_the_hold_row_with_the_box_fact():
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert 'strih_jxs_hold_verify_row "$LOG" "$(strih_box_fact STRIH_JXS_PROGRAM_HOLD_MS' in v
