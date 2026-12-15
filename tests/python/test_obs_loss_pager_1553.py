"""issue 1553 -- the dev1 OBS loss pager: the pure decision core (scripts/obs_loss_decision.py),
the CLI pass (scripts/obs-loss-alert-watchdog.py) over a fixture dir with a fake notify, its roster
from the fact files, and the systemd user unit pair."""
import configparser
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import obs_loss_decision as dec  # noqa: E402
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STRIH_SNV as STRIH  # noqa: E402

TZ = ZoneInfo("Europe/Bratislava")
CFG = dec.Config()
RUN_START = "2026-12-12T08:00:00+01:00"
T0 = dec.parse_ts(RUN_START)


def _iso(epoch):
    import datetime as dt
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat()


def read(at, lost=0, concealed=0, rx_loss=0, relocks=0, run_id="run-a", since=RUN_START, underruns=0):
    return {"schema": 1, "node": "strih-snv", "kind": "obs", "read_at": _iso(at),
            "run_start": RUN_START, "run_id": run_id,
            "connections": [
                {"id": "jxs:strih-snv:JXS cam3 src", "sink_input": "JXS cam3 src", "kind": "jxs",
                 "direction": "in", "counters_since": since, "jxs_lost_slices": lost,
                 "jxs_concealed": concealed, "jxs_undecodable": 0, "jxs_dropped_unread": 0,
                 "relocks": relocks, "underruns": underruns},
                {"id": "dante:strih-snv:dante-input", "sink_input": "dante-input", "kind": "dante",
                 "direction": "in", "counters_since": since, "rx_loss": rx_loss, "rx_holes": 0,
                 "rebootstraps": 0, "underruns": underruns},
                {"id": "jxs:strih-snv:camera-box JPEG XS program", "kind": "jxs", "direction": "out",
                 "counters_since": since, "jxs_send_errors": lost * 7},
            ]}


def run(states_reads, box="strih-snv", graded=True):
    """Feed (now, read_or_None) in order; return the final state and every action, marking each
    page delivered like the CLI does."""
    st, out = None, []
    for now, rd in states_reads:
        st, acts = dec.step(st, rd, None if rd else "URLError: timed out", now, box, graded, CFG, TZ)
        for a in acts:
            if a[0] == "page":
                dec.mark_paged(st, a[1], now)
        out.extend(acts)
    return st, out


def pages(actions):
    return [a for a in actions if a[0] == "page"]


# --- delta paging -------------------------------------------------------------------------------

def test_a_settled_rig_with_cumulative_old_loss_never_pages():
    # big cumulative counters from before the watchdog started are not a delta
    st, acts = run([(T0 + 600, read(T0 + 600, lost=1134, concealed=95, rx_loss=9264)),
                    (T0 + 660, read(T0 + 660, lost=1134, concealed=95, rx_loss=9264)),
                    (T0 + 720, read(T0 + 720, lost=1134, concealed=95, rx_loss=9264, underruns=50))])
    assert pages(acts) == []
    assert st["episode"] is None


def test_a_settled_loss_delta_pages_once_with_box_connection_and_deltas():
    st, acts = run([(T0 + 600, read(T0 + 600, lost=10)),
                    (T0 + 660, read(T0 + 660, lost=14, concealed=2, rx_loss=5))])
    p = pages(acts)
    assert len(p) == 1
    _, kind, check, body = p[0]
    assert kind == "loss" and check == "obs-loss-strih-snv"
    assert "strih-snv" in body and "JXS cam3 src: concealed +2, lost_slices +4" in body
    assert "dante-input: rx_loss +5" in body
    assert "obrazu aj zvuku" in body
    assert "12.12. 08:11:00" in body  # Europe/Bratislava clock of the episode start


def test_an_output_connection_and_underruns_are_never_loss():
    acts = run([(T0 + 600, read(T0 + 600)),
                (T0 + 660, read(T0 + 660, underruns=1800))])[1]
    assert pages(acts) == []
    r1, r2 = read(T0 + 600), read(T0 + 660)
    r2["connections"][2]["jxs_send_errors"] = 999
    assert pages(run([(T0 + 600, r1), (T0 + 660, r2)])[1]) == []


def test_a_genlock_relock_is_loss():
    acts = run([(T0 + 600, read(T0 + 600)), (T0 + 660, read(T0 + 660, relocks=1))])[1]
    assert len(pages(acts)) == 1
    assert "relocks +1" in pages(acts)[0][3]


# --- dedup / episodes ---------------------------------------------------------------------------

def test_continuing_loss_in_one_episode_pages_once_and_logs_the_rest():
    seq = [(T0 + 600 + 60 * i, read(T0 + 600 + 60 * i, lost=5 * i)) for i in range(6)]
    st, acts = run(seq)
    assert len(pages(acts)) == 1
    assert sum("loss continues" in a[1] for a in acts if a[0] == "log") == 4
    assert st["episode"]["totals"]["jxs:strih-snv:JXS cam3 src"]["jxs_lost_slices"] == 25


def test_loss_that_goes_on_pages_again_every_ten_minutes_with_the_same_check():
    # production-critical: the owner hears a lasting loss again, the check (key base) stays one
    seq = [(T0 + 600 + 60 * i, read(T0 + 600 + 60 * i, lost=i)) for i in range(23)]
    p = pages(run(seq)[1])
    assert len(p) == 3  # at +60 s, +660 s, +1260 s after the first read
    assert {a[2] for a in p} == {"obs-loss-strih-snv"}
    assert "stále trvá" in p[1][3] and "stále trvá" not in p[0][3]


def test_an_episode_whose_page_never_went_out_does_not_close_quietly():
    st, _ = dec.step(None, read(T0 + 600), None, T0 + 600, "strih-snv", True, CFG, TZ)
    st, acts = dec.step(st, read(T0 + 660, lost=2), None, T0 + 660, "strih-snv", True, CFG, TZ)
    assert len(pages(acts)) == 1  # not delivered: no mark_paged
    st, acts = dec.step(st, read(T0 + 1900, lost=2), None, T0 + 1900, "strih-snv", True, CFG, TZ)
    assert len(pages(acts)) == 1 and st["episode"] is not None
    dec.mark_paged(st, "loss", T0 + 1900)
    st, acts = dec.step(st, read(T0 + 1960, lost=2), None, T0 + 1960, "strih-snv", True, CFG, TZ)
    assert st["episode"] is None and pages(acts) == []


def test_a_counter_seen_for_the_first_time_becomes_its_base_never_a_delta():
    r1, r2 = read(T0 + 600), read(T0 + 660)
    del r1["connections"][1]["rebootstraps"]
    r2["connections"][1]["rebootstraps"] = 7
    assert pages(run([(T0 + 600, r1), (T0 + 660, r2)])[1]) == []
    r3 = read(T0 + 720)
    r3["connections"][1]["rebootstraps"] = 8
    assert "rebootstraps +1" in pages(run([(T0 + 600, r1), (T0 + 660, r2), (T0 + 720, r3)])[1])[0][3]


def test_quiet_closes_the_episode_with_a_log_only_recovery_and_new_loss_pages_again():
    seq = [(T0 + 600, read(T0 + 600)), (T0 + 660, read(T0 + 660, lost=3))]
    t = T0 + 660
    for _ in range(10):  # 10 quiet minutes
        t += 60
        seq.append((t, read(t, lost=3)))
    t += 60
    seq.append((t, read(t, lost=9)))
    st, acts = run(seq)
    assert len(pages(acts)) == 2
    assert pages(acts)[0][2] == pages(acts)[1][2]
    assert any(a[0] == "log" and a[1].startswith("RECOVERY: strih-snv no loss") for a in acts)


def test_an_undelivered_page_is_offered_again_next_pass():
    st, acts = dec.step(None, read(T0 + 600), None, T0 + 600, "strih-snv", True, CFG, TZ)
    st, acts = dec.step(st, read(T0 + 660, lost=2), None, T0 + 660, "strih-snv", True, CFG, TZ)
    assert len(pages(acts)) == 1  # the CLI failed to send it: no mark_paged
    st, acts = dec.step(st, read(T0 + 720, lost=2), None, T0 + 720, "strih-snv", True, CFG, TZ)
    assert len(pages(acts)) == 1
    dec.mark_paged(st, "loss", T0 + 720)
    st, acts = dec.step(st, read(T0 + 780, lost=2), None, T0 + 780, "strih-snv", True, CFG, TZ)
    assert pages(acts) == []


def test_step_never_modifies_the_previous_state():
    st, _ = dec.step(None, read(T0 + 600), None, T0 + 600, "strih-snv", True, CFG, TZ)
    frozen = json.dumps(st, sort_keys=True)
    dec.step(st, read(T0 + 660, lost=4), None, T0 + 660, "strih-snv", True, CFG, TZ)
    assert json.dumps(st, sort_keys=True) == frozen


# --- restart re-baseline ------------------------------------------------------------------------

def test_a_new_obs_run_re_baselines_without_a_page():
    acts = run([(T0 + 600, read(T0 + 600, lost=500)),
                (T0 + 660, read(T0 + 660, lost=2, run_id="run-b"))])[1]
    assert pages(acts) == []
    assert any("new OBS run" in a[1] for a in acts if a[0] == "log")


def test_a_changed_counters_since_re_baselines_without_a_page():
    later = _iso(T0 + 630)
    acts = run([(T0 + 600, read(T0 + 600, lost=500)),
                (T0 + 660, read(T0 + 660, lost=900, since=later))])[1]
    assert pages(acts) == []
    assert any("restarted" in a[1] for a in acts if a[0] == "log")


def test_a_counter_going_backwards_re_baselines_without_a_page():
    acts = run([(T0 + 600, read(T0 + 600, lost=500, rx_loss=40)),
                (T0 + 660, read(T0 + 660, lost=501, rx_loss=3))])[1]
    # the dante connection restarted (re-baselined); the cam3 +1 is real loss
    p = pages(acts)
    assert len(p) == 1 and "rx_loss" not in p[0][3] and "lost_slices +1" in p[0][3]


# --- settle window ------------------------------------------------------------------------------

def test_loss_inside_the_first_60_s_of_an_obs_run_is_not_counted():
    acts = run([(T0 + 10, read(T0 + 10)), (T0 + 70, read(T0 + 70, lost=40))])[1]
    assert pages(acts) == []
    assert any("start window" in a[1] for a in acts if a[0] == "log")


def test_loss_measured_from_a_settled_read_counts():
    acts = run([(T0 + 60, read(T0 + 60)), (T0 + 120, read(T0 + 120, lost=1))])[1]
    assert len(pages(acts)) == 1


def test_a_connection_restarted_mid_run_settles_on_its_own_counters_since():
    since = _iso(T0 + 1000)
    acts = run([(T0 + 1010, read(T0 + 1010, since=since)),
                (T0 + 1070, read(T0 + 1070, lost=6, since=since))])[1]
    assert pages(acts) == []


# --- unreachable --------------------------------------------------------------------------------

def test_an_always_box_pages_unreachable_once_after_two_failed_passes():
    st, acts = run([(T0 + 600, read(T0 + 600)), (T0 + 660, None), (T0 + 720, None), (T0 + 780, None),
                    (T0 + 840, None)])
    p = pages(acts)
    assert len(p) == 1
    assert p[0][1] == "unreachable" and p[0][2] == "obs-loss-strih-snv-unreachable"
    assert "nedá prečítať od 12.12. 08:11:00" in p[0][3]


def test_an_always_box_recovery_is_a_log_line_and_a_new_outage_pages_again():
    st, acts = run([(T0 + 600, read(T0 + 600)), (T0 + 660, None), (T0 + 720, None),
                    (T0 + 780, read(T0 + 780)), (T0 + 840, None), (T0 + 900, None)])
    assert len(pages(acts)) == 2
    assert any(a[0] == "log" and a[1].startswith("RECOVERY: strih-snv answers again") for a in acts)


def test_a_traveling_box_that_is_not_home_is_away_never_paged():
    acts = run([(T0 + 600, read(T0 + 600)), (T0 + 660, None), (T0 + 720, None), (T0 + 780, None)],
               box="strih-pp", graded=False)[1]
    assert pages(acts) == []
    assert any("AWAY" in a[1] for a in acts if a[0] == "log")


def test_away_passes_never_count_toward_a_later_home_outage():
    st, acts = run([(T0 + 600, read(T0 + 600))] + [(T0 + 660 + 60 * i, None) for i in range(5)],
                   box="strih-pp", graded=False)
    st, acts = dec.step(st, None, "HTTPException: x", T0 + 1000, "strih-pp", True, CFG, TZ)
    assert pages(acts) == []  # pass 1/2 once home
    st, acts = dec.step(st, None, "HTTPException: x", T0 + 1060, "strih-pp", True, CFG, TZ)
    assert len(pages(acts)) == 1
    assert "od 12.12. 08:16:40" in pages(acts)[0][3]  # the outage starts when it came home


def test_an_always_box_never_seen_answering_pages_only_after_ten_passes():
    acts = run([(T0 + 60 * i, None) for i in range(9)])[1]
    assert pages(acts) == []
    acts = run([(T0 + 60 * i, None) for i in range(12)])[1]
    assert len(pages(acts)) == 1


def test_a_short_blip_reread_does_not_page_unreachable():
    assert pages(run([(T0 + 600, read(T0 + 600)), (T0 + 660, None), (T0 + 720, read(T0 + 720))])[1]) == []


def test_check_names_fit_the_airuleset_page_rule():
    import re
    rule = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")
    long_box = "b" * 60
    names = (dec.check_name("strih-snv"), dec.check_name("Stream_PP", "-unreachable"),
             dec.check_name(long_box), dec.check_name(long_box, "-unreachable"))
    for name in names:
        assert rule.match(name), name
    assert names[3].endswith("-unreachable") and names[2] != names[3]


def test_valid_state_refuses_a_damaged_entry():
    st, _ = run([(T0 + 600, read(T0 + 600)), (T0 + 660, read(T0 + 660, lost=1))])
    assert dec.valid_state(st)
    assert dec.valid_state(dec.fresh_state())
    for broken in ({}, {"run_id": None, "conns": [], "reach": st["reach"], "episode": None},
                   dict(st, reach={"fails": "x"}), dict(st, episode={"start": 1}),
                   dict(st, reach={"ok_seen": True, "fails": 2, "down_since": None, "paged": False}),
                   dict(st, conns={"c": {"since": None, "read_at": None, "counters": {"rx_loss": "5"}}})):
        assert not dec.valid_state(broken), broken


# --- the CLI pass -------------------------------------------------------------------------------

_CLI = SCRIPTS / "obs-loss-alert-watchdog.py"


def _cli(tmp_path, now, extra_env=None, dry=False):
    notify = tmp_path / "fake_notify.py"
    notify.write_text("import sys, pathlib\n"
                      "p = pathlib.Path(sys.argv[0]).with_name('sent.txt')\n"
                      "with p.open('a') as fh:\n"
                      "    fh.write(' '.join(sys.argv[1:]) + '\\n')\n"
                      "sys.exit(int(pathlib.Path(sys.argv[0]).with_name('rc').read_text()) "
                      "if pathlib.Path(sys.argv[0]).with_name('rc').exists() else 0)\n")
    env = dict(os.environ)
    env.update({"OBS_LOSS_FETCH_DIR": str(tmp_path / "reads"), "AIRULESET_NOTIFY": str(notify),
                "OBS_LOSS_BOXES": f"strih-snv|{STRIH}|always strih-pp|strih-pp.remote.lan|traveling",
                # the obs-fleet force-list: strih-pp is not home, so nothing dials it
                "OBS_FLEET_HOME": "strih-snv"})
    env.update(extra_env or {})
    args = [sys.executable, str(_CLI), "--state", str(tmp_path / "state.json"), "--now", str(now)]
    if dry:
        args.append("--dry-run")
    return subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)


def _put(tmp_path, box, doc):
    d = tmp_path / "reads"
    d.mkdir(exist_ok=True)
    (d / f"{box}.json").write_text(json.dumps(doc))


def test_cli_pass_pages_a_settled_loss_through_notify_with_a_page_key(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    r = _cli(tmp_path, T0 + 600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "strih-pp: AWAY" in r.stdout
    _put(tmp_path, "strih-snv", read(T0 + 660, lost=3))
    r = _cli(tmp_path, T0 + 660)
    assert r.returncode == 0, r.stdout + r.stderr
    sent = (tmp_path / "sent.txt").read_text().splitlines()
    assert len(sent) == 1
    assert sent[0].startswith("notify --body ")
    assert f"--dedup-key page:obs-loss-strih-snv:{int(T0 + 660)}" in sent[0]
    assert "pass end boxes=2 strih-snv=ok/2/episode strih-pp=unread/0 pages=1 rc=0" in r.stdout
    r = _cli(tmp_path, T0 + 720)  # same read again: no new loss, still one page
    assert len((tmp_path / "sent.txt").read_text().splitlines()) == 1


def test_cli_failed_notify_exits_1_and_retries_next_pass(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    _cli(tmp_path, T0 + 600)
    _put(tmp_path, "strih-snv", read(T0 + 660, lost=3))
    (tmp_path / "rc").write_text("3")
    r = _cli(tmp_path, T0 + 660)
    assert r.returncode == 1
    assert "ERROR: page page:obs-loss-strih-snv" in r.stdout
    (tmp_path / "rc").unlink()
    r = _cli(tmp_path, T0 + 720)
    assert r.returncode == 0
    assert len((tmp_path / "sent.txt").read_text().splitlines()) == 2


def test_cli_dry_run_sends_nothing_and_never_hides_a_real_page(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    _cli(tmp_path, T0 + 600)
    _put(tmp_path, "strih-snv", read(T0 + 660, lost=3))
    r = _cli(tmp_path, T0 + 660, dry=True)
    assert "[dry-run] WOULD page (page:obs-loss-strih-snv:" in r.stdout
    assert "dry-run: state not written" in r.stdout
    assert not (tmp_path / "sent.txt").exists()
    r = _cli(tmp_path, T0 + 660)  # the timer's pass after a manual dry-run still pages
    assert len((tmp_path / "sent.txt").read_text().splitlines()) == 1


def test_cli_resets_a_damaged_box_state_and_exits_1(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    (tmp_path / "state.json").write_text(json.dumps({"version": 1, "boxes": {"strih-snv": {"conns": 3}}}))
    r = _cli(tmp_path, T0 + 600)
    assert r.returncode == 1
    assert "ERROR: state of strih-snv is damaged" in r.stdout
    r = _cli(tmp_path, T0 + 660)
    assert r.returncode == 0, r.stdout


def test_cli_pages_an_unreadable_traveling_box_that_is_home(tmp_path):
    _put(tmp_path, "strih-pp", dict(read(T0 + 600), node="strih-pp"))
    _put(tmp_path, "strih-snv", read(T0 + 600))
    home = {"OBS_FLEET_HOME": "strih-snv strih-pp"}
    _cli(tmp_path, T0 + 600, home)
    (tmp_path / "reads" / "strih-pp.json").unlink()
    _cli(tmp_path, T0 + 660, home)
    r = _cli(tmp_path, T0 + 720, home)
    sent = (tmp_path / "sent.txt").read_text()
    assert f"--dedup-key page:obs-loss-strih-pp-unreachable:{int(T0 + 660)}" in sent, r.stdout
    # the same outage with strih-pp not home: AWAY, nothing sent
    (tmp_path / "sent.txt").unlink()
    (tmp_path / "state.json").unlink()
    _put(tmp_path, "strih-pp", dict(read(T0 + 600), node="strih-pp"))
    _cli(tmp_path, T0 + 600)
    (tmp_path / "reads" / "strih-pp.json").unlink()
    _cli(tmp_path, T0 + 660)
    _cli(tmp_path, T0 + 720)
    assert not (tmp_path / "sent.txt").exists()


def test_cli_refuses_a_read_from_another_node(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    _cli(tmp_path, T0 + 600)
    other = read(T0 + 660, lost=50)
    other["node"] = "imag-nb"
    _put(tmp_path, "strih-snv", other)
    r = _cli(tmp_path, T0 + 660)
    assert "answered as node 'imag-nb', not 'strih-snv'" in r.stdout
    assert not (tmp_path / "sent.txt").exists()


def test_fetch_grades_an_http_protocol_error_as_unreadable_never_a_crash():
    import http.server
    import threading

    class Broken(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b'{"schema": 1')  # the body ends early: http.client.IncompleteRead

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Broken)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    spec = importlib.util.spec_from_file_location("obs_loss_cli_http", _CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.PORT = srv.server_address[1]
    old_dir = os.environ.pop("OBS_LOSS_FETCH_DIR", None)
    try:
        doc, err = mod.fetch("strih-snv", "127.0.0.1")
    finally:
        if old_dir is not None:
            os.environ["OBS_LOSS_FETCH_DIR"] = old_dir
        srv.shutdown()
        srv.server_close()
    assert doc is None and err.startswith("IncompleteRead"), err


def test_cli_rejects_a_non_schema_1_read_as_unreachable(tmp_path):
    _put(tmp_path, "strih-snv", read(T0 + 600))
    _cli(tmp_path, T0 + 600)
    _put(tmp_path, "strih-snv", {"schema": 2})
    r = _cli(tmp_path, T0 + 660)
    assert "unreadable pass 1/2 (schema 2, expected 1)" in r.stdout


def test_roster_is_every_fact_file_box_at_its_fleet_host():
    spec = importlib.util.spec_from_file_location("obs_loss_cli", _CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = os.environ.pop("OBS_LOSS_BOXES", None)
    try:
        boxes = mod.roster()
    finally:
        if old is not None:
            os.environ["OBS_LOSS_BOXES"] = old
    names = {b[0] for b in boxes}
    facts = {p.read_text().split("STRIH_HOSTNAME=")[1].split()[0]
             for p in (SCRIPTS / "strih-boxes").glob("*.env")}
    assert names == facts
    hosts = dict((b[0], (b[1], b[2])) for b in boxes)
    assert hosts["strih-snv"] == (STRIH, "always")
    assert hosts["strih-pp"] == ("strih-pp.remote.lan", "traveling")


# --- units --------------------------------------------------------------------------------------

def _unit(name):
    c = configparser.ConfigParser(strict=False, interpolation=None)
    c.optionxform = str
    c.read(ROOT / "systemd" / name)
    return c


def test_the_units_run_the_pass_every_minute_without_a_session():
    svc = _unit("obs-loss-alert-watchdog.service")["Service"]
    assert svc["Type"] == "oneshot"
    assert svc["ExecStart"] == "%h/devel/camera-box/scripts/obs-loss-alert-watchdog.py"
    assert svc["LogLevelMax"] == "notice" and svc["SyslogLevel"] == "notice"
    tim = _unit("obs-loss-alert-watchdog.timer")
    assert tim["Timer"]["OnUnitActiveSec"] == "60s"
    assert "OnActiveSec" in tim["Timer"] and "RandomizedDelaySec" in tim["Timer"]
    assert tim["Install"]["WantedBy"] == "timers.target"
    assert "network-online" not in (ROOT / "systemd/obs-loss-alert-watchdog.service").read_text()
