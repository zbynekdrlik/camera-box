"""issue 1425 (intercom's issue 92, 16.12.2026): the intercom hub's CPUs are a box fact.

On strih-snv the whole hub sat on the task CPU beside dbus, logind and rustdesk: its Dante pump waited
19.7 % of the time and dropped blocks in 479 seconds of 10 minutes. It gets two CPUs there; strih-pp's hub
waits 1 % and stays on the task CPU.
"""
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
BOXES = REPO / "scripts" / "strih-boxes"
LIBS = ("strih-box-facts.sh", "strih-provision.sh")


def _run(body, boxes=BOXES):
    src = "set -euo pipefail\n" + "".join('. "%s/scripts/lib/%s"\n' % (REPO, n) for n in LIBS)
    return subprocess.run(["bash", "-c", src + body], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin", "STRIH_BOXES_DIR": str(boxes)})


def _pin(box, unit, boxes=BOXES):
    return _run('strih_box_load %s; strih_housekeeping_pin_cpus %s "$(strih_housekeeping_task_cpus)"' % (box, unit), boxes)


@pytest.mark.parametrize("box,cpus", [("strih-snv", "0-1"), ("strih-pp", "0")])
def test_the_hub_runs_on_the_cpus_its_box_declares(box, cpus):
    r = _pin(box, "intercom-hub.service")
    assert (r.returncode, r.stdout) == (0, cpus + "\n"), r.stderr


@pytest.mark.parametrize("unit", ["dbus.service", "systemd-logind.service", "nvidia-powerd.service",
                                  "mediabox-status.service"])
def test_every_other_pinned_unit_stays_on_the_task_cpu(unit):
    r = _pin("strih-snv", unit)
    assert (r.returncode, r.stdout) == (0, "0\n"), r.stderr


@pytest.mark.parametrize("value", ["4-5", "0-4", "none", "", "1-0", "x"])
def test_a_value_outside_the_housekeeping_cpus_is_refused_by_name(tmp_path, value):
    for f in BOXES.glob("*"):
        if f.is_file():
            (tmp_path / f.name).write_bytes(f.read_bytes())
    env = tmp_path / "strih-snv.env"
    text = env.read_text()
    assert text.count("\nSTRIH_INTERCOM_HUB_CPUS=0-1\n") == 1
    env.write_text(text.replace("\nSTRIH_INTERCOM_HUB_CPUS=0-1\n", "\nSTRIH_INTERCOM_HUB_CPUS=%s\n" % value))
    r = _pin("strih-snv", "intercom-hub.service", tmp_path)
    assert r.returncode != 0
    assert "STRIH_INTERCOM_HUB_CPUS" in r.stderr, r.stderr
