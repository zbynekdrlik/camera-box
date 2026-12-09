#!/usr/bin/env python3
"""#1061 -- latency-pin verify-at-start: REPORT-only drift check (issue 866 latency half).

Issue 866's binding ask was to verify the WHOLE runtime OBS state at OBS start against expected --
"burny VYPNUTE, piny na dohodnutych hodnotach" -- and report drift LOUDLY. Issue 1057 delivered
the BURN half (force OFF: a measurement burn is never legitimate operator state). This is the
LATENCY half, which is genuinely different in kind:

  * Per-source `genlock_latency_ms_src` persists to the OBS scene-collection and RELOADS at OBS
    start (the same persist-to-disk mechanism as the burn -- issue 866 evidence, #707).
  * BUT per-source latency is the operator's A/V-align domain (repo memory "latency is user's
    A/V-align domain"), so the start path may only **REPORT** drift, NEVER force-overwrite --
    forcing would fight the operator, the opposite of the burn case.
  * "Against expected" needs a canonical **agreed pins** baseline -- scripts/latency-pins-baseline.json
    (committed source of truth; the operator records a legitimate re-tune by updating it in a PR).

This script reads the LIVE `genlock_latency_ms_src` for the box's baseline inputs over OBS
WebSocket (read-only -- never SET), diffs against the committed baseline, and reports every drift
LOUD naming box+input+got+want. Exit 0 = every pin on-baseline; exit 1 = drift (a loud ADVISORY
signal, not a launch abort -- OBS is already up); exit 2 = a connect/read failure (fail-closed).

It REUSES the repo's existing framework rather than re-implementing WS plumbing: obs_phase2's
`_conn`/`_rpc`, imag_latency_enforce's `is_ndi_kind` (live NDI enumeration for the imag floor), and
the honest-None `genlock_latency_ms_src` read convention latency_pins_snapshot.read_pin established.
A verify is a different, simpler operation than a gather, so it is its own script (the same
separation imag_latency_enforce.py keeps from phase_sync_calibrate.py).

Usage:
    latency_pins_verify.py --box strih  --host <strih-snv> [--password P] [--baseline PATH]
    latency_pins_verify.py --box stream --host <stream-snv>
    latency_pins_verify.py --box imag   --host 10.77.9.182
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from obs_phase2 import _conn, _rpc  # noqa: E402
from imag_latency_enforce import list_ndi_inputs  # noqa: E402

GENLOCK_SRC_LATENCY_KEY = "genlock_latency_ms_src"
FLOOR_KEY = "_all_ndi_inputs_ms"
# #1295: a PREFIX/pattern-scoped floor sentinel, the middle ground between the explicit-named pins
# (strih/stream) and the all-inputs floor (imag). Value: {"regex": "<ere>", "ms": <int>}. Every live
# NDI input whose name matches `regex` (re.search, the baseline supplies its own case flag) must
# equal `ms`; NON-matching inputs are left alone. The resolume cg-OBS box uses it: the genlock build
# defaults every NDI source to genlock_latency_ms_src=3, but only the SongPlayer `sp-*_video` inputs
# are in this ticket's scope -- NDIAr/VBAN overlays may legitimately differ, so a plain FLOOR_KEY
# would false-report on them. The regex mirrors cg-chain-verify.sh's operator-overridable
# `sp-.*_video` (the sp-* name set is a pattern, never a fixed list).
NDI_MATCH_KEY = "_ndi_inputs_matching"
DEFAULT_BASELINE = os.path.join(_HERE, "latency-pins-baseline.json")


# ---------------------------------------------------------------------------
# Pure diff logic (unit-tested with NO rig, tests/python/test_latency_pins_verify.py)
# ---------------------------------------------------------------------------
def normalize_spec(spec) -> tuple:
    """Normalize a baseline entry to (want_ms:int, tolerance_ms:int).

    A bare int is an EXACT pin (zero tolerance); a dict is {"want_ms": N[, "tolerance_ms": T]}.
    Raises ValueError on anything malformed (a bool -- int subclass -- a string, a missing want,
    or a negative tolerance) rather than silently coercing it to a wrong number."""
    if isinstance(spec, bool):
        raise ValueError(f"pin spec must not be a bool: {spec!r}")
    if isinstance(spec, int):
        return (spec, 0)
    if isinstance(spec, dict):
        want = spec.get("want_ms")
        tol = spec.get("tolerance_ms", 0)
        if isinstance(want, bool) or not isinstance(want, int):
            raise ValueError(f"pin spec 'want_ms' must be an int: {spec!r}")
        if isinstance(tol, bool) or not isinstance(tol, int) or tol < 0:
            raise ValueError(f"pin spec 'tolerance_ms' must be a non-negative int: {spec!r}")
        return (want, tol)
    raise ValueError(f"pin spec must be an int or a dict: {spec!r}")


def diff_pin(name: str, got, spec, build_default=None) -> "str | None":
    """Return None when `got` (an int, or None for an honest N/A live read) is within the
    baseline `spec`'s tolerance band, else a LOUD drift message naming input+got+want+tol.

    #1295: `build_default` (int | None) is the box's GENLOCK-build ndi_source DEFAULT for
    `genlock_latency_ms_src`, read over the existing WS via GetInputDefaultSettings (None on a
    STOCK build, which registers no such default). When `got` is None (the per-input key is
    ABSENT from the saved settings) AND the box is a genlock build, the absent key means the
    build DEFAULT is in effect (the DistroAV fork defaults every ndi_source to
    genlock_latency_ms_src=3, genlock_fifo=true -- vendor/distroav/src/ndi-source.cpp), so it is
    reported `got=default(N)` and is OK when it matches the agreed pin -- NOT a false N/A DRIFT.
    On a stock build (build_default None) an absent key stays N/A DRIFT, unchanged."""
    want, tol = normalize_spec(spec)
    if got is None:
        if build_default is not None:
            if abs(int(build_default) - want) <= tol:
                return None
            return (f'LATENCY-PIN DRIFT input="{name}" got=default({build_default})ms '
                    f'want={want}ms (tol +/-{tol}ms)')
        return f'LATENCY-PIN DRIFT input="{name}" got=N/A want={want}ms (tol +/-{tol}ms)'
    if abs(int(got) - want) <= tol:
        return None
    return f'LATENCY-PIN DRIFT input="{name}" got={got}ms want={want}ms (tol +/-{tol}ms)'


def parse_match_spec(baseline_box: dict) -> "tuple | None":
    """#1295: if `baseline_box` carries the `_ndi_inputs_matching` prefix-floor sentinel, return
    (compiled_regex, want_ms); else None. Raises ValueError on a malformed sentinel (missing/empty
    regex, a non-int ms, a bad pattern) rather than silently degrading to "matches nothing"."""
    spec = baseline_box.get(NDI_MATCH_KEY)
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise ValueError(f"{NDI_MATCH_KEY} must be an object {{regex, ms}}: {spec!r}")
    regex = spec.get("regex")
    ms = spec.get("ms")
    if not isinstance(regex, str) or not regex:
        raise ValueError(f"{NDI_MATCH_KEY}.regex must be a non-empty string: {spec!r}")
    if isinstance(ms, bool) or not isinstance(ms, int):
        raise ValueError(f"{NDI_MATCH_KEY}.ms must be an int: {spec!r}")
    try:
        compiled = re.compile(regex)
    except re.error as e:
        raise ValueError(f"{NDI_MATCH_KEY}.regex is not a valid regex ({e}): {spec!r}") from e
    return (compiled, ms)


def matching_names(compiled, names) -> list:
    """Pure: the subset of `names` the compiled regex matches (re.search), sorted. The baseline's
    own pattern supplies any case flag (e.g. `(?i)`)."""
    return sorted(n for n in names if compiled.search(n))


def verify_box(box: str, baseline_box: dict, live_pins: dict, build_default=None) -> list:
    """Pure: diff every baseline pin for `box` against `live_pins` ({name: int|None}).

    Three baseline shapes: a FLOOR sentinel (`_all_ndi_inputs_ms`) means every LIVE NDI input must
    equal the floor (imag -- its input set is dynamic); a PREFIX-MATCH sentinel
    (`_ndi_inputs_matching` {regex, ms}, #1295) means every live NDI input whose name matches the
    regex must equal ms (resolume -- only the sp-* inputs, non-matching inputs untouched); explicit
    `{name: spec}` entries pin those named inputs. Underscore-prefixed keys (comments, the
    sentinels) are never treated as named pins. Returns a list of `box=<box> <drift msg>` strings
    (empty = every pin on-baseline).

    #1295: `build_default` (int | None) is the genlock-build ndi_source default; it is threaded
    into every `diff_pin` so an ABSENT per-input key on a genlock build resolves to that default
    (OK when it matches the agreed pin) instead of a false N/A DRIFT. None (stock build) keeps the
    prior N/A-DRIFT behaviour."""
    drifts = []
    floor = baseline_box.get(FLOOR_KEY)
    if floor is not None:
        for name in sorted(live_pins):
            msg = diff_pin(name, live_pins[name], floor, build_default=build_default)
            if msg:
                drifts.append(f"box={box} " + msg)
    match = parse_match_spec(baseline_box)
    if match is not None:
        compiled, ms = match
        for name in matching_names(compiled, live_pins):
            msg = diff_pin(name, live_pins[name], ms, build_default=build_default)
            if msg:
                drifts.append(f"box={box} " + msg)
    for name in sorted(baseline_box):
        if name.startswith("_"):
            continue
        msg = diff_pin(name, live_pins.get(name), baseline_box[name], build_default=build_default)
        if msg:
            drifts.append(f"box={box} " + msg)
    return drifts


def baseline_names(baseline_box: dict) -> "list | None":
    """The live inputs to read for a box: None (enumerate every live NDI input) when the box is a
    floor box OR a prefix-match box (#1295 -- we must enumerate to find the matching subset), else
    the explicit named pins (underscore keys excluded)."""
    if FLOOR_KEY in baseline_box or NDI_MATCH_KEY in baseline_box:
        return None
    return sorted(n for n in baseline_box if not n.startswith("_"))


# ---------------------------------------------------------------------------
# WS reader (module-local _rpc so tests monkeypatch ONE point -- imag test convention)
# ---------------------------------------------------------------------------
def _read_one_pin(ws, name: str) -> "int | None":
    """genlock_latency_ms_src for `name` over an already-connected ws -- None if the source or the
    key is missing (honest N/A, mirrors latency_pins_snapshot.read_pin). Never aborts the sweep."""
    try:
        settings = _rpc(ws, "GetInputSettings", {"inputName": name}, ignore_err=True)
    except Exception as e:  # noqa: BLE001 -- any RPC/network failure -> honest N/A, logged not swallowed
        print(f"WARNING: latency_pins_verify: GetInputSettings({name!r}) failed: {e}", file=sys.stderr)
        return None
    if not isinstance(settings, dict):
        return None
    inp = settings.get("inputSettings", {})
    v = inp.get(GENLOCK_SRC_LATENCY_KEY) if isinstance(inp, dict) else None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def read_pins_over_ws(ws, names) -> dict:
    """Read genlock pins over `ws`. `names` = an explicit list, OR None to enumerate every live
    NDI-kind input. Returns {name: int|None}.

    Floor-box enumeration FAILS CLOSED: a failed or malformed `GetInputList` RAISES (never a
    swallowed "0 inputs => vacuously OK" -- the exact fail-open class
    .claude/rules/burn-target-enumeration.md / camera-active-set.md ban). So `ignore_err` is FALSE
    here (an OBS request error -> RuntimeError, a hang -> TimeoutError, both propagate to `main`'s
    fail-closed exit 2), UNLIKE the per-input read below where a missing pin is an honest N/A."""
    if names is None:
        il = _rpc(ws, "GetInputList", {})
        if not isinstance(il, dict) or not isinstance(il.get("inputs"), list):
            raise ValueError(f"GetInputList returned no usable inputs list: {il!r}")
        names = list_ndi_inputs(il["inputs"])
    return {name: _read_one_pin(ws, name) for name in names}


def read_genlock_default_ms(ws) -> "int | None":
    """#1295: the box's GENLOCK-build ndi_source DEFAULT for `genlock_latency_ms_src`, read over
    the ALREADY-connected `ws` via GetInputDefaultSettings(inputKind=ndi_source) -- the SAME call
    obs_phase2._effective_input_settings uses, so NO new transport. The DistroAV fork registers
    this as an obs_data default (ndi_source_getdefaults: obs_data_set_default_int
    genlock_latency_ms_src=3, vendor/distroav/src/ndi-source.cpp), so a non-None return == this box
    runs the genlock build and an absent per-input key means that default is in effect. Stock
    DistroAV has no such default key -> None (absent truly means "no genlock"; the verifier then
    keeps N/A + DRIFT). Best-effort: any read failure -> None (conservatively treated as stock)."""
    try:
        d = _rpc(ws, "GetInputDefaultSettings", {"inputKind": "ndi_source"}, ignore_err=True)
    except Exception as e:  # noqa: BLE001 -- a build-identity read failure is non-fatal: treat as stock
        print(f"WARNING: latency_pins_verify: GetInputDefaultSettings(ndi_source) failed: {e}", file=sys.stderr)
        return None
    if not isinstance(d, dict):
        return None
    defaults = d.get("defaultInputSettings", {})
    v = defaults.get(GENLOCK_SRC_LATENCY_KEY) if isinstance(defaults, dict) else None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def read_live_pins(host: str, password: str, names) -> tuple:
    """Connect to `host` and read (pins, build_default) (raises on a connect failure -> caller
    fail-closes). #1295: `build_default` is the genlock-build ndi_source default (int | None,
    read over the SAME connection) so the caller can resolve an absent per-input key to the build
    default instead of a false N/A DRIFT."""
    ws = _conn(host, password)
    try:
        return read_pins_over_ws(ws, names), read_genlock_default_ms(ws)
    finally:
        ws.close()


def load_baseline(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"baseline {path} is not a JSON object")
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--box", required=True, choices=["strih", "stream", "imag", "resolume"])
    ap.add_argument("--host", required=True)
    ap.add_argument("--password", default=os.environ.get("OBS_PASSWORD", ""))
    ap.add_argument("--baseline", default=DEFAULT_BASELINE)
    args = ap.parse_args(argv)

    baseline = load_baseline(args.baseline)
    baseline_box = baseline.get(args.box)
    if not isinstance(baseline_box, dict):
        print(f"ERROR: latency_pins_verify: baseline has no '{args.box}' box (baseline={args.baseline})", file=sys.stderr)
        return 2

    names = baseline_names(baseline_box)
    try:
        live_pins, build_default = read_live_pins(args.host, args.password, names)
    except Exception as e:  # noqa: BLE001 -- fail-CLOSED: an unreachable box is loud, never a silent clean
        print(
            f"ERROR: latency_pins_verify: could not read {args.box} pins over WS at {args.host}: {e}\n"
            f"       FAIL-CLOSED -- cannot confirm the agreed latency pins; do NOT trust this box's pins.",
            file=sys.stderr,
        )
        return 2

    if FLOOR_KEY in baseline_box and not live_pins:
        # A floor box (imag) with ZERO NDI inputs read is NOT a clean pass -- it means the floor
        # could not be confirmed on any input. Fail CLOSED (never the vacuous green the review
        # flagged), same discipline as the enumeration raise above.
        print(
            f"ERROR: latency_pins_verify: enumerated ZERO NDI inputs on floor box '{args.box}' "
            f"({args.host}) -- cannot confirm the {baseline_box[FLOOR_KEY]}ms floor. FAIL-CLOSED.",
            file=sys.stderr,
        )
        return 2

    # #1295: a prefix-match box (resolume) that matched ZERO live inputs is NOT a clean pass either
    # -- it means the sp-* inputs the regex targets could not be found/read, so the scoped pin is
    # unconfirmed. Fail CLOSED, same discipline as the floor-zero check above (the
    # burn-target-enumeration.md / camera-active-set.md fail-open ban).
    try:
        _match = parse_match_spec(baseline_box)
    except ValueError as e:
        print(f"ERROR: latency_pins_verify: malformed '{NDI_MATCH_KEY}' sentinel for '{args.box}': {e}", file=sys.stderr)
        return 2
    if _match is not None and not matching_names(_match[0], live_pins):
        print(
            f"ERROR: latency_pins_verify: ZERO live NDI inputs on '{args.box}' ({args.host}) match "
            f"the '{_match[0].pattern}' sentinel -- cannot confirm the {_match[1]}ms pin on the "
            f"scoped inputs. FAIL-CLOSED.",
            file=sys.stderr,
        )
        return 2

    drifts = verify_box(args.box, baseline_box, live_pins, build_default=build_default)
    if drifts:
        print(
            f"LATENCY-PIN DRIFT on {args.box} ({args.host}) -- {len(drifts)} input(s) off the agreed "
            f"baseline ({os.path.basename(args.baseline)}). REPORT-ONLY (per-source latency is the "
            f"operator's A/V-align domain -- NOT overwritten):",
            file=sys.stderr,
        )
        for d in drifts:
            print(f"  {d}", file=sys.stderr)
        print(
            "  -> if these are a legitimate re-tune, update scripts/latency-pins-baseline.json in a PR; "
            "if they are an unjustified restart revert (#866/#707), re-apply the agreed pins.",
            file=sys.stderr,
        )
        return 1

    print(f"latency_pins_verify: {args.box} ({args.host}) -- all agreed latency pins on baseline. OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
