"""issue 1778 -- nothing in this repository posts to Discord (owner, 31.12.2026).

A red run is seen by the session that pushed, the rig's state stands on dcontroller's page and on the status
pages of the boxes. The Discord PROGRAM on the operator's panel (obs-box-panel.sh) is no sender.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = re.compile(r"discord(?:app)?\.com/api|DISCORD_BOT_TOKEN|DISCORD_CHANNEL_ID")
# The pattern a page must never show (a webhook in a text), not a sender.
NO_SENDER = {"scripts/mediabox_helpers.py"}


def _files():
    for top in ("scripts", "systemd", ".github"):
        for path in sorted((ROOT / top).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                yield path


def test_no_script_unit_or_workflow_talks_to_discords_api():
    found = [str(p.relative_to(ROOT)) for p in _files()
             if API.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert set(found) <= NO_SENDER, found


def test_no_script_or_unit_sends_through_airuleset_either():
    # `airuleset.py notify` is the other way to Discord; what the owner has to do goes to the footer of the session
    found = [str(p.relative_to(ROOT)) for p in _files()
             if re.search(r"AIRULESET_NOTIFY|airuleset\.py\"? notify|\bnotify --body", p.read_text(encoding="utf-8", errors="replace"))]
    assert found == []
