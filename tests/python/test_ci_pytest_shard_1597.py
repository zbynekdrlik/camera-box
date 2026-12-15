"""Issue 1597: the Python harness suite runs on TWO runners at once (a matrix of shards).

On one 4-vCPU runner the suite is CPU-bound: CI run 49432355218 spent 147 worker-minutes over 653 files, and its
4 xdist workers ended within 1.3 min of each other at 36-37 min. No file order inside one job gets under 30 min, so
`scripts/ci_pytest_shard.py DIR K N` gives each of N runners its own files. What this pins:
  * the partition: every `test_*.py` of the REAL tests/python lands in exactly one shard, none twice, none lost;
  * a file's shard depends only on its own name (adding a file never moves another one);
  * a bad K / N, a missing dir and an empty shard are refused by name, never an empty file list (an empty list
    would make pytest run the WHOLE dir, or a shard job pass with no tests);
  * ci.yml's matrix, the per-shard invocation and the gate job that keeps the required check name.
"""
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHARD = REPO / "scripts" / "ci_pytest_shard.py"
CI = REPO / ".github" / "workflows" / "ci.yml"
SUITE = REPO / "tests" / "python"


def _shard(*args, cwd=REPO):
    return subprocess.run([sys.executable, str(SHARD)] + [str(a) for a in args], capture_output=True, text=True,
                          cwd=str(cwd), timeout=60)


def _files(r):
    assert r.returncode == 0, (r.stdout, r.stderr)
    return r.stdout.split()


def _job(name):
    text = CI.read_text()
    start = text.index("\n  %s:\n" % name)
    nxt = re.search(r"\n  [a-z][a-z0-9-]*:\n", text[start + 1:])
    return text[start:start + 1 + nxt.start()] if nxt else text[start:]


def test_the_real_suite_splits_into_complete_disjoint_shards():
    want = sorted("tests/python/" + p.name for p in SUITE.glob("test_*.py"))
    assert len(want) > 100, len(want)
    shards = [_files(_shard("tests/python", k, 2)) for k in (1, 2)]
    got = shards[0] + shards[1]
    assert sorted(got) == want, set(want) ^ set(got)
    assert len(got) == len(set(got)), [f for f in got if got.count(f) > 1]
    assert all(shards), [len(s) for s in shards]


def test_a_file_goes_where_the_crc32_of_its_name_says(tmp_path):
    for name in ("test_a.py", "test_b.py", "test_c.py", "test_dd.py", "test_e.py", "test_f.py"):
        (tmp_path / name).write_text("")
    (tmp_path / "fakes_shared.py").write_text("")        # a helper module: never a test file
    (tmp_path / "conftest.py").write_text("")
    for n in (2, 3):
        for k in range(1, n + 1):
            r = _shard(tmp_path, k, n)
            if r.returncode == 3:                         # an empty shard of a tiny dir is refused (below)
                continue
            got = [Path(f).name for f in _files(r)]
            assert got == sorted(got), got
            want = sorted(f for f in ("test_a.py", "test_b.py", "test_c.py", "test_dd.py", "test_e.py", "test_f.py")
                          if zlib.crc32(f.encode()) % n == k - 1)
            assert got == want, (n, k, got, want)


def test_adding_a_file_never_moves_another(tmp_path):
    for i in range(40):
        (tmp_path / ("test_f%02d.py" % i)).write_text("")
    before = {k: set(_files(_shard(tmp_path, k, 2))) for k in (1, 2)}
    (tmp_path / "test_new.py").write_text("")
    after = {k: set(_files(_shard(tmp_path, k, 2))) for k in (1, 2)}
    for k in (1, 2):
        assert before[k] <= after[k], k
    assert sum(len(after[k] - before[k]) for k in (1, 2)) == 1


def test_the_paths_are_relative_to_the_dir_argument(tmp_path):
    (tmp_path / "sub").mkdir()
    for i in range(20):
        (tmp_path / "sub" / ("test_x%02d.py" % i)).write_text("")
    for f in _files(_shard("sub", 1, 2, cwd=tmp_path)) + _files(_shard("sub", 2, 2, cwd=tmp_path)):
        assert f.startswith("sub/") and (tmp_path / f).is_file(), f


def test_bad_arguments_are_refused_by_name(tmp_path):
    (tmp_path / "test_a.py").write_text("")
    for args, word in (((tmp_path, 0, 2), "K"), ((tmp_path, 3, 2), "K"), ((tmp_path, 1, 0), "N"),
                       ((tmp_path, "x", 2), "K"), ((tmp_path, 1, "two"), "N"), ((tmp_path, 1), "usage"),
                       ((tmp_path / "nope", 1, 2), "no such directory")):
        r = _shard(*args)
        assert r.returncode == 2 and r.stdout == "", (args, r.returncode, r.stdout)
        assert word in r.stderr, (args, r.stderr)


def test_an_empty_shard_is_refused_never_an_empty_list(tmp_path):
    (tmp_path / "test_only.py").write_text("")
    empty = 2 - zlib.crc32(b"test_only.py") % 2          # the shard that gets nothing
    r = _shard(tmp_path, empty, 2)
    assert r.returncode == 3 and r.stdout == "", (r.returncode, r.stdout)
    assert "no test file" in r.stderr, r.stderr
    (tmp_path / "no-tests").mkdir()
    r = _shard(tmp_path / "no-tests", 1, 1)
    assert r.returncode == 3 and r.stdout == "" and "no test file" in r.stderr, (r.returncode, r.stderr)


def test_ci_runs_the_python_suite_as_a_matrix_of_shards():
    job = _job("python-tests")
    m = re.search(r"\n    strategy:\n      fail-fast: false\n      matrix:\n        shard: \[([0-9, ]+)\]\n", job)
    assert m, job[:600]
    shards = [int(s) for s in m.group(1).split(",")]
    assert shards == list(range(1, len(shards) + 1)) and len(shards) >= 2, shards
    assert "    name: Python harness tests (${{ matrix.shard }}/%d)\n" % len(shards) in job, job[:300]
    step = re.search(r"- name: Run harness unit tests[^\n]*\n(.*?)(?=\n      - name:|\Z)", job, re.S).group(1)
    run = [line.strip() for line in step.splitlines() if line.strip().startswith("run:")]
    assert len(run) == 1, step
    want = ('run: python -m pytest -p xdist -n auto --dist loadfile -v '
            '$(python3 scripts/ci_pytest_shard.py tests/python ${{ matrix.shard }} %d)' % len(shards))
    assert run[0] == want, run[0]


def test_a_shard_with_a_refused_list_fails_the_step():
    """`$(...)` in a run line does not stop bash on the script's failure: the step must check the list first."""
    job = _job("python-tests")
    step = re.search(r"- name: Run harness unit tests[^\n]*\n(.*?)(?=\n      - name:|\Z)", job, re.S).group(1)
    assert "- name: List this shard's test files" in job, job
    lst = re.search(r"- name: List this shard's test files\n(.*?)(?=\n      - name:|\Z)", job, re.S).group(1)
    n = len(re.search(r"shard: \[([0-9, ]+)\]", job).group(1).split(","))
    assert "python3 scripts/ci_pytest_shard.py tests/python ${{ matrix.shard }} %d" % n in lst, lst
    assert job.index("- name: List this shard's test files") < job.index("- name: Run harness unit tests"), job
    assert 'PYTEST_DISABLE_PLUGIN_AUTOLOAD: "1"' in step, step


def test_the_gate_job_keeps_the_required_check_name_and_needs_every_shard():
    gate = _job("python-tests-gate")
    assert "    name: Python harness tests\n" in gate, gate
    assert re.search(r"\n    needs: \[?python-tests\]?\n", gate), gate
    assert "    if: always()\n" in gate, gate
    run = gate[gate.index("run:"):]
    assert '"${{ needs.python-tests.result }}"' in run and '= success' in run, run
    assert "exit 1" in run, run


def test_the_gate_job_fails_unless_the_shards_passed(tmp_path):
    gate = _job("python-tests-gate")
    body = re.search(r"run: \|\n((?:          .*\n?)+)", gate).group(1)
    script = "\n".join(line[10:] for line in body.splitlines())
    for result, rc in (("success", 0), ("failure", 1), ("cancelled", 1), ("skipped", 1), ("", 1)):
        text = script.replace("${{ needs.python-tests.result }}", result)
        f = tmp_path / ("gate-%s.sh" % (result or "empty"))
        f.write_text("set -euo pipefail\n" + text)
        r = subprocess.run(["bash", str(f)], capture_output=True, text=True, timeout=30)
        assert r.returncode == rc, (result, r.returncode, r.stdout, r.stderr)


def test_the_release_needs_list_still_waits_for_every_shard():
    """`needs: [..., python-tests, ...]` on a matrix job waits for every shard and needs each to pass."""
    text = CI.read_text()
    needs = [line for line in text.splitlines() if line.strip().startswith("needs: [lint, test, coverage")]
    assert len(needs) == 1 and re.search(r"[ \[]python-tests[,\]]", needs[0]), needs
