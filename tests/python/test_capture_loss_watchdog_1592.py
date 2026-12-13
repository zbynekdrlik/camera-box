"""Issue 1592 (owner 12.12.2026, after the Poprad concert): a live capture loss is seen DURING the service.

cam1 lost 7, cam3 21 and cam4 (the Teradek) 65 captured frames in the 12.12 production (V4L2 corrupted /
dropped buffers while the HDMI input re-synced). Each camera counted them in its `:8896/video.json`
(`capture_lost` / `capture_dropped` / `capture_corrupted`), and nobody read the counters until the next
day. The dev1 `capture-loss-alert-watchdog` reads every layout camera's page every 10 min over HTTP only
(never ssh, issue 1567) and pages ONE Slovak line per camera whose counters grew in that window; a quiet
window sends nothing, a camera-box restart (new `run_id`, counters from 0) or a counter that went back
re-bases without a page.

The pure part is scripts/capture_loss_decision.py; the watchdog itself runs here for real with its fetch,
clock, state and notify seams. No box is contacted.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
WATCHDOG = SCRIPTS / "capture-loss-alert-watchdog.sh"
DECIDE = SCRIPTS / "capture_loss_decision.py"


def dec():
    spec = importlib.util.spec_from_file_location("capture_loss_decision_1592", DECIDE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def page(node="cam4", run="b0a1:100", lost=0, dropped=0, corrupted=0, schema=1):
    return {"schema": schema, "node": node, "run_id": run, "capture_frames": 100000,
            "capture_lost": lost, "capture_dropped": dropped, "capture_corrupted": corrupted}


def base(run="b0a1:100", lost=0, dropped=0, corrupted=0, epoch=1_000_000):
    return {"run": run, "lost": lost, "dropped": dropped, "corrupted": corrupted, "epoch": epoch}


# ------------------------------------------------------------------------------------------------
# The pure decision.

def test_the_first_read_is_a_baseline_and_never_pages():
    r = dec().decide("cam4", page(lost=7, dropped=8, corrupted=7), None, 1_000_600)
    assert r["verdict"] == "BASELINE" and r["page"] == ""
    assert r["next"] == base(lost=7, dropped=8, corrupted=7, epoch=1_000_600)


def test_a_quiet_window_is_clean_and_silent():
    r = dec().decide("cam4", page(lost=7, dropped=8, corrupted=7), base(lost=7, dropped=8, corrupted=7),
                     1_000_600)
    assert r["verdict"] == "CLEAN" and r["page"] == ""
    assert r["next"]["epoch"] == 1_000_600


def test_a_window_with_loss_pages_one_slovak_line_naming_the_camera_and_the_counts():
    # the 12.12 cam4 burst 18:36:14-18:38:35: 63 corrupted + 63 dropped buffers
    r = dec().decide("cam4", page(lost=2, dropped=63, corrupted=63), base(), 1_000_600)
    assert r["verdict"] == "LOSS"
    assert (r["lost"], r["dropped"], r["corrupted"]) == (2, 63, 63)
    text = r["page"]
    assert "\n" not in text and "cam4" in text, text
    for part in ("za posledných 10 min", "poškodených: 63", "zahodených: 63", "chýbajúcich: 2"):
        assert part in text, text
    assert r["next"] == base(lost=2, dropped=63, corrupted=63, epoch=1_000_600)


def test_only_the_counters_that_grew_are_named():
    r = dec().decide("cam3", page(node="cam3", corrupted=5), base(), 1_000_600)
    assert r["verdict"] == "LOSS"
    assert "poškodených: 5" in r["page"] and "zahodených" not in r["page"] and "chýbajúcich" not in r["page"]


def test_a_camera_box_restart_rebases_without_a_page():
    r = dec().decide("cam4", page(run="b0a1:999", corrupted=1), base(corrupted=60), 1_000_600)
    assert r["verdict"] == "RESTART" and r["page"] == ""
    assert r["next"] == base(run="b0a1:999", corrupted=1, epoch=1_000_600)


def test_a_counter_that_went_back_rebases_without_a_page():
    r = dec().decide("cam4", page(dropped=3, corrupted=70), base(dropped=10, corrupted=60), 1_000_600)
    assert r["verdict"] == "REBASE" and r["page"] == ""
    assert r["next"]["dropped"] == 3 and r["next"]["corrupted"] == 70


def test_an_unreachable_or_foreign_or_malformed_page_keeps_the_base_and_never_pages():
    d = dec()
    for doc, verdict in ((None, "UNREACHABLE"), (page(node="cam5"), "INVALID"), (page(schema=2), "INVALID"),
                         ({"schema": 1, "node": "cam4"}, "INVALID"), ([], "INVALID"),
                         (page(lost=-1), "INVALID"), (page(lost="7"), "INVALID"), (page(lost=True), "INVALID")):
        r = d.decide("cam4", doc, base(), 1_000_600)
        assert r["verdict"] == verdict and r["page"] == "" and r["next"] is None, (doc, r)


def test_the_window_length_is_the_time_since_the_base_read():
    r = dec().decide("cam4", page(corrupted=4), base(epoch=1_000_000), 1_002_400)
    assert "za posledných 40 min" in r["page"], r["page"]


# ------------------------------------------------------------------------------------------------
# The watchdog, run for real.

FETCH = """#!/bin/sh
f="$CAPTURE_LOSS_FIXTURES/$1.json"
[ -f "$f" ] || exit 1
cat "$f"
"""


def _setup(tmp_path):
    fx = tmp_path / "fx"
    fx.mkdir()
    fetch = tmp_path / "fetch"
    fetch.write_text(FETCH)
    fetch.chmod(0o755)
    notify = tmp_path / "notify.py"
    notify.write_text("import json, os, sys\n"
                      "open(os.environ['NOTIFY_LOG'], 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
    return fx, fetch, notify


def _pass(tmp_path, fx, fetch, notify, now, pages, dry_run=True):
    for ip, doc in pages.items():
        p = fx / f"{ip}.json"
        if doc is None:
            p.unlink(missing_ok=True)
        else:
            p.write_text(json.dumps(doc))
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
           "CAPTURE_LOSS_CAMERAS": "cam4|10.0.0.4 cam1|10.0.0.1",
           "CAPTURE_LOSS_FETCH_CMD": str(fetch), "CAPTURE_LOSS_FIXTURES": str(fx),
           "CAPTURE_LOSS_NOW_EPOCH": str(now), "CAPTURE_LOSS_ALERT_STATE_FILE": str(tmp_path / "state"),
           "AIRULESET_NOTIFY": str(notify), "NOTIFY_LOG": str(tmp_path / "notify.log")}
    args = ["bash", str(WATCHDOG)] + (["--dry-run"] if dry_run else [])
    r = subprocess.run(args, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, (r.stdout, r.stderr)
    return r.stderr


def test_a_service_evening_pages_only_the_window_and_the_camera_with_loss(tmp_path):
    fx, fetch, notify = _setup(tmp_path)
    cam1 = page(node="cam1", run="c1:1")
    log = _pass(tmp_path, fx, fetch, notify, 1_000_000, {"10.0.0.4": page(), "10.0.0.1": cam1})
    assert "WOULD page" not in log, log
    assert "cam4 (10.0.0.4): verdict=BASELINE" in log and "cam1 (10.0.0.1): verdict=BASELINE" in log, log
    # 10 min later cam4's Teradek link re-synced: 11 corrupted + 1 dropped; cam1 clean
    log = _pass(tmp_path, fx, fetch, notify, 1_000_600, {"10.0.0.4": page(dropped=1, corrupted=11),
                                                         "10.0.0.1": cam1})
    pages = [ln for ln in log.splitlines() if "WOULD page" in ln]
    assert len(pages) == 1 and "(page:capture-loss-cam4)" in pages[0], log
    assert "poškodených: 11" in pages[0] and "zahodených: 1" in pages[0], pages[0]
    assert "cam1 (10.0.0.1): verdict=CLEAN" in log, log
    # the next quiet window is silent
    log = _pass(tmp_path, fx, fetch, notify, 1_001_200, {"10.0.0.4": page(dropped=1, corrupted=11),
                                                         "10.0.0.1": cam1})
    assert "WOULD page" not in log and "cam4 (10.0.0.4): verdict=CLEAN" in log, log
    # camera-box restarted on cam4 (new run, counters from 0, one corrupted buffer at the open): no page
    log = _pass(tmp_path, fx, fetch, notify, 1_001_800, {"10.0.0.4": page(run="b0a1:777", corrupted=1),
                                                         "10.0.0.1": cam1})
    assert "WOULD page" not in log and "cam4 (10.0.0.4): verdict=RESTART" in log, log
    # cam1 dark for a pass: logged, its base kept; it comes back with 7 dropped over the 20 min -> paged
    log = _pass(tmp_path, fx, fetch, notify, 1_002_400, {"10.0.0.4": page(run="b0a1:777", corrupted=1),
                                                         "10.0.0.1": None})
    assert "cam1 (10.0.0.1): verdict=UNREACHABLE" in log and "WOULD page" not in log, log
    log = _pass(tmp_path, fx, fetch, notify, 1_003_000, {"10.0.0.4": page(run="b0a1:777", corrupted=1),
                                                         "10.0.0.1": page(node="cam1", run="c1:1", lost=7,
                                                                          dropped=7)})
    pages = [ln for ln in log.splitlines() if "WOULD page" in ln]
    assert len(pages) == 1 and "(page:capture-loss-cam1)" in pages[0] and "za posledných 20 min" in pages[0], log
    assert not (tmp_path / "notify.log").exists(), "a dry run never sends"


def test_a_real_pass_sends_the_page_class_time_bucketed_per_camera(tmp_path):
    fx, fetch, notify = _setup(tmp_path)
    _pass(tmp_path, fx, fetch, notify, 1_000_000, {"10.0.0.4": page(), "10.0.0.1": page(node="cam1")},
          dry_run=False)
    assert not (tmp_path / "notify.log").exists(), "a baseline sends nothing"
    _pass(tmp_path, fx, fetch, notify, 1_000_600, {"10.0.0.4": page(corrupted=63),
                                                   "10.0.0.1": page(node="cam1")}, dry_run=False)
    sent = [json.loads(ln) for ln in (tmp_path / "notify.log").read_text().splitlines()]
    assert len(sent) == 1, sent
    argv = sent[0]
    assert argv[0] == "notify" and "--body" in argv and "--dedup-key" in argv, argv
    key = argv[argv.index("--dedup-key") + 1]
    assert key == f"page:capture-loss-cam4:capture-loss-cam4-{1_000_600 // 600}", key
    assert "poškodených: 63" in argv[argv.index("--body") + 1]


def test_an_unreadable_roster_ends_the_pass_loudly(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
           "CAPTURE_LOSS_ALERT_STATE_FILE": str(tmp_path / "state"),
           "CAPTURE_LOSS_DECIDE": str(tmp_path / "missing.py")}
    r = subprocess.run(["bash", str(WATCHDOG), "--dry-run"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 3 and "FATAL" in r.stderr, (r.returncode, r.stderr)


def test_the_roster_is_every_layout_camera_of_both_venues_at_its_dev1_address():
    r = subprocess.run([sys.executable, str(DECIDE), "roster"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    spec = importlib.util.spec_from_file_location("dantesync_fleet_1592", SCRIPTS / "dantesync_fleet.py")
    dsf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dsf)
    want = [f"{row.split('|')[0]}|{row.split('|')[1]}" for row in dsf.camera_rows()]
    assert want and r.stdout.split() == want, (r.stdout, want)


# ------------------------------------------------------------------------------------------------
# The dev1 wiring.

def _unit(name):
    out = {}
    for ln in (ROOT / "systemd" / name).read_text().splitlines():
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def test_the_timer_runs_every_10_min_spread_and_is_on_the_roster():
    t = _unit("capture-loss-alert-watchdog.timer")
    assert t["OnUnitActiveSec"] == "10min" and t["RandomizedDelaySec"] == "2min", t
    s = _unit("capture-loss-alert-watchdog.service")
    assert s["Type"] == "oneshot" and s["ExecStart"].endswith("/scripts/capture-loss-alert-watchdog.sh"), s
    assert int(s["TimeoutStartSec"]) >= 90, s
    roster = (SCRIPTS / "lib" / "watchdog-roster.sh").read_text()
    assert "capture-loss-alert-watchdog.timer:core" in roster
    assert (ROOT / "systemd" / "capture-loss-alert-watchdog.README.md").is_file()


def test_the_watchdog_reads_http_only_never_ssh():
    s = WATCHDOG.read_text()
    for banned in ("ssh ", "sshpass"):
        assert banned not in s, banned
    assert 'fetch_bundle_json "$ip" CAPTURE_LOSS_FETCH_CMD' in s


# ------------------------------------------------------------------------------------------------
# The lane review (issue 1592).

def test_capture_lost_alone_never_pages_a_healthy_camera():
    # 12.12 cam7: 2 lost, 0 dropped, 0 corrupted -- a free-running camera's starvation repeat at a slot
    # crossing, graded clean by the finding; paging it would flood the phone every ~17 min
    r = dec().decide("cam7", page(node="cam7", lost=2), base(), 1_000_600)
    assert r["verdict"] == "CLEAN" and r["page"] == "" and r["lost"] == 2, r
    assert r["next"]["lost"] == 2, "the base still moves"
    # but a real burst names the lost frames beside the device counters
    r = dec().decide("cam1", page(node="cam1", lost=7, dropped=8, corrupted=7), base(), 1_000_600)
    assert r["verdict"] == "LOSS" and "chýbajúcich: 7" in r["page"], r


def test_a_read_in_the_first_minute_of_a_camera_box_start_never_becomes_a_base():
    d = dec()
    early = dict(page(run="b0a1:999", corrupted=1), run_start="2026-12-12T17:00:00Z", read_at="2026-12-12T17:00:59Z")
    r = d.decide("cam4", early, base(corrupted=60), 1_000_600)
    assert r["verdict"] == "SETTLING" and r["next"] is None and r["page"] == "", r
    r = d.decide("cam4", early, None, 1_000_600)
    assert r["verdict"] == "SETTLING" and r["next"] is None, "no first base from a start either"
    settled = dict(early, read_at="2026-12-12T17:01:00Z")
    assert d.decide("cam4", settled, base(corrupted=60), 1_000_600)["verdict"] == "RESTART"


def test_a_run_id_that_is_no_plain_token_is_refused():
    d = dec()
    for bad in ("a\nnext_lost=0", "x y", 5, "z" * 200):
        r = d.decide("cam4", page(run=bad), base(), 1_000_600)
        assert r["verdict"] == "INVALID" and "run_id" in r["why"], (bad, r)
    assert d.decide("cam4", page(run="0a1b-2c.3:4567"), base(run="0a1b-2c.3:4567"), 1_000_600)["verdict"] == "CLEAN"


def test_a_page_that_was_not_sent_keeps_the_base_so_the_next_pass_pages_it_again(tmp_path):
    fx, fetch, notify = _setup(tmp_path)
    _pass(tmp_path, fx, fetch, notify, 1_000_000, {"10.0.0.4": page(), "10.0.0.1": page(node="cam1")},
          dry_run=False)
    notify.write_text("import sys\nsys.exit(1)\n")  # airuleset down for one pass
    log = _pass(tmp_path, fx, fetch, notify, 1_000_600, {"10.0.0.4": page(corrupted=5),
                                                         "10.0.0.1": page(node="cam1")}, dry_run=False)
    assert "the base is kept" in log, log
    notify.write_text("import json, os, sys\n"
                      "open(os.environ['NOTIFY_LOG'], 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
    _pass(tmp_path, fx, fetch, notify, 1_001_200, {"10.0.0.4": page(corrupted=9),
                                                   "10.0.0.1": page(node="cam1")}, dry_run=False)
    sent = [json.loads(ln) for ln in (tmp_path / "notify.log").read_text().splitlines()]
    assert len(sent) == 1, sent
    body = sent[0][sent[0].index("--body") + 1]
    assert "poškodených: 9" in body and "za posledných 20 min" in body, body


def _stub_decide(tmp_path, roster_body):
    stub = tmp_path / "stub_decide.py"
    stub.write_text("import sys\n" + roster_body)
    return stub


def test_a_failing_or_empty_roster_ends_the_pass_loudly(tmp_path):
    for body in ("sys.exit(1)\n", "sys.exit(0)\n"):
        stub = _stub_decide(tmp_path, body)
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
               "CAPTURE_LOSS_ALERT_STATE_FILE": str(tmp_path / "state"), "CAPTURE_LOSS_DECIDE": str(stub)}
        r = subprocess.run(["bash", str(WATCHDOG), "--dry-run"], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 3 and "the camera roster could not be read" in r.stderr, (body, r.stderr)


def test_the_pass_fits_its_unit_timeout_over_the_live_roster():
    s = WATCHDOG.read_text()

    def default(name):
        m = re.search(r'_positive "\$\{%s:-\}" (\d+)' % name, s)
        assert m, name
        return int(m.group(1))

    cams = subprocess.run([sys.executable, str(DECIDE), "roster"], capture_output=True, text=True,
                          timeout=60).stdout.split()
    worst = default("CAPTURE_LOSS_ROSTER_TIMEOUT") + len(cams) * (
        default("CAPTURE_LOSS_CURL_TIMEOUT") + default("CAPTURE_LOSS_DECIDE_TIMEOUT")
        + default("CAPTURE_LOSS_NOTIFY_TIMEOUT"))
    limit = int(_unit("capture-loss-alert-watchdog.service")["TimeoutStartSec"])
    assert cams and worst < limit, (worst, limit, cams)
    assert 'timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify' in s, "the page is bounded too"
