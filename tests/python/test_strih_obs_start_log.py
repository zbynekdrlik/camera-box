"""Issue 1615 (found 16.12.2026): the OBS launcher's log lives in RAM (/tmp) and was only ever appended to: 465 MB on
strih-snv after three days. Each OBS start keeps the end of the previous session in .prev and begins a new log."""
import pathlib
import subprocess

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "strih-obs-start.sh"


def _rotate(log):
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; strih_obs_log_rotate "$2"', "h", str(SCRIPT), str(log)],
                          capture_output=True, text=True, timeout=30)


def test_a_long_log_keeps_its_end_and_starts_again(tmp_path):
    log = tmp_path / "obs.log"
    log.write_bytes(b"old\n" * 3_000_000 + b"the last line\n")
    assert _rotate(log).returncode == 0
    prev = tmp_path / "obs.log.prev"
    assert log.read_bytes() == b"" and prev.stat().st_size == 5 * 1024 * 1024
    assert prev.read_bytes().endswith(b"the last line\n")


def test_no_log_yet_is_fine(tmp_path):
    assert _rotate(tmp_path / "obs.log").returncode == 0
    assert list(tmp_path.iterdir()) == []


def test_the_launcher_rotates_only_when_no_obs_runs():
    """A second start beside a running OBS must not cut that session's log."""
    flow = SCRIPT.read_text().split("--- source-guard", 1)[1]
    assert flow.index("pgrep -x obs") < flow.index('strih_obs_log_rotate "$LOG"') < flow.index("SESSION_ENV=")
