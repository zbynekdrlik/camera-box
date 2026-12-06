"""Issue 1569 (E2E 46748270415 attempt 2): ONE guard read timed out on the dev1 -> strih-snv path
(`reason=unreachable: ... timed out`) between two clean reads 25 s apart, and the issue-1421 watch
stopped the whole run as if foreign audio were on the program. The sampler latches a FOREIGN window
for 30 s, so a clean read at most ~25 s after the previous clean one proves the gap clean (the guard's
own contract). A transport miss is therefore resolved by the next clean read inside that gap; any
FOREIGN, a sampler UNKNOWN, a stale reading, or a gap longer than the bound still fails the run."""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "e2e-program-audio.sh"

LINES = {
    "ok": ("program-audio verdict=MEASUREMENT rms=-27.2 outside_band=14.0% age=0.4 markers=8 chain=8", 0),
    "net": ("program-audio verdict=UNKNOWN rms=- outside_band=-% age=- markers=- chain=- "
            "reason=unreachable: http://10.77.9.202:8891/program-audio.json: timed out", 2),
    "http": ("program-audio verdict=UNKNOWN rms=- outside_band=-% age=- markers=- chain=- "
             "reason=broken HTTP response from http://10.77.9.202:8891/program-audio.json: x", 2),
    "stale": ("program-audio verdict=UNKNOWN rms=-27.2 outside_band=14.0% age=31.0 markers=8 chain=8 "
              "reason=stale: age 31.0 s > 10.0 s", 2),
    "foreign": ("program-audio verdict=FOREIGN rms=-15.0 outside_band=90.0% age=0.4 markers=0 chain=0", 1),
}


def _fakes(tmp_path, seq, poll="0.2", max_gap_ms=None):
    s = tmp_path / "seq"
    s.write_text("\n".join(seq) + "\n")
    calls = tmp_path / "calls"
    guard = tmp_path / "guard"
    cases = "".join(f'  {k}) echo "{line}"; exit {rc};;\n' for k, (line, rc) in LINES.items())
    guard.write_text(
        "#!/usr/bin/env bash\n"
        f'n=$(wc -l < "{calls}" 2>/dev/null || echo 0)\n'
        f'echo x >> "{calls}"\n'
        f'c=$(sed -n "$((n + 1))p" "{s}"); [ -n "$c" ] || c=$(tail -n 1 "{s}")\n'
        'case "$c" in\n' + cases + "esac\n")
    inv = tmp_path / "inventory"
    inv.write_text("#!/usr/bin/env bash\necho \"INVENTORY host=$1\"\n")
    for f in (guard, inv):
        f.chmod(0o755)
    env = dict(os.environ, E2E_PROGRAM_AUDIO_GUARD_CMD=str(guard), E2E_PROGRAM_AUDIO_INVENTORY_CMD=str(inv),
               E2E_PROGRAM_AUDIO_POLL_S=poll, E2E_PROGRAM_AUDIO_RETRY_S="0.1")
    if max_gap_ms is not None:
        env["E2E_PROGRAM_AUDIO_MAX_GAP_MS"] = str(max_gap_ms)
    return env


def _watch(tmp_path, env, run_s):
    d = tmp_path / "run"
    d.mkdir()
    script = ('set -euo pipefail\n. "$1"\nshift\n'
              f'e2e_program_audio_watch_start "$1" "$2"; sleep {run_s}\n'
              'if e2e_program_audio_watch_stop "$1" stream-host "$2"; then echo PASSED; else echo "RC=$?"; fi\n')
    r = subprocess.run(["bash", "-c", script, "h", str(LIB), str(REPO / "scripts"), str(d)],
                       capture_output=True, text=True, env=env, timeout=60)
    return r, (d / "program-audio-watch.log").read_text()


def test_one_unreachable_read_between_clean_reads_does_not_stop_the_run(tmp_path):
    env = _fakes(tmp_path, ["ok", "ok", "net", "ok"])
    r, log = _watch(tmp_path, env, 1.5)
    assert "PASSED" in r.stdout, r.stdout + r.stderr
    assert "INVENTORY" not in r.stdout + r.stderr
    assert "reason=unreachable" in log, log
    assert "bridged" in log, "the resolved miss must be named in the watch log"


def test_a_broken_http_response_is_a_transport_miss_too(tmp_path):
    env = _fakes(tmp_path, ["ok", "http", "ok"])
    r, _ = _watch(tmp_path, env, 1.2)
    assert "PASSED" in r.stdout, r.stdout + r.stderr


def test_misses_longer_than_the_latch_bound_still_stop_the_run(tmp_path):
    env = _fakes(tmp_path, ["ok", "net", "net", "net", "net", "net", "net", "net", "net", "ok"],
                 max_gap_ms=500)
    r, _ = _watch(tmp_path, env, 3.0)
    assert "RC=1" in r.stdout, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "reason=unreachable" in out and "INVENTORY host=stream-host" in out


def test_a_stale_reading_still_stops_the_run_at_once(tmp_path):
    env = _fakes(tmp_path, ["ok", "stale", "ok"])
    r, _ = _watch(tmp_path, env, 1.2)
    assert "RC=1" in r.stdout and "reason=stale" in r.stdout + r.stderr, r.stdout + r.stderr


def test_foreign_after_a_miss_still_stops_the_run(tmp_path):
    env = _fakes(tmp_path, ["ok", "net", "foreign", "ok"])
    r, _ = _watch(tmp_path, env, 1.2)
    assert "RC=1" in r.stdout and "verdict=FOREIGN" in r.stdout + r.stderr, r.stdout + r.stderr


def test_an_unreachable_final_read_is_retried_inside_the_bound(tmp_path):
    # the loop polls once (huge interval); the final read misses once, its retry is clean
    env = _fakes(tmp_path, ["ok", "net", "ok"], poll="30")
    r, log = _watch(tmp_path, env, 0.5)
    assert "PASSED" in r.stdout, r.stdout + r.stderr + log


def test_a_final_read_that_never_comes_back_fails(tmp_path):
    env = _fakes(tmp_path, ["ok", "net"], poll="30", max_gap_ms=600)
    r, _ = _watch(tmp_path, env, 0.3)
    assert "RC=1" in r.stdout and "reason=unreachable" in r.stdout + r.stderr, r.stdout + r.stderr
