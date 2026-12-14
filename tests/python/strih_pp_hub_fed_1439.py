"""Issue 1439 on strih-pp (24.10.2026, design 6385519443): no deployed strih is hub-fed any more.

The hub-fed shape (all four program facts `none`, which the loader still takes on the strih role) is kept
under test on a synthetic copy of the box facts: strih-pp.env with its four program facts set back to none.
ONE list of those edits, shared by every test that needs the shape (not a test module: pytest collects only
`test_*` files).
"""
from pathlib import Path

BOXES = Path(__file__).resolve().parent.parent.parent / "scripts" / "strih-boxes"

HUB_FED_PAIRS = [("STRIH_PROGRAM_VBAN_STREAMS=strih-obs\n", "STRIH_PROGRAM_VBAN_STREAMS=none\n"),
                 ("STRIH_PROGRAM_VBAN_PORT=6981\n", "STRIH_PROGRAM_VBAN_PORT=none\n"),
                 ("STRIH_PROGRAM_VBAN_RESERVE_MS=40\n", "STRIH_PROGRAM_VBAN_RESERVE_MS=none\n"),
                 ("STRIH_PROGRAM_AUDIO_INPUT=ASIO zvuk\n", "STRIH_PROGRAM_AUDIO_INPUT=none\n")]


def hub_fed_text(t):
    """strih-pp.env TEXT in its VBAN shape, made hub-fed: the four program facts none, and the program-audio sync
    offset none with them (issue 1553: an offset needs a program-audio input; strih-pp carries 34 while it has its
    cameras, i.e. in the `separate` layout, none in `joint`). Each edit must match exactly once."""
    import re
    for old, new in HUB_FED_PAIRS:
        assert t.count(old) == 1, old
        t = t.replace(old, new)
    t, n = re.subn(r"(?m)^STRIH_PROGRAM_AUDIO_SYNC_MS=.*$", "STRIH_PROGRAM_AUDIO_SYNC_MS=none", t)
    assert n == 1, "STRIH_PROGRAM_AUDIO_SYNC_MS"
    return t


def hub_fed_boxes(dest):
    """Copy every box fact file into the new directory DEST, strih-pp.env made hub-fed; returns DEST (for
    STRIH_BOXES_DIR). Each edit must match exactly once, so a fact change fails here by name."""
    import re
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import vban_leg_fakes_1439 as fk
    dest = Path(dest)
    dest.mkdir()
    for f in BOXES.glob("*.env"):
        t = f.read_text()
        if f.stem == "strih-pp":
            # issue 1536: strih-pp takes its program over Dante now; the hub-fed shape starts from its
            # pre-1536 VBAN shape (the rollback the fact file names)
            for k, v in fk.PP_PRE_1536["strih-pp"].items():
                t, n = re.subn(r"(?m)^%s=.*$" % k, "%s=%s" % (k, v), t)
                assert n == 1, k
            t = hub_fed_text(t)
        (dest / f.name).write_text(t)
    return dest
