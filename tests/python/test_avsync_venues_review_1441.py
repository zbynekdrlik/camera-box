"""issue 1441 review -- the venue table (scripts/lib/avsync-venues.sh): a cache inherited from the environment is never trusted.
"""

import pathlib
import subprocess
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_VENUES = _ROOT / "scripts" / "lib" / "avsync-venues.sh"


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
