#!/usr/bin/env python3
"""issue 1791 -- which version of each program every computer should run, as a release says it.

  mediabox_wanted.py --version X.Y.Z    the list as JSON on stdout

The pins stay the only place where a version is written; this list is made from them and from the box facts when a
release is built, and a computer compares it with what it runs. The release test judges by the same table.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import mediabox_manifest

SCHEMA = 1
SCRIPTS = Path(__file__).resolve().parent
# the service's id -> the file and the key that pin it
PINS = {
    "vcapture": ("capture-release.pin", "CAPTURE_RELEASE_TAG"),
    "bkshading-relay": ("shading-release-rest.pin", "SHADING_RELEASE_TAG"),
    "bkshading-service": ("shading-release-rest.pin", "SHADING_RELEASE_TAG"),
    "cambox-tally": ("tally-release.pin", "TALLY_RELEASE_TAG"),
    "strih-tally": ("tally-release.pin", "TALLY_RELEASE_TAG"),
    "intercom-cambox": ("cambox-intercom-release.pin", "INTERCOM_CAMBOX_RELEASE_TAG"),
    "intercom-hub": ("intercom-vswitcher-release.pin", "INTERCOM_RELEASE_TAG"),
    "dsync": ("dantesync-version-gate.sh", "DANTESYNC_VERSION_PIN"),
    "obs": ("obs-release.pin", "OBS_RELEASE_TAG"),
    "streamer": ("streamer-release.pin", "STREAMER_RELEASE_TAG"),
    "vdisplay": ("vdisplay-release.pin", "VDISPLAY_RELEASE_TAG"),
    "vswitcher": ("vswitcher-release.pin", "VSWITCHER_RELEASE_TAG"),
}
# the services that no pin of this repository names, and why
NOT_PINNED = {
    "dlisten": "dstack installs it",
    "smixer": "its own session installs and updates it (issue 1793)",
    "mediabox-status": "it comes with the release of this repository",
}


def pins(scripts=SCRIPTS):
    """service id -> X.Y.Z; a pin that cannot be read is a ValueError, never left out."""
    out = {}
    for name, (file, key) in PINS.items():
        m = re.search(rf"^{key}=(?:v?|\"\$\{{{key}:-)([0-9]+\.[0-9]+\.[0-9]+)(?:\}}\")?$", (scripts / file).read_text(), re.M)
        if not m:
            raise ValueError(f"{file} has no {key}")
        out[name] = m.group(1)
    return out


def wanted(release, scripts=SCRIPTS):
    _, boxes = mediabox_manifest.load_facts(scripts)
    version = pins(scripts)
    return {"schema": SCHEMA, "release": release, "boxes": {
        name: {"venue": box["venue"],
               "programs": {sid: version[sid] for sid in box["services"] if sid not in NOT_PINNED},
               "not_pinned": [sid for sid in box["services"] if sid in NOT_PINNED]}
        for name, box in sorted(boxes.items())}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True)
    print(json.dumps(wanted(ap.parse_args(argv).version), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
