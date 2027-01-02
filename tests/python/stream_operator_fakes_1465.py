"""Shared helpers of the stream operator's sound tests (issues 1436 / 1465): the env names a test must not inherit, a
fake /proc/asound of stream-pp's two cards, a USB audio card, the box fact files, and what a box's role applies."""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BOXES = SCRIPTS / "strih-boxes"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_BOXES_DIR", "OBS_FLEET", "NDI_DISCOVERY_SENDER_HOSTS",
         "STRIH_SESSION_APPS_RUNTIME_DIR", "STRIH_SESSION_APPS_EUID", "STRIH_SESSION_APPS_BIN_DIR",
         "STREAM_OPERATOR_AUDIO_ASOUND", "STREAM_OPERATOR_AUDIO_MANIFEST", "OBS_BOX_STREAM_RTMP_SERVER")


def _bash(body, env=None, sources=(FACTS, PROVISION)):
    harness = "set -euo pipefail\n" + "".join('. "%s"\n' % s for s in sources) + body
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    if env:
        e.update(env)
    return subprocess.run(["bash", "-c", harness], capture_output=True, text=True, env=e, cwd=str(REPO),
                          timeout=60)


@pytest.fixture
def boxes(tmp_path):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        (d / f.name).write_text(f.read_text().replace("STRIH_NDI_RUNTIME_PEER=TODO_OWNER",
                                                       "STRIH_NDI_RUNTIME_PEER=10.77.9.61"))
    return d


def asound(tmp_path, analog=True, owner=None, second_analog=False, alt_analog=False):
    """stream-pp's cards: card0 `Generic` (HDMI 0 / HDMI 1), card1 `Generic_1` (ALC257 Analog). OWNER =
    (pid, comm) holding the analog playback PCM, else it reads `closed`."""
    root = tmp_path / "asound"
    proc = tmp_path / "proc"
    proc.mkdir(parents=True, exist_ok=True)

    def pcm(card, dev, name, status="closed", kind="p"):
        d = root / ("card%d" % card) / ("pcm%d%s" % (dev, kind))
        (d / "sub0").mkdir(parents=True, exist_ok=True)
        (d / "info").write_text("card: %d\ndevice: %d\nsubdevice: 0\nstream: PLAYBACK\nid: %s\nname: %s\n"
                                "subname: subdevice #0\n" % (card, dev, name, name))
        (d / "sub0" / "status").write_text(status + "\n")

    (root / "card0").mkdir(parents=True)
    (root / "card0" / "id").write_text("Generic\n")
    pcm(0, 3, "HDMI 0")
    pcm(0, 7, "HDMI 1")
    (root / "card1").mkdir(parents=True)
    (root / "card1" / "id").write_text("Generic_1\n")
    status = "closed"
    if owner:
        status = "state: RUNNING\nowner_pid   : %d\ntrigger_time: 1.0\n" % owner[0]
        (proc / str(owner[0])).mkdir(parents=True, exist_ok=True)
        (proc / str(owner[0]) / "comm").write_text(owner[1] + "\n")
    pcm(1, 0, "ALC257 Analog" if analog else "ALC257 Digital", status)
    pcm(1, 0, "ALC257 Analog", "closed", kind="c")  # the capture side is never a candidate
    if alt_analog:
        pcm(1, 2, "ALC257 Alt Analog")  # a Realtek codec's second analog PCM: never the jack
    if second_analog:
        (root / "card2").mkdir(parents=True)
        (root / "card2" / "id").write_text("Device\n")
        pcm(2, 0, "USB Audio Analog")
    return root, proc


def add_usb_card(root, card, card_id, name="USB Audio", devices=(0,)):
    """A USB audio interface: its card dir carries `usbid` (snd-usb-audio writes it), one playback PCM per
    DEVICE (stream-snv's Scarlett Solo 4th Gen: card id `Gen`, PCM `USB Audio`, device 0)."""
    d = root / ("card%d" % card)
    d.mkdir(parents=True, exist_ok=True)
    (d / "id").write_text(card_id + "\n")
    (d / "usbid").write_text("1235:8211\n")
    for dev in devices:
        p = d / ("pcm%dp" % dev)
        (p / "sub0").mkdir(parents=True, exist_ok=True)
        (p / "info").write_text("card: %d\ndevice: %d\nsubdevice: 0\nstream: PLAYBACK\nid: %s\nname: %s\n"
                                % (card, dev, name, name))
        (p / "sub0" / "status").write_text("closed\n")


def _applied(boxes, box):
    body = ('strih_box_load %s\nobs_box_role_apply\n'
            'echo "UNITS=${STRIH_SESSION_APP_UNITS[*]}"\necho "ROWS=$(strih_session_apps_row_count)"\n'
            'echo "AUTOSTART=$(strih_session_apps_autostart_lines | tr "\\n" ";")"\n'
            'echo "PKGS=$(strih_session_apps_packages | tr "\\n" " ")"' % box)
    r = _bash(body, env={"STRIH_BOXES_DIR": str(boxes)})
    assert r.returncode == 0, r.stderr
    return dict(ln.split("=", 1) for ln in r.stdout.splitlines())
