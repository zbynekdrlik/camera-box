#!/usr/bin/env python3
"""issue 1791 -- the computer that gives the hall its date takes a new dsync last.

  dsync_order.py BOX VERSION    prints why BOX has to wait with VERSION, or nothing

It waits until every other computer of its hall that installs by itself and answers runs VERSION with its clock locked, and at
least one does. One that is switched off does not hold it up. So a version that is not well never comes as far as this one.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

import mediabox_manifest

PAGE = os.environ.get("DSYNC_ORDER_PAGE", "http://{ip}:8898/api/status")    # the seam of the tests


def others(scripts, name):
    """(name, LAN address) of the computers of NAME's hall that install dsync by themselves."""
    _, boxes = mediabox_manifest.load_facts(scripts)
    lines = (Path(scripts) / "mediabox-install-boxes.txt").read_text().splitlines()
    listed = {line.split(" | ")[0] for line in lines if line and not line.startswith("#")}
    return [(n, b["lan_ip"]) for n, b in sorted(boxes.items())
            if n in listed and n != name and b["venue"] == boxes[name]["venue"] and "dsync" in b["services"]]


def page(ip):
    try:
        with urllib.request.urlopen(PAGE.format(ip=ip), timeout=3) as answer:
            said = json.load(answer)
    except (OSError, ValueError):
        return None
    return said if isinstance(said, dict) else None


def waits(pages, version):
    """PAGES: (name, page or None) of each of them."""
    here = [(name, said) for name, said in pages if said is not None]
    for name, said in here:
        if said.get("version") != version:
            return f"the clock that gives the date goes last, and {name} runs {said.get('version')}"
        if said.get("is_locked") is not True:
            return f"the clock that gives the date goes last, and the clock of {name} is not locked"
    return None if here else f"the clock that gives the date goes last, and no other computer of this hall runs {version} yet"


def main(argv):
    why = waits([(name, page(ip)) for name, ip in others(Path(__file__).resolve().parent, argv[0])], argv[1])
    if why:
        print(why)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
