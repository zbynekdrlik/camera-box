"""issue 1637: camera-box's own measuring tools slowed the picture copies of the strih OBS (obs#163,
22.12.2026). The program-audio sampler took about 37 MB of new memory from the kernel for every 2 s
window (9400 page faults, each page zeroed) and gave it back; the Companion Satellite watch started a
python3 on an OBS core every 30 s."""
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
UNIT = REPO / "systemd" / "program-audio-sampler.strih-snv.service"
HOUSEKEEPING = REPO / "scripts" / "lib" / "strih-housekeeping.sh"


def _unit_env():
    env = {}
    for line in UNIT.read_text(encoding="utf-8").splitlines():
        if line.startswith("Environment="):
            env.update(kv.split("=", 1) for kv in line[len("Environment="):].split())
    return env


# One window's largest arrays (an 8 s CG segment and its spectrum, 6 MB each), taken and dropped 20 times.
CHILD = """
import resource, numpy as np
def window():
    x = np.ones(384000); s = np.fft.rfft(x); return (np.abs(s) * 2.0).sum()
for _ in range(3): window()
a = resource.getrusage(resource.RUSAGE_SELF).ru_minflt
for _ in range(20): window()
print((resource.getrusage(resource.RUSAGE_SELF).ru_minflt - a) // 20)
"""


def test_the_sampler_keeps_its_memory_between_windows():
    env = {"PATH": "/usr/bin:/bin", **_unit_env()}
    r = subprocess.run([sys.executable, "-c", CHILD], env={**env, "HOME": str(pathlib.Path.home())},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert int(r.stdout) < 100, f"{r.stdout.strip()} page faults per window: the memory goes back to the kernel"


def test_the_satellite_watch_runs_on_the_task_cpu():
    r = subprocess.run(["bash", "-c", f'. "{HOUSEKEEPING}"; printf "%s\\n" "${{STRIH_HOUSEKEEPING_UNITS[@]}}"'],
                       capture_output=True, text=True, timeout=30)
    assert "user:strih-satellite-watch.service" in r.stdout.splitlines(), r.stdout + r.stderr


# --- the sampler runs on the stream box, on its E-cores (A/B 22.12.2026: 41 of 49 windows with a late camera
# frame while it ran on strih-snv, 0 of 49 while it was stopped) ---------------------------------------------

BOXES = REPO / "scripts" / "strih-boxes"


def _lib(script, **env):
    pre = f'. "{REPO}/scripts/lib/strih-box-facts.sh"; . "{HOUSEKEEPING}"; . "{REPO}/scripts/lib/strih-provision.sh"; '
    return subprocess.run(["bash", "-c", pre + script], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin:/usr/sbin", "HOME": str(pathlib.Path.home()), **env})


def test_only_the_stream_box_runs_the_sampler():
    on = [f.stem for f in sorted(BOXES.glob("*.env")) if "\nSTRIH_PROGRAM_AUDIO_SAMPLER=on\n" in f.read_text()]
    assert on == ["stream-snv"]


def test_the_sampler_takes_the_e_cores_of_a_housekeeping_box(tmp_path):
    (tmp_path / "devices" / "cpu_atom").mkdir(parents=True)
    (tmp_path / "devices" / "cpu_atom" / "cpus").write_text("12-19\n")
    (tmp_path / "iso").write_text("2-11\n")
    r = _lib("strih_box_load stream-snv; strih_program_audio_cpus", STRIH_PROGRAM_AUDIO_SYSFS=str(tmp_path),
             STRIH_PROGRAM_AUDIO_ISOLATED_CONF=str(tmp_path / "iso"))
    assert (r.returncode, r.stdout) == (0, "12-19"), r.stderr


def test_every_reader_asks_the_stream_box():
    import sys
    sys.path.insert(0, str(REPO / "scripts"))
    import obs_fleet_table
    import program_audio_guard
    assert program_audio_guard.SAMPLER_BOX == "stream-snv"
    assert program_audio_guard.default_url() == f"http://{obs_fleet_table.fleet_host('stream-snv')}:8891/program-audio.json"
    mode = (REPO / "scripts" / "rig-mode.sh").read_text()
    for m in ("test", "event"):
        assert f'program_audio_mode_apply {m} "$STREAM_IP"' in mode
    assert "$(obs_fleet_host stream-snv):8891/" in (REPO / "scripts" / "measurement-audio-alert-watchdog.sh").read_text()


def test_a_box_that_no_longer_runs_the_sampler_gets_its_unit_removed(tmp_path):
    unit = tmp_path / ".config" / "systemd" / "user" / "program-audio-sampler.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\n")
    marker = tmp_path / ".config" / "camera-box" / "program-audio-sampler.test-mode"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    r = _lib('strih_session_apps_user_systemctl() { echo "CALL $*"; }; strih_program_audio_retire "$H" op; '
             'strih_program_audio_retire "$H" op', H=str(tmp_path))
    assert r.returncode == 0, r.stderr
    assert "CALL op disable --now program-audio-sampler.service" in r.stdout and r.stdout.count("disable") == 1
    assert not unit.exists() and not marker.exists()


def test_the_network_card_check_runs_on_the_task_cpu():
    """issue 1425: unpinned, the check ran its ~100 processes on the CPUs that serve the camera queues too; two of
    the four card losses of 19.-22.12.2026 fell inside a check that found one of those CPUs overloaded."""
    r = subprocess.run(["bash", "-c", f'. "{HOUSEKEEPING}"; printf "%s\\n" "${{STRIH_HOUSEKEEPING_UNITS[@]}}"'],
                       capture_output=True, text=True, timeout=30)
    units = r.stdout.splitlines()
    assert "system:strih-nic-irq-rebalance-check.service" in units, r.stdout + r.stderr
    assert "system:strih-nic-irq-rebalance.service" in units, r.stdout + r.stderr
