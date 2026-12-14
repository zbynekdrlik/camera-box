"""Issue 1589 (owner 13.12.2026): the camera JPEG XS receiver cap follows the rig layout.

"natrvalo znizil kvalitu jpgxs na najnizsiu 4 aj ked to malo byt len ked je viacej kamier a tiez mala
fungovat automatika ktora si to samostatne priebezne meni". The 4 bpp cap is the many-camera joint rig's
guard (issue 1569 audit); the separate rig runs its cameras uncapped on both strih boxes, so the sender's
automatic (vstack jxs_auto_bpp) steps between its own bounds."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import rig_layout  # noqa: E402

KEY = "STRIH_JXS_CAMERA_MAX_BPP"


def test_the_separate_layout_caps_no_camera_input_on_either_strih_1589():
    assert rig_layout.SEPARATE["strih-snv"][KEY] == "0"
    assert rig_layout.SEPARATE["strih-pp"][KEY] == "0"


def test_the_joint_layout_caps_its_many_cameras_at_4_bpp_1589():
    assert rig_layout.JOINT_CAMERA_MAX_BPP == "4"
    assert rig_layout.LAYOUTS["joint"]["strih-snv"][KEY] == "4"
    # whatever cameras are left out, the joint strih keeps the cap
    for off in ((), ("2",), ("2", "5")):
        assert rig_layout.joint_of(rig_layout.SEPARATE, off=off)["strih-snv"][KEY] == "4", off


def test_the_committed_separate_facts_leave_the_strih_snv_cameras_uncapped_1589():
    text = (ROOT / "scripts" / "strih-boxes" / "strih-snv.env").read_bytes()
    texts = {b: (ROOT / "scripts" / "strih-boxes" / f"{b}.env").read_bytes()
             for b in ("strih-snv", "strih-pp", "stream-pp")}
    want = {"separate": "0", "joint": "4"}[rig_layout.layout_of(texts)]
    assert rig_layout.fact_values(text, "strih-snv")[KEY] == want


def test_no_venue_parity_exception_is_left_for_the_cap_1589():
    exc = (ROOT / "scripts" / "strih-boxes" / "venue-parity-exceptions.txt").read_text()
    assert f"|{KEY}|" not in exc
