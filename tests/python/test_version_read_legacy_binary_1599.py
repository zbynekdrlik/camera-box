"""Issue 1599 -- the camera version read sees a box still on the old `camera-box` binary.

19.12.2026 05:15, release E2E run 50413669227: the SNV cameras (cam5, cam2, cam3) still ran main's
build as /usr/local/bin/camera-box under camera-box.service; dev reads only /usr/local/bin/vcapture.
The pre-gate auto-align read every box as UNKNOWN, so it never deployed the candidate (whose
deploy-fleet run is what migrates a box to vcapture), and the version gate refused with rc 11.
deploy-fleet.sh already reads `vcapture --version || camera-box --version`; the align and the gate
must read the same way, or a box on main's layout can never be moved by the E2E.

Tier-0: the real gate and the real align lib, a fake sshpass that RUNS the remote command text with
/usr/local/bin/ mapped onto a per-test dir that holds the box's binaries.
"""
import os
import pathlib
import stat
import subprocess

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_GATE = _ROOT / "scripts" / "camera-box-version-gate.sh"
_ALIGN = _ROOT / "scripts" / "lib" / "camera-box-parity-align.sh"


def _exe(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _box(tmp_path, binaries):
    """A fake box: BINARIES maps a /usr/local/bin name to its --version line. Returns the env."""
    root = tmp_path / "usr-local-bin"
    root.mkdir()
    for name, line in binaries.items():
        _exe(root / name, f"#!/bin/sh\necho '{line}'\n")
    gbin = tmp_path / "gbin"
    gbin.mkdir()
    # sshpass -p PW ssh [opts] TARGET 'REMOTE': run REMOTE (the last argument) for real, with the
    # box's /usr/local/bin/ mapped onto the fake root, so the test grades the command, not its text.
    _exe(gbin / "sshpass",
         "#!/bin/bash\n"
         'remote="${@: -1}"\n'
         f'remote="${{remote//\\/usr\\/local\\/bin\\//{root}/}}"\n'
         '[ -t 0 ] || cat >/dev/null\n'
         'exec /bin/bash -c "$remote"\n')
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CAMERA_BOX_VERSION_GATE", "OBS_FLEET", "CAMBOX_OFFLINE_ACK"))}
    env.update(PATH=f"{gbin}:/usr/bin:/bin")
    return env


def _gate(tmp_path, env, pin):
    fleet = tmp_path / "rig-fleet.txt"
    fleet.write_text("")
    return subprocess.run(["bash", str(_GATE), "--fleet-file", str(fleet), "--main-pin", pin,
                           "--linux", "cam2=root@192.0.2.62"],
                          capture_output=True, text=True, env=env, timeout=120, stdin=subprocess.DEVNULL)


def _align_read(env):
    script = 'set -euo pipefail\n. "$1"\ncambox_align_read_version cam2 root@192.0.2.62\n'
    r = subprocess.run(["bash", "-c", script, "harness", str(_ALIGN)],
                       capture_output=True, text=True, env=env, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_the_gate_reads_a_box_still_on_the_old_camera_box_binary(tmp_path):
    env = _box(tmp_path, {"camera-box": "camera-box 1.9.1"})
    r = _gate(tmp_path, env, "1.9.1")
    assert r.returncode == 0, r.stdout + r.stderr
    row = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("cam2 ")]
    assert len(row) == 1 and "1.9.1" in row[0] and "UNKNOWN" not in row[0], r.stdout


def test_the_align_reads_a_box_still_on_the_old_camera_box_binary(tmp_path):
    env = _box(tmp_path, {"camera-box": "camera-box 1.9.1"})
    assert _align_read(env) == "1.9.1"


def test_a_box_with_both_binaries_reads_vcapture(tmp_path):
    env = _box(tmp_path, {"camera-box": "camera-box 1.9.1", "vcapture": "vcapture 1.9.15"})
    assert _align_read(env) == "1.9.15"
    r = _gate(tmp_path, env, "1.9.15")
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_box_with_neither_binary_stays_unknown(tmp_path):
    env = _box(tmp_path, {})
    assert _align_read(env) == ""
    r = _gate(tmp_path, env, "1.9.1")
    assert r.returncode == 11, r.stdout + r.stderr
