"""The GitHub token of setup-strih.sh is in no program's arguments, where every account of the box reads it with ps."""
import os
import re
import subprocess
from pathlib import Path

SETUP = Path(__file__).resolve().parents[2] / "scripts" / "setup-strih.sh"


def _downloads():
    """Every curl statement of the script that names the token, with its continued lines."""
    text = SETUP.read_text().replace("\\\n", " ")
    return [ln.strip() for ln in text.splitlines() if "curl " in ln and "GH_TOKEN" in ln]


def test_both_downloads_are_found():
    assert len(_downloads()) == 2


def test_curl_gets_the_token_on_stdin_and_never_as_an_argument(tmp_path):
    fake = tmp_path / "curl"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT/args"\ncat > "$OUT/stdin"\n')
    fake.chmod(0o755)
    for statement in _downloads():
        call = re.split(r"2>/dev/null", statement)[0]
        env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "OUT": str(tmp_path),
               "GH_TOKEN": "tok-under-test", "GENLOCK_REPO": "o/r", "_bss": "x.py"}
        r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + call], env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        args = (tmp_path / "args").read_text()
        assert "tok-under-test" not in args, statement
        assert "@-" in args.splitlines()
        assert (tmp_path / "stdin").read_text() == "Authorization: token tok-under-test\n"
