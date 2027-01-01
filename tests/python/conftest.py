"""Shared pytest fixtures for the camera-box Python test suite.

av_sync_measure keeps its outer-loop guards (`_OUTER_LOOP_GUARDS`) in module state, so they are cleared around
every test; `sys.modules` keeps that free for the tests that never import it."""
import sys

import pytest


@pytest.fixture(autouse=True)
def _reset_av_sync_measure_module_state():
    def _clear():
        mod = sys.modules.get("av_sync_measure")
        if mod is not None:
            for name in ("_OUTER_LOOP_GUARDS",):
                state = getattr(mod, name, None)
                if isinstance(state, dict):
                    state.clear()

    _clear()
    yield
    _clear()

import os

# issue 1487: dev1 itself may still run dantesync, and a swap program reads the box it runs on. No test
# reads the real legacy paths; tests/python/test_dsync_swap_1487.py sets its own.
os.environ["DSYNC_LEGACY_LINUX_UNIT"] = "/nonexistent/dantesync.service"
os.environ["DSYNC_LEGACY_LINUX_BIN"] = "/nonexistent/dantesync"
os.environ["DSYNC_LEGACY_LINUX_STATE"] = "/nonexistent/etc-dantesync"

# issue 1404: the program-audio sampler pins each NDI receiver to an on-link address read from the
# box's own avahi; no test reads dev1's live avahi (tests/python/test_program_audio_ndi_url_1404.py
# turns it back on with its own resolver).
os.environ["PROGRAM_AUDIO_NDI_PIN"] = "0"


# issue 1569: `@pytest.mark.separate_layout` = the test fixes the cameras of the `separate` rig layout, so it
# reads the fact files as `separate` whichever layout is committed (rig_layout_tree_1569.py).
def pytest_configure(config):
    config.addinivalue_line("markers", "separate_layout: reads the box facts as the `separate` rig layout (issue 1569)")


@pytest.fixture(autouse=True)
def _separate_layout_1569(request):
    if request.node.get_closest_marker("separate_layout"):
        from rig_layout_tree_1569 import use_separate_layout
        use_separate_layout(request.module, request.getfixturevalue("monkeypatch"))


# A test of a read-only box leaves folders nobody may write into; pytest cannot delete those, so they stayed in
# /tmp/pytest-of-<account> for good. They become writable again before pytest cleans up.
@pytest.fixture(autouse=True)
def _tmp_path_stays_deletable(request):
    path = request.getfixturevalue("tmp_path") if "tmp_path" in request.fixturenames else None
    yield
    if path is None:
        return
    for folder, _dirs, _files in os.walk(path):
        if not os.access(folder, os.W_OK):
            os.chmod(folder, 0o755)
