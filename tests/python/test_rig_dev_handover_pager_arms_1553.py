"""issue 1553 (owner 8.12.2026: a feature counts as working only with a live counter showing it ON
and a gate that FAILs when it is off) -- item 16 `watchdogs` also grades the paging ARMS a
production-critical dev1 watchdog ships DISABLED behind a unit drop-in.

The gap: `audio-mixer-alert-watchdog` grades the program-audio RECEIVE loss every pass but pages
only with `AUDIO_MIXER_PROGRAM_RX_PAGE=1` (`.claude/rules/program-audio-rx-watchdog.md`). Item 16
checked only that the TIMER is enabled + active + recent, so a pager whose arm was never switched on
(or lost its drop-in) read as a healthy watchdog: exactly the 8.11. "nikto nedostal alarm" shape.

The roster (`scripts/lib/watchdog-roster.sh`) declares each required arm once
(`WATCHDOG_REQUIRED_ARMS`, `<service>:<KEY>=<VALUE>`); `watchdog_arm_line` reads the unit's
Environment through `systemctl --user show` and prints one raw line; the pure decider turns an arm
that is not on into a SUPERVISOR problem naming the switch.
"""
import os
import pathlib
import subprocess
import sys

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
sys.path.insert(0, str(_SCRIPTS))
import rig_dev_handover_decision as d  # noqa: E402

_ROSTER = _SCRIPTS / "lib" / "watchdog-roster.sh"
_ARM = "audio-mixer-alert-watchdog.service:AUDIO_MIXER_PROGRAM_RX_PAGE=1"


def _wd_line(name, scope="core", unit="present", enabled="yes", active="yes", age_s="30"):
    return "watchdog %s scope=%s unit=%s enabled=%s active=%s age_s=%s" % (
        name, scope, unit, enabled, active, age_s)


def _arm_line(svc="audio-mixer-alert-watchdog.service", want="AUDIO_MIXER_PROGRAM_RX_PAGE=1",
              unit="present", armed="yes"):
    return "watchdog-arm %s want=%s unit=%s armed=%s" % (svc, want, unit, armed)


# --- the pure decider --------------------------------------------------------------------------
def test_an_arm_that_is_on_keeps_the_item_ok():
    r = d.classify_watchdogs("\n".join([_wd_line("audio-mixer-alert-watchdog.timer"), _arm_line()]))
    assert r["status"] == d.OK, r
    assert r["off"] == [] and r["missing"] == []


def test_an_arm_that_is_off_is_a_supervisor_problem_naming_the_switch():
    text = "\n".join([_wd_line("audio-mixer-alert-watchdog.timer"), _arm_line(armed="no")])
    r = d.classify_watchdogs(text)
    assert r["status"] == d.SUPERVISOR, r
    assert len(r["off"]) == 1
    assert "audio-mixer-alert-watchdog.service" in r["off"][0]
    assert "AUDIO_MIXER_PROGRAM_RX_PAGE=1" in r["off"][0]
    assert "AUDIO_MIXER_PROGRAM_RX_PAGE=1" in r["message"]


def test_an_arm_of_a_missing_unit_is_unknown_with_its_name():
    text = "\n".join([_wd_line("x.timer"), _arm_line(unit="absent", armed="no")])
    r = d.classify_watchdogs(text)
    assert r["status"] == d.UNKNOWN, r
    assert r["missing"] and "audio-mixer-alert-watchdog.service" in r["missing"][0]


def test_an_off_arm_fails_the_handover_checklist(tmp_path):
    (tmp_path / "watchdogs.out").write_text(
        "\n".join([_wd_line("audio-mixer-alert-watchdog.timer"), _arm_line(armed="no")]),
        encoding="utf-8")
    (tmp_path / "watchdogs.rc").write_text("0", encoding="utf-8")
    only = [i for i in d.ITEMS if i.key == "watchdogs"]
    entries, _, summary, code = d.evaluate(str(tmp_path), items=only)
    assert code == 1
    assert entries[0]["status"] == d.SUPERVISOR
    assert "AUDIO_MIXER_PROGRAM_RX_PAGE=1" in summary


# --- the roster declares the program-rx arm ----------------------------------------------------
def _roster_arms():
    out = subprocess.run(
        ["bash", "-c", '. "$1"; printf "%s\\n" "${WATCHDOG_REQUIRED_ARMS[@]}"', "_", str(_ROSTER)],
        capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return [x for x in out.stdout.splitlines() if x]


def test_the_roster_requires_the_program_rx_page_arm():
    assert _ARM in _roster_arms()


def test_every_required_arm_names_a_timer_the_roster_watches():
    timers = subprocess.run(
        ["bash", "-c", '. "$1"; for e in "${WATCHDOG_TIMERS[@]}"; do echo "${e%%:*}"; done',
         "_", str(_ROSTER)], capture_output=True, text=True, timeout=20).stdout.split()
    for arm in _roster_arms():
        svc = arm.split(":", 1)[0]
        assert svc.endswith(".service")
        assert svc[: -len(".service")] + ".timer" in timers, arm


# --- the probe line, through a fake `systemctl` -------------------------------------------------
def _fake_systemctl(tmp_path, load_state, environment):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "systemctl"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$*" in\n'
        f'  *"-p LoadState"*) printf "%s\\n" "{load_state}" ;;\n'
        f'  *"-p Environment"*) printf "%s\\n" "{environment}" ;;\n'
        '  *) echo "unexpected systemctl $*" >&2; exit 9 ;;\n'
        "esac\n", encoding="utf-8")
    fake.chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}


def _arm_probe(env):
    return subprocess.run(
        ["bash", "-c", '. "$1"; watchdog_arm_line "$2"', "_", str(_ROSTER), _ARM],
        capture_output=True, text=True, timeout=20, env=env)


def test_the_probe_reads_an_armed_unit(tmp_path):
    env = _fake_systemctl(tmp_path, "loaded", "PATH=/usr/bin AUDIO_MIXER_PROGRAM_RX_PAGE=1")
    out = _arm_probe(env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == _arm_line()


def test_the_probe_reads_a_unit_without_the_drop_in_as_off(tmp_path):
    env = _fake_systemctl(tmp_path, "loaded", "PATH=/usr/bin")
    out = _arm_probe(env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == _arm_line(armed="no")


def test_the_probe_never_takes_a_prefix_or_another_value_for_the_switch(tmp_path):
    for envs in ("AUDIO_MIXER_PROGRAM_RX_PAGE=0", "AUDIO_MIXER_PROGRAM_RX_PAGE=10",
                 "XAUDIO_MIXER_PROGRAM_RX_PAGE=1"):
        sub = tmp_path / envs.replace("=", "_")
        sub.mkdir()
        out = _arm_probe(_fake_systemctl(sub, "loaded", envs))
        assert out.stdout.strip() == _arm_line(armed="no"), envs


def test_the_probe_reads_an_unknown_unit_as_absent(tmp_path):
    env = _fake_systemctl(tmp_path, "not-found", "")
    out = _arm_probe(env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == _arm_line(unit="absent", armed="no")


def test_the_handover_check_emits_the_arm_lines():
    text = (_SCRIPTS / "rig-dev-handover-check.sh").read_text(encoding="utf-8")
    body = text.split("probe_watchdogs() {", 1)[1].split("\n}\n", 1)[0]
    assert "WATCHDOG_REQUIRED_ARMS" in body and "watchdog_arm_line" in body
