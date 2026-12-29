"""No script and no workflow hands a token to a program as an argument: every account of the box reads it with ps."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEADER_ARG = re.compile(r"""(-H|--header)[ =]*["']Authorization:[^"']*\$""")


def test_every_authorization_header_goes_over_stdin():
    files = subprocess.run(["git", "ls-files", "scripts", ".github"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.split()
    assert len(files) > 100
    found = [f"{f}:{n}" for f in files for n, line in
             enumerate((ROOT / f).read_text(errors="replace").splitlines(), 1) if HEADER_ARG.search(line)]
    assert found == []


def test_the_pattern_sees_the_old_form():
    assert HEADER_ARG.search('  -H "Authorization: Bot ${DISCORD_BOT_TOKEN}" \\')
    assert not HEADER_ARG.search("printf 'Authorization: Bot %s' \"$t\" | curl -H @-")
