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
