"""Issue 1651: the full-path E2E installs the pinned shading relay itself before its pin gate.

Twice (16.12.2026, 23.12.2026) a release run stopped at the pin gate on an old relay: the E2E aligns the
capture program and the painter to the candidate, and left the relay to a written rule. Here the align runs
for real with a fake ssh (the box's version lines) and a fake deploy script. No rig, no network."""

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "relay-parity-align.sh"
E2E = REPO / "scripts" / "recording-e2e.sh"
NODES = "cam5=root@10.77.9.65 cam2=root@10.77.9.62"

FAKE_SSHPASS = r"""#!/usr/bin/env bash
set -euo pipefail
[ "$1" = -e ] && [ -n "${SSHPASS:-}" ] || { echo "fake sshpass: no SSHPASS" >&2; exit 90; }
for a in "$@"; do case "$a" in root@*) f="$FAKE_BOXES/${a#root@}" ;; esac; done
[ -f "$f" ] || exit 255
cat "$f"
"""

FAKE_DEPLOY = r"""#!/usr/bin/env bash
set -euo pipefail
echo "$* strih=${STRIH_HOST:-} stream=${STREAM_HOST:-} pw=${SSH_PASS:-}" >> "$FAKE_LOG"
exit "${FAKE_DEPLOY_RC:-0}"
"""


def _pin(box):
    r = subprocess.run(["bash", "-c", '. "$1/scripts/lib/shading-release.sh"; shading_pin_version_for_box "$1" "$2"',
                        "x", str(REPO), box], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _run(tmp_path, relays, nodes=NODES, **env):
    bin_, boxes = tmp_path / "bin", tmp_path / "boxes"
    bin_.mkdir()
    boxes.mkdir()
    for name, text in (("sshpass", FAKE_SSHPASS), ("deploy.sh", FAKE_DEPLOY)):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    for ip, relay in relays.items():
        (boxes / ip).write_text(f"camera-box=1.9.31\nrelay={relay}\nroot=ro,relatime\n")
    log = tmp_path / "deploy.log"
    e = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", FAKE_BOXES=str(boxes), FAKE_LOG=str(log),
             RELAY_ALIGN_DEPLOY=str(bin_ / "deploy.sh"), CAM_PW="campw")
    e.pop("CAMBOX_OFFLINE_ACK", None)
    e.pop("CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN", None)
    e.update(env)
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1"\nrelay_parity_align_before_gate "$2" 10.0.0.1 10.0.0.2\necho DONE\n',
                        "x", str(LIB), nodes], capture_output=True, text=True, env=e, timeout=60)
    assert r.returncode == 0 and r.stdout.rstrip().endswith("DONE"), r.stdout + r.stderr
    return r.stdout + r.stderr, log.read_text().splitlines() if log.exists() else []


def test_only_the_camera_off_its_pin_gets_the_relay(tmp_path):
    out, calls = _run(tmp_path, {"10.77.9.65": "0.0.1", "10.77.9.62": _pin("cam2")})
    assert calls == ["--box cam5 --host 10.77.9.65 strih=10.0.0.1 stream=10.0.0.2 pw=campw"], out
    assert "cam5" in out and f"0.0.1 -> {_pin('cam5')}" in out, out


def test_a_relay_unit_without_its_program_is_installed(tmp_path):
    _, calls = _run(tmp_path, {"10.77.9.65": "missing-binary", "10.77.9.62": _pin("cam2")})
    assert len(calls) == 1 and calls[0].startswith("--box cam5 "), calls


@pytest.mark.parametrize("relay", ["absent", "unreadable"])
def test_no_relay_and_an_unreadable_one_are_left_to_the_gate(tmp_path, relay):
    out, calls = _run(tmp_path, {"10.77.9.65": relay, "10.77.9.62": _pin("cam2")})
    assert calls == [], out
    assert "cam5" in out, out


def test_a_silent_box_is_named_and_the_other_one_still_aligns(tmp_path):
    out, calls = _run(tmp_path, {"10.77.9.62": "0.0.1"})
    assert [c.split()[1] for c in calls] == ["cam2"], out
    assert "cam5" in out, out


def test_a_failed_install_is_loud_and_leaves_the_decision_to_the_gate(tmp_path):
    out, calls = _run(tmp_path, {"10.77.9.65": "0.0.1", "10.77.9.62": "0.0.1"}, FAKE_DEPLOY_RC="6")
    assert len(calls) == 2, "one camera's failure never skips the next"
    assert out.count("WARNING") == 2 and "rc 6" in out, out


def test_an_acked_offline_camera_and_an_operator_soak_are_not_touched(tmp_path):
    _, calls = _run(tmp_path, {"10.77.9.65": "0.0.1", "10.77.9.62": "0.0.1"}, CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN="1")
    assert calls == []


def test_the_e2e_aligns_the_relay_after_the_painter_and_before_the_pin_gate():
    s = E2E.read_text()
    call = 'relay_parity_align_before_gate "$CAMBOX_VERSION_LINUX" "$STRIH" "$STREAM"'
    assert s.count(call) == 1 and s.count('. "$HERE/lib/relay-parity-align.sh"') == 1
    assert s.index('frame_probe_parity_align_before_gate "cam2=') < s.index(call) < s.index('rig_pin_conformance_gate "$HERE"')
