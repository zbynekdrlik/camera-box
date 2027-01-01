"""Issue 1553: a pass of `genlock-lock-alert-watchdog` stays bounded: its decider runs under a named
timeout, so a hung call is a skipped read and never a pass that nobody ends. (Its timer is gone, issue 1642; the
handover check still runs the script.)"""
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
GENLOCK = SCRIPTS / "genlock-lock-alert-watchdog.sh"


def test_genlock_lock_bounds_its_decide_call():
    s = GENLOCK.read_text()
    assert 'timeout "$DECIDE_TIMEOUT" python3 "$DECIDE" analyze' in s
