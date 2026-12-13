"""issue 1593: an NDI input with no sender bound is not a camera binding.

strih-snv carries `NDI cam1..7` in its operator scenes. Its own cameras 2 3 5 reach it over
JPEG XS, so their NDI inputs are empty, and the PP cameras 1 4 6 7 are not on this strih in the
separate layout. The report-only full-table sweep (`rig-mode.sh`, issue 901) read the seven empty
inputs as `duplicate camera bindings {'': [...]}`: an empty sender binds no camera, so it can never
be a duplicate. Two inputs on the SAME real sender still are.
"""

import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "scripts", "set-ndi-mapping.py")


def _load():
    spec = importlib.util.spec_from_file_location("set_ndi_mapping_1593", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unbound_inputs_are_not_duplicate_camera_bindings():
    m = _load()
    bindings = {f"NDI cam{n}": "" for n in range(1, 8)}
    assert m.duplicates(bindings) == {}


def test_two_inputs_on_one_real_sender_are_still_a_duplicate_beside_unbound_ones():
    m = _load()
    bindings = {"NDI cam1": "", "NDI cam2": "", "NDI cam3": "CAM3 (usb)", "NDI cam5": "CAM3 (usb)"}
    assert m.duplicates(bindings) == {"CAM3 (usb)": ["NDI cam3", "NDI cam5"]}
