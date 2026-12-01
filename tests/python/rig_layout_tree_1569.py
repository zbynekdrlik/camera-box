"""Issue 1569: the two rig layouts as fact directories for the tests.

The committed fact files are exactly one layout (tests/python/test_rig_layout_1569.py pins it), and either
one may be committed. So a test that fixes one layout's cameras has to name its layout:

  * a test of today's `separate` sets carries `@pytest.mark.separate_layout` (conftest.py): it reads the real
    fact files written as `separate`. While `separate` is what is committed, nothing at all is replaced.
  * a test of both layouts takes boxes_as(layout, directory).
"""
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOXES = REPO / "scripts" / "strih-boxes"
BOXES_ENV = ("STRIH_BOXES_DIR", "DANTESYNC_FLEET_STRIH_BOXES_DIR")

sys.path.insert(0, str(REPO / "scripts"))
import rig_layout  # noqa: E402


def committed_layout():
    return rig_layout.layout_of(rig_layout.read_texts(REPO))


def committed_off():
    """The cameras (camN) the committed layout leaves on no strih: rig_layout.JOINT_OFF in `joint`, none in
    `separate` (issue 1569, owner 1.12.2026: the joint rig is cameras 1 3 4 6 7, so cam2 and cam5 are off)."""
    return [f"cam{n}" for n in rig_layout.JOINT_OFF] if committed_layout() == "joint" else []


def boxes_as(layout, dest):
    """DEST = a copy of the committed fact directory, switched to LAYOUT by the real planner."""
    shutil.copytree(BOXES, dest)
    for box, text in rig_layout.plan(rig_layout.read_texts(REPO), layout).items():
        (Path(dest) / f"{box}.env").write_bytes(text)
    return Path(dest)


@lru_cache(maxsize=1)
def _separate_copy():
    tmp = tempfile.TemporaryDirectory(prefix="separate-layout-")  # removed when the process ends
    return tmp, boxes_as("separate", Path(tmp.name) / "strih-boxes")


def use_separate_layout(module, monkeypatch):
    """Point MODULE's own fact-directory constants, the in-process readers and every child process that names
    no fact directory of its own at a `separate` copy. Nothing happens when `separate` is committed, or
    when the committed state is neither layout (that has its own failing test)."""
    if committed_layout() in ("separate", None):
        return
    boxes = _separate_copy()[1]
    readers = [m for m in list(sys.modules.values())
               if str(getattr(m, "__file__", "")) == str(REPO / "scripts" / "dantesync_fleet.py")]
    for mod in [module, *readers]:
        for name, value in list(vars(mod).items()):
            if isinstance(value, (str, Path)) and str(value) == str(BOXES):
                monkeypatch.setattr(mod, name, type(value)(boxes))
    for key in BOXES_ENV:
        monkeypatch.setenv(key, str(boxes))
    start = subprocess.Popen.__init__

    def init(self, *args, **kw):
        env = dict(os.environ if kw.get("env") is None else kw["env"])
        for key in BOXES_ENV:
            env.setdefault(key, str(boxes))
        kw["env"] = env
        start(self, *args, **kw)

    monkeypatch.setattr(subprocess.Popen, "__init__", init)
