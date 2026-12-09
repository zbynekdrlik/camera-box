"""issue 1580 (owner 7.12.2026): camera-box manages the rig -- a declared hold + reason, a per-repo
ceiling, camera-box-granted bookings, no sliding release, an extend that needs consent.

Owner, 7.12.2026: "restreamer zablokuje rig na 10siatky hodin bez tvojho suhlasu a ty co si nadradeny
ani nevies preco a ani na ako dlho". restreamer held the rig 65 min that evening with an
`expected_release_at` that slid forward on every heartbeat. These tests run the real write logic
(scripts/rig_lease_write.py) with the real bash lock (scripts/lib/rig-lease.sh) on a temp lease dir.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rig_lease_booking as rlb  # noqa: E402
import rig_lease_queue as rlq  # noqa: E402
import rig_lease_state as rls  # noqa: E402
import rig_lease_write as rlw  # noqa: E402

RESTREAMER = "zbynekdrlik/restreamer"
SONGPLAYER = "zbynekdrlik/songplayer"


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _body(**over):
    body = {"repo": RESTREAMER, "run_id": "47863950221",
            "run_url": "https://github.com/zbynekdrlik/restreamer/actions/runs/47863950221",
            "job": "e2e-obs-youtube-test", "max_hold_s": 3900,
            "reason": "e2e-obs-youtube-test of PR 451 (security release 0.29.68)"}
    body.update(over)
    return {k: v for k, v in body.items() if v is not None}


def _legacy(**over):
    body = _body(max_hold_s=None, reason=None, expected_secs=5400)
    body.update(over)
    return body


def _holder(lease):
    return json.loads((lease / "holder.json").read_text())


def _span_s(h):
    return (rls.parse_ts(h["expected_release_at"]) - rls.parse_ts(h["acquired_at"])).total_seconds()


# --- the ceiling table ----------------------------------------------------------------------------

def test_the_ceilings_are_camera_box_s_standing_consent_per_repo():
    assert rlb.ceiling_s(RESTREAMER) == 4500  # 75 min, recorded on the ticket 7.12.2026
    assert rlb.ceiling_s(SONGPLAYER) == 1800  # e2e-resolume held 17-18 min on 7.12.2026
    assert rlb.ceiling_s("someone/else") == rlb.DEFAULT_CEILING_S == 900


def test_a_hold_inside_the_ceiling_is_admitted_without_a_booking(tmp_path):
    lease = str(tmp_path / "rig-lease")
    adm = rlb.admit(lease, RESTREAMER, "1", 4500, _now())
    assert adm.ok and adm.booking is None and adm.ceiling_s == 4500
    assert not rlb.admit(lease, RESTREAMER, "1", 4501, _now()).ok
    assert not os.path.exists(rlb.bookings_path(lease)), "a read never creates the bookings file"


def test_a_booking_admits_a_longer_hold_for_its_repo_only(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=6000, reason="PR 451 release", valid_for_s=3600, now=now)
    assert rlb.admit(lease, RESTREAMER, "1", 6000, now).ok
    assert not rlb.admit(lease, RESTREAMER, "1", 6001, now).ok
    assert not rlb.admit(lease, SONGPLAYER, "1", 6000, now).ok
    assert not rlb.admit(lease, RESTREAMER, "1", 6000, now + timedelta(seconds=3601)).ok, "expired"
    assert not os.path.exists(lease), "the bookings live beside the lease dir, never inside it"
    assert rlb.bookings_path(lease) == str(tmp_path / "rig-lease-bookings.json")


def test_a_booking_bound_to_a_run_admits_only_that_run(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=6000, reason="extend run 7", valid_for_s=3600,
              run_id="7", now=now)
    assert rlb.admit(lease, RESTREAMER, "7", 6000, now).ok
    assert not rlb.admit(lease, RESTREAMER, "8", 6000, now).ok


def test_a_used_booking_serves_its_own_run_and_nobody_else(tmp_path):
    lease = str(tmp_path / "rig-lease")
    now = _now()
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=6000, reason="one long run", valid_for_s=3600, now=now)
    assert rlb.bind(lease, RESTREAMER, "7", 6000, now)
    assert rlb.admit(lease, RESTREAMER, "7", 5900, now).ok, "its own extends stay admitted"
    assert not rlb.admit(lease, RESTREAMER, "8", 5000, now).ok, "a booking is used by one run"


def test_grant_refuses_what_it_cannot_honour(tmp_path):
    lease = str(tmp_path / "rig-lease")
    for kw in (dict(repo="no-slash", max_hold_s=600, reason="x", valid_for_s=600),
               dict(repo=RESTREAMER, max_hold_s=59, reason="x", valid_for_s=600),
               dict(repo=RESTREAMER, max_hold_s=rlb.MAX_HOLD_S + 1, reason="x", valid_for_s=600),
               dict(repo=RESTREAMER, max_hold_s=600, reason="  ", valid_for_s=600),
               dict(repo=RESTREAMER, max_hold_s=600, reason="x\nsecond line", valid_for_s=600),
               dict(repo=RESTREAMER, max_hold_s=600, reason="x", valid_for_s=rlb.MAX_VALID_S + 1)):
        try:
            rlb.grant(lease, now=_now(), **kw)
        except ValueError:
            continue
        raise AssertionError(f"grant accepted {kw}")
    assert not os.path.exists(rlb.bookings_path(lease))


def test_the_cli_grants_lists_and_revokes(tmp_path):
    lease = str(tmp_path / "rig-lease")
    cli = [sys.executable, str(SCRIPTS / "rig_lease_booking.py")]
    out = subprocess.run(cli + ["grant", "--lease-dir", lease, "--repo", RESTREAMER, "--max-hold-s", "6000",
                                "--reason", "PR 451 security release", "--valid-for-s", "7200"],
                         check=True, capture_output=True, text=True).stdout
    booking = json.loads(out)
    assert booking["repo"] == RESTREAMER and booking["max_hold_s"] == 6000 and booking["id"]
    listed = json.loads(subprocess.run(cli + ["list", "--lease-dir", lease], check=True,
                                       capture_output=True, text=True).stdout)
    assert [b["id"] for b in listed["bookings"]] == [booking["id"]]
    subprocess.run(cli + ["revoke", "--lease-dir", lease, booking["id"]], check=True, capture_output=True)
    assert not rlb.admit(lease, RESTREAMER, "1", 6000, _now()).ok
    bad = subprocess.run(cli + ["grant", "--lease-dir", lease, "--repo", RESTREAMER, "--max-hold-s", "30",
                                "--reason", "x"], capture_output=True, text=True)
    assert bad.returncode == 2 and "max_hold_s" in bad.stderr


# --- the acquire ----------------------------------------------------------------------------------

def test_an_acquire_declares_its_hold_and_reason_and_the_release_is_that_hold(tmp_path):
    lease = tmp_path / "rig-lease"
    reply = rlw.acquire(str(lease), _body(), 5400)
    assert reply.status == 200, reply.payload
    p = reply.payload
    assert p["acquired"] is True and p["max_hold_s"] == 3900 and p["legacy"] is False
    assert p["reason"].startswith("e2e-obs-youtube-test of PR 451")
    h = _holder(lease)
    assert h["declared_hold_s"] == 3900 and h["max_hold_s"] == 3900 and h["reason"] == p["reason"]
    assert 3898 <= _span_s(h) <= 3901, "expected_release_at = acquired_at + the declared hold"
    assert p["expected_release_at"] == h["expected_release_at"]
    assert "lease_id" not in json.dumps(p["holder"])


def test_an_acquire_with_a_hold_but_no_reason_is_refused(tmp_path):
    lease = tmp_path / "rig-lease"
    for body in (_body(reason=None), _body(reason=""), _body(reason="a\x07bell"), _body(reason="x" * 201),
                 _body(max_hold_s=59), _body(max_hold_s="3900"), _body(max_hold_s=True),
                 _body(max_hold_s=rlb.MAX_HOLD_S + 1)):
        reply = rlw.acquire(str(lease), body, 5400)
        assert reply.status == 400, body
        assert reply.payload["field"] in ("reason", "max_hold_s")
    assert not lease.exists()
    assert not os.path.exists(rlq.queue_path(str(lease)))


def test_a_hold_over_the_ceiling_needs_a_booking_and_the_ask_is_recorded(tmp_path):
    lease = tmp_path / "rig-lease"
    reply = rlw.acquire(str(lease), _body(max_hold_s=6000), 5400)
    assert reply.status == 403, reply.payload
    assert reply.payload["error"] == "booking_required"
    assert reply.payload["ceiling_s"] == 4500 and reply.payload["max_hold_s"] == 6000
    assert not lease.exists()
    assert not os.path.exists(rlq.queue_path(str(lease))), "a refused booking never queues"
    asks = rlb.view(str(lease), _now())["asks"]
    assert [(a["repo"], a["run_id"], a["kind"], a["max_hold_s"]) for a in asks] == \
        [(RESTREAMER, "47863950221", "acquire", 6000)]


def test_a_granted_booking_lets_the_long_hold_in_and_binds_to_that_run(tmp_path):
    lease = tmp_path / "rig-lease"
    rlb.grant(str(lease), repo=RESTREAMER, max_hold_s=6000, reason="PR 451", valid_for_s=3600, now=_now())
    reply = rlw.acquire(str(lease), _body(max_hold_s=6000), 5400)
    assert reply.status == 200, reply.payload
    assert 5998 <= _span_s(_holder(lease)) <= 6001
    [b] = rlb.view(str(lease), _now())["bookings"]
    assert b["used_by"] == "47863950221"
    assert rlb.view(str(lease), _now())["asks"] == [], "the grant answered nothing pending here"


def test_a_legacy_acquire_is_clamped_to_the_ceiling_and_labelled(tmp_path):
    lease = tmp_path / "rig-lease"
    reply = rlw.acquire(str(lease), _legacy(), 5400)
    assert reply.status == 200, reply.payload
    assert reply.payload["legacy"] is True and reply.payload["max_hold_s"] == 4500
    h = _holder(lease)
    assert h["declared_hold_s"] == 4500 and h["reason"] == rlb.LEGACY_REASON
    assert 4498 <= _span_s(h) <= 4501


def test_songplayer_s_legacy_5400_is_clamped_to_its_own_ceiling(tmp_path):
    lease = tmp_path / "rig-lease"
    reply = rlw.acquire(str(lease), _legacy(repo=SONGPLAYER, job="deploy-resolume", resources="resolume-snv"), 5400)
    assert reply.status == 200 and reply.payload["max_hold_s"] == 1800


def test_a_legacy_acquire_keeps_its_old_bounds(tmp_path):
    lease = tmp_path / "rig-lease"
    for bad in (59, 5401, "5400", True):
        assert rlw.acquire(str(lease), _legacy(expected_secs=bad), 5400).status == 400
    assert rlw.acquire(str(lease), _legacy(expected_secs=None), 5400).status == 400
    assert not lease.exists()


# --- heartbeat: never slides ----------------------------------------------------------------------

def test_a_heartbeat_never_moves_a_declared_release(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(max_hold_s=120), 5400).payload
    before = _holder(lease)["expected_release_at"]
    old = os.stat(lease / "heartbeat").st_mtime
    os.utime(lease / "heartbeat", (old - 100, old - 100))
    reply = rlw.heartbeat(str(lease), {"lease_id": acq["lease_id"]})
    assert reply.status == 200 and reply.payload["refreshed"] is True
    assert _holder(lease)["expected_release_at"] == before == reply.payload["expected_release_at"]
    assert os.stat(lease / "heartbeat").st_mtime > old - 50, "the heartbeat itself is bumped"


def test_a_heartbeat_past_the_declared_hold_is_refused(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(max_hold_s=600), 5400).payload
    h = _holder(lease)
    h["acquired_at"] = rls.format_ts(_now() - timedelta(seconds=601))
    (lease / "holder.json").write_text(json.dumps(h))
    reply = rlw.heartbeat(str(lease), {"lease_id": acq["lease_id"]})
    assert reply.status == 409 and reply.payload["error"] == "over_hold"


# --- extend: the holder asks first ----------------------------------------------------------------

def test_an_extend_inside_the_ceiling_moves_the_release_once(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(max_hold_s=1800), 5400).payload
    body = {"lease_id": acq["lease_id"], "max_hold_s": 3000, "reason": "the VOD wait ran long"}
    reply = rlw.extend(str(lease), body)
    assert reply.status == 200, reply.payload
    assert reply.payload["extended"] is True and reply.payload["max_hold_s"] == 3000
    h = _holder(lease)
    assert h["declared_hold_s"] == 3000 and h["max_hold_s"] == 3000
    assert 2998 <= _span_s(h) <= 3001 and reply.payload["expected_release_at"] == h["expected_release_at"]
    again = rlw.extend(str(lease), body)
    assert again.status == 200 and again.payload["extended"] is False
    assert _holder(lease)["expected_release_at"] == h["expected_release_at"], "the same total is idempotent"


def test_an_extend_lets_the_heartbeat_continue_under_the_new_hold(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(max_hold_s=600), 5400).payload
    h = _holder(lease)
    h["acquired_at"] = rls.format_ts(_now() - timedelta(seconds=650))
    (lease / "holder.json").write_text(json.dumps(h))
    assert rlw.heartbeat(str(lease), {"lease_id": acq["lease_id"]}).status == 409
    assert rlw.extend(str(lease), {"lease_id": acq["lease_id"], "max_hold_s": 1200, "reason": "late"}).status == 200
    assert rlw.heartbeat(str(lease), {"lease_id": acq["lease_id"]}).status == 200


def test_an_extend_past_the_ceiling_is_an_ask_until_camera_box_grants_it(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(max_hold_s=4000), 5400).payload
    before = (lease / "holder.json").read_text()
    body = {"lease_id": acq["lease_id"], "max_hold_s": 5400, "reason": "fb-push needs 15 min more"}
    refused = rlw.extend(str(lease), body)
    assert refused.status == 403 and refused.payload["error"] == "extend_not_granted"
    assert refused.payload["ceiling_s"] == 4500
    assert (lease / "holder.json").read_text() == before
    [ask] = rlb.view(str(lease), _now())["asks"]
    assert ask["kind"] == "extend" and ask["max_hold_s"] == 5400 and ask["reason"] == body["reason"]
    rlb.grant(str(lease), repo=RESTREAMER, run_id="47863950221", max_hold_s=5400, reason="granted",
              valid_for_s=3600, now=_now())
    granted = rlw.extend(str(lease), body)
    assert granted.status == 200 and granted.payload["extended"] is True
    assert 5398 <= _span_s(_holder(lease)) <= 5401


def test_an_extend_with_a_foreign_lease_id_changes_nothing(tmp_path):
    lease = tmp_path / "rig-lease"
    rlw.acquire(str(lease), _body(), 5400)
    before = (lease / "holder.json").read_text()
    reply = rlw.extend(str(lease), {"lease_id": "0" * 32, "max_hold_s": 4000, "reason": "x"})
    assert reply.status == 404 and reply.payload["error"] == "not_holder"
    assert (lease / "holder.json").read_text() == before


def test_an_extend_needs_a_reason_and_a_sane_hold(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _body(), 5400).payload
    for body in ({"max_hold_s": 4000}, {"max_hold_s": 4000, "reason": ""},
                 {"max_hold_s": "4000", "reason": "x"}, {"max_hold_s": rlb.MAX_HOLD_S + 1, "reason": "x"}):
        body["lease_id"] = acq["lease_id"]
        assert rlw.extend(str(lease), body).status == 400, body


def test_the_extend_route_is_a_write_route():
    assert "/rig-lease/extend" in rlw.WRITE_PATHS


# --- the served view ------------------------------------------------------------------------------

def _load_server():
    spec = importlib.util.spec_from_file_location("rig_lease_server_1580", SCRIPTS / "rig-lease-server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _get(lease, path="/rig-lease.json"):
    srv = _load_server().make_server("127.0.0.1", 0, str(lease), 5400, token_file=str(lease) + ".no-token")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection(*srv.server_address, timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read())
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def test_the_view_names_the_reason_the_declared_hold_and_the_line(tmp_path):
    lease = tmp_path / "rig-lease"
    rlw.acquire(str(lease), _body(), 5400)
    rlw.acquire(str(lease), _body(repo=SONGPLAYER, run_id="99", job="deploy-resolume", max_hold_s=900,
                                  reason="deploy-resolume"), 5400)
    rlb.grant(str(lease), repo=RESTREAMER, max_hold_s=6000, reason="PR 452", valid_for_s=3600, now=_now())
    status, v = _get(lease)
    assert status == 200
    assert v["schema"] == 1 and v["held"] is True and v["holder"]["repo"] == RESTREAMER
    assert v["reason"].startswith("e2e-obs-youtube-test of PR 451") and v["declared_hold_s"] == 3900
    assert v["overdue"] is False
    assert [(q["position"], q["repo"], q["run_id"], q["reason"], q["max_hold_s"], q["priority"])
            for q in v["queue"]] == [(1, SONGPLAYER, "99", "deploy-resolume", 900, False)]
    assert [b["max_hold_s"] for b in v["bookings"]] == [6000]
    assert v["asks"] == []
    assert list(v)[:8] == list(rls.V1_KEYS)
    assert list(v)[8:12] == ["lease_model", "reason", "declared_hold_s", "overdue"]
    assert list(v)[-3:] == ["queue", "bookings", "asks"]


def test_a_holder_past_its_declared_hold_reads_overdue(tmp_path):
    lease = tmp_path / "rig-lease"
    rlw.acquire(str(lease), _body(max_hold_s=600), 5400)
    h = _holder(lease)
    h["acquired_at"] = rls.format_ts(_now() - timedelta(seconds=700))
    h["expected_release_at"] = rls.format_ts(_now() - timedelta(seconds=100))
    (lease / "holder.json").write_text(json.dumps(h))
    _status, v = _get(lease)
    assert v["held"] is True and v["stale"] is False and v["overdue"] is True and v["ttl_s"] < 0


def test_a_free_rig_reads_no_reason_and_an_empty_line(tmp_path):
    _status, v = _get(tmp_path / "rig-lease")
    assert v["held"] is False
    assert (v["reason"], v["declared_hold_s"], v["overdue"]) == (None, None, None)
    assert (v["queue"], v["bookings"], v["asks"]) == ([], [], [])


def test_a_holder_that_declares_nothing_reads_a_null_declared_hold(tmp_path):
    lease = tmp_path / "rig-lease"
    lease.mkdir()
    (lease / "holder.json").write_text(json.dumps({
        "repo": "camera-box-av-soak", "run_id": "s1", "run_url": "", "job": "soak",
        "acquired_at": rls.format_ts(_now()), "expected_release_at": rls.format_ts(_now() + timedelta(hours=1))}))
    (lease / "heartbeat").write_text("")
    _status, v = _get(lease)
    assert v["held"] is True and v["reason"] is None and v["declared_hold_s"] is None and v["overdue"] is False


# --- review round 1 -------------------------------------------------------------------------------

def test_a_legacy_hold_keeps_the_heartbeat_ceiling_it_sent_and_reads_overdue_past_the_ceiling(tmp_path):
    """The clamp sets the DECLARED release only: restreamer's in-lease worst case runs past 75 min
    (its ci.yml budgets ~79 min), and a heartbeat refused at 4500 s would turn its lease stale mid-stream
    and let anyone reclaim it. Past the ceiling it reads overdue instead, still beaten."""
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _legacy(), 5400).payload
    h = _holder(lease)
    assert h["max_hold_s"] == 5400 and h["declared_hold_s"] == 4500
    h["acquired_at"] = rls.format_ts(_now() - timedelta(seconds=4600))
    h["expected_release_at"] = rls.format_ts(_now() - timedelta(seconds=100))
    (lease / "holder.json").write_text(json.dumps(h))
    assert rlw.heartbeat(str(lease), {"lease_id": acq["lease_id"]}).status == 200
    _status, v = _get(lease)
    assert v["overdue"] is True and v["stale"] is False and v["declared_hold_s"] == 4500


def test_an_extend_of_a_legacy_holder_is_judged_against_its_declared_hold(tmp_path):
    lease = tmp_path / "rig-lease"
    acq = rlw.acquire(str(lease), _legacy(), 5400).payload
    body = {"lease_id": acq["lease_id"], "max_hold_s": 5000, "reason": "the VOD wait ran long"}
    assert rlw.extend(str(lease), body).status == 403, "past the 4500 s ceiling it needs a booking"
    rlb.grant(str(lease), repo=RESTREAMER, run_id="47863950221", max_hold_s=5000, reason="ok",
              valid_for_s=3600, now=_now())
    reply = rlw.extend(str(lease), body)
    assert reply.status == 200 and reply.payload["extended"] is True, reply.payload
    h = _holder(lease)
    assert h["declared_hold_s"] == 5000 and 4998 <= _span_s(h) <= 5001
    assert h["max_hold_s"] == 5400, "an extend never lowers the heartbeat ceiling"


def test_a_bookings_file_anyone_may_write_is_never_consent(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=6000, reason="PR 451", valid_for_s=3600, now=_now())
    assert rlb.admit(lease, RESTREAMER, "1", 6000, _now()).ok
    os.chmod(rlb.bookings_path(lease), 0o666)
    assert not rlb.admit(lease, RESTREAMER, "1", 6000, _now()).ok, "a group/world-writable file is refused"


def test_a_symlinked_bookings_file_is_never_consent(tmp_path):
    lease = str(tmp_path / "rig-lease")
    elsewhere = tmp_path / "planted.json"
    rlb.grant(str(tmp_path / "other"), repo=RESTREAMER, max_hold_s=6000, reason="x", valid_for_s=3600, now=_now())
    os.rename(rlb.bookings_path(str(tmp_path / "other")), elsewhere)
    os.symlink(elsewhere, rlb.bookings_path(lease))
    assert not rlb.admit(lease, RESTREAMER, "1", 6000, _now()).ok


def test_a_booking_longer_lived_than_any_grant_is_not_live(tmp_path):
    lease = str(tmp_path / "rig-lease")
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=6000, reason="x", valid_for_s=3600, now=_now())
    path = rlb.bookings_path(lease)
    data = json.loads(open(path).read())
    data["bookings"][0]["expires_at"] = "2099-01-01T00:00:00Z"
    with open(path, "w") as f:
        json.dump(data, f)
    os.chmod(path, 0o600)
    assert not rlb.admit(lease, RESTREAMER, "1", 6000, _now()).ok


def test_a_refused_booking_leaves_the_line(tmp_path):
    lease = tmp_path / "rig-lease"
    lease.mkdir()
    (lease / "holder.json").write_text(json.dumps({
        "repo": "zbynekdrlik/camera-box", "run_id": "555", "run_url": "", "job": "full-path",
        "acquired_at": rls.format_ts(_now()), "expected_release_at": rls.format_ts(_now() + timedelta(hours=1))}))
    (lease / "heartbeat").write_text("")
    assert rlw.acquire(str(lease), _body(), 5400).status == 409
    assert [q["run_id"] for q in rlq.queue(str(lease), _now())] == ["47863950221"]
    assert rlw.acquire(str(lease), _body(max_hold_s=6000), 5400).status == 403
    assert rlq.queue(str(lease), _now()) == [], "a peer stops on a 403; its ticket must not block the line"


def test_the_post_log_names_the_requester_and_a_legacy_acquire(tmp_path):
    reply = rlw.acquire(str(tmp_path / "rig-lease"), _legacy(run_id="1x"), 5400)
    assert reply.status == 200
    assert "zbynekdrlik/restreamer#1x" in reply.note and "legacy" in reply.note
