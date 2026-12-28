"""issue 1566, 7.12.2026: intercom v1.9.46's cambox unit carries `LimitRTPRIO=10`, so its ONE `audio` thread
can ask SCHED_FIFO 10 (below camera-box's per-thread FIFO 90/40 on the isolated core): at nice 10 under
SCHED_OTHER the held sidetone lead underran the headset (audible clicks). camera-box accepts exactly that,
as a bounded, graded allowance (the ceiling CAMBOX_INTERCOM_RTPRIO_MAX = 10, declared once in
scripts/lib/cambox-intercom.sh):

- the switch program accepts a staged unit whose only real-time grant is `LimitRTPRIO=` 0..10 and still
  refuses a fifo/rr policy, CPUSchedulingPriority, cap_sys_nice and any other LimitRTPRIO;
- verify-device (bc) grades the LOADED unit's LimitRTPRIO <= 10 and EVERY thread of the running service
  (/proc/<pid>/task/*): SCHED_OTHER, or at most one `audio` thread at SCHED_FIFO 1..10, each on PID 1's
  housekeeping cpus;
- verify-device (ah) counts the FIFO threads of camera-box's OWN process, so the intercom thread can
  neither fail it nor hide a camera-box regression.

Everything runs on the fake camera of cambox_intercom_fakes_1566.py, no box and no network.
"""
import os
import pathlib
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cambox_intercom_fakes_1566 import SWITCH, Box, UNIT_TEXT  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
VERIFY = REPO / "scripts" / "verify-device.sh"
# The released v1.9.46 unit's priority lines (intercom#55): the grant for its audio thread.
UNIT_146 = UNIT_TEXT.replace("LimitRTPRIO=0\n", "LimitRTPRIO=10\n")
EXPECT = {"bin": "a" * 64, "unit": "b" * 64, "conf": "c" * 64, "version": "intercom-cambox 1.9.46 (5c3a1f0)"}
EXPECT_TEXT = "".join(f"{k}={v}\n" for k, v in EXPECT.items())


# --- the switch program: the staged unit -------------------------------------------------------------------

@pytest.mark.parametrize("line", ["LimitRTPRIO=10", "LimitRTPRIO=1", "LimitRTPRIO= 10", "LimitRTPRIO=0"])
def test_the_switch_accepts_a_staged_unit_whose_only_grant_is_limitrtprio_up_to_10(tmp_path, line):
    box = Box(tmp_path)
    (box.stage / "intercom-cambox.service").write_text(UNIT_TEXT.replace("LimitRTPRIO=0", line))
    r = box.switch("service")
    out = r.stdout + r.stderr
    assert r.returncode == 0 and "OK intercom mode service" in r.stdout, out
    assert "real-time priority" not in out
    assert box.owners() == ("svc",) * 3 and box.root() == "ro", out


@pytest.mark.parametrize("unit", [
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=11"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=99"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=infinity"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=5:10"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=010"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO=-1"),
    UNIT_TEXT.replace("LimitRTPRIO=0", "LimitRTPRIO="),
    UNIT_146 + "LimitRTPRIO=50\n",
    UNIT_146 + "CPUSchedulingPolicy=fifo\n",
    UNIT_146 + "CPUSchedulingPolicy=rr\n",
    UNIT_146 + "CPUSchedulingPriority=10\n",
    UNIT_146 + "AmbientCapabilities=CAP_SYS_NICE\n",
    UNIT_146 + "AmbientCapabilities=~\n",
    # systemd strips the blanks around `=` and joins a line ending in a backslash with the next one
    UNIT_146 + "CPUSchedulingPolicy = fifo\n",
    UNIT_146 + "CPUSchedulingPriority =5\n",
    UNIT_146 + "AmbientCapabilities = CAP_SYS_NICE\n",
    UNIT_146 + "CPUSchedulingPolicy=\\\nfifo\n",
    UNIT_146 + "LimitRTPRIO=1\\\n1\n",
], ids=["11", "99", "infinity", "soft-hard", "leading-zero", "negative", "empty", "a-second-line-50",
        "fifo-policy", "rr-policy", "priority", "cap-sys-nice", "every-cap", "spaced-policy",
        "spaced-priority", "spaced-cap", "continued-policy", "continued-limit"])
def test_the_switch_still_refuses_every_other_real_time_grant(tmp_path, unit):
    box = Box(tmp_path)
    before = box.files()
    (box.stage / "intercom-cambox.service").write_text(unit)
    r = box.switch("service")
    out = r.stdout + r.stderr
    assert r.returncode == 1 and "the staged unit asks for a real-time priority" in r.stderr, out
    # the program text never spells the scheduler constants (test_the_program_has_one_close_no_fixed_wait_and_
    # nothing_forbidden bans them), so the refusal says "FIFO <= 10"
    assert "LimitRTPRIO=0..10" in r.stderr and "FIFO <= 10" in r.stderr, "the refusal names the allowance it holds the unit to"
    assert box.files() == before and box.owners() == ("cam",) * 3, out


# --- verify-device (bc): the loaded unit and every thread of the running service ---------------------------

def _verdict(block, mode="service", cam="cam7", expect=EXPECT_TEXT):
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{SWITCH}"\ncambox_intercom_verdict "$@"', "h",
                        block, mode, cam, expect], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "unbound variable" not in r.stderr, r.stderr
    return r.stdout.strip()


def _set(block, **kv):
    for k, v in kv.items():
        block, n = re.subn(rf"(?m)^IC_{k}=.*$", lambda _m, k=k, v=v: f"IC_{k}={v}", block)
        assert n == 1, k
    return block


def _gather(tmp_path, knobs=(), limit="10"):
    """A real gather of the fake service box (its threads shaped by the knobs), the other facts the pinned ones."""
    box = Box(tmp_path, "service")
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"), knobs=knobs)
    assert r.returncode == 0, r.stderr
    cond = box.lib('cambox_intercom_text_sha "$(cambox_intercom_condition_content)"').strip()
    return _set(r.stdout, BIN=EXPECT["bin"], UNITF=EXPECT["unit"], CONF=EXPECT["conf"], COND=cond,
                VERSION=EXPECT["version"], CHECK="0",
                PROPS=f"CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO={limit} Nice=10 ",
                SVC_CPUS="0-1", PID1_CPUS="0-1", STATE="ext4 private/intercom-cambox", STATUS="schema=1 healthy=true stream=cam7 version=1.9.46 reasons=-")


def test_the_gather_lists_every_thread_of_the_service(tmp_path):
    block = _gather(tmp_path, ("svc-audio-fifo10",))
    line = next(ln for ln in block.splitlines() if ln.startswith("IC_SVC_TASKS="))
    tasks = line.split("=", 1)[1].split()
    assert len(tasks) == 2, line
    assert any(t.endswith("|intercom-cambox|0|0|0-1") for t in tasks), line
    assert any(t.endswith("|audio|1|10|0-1") for t in tasks), line


@pytest.mark.parametrize("knobs, limit", [((), "0"), ((), "10"), (("svc-audio-fifo10",), "10")],
                         ids=["no-grant", "grant-unused", "audio-fifo10"])
def test_the_v1_9_46_service_with_its_audio_thread_at_fifo_10_passes(tmp_path, knobs, limit):
    assert _verdict(_gather(tmp_path, knobs, limit)) == "ok"


@pytest.mark.parametrize("knobs, limit, why", [
    ((), "11", "has LimitRTPRIO=11, it must be 0..10"),
    ((), "99", "has LimitRTPRIO=99, it must be 0..10"),
    ((), "infinity", "has LimitRTPRIO=infinity, it must be 0..10"),
    (("svc-audio-fifo11",), "10", "thread audio[" ),
    (("svc-audio-rr10",), "10", "policy 2 rtprio 10"),
    (("svc-worker-fifo5",), "10", "thread worker["),
    (("svc-two-audio",), "10", "2 audio threads run real-time, at most 1 may"),
    (("svc-audio-cpu3",), "10", "runs on cpus '3', the housekeeping cpus (PID 1) are '0-1'"),
    (("svc-rt",), "10", "reads 'policy=1 rtprio=50'"),
], ids=["limit-11", "limit-99", "limit-infinity", "audio-fifo11", "audio-rr", "other-thread-fifo", "two-audio",
        "audio-off-housekeeping", "main-thread-rt"])
def test_anything_beyond_the_one_audio_thread_at_fifo_10_fails(tmp_path, knobs, limit, why):
    out = _verdict(_gather(tmp_path, knobs, limit))
    assert out.startswith("FAIL") and why in out, out
    assert all(ln.startswith("FAIL: ") for ln in out.splitlines()), out


MAIN, AUDIO, RX = "10|intercom-cambox|0|0|0-1", "11|audio|1|10|0-1", "12|vban-rx|1|10|0-1"


@pytest.mark.parametrize("tasks, why", [
    (f"{MAIN} {AUDIO} {RX}", None),  # live on PP cam7, 16.12.2026: intercom v1.9.60 (its issue 55)
    (f"{MAIN} {RX}", None),  # the audio thread not up yet, or its request refused
    (f"{MAIN} {AUDIO} {RX} 13|vban-rx|1|10|0-1", "2 vban-rx threads run real-time, at most 1 may"),
    (f"{MAIN} {AUDIO} 12|vban-rx|1|11|0-1", "thread vban-rx[12] reads policy 1 rtprio 11"),
    (f"{MAIN} {AUDIO} 12|vban-rx|1|10|3", "thread vban-rx[12] runs on cpus '3'"),
    (f"{MAIN} {AUDIO} 12|vban|1|10|0-1", "thread vban[12] reads policy 1 rtprio 10"),
], ids=["audio+vban-rx", "vban-rx", "two-vban-rx", "fifo11", "capture-core", "a-part-of-the-name"])
def test_the_receiver_may_run_fifo_10_beside_the_audio_thread(tmp_path, tasks, why):
    out = _verdict(_set(_gather(tmp_path), SVC_TASKS=tasks))
    assert (out == "ok") if why is None else (out.startswith("FAIL") and why in out), out


@pytest.mark.parametrize("ambient", ["cap_sys_nice", "cap_net_raw cap_sys_nice", "CAP_SYS_NICE"])
def test_a_loaded_unit_that_grants_cap_sys_nice_fails(tmp_path, ambient):
    """The loaded unit is graded like the staged one: no cap_sys_nice ambient capability, even when no
    thread uses it yet."""
    block = _set(_gather(tmp_path, ("svc-audio-fifo10",)),
                 PROPS=f"AmbientCapabilities={ambient} CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=10 Nice=10 ")
    out = _verdict(block)
    assert out.startswith("FAIL") and "AmbientCapabilities" in out and "cap_sys_nice" in out.lower(), out


def test_an_empty_ambient_set_passes(tmp_path):
    block = _set(_gather(tmp_path, ("svc-audio-fifo10",)),
                 PROPS="AmbientCapabilities= CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=10 Nice=10 ")
    assert _verdict(block) == "ok"


def test_the_gather_reads_the_loaded_ambient_capabilities():
    text = (REPO / "scripts" / "lib" / "cambox-intercom.sh").read_text()
    line = next(ln for ln in text.splitlines() if ln.startswith("_ic_p=") and "systemctl show" in ln)
    assert "-p AmbientCapabilities" in line, line


def test_the_audio_threads_failure_names_the_ceiling(tmp_path):
    out = _verdict(_gather(tmp_path, ("svc-audio-fifo11",)))
    assert "SCHED_FIFO 1..10" in out, out


@pytest.mark.parametrize("tasks, why", [
    ("__UNREAD__", "IC_SVC_TASKS could not be read"),
    ("", "no thread of the running intercom-cambox.service could be read"),
    ("12|audio|1|x|0-1", "an unreadable thread line"),
])
def test_an_unread_thread_list_never_passes(tmp_path, tasks, why):
    out = _verdict(_set(_gather(tmp_path), SVC_TASKS=tasks))
    assert out.startswith("FAIL") and why in out, out


def test_a_cut_block_without_the_thread_list_never_passes_in_any_mode(tmp_path):
    box = Box(tmp_path)
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"))
    block = "\n".join(ln for ln in r.stdout.splitlines() if not ln.startswith("IC_SVC_TASKS="))
    assert "IC_SVC_TASKS could not be read" in _verdict(block, "in-program", expect="")


def test_the_threads_are_not_graded_while_the_rig_has_the_service_stopped(tmp_path):
    """cam2 in the rig's TEST direct feed: the service is stopped, so it has no thread to grade."""
    box = Box(tmp_path, "service", name="CAM2", rig=True)
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"))
    cond = box.lib('cambox_intercom_text_sha "$(cambox_intercom_condition_content)"').strip()
    assert "\nIC_SVC_TASKS=\n" in r.stdout, r.stdout
    block = _set(r.stdout, BIN=EXPECT["bin"], UNITF=EXPECT["unit"], CONF=EXPECT["conf"], COND=cond,
                 VERSION=EXPECT["version"], CHECK="0", PROPS="CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=10 Nice=10 ",
                 STATE="ext4 private/intercom-cambox", STATUS="__NONE__ ConnectionRefusedError")  # stopped: no status page
    assert _verdict(block, cam="cam2") == "ok-rig"


def test_the_ceiling_is_declared_once_and_cited_by_the_rule():
    lib = (REPO / "scripts" / "lib" / "cambox-intercom.sh").read_text()
    assert re.search(r'(?m)^CAMBOX_INTERCOM_RTPRIO_MAX="10"$', lib), "the ONE named ceiling"
    assert re.search(r'(?m)^CAMBOX_INTERCOM_RT_THREADS="audio vban-rx"$', lib)
    for path in ("scripts/lib/cambox-intercom-switch.sh", "scripts/lib/cambox-intercom.sh"):
        text = (REPO / path).read_text()
        assert not re.search(r"rtprio\D{0,6}(<=|-le|>|-gt)\s*10\b", text, re.I), f"{path}: a literal 10 beside the constant"
    rule = (REPO / ".claude" / "rules" / "cambox-intercom-service.md").read_text()
    assert "CAMBOX_INTERCOM_RTPRIO_MAX" in rule and "SCHED_FIFO" in rule


# --- verify-device (ah): camera-box's own FIFO threads only -------------------------------------------------

def _ah_remote():
    s = VERIFY.read_text()
    start = s.index('RT_POL_STATE="$(ssh_box \'') + len('RT_POL_STATE="$(ssh_box \'')
    return s[start:s.index("\n')\"", start)]


def test_ah_counts_the_fifo_threads_of_camera_box_alone(tmp_path):
    """The box runs camera-box (2 FIFO threads) and another process with 3 FIFO threads: (ah) reads 2, so a
    foreign FIFO thread (the intercom's audio thread) neither pushes it over the ceiling of 4 nor fills in for
    a camera-box thread that lost its FIFO. A whole-box read would count 5 and fail this."""
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "pgrep").write_text(f"#!{sys.executable}\nimport sys\n"
                                "a = sys.argv[1:]\n"
                                "procs = {'camera-box': '100', 'intercom-cambox': '200'}\n"
                                "if a[:1] == ['-x'] and a[1] in procs: print(procs[a[1]]); sys.exit(0)\n"
                                "if a[:1] == ['-f'] or a[:1] == ['-x']: print('100'); print('200'); sys.exit(0)\n"
                                "sys.exit(1)\n")
    (stub / "ps").write_text(f"#!{sys.executable}\nimport sys\n"
                             "a = sys.argv[1:]\n"
                             "threads = {'100': ['FF 90', 'FF 45', 'FF  5', 'TS  -'], '200': ['TS  -', 'FF 50', 'FF 50', 'FF 50']}\n"
                             "pids = a[a.index('-p') + 1].split(',') if '-p' in a else list(threads)\n"
                             "for p in pids: print('\\n'.join(threads.get(p, [])))\n")
    for name in ("pgrep", "ps"):
        (stub / name).chmod(0o755)
    r = subprocess.run(["/bin/bash", "-c", _ah_remote()], env={"PATH": f"{stub}:/usr/bin:/bin"},
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    has, threads, pid = r.stdout.splitlines()
    assert (has, pid) == ("0", "100"), r.stdout
    n = subprocess.run(["/bin/bash", "-c", f'. "{VERIFY}"; tr ";" "\\n" <<<"$1" | rt_hot_fifo_count', "_", threads],
                       capture_output=True, text=True, timeout=30)
    assert n.stdout.strip() == "2", (threads, n.stdout, n.stderr)  # the encoder's FIFO 5 is no hot path
