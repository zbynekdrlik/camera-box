"""A copy of the box facts in which mediabox-besiedka-snv has the Dante leg it ran with from 15. to 18.12.2026
(VLAN 70, off since then by the owner's decision, dstack#539): the tests of the leg's own tools need a box with one."""
import shutil
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def facts_root(tmp):
    root = Path(tmp) / "facts"
    if not root.exists():
        shutil.copytree(SCRIPTS / "mediabox-services", root / "mediabox-services")
        shutil.copytree(SCRIPTS / "mediabox-boxes", root / "mediabox-boxes")
        shutil.copytree(SCRIPTS / "strih-boxes", root / "strih-boxes")
        f = root / "mediabox-boxes" / "mediabox-besiedka-snv.env"
        text = f.read_text()
        assert "\nMEDIABOX_DANTE_IP=none\n" in text
        f.write_text(text.replace("\nMEDIABOX_DANTE_IP=none\n", "\nMEDIABOX_DANTE_IP=10.77.7.27\n"
                                  "MEDIABOX_DANTE_VLAN=70\nMEDIABOX_DANTE_PREFIX=24\n"))
    return str(root)
