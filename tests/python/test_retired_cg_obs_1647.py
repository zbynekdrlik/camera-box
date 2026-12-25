"""issue 1647 (owner, 22.12.2026: "obs uz sa nepouziva cize moze byt vypnute"): the graphics OBS on
resolume-snv is retired. Nothing of ours starts it, records it or waits for it; the PC itself stays a
fleet box (SongPlayer sends NDI from it), so its clock and network stay watched.

The rig-mode burn checks below came from test_cg_chain_measure_1302.py: they hold for every rig box.
"""
import json
import os
import pathlib
import subprocess

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_RIG = _ROOT / "scripts" / "rig-mode.sh"
_FLEET = _ROOT / "scripts" / "lib" / "obs-fleet.sh"

_FAKE_PY = r'''#!/usr/bin/env bash
echo "PYCALL: $*" >> "$PYLOG"
echo ok
case " $* " in
  *" --host ${FAKE_PY_FAIL_HOST:-none} "*) exit "${FAKE_PY_FAIL_RC:-1}" ;;
esac
'''


def _bin(tmp_path, **files):
    fbin = tmp_path / "bin"
    fbin.mkdir(exist_ok=True)
    for name, text in files.items():
        (fbin / name).write_text(text)
        (fbin / name).chmod(0o755)
    return f"{fbin}:/usr/local/bin:/usr/bin:/bin"


def _fleet(body, **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OBS_FLEET")}
    return subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{_FLEET}"\n{body}'],
                          capture_output=True, text=True, check=False, env={**clean, **env})


def _toggle(tmp_path, extra=None):
    ack = tmp_path / "rig-fleet.txt"
    ack.write_text("# empty\n")
    log = tmp_path / "py.log"
    log.touch()
    p = subprocess.run(
        ["/bin/bash", "-c", f'set -uo pipefail\n. "{_RIG}"\nset +e\ntoggle_burn event; echo "TOGGLE_RC=$?"'],
        capture_output=True, text=True, check=False,
        env={"PATH": _bin(tmp_path, python3=_FAKE_PY), "HOME": str(tmp_path), "PYLOG": str(log),
             "RIG_FLEET_ACK_FILE": str(ack), "OBS_FLEET_HOME": "resolume-snv",
             "IMAG_OFFLINE_ACKED": "1", "IMAG_OFFLINE_ACK_REASON": "test", **(extra or {})})
    return p.stdout, log.read_text()


def test_event_mode_sweeps_the_rig_boxes_and_never_the_retired_obs(tmp_path):
    out, log = _toggle(tmp_path)
    assert "TOGGLE_RC=0" in out, out
    strih = _fleet("obs_fleet_host strih-snv").stdout
    assert f"sweep-off --host {strih}" in log, log
    assert "resolume" not in log, log


def test_event_mode_still_fails_on_a_strih_sweep_failure(tmp_path):
    strih = _fleet("obs_fleet_host strih-snv").stdout
    out, _ = _toggle(tmp_path, {"FAKE_PY_FAIL_HOST": strih, "FAKE_PY_FAIL_RC": "1"})
    assert "TOGGLE_RC=0" not in out


_TIMEOUT = '#!/usr/bin/env bash\necho "TIMEOUT $1 $*" >> "$PYLOG"\nshift\nexec "$@"\n'
_SWEEP_PY = r'''#!/usr/bin/env bash
case "$FAKE_SWEEP" in
  clean) echo '[{"input": "NDI cam1", "burn_on": false}]' ;;
  burn) echo '[{"input": "NDI cam1", "burn_on": true}]'; exit 1 ;;
  *) exit "$FAKE_SWEEP" ;;
esac
'''


@pytest.mark.parametrize("sweep, want", [
    ("clean", {"strih:NDI cam1": False}),
    ("burn", {"strih:NDI cam1": True}),
    ("2", {"strih:__sweep_unreachable__": True}),
    ("124", {"strih:__sweep_unreachable__": True}),
])
def test_the_event_contract_sweep_is_bounded_and_fails_closed(tmp_path, sweep, want):
    body = _RIG.read_text()
    body = body[body.index("event_mode_assert() {"):body.index("\ndo_event() {")]
    start = body.index("  local _asbip _asbbox sweep_arr sweep_rc\n")
    end = body.index("\n", body.index("done < <(obs_burn_targets)", start))
    log = tmp_path / "py.log"
    log.touch()
    harness = ('set -euo pipefail\nhere=/nonexistent\nOBS_WS_PASSWORD=""\n'
               "obs_burn_targets() { printf '192.0.2.2|NDI cam1|strih\\n'; }\n"
               f'contract() {{\n  local burn_json="{{}}"\n{body[start:end]}\n'
               '  echo "BURN=$(printf \'%s\' "$burn_json" | jq -c .)"\n}\ncontract\n')
    p = subprocess.run(["/bin/bash", "-c", harness], capture_output=True, text=True, check=False,
                       env={"PATH": _bin(tmp_path, timeout=_TIMEOUT, python3=_SWEEP_PY),
                            "HOME": str(tmp_path), "PYLOG": str(log), "FAKE_SWEEP": sweep})
    assert p.returncode == 0, p.stderr
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("BURN=")][-1]
    assert json.loads(line[len("BURN="):]) == want
    assert log.read_text().startswith("TIMEOUT 60 ")


def test_the_rig_test_and_the_mode_switch_carry_no_trace_of_the_profile():
    for rel in ("scripts/recording-e2e.sh", "scripts/rig-mode.sh", ".github/workflows/full-path-e2e.yml"):
        text = (_ROOT / rel).read_text()
        for word in ("CG_CHAIN", "cg_chain", "cg-obs-burn-backstop", "CG_HOST_IP"):
            assert word not in text, (rel, word)


# ---- the box stays, its OBS is gone -------------------------------------------------------------

_PROBE = '#!/usr/bin/env bash\n[ "$2" = "$ANSWERS" ]\n'
_RESOLVE = "#!/usr/bin/env bash\necho 192.0.2.7\n"


def _home(tmp_path, box, port, **env):
    path = _bin(tmp_path, probe=_PROBE, resolve=_RESOLVE)
    d = path.split(":")[0]
    return _fleet(f"obs_fleet_is_home {box}", ANSWERS=str(port), OBS_FLEET_STATUS_PROBE_CMD=f"{d}/probe",
                  OBS_FLEET_RESOLVE_CMD=f"{d}/resolve", **env).returncode == 0


def test_resolume_snv_is_home_while_its_clock_service_answers(tmp_path):
    """22.12.2026 19:07:57: the OBS was off, the PC and its clock ran, and the clock watchdog skipped it."""
    assert _home(tmp_path, "resolume-snv", 8898)
    assert _home(tmp_path, "resolume", 8898), "the old name reads the same fact"
    assert not _home(tmp_path, "resolume-snv", 4455)


def test_a_traveling_box_with_an_obs_is_still_home_by_its_obs(tmp_path):
    assert _home(tmp_path, "resolume-pp", 4455)
    assert not _home(tmp_path, "resolume-pp", 8898)
    assert _home(tmp_path, "resolume-snv", 4460, OBS_FLEET_HOME_PORT="4460"), "the override still wins"


def test_the_python_twin_asks_the_same_port(monkeypatch):
    import sys
    monkeypatch.syspath_prepend(str(_ROOT / "scripts"))
    import obs_fleet_table as oft
    for k in list(os.environ):
        if k.startswith("OBS_FLEET"):
            monkeypatch.delenv(k)
    seen = []
    for box in ("resolume-snv", "resolume", "resolume-pp"):
        oft.fleet_is_home(box, resolve=lambda h: "192.0.2.7", probe=lambda h, p: seen.append(p) or True)
    assert seen == [8898, 8898, 4455]


@pytest.mark.parametrize("facet", ["bundle-state", "obs-liveness", "genlock-lock", "render-freeze",
                                   "obs-session", "audio-mixer", "obs-handles"])
def test_no_watchdog_asks_the_retired_obs(facet):
    r = _fleet(f"obs_fleet_boxes {facet}")
    assert r.returncode == 0 and "strih-snv|" in r.stdout and "resolume-snv" not in r.stdout, r.stdout


@pytest.mark.parametrize("facet", ["network-reach", "ndi-sender", "win-baseline"])
def test_the_pc_itself_stays_watched(facet):
    assert "resolume-snv|" in _fleet(f"obs_fleet_boxes {facet}").stdout


@pytest.mark.parametrize("tool, args", [
    ("launch-obs-genlock.sh", ["--box", "resolume-snv"]),
    ("deploy-genlock-fleet.sh", ["--boxes", "resolume-snv"]),
])
def test_our_tools_refuse_to_start_or_deploy_the_retired_obs(tmp_path, tool, args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("OBS_FLEET")}
    p = subprocess.run(["/bin/bash", str(_ROOT / "scripts" / tool), *args], capture_output=True, text=True,
                       check=False, stdin=subprocess.DEVNULL, timeout=60, env={**env, "HOME": str(tmp_path)})
    assert p.returncode == 2, (p.returncode, p.stdout[-400:], p.stderr[-400:])
    assert "resolume-snv has no OBS" in p.stderr, p.stderr[-400:]


def test_the_sound_guard_listens_to_songplayer_only(monkeypatch):
    monkeypatch.syspath_prepend(str(_ROOT / "scripts"))
    for k in ("PROGRAM_AUDIO_CG_BOX", "PROGRAM_AUDIO_CG_SOURCES", "OBS_FLEET", "OBS_FLEET_IDENTITY"):
        monkeypatch.delenv(k, raising=False)
    import program_audio_cg as cg
    assert cg.cg_sources() == ["RESOLUME-SNV (SP-program)"]
