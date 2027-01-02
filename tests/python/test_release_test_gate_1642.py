"""issue 1642: a release waits for dcontroller's release test, on the versions this commit pins."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_test_gate.py"
sys.path.insert(0, str(SCRIPT.parent))
import release_test_gate as gate  # noqa: E402

CALLER = "mediabox@9.9.9"


def _report(**over):
    p = gate.pins()
    doc = {"kind": "release", "venue": "snv", "youtube": True, "verdict": "pass", "steps": [
        {"step": "versions", "ok": True, "lines": [
            f"cam2: bkshading-relay {p['bkshading-relay']}, cambox-tally {p['cambox-tally']}, dsync 2.0.1, vcapture {p['vcapture']}+g192f9c78eb",
            f"cam3: intercom-cambox {p['intercom-cambox']}, vcapture {p['vcapture']}+g192f9c78eb",
            f"strih: intercom-hub {p['intercom-hub']}, obs v{p['obs']}, vswitcher {p['vswitcher']}"]},
        {"step": "video", "ok": True, "lines": ["w01-CAM2: 0 pictures twice, 0 missing"]}]}
    doc.update(over)
    return doc


def test_a_pass_on_the_pinned_versions_is_a_pass():
    assert gate.judge(_report(), "success", gate.pins()) == []


@pytest.mark.parametrize("over, conclusion, said", [
    ({"verdict": "fail"}, "failure", "verdict is 'fail'"),
    ({"youtube": False}, "success", "youtube is False"),
    ({"venue": "pp"}, "success", "venue is 'pp'"),
    ({"kind": "rig"}, "success", "kind is 'rig'"),
    ({}, "cancelled", "the run ended cancelled"),
    ({"steps": []}, "success", "no version of vcapture"),
    ({"steps": None}, "success", "without a report"),
])
def test_whatever_is_not_a_proven_pass_is_refused(over, conclusion, said):
    assert said in " | ".join(gate.judge(_report(**over), conclusion, gate.pins()))


def test_a_failed_step_is_named_with_its_own_words():
    doc = _report()
    doc["steps"].append({"step": "picture", "ok": False, "lines": ["cam3, window 1: 7 missing (limit 1)"]})
    assert gate.judge(doc, "success", gate.pins()) == ["picture: cam3, window 1: 7 missing (limit 1)"]


def test_a_test_of_another_version_proves_nothing_about_this_release():
    doc = _report()
    doc["steps"][0]["lines"][1] = "cam3: intercom-cambox 2.0.11, vcapture 0.0.1+gabc"
    why = gate.judge(doc, "success", gate.pins())
    assert len(why) == 1 and why[0].startswith("cam3 runs vcapture 0.0.1, this release pins ")


GH = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
open(os.environ["LOG"], "a").write(" ".join(a) + "\\n")
if a[0] == "api" and a[1].endswith("/dispatches"):
    print(os.environ.get("STARTED", '{"workflow_run_id": 77}'))
elif a[0] == "api":
    print(json.dumps({"status": "completed", "conclusion": "success", "display_title": os.environ["TITLE"]}))
elif a[:2] == ["run", "download"]:
    d = a[a.index("-D") + 1]; os.makedirs(d); open(d + "/report.json", "w").write(os.environ["REPORT"])
"""


def _run(tmp_path, *args, **env):
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir(exist_ok=True)
    gh.write_text(GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    e = {**os.environ, "PATH": f"{gh.parent}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"),
         "GITHUB_OUTPUT": str(tmp_path / "out"), "TITLE": f"release test of snv for {CALLER}", "REPORT": json.dumps(_report()), **env}
    p = subprocess.run([sys.executable, str(SCRIPT), *args], env=e, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def _measure(tmp_path, **env):
    return _run(tmp_path, "measure", "--caller", CALLER, "--run-id", "77", "--out", str(tmp_path / "rt"), "--poll-s", "0", **env)


def test_it_starts_the_test_with_youtube_once_and_hands_over_the_run(tmp_path):
    rc, out = _run(tmp_path, "start", "--caller", CALLER)
    assert rc == 0, out
    assert (tmp_path / "out").read_text() == "run_id=77\n"
    log = (tmp_path / "log").read_text()
    assert log.count("dispatches") == 1
    for want in ("inputs[venue]=snv", "inputs[youtube]=true", f"inputs[caller]={CALLER}", "return_run_details=true"):
        assert want in log


def test_a_start_that_names_no_run_fails(tmp_path):
    rc, out = _run(tmp_path, "start", "--caller", CALLER, STARTED="{}")
    assert rc == 1 and "was not started" in out and not (tmp_path / "out").exists()


def test_the_verdict_comes_from_the_report_of_our_own_run(tmp_path):
    rc, out = _measure(tmp_path)
    assert rc == 0 and "PASSED" in out, out


def test_somebody_elses_run_or_a_missing_report_is_no_pass(tmp_path):
    rc, out = _measure(tmp_path, TITLE="release test of snv for restreamer@1.1.0")
    assert rc == 1 and "not the test for" in out
    rc, out = _measure(tmp_path, REPORT="")
    assert rc == 1


def _boxes(**over):
    """What each SNV box answers on :8893, as the machine service writes it."""
    p = {**gate.pins(), **over}
    cam = [("vcapture", p["vcapture"] + "+g192f9c78eb"), ("bkshading-relay", p["bkshading-relay"]), ("cambox-tally", p["cambox-tally"])]
    docs = {"strih-snv": [("obs", "v" + p["obs"]), ("vswitcher", p["vswitcher"]), ("intercom-hub", p["intercom-hub"])],
            "stream-snv": [("obs", "v" + gate.pins()["obs"])],
            "cam2": cam + [("intercom-cambox", None)], "cam3": cam + [("intercom-cambox", p["intercom-cambox"])]}
    return {box: {"services": [{"id": i, "version": v} for i, v in rows]} for box, rows in docs.items()}


def test_a_rig_with_every_pin_is_ready():
    assert gate.not_ready(_boxes(), gate.pins()) == []


def test_a_program_that_was_not_installed_is_named_before_the_test():
    """30.12.2026, 2.5.0: OBS on strih-snv, switched off beside vswitcher, was one release behind."""
    why = gate.not_ready(_boxes(obs="1.2.2"), gate.pins())
    assert len(why) == 1 and why[0].startswith("strih-snv runs obs 1.2.2, this release pins ")


def test_a_box_that_does_not_answer_is_not_ready():
    docs = _boxes()
    docs["stream-snv"] = None
    assert gate.not_ready(docs, gate.pins()) == ["stream-snv does not tell its versions"]


COMMIT = "a" * 40


def _old_vswitcher(last=None, **over):
    docs = _boxes(vswitcher="1.0.0", **over)
    if last is not None:
        docs["strih-snv"]["update"] = {"last_run": last}
    return docs


@pytest.mark.parametrize("last", [
    {"commit": "b" * 40, "programs": {"vswitcher": {"result": "none"}}},           # it has not seen this merge yet
    {"commit": COMMIT, "programs": {"vswitcher": {"result": "waits"}}},            # the computer is not free
    {"error": "no bundle", "programs": {}},
])
def test_a_computer_that_installs_itself_is_waited_for(last):
    assert gate.still_coming(_old_vswitcher(last), gate.pins(), COMMIT)


@pytest.mark.parametrize("docs", [
    _old_vswitcher(),                                                               # installed by hand
    _old_vswitcher({"commit": COMMIT, "programs": {"vswitcher": {"result": "back"}}}),
    _old_vswitcher({"commit": COMMIT, "programs": {"vswitcher": {"result": "broken"}}}),
    _old_vswitcher({"commit": COMMIT, "programs": {"vswitcher": {"result": "none"}}}),
    _old_vswitcher({"commit": "b" * 40, "programs": {}}, obs="1.2.2"),              # nobody brings OBS
    {**_old_vswitcher({"programs": {}}), "cam2": None},
])
def test_what_nobody_brings_is_not_waited_for(docs):
    assert not gate.still_coming(docs, gate.pins(), COMMIT)


@pytest.mark.parametrize("program", ["vcapture", "intercom-cambox", "cambox-tally", "bkshading-relay"])
def test_a_camera_brings_its_programs_itself(program):
    docs = _boxes(**{program: "1.0.0"})
    for cam in (d for name, d in docs.items() if name.startswith("cam")):
        cam["update"] = {"last_run": {"commit": COMMIT, "programs": {program: {"result": "waits"}}}}
    assert gate.still_coming(docs, gate.pins(), COMMIT)


def test_a_program_that_just_restarts_is_waited_for_and_then_it_is_ready(monkeypatch, capsys):
    starting = _old_vswitcher({"commit": COMMIT, "programs": {}})
    starting["strih-snv"]["services"][1]["version"] = None
    rounds = [_old_vswitcher({"programs": {}}), starting, _boxes()]
    monkeypatch.setattr(gate, "snv_boxes", lambda: {b: b for b in _boxes()})
    monkeypatch.setattr(gate, "read_box", lambda box: rounds[0][box])
    monkeypatch.setattr(gate.time, "sleep", lambda s: rounds.pop(0))
    assert gate.main(["ready", "--commit", COMMIT, "--wait-min", "1"]) == 0
    assert len(rounds) == 1 and "every pin of this release runs" in capsys.readouterr().out


@pytest.mark.parametrize("silent_s,rc", [(180, 0), (-1, 1)])
def test_a_machine_service_that_replaces_itself_is_waited_for_a_moment(monkeypatch, silent_s, rc):
    coming = _old_vswitcher({"programs": {}})
    rounds = [coming, {**coming, "strih-snv": None}, {**_boxes(), "cam2": None}, _boxes()]
    monkeypatch.setattr(gate, "SILENT_S", silent_s)
    monkeypatch.setattr(gate, "snv_boxes", lambda: {b: b for b in _boxes()})
    monkeypatch.setattr(gate, "read_box", lambda box: rounds[0][box])
    monkeypatch.setattr(gate.time, "sleep", lambda s: rounds.pop(0))
    assert gate.main(["ready", "--commit", COMMIT, "--wait-min", "1"]) == rc


def test_the_strih_brings_the_hub_of_the_intercom_itself():
    docs = _boxes(**{"intercom-hub": "1.0.0"})
    docs["strih-snv"]["update"] = {"last_run": {"commit": COMMIT, "programs": {"intercom-hub": {"result": "waits"}}}}
    assert gate.still_coming(docs, gate.pins(), COMMIT)


def test_by_hand_it_does_not_wait(monkeypatch):
    docs = _old_vswitcher({"programs": {}})
    monkeypatch.setattr(gate, "snv_boxes", lambda: {b: b for b in docs})
    monkeypatch.setattr(gate, "read_box", docs.get)
    monkeypatch.setattr(gate.time, "sleep", lambda s: pytest.fail("it waited"))
    assert gate.main(["ready"]) == 1


def test_it_reads_the_two_pcs_and_the_active_cameras_of_snv(monkeypatch):
    monkeypatch.setenv("CAMERA_ACTIVE_SET", "cam2 cam5")
    assert sorted(gate.snv_boxes()) == ["cam2", "cam5", "stream-snv", "strih-snv"]
    assert all(u.startswith("http://") and u.endswith(":8893/api/status") for u in gate.snv_boxes().values())


def test_the_deploy_checks_the_pins_so_a_test_is_not_asked_for_in_vain():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    last = jobs["deploy-fleet"]["steps"][-1]
    assert last["run"] == 'python3 scripts/release_test_gate.py ready --commit "$GITHUB_SHA" --wait-min 100'
    assert "candidate" in jobs["deploy-fleet"]["needs"], "nothing to wait for before the bundle is offered"
    assert "if" not in last and "continue-on-error" not in last


def test_the_release_waits_for_it_and_only_main_starts_it():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    job = jobs["release-test"]
    assert "release-test" in jobs["release-tag"]["needs"] and "if" in jobs["release-tag"]
    assert "always()" not in jobs["release-tag"]["if"]
    assert job["needs"] == ["deploy-fleet"] and job["environment"] == "start-runs"
    assert job["if"] == "github.ref == 'refs/heads/main' && github.event_name == 'push'"
    steps = {s["name"]: s for s in job["steps"] if "name" in s}
    assert all("if" not in s and "continue-on-error" not in s for s in job["steps"])
    assert steps["Start it"]["env"] == {"GH_TOKEN": "${{ secrets.START_DCONTROLLER_TOKEN }}"}
    assert steps["Wait for its verdict"]["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert steps["Wait for its verdict"]["run"] == (
        'python3 scripts/release_test_gate.py measure --caller "$CALLER" --run-id "${{ steps.start.outputs.run_id }}" '
        '--out "$RUNNER_TEMP/release-test"')
