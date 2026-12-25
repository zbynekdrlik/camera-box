"""Issue 1624 -- the release measurement cuts each YouTube ingest once and judges EVERY frame around it:
restreamer's fault call, the watch that makes it once, the hole-free tiles and their verdict."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_av_gate_session_1404 import _box, _run as _session  # noqa: E402
from test_youtube_leg_e2e_1404 import T0, _live, _run, _state, scripted_fakes  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import e2e_report_youtube as rep  # noqa: E402
import youtube_leg_e2e as yle  # noqa: E402
import youtube_leg_host as ylh  # noqa: E402
import youtube_leg_tiles as ylt  # noqa: E402
import youtube_leg_verdict as ylv  # noqa: E402

CLEAN = {"dup": 0, "skip": 0, "unjudged": 0, "unanchored_s": 0.01, "vod_blind_s": 0.0, "vod_ends_early_s": None}


def _schedule(n=10, secs=30):
    return [{"cambox": f"CAM{i % 3}", "start_ns": int((T0 + i * secs) * 1e9),
             "end_ns": int((T0 + (i + 1) * secs) * 1e9)} for i in range(n)]


def _tiles(bad=None, **counts):
    return [{"name": n, "start_utc": a, "end_utc": b, "dupskip": dict(CLEAN, **(counts if n == bad else {}))}
            for n, a, b in ylt.tiles_from_schedule(_schedule())]


# ------------------------------------------------------------------ the tiles

def test_the_tiles_leave_no_hole_and_hold_every_camera_cut_inside():
    tiles = ylt.tiles_from_schedule(_schedule())
    assert tiles[0][1] == T0 and tiles[-1][2] == pytest.approx(T0 + 300 - ylt.TILE_TAIL_S)
    assert all(a[2] == b[1] for a, b in zip(tiles, tiles[1:]))
    for cut in (T0 + 30 * i for i in range(1, 10)):
        assert any(a + 5 < cut < b - 5 for _, a, b in tiles), cut


@pytest.mark.parametrize("n", (1, 2))
def test_a_short_sweep_is_still_covered(n):
    tiles = ylt.tiles_from_schedule(_schedule(n))
    assert [(t[1], t[2]) for t in tiles] == [(T0, T0 + 30 * n - ylt.TILE_TAIL_S)]
    assert ylt.tiles_from_schedule([]) == []


def _verdict(tiles, faults):
    w = {"name": "w01", "errors": [], "dupskip": dict(CLEAN), "av": {"delta_ms": 0.0}, "covered_fraction": 1.0,
         "coverage": {"rec_cadence_pct": 100.0, "vod_cadence_pct": 100.0},
         "audio": {"blocks": 100, "lag_jumps": 0, "low_corr": 0, "silent": 0}}
    v = ylv.verdict([w], [], tiles, faults)
    return v, [r for r in v["reasons"] if "audio" not in r]


def test_clean_tiles_pass_and_name_the_windows_around_each_death():
    v, reasons = _verdict(_tiles(), [("primary", T0 + 170), ("backup", T0 + 270)])
    assert reasons == [] and v["criteria"]["dupskip"] == "PASS"
    assert [(f["ingest"], len(f["tiles"]), f["dup"], f["skip"]) for f in v["faults"]] == \
        [("primary", 2, 0, 0), ("backup", 1, 0, 0)]


def test_a_death_is_looked_for_in_the_pictures_that_were_being_sent():
    """Run 51225949066 (23.12.2026): the backup died at 04:34:22.96; the VOD jumped at the pictures captured at
    04:32:17 to 04:32:20, because restreamer sends about 125 s behind the capture. The verdict named t06/t07."""
    cut = 1798000462.964
    tiles = [{"name": n, "start_utc": a, "end_utc": b, "dupskip": dict(CLEAN, **({"dup": 11, "skip": 11} if n == "t02" else {}))}
             for n, a, b in (("t01", 1798000270.096, 1798000315.453), ("t02", 1798000315.453, 1798000345.646),
                             ("t03", 1798000345.646, 1798000375.818), ("t04", 1798000375.818, 1798000496.783))]
    v, reasons = _verdict(tiles, [("backup", cut)])
    assert "t02" in v["faults"][0]["tiles"] and (v["faults"][0]["dup"], v["faults"][0]["skip"]) == (11, 11)
    assert any("backup" in x and "11 skip" in x for x in reasons), reasons


def test_a_death_whose_pictures_lie_before_the_recording_is_not_judged():
    """The same run's primary: cut 98 s into the recording, its pictures lay 28 s before it, reported as 0 / 0."""
    v, reasons = _verdict(_tiles(), [("primary", T0 + 98)])
    assert v["criteria"]["dupskip"] == "UNKNOWN" and v["faults"][0]["dup"] is None, v
    assert any("primary" in x and "outside the judged recording" in x for x in reasons), reasons


def test_a_loss_after_a_death_fails_and_names_the_ingest():
    tiles = _tiles()
    hit = tiles[ylt.around(tiles, T0 + 270)[0]]["name"]
    v, reasons = _verdict(_tiles(hit, skip=3), [("backup", T0 + 270)])
    assert v["overall"] == "FAIL" and v["criteria"]["dupskip"] == "FAIL"
    assert v["faults"][0]["skip"] == 3 and any("backup" in r and "3 skip" in r for r in reasons)


def test_a_loss_at_a_camera_cut_without_a_death_fails_too():
    v, _ = _verdict(_tiles("t04", dup=1), [])
    assert v["overall"] == "FAIL" and v["criteria"]["dupskip"] == "FAIL"


@pytest.mark.parametrize("tiles, faults, needle", [
    (_tiles()[:3] + _tiles()[4:], [], "a hole between"),
    (_tiles(), [("primary", T0 + 900)], "outside the judged recording"),
    ([], [("primary", T0 + 90)], "no tile was judged"),
    (_tiles("t02", dup=None, error="the painter restarted"), [], "the painter restarted"),
])
def test_what_was_not_judged_is_unknown(tiles, faults, needle):
    v, reasons = _verdict(tiles, faults)
    assert v["criteria"]["dupskip"] == "UNKNOWN" and any(needle in r for r in reasons), reasons


# ------------------------------------------------------------------ restreamer's call

def test_the_fault_call_posts_the_ingest_and_returns_its_time(tmp_path):
    import http.server
    import threading
    calls, answer = [], [200, {"last_pushed_chunk_id": 77, "unix_ms": 1797958400500}]

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps(answer[1]).encode()
            self.send_response(answer[0])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        env, tok, _ = _box(tmp_path)
        rc, out, _ = _session(env, url, tok, "fault", "--id", "s1", "--ingest", "backup")
        assert rc == 0 and out["unix_ms"] == 1797958400500 and out["last_pushed_chunk_id"] == 77
        assert calls == [("/api/v1/av-gate/session/s1/fault", {"alias": "e2e rtmp", "ingest": "backup"})]
        answer[:] = [409, {"error": "not_ready"}]
        rc, out, _ = _session(env, url, tok, "fault", "--id", "s1", "--ingest", "primary")
        assert rc == 2 and "not_ready" in out["reason"] and len(calls) == 2  # never retried
    finally:
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ the watch + the block

def _watched(tmp_path, answers):
    fk = scripted_fakes(tmp_path)
    for rc, out in answers:
        fk.script("session", "fault", rc, out)
    d = _live(fk, tmp_path)
    # T0 + 60 is long past: both cuts are due as soon as the record start is known
    r = _run(fk, d, "watch", "--parent", str(os.getpid()), "--poll", "0.05", "--max-s", "0.5",
             "--faults", "primary:1,backup:2")
    assert r.returncode == 0, r.stdout + r.stderr
    return fk, _state(d)


def test_the_watch_cuts_each_ingest_exactly_once(tmp_path):
    fk, st = _watched(tmp_path, [(0, {"ok": True, "unix_ms": 1000 * (T0 + 150), "last_pushed_chunk_id": 5}),
                                 (0, {"ok": True, "unix_ms": 1000 * (T0 + 250), "last_pushed_chunk_id": 9})])
    cuts = [c for c in fk.calls() if "fault" in c]
    assert [c[c.index("--ingest") + 1] for c in cuts] == ["primary", "backup"]
    assert st["faults_planned"] == ["primary", "backup"]
    assert [(f["ingest"], f["ok"], f["utc"]) for f in st["faults"]] == \
        [("primary", True, T0 + 150), ("backup", True, T0 + 250)]
    assert ylt.plan_problems(st["faults_planned"], st["faults"]) == []


def test_a_refused_cut_is_kept_and_never_retried(tmp_path):
    fk, st = _watched(tmp_path, [(2, {"ok": False, "reason": "HTTP 409 not_ready"})])
    assert len([c for c in fk.calls() if "fault" in c]) == 2 and st["phase"] == "live"
    problems = ylt.plan_problems(st["faults_planned"], st["faults"])
    assert len(problems) == 2 and all("not_ready" in p for p in problems)


def test_a_cut_waits_for_its_time_and_a_missing_one_is_named():
    plan = ylt.parse_plan("primary:90,backup:190")
    assert ylt.due(plan, [], T0, T0 + 89) is None and ylt.due(plan, [], T0, T0 + 91) == "primary"
    assert ylt.due(plan, [{"ingest": "primary"}], T0, T0 + 100) is None
    assert ylt.due(plan, [{"ingest": "primary"}], T0, T0 + 191) == "backup"
    assert "never ran" in ylt.plan_problems(["primary"], [])[0]
    assert ylt.parse_plan("") == []
    with pytest.raises(ValueError):
        ylt.parse_plan("third:5")


def _args(tmp_path):
    p = tmp_path / "schedule.json"
    p.write_text(json.dumps(_schedule()))
    (tmp_path / "verdict").mkdir()
    return type("A", (), {"schedule": str(p), "dir": str(tmp_path), "markers": "m", "probe_bin": "p"})()


def test_the_tool_gets_the_tiles_and_only_the_cuts_that_happened(tmp_path):
    a = _args(tmp_path)
    st = {"vod_id": "v", "record_start_utc": T0, "faults": [{"ingest": "primary", "ok": True, "utc": T0 + 90},
                                                            {"ingest": "backup", "ok": False, "utc": T0 + 190}]}
    host = type("H", (), {"path": staticmethod(lambda *p: "/".join(p))})()
    args = yle._verdict_args(a, st, [], host, "rec", tiles=yle._tiles(a))
    assert args.count("--tiles") == 9 and [args[i + 1] for i, x in enumerate(args) if x == "--faults"] == \
        [f"primary:{T0 + 90:.3f}"]
    # the report-only restreamer-input point judges no fault: it lies before the ingest
    assert "--faults" not in yle._verdict_args(a, st, [], host, "rec")
    assert "youtube_leg_tiles.py" in ylh.TOOL_FILES


def test_a_pass_without_its_planned_death_is_unknown(tmp_path):
    a = _args(tmp_path)
    (tmp_path / "verdict" / "youtube-leg-verdict.json").write_text(json.dumps({"overall": "PASS", "reasons": []}))
    assert yle._read_result(a, 0, [], [], {})[0] == "PASS"
    verdict, reasons, *_ = yle._read_result(a, 0, [], [], {"faults_planned": ["primary"]})
    assert verdict == "UNKNOWN" and "never ran" in reasons[0]


def test_the_report_names_both_deaths():
    block = {"pass": True, "criteria": {}, "windows": [{"dup": 0, "skip": 0}],
             "faults": [{"ingest": "primary", "dup": 0, "skip": 0}, {"ingest": "backup", "dup": None, "skip": None}]}
    text = rep._yt_cells(block)[0][1]
    assert "výpadok hlavného vstupu YouTube: dup 0 / skip 0" in text and "záložného vstupu YouTube: dup ?" in text


BOTH_DEATHS = "primary:170,backup:270"


@pytest.mark.parametrize("asked", (None, BOTH_DEATHS))
def test_the_rig_test_cuts_an_ingest_only_when_asked_to(tmp_path, asked):
    """Owner 25.12.2026 (issue 1665): camera-box's own release test runs YouTube the way a service does."""
    fk = scripted_fakes(tmp_path)
    fk.env.pop("YOUTUBE_LEG_FAULTS")
    if asked:
        fk.env["YOUTUBE_LEG_FAULTS"] = asked
    fk.env.update(E2E_EXECUTE_VERDICT="1", RUN_ID="r")
    out = tmp_path / "out"
    out.mkdir()
    prog = (f". {REPO}/scripts/lib/youtube-leg.sh; stray_session_check_assert() {{ :; }}\n"
            f"youtube_leg_start {REPO}/scripts strih stream newlevel pw {out}; sleep 1; "
            f"tr '\\0' '|' </proc/$(cat {out}/youtube-leg/watch.pid)/cmdline; _youtube_leg_watch_end {out}/youtube-leg")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, env=fk.env, timeout=60)
    assert f"--faults|{asked or ''}|" in r.stdout, r.stdout + r.stderr


def test_no_run_cuts_an_ingest_unless_its_starter_asks_for_it():
    """Owner 25.12.2026 (issue 1678): restreamer's release measurement runs YouTube the way the services do, too."""
    wf = (REPO / ".github/workflows/full-path-e2e.yml").read_text()
    line = [x.strip() for x in wf.splitlines() if x.strip().startswith("YOUTUBE_LEG_FAULTS:")]
    assert line == ["YOUTUBE_LEG_FAULTS: ${{ inputs.youtube_faults }}"]
    declared = wf[wf.index("      youtube_faults:\n"):].split("\n      ")[1:]
    assert 'default: ""' in "\n".join(declared)[:600] and BOTH_DEATHS in "\n".join(declared)[:600]


@pytest.mark.parametrize("late", (0, 12))
def test_the_default_plan_hits_pictures_inside_a_300_s_recording(late):
    plan = ylt.parse_plan(BOTH_DEATHS)
    v, reasons = _verdict(_tiles(), [(i, T0 + at + late) for i, at in plan])
    assert reasons == [] and all(f["tiles"] for f in v["faults"])
    assert not set(v["faults"][0]["tiles"]) & set(v["faults"][1]["tiles"])
