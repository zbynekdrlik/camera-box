"""Issue 1387: the NDI mapping never re-arms the receive of a JPEG XS camera (owner 1.11.2026)."""
import importlib.util
import pathlib

from rig_layout_tree_1569 import committed_layout, committed_off
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STRIH_SNV as STRIH  # noqa: E402

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
spec = importlib.util.spec_from_file_location("set_ndi_mapping_jxs", _SCRIPTS / "set-ndi-mapping.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_the_box_facts_name_the_jpeg_xs_cameras_by_address():
    # issue 1535 (owner 18.11.2026): strih-pp takes cam1/4/6/7 over JPEG XS; issue 1569: in `joint` strih-pp has none
    snv, pp = {"cam2", "cam3", "cam5"}, {"cam1", "cam4", "cam6", "cam7"}
    if committed_layout() == "joint":  # owner 1.12.2026: every joint camera on JPEG XS, JOINT_OFF left out
        snv, pp = {"cam1", "cam2", "cam3", "cam4", "cam5", "cam6", "cam7"} - set(committed_off()), set()
        assert committed_off() and not set(committed_off()) & snv
    assert m.jxs_cameras_of(STRIH) == snv
    assert m.jxs_cameras_of("10.77.8.202") == pp
    assert m.jxs_cameras_of("10.77.8.204") == set(), "stream-pp is no strih: it declares no camera"
    assert m.jxs_cameras_of("192.0.2.1") == set()


def test_a_jpeg_xs_camera_leaves_the_enforced_map():
    want = m.without_jxs_cameras(m.active_map("cam2 cam3 cam4"), {"cam2", "cam3"})
    assert want == [("NDI cam4", "CAM4 (usb)")]


def test_main_filters_the_default_map_only():
    src = (_SCRIPTS / "set-ndi-mapping.py").read_text()
    body = src[src.index("want = parse_map_args(args.map, args.active)"):]
    assert "if not args.map" in body[:300] and "without_jxs_cameras" in body[:300]
