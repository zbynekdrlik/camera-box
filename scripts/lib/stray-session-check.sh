#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines two functions, no top-level statements) — matches the
# sibling scripts/lib/*.sh convention (rig-test-dropin.sh, camera-box-restart-verify.sh) of
# deliberately NOT setting `set -euo pipefail` here: sourcing this file executes it in the CALLER's
# shell, so imposing strict mode here would leak into whichever caller sources it. Every
# caller (recording-e2e.sh, bkshading-deploy-relay.sh, deploy-genlock-fleet.sh for the strih-snv arm)
# sets its own strict mode.
#
# scripts/lib/stray-session-check.sh — the READ-ONLY stray recording/streaming guard (issue 758),
# reordered + REPEATED to run immediately BEFORE EVERY rig-mutation step (issue 1271). Sourced by
# recording-e2e.sh, which calls it before the bkshading-relay pause, before the [0/8] parity/painter
# auto-align, before the [2/8] cam1 deploy, and before the [2b/8] ALL_CAMBOX deploy loop (the
# existing pre-[4/8] rig-busy re-check stays).
#
# WHY (issue 1271, TWO live incidents): the check used to sit inside `[0/8] OBS pre-run state`, AFTER
# the fleet MUTATIONS — cambox_parity_align_before_gate (issue 1202, restarts camera-box.service on
# the whole active cam fleet) and frame_probe_parity_align_before_gate (issue 1138, redeploys cam2's
# painter). Run 33571774966: a broadcast started AFTER the job-start rig-busy-gate.sh passed but
# BEFORE `[0/8]`, so the harness restarted every camera's binary while the stream box was
# broadcasting, then refused — too late. Run 33573594588: a broadcast started DURING the ~5 min
# `[1/8]` build (after an early `[0/8]` check passed), and `[2/8]`/`[2b/8]` then deployed to all 7
# cams while live. So ONE early check is not enough — the same read-only predicate must run
# immediately before EACH mutation, catching a broadcast that starts in any gap.
#
# It does NOT re-define "what is a REAL broadcast" — it CALLS the SAME shared
# `obs_phase2.py rig-busy-check` (streaming and/or recording on strih/stream) that the job-start
# gate scripts/rig-busy-gate.sh (#406/#312) uses, reads its `busy` boolean, and refuses on
# busy=true. It ADDS only the issue-1271-requested detail: for each STREAMING box, the ingest SERVER
# url + GetStreamStatus.outputDuration (obs_phase2.py stream-detail), NEVER the stream key.
#
# SEMANTICS (issue 1271 is an ORDERING/repetition fix, not a new gate): like the pre-1271 inline
# check (per-box status behind `2>/dev/null || true`) it fail-OPENS (WARN + proceed) ONLY when NO
# readable box is busy — the job-start rig-busy-gate.sh already fail-CLOSED on a fully-unreachable
# rig. But if rig-busy-check hits a partial outage (one box WS-unreachable, busy=None) while a box
# it COULD read is busy, it REFUSES — the pre-1271 loop refused if EITHER box was active, and never
# mutating during a live broadcast is the whole point.

# stray_session_check_assert HERE STRIH STREAM [WHAT]
#   HERE   = the scripts/ dir holding obs_phase2.py (recording-e2e.sh's $HERE).
#   STRIH  = strih OBS host/IP.
#   STREAM = stream OBS host/IP.
#   WHAT   = optional label of the mutation about to run (e.g. "[2/8] cam1 camera-box deploy"),
#            surfaced in the guard banner + the refusal so the log names WHICH mutation was blocked.
# Refuses (exit 1) BEFORE returning if a REAL broadcast is live; otherwise returns 0. Call it as a
# BARE statement (never $()/a pipe/an `if` condition) so its `exit 1` propagates to the harness
# — the same discipline the adjacent #860 optical preflight uses. The ONE sanctioned alternative is
# a caller with its OWN exit contract (scripts/lib/strih-snv-deploy.sh): it runs the guard in a
# SUBSHELL, maps a non-zero rc to its own code, and names what is live with
# stray_session_busy_summary below. Idempotent + read-only, safe to call repeatedly.
stray_session_check_assert() {
  local HERE="$1" STRIH="$2" STREAM="$3" WHAT="${4:-a rig mutation}"
  echo "[preflight] OBS stray-session guard (before ${WHAT}) — strih + stream must NOT be recording/streaming (#758/#1271; shared rig-busy read, mirrors rig-busy-gate.sh)"
  local out busy
  out="$(python3 "$HERE/obs_phase2.py" rig-busy-check --strih-host "$STRIH" --stream-host "$STREAM" --password "${OBS_PASSWORD:-}" 2>/dev/null || true)"
  busy="$(printf '%s' "$out" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('busy'))" 2>/dev/null || true)"

  if [ "$busy" = "False" ]; then
    echo "    ok: strih + stream are idle (no recording/streaming) — proceeding to ${WHAT}"
    return 0
  fi
  if [ "$busy" != "True" ]; then
    # busy is None/empty -> rig-busy-check hit an all-or-nothing error (a box WS-unreachable) or
    # produced no/garbled output. issue 1271 🟡4: don't blindly fail-open — the pre-1271 per-box
    # loop refused if EITHER box was active even when the other's read failed. So if ANY box
    # rig-busy-check COULD read is busy (streaming/recording), REFUSE (fall through); only when NO
    # readable box is busy do we fail-OPEN (WARN + proceed), matching the pre-1271 empty-read.
    local _readable_busy
    _readable_busy="$(printf '%s' "$out" | python3 -c "import json,sys; d=json.load(sys.stdin); print('yes' if any(x.get('streaming') or x.get('recording') for x in d.get('diagnostics',[])) else '')" 2>/dev/null || true)"
    if [ "$_readable_busy" != "yes" ]; then
      echo "    WARNING: could not read rig-busy state (${out:-no output}); proceeding to ${WHAT} — this guard fail-OPENs only when NO box is readable (the E2E harness's job-start rig-busy-gate.sh fail-closes a fully-unreachable rig; other callers accept this risk) (#1271)" >&2
      return 0
    fi
    # a readable box IS busy despite the partial-outage exit 3 -> fall through and REFUSE.
  fi

  # busy=true (or busy=None with a readable busy box) -> a REAL broadcast (streaming and/or
  # recording) is live on strih and/or stream. REFUSE now, BEFORE the mutation.
  echo "ERROR: [preflight] FAIL: strih/stream OBS is ALREADY recording/streaming — refusing to run ${WHAT} while a broadcast may be LIVE (#758/#1271)." >&2
  echo "    rig-busy-check: $out" >&2
  local _hint _streaming _label _ip _detail
  _hint="$(printf '%s' "$out" | python3 -c "import json,sys; print(json.load(sys.stdin).get('hint',''))" 2>/dev/null || true)"
  [ -n "$_hint" ] && echo "    hint: $_hint" >&2
  # issue 1271: name WHAT is streaming for each streaming box — the ingest SERVER url (key-free) +
  # GetStreamStatus.outputDuration — so a LIVE production broadcast is obvious in the log.
  _streaming="$(printf '%s' "$out" | python3 -c "import json,sys; d=json.load(sys.stdin); print(' '.join(x['host'] for x in d.get('diagnostics',[]) if x.get('streaming')))" 2>/dev/null || true)"
  for _label in $_streaming; do
    case "$_label" in
      strih) _ip="$STRIH" ;;
      stream) _ip="$STREAM" ;;
      *) continue ;;
    esac
    _detail="$(python3 "$HERE/obs_phase2.py" stream-detail --host "$_ip" --password "${OBS_PASSWORD:-}" 2>/dev/null || true)"
    [ -n "$_detail" ] && echo "    ${_label} streaming: $_detail" >&2
  done
  exit 1
}

# stray_session_hosts_for_camera CAM -> "<strih host> <stream host>" of the venue CAM belongs to
# (issue 1506): the venue from the strih fact files (remote_log_camera_venue, remote-logging.sh), the
# boxes from the obs fleet list (obs_fleet_host strih-/stream-<venue>, obs-fleet.sh). The caller sources
# both libs. A camera with no venue, or a venue without both boxes in the list, returns 1 with nothing
# printed: the caller refuses that box, never guards it with another venue's boxes.
stray_session_hosts_for_camera() {
  local venue
  declare -F remote_log_camera_venue >/dev/null && declare -F obs_fleet_host >/dev/null || {
    echo "stray-session-check: remote-logging.sh + obs-fleet.sh must be sourced for the venue hosts (issue 1506)" >&2
    return 1
  }
  venue="$(remote_log_camera_venue "${1-}")" || return 1
  _stray_session_venue_hosts "$venue"
}

# stray_session_hosts_for_home_camera CAM HOME_VENUE -> the guard hosts of a camera the HOME rig's deploy
# dials (issue 1588): its own venue's (stray_session_hosts_for_camera) when a strih lists it; HOME_VENUE's
# strih/stream when NO strih fact file lists it (a camera the layout leaves out, cam5 in the joint rig):
# the home deploy dials camera_resolve's address, the home rig network. A name camera_resolve does not
# know, a fact-file error (two files, a file that does not parse) or a venue without both boxes returns 1
# with nothing printed, never a home fallback. The caller sources camera-set.sh, obs-fleet.sh and
# remote-logging.sh. stray_session_hosts_for_camera itself stays refusal-only (issue 1506).
stray_session_hosts_for_home_camera() {
  declare -F camera_resolve >/dev/null && declare -F remote_log_camera_on_no_strih >/dev/null || {
    echo "stray-session-check: camera-set.sh + remote-logging.sh must be sourced for the home guard hosts (issue 1588)" >&2
    return 1
  }
  (camera_resolve "${1-}") >/dev/null 2>&1 || return 1
  if remote_log_camera_on_no_strih "${1-}"; then
    [ -n "${2-}" ] || { echo "stray-session-check: no home venue named for ${1-} (issue 1588)" >&2; return 1; }
    _stray_session_venue_hosts "$2"
  else
    stray_session_hosts_for_camera "${1-}"
  fi
}

# _stray_session_venue_hosts VENUE -> "<strih host> <stream host>" of VENUE from the obs fleet list.
_stray_session_venue_hosts() {
  local venue="$1" strih stream
  strih="$(obs_fleet_host "strih-${venue}")" && [ -n "$strih" ] \
    || { echo "stray-session-check: no strih-${venue} in the obs fleet list (issue 1506)" >&2; return 1; }
  stream="$(obs_fleet_host "stream-${venue}")" && [ -n "$stream" ] \
    || { echo "stray-session-check: no stream-${venue} in the obs fleet list (issue 1506)" >&2; return 1; }
  printf '%s %s\n' "$strih" "$stream"
}

# stray_session_busy_summary GUARD_STDERR -> one line naming what is live, parsed from
# stray_session_check_assert's OWN refusal output above (its `    rig-busy-check: <json>` line and
# the key-free `    <label> streaming: <detail>` lines) -- e.g. `stream streaming
# (server=rtmp://... outputDuration=...)` or `strih recording (timecode 00:04:10.000)`. Never a
# second WebSocket read, never the stream key. Unparseable = a pointer to the guard output. Those
# two refusal line shapes are therefore an interface: change them together with this parser (the
# strih-snv deploy test pins the pair). Pure; always returns 0.
stray_session_busy_summary() {
  local s
  s="$(printf '%s\n' "${1:-}" | python3 -c '
import json, sys
live, detail, diags = [], {}, []
for line in sys.stdin.read().splitlines():
    t = line.strip()
    if t.startswith("rig-busy-check:"):
        try:
            diags = json.loads(t[len("rig-busy-check:"):]).get("diagnostics") or []
        except (ValueError, AttributeError):
            diags = []
    elif " streaming: " in t:
        box, _, rest = t.partition(" streaming: ")
        detail[box] = rest
for x in diags:
    host = str(x.get("host", "?"))
    if x.get("streaming"):
        live.append(host + " streaming" + (" (" + detail[host] + ")" if host in detail else ""))
    if x.get("recording"):
        tc = x.get("recordTimecode")
        live.append(host + " recording" + (" (timecode " + str(tc) + ")" if tc else ""))
print("; ".join(live))
' 2>/dev/null)" || s=""
  printf '%s\n' "${s:-see the rig-busy guard output above}"
}
