"""Issue 1689: the headphone watch and the power guard of an OBS box start no program while nothing happens.

obs measured on stream-snv that both held the CPU of OBS's sound pump for 1 to 3 ms at a time: the watch ran one
`pw-dump` a second, the guard was a fresh bash with ~40 processes every 45 s.
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VOL = ROOT / "scripts" / "stream_operator_volume.py"
GUARD = ROOT / "scripts" / "imag-power-envelope-guard.sh"
SINK = "stream-operator-headphones"


# ------------------------------------------------------------------------------------- the headphone watch

FAKE_PW_DUMP = r'''#!/usr/bin/env python3
# pw-dump: one list; pw-dump --monitor: the list, then every line of $FAKE_EVENTS as it is written, until it is "die"
import json, os, sys, time
with open(os.environ["FAKE_CALLS"], "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\n")
objs = json.load(open(os.environ["FAKE_DUMP"]))
print(json.dumps(objs, indent=2), flush=True)
if "--monitor" in sys.argv:
    seen = 0
    while True:
        lines = open(os.environ["FAKE_EVENTS"]).read().splitlines()
        for line in lines[seen:]:
            if line == "die":
                sys.exit(1)
            print(json.dumps(json.loads(line), indent=2), flush=True)
        seen = len(lines)
        time.sleep(0.02)
'''


def _node(volume, mute=False):
    return {"id": 41, "type": "PipeWire:Interface:Node",
            "info": {"props": {"node.name": SINK, "media.class": "Audio/Sink", "object.serial": 140},
                     "params": {"Props": [{"mute": mute, "channelVolumes": [volume ** 3] * 2}]}}}


CORE = {"id": 0, "type": "PipeWire:Interface:Core", "info": {"cookie": 77}}


class WatchRig:
    def __init__(self, tmp_path):
        self.dump, self.events, self.calls = (tmp_path / n for n in ("dump.json", "events", "calls"))
        self.set(0.7)
        self.events.write_text("")
        self.calls.write_text("")
        fb = tmp_path / "bin"
        fb.mkdir()
        for name, body in (("pw-dump", FAKE_PW_DUMP), ("wpctl", "#!/bin/sh\nexit 0\n")):
            (fb / name).write_text(body)
            (fb / name).chmod(0o755)
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"volume": 0.7, "restored": "77:140"}))
        env = dict(os.environ, PATH="%s:%s" % (fb, os.environ["PATH"]), FAKE_DUMP=str(self.dump),
                   FAKE_EVENTS=str(self.events), FAKE_CALLS=str(self.calls), STREAM_OPERATOR_VOLUME_STATE=str(state))
        for k in ("STREAM_OPERATOR_VOLUME_PW_DUMP", "STREAM_OPERATOR_VOLUME_WPCTL"):
            env.pop(k, None)
        self.out = tmp_path / "out"
        with open(self.out, "w") as fh:
            self.p = subprocess.Popen([sys.executable, str(VOL), "watch", "--interval", "0.1"], stdout=fh, env=env)

    def set(self, volume, mute=False):
        self.dump.write_text(json.dumps([CORE, _node(volume, mute)]))

    def report(self, objs):
        with open(self.events, "a") as fh:
            fh.write((objs if isinstance(objs, str) else json.dumps(objs)) + "\n")

    def labels(self):
        return self.out.read_text().splitlines()

    def looks(self):
        return len(self.calls.read_text().splitlines())

    def until(self, test, what):
        end = time.time() + 15
        while time.time() < end:
            if test():
                return
            time.sleep(0.02)
        raise AssertionError("%s: labels %s, calls %s" % (what, self.labels(), self.calls.read_text()))

    def settle(self):
        self.until(lambda: self.labels() == ["Slúchadlá 70 %"], "the first label")
        time.sleep(0.6)

    def close(self):
        self.p.send_signal(signal.SIGTERM)
        self.p.wait(10)


def test_the_watch_starts_no_program_while_nothing_changes(tmp_path):
    rig = WatchRig(tmp_path)
    try:
        rig.settle()
        n = rig.looks()
        # other clients come and go: nothing of the headphones changed
        for i in range(5):
            rig.report([{"id": 90, "type": "PipeWire:Interface:Client", "info": {"props": {"n": i}}}])
            rig.report([{"id": 90, "info": None}])
        time.sleep(1.0)  # ten of its intervals
        assert rig.looks() == n, rig.calls.read_text()
        assert rig.labels() == ["Slúchadlá 70 %"]
    finally:
        rig.close()


def test_the_watch_shows_a_change_as_soon_as_pipewire_reports_it(tmp_path):
    rig = WatchRig(tmp_path)
    try:
        rig.settle()
        rig.set(0.5)
        rig.report([_node(0.5)])
        rig.until(lambda: rig.labels()[-1] == "Slúchadlá 50 %", "the new level")
        rig.set(0.5, mute=True)
        rig.report([_node(0.5, True)])
        rig.until(lambda: rig.labels()[-1] == "Slúchadlá stlmené", "the mute")
    finally:
        rig.close()


def test_the_watch_says_gone_and_finds_the_sink_again(tmp_path):
    rig = WatchRig(tmp_path)
    try:
        rig.settle()
        rig.dump.write_text(json.dumps([CORE]))
        rig.report([{"id": 41, "info": None}])
        rig.until(lambda: rig.labels()[-1] == "Slúchadlá nedostupné", "gone")
        time.sleep(0.3)
        n = rig.looks()
        time.sleep(0.6)
        assert rig.looks() == n, "a sink that is gone is waited for, not asked for"
        rig.set(0.7)
        rig.report([_node(0.7)])
        rig.until(lambda: rig.labels()[-1] == "Slúchadlá 70 %", "back")
    finally:
        rig.close()


def test_the_watch_survives_the_end_of_its_monitor(tmp_path):
    rig = WatchRig(tmp_path)
    try:
        rig.settle()
        rig.set(0.3)
        rig.report("die")  # PipeWire restarted: the monitor ends, a new one lists the new state
        rig.until(lambda: rig.labels()[-1] == "Slúchadlá 30 %", "the level after a restart")
    finally:
        rig.close()


def test_the_monitor_ends_with_the_watch(tmp_path):
    rig = WatchRig(tmp_path)
    rig.settle()
    kids = Path("/proc/%d/task/%d/children" % (rig.p.pid, rig.p.pid)).read_text().split()
    assert kids, "the watch keeps one monitor"
    rig.p.kill()
    rig.p.wait(10)
    rig.until(lambda: not any(Path("/proc/" + k).exists() for k in kids), "the monitor is left behind")


# ------------------------------------------------------------------------------------- the power guard

def _box(tmp_path, temp=60, pl1=90):
    sysfs = tmp_path / "sys"
    tz = sysfs / "class/thermal/thermal_zone3"
    tz.mkdir(parents=True)
    (tz / "type").write_text("x86_pkg_temp\n")
    (tz / "temp").write_text("%d\n" % (temp * 1000))
    z = sysfs / "class/powercap/intel-rapl-mmio:0"
    z.mkdir(parents=True)
    (z / "name").write_text("package-0\n")
    (z / "constraint_0_name").write_text("long_term\n")
    (z / "constraint_0_power_limit_uw").write_text("%d\n" % (pl1 * 1000000))
    fb = tmp_path / "bin"
    fb.mkdir()
    (fb / "logger").write_text('#!/bin/sh\necho "$@" >> "%s"\n' % (tmp_path / "log"))
    (fb / "logger").chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (fb, os.environ["PATH"]), IMAG_POWER_SYSFS=str(sysfs), IMAG_PL1_W="90",
               IMAG_PL1_STEPDOWN_W="45", IMAG_TCPU_STEPDOWN_C="93", IMAG_TCPU_RESTORE_C="85",
               IMAG_POWER_GUARD_STATE=str(tmp_path / "state"), IMAG_POWER_GUARD_INTERVAL_S="0.05")
    return env, tz / "temp", z / "constraint_0_power_limit_uw"


def _looks(env, n, **kw):
    return subprocess.run(["bash", str(GUARD)], env=dict(env, IMAG_POWER_GUARD_LOOKS=str(n), **kw),
                          capture_output=True, text=True, timeout=60)


def test_the_guard_starts_no_process_while_the_box_is_cool(tmp_path):
    env, _t, _p = _box(tmp_path)

    def forks(n):
        r = subprocess.run(["strace", "-f", "-qq", "-e", "trace=clone,clone3,fork,vfork", "-o", str(tmp_path / "st"),
                            "bash", str(GUARD)], env=dict(env, IMAG_POWER_GUARD_LOOKS=str(n)),
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return len((tmp_path / "st").read_text().splitlines())

    assert forks(12) == forks(2), "a look of a cool box starts a process"
    body = GUARD.read_text()
    loop = body[body.index("while :"):]
    assert not re.search(r"\bsleep\b|\bcat\b", loop), "the loop waits and reads with bash alone"


def test_the_guard_steps_down_after_two_hot_looks_and_restores(tmp_path):
    env, temp, pl1 = _box(tmp_path, temp=96)
    assert _looks(env, 1).returncode == 0
    assert pl1.read_text().strip() == "90000000", "one hot look is no trend"
    assert _looks(env, 2).returncode == 0
    assert pl1.read_text().strip() == "45000000"
    state = (tmp_path / "state").read_text()
    assert "STEPPED=1" in state and "GUARD_STEPDOWN_W=45" in state, state
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o644
    # a restarted guard knows that it had stepped down
    temp.write_text("90000\n")
    _looks(env, 3)
    assert pl1.read_text().strip() == "45000000", "between the two limits it holds"
    temp.write_text("80000\n")
    _looks(env, 2)
    assert pl1.read_text().strip() == "90000000"
    assert "STEPPED=0" in (tmp_path / "state").read_text()
    log = (tmp_path / "log").read_text()
    assert log.count("STEP-DOWN") == 1 and log.count("RESTORE") == 1, log


def test_the_guard_puts_a_foreign_limit_back_and_never_steps_blind(tmp_path):
    env, temp, pl1 = _box(tmp_path, pl1=25)
    _looks(env, 1)
    assert pl1.read_text().strip() == "90000000"
    assert "RE-ASSERT" in (tmp_path / "log").read_text()
    temp.write_text("")
    r = _looks(env, 3)
    assert r.returncode == 0, r.stderr
    assert pl1.read_text().strip() == "90000000"


def test_the_shared_decision_holds_where_the_guard_does_not_ask_it():
    lib = ROOT / "scripts/lib/imag-power-envelope.sh"
    for tcpu in ("20", "84", "85", "92"):
        r = subprocess.run(["bash", "-c", '. "$1"; imag_power_guard_decision 90 90 45 "$2" 93 85 0 7 0', "x", str(lib),
                            tcpu], capture_output=True, text=True, timeout=20)
        assert r.stdout.strip() == "hold", (tcpu, r.stdout, r.stderr)


def test_the_unit_keeps_the_guard_running_and_a_new_install_restarts_it():
    text = (ROOT / "scripts/lib/obs-box-baseline.sh").read_text()
    unit = text[text.index("imag-power-envelope-guard.service <<PE_GUARD_EOF"):text.index("\nPE_GUARD_EOF")]
    assert "Type=exec" in unit and "oneshot" not in unit, unit
    assert "systemctl restart imag-power-envelope-guard.service" in text
