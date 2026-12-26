#!/usr/bin/env bash
# imag-nb power-envelope runtime GUARD (#1040) — see the extended header below.
set -euo pipefail
# =============================================================================================
# Stays running as ROOT and looks every ~45 s; imag-power-envelope-guard.timer starts it, and again if it ended.
# A look at a cool box reads two files with bash alone and starts no process: as a oneshot it was ~40 processes
# every 45 s, which held the CPU of OBS's sound pump for up to 3 ms (issue 1689). It REPLACES thermald's one useful
# behavior — reacting to a thermal excursion — with a LOUD, journald-tagged version, so a clamp
# episode ALERTS (dev1-side, off the journal) instead of silently degrading the render. It also
# re-asserts the envelope if something foreign re-programmed PL1. The DECISION is the shared pure
# imag_power_guard_decision (scripts/lib/imag-power-envelope.sh) — never a second copy:
#   TCPU >= IMAG_TCPU_STEPDOWN_C for 2 consecutive reads -> step PL1 down to IMAG_PL1_STEPDOWN_W.
#   TCPU <  IMAG_TCPU_RESTORE_C sustained (2 consecutive) -> restore PL1 to IMAG_PL1_W.
#   live PL1 != expected (foreign re-program) while nominal -> re-assert.
#   otherwise (incl. an unreadable TCPU) -> hold (never a blind step).
# Every transition is `logger -t imag-power-envelope` so `journalctl -t imag-power-envelope` shows
# the whole history. State (streaks + stepped-down flag) is carried in a /run tmpfs file that
# resets on boot — the boot oneshot re-establishes the full envelope, so a fresh boot starts clean. It is
# written at the start and when the stepped-down flag changes; the streaks live in this process.
# PROCHOT remains the hardware backstop underneath all of this. Env knobs: IMAG_PL1_W,
# IMAG_PL1_STEPDOWN_W, IMAG_TCPU_STEPDOWN_C, IMAG_TCPU_RESTORE_C, IMAG_POWER_GUARD_STATE,
# IMAG_POWER_GUARD_INTERVAL_S; for tests IMAG_POWER_GUARD_LOOKS (0 = for ever) and IMAG_POWER_SYSFS (/sys).
# =============================================================================================

for _cand in \
  /usr/local/lib/imag-power-envelope.sh \
  "$(dirname "${BASH_SOURCE[0]}")/lib/imag-power-envelope.sh"; do
  # shellcheck source=scripts/lib/imag-power-envelope.sh disable=SC1090
  [ -r "$_cand" ] && { . "$_cand"; break; }
done
if ! declare -F imag_power_guard_decision >/dev/null 2>&1; then
  logger -t imag-power-envelope -- "FATAL: shared lib imag-power-envelope.sh not found — guard cannot run" 2>/dev/null || true
  echo "imag-power-envelope-guard: FATAL: shared lib not found" >&2
  exit 1
fi

PL1_W="${IMAG_PL1_W:-45}"
STEPDOWN_W="${IMAG_PL1_STEPDOWN_W:-25}"
CEIL_C="${IMAG_TCPU_STEPDOWN_C:-93}"
RESTORE_C="${IMAG_TCPU_RESTORE_C:-85}"
STATE="${IMAG_POWER_GUARD_STATE:-$IMAG_POWER_GUARD_STATE_FILE}"
LOG_TAG="${IMAG_POWER_LOG_TAG:-imag-power-envelope}"

log() { logger -t "$LOG_TAG" -- "$*" 2>/dev/null || true; }

EXPECTED_UW="$(imag_pl1_watts_to_uw "$PL1_W")" || { log "FATAL: invalid IMAG_PL1_W='$PL1_W'"; exit 1; }
STEPDOWN_UW="$(imag_pl1_watts_to_uw "$STEPDOWN_W")" || { log "FATAL: invalid IMAG_PL1_STEPDOWN_W='$STEPDOWN_W'"; exit 1; }

# --- prior state (streaks + stepped-down flag) ------------------------------------------------
HOT=0; COOL=0; STEPPED=0
if [ -r "$STATE" ]; then
  # shellcheck disable=SC1090
  . "$STATE" 2>/dev/null || true
fi
case "$HOT" in ''|*[!0-9]*) HOT=0 ;; esac
case "$COOL" in ''|*[!0-9]*) COOL=0 ;; esac
case "$STEPPED" in 1) : ;; *) STEPPED=0 ;; esac

# --- the two files it reads: found once, by identity (never thermal_zoneN / a constraint number) --
SYSFS="${IMAG_POWER_SYSFS:-/sys}"
INTERVAL_S="${IMAG_POWER_GUARD_INTERVAL_S:-45}"
LOOKS="${IMAG_POWER_GUARD_LOOKS:-0}"

# read_first FILE -> its first line in REPLY (empty when unreadable), with no process
read_first() {
  REPLY=""
  { read -r REPLY < "$1"; } 2>/dev/null || true
}

TEMP_PATH=""; PL1_PATH=""
find_paths() {
  local tz z cn idx
  for tz in "$SYSFS"/class/thermal/thermal_zone*; do
    read_first "$tz/type"
    if [ "$REPLY" = "x86_pkg_temp" ]; then TEMP_PATH="$tz/temp"; break; fi
  done
  for z in "$SYSFS"/class/powercap/intel-rapl-mmio:*/; do
    read_first "${z}name"
    [ "$REPLY" = "package-0" ] || continue
    for cn in "${z}"constraint_*_name; do
      read_first "$cn"
      if [ "$REPLY" = "long_term" ]; then
        idx="${cn##*constraint_}"; idx="${idx%_name}"
        PL1_PATH="${z}constraint_${idx}_power_limit_uw"
        break
      fi
    done
    break
  done
}

write_pl1() {  # write_pl1 <uw> ; echoes nothing, logs its own failure
  local uw="$1"
  if [ -z "$PL1_PATH" ] || [ ! -w "$PL1_PATH" ]; then
    log "WARN: PL1 path unavailable/unwritable — cannot apply ${uw}uW"
    return 1
  fi
  echo "$uw" > "$PL1_PATH" 2>/dev/null || { log "WARN: write of ${uw}uW to $PL1_PATH failed"; return 1; }
}

write_state() {
  local tmp
  tmp="$(mktemp "${STATE}.XXXXXX" 2>/dev/null || echo "${STATE}.tmp")"
  # GUARD_STEPDOWN_W: the step-down watts THIS guard uses, so verify-imag.sh compares the observed clamp value
  # against the guard's OWN authority, not an independent env default that could diverge from a
  # provisioning-time IMAG_PL1_STEPDOWN_W override (#1188). Distinct key from the guard's own
  # STEPDOWN_W/STEPDOWN_UW vars so sourcing this file back never clobbers them.
  if printf 'HOT=%s\nCOOL=%s\nSTEPPED=%s\nGUARD_STEPDOWN_W=%s\n' "$HOT" "$COOL" "$STEPPED" "$STEPDOWN_W" \
    > "$tmp" 2>/dev/null; then
    # World-readable: verify-imag.sh consults STEPPED + GUARD_STEPDOWN_W over a NON-root SSH (newlevel)
    # to tell a legitimate thermal step-down from foreign drift (#1188). The file holds only
    # HOT/COOL/STEPPED + the step-down watts -- no secret. chmod the tmp BEFORE the atomic mv so the
    # installed file is already 0644.
    chmod 0644 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$STATE" 2>/dev/null || rm -f "$tmp" 2>/dev/null || true
  else
    rm -f "$tmp" 2>/dev/null || true
  fi
}

# look: one look at the temperature and the live limit, and what follows from it
look() {
  local tcpu="" cur_uw="" action this_hot=0 this_cool=0 was="$STEPPED"
  { [ -n "$TEMP_PATH" ] && [ -n "$PL1_PATH" ]; } || find_paths
  if [ -n "$TEMP_PATH" ]; then
    read_first "$TEMP_PATH"
    case "$REPLY" in ''|*[!0-9]*) : ;; *) tcpu=$(( REPLY / 1000 )) ;; esac
  fi
  if [ -n "$PL1_PATH" ]; then read_first "$PL1_PATH"; cur_uw="$REPLY"; fi

  # Nothing to decide: at the full limit and below the ceiling the shared decision always says hold (a test
  # asks it). Asking costs a process, so the common look ends here.
  if [ "$STEPPED" = 0 ] && [ -n "$tcpu" ] && [ "$tcpu" -lt "$CEIL_C" ] && [ "$cur_uw" = "$EXPECTED_UW" ]; then
    HOT=0; COOL=0
    return 0
  fi

  # --- decide (the shared pure function) ---
  action="$(imag_power_guard_decision \
    "$cur_uw" "$EXPECTED_UW" "$STEPDOWN_UW" \
    "$tcpu" "$CEIL_C" "$RESTORE_C" \
    "$HOT" "$COOL" "$STEPPED")"

  # --- execute ---
  case "$action" in
    stepdown)
      write_pl1 "$STEPDOWN_UW" \
        && log "STEP-DOWN: TCPU=${tcpu}C >= ${CEIL_C}C for 2 consecutive reads — PL1 ${EXPECTED_UW}->${STEPDOWN_UW}uW (=${STEPDOWN_W}W)"
      ;;
    restore)
      write_pl1 "$EXPECTED_UW" \
        && log "RESTORE: TCPU=${tcpu}C < ${RESTORE_C}C sustained — PL1 restored to ${EXPECTED_UW}uW (=${PL1_W}W)"
      ;;
    reassert)
      write_pl1 "$EXPECTED_UW" \
        && log "RE-ASSERT: live PL1=${cur_uw}uW != expected ${EXPECTED_UW}uW (foreign re-program) — re-applied ${EXPECTED_UW}uW (=${PL1_W}W)"
      ;;
    hold) : ;;
    *) log "WARN: unexpected guard decision '${action}' — holding" ;;
  esac || true

  # --- next state (the shared pure streak-bookkeeping function, unit-tested) ---
  if [ -n "$tcpu" ]; then
    if [ "$tcpu" -ge "$CEIL_C" ]; then this_hot=1
    elif [ "$tcpu" -lt "$RESTORE_C" ]; then this_cool=1
    fi
  fi
  read -r HOT COOL STEPPED <<< "$(imag_power_guard_next_streaks \
    "$action" "$this_hot" "$this_cool" "$HOT" "$COOL" "$STEPPED")"
  [ "$STEPPED" = "$was" ] || write_state
}

write_state
# a pipe nobody writes to: `read -t` on it is a sleep without a process
exec {NAP}<> <(:)
n=0
while :; do
  look
  n=$((n + 1))
  [ "$LOOKS" -eq 0 ] || [ "$n" -lt "$LOOKS" ] || break
  read -r -t "$INTERVAL_S" -u "$NAP" || true
done
