"""issue 1629: the periodic NIC-IRQ check is parked in EVENT mode and in the E2E's recording window.

The real lib runs against a fake `sshpass` whose fake box keeps the timer's state in a file and logs every
systemctl call; the wiring tests read the two callers.
"""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "irq-check-park.sh"
UNIT = "strih-nic-irq-rebalance-check"

# `sshpass -e ssh ... user@host <command>`: 10.0.0.9 is unreachable; anything else runs the command with a
# fake sudo + systemctl whose timer state is $BOX/<host>.
_SSHPASS = r'''#!/usr/bin/env bash
cmd="${!#}"; host="${*: -2:1}"; export BOXFILE="$BOX/${host#*@}"
case "$host" in *@10.0.0.9) echo "ssh: connect to host 10.0.0.9 port 22: No route to host" >&2; exit 255 ;; esac
exec bash -c "$cmd"
'''
_SUDO = '#!/usr/bin/env bash\nread -r _\nshift 3\nexec "$@"\n'
_SYSTEMCTL = r'''#!/usr/bin/env bash
[ "$1" = is-active ] || echo "${BOXFILE##*/} $*" >> "$BOX/log"
case "$1 $2" in
  "stop "*.timer) [ -n "${STUCK:-}" ] || echo inactive > "$BOXFILE" ;;
  "start "*.timer) [ -n "${STUCK:-}" ] || echo active > "$BOXFILE" ;;
  "is-active "*) s="$(cat "$BOXFILE")"; echo "$s"; [ "$s" = active ] ;;
esac
'''


def _run(tmp_path, call, state="active", **env):
    fbin = tmp_path / "bin"
    fbin.mkdir()
    for name, text in (("sshpass", _SSHPASS), ("sudo", _SUDO), ("systemctl", _SYSTEMCTL)):
        (fbin / name).write_text(text)
        (fbin / name).chmod(0o755)
    for host in ("10.0.0.1", "10.0.0.2"):
        (tmp_path / host).write_text(state + "\n")
    out = subprocess.run(["bash", "-c", f'set -euo pipefail; . "{LIB}"; {call}'], text=True, capture_output=True,
                         env={"PATH": f"{fbin}:{os.environ['PATH']}", "BOX": str(tmp_path), **env})
    log = tmp_path / "log"
    return out, (log.read_text().splitlines() if log.exists() else [])


def test_park_checks_once_then_stops_the_timer_on_every_box(tmp_path):
    out, log = _run(tmp_path, "irq_check_park 10.0.0.1 10.0.0.2")
    assert out.returncode == 0, out.stderr
    assert log == [f"{h} {a}" for h in ("10.0.0.1", "10.0.0.2")
                   for a in (f"start {UNIT}.service", f"stop {UNIT}.timer")]
    assert out.stdout.count("timer inactive") == 2


def test_rearm_starts_the_timer_and_reads_it_back(tmp_path):
    out, log = _run(tmp_path, "irq_check_rearm 10.0.0.1", state="inactive")
    assert out.returncode == 0, out.stderr
    assert log == [f"10.0.0.1 start {UNIT}.timer"] and "timer active" in out.stdout


def test_a_box_that_does_not_read_back_is_loud_and_the_rest_still_run(tmp_path):
    out, log = _run(tmp_path, "irq_check_rearm 10.0.0.9 10.0.0.1", state="inactive")
    assert out.returncode == 1
    assert "10.0.0.9" in out.stderr and "No route to host" in out.stderr
    assert log == [f"10.0.0.1 start {UNIT}.timer"]


def test_a_timer_that_stays_active_fails_the_park(tmp_path):
    out, _ = _run(tmp_path, "irq_check_park 10.0.0.1", STUCK="1")
    assert out.returncode == 1 and "want 'inactive'" in out.stderr


def test_the_password_is_never_an_argument():
    assert "sshpass -e" in LIB.read_text() and "sshpass -p" not in LIB.read_text()


def test_the_callers_park_and_rearm():
    rig = (REPO / "scripts/rig-mode.sh").read_text()
    e2e = (REPO / "scripts/recording-e2e.sh").read_text()
    for text in (rig, e2e):
        assert '/lib/irq-check-park.sh"' in text
    event = rig[rig.index("\ndo_event()"):]
    test = rig[rig.index("\ndo_test()"):rig.index("\ndo_event()")]
    assert 'irq_check_park "$STRIH_IP" "$STREAM_IP"' in event
    assert 'irq_check_rearm "$STRIH_IP" "$STREAM_IP"' in test
    # the E2E parks before its first StartRecord, and only what it parked is started again
    park = e2e.index('irq_check_park "$STRIH" "$STREAM"')
    assert park < e2e.index('--action start\nSTRIH_RECORDING_STARTED=1')
    assert e2e.rindex("IRQ_CHECK_PARKED=1", 0, park) > e2e.index("trap cleanup EXIT")
    cleanup = e2e[e2e.index("\ncleanup() {"):e2e.index("trap cleanup EXIT")]
    assert 'if [ "${IRQ_CHECK_PARKED:-0}" = 1 ]; then irq_check_rearm "$STRIH" "$STREAM"' in cleanup
