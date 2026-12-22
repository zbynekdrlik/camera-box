"""issue 1637: camera-box's own measuring tools slowed the picture copies of the strih OBS (obs#163,
22.12.2026). The program-audio sampler took about 37 MB of new memory from the kernel for every 2 s
window (9400 page faults, each page zeroed) and gave it back; the Companion Satellite watch started a
python3 on an OBS core every 30 s."""
import pathlib
import subprocess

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
    r = subprocess.run(["python3", "-c", CHILD], env={**env, "HOME": str(pathlib.Path.home())},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert int(r.stdout) < 100, f"{r.stdout.strip()} page faults per window: the memory goes back to the kernel"


def test_the_satellite_watch_runs_on_the_task_cpu():
    r = subprocess.run(["bash", "-c", f'. "{HOUSEKEEPING}"; printf "%s\\n" "${{STRIH_HOUSEKEEPING_UNITS[@]}}"'],
                       capture_output=True, text=True, timeout=30)
    assert "user:strih-satellite-watch.service" in r.stdout.splitlines(), r.stdout + r.stderr
