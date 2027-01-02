"""issue 1791: the list a release carries, from which a computer knows which versions it should run."""
import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import mediabox_manifest  # noqa: E402
import mediabox_wanted as W  # noqa: E402


def doc():
    r = subprocess.run([sys.executable, str(SCRIPTS / "mediabox_wanted.py"), "--version", "9.9.9"],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def pin(file, key):
    return re.search(rf"^{key}=v?(.+)$", (SCRIPTS / file).read_text(), re.M).group(1)


def test_every_box_is_in_the_list_with_the_programs_it_can_run():
    services, boxes = mediabox_manifest.load_facts(SCRIPTS)
    got = doc()
    assert got["schema"] == 1 and got["release"] == "9.9.9"
    assert set(got["boxes"]) == set(boxes)
    for name, box in boxes.items():
        listed = got["boxes"][name]
        assert set(listed["programs"]) | set(listed["not_pinned"]) == set(box["services"]), name
        assert not set(listed["programs"]) & set(listed["not_pinned"]), name


def test_the_versions_are_those_of_the_pins():
    boxes = doc()["boxes"]
    assert boxes["strih-snv"]["programs"]["vswitcher"] == pin("vswitcher-release.pin", "VSWITCHER_RELEASE_TAG")
    assert boxes["stream-pp"]["programs"]["streamer"] == pin("streamer-release.pin", "STREAMER_RELEASE_TAG")
    assert boxes["cam2"]["programs"]["vcapture"] == pin("capture-release.pin", "CAPTURE_RELEASE_TAG")
    assert boxes["cam3"]["programs"]["vdisplay"] == pin("vdisplay-release.pin", "VDISPLAY_RELEASE_TAG")


def test_a_program_without_a_pin_of_ours_is_said_to_be_one():
    """dsync, dlisten and smixer are installed by others, the machine service comes with the release itself."""
    assert set(W.NOT_PINNED) == {"dsync", "dlisten", "smixer", "mediabox-status"}
    services, _ = mediabox_manifest.load_facts(SCRIPTS)
    assert set(W.PINS) | set(W.NOT_PINNED) == set(services), "a new service needs a pin or a word that it has none"


def test_the_release_test_reads_the_same_table():
    import release_test_gate
    assert release_test_gate.PINS is W.PINS
