"""issue 1424: X starts with the operator's monitor connected but without a usable mode.

strih-pp, 12.12.2026: the NVIDIA driver refused every mode of the cutter's monitor (plugged in, off), X
aborted 145 times and the box had no picture and no OBS for 4 minutes. The script lightdm runs before every
X start reads why the last start of this boot aborted and climbs a ladder: the normal config, the config
without the DisplayPort link-speed check, no display at all (`MetaModes "NULL"`, proven on strih-pp
16.12.2026: X starts and the display watch lights the monitor). The last step costs the Multiview output
until the next X start, so a normal start never takes it.
"""
import os
import subprocess

import pytest

from test_obs_box_gpu_ready_1454 import _pci, _udevadm, _waiter

ABORT = """[   252.293] (EE) NVIDIA(GPU-0): Unable to add conservative default mode "nvidia-auto-select".
[   252.294] (EE) NVIDIA(0): Failing initialization of X screen
[   252.320] (EE) no screens found(EE)
"""
OTHER_ABORT = "[    12.100] (EE) Caught signal 6 (Aborted). Server aborting\n"
GOOD = '[   252.293] (II) NVIDIA(0): Validated MetaModes:\n'


class Box:
    def __init__(self, tmp_path, watch=True):
        root = tmp_path / "sys"
        _pci(root, "0000:01:00.0", "0x030000", "card1")
        fake, done, _ = _udevadm(tmp_path)
        (done / "card1").touch()
        self.waiter = _waiter(tmp_path)
        self.log = tmp_path / "Xorg.0.log"
        self.state = tmp_path / "run" / "x-start"
        self.state.parent.mkdir()
        self.conf = tmp_path / "xorg.conf.d" / "16-obs-box-x-fallback.conf"
        self.conf.parent.mkdir()
        guard = tmp_path / "strih_display_watch.py"
        if watch:
            guard.touch()
        self.env = dict(os.environ, OBS_BOX_GPU_READY_SYSFS=str(root), OBS_BOX_GPU_READY_UDEVADM=str(fake),
                        OBS_BOX_X_LOG=str(self.log), OBS_BOX_X_STATE=str(self.state),
                        OBS_BOX_X_FALLBACK_CONF=str(self.conf), OBS_BOX_X_WATCH=str(guard))

    def start(self, log_after):
        """One display-manager start: the script, then the X log that start leaves behind."""
        r = subprocess.run([str(self.waiter), "5"], capture_output=True, text=True, timeout=60, env=self.env)
        assert r.returncode == 0 and r.stderr == "", r.stderr
        self.log.write_text(log_after)
        return r.stdout, self.conf.read_text() if self.conf.exists() else None


def test_the_ladder_climbs_one_step_per_aborted_start(tmp_path):
    box = Box(tmp_path)
    assert box.start(ABORT)[1] is None, "the first start of a boot uses the normal config"
    out, conf = box.start(ABORT)
    assert 'Option "ModeValidation" "NoDisplayPortBandwidthCheck"' in conf and "MetaModes" not in conf
    assert "WARNING" in out and "step 1" in out
    out, conf = box.start(ABORT)
    assert 'Option "MetaModes" "NULL"' in conf and "ModeValidation" not in conf
    assert "WARNING" in out and "step 2" in out and "Multiview" in out
    for line in ('MatchDriver "nvidia-drm"', 'Driver "nvidia"', 'Section "OutputClass"'):
        assert line in conf
    assert box.start(ABORT)[1] is None, "past the last step the ladder starts again"


def test_a_start_that_worked_goes_back_to_the_normal_config(tmp_path):
    box = Box(tmp_path)
    box.start(ABORT)
    assert box.start(GOOD)[1] is not None
    out, conf = box.start(GOOD)
    assert conf is None and "WARNING" not in out


def test_a_new_boot_starts_with_the_normal_config(tmp_path):
    box = Box(tmp_path)
    box.start(ABORT)
    box.start(ABORT)
    box.state.unlink()     # /run is empty after a reboot, the X log and the config are not
    assert box.start(GOOD)[1] is None


@pytest.mark.parametrize("log", [OTHER_ABORT, ABORT.replace("no screens found", "x"), ""])
def test_another_abort_never_takes_the_ladder(tmp_path, log):
    box = Box(tmp_path)
    box.start(log)
    assert box.start(log)[1] is None


def test_a_box_without_the_display_watch_keeps_its_config(tmp_path):
    """Nothing would light a monitor after a start without a display."""
    box = Box(tmp_path, watch=False)
    box.start(ABORT)
    assert box.start(ABORT)[1] is None


def test_an_unwritable_config_never_stops_the_start(tmp_path):
    box = Box(tmp_path)
    box.env["OBS_BOX_X_FALLBACK_CONF"] = str(tmp_path / "absent" / "16.conf")
    box.start(ABORT)
    out, _ = box.start(ABORT)
    assert "could not write" in out and "starting the display manager" in out
