#!/usr/bin/env bash
# scripts/rig-dev-handover-check.sh -- the "development" handover check (extended header below).
set -euo pipefail
#
# #1312: ONE dev1 command the supervisor runs the moment the owner hands the rig back after a
# production ("development"). It verifies the whole rig by RUNNING EACH EXISTING read-only probe
# (never a new probe), bounded + drain-safe, and prints ONE Slovak checklist of what the owner
# forgot to switch back into development state -- ending with a single `zabudol si: …` line the
# supervisor pastes verbatim to the owner. Exits non-zero when any item is FORGOT or UNKNOWN.
#
# WHY (owner directive 14.9.2026): after every production some operator-side state stays in
# production shape (muted measurement mic on `mbc`, painter/burns off, EVENT scenes, drifted NDI
# mapping/pins) and nobody notices until the release E2E burns a cycle (13.9.: muted mic ->
# `[4b2/8]` abort). The check must be MY pre-flight, not the owner's memory.
#
# ARCHITECTURE (thin orchestrator + pure engine): this bash script is I/O ONLY. For each item it
# runs the existing probe in its read-only mode (the dev1 alert-watchdog `--dry-run`s;
# obs_burn_filter sweep-check; set-ndi-mapping --verify-only; latency_pins_verify;
# dantesync-version-gate / camera-box-version-gate; rig-mode-state), captures the probe's merged
# stdout+stderr into $WORKDIR/<name>.out and its exit code into <name>.rc, then hands the whole
# capture set to the PURE decision engine `rig_dev_handover_decision.py`, which parses the verdict
# lines / exit codes, maps every item to OK / FORGOT-BY-OWNER / UNKNOWN + a Slovak line, and
# decides the exit code. All logic + all tests live there (pytest Tier-0); this side is orchestration.
#
# The check REPORTS, it NEVER mutates the rig (no `--fix` -- that is a followup). Every probe is
# bounded with `timeout` so a DOWN box (e.g. cam2) fails safe to UNKNOWN, never a hang and never a
# false OK. Each probe COMMAND + TIMEOUT is env-overridable (RDH_<ITEM>_PROBE / RDH_<ITEM>_TIMEOUT)
# so a stubbed run needs no live box.
#
# Usage:
#   scripts/rig-dev-handover-check.sh            # run every probe, print the Slovak checklist
#   scripts/rig-dev-handover-check.sh --json     # machine-readable JSON
#   scripts/rig-dev-handover-check.sh --keep      # keep the capture WORKDIR (debug)
#   scripts/rig-dev-handover-check.sh --help
#
# Env:
#   OBS_PASSWORD   OBS-WebSocket password for the strih/stream/imag OBS reads (burns/mapping/pins).
#   CAM_PW         cam2 ssh password for the rig-mode / painter probe (default: newlevel).
#   STRIH/STREAM/IMAG_HOST, CAM2_HOST   box addresses (defaults below).
#   RDH_TIMEOUT    default per-probe timeout seconds (default 30); RDH_<ITEM>_TIMEOUT overrides one.
#   RDH_<ITEM>_PROBE   override a single probe's script path (Tier-0 stub seam).

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

JSON=0
KEEP=0
while [ $# -gt 0 ]; do
  case "$1" in
    --json) JSON=1 ;;
    --keep) KEEP=1 ;;
    --help | -h)
      sed -n '5,41p' "${BASH_SOURCE[0]}"  # description + Usage + Env (skip shebang/summary/set line)
      exit 0
      ;;
    *)
      echo "rig-dev-handover-check: unknown arg '$1' (try --help)" >&2
      exit 2
      ;;
  esac
  shift
done

# --- box addresses (env-overridable; issue 1584: the strih / stream ones are their fleet facts) ---
# shellcheck source=scripts/lib/obs-fleet.sh
command -v obs_fleet_host >/dev/null 2>&1 || . "$HERE/lib/obs-fleet.sh"  # issue 1584: box addresses = fleet facts
# an explicit STRIH_HOST / STREAM_HOST wins; a fleet list without the row stops the check here by name
# (exit 2) -- never a probe of an empty host, never the silent `set -e` death of a bare lookup
STRIH_HOST="${STRIH_HOST:-}"
[ -n "$STRIH_HOST" ] || STRIH_HOST="$(obs_fleet_host_required strih-snv rig-dev-handover-check.sh STRIH_HOST)" || exit 2
STREAM_HOST="${STREAM_HOST:-}"
[ -n "$STREAM_HOST" ] || STREAM_HOST="$(obs_fleet_host_required stream-snv rig-dev-handover-check.sh STREAM_HOST)" || exit 2
IMAG_HOST="${IMAG_HOST:-10.77.9.182}"
CAM2_HOST="${CAM2_HOST:-10.77.9.62}"
CAM_PW="${CAM_PW:-newlevel}"
# issue 1387: the strih / stream ssh logins of the JPEG XS link read (rig-mode.sh's names + defaults)
STRIH_LX_USER="${STRIH_LX_USER:-newlevel}"
STRIH_LX_PW="${STRIH_LX_PW:-newlevel}"
STREAM_USER="${STREAM_USER:-newlevel}"
STREAM_PW="${STREAM_PW:-newlevel}"
# issue 1372: exported -- the dantesync version gate's --fleet reads it as the default ssh login.
export WIN_SSH_USER="${WIN_SSH_USER:-newlevel}"
CAMSET_LIB="${RDH_CAMSET_LIB:-$HERE/camera-set.sh}"
export OBS_PASSWORD="${OBS_PASSWORD:-}"

# --- issue 1316: is imag-nb retired? (returned to the owner) ------------------------------------
# An explicit RDH_IMAG_RETIRED override wins; else a non-comment `imag:`/`imag-nb:` ack in
# rig-fleet.txt (the rig-wide source of truth the E2E offline-ack reads). When retired we skip the
# pins_imag probe (never probe the dark box) and export RDH_IMAG_RETIRED so the decision engine
# drops the imag-scoped capture (the dantesync version item already EXCLUDES imag-nb via that ack).
_rig_fleet="${RDH_RIG_FLEET:-$HERE/../rig-fleet.txt}"
imag_retired=0
case "${RDH_IMAG_RETIRED:-}" in
  ""|0|false|no|FALSE|No) ;;
  *) imag_retired=1 ;;
esac
if [ "$imag_retired" -eq 0 ] && [ -f "$_rig_fleet" ] && grep -qE '^[[:space:]]*imag(-nb)?:' "$_rig_fleet"; then
  imag_retired=1
fi
export RDH_IMAG_RETIRED="$imag_retired"

# --- default per-probe timeouts + script paths (RDH_* stub seams) -------------------------------
RDH_TIMEOUT="${RDH_TIMEOUT:-30}"
# the two version items ssh the WHOLE fleet (many nodes) -> a more generous default timeout
RDH_DANTESYNC_TIMEOUT="${RDH_DANTESYNC_TIMEOUT:-150}"
RDH_CAMBOX_TIMEOUT="${RDH_CAMBOX_TIMEOUT:-120}"
# #1312: avlatency samples the stream mbc meter ~32 s + ssh-reads the cam2 marker log -> generous bound
RDH_AVLATENCY_TIMEOUT="${RDH_AVLATENCY_TIMEOUT:-100}"
RC_MISSING=127

MIC_PROBE="${RDH_MIC_PROBE:-$HERE/measurement-audio-alert-watchdog.sh}"
# issue 1447: the stream-snv program-audio guard (read-only GET of :8891, its own 5 s HTTP timeout)
MIC_GUARD_PROBE="${RDH_MIC_GUARD_PROBE:-$HERE/program_audio_guard.py}"
PAINTER_PROBE="${RDH_PAINTER_PROBE:-$HERE/optical-chain-alert-watchdog.sh}"
CLOCK_PROBE="${RDH_CLOCK_PROBE:-$HERE/dantesync-clock-alert-watchdog.sh}"
OBS_PROBE="${RDH_OBS_PROBE:-$HERE/obs-liveness-watchdog.sh}"
NET_PROBE="${RDH_NET_PROBE:-$HERE/network-reach-alert-watchdog.sh}"
AUDIOLAG_PROBE="${RDH_AUDIOLAG_PROBE:-$HERE/audio-lag-alert-watchdog.sh}"
GENLOCK_PROBE="${RDH_GENLOCK_PROBE:-$HERE/genlock-lock-alert-watchdog.sh}"
BURN_PROBE="${RDH_BURN_PROBE:-$HERE/obs_burn_filter.py}"
MAPPING_PROBE="${RDH_MAPPING_PROBE:-$HERE/set-ndi-mapping.py}"
PINS_PROBE="${RDH_PINS_PROBE:-$HERE/latency_pins_verify.py}"
DANTESYNC_PROBE="${RDH_DANTESYNC_PROBE:-$HERE/dantesync-version-gate.sh}"
CAMBOX_PROBE="${RDH_CAMBOX_PROBE:-$HERE/camera-box-version-gate.sh}"
AVLATENCY_PROBE="${RDH_AVLATENCY_PROBE:-$HERE/measurement-chain-latency.sh}"
EXPOSURE_PROBE="${RDH_EXPOSURE_PROBE:-$HERE/camera_test_settings.py}"
RIGMODE_LIB="${RDH_RIGMODE_LIB:-$HERE/lib/rig-mode-state.sh}"
# issue 1387 slice 3: the JPEG XS item's two existing read-only probes + the resolver lib that renders
# the box facts on dev1 (it has no /opt/camera-box)
JXS_PROBE="${RDH_JXS_PROBE:-$HERE/obs_jxs_inputs.py}"
JXS_LIVE_LIB="${RDH_JXS_LIVE_LIB:-$HERE/lib/event-jxs-facet.sh}"
PROGRAM_INPUTS_LIB="${RDH_PROGRAM_INPUTS_LIB:-$HERE/lib/program-inputs.sh}"
WATCHDOG_ROSTER="${RDH_WATCHDOG_ROSTER:-$HERE/lib/watchdog-roster.sh}"
DECIDE="${RDH_DECIDE:-$HERE/rig_dev_handover_decision.py}"

# shellcheck source=scripts/lib/unit-env.sh
. "$HERE/lib/unit-env.sh"
# shellcheck source=scripts/lib/bkshading-relay-version.sh
. "$HERE/lib/bkshading-relay-version.sh"  # issue 1452: item 15's relay-vs-the-shading-pin version row
# shellcheck source=scripts/lib/shading-release.sh
. "$HERE/lib/shading-release.sh"  # issue 1487: the pin

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/rig-dev-handover.XXXXXX")"
cleanup() { [ "$KEEP" -eq 1 ] || rm -rf "$WORKDIR"; }
trap cleanup EXIT

_probe_timeout() {
  # per-item override RDH_<ITEM_UPPER>_TIMEOUT, else the global default
  local upper var
  upper="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"
  var="RDH_${upper}_TIMEOUT"
  printf '%s' "${!var:-$RDH_TIMEOUT}"
}

# run_probe <name> <interp> <script> [args...] -- bounded, drain-safe capture. NEVER aborts the run
# on a probe's non-zero exit (a bad verdict is data, not a script failure); a missing probe script
# is recorded as the RC_MISSING sentinel -> UNKNOWN downstream.
run_probe() {
  local name="$1" interp="$2" script="$3"
  shift 3
  local out="$WORKDIR/$name.out" rcf="$WORKDIR/$name.rc" rc=0 t
  t="$(_probe_timeout "$name")"
  if [ ! -e "$script" ]; then
    printf 'MISSING: %s\n' "$script" >"$out"
    printf '%s\n' "$RC_MISSING" >"$rcf"
    return 0
  fi
  # A dev1 alert watchdog runs with the SAME Environment= its systemd --user unit gives the production
  # timer (unit = the script's own name + .service), so this check grades what the timer grades
  # (15.10.2026: obs-liveness's gate binary is set only by the unit's dev1 drop-in). A variable the
  # caller already set wins; no unit = no change.
  local unit_env=()
  case "$(basename "$script")" in
    *watchdog.sh)
      mapfile -t unit_env < <(unit_env_assignments "$(basename "$script" .sh).service")
      ;;
  esac
  timeout "$t" env "${unit_env[@]}" "$interp" "$script" "$@" >"$out" 2>&1 || rc=$?
  printf '%s\n' "$rc" >"$rcf"
  return 0
}

# --- item 1: mic (measurement-audio --dry-run; ssh cam2 + stream OBS-WS) ------------------------
run_probe mic bash "$MIC_PROBE" --dry-run
# issue 1447: the peak cannot tell music/room sound on top of the marker from the marker itself;
# the program-audio guard can (exit 1 = FOREIGN). Its exit code is what the decision grades.
run_probe mic_guard python3 "$MIC_GUARD_PROBE"

# --- item 2: mode (rig-mode-state cam2 painter probe -> TEST/EVENT/UNKNOWN) ----------------------
# Reuse the shared lib's remote snippet + pure classifier. A down/unreachable cam2 -> empty
# snapshot -> UNKNOWN (fail-safe). No mutation.
{
  if [ -e "$RIGMODE_LIB" ] && command -v sshpass >/dev/null 2>&1; then
    # shellcheck source=scripts/lib/rig-mode-state.sh
    . "$RIGMODE_LIB"
    _snap=""
    _snip="$(rig_mode_state_probe_remote_snippet)"
    _mt="$(_probe_timeout mode)"
    _snap="$(timeout "$_mt" sshpass -p "$CAM_PW" ssh \
      -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
      -o ConnectTimeout=5 -o BatchMode=no \
      "root@$CAM2_HOST" "$_snip" 2>/dev/null || true)"
    rig_mode_from_painter_snapshot "$_snap" >"$WORKDIR/mode.out" 2>/dev/null || echo UNKNOWN >"$WORKDIR/mode.out"
  else
    echo UNKNOWN >"$WORKDIR/mode.out"
  fi
  echo 0 >"$WORKDIR/mode.rc"
} || { echo UNKNOWN >"$WORKDIR/mode.out"; echo 0 >"$WORKDIR/mode.rc"; }

# --- item 3: painter (optical-chain --dry-run) --------------------------------------------------
run_probe painter bash "$PAINTER_PROBE" --dry-run

# --- item 4: burns (obs_burn_filter sweep-check per box; exit 1=burns ON=dev OK, 0=none) --------
run_probe burns_strih  python3 "$BURN_PROBE" sweep-check --host "$STRIH_HOST"  --password "$OBS_PASSWORD"
run_probe burns_stream python3 "$BURN_PROBE" sweep-check --host "$STREAM_HOST" --password "$OBS_PASSWORD"

# --- item 5: mapping (set-ndi-mapping --verify-only on strih) -----------------------------------
run_probe mapping_strih python3 "$MAPPING_PROBE" --host "$STRIH_HOST" --password "$OBS_PASSWORD" --verify-only

# --- item 6: pins (latency_pins_verify per box) -------------------------------------------------
run_probe pins_strih  python3 "$PINS_PROBE" --box strih  --host "$STRIH_HOST"  --password "$OBS_PASSWORD"
run_probe pins_stream python3 "$PINS_PROBE" --box stream --host "$STREAM_HOST" --password "$OBS_PASSWORD"
# issue 1316: skip pins_imag when imag-nb is retired (dark box) — the decision drops the capture too.
if [ "$imag_retired" -eq 0 ]; then
  run_probe pins_imag python3 "$PINS_PROBE" --box imag   --host "$IMAG_HOST"   --password "$OBS_PASSWORD"
fi

# --- item 7: clock (dantesync-clock --dry-run) --------------------------------------------------
run_probe clock bash "$CLOCK_PROBE" --dry-run

# --- item 8: obs liveness (obs-liveness --dry-run) ----------------------------------------------
run_probe obs bash "$OBS_PROBE" --dry-run

# --- item 9: net (network-reach --dry-run) ------------------------------------------------------
run_probe net bash "$NET_PROBE" --dry-run

# --- item 10: audio lag (audio-lag --dry-run) ---------------------------------------------------
run_probe audiolag bash "$AUDIOLAG_PROBE" --dry-run

# --- item 11: genlock lock (genlock-lock --dry-run) ---------------------------------------------
run_probe genlock bash "$GENLOCK_PROBE" --dry-run

# --- version items: build the fleet node specs the gates REQUIRE ---------------------------------
# The dantesync/camera-box version gates REFUSE (exit 1) with no `--linux/--win` nodes. Build the
# active-cam `name=root@ip` spec by sourcing the roster lib (camera-set.sh) in a $() SUBSHELL so it
# never pollutes this shell; mirror recording-e2e.sh's [0/8] enumeration. An acked-offline / down
# cam is handled by the gate itself (CAMBOX_OFFLINE_ACK / rig-fleet.txt), never by us.
build_cam_linux_spec() {
  local lib="$1" spec="" cam
  [ -e "$lib" ] || return 0
  # shellcheck source=scripts/camera-set.sh
  . "$lib" 2>/dev/null || return 0
  for cam in ${CAMERA_ACTIVE_SET:-}; do  # issue 1569: camera-set.sh above always sets it (from the home facts)
    if camera_resolve "$cam" 2>/dev/null; then
      spec="$spec $cam=root@${CAMERA_IP}"
    fi
  done
  printf '%s' "${spec# }"
}
CAM_LINUX_SPEC="$(build_cam_linux_spec "$CAMSET_LIB")"

# --- item 12: dantesync version pin (read-only gate; EVERY dantesync node) -----------------------
# issue 1372: the node set is the ONE declared dantesync fleet (scripts/lib/dantesync-fleet.sh, via the
# gate's --fleet): every camera, dev1, the OBS boxes (strih-snv on the --linux arm by its fleet row --
# the issue 1317 part 4 routing now lives in that row), the PP boxes and alex-nb. A retired obs-fleet box
# (imag) drops out; an away traveling box (resolume) is skipped by the gate. The audio-VLAN PCs mbc +
# fohabl are dsync's since 15.11.2026 (issue 1487): no rows, never read here. A row's own ssh credential
# (credvar) is read by NAME from the dev1-local credential file (UNKNOWN when it is missing).
run_probe dantesync bash "$DANTESYNC_PROBE" --fleet

# --- item 13: camera-box uniform build (read-only gate; active cam fleet, relative peer parity) --
if [ -n "$CAM_LINUX_SPEC" ]; then
  run_probe cambox bash "$CAMBOX_PROBE" --linux "$CAM_LINUX_SPEC" --no-main-pin
else
  printf 'roster lib %s unreadable -- no nodes to gate\n' "$CAMSET_LIB" >"$WORKDIR/cambox.out"
  printf '%s\n' "$RC_MISSING" >"$WORKDIR/cambox.rc"
fi

# --- item 14: avlatency (mbc measurement-chain latency vs baseline; read-only paired measurement) --
# measurement-chain-latency.sh reads STREAM_HOST/CAM2_HOST/CAM_PW + OBS_PASSWORD from the env, so export
# them for the child (OBS_PASSWORD is already exported above). It compares the median chain latency to
# ~/.camera-box/measurement-chain-latency-baseline.json (seeded by the supervisor with --baseline after
# a green E2E) and reads UNKNOWN when cam2 is down / no baseline / the painter emit_ts is not wall-clock.
export STREAM_HOST CAM2_HOST CAM_PW
run_probe avlatency bash "$AVLATENCY_PROBE"

# --- item 15: shading (per-cambox bkshading-relay enabled/active + camera online, #1309) ----------
# Read-only per box: systemctl is-enabled/is-active bkshading-relay + curl :8771/api/state for the
# camera-online flag. Emits ONE `verdict=SHADING-*` line per box for the pure decider:
#   SHADING-ON   relay enabled+active AND camera online   (good)
#   SHADING-DEAD relay enabled but NOT active             (forgot: should run, crashed -- #1309)
#   SHADING-OFF  relay disabled/masked (the TEST-mode default per bkshading.md)   (neutral)
#   SHADING-NO-CAMERA relay active but online:false       (neutral)
#   SHADING-UNREACHABLE ssh/curl failed / no /api/state    (neutral -> UNKNOWN, never a false page)
# The per-box detail lives in the capture; a DOWN box fails safe to SHADING-UNREACHABLE (never OK).
# issue 1452 + 1487: a SECOND line per box grades the relay VERSION against the shading pin of this
# tree or of origin/main (scripts/lib/bkshading-relay-version.sh; read in the same ssh call as the
# unit state, so a down box costs no second connect): RELAY-STALE / RELAY-MISSING are
# forgot (an old relay before an event, the 28.10.2026 class), RELAY-CURRENT / RELAY-NONE /
# RELAY-UNKNOWN neutral. Read even while the relay is off: TEST mode is exactly when to catch it.
probe_shading() {
  local spec="$1" pw="$2" tok label ip en act online verdict body port="${SHADING_RELAY_PORT:-8771}"
  local versions cbv rlv pin main
  # Bounds are PER BOX (timeout 8 ssh / 6 curl below), not the whole-item RDH_*_TIMEOUT budget --
  # a per-box bound keeps the worst case linear in the small cambox count and never hangs the run.
  [ -n "$spec" ] || { printf 'roster empty -- no camboxes to probe\n'; return 0; }
  command -v sshpass >/dev/null 2>&1 || { printf 'sshpass missing -- cannot probe shading\n'; return 0; }
  for tok in $spec; do
    label="${tok%%=*}"; ip="${tok#*=root@}"
    en=""; act=""; online=""
    en="$(timeout 8 sshpass -p "$pw" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
      -o ConnectTimeout=5 "root@$ip" \
      "systemctl is-enabled bkshading-relay 2>/dev/null; echo ---; systemctl is-active bkshading-relay 2>/dev/null; echo ---; $(bkshading_relay_versions_cmd)" \
      2>/dev/null || true)"
    versions="$en"
    act="$(printf '%s\n' "$en" | sed -n '/^---$/,$p' | sed '1d' | head -1)"
    en="$(printf '%s\n' "$en" | sed -n '1p')"
    body="$(timeout 6 curl -fsS "http://$ip:$port/api/state" 2>/dev/null || true)"
    online="$(printf '%s' "$body" | grep -o '"online"[[:space:]]*:[[:space:]]*[a-z]*' | grep -o '[a-z]*$' | head -1)"
    case "$en" in
      enabled|static|indirect)
        if [ "$act" = active ]; then
          if [ "$online" = true ]; then verdict=SHADING-ON; else verdict=SHADING-NO-CAMERA; fi
        else
          verdict=SHADING-DEAD
        fi ;;
      disabled|masked) verdict=SHADING-OFF ;;
      *) verdict=SHADING-UNREACHABLE ;;
    esac
    printf '%s (%s): enabled=%s active=%s online=%s -> verdict=%s\n' \
      "$label" "$ip" "${en:-?}" "${act:-?}" "${online:-?}" "$verdict"
    cbv="$(bkshading_relay_versions_field "$versions" camera-box)"
    rlv="$(bkshading_relay_versions_field "$versions" relay)"
    # issue 1452: graded against THIS box's pin (scripts/shading-release-boxes.txt) of this tree, or of
    # origin/main (a pin change on dev reaches the boxes with the merge).
    pin="$(shading_pin_version_for_box "$HERE/.." "$label" 2>/dev/null || true)"
    main="$(shading_pin_version_for_box_at_ref "$HERE/.." origin/main "$label")"
    printf '%s (%s): camera-box=%s relay=%s pin=%s -> verdict=%s\n' \
      "$label" "$ip" "${cbv:-?}" "${rlv:-?}" "${pin:-?}" "$(bkshading_relay_version_verdict "$pin" "$rlv" "$main")"
  done
  return 0
}
probe_shading "$CAM_LINUX_SPEC" "$CAM_PW" >"$WORKDIR/shading.out" 2>&1 || true
echo 0 >"$WORKDIR/shading.rc"

# --- item 16: watchdogs (dev1 --user production-critical alert-watchdog timers, #1319) ------------
# Read-only, dev1-LOCAL (no ssh): the ROOT of the owner's 15.9. complaint was that av-step +
# avsync-lineup timers had NEVER been installed and NOTHING reported it. For every timer in the ONE
# roster (scripts/lib/watchdog-roster.sh) emit ONE raw line for the pure decider:
#   watchdog <timer> scope=<core|imag> unit=<present|absent> enabled=<yes|no> active=<yes|no> age_s=<N|na>
# from `systemctl --user is-enabled/is-active` + the timer's LastTriggerUSec age. A disabled/inactive/
# never-run/stale timer -> SUPERVISOR (the supervisor's to fix, never the owner); no unit file ->
# UNKNOWN. This NEVER mutates -- no enable/disable/start. imag-scoped timers are emitted with
# scope=imag so the decider can drop them once imag is retired (issue 1316).
probe_watchdogs() {
  local roster_lib="$1" entry timer scope en act last age le now unit enabled active
  if [ ! -e "$roster_lib" ]; then printf 'roster lib %s missing\n' "$roster_lib"; return 0; fi
  # shellcheck source=scripts/lib/watchdog-roster.sh
  . "$roster_lib" 2>/dev/null || { printf 'roster lib %s unreadable\n' "$roster_lib"; return 0; }
  command -v systemctl >/dev/null 2>&1 || { printf 'systemctl missing -- cannot probe watchdogs\n'; return 0; }
  now="$(date +%s)"
  for entry in "${WATCHDOG_TIMERS[@]}"; do
    timer="${entry%%:*}"; scope="${entry##*:}"
    en="$(systemctl --user is-enabled "$timer" 2>&1 || true)"; en="${en%%$'\n'*}"
    act="$(systemctl --user is-active "$timer" 2>&1 || true)"; act="${act%%$'\n'*}"
    last="$(systemctl --user show "$timer" -p LastTriggerUSec --value 2>/dev/null || true)"
    age=na
    if [ -n "$last" ]; then
      le="$(date -d "$last" +%s 2>/dev/null || true)"
      [ -n "$le" ] && age="$(( now - le ))"
    fi
    unit=present; enabled=no; active=no
    case "$en" in
      enabled | enabled-runtime | static | indirect | generated | alias) enabled=yes ;;
      disabled | masked | linked | linked-runtime | bad) enabled=no ;;
      not-found | "" | *"No such file"*) unit=absent ;;
      *) enabled=no ;;
    esac
    [ "$act" = active ] && active=yes
    printf 'watchdog %s scope=%s unit=%s enabled=%s active=%s age_s=%s\n' \
      "$timer" "$scope" "$unit" "$enabled" "$active" "$age"
  done
  # issue 1553: a paging arm shipped DISABLED behind a drop-in (the timer runs, the arm only logs)
  # (an older or test roster without the array / the function emits no arm line, never an unbound abort)
  if declare -F watchdog_arm_line >/dev/null; then
    for entry in ${WATCHDOG_REQUIRED_ARMS[@]+"${WATCHDOG_REQUIRED_ARMS[@]}"}; do
      watchdog_arm_line "$entry"
    done
  fi
  return 0
}
probe_watchdogs "$WATCHDOG_ROSTER" >"$WORKDIR/watchdogs.out" 2>&1 || true
echo 0 >"$WORKDIR/watchdogs.rc"

# --- item 17: exposure (the test camera's production ISO/shutter snapshot, issue 1371) ----------
# dev1-LOCAL read of the snapshot the E2E takes before its first exposure set and `rig-mode.sh event`
# restores + moves aside: ONE `exposure state=none|pending|restored|invalid ...` line. At the handover
# a PENDING snapshot means the last EVENT switch did NOT restore it (production ran on the TEST
# exposure). Read-only; the path honours CAMERA_PROD_EXPOSURE_SNAPSHOT like the E2E + rig-mode do.
run_probe exposure python3 "$EXPOSURE_PROBE" snapshot-state

# --- item 18: jxs (issue 1387 slice 3: the JPEG XS inputs + links, read-only) --------------------
# Per broadcast box: the box FACTS' declared JPEG XS inputs graded live by the SAME `obs_jxs_inputs.py
# --verify` verify-strih item 49 and the E2E [4i/8jxs] run (program_inputs_jxs_box_rows renders the
# manifest from the facts; on the strih it also grades the running program output) -> the raw PASS / FAIL
# / NOTE rows, or ONE `NONE (jxs)` row for a box that declares no JPEG XS (never dialled). Bounded by the
# verifier's own timeout. The decision engine grades the rows.
probe_jxs_box() {
  local role="$1" host="$2" out="$WORKDIR/jxs_$1.out"
  printf '0\n' >"$WORKDIR/jxs_$1.rc"
  if [ ! -e "$JXS_PROBE" ] || [ ! -e "$PROGRAM_INPUTS_LIB" ]; then
    printf 'MISSING: %s %s\n' "$JXS_PROBE" "$PROGRAM_INPUTS_LIB" >"$out"
    printf '%s\n' "$RC_MISSING" >"$WORKDIR/jxs_$1.rc"
    return 0
  fi
  (
    PROGRAM_INPUTS_VERIFY_TIMEOUT_S="$(_probe_timeout jxs)"
    # shellcheck source=scripts/lib/program-inputs.sh
    . "$PROGRAM_INPUTS_LIB" && program_inputs_jxs_box_rows "$(dirname "$JXS_PROBE")" "$host" "$role" "$WORKDIR"
  ) >"$out" 2>&1 || true
  return 0
}
# The links' liveness through the EVENT contract's facet (scripts/lib/event-jxs-facet.sh: the last 1 MiB
# of the newest OBS log at nice 19, never a whole-log read on a broadcast box), on the boxes whose rows
# above are not NONE only; event_assert.py grades it in the decision engine. A box rows capture that did
# not run (MISSING) says nothing about which box declares JPEG XS -> no read, UNKNOWN.
probe_jxs_live() {
  local out="$WORKDIR/jxs_live.out" role first
  local -a args=()
  printf '0\n' >"$WORKDIR/jxs_live.rc"
  for role in strih stream; do
    first=""
    IFS= read -r first <"$WORKDIR/jxs_${role}.out" || true
    case "$first" in
      NONE*) continue ;;
      MISSING*) first="" ;;
    esac
    if [ -z "$first" ] || [ ! -e "$JXS_LIVE_LIB" ]; then
      printf 'MISSING: %s (or the %s rows)\n' "$JXS_LIVE_LIB" "$role" >"$out"
      printf '%s\n' "$RC_MISSING" >"$WORKDIR/jxs_live.rc"
      return 0
    fi
    if [ "$role" = strih ]; then
      args+=("$STRIH_LX_USER" "$STRIH_LX_PW" strih "$STRIH_HOST")
    else
      args+=("$STREAM_USER" "$STREAM_PW" stream "$STREAM_HOST")
    fi
  done
  if [ "${#args[@]}" -eq 0 ]; then
    printf 'NONE (jxs-live) no broadcast box declares a JPEG XS link\n' >"$out"
    return 0
  fi
  (
    EVENT_JXS_SSH_TIMEOUT="$(_probe_timeout jxs_live)"
    # shellcheck source=scripts/lib/event-jxs-facet.sh
    . "$JXS_LIVE_LIB" && live="$(event_jxs_windows_json "${args[@]}")" \
      && event_jxs_declared_add "$live" "$STRIH_HOST" "$STREAM_HOST"  # only the links the box facts declare count
  ) >"$out" 2>/dev/null || true
  return 0
}
probe_jxs_box strih "$STRIH_HOST"
probe_jxs_box stream "$STREAM_HOST"
probe_jxs_live

# --- decide + print ------------------------------------------------------------------------------
json_flag=()
[ "$JSON" -eq 1 ] && json_flag=(--json)
rc=0
python3 "$DECIDE" --work-dir "$WORKDIR" "${json_flag[@]}" || rc=$?
exit "$rc"
