"""issue 1569 (design issuecomment-7469013461): the NVIDIA GPU of every Linux OBS box at P0 under OBS load.

7.12.2026 the issue-1575 release gate read strih-snv P2 at 20 % util and stream-snv P8 at 19 % util: the driver's
PowerMizer policy was Auto. scripts/lib/obs-box-gpu-perf.sh = the user-side PowerMizer script the OBS launcher runs,
the root boot unit (persistence mode, CUDA clocks override, dGPU firmware limits at max), nvidia-powerd masked, the
driver held; setup-strih step 11d installs it, verify-strih grades it.

The libs run under the callers' `set -euo pipefail`. lspci / systemctl / apt-mark / dpkg-query / nvidia-smi /
nvidia-settings / sudo / sleep are fakes on PATH, the install root and /sys are temp trees through the lib's seams.
Values reach bash as ARGUMENTS, never inside the script text.
"""
import os
import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
BASELINE = SCRIPTS / "lib" / "obs-box-baseline.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
LIB = SCRIPTS / "lib" / "obs-box-gpu-perf.sh"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
LAUNCHER = SCRIPTS / "strih-obs-start.sh"
VERDICT = SCRIPTS / "stream_output_verdict.py"
LEAKY = ("OBS_BOX_GPU_PERF_ROOT", "OBS_BOX_GPU_PERF_SYS", "OBS_BOX_GPU_PERF_X11_DIR", "OBS_BOX_GPU_PERF_EUID",
         "DISPLAY", "XAUTHORITY")

LSPCI_DGPU = ("00:02.0 VGA compatible controller [0300]: Intel Corporation Raptor Lake-S UHD Graphics [8086:a788]\n"
              "01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD107M [GeForce RTX 4060 Max-Q / Mobile] [10de:28e0]\n"
              "01:00.1 Audio device [0403]: NVIDIA Corporation Device [10de:22be]\n")
LSPCI_IGPU = ("00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-UP3 GT2 [8086:46a8]\n"
              "02:00.0 Audio device [0403]: NVIDIA Corporation Device [10de:22be]\n")
DPKG_NVIDIA = ("ii  nvidia-driver-595-open\nii  libnvidia-compute-595\nii  xserver-xorg-video-nvidia-595\n"
               "un  nvidia-driver-570\nrc  libnvidia-gl-570\nii  nvtop\nii  libnvidiaish-other\n")
# `nvidia-smi --query-gpu=pstate,clocks.gr,clocks.max.gr,utilization.gpu,clocks_event_reasons.<5 reasons>
#  --format=csv,noheader,nounits`
CSV_P0 = "P0, 2250, 3105, 21, Not Active, Not Active, Not Active, Not Active, Not Active\n"
CSV_P8_LOAD = "P8, 210, 3105, 19, Not Active, Not Active, Not Active, Not Active, Not Active\n"   # stream-snv 7.12.2026
CSV_P2_LOAD = "P2, 1462, 3090, 20, Not Active, Not Active, Not Active, Not Active, Not Active\n"  # strih-snv 7.12.2026
CSV_CAPPED = "P3, 780, 3105, 30, Active, Active, Not Active, Not Active, Not Active\n"            # stream-snv 5.12.2026
# strih-snv 7.12.2026 10:06 (issuecomment-7477135878): the driver's own low-load state, high clock, nothing caps it
CSV_P4_LOW_LOAD = "P4, 2107, 3090, 25, Not Active, Not Active, Not Active, Not Active, Not Active\n"

FAKE_SYSTEMCTL = r'''#!/bin/bash
echo "$*" >> "$FAKE_LOG"
d="$FAKE_SCTL"
[ "${1:-}" != --no-block ] || shift
cmd="$1"; shift
q=0; [ "${1:-}" != -q ] || { q=1; shift; }
now=0; [ "${1:-}" != --now ] || { now=1; shift; }
u="${1:-}"
case "$cmd" in
  is-enabled)
    if [ -f "$d/masked-$u" ]; then s=masked; elif [ -f "$d/enabled-$u" ]; then s=enabled
    elif [ -f "$d/exists-$u" ] || [ -f "$d/active-$u" ]; then s=disabled; else s=""; fi
    [ "$q" = 1 ] || { [ -z "$s" ] && echo "Failed to get unit file state for $u" >&2 || echo "$s"; }
    [ "$s" = enabled ] ;;
  is-active)
    if [ -f "$d/active-$u" ]; then s=active; else s=inactive; fi
    [ "$q" = 1 ] || echo "$s"
    [ "$s" = active ] ;;
  enable) touch "$d/enabled-$u" ;;
  stop) rm -f "$d/active-$u" ;;
  mask) [ -z "${FAKE_SCTL_MASK_FAIL:-}" ] || exit 1; rm -f "$d/enabled-$u"; touch "$d/masked-$u"; [ "$now" = 0 ] || rm -f "$d/active-$u" ;;
  restart) bash "$OBS_BOX_GPU_PERF_ROOT/usr/local/sbin/obs-box-gpu-boot" && touch "$d/active-$u" ;;
  daemon-reload) ;;
  *) echo "fake systemctl: unhandled $cmd" >&2; exit 3 ;;
esac
'''

FAKE_APT_MARK = r'''#!/bin/bash
echo "apt-mark $*" >> "$FAKE_LOG"
case "$1" in
  showhold) cat "$FAKE_HELD" 2>/dev/null || true ;;
  hold) shift; for p in "$@"; do echo "$p" >> "$FAKE_HELD"; done ;;
  *) exit 3 ;;
esac
'''

FAKE_DPKG_QUERY = r'''#!/bin/bash
# the real one prints `<abbrev> <name>` per package matching one of its glob arguments, in the asked format
[ "$1" = -W ] && [ "$2" = -f ] && [ "$3" = '${db:Status-Abbrev} ${Package}\n' ] || { echo "fake dpkg-query: unexpected $*" >&2; exit 3; }
shift 3
while read -r st name; do
  for g in "$@"; do
    # shellcheck disable=SC2254
    case "$name" in $g) printf '%s %s\n' "$st" "$name"; break ;; esac
  done
done < "$FAKE_DPKG"
'''

FAKE_NVIDIA_SMI = r'''#!/bin/bash
echo "nvidia-smi $*" >> "$FAKE_LOG"
case "$*" in
  -L) [ -z "${FAKE_SMI_DOWN:-}" ] || exit 9; echo "GPU 0: NVIDIA GeForce RTX 4060 Laptop GPU" ;;
  "-pm 1") echo "Enabled persistence mode" ;;
  "-cc 1") [ -z "${FAKE_SMI_CC_FAIL:-}" ] || { echo "not supported" >&2; exit 3; }; echo "CUDA clocks override on" ;;
  "--query-gpu=clocks.max.gr --format=csv,noheader,nounits") echo "${FAKE_SMI_MAX_GR:-3090}" ;;
  "-lgc "*) [ -z "${FAKE_SMI_LGC_FAIL:-}" ] || { echo "not permitted" >&2; exit 4; }; echo "GPU clocks set" ;;
  --query-gpu=driver_version*) if [ -n "${FAKE_SMI_MISMATCH:-}" ]; then echo "Failed to initialize NVML: Driver/library version mismatch"; exit 18; fi; echo "595.112.07" ;;
  --query-gpu=pstate*) cat "$FAKE_SMI_CSV" ;;
  *) echo "fake nvidia-smi: unhandled $*" >&2; exit 3 ;;
esac
'''

FAKE_NVIDIA_SETTINGS = r'''#!/bin/bash
echo "nvidia-settings DISPLAY=${DISPLAY:-} $*" >> "$FAKE_LOG"
case "$*" in
  "-a AllowVRR=0") [ -n "${FAKE_VRR_STUCK:-}" ] || echo 0 > "$FAKE_VRR"; exit 0 ;;
  "-t -q AllowVRR") cat "$FAKE_VRR"; exit 0 ;;
esac
case "$1" in
  -a) [ "${2%=*}" = "[gpu:0]/GPUPowerMizerMode" ] || { echo "fake nvidia-settings: unexpected $*" >&2; exit 3; }
      [ -z "${FAKE_NVS_HANG:-}" ] || exec sleep.real 600
      [ -z "${FAKE_NVS_SET_FAIL:-}" ] || { echo "ERROR: Error assigning value" >&2; exit 1; }
      [ -n "${FAKE_NVS_STUCK:-}" ] || printf '%s\n' "${2##*=}" > "$FAKE_NVS" ;;
  -t) [ "$2" = -q ] && [ "$3" = "[gpu:0]/GPUPowerMizerMode" ] || { echo "fake nvidia-settings: unexpected $*" >&2; exit 3; }
      [ -z "${FAKE_NVS_HANG:-}" ] || exec sleep.real 600
      cat "$FAKE_NVS" ;;
  *) exit 3 ;;
esac
'''

# root drops `-u USER` and EXECS the rest (env VAR=val timeout N cmd ...), the session-apps fake's shape
FAKE_SUDO = r'''#!/bin/bash
echo "sudo $*" >> "$FAKE_LOG"
while [ $# -gt 0 ]; do case "$1" in -u) shift 2 ;; -n|--) shift ;; *) break ;; esac; done
exec "$@"
'''

FAKE_LSPCI = '#!/bin/bash\ncat "$FAKE_LSPCI_OUT"\n'
FAKE_SLEEP = '#!/bin/bash\necho "sleep $*" >> "$FAKE_LOG"\n'


def _exe(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


def _world(tmp_path, lspci=LSPCI_DGPU, csv=CSV_P0, powermizer="2", powerd="enabled", held="", fw=None, x=True):
    """A fake box. powerd: enabled | masked | absent. fw: {name: (current, max)} under asus-armoury."""
    root = tmp_path / "root"
    root.mkdir(parents=True)
    sysd = tmp_path / "sys"
    sysd.mkdir()
    for name, (cur, mx) in (fw or {}).items():
        a = sysd / "class" / "firmware-attributes" / "asus-armoury" / "attributes" / name
        a.mkdir(parents=True)
        (a / "current_value").write_text("%s\n" % cur)
        (a / "max_value").write_text("%s\n" % mx)
    xdir = tmp_path / "x11"
    xdir.mkdir()
    if x:
        (xdir / "X0").write_text("")
    bind = tmp_path / "bin"
    bind.mkdir()
    for name, text in (("systemctl", FAKE_SYSTEMCTL), ("apt-mark", FAKE_APT_MARK), ("dpkg-query", FAKE_DPKG_QUERY),
                       ("nvidia-smi", FAKE_NVIDIA_SMI), ("nvidia-settings", FAKE_NVIDIA_SETTINGS),
                       ("sudo", FAKE_SUDO), ("lspci", FAKE_LSPCI), ("sleep", FAKE_SLEEP)):
        _exe(bind / name, text)
    sctl = tmp_path / "sctl"
    sctl.mkdir()
    if powerd == "enabled":
        (sctl / "enabled-nvidia-powerd.service").write_text("")
        (sctl / "active-nvidia-powerd.service").write_text("")
    elif powerd == "masked":
        (sctl / "masked-nvidia-powerd.service").write_text("")
    (bind / "sleep.real").symlink_to("/bin/sleep")
    (tmp_path / "lspci.txt").write_text(lspci)
    (tmp_path / "dpkg.txt").write_text(DPKG_NVIDIA)
    (tmp_path / "held.txt").write_text(held)
    (tmp_path / "smi.csv").write_text(csv)
    (tmp_path / "nvs.txt").write_text(powermizer + "\n")
    (tmp_path / "vrr.txt").write_text("1\n")   # the driver's default
    env = {
        "OBS_BOX_GPU_PERF_ROOT": str(root),
        "OBS_BOX_GPU_PERF_SYS": str(sysd),
        "OBS_BOX_GPU_PERF_X11_DIR": str(xdir),
        "OBS_BOX_GPU_PERF_EUID": "0",
        "FAKE_LOG": str(tmp_path / "log"),
        "FAKE_SCTL": str(sctl),
        "FAKE_HELD": str(tmp_path / "held.txt"),
        "FAKE_DPKG": str(tmp_path / "dpkg.txt"),
        "FAKE_SMI_CSV": str(tmp_path / "smi.csv"),
        "FAKE_NVS": str(tmp_path / "nvs.txt"),
        "FAKE_VRR": str(tmp_path / "vrr.txt"),
        "FAKE_LSPCI_OUT": str(tmp_path / "lspci.txt"),
    }
    return {"root": root, "sys": sysd, "bin": bind, "env": env, "tmp": tmp_path, "sctl": sctl}


def _run(world, body, *args, extra=None):
    harness = ("set -euo pipefail\n" + '. "%s"\n. "%s"\n' % (BASELINE, PROVISION) +
               'fail() { echo "FAIL: $*" >&2; return 1; }\n'
               'ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n' + body)
    full = {k: v for k, v in os.environ.items() if k not in LEAKY}
    full["PATH"] = "%s:%s" % (world["bin"], full["PATH"])
    full.update(world["env"])
    full.update(extra or {})
    return subprocess.run(["bash", "-c", harness, "harness", *args], capture_output=True, text=True,
                          env=full, cwd=str(REPO), timeout=120)


def _log(world):
    p = world["tmp"] / "log"
    return p.read_text().splitlines() if p.exists() else []


def _paths(world):
    r = world["root"]
    return {"user": r / "usr/local/bin/obs-box-gpu-perf", "boot": r / "usr/local/sbin/obs-box-gpu-boot",
            "unit": r / "etc/systemd/system/obs-box-gpu-boot.service",
            "apt": r / "etc/apt/apt.conf.d/51obs-box-nvidia-lockdown"}


def _install(world, extra=None):
    return _run(world, "obs_box_gpu_perf_install", extra=extra)


def _grade(world, extra=None):
    r = _run(world, 'obs_box_gpu_perf_grade_report "$1"', "newlevel", extra=extra)
    assert r.returncode == 0, r.stderr
    rows = {}
    for line in r.stdout.splitlines():
        m = re.match(r"(PASS|FAIL|NOTE) \(([a-z-]+)\) (.*)", line)
        if m:
            rows[m.group(2)] = (m.group(1), m.group(3))
    return rows


# --- the install (setup-strih step 11d) --------------------------------------------------------------------

def test_install_on_a_dgpu_box_declares_the_whole_policy(tmp_path):
    w = _world(tmp_path, fw={"nv_dynamic_boost": (5, 15), "nv_tgp": (80, 80)})
    r = _install(w)
    assert r.returncode == 0, r.stderr
    p = _paths(w)
    for k, f in p.items():
        assert f.is_file(), k
        assert "camera-box issue 1569" in f.read_text(), k
    assert oct(p["user"].stat().st_mode & 0o777) == "0o755"
    assert oct(p["boot"].stat().st_mode & 0o777) == "0o755"
    assert oct(p["unit"].stat().st_mode & 0o777) == "0o644"
    log = _log(w)
    # the boot unit ran: persistence mode BEFORE the CUDA clocks override
    assert log.index("nvidia-smi -pm 1") < log.index("nvidia-smi -cc 1")
    assert (w["sctl"] / "enabled-obs-box-gpu-boot.service").exists()
    assert (w["sctl"] / "active-obs-box-gpu-boot.service").exists()
    # the firmware limit below its max was raised, the one at max untouched
    fwd = w["sys"] / "class/firmware-attributes/asus-armoury/attributes"
    assert (fwd / "nv_dynamic_boost/current_value").read_text().strip() == "15"
    assert (fwd / "nv_tgp/current_value").read_text().strip() == "80"
    # nvidia-powerd masked AND stopped (the 5.12.2026 cap)
    assert "mask --now nvidia-powerd.service" in log
    assert (w["sctl"] / "masked-nvidia-powerd.service").exists()
    assert not (w["sctl"] / "active-nvidia-powerd.service").exists()
    # only the INSTALLED NVIDIA packages are held (issue 820: never a not-installed name)
    held = (tmp_path / "held.txt").read_text().split()
    assert sorted(held) == ["libnvidia-compute-595", "nvidia-driver-595-open", "xserver-xorg-video-nvidia-595"]
    assert "unattended-upgrades" not in " ".join(log)   # issue 485: unattended-upgrades itself stays


def test_a_rerun_writes_nothing_and_restarts_nothing(tmp_path):
    w = _world(tmp_path)
    assert _install(w).returncode == 0
    p = _paths(w)
    mt = {k: f.stat().st_mtime_ns for k, f in p.items()}
    (tmp_path / "log").write_text("")
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert {k: f.stat().st_mtime_ns for k, f in p.items()} == mt
    log = _log(w)
    assert not any(line.startswith(("restart", "daemon-reload", "mask")) for line in log), log
    assert not any(line.startswith("apt-mark hold") for line in log), log
    assert "written" not in r.stdout


def test_a_stopped_unit_is_applied_again_without_a_file_change(tmp_path):
    w = _world(tmp_path)
    assert _install(w).returncode == 0
    (w["sctl"] / "active-obs-box-gpu-boot.service").unlink()
    (tmp_path / "log").write_text("")
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert "restart obs-box-gpu-boot.service" in _log(w)


def test_no_discrete_nvidia_gpu_is_one_skip_and_nothing_written(tmp_path):
    w = _world(tmp_path, lspci=LSPCI_IGPU)
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert "SKIP gpu perf: no discrete NVIDIA GPU" in r.stdout
    assert not any(f.exists() for f in _paths(w).values())
    assert not any(line.startswith(("mask", "apt-mark hold", "enable")) for line in _log(w))


def test_a_box_without_nvidia_powerd_is_named_not_failed(tmp_path):
    w = _world(tmp_path, powerd="absent")
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert "nvidia-powerd not installed" in r.stdout
    assert not any(line.startswith("mask") for line in _log(w))


def test_a_failed_powerd_mask_fails_the_step_by_name(tmp_path):
    w = _world(tmp_path)
    r = _install(w, extra={"FAKE_SCTL_MASK_FAIL": "1"})
    assert r.returncode != 0
    assert "nvidia-powerd" in r.stderr


def test_a_failed_live_apply_fails_the_step_by_name(tmp_path):
    w = _world(tmp_path)
    r = _install(w, extra={"FAKE_SMI_DOWN": "1"})
    assert r.returncode != 0
    assert "live apply failed" in r.stderr


def test_the_graphics_clock_gets_a_lower_bound_of_two_thirds_of_its_own_maximum(tmp_path):
    # issue 1665, 24.12.2026: strih-snv at 27 % load ran 1267 of 3090 MHz with no throttle reason, the driver
    # had lowered the clock by the load; the release gate asks for half of the maximum
    w = _world(tmp_path)
    r = _install(w)
    assert r.returncode == 0, r.stderr
    log = _log(w)
    assert "nvidia-smi -lgc 2060,3090" in log
    assert log.index("nvidia-smi -pm 1") < log.index("nvidia-smi -lgc 2060,3090")


@pytest.mark.parametrize("extra, why", [
    ({"FAKE_SMI_LGC_FAIL": "1"}, "not permitted"),
    ({"FAKE_SMI_MAX_GR": "[N/A]"}, "[N/A]"),
])
def test_a_card_without_a_settable_clock_is_a_warn_and_the_rest_still_applies(tmp_path, extra, why):
    w = _world(tmp_path, fw={"nv_dynamic_boost": (5, 15)})
    r = _install(w, extra=extra)
    assert r.returncode == 0, r.stderr
    assert "WARN the graphics clock has no lower bound" in r.stderr and why in r.stderr
    fwd = w["sys"] / "class/firmware-attributes/asus-armoury/attributes"
    assert (fwd / "nv_dynamic_boost/current_value").read_text().strip() == "15"


def test_a_refused_cuda_clocks_override_is_a_warn_and_the_firmware_limits_still_apply(tmp_path):
    # review finding 1: -cc is not accepted on every GPU / driver; a refusal must never fail the unit (and with
    # it every setup-strih run), and the firmware limits after it must still be raised
    w = _world(tmp_path, fw={"nv_dynamic_boost": (5, 15)})
    r = _install(w, extra={"FAKE_SMI_CC_FAIL": "1"})
    assert r.returncode == 0, r.stderr
    assert "WARN nvidia-smi -cc 1" in r.stderr and "not supported" in r.stderr
    fwd = w["sys"] / "class/firmware-attributes/asus-armoury/attributes"
    assert (fwd / "nv_dynamic_boost/current_value").read_text().strip() == "15"
    assert (w["sctl"] / "active-obs-box-gpu-boot.service").exists()


def test_the_install_applies_powermizer_to_a_running_x_session_without_a_restart(tmp_path):
    w = _world(tmp_path, powermizer="2")
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "nvs.txt").read_text().strip() == "1"
    assert "applied to the running X session :0" in r.stdout
    assert any(re.match(r"sudo -u newlevel env DISPLAY=:0 XAUTHORITY=/home/newlevel/.Xauthority timeout 30 \S+/usr/local/bin/obs-box-gpu-perf$", line)
               for line in _log(w)), _log(w)
    assert not any(line.startswith(("restart strih-obs", "restart lightdm")) for line in _log(w))


def test_a_refused_live_powermizer_at_install_is_a_warn(tmp_path):
    w = _world(tmp_path)
    r = _install(w, extra={"FAKE_NVS_SET_FAIL": "1"})
    assert r.returncode == 0, r.stderr
    assert "WARN gpu perf: PowerMizer could not be applied on :0" in r.stdout


def test_no_x_display_at_install_names_the_next_obs_start(tmp_path):
    w = _world(tmp_path, x=False)
    r = _install(w)
    assert r.returncode == 0, r.stderr
    assert "no X display :0" in r.stdout
    assert not any("nvidia-settings" in line for line in _log(w))


def test_only_installed_nvidia_driver_packages_match_the_globs(tmp_path):
    # nvtop / libnvidiaish-other are installed but are not driver packages: never held
    w = _world(tmp_path)
    assert _install(w).returncode == 0
    held = (tmp_path / "held.txt").read_text().split()
    assert "nvtop" not in held and "libnvidiaish-other" not in held


# --- the generated boot script -----------------------------------------------------------------------------

def _boot(w, extra=None):
    assert _install(w).returncode == 0
    full = {k: v for k, v in os.environ.items() if k not in LEAKY}
    full["PATH"] = "%s:%s" % (w["bin"], full["PATH"])
    full.update(w["env"])
    full.update(extra or {})
    return subprocess.run(["bash", str(_paths(w)["boot"])], capture_output=True, text=True, env=full, timeout=60)


def test_boot_script_waits_a_bounded_count_for_the_driver_then_fails_loud(tmp_path):
    w = _world(tmp_path)
    r = _boot(w, extra={"FAKE_SMI_DOWN": "1"})
    assert r.returncode == 1
    assert "the NVIDIA driver is not up" in r.stderr
    assert sum(1 for line in _log(w) if line == "sleep 2") == 29


def test_boot_script_leaves_a_non_numeric_firmware_value_alone(tmp_path):
    w = _world(tmp_path, fw={"nv_dynamic_boost": ("abc", 15)})
    r = _boot(w)
    assert r.returncode == 0, r.stderr
    assert "not a number, left alone" in r.stderr
    d = w["sys"] / "class/firmware-attributes/asus-armoury/attributes/nv_dynamic_boost/current_value"
    assert d.read_text().strip() == "abc"


def test_boot_script_fails_2_when_a_firmware_write_does_not_take(tmp_path):
    w = _world(tmp_path, fw={"nv_dynamic_boost": (5, 15)})
    assert _install(w).returncode == 0
    cv = w["sys"] / "class/firmware-attributes/asus-armoury/attributes/nv_dynamic_boost/current_value"
    cv.write_text("5\n")
    cv.chmod(0o444)
    try:
        r = _boot(w)
    finally:
        cv.chmod(0o644)
    assert os.geteuid() != 0, "run as a normal user: root ignores the read-only mode"
    assert r.returncode == 2
    assert "FAILED" in r.stderr


def test_the_unit_never_retries_exit_2_and_bounds_other_restarts():
    r = subprocess.run(["bash", "-c", '. "$1"; obs_box_gpu_perf_unit_text', "h", str(LIB)],
                       capture_output=True, text=True, timeout=30)
    t = r.stdout
    assert "ExecStart=/usr/local/sbin/obs-box-gpu-boot\n" in t
    assert "Restart=on-failure\n" in t and "RestartPreventExitStatus=2\n" in t
    # review finding 1: never an endless 30 s restart loop
    assert "StartLimitIntervalSec=0" not in t
    assert "StartLimitIntervalSec=900\n" in t and "StartLimitBurst=5\n" in t
    assert "WantedBy=multi-user.target\n" in t and "Type=oneshot\n" in t and "RemainAfterExit=yes\n" in t


# --- the user-side PowerMizer script (run by strih-obs-start.sh) -------------------------------------------

def _user(w, extra=None):
    nvs, vrr = w["tmp"] / "nvs.txt", w["tmp"] / "vrr.txt"
    before, vrr_before = nvs.read_text(), vrr.read_text()
    assert _install(w).returncode == 0
    vrr.write_text(vrr_before)
    nvs.write_text(before)   # the install applied PowerMizer to the live X session: start the script from the world's value
    full = {k: v for k, v in os.environ.items() if k not in LEAKY}
    full["PATH"] = "%s:%s" % (w["bin"], full["PATH"])
    full.update(w["env"])
    full.update(extra or {})
    return subprocess.run(["bash", str(_paths(w)["user"])], capture_output=True, text=True, env=full, timeout=60)


def test_user_script_sets_prefer_maximum_performance_on_display_0_and_reads_it_back(tmp_path):
    w = _world(tmp_path, powermizer="2")
    r = _user(w)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "nvs.txt").read_text().strip() == "1"
    assert "nvidia-settings DISPLAY=:0 -a [gpu:0]/GPUPowerMizerMode=1" in _log(w)
    assert "Prefer Maximum Performance" in r.stdout


def test_user_script_bounds_a_hung_x_server(tmp_path):
    # review finding 4: an X server that never answers must not hold the OBS launch
    w = _world(tmp_path)
    t = _paths(w)
    r = _user(w, extra={"FAKE_NVS_HANG": "1"})
    assert r.returncode == 1 and "FAILED" in r.stderr
    assert "timeout 10 nvidia-settings -a" in t["user"].read_text()


def test_user_script_fails_when_the_set_is_refused_or_does_not_stick(tmp_path):
    w = _world(tmp_path / "a")
    r = _user(w, extra={"FAKE_NVS_SET_FAIL": "1"})
    assert r.returncode == 1 and "FAILED" in r.stderr
    w = _world(tmp_path / "b", powermizer="2")
    r = _user(w, extra={"FAKE_NVS_STUCK": "1"})
    assert r.returncode == 1 and "reads '2'" in r.stderr


# --- the grader (verify-strih) -----------------------------------------------------------------------------

def _healthy(tmp_path, **kw):
    w = _world(tmp_path, **kw)
    assert _install(w).returncode == 0
    (tmp_path / "nvs.txt").write_text("1\n")   # the launcher ran the user script
    return w


def test_the_panel_keeps_a_fixed_refresh_rate_1783(tmp_path):
    """1.1.2027: with the panel on the NVIDIA card its refresh followed the program (37 and 17 ms for 33 ms)."""
    w = _world(tmp_path)
    assert _user(w).returncode == 0
    assert (tmp_path / "vrr.txt").read_text().strip() == "0"
    (tmp_path / "vrr.txt").write_text("1\n")
    r = _user(w, extra={"FAKE_VRR_STUCK": "1"})
    assert r.returncode == 1 and "AllowVRR reads '1'" in r.stderr
    (tmp_path / "vrr.txt").write_text("")      # a card without the attribute
    assert _user(w).returncode == 0


@pytest.mark.parametrize("value, state", [("0", "PASS"), ("1", "FAIL"), ("", "NOTE")])
def test_verify_grades_the_variable_refresh_rate_1783(tmp_path, value, state):
    w = _healthy(tmp_path)
    (tmp_path / "vrr.txt").write_text(value + "\n")
    assert _grade(w)["gpu-vrr"][0] == state


def test_a_healthy_box_passes_every_row(tmp_path):
    w = _healthy(tmp_path, fw={"nv_dynamic_boost": (5, 15)})
    rows = _grade(w)
    for k in ("gpu-perf-install", "gpu-powerd", "gpu-driver", "gpu-powermizer", "gpu-fw-limits", "gpu-pstate"):
        assert rows[k][0] == "PASS", (k, rows)
    assert "P0 2250 MHz" in rows["gpu-pstate"][1]
    # the X read runs as the desktop user with its Xauthority, bounded
    assert any(re.match(r"sudo -u newlevel env DISPLAY=:0 XAUTHORITY=/home/newlevel/.Xauthority timeout 10 nvidia-settings", line)
               for line in _log(w)), _log(w)


def test_the_7_12_low_clock_reads_fail_the_pstate_row_like_the_release_gate(tmp_path):
    for i, csv in enumerate((CSV_P8_LOAD, CSV_P2_LOAD)):
        w = _healthy(tmp_path / str(i))
        (tmp_path / str(i) / "smi.csv").write_text(csv)
        state, detail = _grade(w)["gpu-pstate"]
        assert state == "FAIL", csv
        assert "below half of its max" in detail, detail


def test_a_low_load_p4_at_a_high_clock_passes_the_pstate_row(tmp_path):
    """ROZHODNUTE 7.12.2026 (issuecomment-7477228961): real throttling is graded, never the P-state label."""
    w = _healthy(tmp_path)
    (tmp_path / "smi.csv").write_text(CSV_P4_LOW_LOAD)
    state, detail = _grade(w)["gpu-pstate"]
    assert state == "PASS" and "P4 2107 MHz" in detail, detail


def test_a_power_capped_gpu_fails_the_pstate_row(tmp_path):
    w = _healthy(tmp_path)
    (tmp_path / "smi.csv").write_text(CSV_CAPPED)
    state, detail = _grade(w)["gpu-pstate"]
    assert state == "FAIL" and "sw_power_cap" in detail


def test_an_idle_gpu_below_p0_is_not_a_fault(tmp_path):
    w = _healthy(tmp_path)
    (tmp_path / "smi.csv").write_text("P8, 210, 3105, 3, Not Active, Not Active, Not Active, Not Active, Not Active\n")
    assert _grade(w)["gpu-pstate"][0] == "PASS"


def test_the_pstate_row_reads_through_the_release_gates_own_grade():
    s = LIB.read_text()
    assert "bundle_state_output as b, stream_output_verdict as s" in s
    assert "s.grade_gpu([b.read_gpu()])" in s
    assert "GPU_MIN_CLOCK_FRACTION = 0.5" in VERDICT.read_text()
    assert "GPU_OK_PSTATES" not in VERDICT.read_text()


def test_powermizer_not_1_fails_naming_the_live_fix(tmp_path):
    w = _healthy(tmp_path)
    (tmp_path / "nvs.txt").write_text("2\n")
    state, detail = _grade(w)["gpu-powermizer"]
    assert state == "FAIL" and "reads '2'" in detail and "obs-box-gpu-perf" in detail


def test_no_x_display_is_a_note_for_powermizer(tmp_path):
    w = _healthy(tmp_path, x=False)
    assert _grade(w)["gpu-powermizer"][0] == "NOTE"


def test_an_unmasked_or_running_powerd_fails(tmp_path):
    w = _healthy(tmp_path)
    (w["sctl"] / "masked-nvidia-powerd.service").unlink()
    (w["sctl"] / "enabled-nvidia-powerd.service").write_text("")
    assert _grade(w)["gpu-powerd"][0] == "FAIL"
    (w["sctl"] / "enabled-nvidia-powerd.service").unlink()
    (w["sctl"] / "masked-nvidia-powerd.service").write_text("")
    (w["sctl"] / "active-nvidia-powerd.service").write_text("")
    assert _grade(w)["gpu-powerd"][0] == "FAIL"


def test_an_unheld_driver_package_or_a_version_mismatch_fails(tmp_path):
    w = _healthy(tmp_path)
    (tmp_path / "held.txt").write_text("nvidia-driver-595-open\n")
    state, detail = _grade(w)["gpu-driver"]
    assert state == "FAIL" and "libnvidia-compute-595" in detail
    (tmp_path / "held.txt").write_text("nvidia-driver-595-open\nlibnvidia-compute-595\nxserver-xorg-video-nvidia-595\n")
    assert _grade(w)["gpu-driver"][0] == "PASS"
    state, detail = _grade(w, extra={"FAKE_SMI_MISMATCH": "1"})["gpu-driver"]
    assert state == "FAIL" and "mismatch" in detail


def test_a_firmware_limit_below_its_max_fails(tmp_path):
    w = _healthy(tmp_path, fw={"nv_dynamic_boost": (5, 15)})
    (w["sys"] / "class/firmware-attributes/asus-armoury/attributes/nv_dynamic_boost/current_value").write_text("5\n")
    state, detail = _grade(w)["gpu-fw-limits"]
    assert state == "FAIL" and "nv_dynamic_boost=5(max 15)" in detail


def test_no_firmware_limit_is_a_note(tmp_path):
    w = _healthy(tmp_path)
    assert _grade(w)["gpu-fw-limits"][0] == "NOTE"


def test_a_drifted_or_stopped_install_fails(tmp_path):
    w = _healthy(tmp_path)
    p = _paths(w)["boot"]
    p.write_text(p.read_text() + "# hand edit\n")
    assert _grade(w)["gpu-perf-install"][0] == "FAIL"
    w = _healthy(tmp_path / "m")
    _paths(w)["boot"].chmod(0o777)   # review finding 10: a world-writable root script is not the render
    state, detail = _grade(w)["gpu-perf-install"]
    assert state == "FAIL" and "(mode)" in detail
    w = _healthy(tmp_path / "b")
    (w["sctl"] / "active-obs-box-gpu-boot.service").unlink()
    state, detail = _grade(w)["gpu-perf-install"]
    assert state == "FAIL" and "enabled/inactive" in detail


def test_no_dgpu_grades_one_note(tmp_path):
    w = _world(tmp_path, lspci=LSPCI_IGPU)
    rows = _grade(w)
    assert list(rows) == ["gpu-perf"] and rows["gpu-perf"][0] == "NOTE"


# --- wiring ------------------------------------------------------------------------------------------------

def test_setup_strih_runs_step_11d_once_after_11b_before_step_12_within_budget():
    s = SETUP.read_text()
    assert len(s.splitlines()) <= 1000
    assert s.count("obs_box_gpu_perf_install ") == 1
    i = s.index("obs_box_gpu_perf_install ")
    assert s.index('step "11b"') < s.index("systemctl disable strih-nic-irq-affinity.service") < i < s.index("step 12 ")
    assert s.index('step "11d"') < i
    assert '|| fail "issue 1569' in s[i:i + 200]


def test_verify_strih_grades_it_once_within_budget():
    v = VERIFY.read_text()
    assert len(v.splitlines()) <= 1000
    assert v.count('obs_box_gpu_perf_grade_report "${STRIH_LX_USER:-newlevel}"') == 1


def test_strih_provision_sources_the_lib():
    p = PROVISION.read_text()
    assert '. "$(dirname "${BASH_SOURCE[0]}")/obs-box-gpu-perf.sh"' in p


def test_the_launcher_applies_powermizer_before_every_obs_launch_and_never_blocks_obs():
    s = LAUNCHER.read_text()
    call = s.index("  timeout 30 /usr/local/bin/obs-box-gpu-perf || echo \"WARN issue 1569")
    launch = s.index('taskset -c "$ISOLATED_CPUS" "$OBS_BIN"')
    assert s.index("SESSION_ENV=\"$(strih_resolve_session_env)\"") < call < launch
    assert s.index('"$OBS_BIN" "${OBS_ARGS[@]}" &') > call
    assert s.index("if [ -x /usr/local/bin/obs-box-gpu-perf ]; then") < call


def test_the_dgpu_is_found_when_lspci_prints_on_after_the_nvidia_line(tmp_path):
    """Live strih-snv 7.12.2026: lspci lists the NVIDIA GPU FIRST (01:00.0) and much after it. Under the
    callers' `set -o pipefail`, `lspci | grep -q` exits at the first match, lspci dies on SIGPIPE and the
    pipeline reads false, so step 11d printed "SKIP gpu perf: no discrete NVIDIA GPU" on a box with one."""
    lines = ["01:00.0 VGA compatible controller [0300]: NVIDIA Corporation GB207M [GeForce RTX 5050 Max-Q / Mobile] [10de:2dd8] (rev a1)"]
    lines += ["%02x:00.0 PCI bridge [0604]: Advanced Micro Devices, Inc. [AMD] Device [1022:14ee] padding-%s" % (i % 256, "x" * 200)
              for i in range(2000)]
    w = _world(tmp_path, lspci="\n".join(lines) + "\n")
    r = _run(w, 'if obs_box_gpu_perf_has_dgpu; then echo DGPU; else echo NONE; fi\n')
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "DGPU", r.stdout + r.stderr
