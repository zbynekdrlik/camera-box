#!/usr/bin/env python3
"""Print the test files of shard K of N for one CI runner (issue 1597).

Usage: ci_pytest_shard.py DIR K N

The Python harness suite is CPU-bound: on one 4-vCPU runner its xdist workers all end together at
~37 min (CI run 49432355218: 147 worker-minutes over 653 files). The ci.yml `python-tests` job is a
matrix of N shards; each runs pytest over the files this prints for it.

- A file's shard is crc32(its file name) % N: it depends on the file alone, so a new test file never
  moves another one to the other runner.
- Every `test_*.py` directly in DIR lands in exactly one shard. Helper modules and conftest.py are not
  test files; pytest still loads DIR's conftest.py for the files it runs.
- Paths are printed relative to the current directory, as DIR was given, one per line, sorted.
- Exit 2: a usage error (K not in 1..N, N < 1, a missing DIR). Exit 3: the shard has no test file.
  Never an empty list: pytest given no file runs the whole current directory.
"""
import sys
import zlib
from pathlib import Path


def shard_of(name, n):
    """0-based shard of a test file name among N shards."""
    return zlib.crc32(name.encode("utf-8")) % n


def shard_files(directory, k, n):
    """Sorted `DIR/test_*.py` paths (as strings, DIR as given) of 1-based shard K of N."""
    return sorted(str(Path(directory) / p.name) for p in Path(directory).glob("test_*.py")
                  if p.is_file() and shard_of(p.name, n) == k - 1)


def _int(text, what):
    try:
        return int(text)
    except ValueError:
        raise SystemExit(_usage("%s must be a whole number, got %r" % (what, text)))


def _usage(msg):
    print("ci_pytest_shard: %s (usage: ci_pytest_shard.py DIR K N)" % msg, file=sys.stderr)
    return 2


def main(argv):
    if len(argv) != 3:
        return _usage("expected 3 arguments, got %d" % len(argv))
    directory, k, n = argv[0], _int(argv[1], "K"), _int(argv[2], "N")
    if n < 1:
        return _usage("N must be at least 1, got %d" % n)
    if not 1 <= k <= n:
        return _usage("K must be in 1..%d, got %d" % (n, k))
    if not Path(directory).is_dir():
        return _usage("no such directory: %s" % directory)
    files = shard_files(directory, k, n)
    if not files:
        print("ci_pytest_shard: shard %d of %d has no test file in %s -- refusing an empty list "
              "(pytest would run the whole directory)" % (k, n, directory), file=sys.stderr)
        return 3
    print("\n".join(files))
    print("ci_pytest_shard: shard %d of %d = %d test file(s) of %s" % (k, n, len(files), directory),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
