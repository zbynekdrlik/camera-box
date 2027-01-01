"""issue 1599 (owner 1.1.2027, dcontroller issue 464): cam3 stands under the stage and gets no test picture, so TEST
asks for the picture of the other cameras only. At an event it is a camera like the others."""

import os
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _sets(**env):
    base = {k: v for k, v in os.environ.items() if not k.startswith("CAMERA_")}
    p = subprocess.run(["bash", "-c", f'. "{SCRIPTS}/camera-set.sh"; echo "$CAMERA_ACTIVE_SET|$(camera_test_set)"'],
                       capture_output=True, text=True, check=True, env={**base, **env})
    return p.stdout.strip().split("|")


def test_cam3_is_active_but_gets_no_test_picture():
    active, test = _sets()
    assert "cam3" in active.split()
    assert test.split() == [c for c in active.split() if c != "cam3"] != []


def test_the_list_can_be_emptied_when_the_cable_reaches_it_again():
    active, test = _sets(CAMERA_NO_TEST_PICTURE="")
    assert test == active


def test_test_asks_for_the_test_cameras_and_event_for_all():
    text = (SCRIPTS / "rig-mode.sh").read_text()
    assert 'vswitcher_facts picture "$STRIH_IP" --cameras "$(camera_test_set)"' in text
    assert 'vswitcher_facts event "$STRIH_IP" --cameras "$CAMERA_ACTIVE_SET"' in text
