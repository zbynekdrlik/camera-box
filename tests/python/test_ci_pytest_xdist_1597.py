"""Issue 1597: the CI `Python harness tests` job runs the suite in parallel (pytest-xdist).

Serially the ~16 660 tests took 1.5 to 1.8 h per CI run (14.12.2026: 07:23 -> 09:12), longer than every
other job, so the whole dev and main run waited on it. The job keeps PYTEST_DISABLE_PLUGIN_AUTOLOAD (a hermetic
run) and loads xdist BY NAME; `--dist loadfile` keeps each file on one worker, so the tests of one file that
share a real resource (the systemd --user panel-scope test, issue 1465) stay serial among themselves.
What this pins:
  * ci.yml's python-tests job installs pytest-xdist and runs `-p xdist -n auto --dist loadfile` over its shard's files;
  * that exact invocation works with plugin autoload off (a real pytest run over a scratch test dir).
"""
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CI = REPO / ".github" / "workflows" / "ci.yml"


def _python_job():
    text = CI.read_text()
    start = text.index("\n  python-tests:\n")
    nxt = re.search(r"\n  [a-z][a-z0-9-]*:\n", text[start + 1:])
    return text[start:start + 1 + nxt.start()] if nxt else text[start:]


def _run_step(job):
    m = re.search(r"- name: Run harness unit tests[^\n]*\n(.*?)(?=\n      - name:|\Z)", job, re.S)
    assert m, job
    return m.group(1)


def test_the_job_installs_pytest_xdist():
    job = _python_job()
    pip = [line for line in job.splitlines() if "pip install" in line]
    assert pip and any(re.search(r"(^|\s)pytest-xdist(\s|=|$)", line) for line in pip), pip


def test_the_job_runs_the_suite_in_parallel_one_file_per_worker():
    step = _run_step(_python_job())
    assert 'PYTEST_DISABLE_PLUGIN_AUTOLOAD: "1"' in step, step
    run = [line.strip() for line in step.splitlines() if line.strip().startswith("run:")]
    assert len(run) == 1, step
    args = run[0].split()
    assert args[:4] == ["run:", "python", "-m", "pytest"], run
    assert "-p" in args and args[args.index("-p") + 1] == "xdist", run
    assert "-n" in args and args[args.index("-n") + 1] == "auto", run
    assert "--dist" in args and args[args.index("--dist") + 1] == "loadfile", run
    # issue 1597: each matrix shard runs its own files (scripts/ci_pytest_shard.py, pinned in
    # test_ci_pytest_shard_1597.py), never a bare dir that would run the whole suite on every shard
    assert args[-7:-4] == ["$(python3", "scripts/ci_pytest_shard.py", "tests/python"], run


def test_the_invocation_runs_with_plugin_autoload_off(tmp_path):
    for i in range(3):
        (tmp_path / ("test_scratch_%d.py" % i)).write_text("def test_one():\n    assert True\n\n"
                                                           "def test_two():\n    assert 1 + 1 == 2\n")
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "xdist", "-n", "2",
                        "--dist", "loadfile", str(tmp_path)], capture_output=True, text=True, env=env,
                       cwd=str(tmp_path), timeout=120)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "created: 2/2 workers" in r.stdout, r.stdout
    assert "6 passed" in r.stdout, r.stdout
