"""issue 1580 (owner 7.12.2026): camera-box manages the rig -- a waiting camera-box run is first in line.

7.12.2026: twice a foreign HTTP holder (restreamer 19:39:09, then restreamer 21:02:31) took the rig
seconds after it went free, while camera-box's release E2E had been waiting 10-30 min; both E2E runs
timed out without a test. The gate now keeps a queue ticket beside the lease while it waits, and the
HTTP acquire refuses every other repo while that ticket is fresh.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "scripts")
sys.path.insert(0, SCRIPTS)

import rig_lease_queue as rlq  # noqa: E402
import rig_lease_write as rlw  # noqa: E402

NOW = datetime(2026, 12, 7, 20, 2, 31, tzinfo=timezone.utc)
CB = dict(repo="zbynekdrlik/camera-box", run_id="47904353395",
          run_url="https://github.com/zbynekdrlik/camera-box/actions/runs/47904353395", job="full-path")


def _body(**over):
    body = {"repo": "zbynekdrlik/restreamer", "run_id": "47863950221",
            "run_url": "https://github.com/zbynekdrlik/restreamer/actions/runs/47863950221",
            "job": "e2e-fb-push-stream-lan", "expected_secs": 2700}
    body.update(over)
    return body


def test_the_ticket_lives_beside_the_lease_never_inside_it(tmp_path):
    lease = tmp_path / "rig-lease"
    rlq.beat(str(lease), now=NOW, **CB)
    assert not lease.exists(), "the lease dir's existence is held=true; the queue must not create it"
    assert rlq.queue_path(str(lease)) == str(tmp_path / "rig-lease-queue.json")


def test_a_fresh_ticket_is_the_waiter_and_a_stale_one_is_not(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlq.beat(lease, now=NOW, **CB)
    w = rlq.waiter(lease, NOW + timedelta(seconds=rlq.FRESH_S - 1))
    assert w["repo"] == CB["repo"] and w["run_id"] == CB["run_id"]
    assert rlq.waiter(lease, NOW + timedelta(seconds=rlq.FRESH_S + 1)) is None


def test_a_beat_keeps_the_first_since_of_the_same_run(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlq.beat(lease, now=NOW, **CB)
    rlq.beat(lease, now=NOW + timedelta(minutes=5), **CB)
    w = rlq.waiter(lease, NOW + timedelta(minutes=5))
    assert w["since"] == "2026-12-07T20:02:31Z"


def test_clear_removes_only_its_own_ticket(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlq.beat(lease, now=NOW, **CB)
    rlq.clear(lease, "someone-else")
    assert rlq.waiter(lease, NOW) is not None
    rlq.clear(lease, CB["run_id"])
    assert rlq.waiter(lease, NOW) is None


def test_an_unreadable_ticket_is_no_waiter(tmp_path):
    lease = str(tmp_path / "rig-lease")
    with open(rlq.queue_path(lease), "w") as f:
        f.write("{not json")
    assert rlq.waiter(lease, NOW) is None


def test_a_foreign_http_acquire_is_refused_while_camera_box_waits(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlq.beat(lease, now=datetime.now(timezone.utc), **CB)
    reply = rlw.acquire(lease, _body(), 5400)
    assert reply.status == 409 and reply.payload["acquired"] is False
    assert reply.payload["queued"]["repo"] == CB["repo"]
    assert not os.path.exists(lease), "a refused acquire must not take the lease"


def test_the_free_rig_goes_to_a_foreign_acquire_when_nobody_waits(tmp_path):
    lease = str(tmp_path / "rig-lease")
    reply = rlw.acquire(lease, _body(), 5400)
    assert reply.status == 200 and reply.payload["acquired"] is True


def test_the_cli_beats_and_clears(tmp_path):
    lease = str(tmp_path / "rig-lease")
    cli = os.path.join(SCRIPTS, "rig_lease_queue.py")
    subprocess.run([sys.executable, cli, "beat", lease, CB["repo"], CB["run_id"], CB["run_url"], CB["job"]],
                   check=True)
    data = json.loads(open(rlq.queue_path(lease)).read())
    assert data["run_id"] == CB["run_id"]
    subprocess.run([sys.executable, cli, "clear", lease, CB["run_id"]], check=True)
    assert not os.path.exists(rlq.queue_path(lease))


def test_the_gate_beats_the_ticket_while_it_waits_and_clears_it_once_it_holds():
    gate = open(os.path.join(SCRIPTS, "rig-busy-gate.sh")).read()
    body = gate.split("rig_lease_acquire_or_wait() {", 1)[1].split("\n}\n", 1)[0]
    beat = body.find("rig_lease_queue.py\" beat")
    wait = body.find("-- waiting...")
    # the function's own comment names the sleep earlier, so look for the wait sleep after the beat
    assert 0 <= wait < beat < body.find('sleep "$SLEEP_SECS"', beat), "beat before every wait sleep"
    held = body.find('if [ "$acquire_rc" -eq 0 ]; then')
    assert held >= 0 and body.find("rig_lease_queue.py\" clear", held) < body.find("return 0", held)
