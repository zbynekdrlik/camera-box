"""issue 1441 review round 1 -- the venue table (scripts/lib/avsync-venues.sh):

1. AVSYNC_VENUES is never glob-expanded.
2. The table is derived once per pass: its warnings are printed once, not per accessor call.
3. A cache inherited from the environment is never trusted.
"""

import pathlib
import subprocess
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_REPORT = _ROOT / "scripts" / "avsync-report-post.sh"
_VENUES = _ROOT / "scripts" / "lib" / "avsync-venues.sh"


# ── 1. AVSYNC_VENUES is never glob-expanded ──────────────────────────────────────────────────────


def test_avsync_venues_is_never_glob_expanded(tmp_path):
    (tmp_path / "snv").write_text("")
    (tmp_path / "pp").write_text("")
    p = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; avsync_selected_venues', "x", str(_VENUES)],
        env={"PATH": "/usr/bin:/bin", "AVSYNC_VENUES": "*"}, cwd=tmp_path,
        capture_output=True, text=True,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout == "", "a '*' must not expand to the files named snv / pp"
    assert "'*'" in p.stderr


# ── 2. the table is derived once per pass ────────────────────────────────────────────────────────


def test_the_table_warnings_print_once_per_pass(tmp_path):
    p = subprocess.run(
        ["bash", str(_REPORT), "--dry-run"],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "AVSYNC_REPORT_FETCH_CMD": "true",
             "AVSYNC_REPORT_STATE_FILE": str(tmp_path / "report-state.json"),
             "AVSYNC_VENUE_TABLE": f"snv|stream-snv|{STREAM_SNV}|obs-e2e-test\nbad|-x|h|k\n"},
        capture_output=True, text=True, timeout=60,
    )
    assert p.returncode == 0, p.stderr
    assert p.stderr.count("dropping malformed row") == 1, p.stderr


# ── review round 2 ───────────────────────────────────────────────────────────────────────────────


def test_an_inherited_cache_is_never_trusted():
    # only an in-process avsync_venue_table_load may fill the cache: variables inherited from the
    # environment are dropped at source time, so an injected unvalidated row never reaches a caller.
    key = subprocess.run(
        ["bash", "-c", '. "$1"; _avsync_venue_cache_key', "x", str(_VENUES)],
        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
    ).stdout
    p = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; avsync_venue_table', "x", str(_VENUES)],
        env={"PATH": "/usr/bin:/bin", "_AVSYNC_VENUE_ROWS_KEY": key,
             "_AVSYNC_VENUE_ROWS": "evil|b|h;rm|k"},
        capture_output=True, text=True,
    )
    assert p.returncode == 0, p.stderr
    assert "evil" not in p.stdout
    assert p.stdout.splitlines() == [
        "pp|stream-pp|stream-pp.remote.lan|stream-pp",
        f"snv|stream-snv|{STREAM_SNV}|stream-snv",
    ]
