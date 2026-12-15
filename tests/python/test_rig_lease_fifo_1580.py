"""issue 1580 (owner 7.12.2026): a waiting acquirer holds a FIFO ticket; the head gets the free rig.

7.12.2026 19:39:09: restreamer's HTTP acquire took the rig the second songplayer released it, ahead of
a camera-box run that had waited since ~19:29 -- whoever polled first won. Now every acquirer that
cannot take the rig holds a ticket in `<lease dir>-queue.json` (beaten by its own retries, stale after
FRESH_S), a camera-box gate ticket goes to the head, and the HTTP acquire lets only the head through.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
LIB = SCRIPTS / "lib" / "rig-lease.sh"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rig_lease_queue as rlq  # noqa: E402
import rig_lease_state as rls  # noqa: E402
import rig_lease_write as rlw  # noqa: E402

CB = dict(repo="zbynekdrlik/camera-box", run_id="47904353395",
          run_url="https://github.com/zbynekdrlik/camera-box/actions/runs/47904353395", job="full-path")


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _body(repo, run_id, job="e2e", hold=900):
    return {"repo": repo, "run_id": run_id, "run_url": f"https://github.com/{repo}/actions/runs/{run_id}",
            "job": job, "max_hold_s": hold, "reason": f"{job} of {repo}"}


RS = ("zbynekdrlik/restreamer", "101")
SP = ("zbynekdrlik/songplayer", "202")


def _bash(lease, script, *args):
    env = dict(os.environ, RIG_LEASE_DIR=str(lease))
    return subprocess.run(["bash", "-c", 'set -uo pipefail; . "$0"; ' + script, str(LIB), *args],
                          capture_output=True, text=True, env=env, timeout=60)


def _hold_by_camera_box(lease):
    r = _bash(lease, 'rig_lease_acquire "$@"', "zbynekdrlik/camera-box", "555", "https://x", "full-path-e2e",
              "2099-01-01T00:00:00Z")
    assert "RIG_LEASE_ACQUIRED" in r.stdout, r.stderr


def _free(lease):
    r = _bash(lease, 'rig_lease_release "$@"', "555")
    assert r.returncode == 0 and not lease.exists(), r.stderr


def test_two_waiting_acquirers_get_the_rig_in_the_order_they_asked(tmp_path):
    lease = tmp_path / "rig-lease"
    _hold_by_camera_box(lease)
    first = rlw.acquire(str(lease), _body(*RS), 5400)
    second = rlw.acquire(str(lease), _body(*SP), 5400)
    assert first.status == second.status == 409
    assert first.payload["queue_position"] == 1 and second.payload["queue_position"] == 2
    _free(lease)
    # the later asker polls first after the release -- it still waits for the head
    behind = rlw.acquire(str(lease), _body(*SP), 5400)
    assert behind.status == 409, behind.payload
    assert behind.payload["queued"]["repo"] == RS[0] and behind.payload["queue_position"] == 2
    assert not lease.exists(), "a refused acquire never takes the lease"
    head = rlw.acquire(str(lease), _body(*RS), 5400)
    assert head.status == 200, head.payload
    assert [(q["repo"], q["position"]) for q in rlq.queue(str(lease), _now())] == [(SP[0], 1)]
    assert rlw.acquire(str(lease), _body(*SP), 5400).status == 409


def test_a_waiting_camera_box_run_goes_to_the_head_of_the_line(tmp_path):
    lease = tmp_path / "rig-lease"
    _hold_by_camera_box(lease)
    assert rlw.acquire(str(lease), _body(*RS), 5400).status == 409
    rlq.beat(str(lease), now=_now() + timedelta(seconds=5), **CB)
    line = rlq.queue(str(lease), _now() + timedelta(seconds=5))
    assert [(q["repo"], q["priority"]) for q in line] == [(CB["repo"], True), (RS[0], False)]
    _free(lease)
    refused = rlw.acquire(str(lease), _body(*RS), 5400)
    assert refused.status == 409 and refused.payload["queued"]["repo"] == CB["repo"]


def test_a_head_that_stopped_asking_loses_its_place(tmp_path):
    lease = tmp_path / "rig-lease"
    t0 = _now()
    rlq.beat(str(lease), *RS, "https://x", "e2e", now=t0 - timedelta(seconds=rlq.FRESH_S + 5), priority=False)
    rlq.beat(str(lease), *SP, "https://y", "deploy", now=t0, priority=False)
    assert [q["repo"] for q in rlq.queue(str(lease), t0)] == [SP[0]]
    assert rlw.acquire(str(lease), _body(*SP), 5400).status == 200


def test_the_winner_leaves_the_line_and_an_empty_line_leaves_no_file(tmp_path):
    lease = tmp_path / "rig-lease"
    _hold_by_camera_box(lease)
    assert rlw.acquire(str(lease), _body(*RS), 5400).status == 409
    assert os.path.exists(rlq.queue_path(str(lease)))
    _free(lease)
    assert rlw.acquire(str(lease), _body(*RS), 5400).status == 200
    assert not os.path.exists(rlq.queue_path(str(lease)))


def test_the_7_12_single_ticket_file_is_read_as_a_camera_box_ticket(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    with open(rlq.queue_path(lease), "w") as f:
        json.dump(dict(CB, since=rls.format_ts(now), beat=rls.format_ts(now)), f)
    [head] = rlq.queue(lease, now)
    assert head["repo"] == CB["repo"] and head["priority"] is True
    assert rlw.acquire(lease, _body(*RS), 5400).status == 409


def test_the_file_s_top_level_mirrors_the_head_for_an_old_reader(tmp_path):
    """A lease server still on the 7.12 code reads only the top-level ticket fields."""
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlq.beat(lease, *RS, "https://x", "e2e", now=now, priority=False)
    rlq.beat(lease, now=now + timedelta(seconds=1), **CB)
    data = json.loads(open(rlq.queue_path(lease)).read())
    assert (data["repo"], data["run_id"]) == (CB["repo"], CB["run_id"])
    assert data["beat"] == rls.format_ts(now + timedelta(seconds=1))
    assert [t["repo"] for t in data["tickets"]] == [CB["repo"], RS[0]]


def test_two_camera_box_waiters_keep_both_tickets(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlq.beat(lease, now=now, **CB)
    rlq.beat(lease, CB["repo"], "deploy-9", "https://z", "deploy", now=now + timedelta(seconds=2))
    assert [q["run_id"] for q in rlq.queue(lease, now + timedelta(seconds=2))] == [CB["run_id"], "deploy-9"]
    rlq.clear(lease, CB["run_id"])
    assert [q["run_id"] for q in rlq.queue(lease, now + timedelta(seconds=2))] == ["deploy-9"]


def test_the_cli_takes_a_reason_and_a_hold_and_lists_the_line(tmp_path):
    lease = str(tmp_path / "rig-lease")
    cli = [sys.executable, str(SCRIPTS / "rig_lease_queue.py")]
    subprocess.run(cli + ["beat", lease, CB["repo"], CB["run_id"], CB["run_url"], CB["job"],
                          "camera-box full-path E2E", "5400"], check=True)
    out = json.loads(subprocess.run(cli + ["list", lease], check=True, capture_output=True, text=True).stdout)
    assert [(q["repo"], q["reason"], q["max_hold_s"], q["priority"]) for q in out] == \
        [(CB["repo"], "camera-box full-path E2E", 5400, True)]
    assert subprocess.run(cli + ["beat", lease, "only", "three"], capture_output=True).returncode == 2


def test_the_gate_clears_its_own_ticket_on_every_exit():
    gate = (SCRIPTS / "rig-busy-gate.sh").read_text()
    trap_fn = gate.split("rig_lease_cleanup_on_exit() {", 1)[1].split("\n}\n", 1)[0]
    assert 'rig_lease_queue.py" clear' in trap_fn, \
        "a gate that gave up (fail-fast, cancel) must not keep other repos out for FRESH_S"


def test_a_ticket_beaten_in_the_future_is_not_fresh_for_ever(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlq.beat(lease, *RS, "https://x", "e2e", now=now + timedelta(days=365), priority=False)
    assert rlq.queue(lease, now) == []


def test_a_planted_lock_link_never_stops_an_acquire(tmp_path):
    lease = tmp_path / "rig-lease"
    os.symlink(tmp_path / "elsewhere", rlq.queue_path(str(lease)) + ".lock")
    reply = rlw.acquire(str(lease), _body(*RS), 5400)
    assert reply.status == 200, reply.payload
    assert not (tmp_path / "elsewhere").exists(), "the lock is never opened through a link"


# --- review round 2 -------------------------------------------------------------------------------

_FIFO_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import rig_lease_booking as rlb, rig_lease_queue as rlq, rig_lease_write as rlw
lease = sys.argv[2]
rlb.WINDOWS = {}  # its own process: the night window (test_rig_lease_window_1580.py) is not the subject
print(rlq.queue(lease), rlb.view(lease)["bookings"])
body = {"repo": "zbynekdrlik/restreamer", "run_id": "7", "run_url": "https://x", "job": "e2e",
        "max_hold_s": 900, "reason": "probe"}
print(rlw.acquire(lease, body, 5400).status)
"""


def test_a_planted_fifo_never_hangs_the_line_or_the_bookings(tmp_path):
    """Another dev1 account may mkfifo the side files in /var/tmp: a blocking open would hang every
    POST (the server's write lock) and GET, and the gate's queue beat, until the job timeout."""
    lease = tmp_path / "rig-lease"
    os.mkfifo(rlq.queue_path(str(lease)))
    os.mkfifo(str(tmp_path / "rig-lease-bookings.json"))
    r = subprocess.run([sys.executable, "-c", _FIFO_PROBE, str(SCRIPTS), str(lease)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "[] []"
    assert r.stdout.splitlines()[1] in ("200", "409"), r.stdout
