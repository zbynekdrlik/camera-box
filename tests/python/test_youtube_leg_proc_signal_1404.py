"""Issue 1404: the YouTube-leg tool handles ONE stop signal; a repeat while it is stopping is ignored.

The remote step runs as `timeout -k 30 <bound> nice -n 10 <tool>`, and the stage cleanup TERMs the group
timeout leads. GNU timeout (not --foreground) relays the TERM it got to its child AND to its whole group, so
the tool can get the signal two or three times. Signals merge only while one is still pending: once the
handler has started, a repeat runs it again in the middle of the first exit. Main CI 49455685869 read that
as the fake tool's handler running twice. The real handler must kill the child groups once and let the
first SystemExit unwind undisturbed.
"""
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import youtube_leg_proc as P  # noqa: E402


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(P, "_STOPPING", False)
    monkeypatch.setattr(P, "_ACTIVE", set())
    killed = []
    monkeypatch.setattr(P, "_kill_group", lambda pgid: killed.append(pgid) or True)
    return killed


def test_the_first_signal_kills_every_group_and_exits(fresh):
    P._ACTIVE.update({101, 202})
    with pytest.raises(SystemExit) as e:
        P._on_signal(signal.SIGTERM, None)
    assert e.value.code == 128 + signal.SIGTERM
    assert sorted(fresh) == [101, 202] and P._STOPPING


def test_a_repeated_signal_while_stopping_neither_raises_nor_kills_again(fresh):
    P._ACTIVE.update({101})
    with pytest.raises(SystemExit):
        P._on_signal(signal.SIGTERM, None)
    P._ACTIVE.add(303)                      # a child the handler of the repeat must not touch
    assert P._on_signal(signal.SIGTERM, None) is None
    assert P._on_signal(signal.SIGINT, None) is None
    assert fresh == [101]


def test_a_real_process_handles_a_burst_of_terms_once(tmp_path):
    """Three TERMs sent back to back to a real process whose kill pass is slow (0.3 s): the kill pass
    runs once, one "stopped by signal" line, exit 143."""
    marks = tmp_path / "killed"
    prog = tmp_path / "prog.py"
    prog.write_text(
        "import sys, time\n"
        "sys.path.insert(0, %r)\n"
        "import youtube_leg_proc as P\n"
        "def slow_kill(pgid):\n"
        "    open(%r, 'a').write(str(pgid) + '\\n')\n"
        "    time.sleep(0.3)\n"
        "    return True\n"
        "P._kill_group = slow_kill\n"
        "P._ACTIVE.add(4242)\n"
        "P.install_cleanup()\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n" % (str(Path(P.__file__).parent), str(marks)))
    p = subprocess.Popen([sys.executable, str(prog)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ready"
    p.send_signal(signal.SIGTERM)
    time.sleep(0.1)                          # the first kill pass is running
    p.send_signal(signal.SIGTERM)
    p.send_signal(signal.SIGTERM)
    _, err = p.communicate(timeout=20)
    assert p.returncode == 128 + signal.SIGTERM, err
    assert marks.read_text() == "4242\n", marks.read_text()
    assert err.count("stopped by signal") == 1, err
