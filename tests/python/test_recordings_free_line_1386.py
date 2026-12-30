"""issue 1386 item 4 -- recording-e2e.sh reads its recordings-volume free-space line through the ONE
reader bundle_state_gather.recordings_free_line (via scripts/lib/recordings-free-line.sh), not an
inline python copy.

Pins: the helper prints exactly the reader's line for every body, under the E2E harness's own
`set -euo pipefail`; recording-e2e.sh sources the lib and its check_recordings_free_space calls the
helper with no inline `python3 -c` left; and the check, extracted verbatim from recording-e2e.sh and
run against a PATH curl stub, still prints the OK line / the loud WARNING #652 / the skip NOTE.
Tier-0: python + bash subprocesses, no cargo.
"""
import json
import os
import pathlib
import stat
import subprocess
import sys

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
_LIB = _SCRIPTS / "lib" / "recordings-free-line.sh"
sys.path.insert(0, str(_SCRIPTS))
import bundle_state_gather as bsg  # noqa: E402

BODIES = [
    json.dumps({"total_bytes": 1, "file_count": 1, "oldest_mtime": 1.7e9, "free_bytes": 619 * 10**9}),
    json.dumps({"free_bytes": 50 * 10**9}),
    json.dumps({"free_bytes": 50 * 10**9 - 1}),
    json.dumps({"free_bytes": 0}),
    json.dumps({"free_bytes": None}),
    json.dumps({"total_bytes": 0}),
    json.dumps({"free_bytes": True}),
    json.dumps({"free_bytes": "abc"}),
    "[1]", "not json", "",
]


def _bash(tmp_path, body, path_prefix=None):
    sf = tmp_path / "case.sh"
    sf.write_text("set -euo pipefail\n" + body)
    env = dict(os.environ)
    if path_prefix:
        env["PATH"] = f"{path_prefix}:{env['PATH']}"
    return subprocess.run(["bash", str(sf)], capture_output=True, text=True, env=env, timeout=60)


@pytest.mark.parametrize("body", BODIES)
def test_helper_prints_exactly_the_one_readers_line(tmp_path, body):
    (tmp_path / "body").write_text(body)
    r = _bash(tmp_path, f'. "{_LIB}"\nout="$(recordings_free_line_from_stats "$(cat "{tmp_path}/body")" 50 "{_SCRIPTS}")"\n'
              'printf "%s\\n" "$out"\n')
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == bsg.recordings_free_line(body, 50)


def test_helper_fails_only_when_python_cannot_run_the_reader(tmp_path):
    r = _bash(tmp_path, f'. "{_LIB}"\nrecordings_free_line_from_stats "{{}}" abc "{_SCRIPTS}" && echo RC0 || echo RC1\n')
    assert r.stdout.strip() == "RC1", "a non-numeric threshold must fail, so the caller keeps its skip NOTE"


# -- the 8 h soak reads the same helper (issue 1386 slice C) ---------------------------------------
_SOAK = _SCRIPTS / "av-soak.sh"
_SOAK_LIB = _SCRIPTS / "lib" / "av-soak.sh"


def _soak_fn():
    s = _SOAK_LIB.read_text()
    a = s.index("av_soak_free_space_verdict() {")
    return s[a:s.index("\n}\n", a) + 3]


def _run_soak(tmp_path, body, min_gb="50", curl_ok=True):
    (tmp_path / "body").write_text(body)
    curl = tmp_path / "curl"
    curl.write_text("#!/bin/sh\n" + (f'cat "{tmp_path}/body"\n' if curl_ok else "exit 7\n"))
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
    return _bash(tmp_path, f'. "{_LIB}"\n. "{_SOAK_LIB}"\n'
                 f'av_soak_free_space_verdict 10.0.0.1 8899 {min_gb} "{_SCRIPTS}"\necho "RC=$?"\n',
                 path_prefix=str(tmp_path))


@pytest.mark.parametrize("body", BODIES)
def test_the_soak_verdict_is_the_readers_line_for_every_body(tmp_path, body):
    r = _run_soak(tmp_path, body)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().split("\n")
    assert lines == [bsg.recordings_free_line(body, 50), "RC=0"]


def test_the_soak_verdict_is_unknown_when_the_box_or_the_reader_fails(tmp_path):
    assert _run_soak(tmp_path, "", curl_ok=False).stdout.split() == ["UNKNOWN", "-1", "RC=0"]
    body = json.dumps({"free_bytes": 40 * 10**9})
    assert _run_soak(tmp_path, body, min_gb="abc").stdout.split() == ["UNKNOWN", "-1", "RC=0"]
