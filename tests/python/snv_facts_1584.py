"""Issue 1584 (the SNV renumber): an OBS box's address as a test reads it -- from the committed fact, never a
typed literal.

The SNV PCs move to new fixed addresses one PC at a time (the renumber table on issue 1584). The address lives on
ONE fact line (`STRIH_IP` in scripts/strih-boxes/<box>.env, mirrored by its `OBS_FLEET` row, the issue-1361 loader
pins both equal; `.claude/rules/obs-fleet-list.md`). A test that means "strih-snv's address" reads it here, so the
next flip (stream-snv, resolume-snv) needs no test edit. A test whose value has nothing to do with the live fact (a
fixture address, a foreign sender) keeps its literal.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOXES = REPO / "scripts" / "strih-boxes"


def box_fact(box, key, boxes=BOXES):
    """The value of KEY in BOX's committed fact file (`KEY=value`, the value taken literally)."""
    for line in (Path(boxes) / ("%s.env" % box)).read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError("%s: no %s line" % (box, key))


def box_ip(box):
    """BOX's rig-LAN address (its `STRIH_IP` fact)."""
    return box_fact(box, "STRIH_IP")


STRIH_SNV = box_ip("strih-snv")
STREAM_SNV = box_ip("stream-snv")
STRIH_PP = box_ip("strih-pp")
STREAM_PP = box_ip("stream-pp")
