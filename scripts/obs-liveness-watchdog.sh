#!/usr/bin/env bash
# scripts/obs-liveness-watchdog.sh — #391 broadcast-OBS liveness/wedge watchdog.
#
# WHY (#391): stream OBS was hung "(Not Responding)" for ~25 HOURS — obs64 pegged
# ~168% CPU, Responding=False, 16.0% frames-missed-due-to-render-lag — and NOTHING detected it. The
# user found it manually a day later. This watchdog is the Windows-OBS sibling of the #281/#350
# rig-restore-watchdog: it runs on a **dev1 systemd --user timer**, polls the broadcast OBS boxes
# (the obs-fleet `obs-liveness` facet: strih-snv -- the Linux production strih since the
# issue-1317 M4 cut-over --, stream-snv, resolume while home) over OBS WebSocket `GetStats` (always network-reachable,
# no ssh/MCP needed), runs the strict `obs_watchdog::classify` verdict (via `obs-watchdog-gate`),
# and — once a wedge is CONFIRMED across 2 consecutive passes — fires a Discord alert IMMEDIATELY.
#
# AUTO-RECOVER DESIGN DECISION (documented on #391 — read before changing this): ssh to the Windows
# boxes is DENIED and the win-* MCP is AGENT-ONLY, so a dev1 systemd timer has NO way to force-kill
# or relaunch a wedged obs64.exe process — every Windows action in this repo already goes through
# an agent driving the win-* MCP (launch-obs-genlock.sh itself is a PURE PLANNER that only PRINTS
# the PowerShell program; see scripts/launch-obs-genlock.sh's own header). So this watchdog
# DETECTS + ALERTS autonomously and embeds the exact ready-to-run recovery command in the alert —
# recovery itself is agent-mediated, consistent with 100% of existing Windows-recovery precedent in
# this repo. A Windows-LOCAL unattended self-heal (Task Scheduler) was considered and intentionally
# NOT built here — it would be the first unattended-control mechanism on these boxes and interacts
# with the existing AHK auto-respawn watcher on strih (see .claude/skills/obs-ops "AHK on strih");
# that is a bigger, riskier, precedent-setting change filed separately for the user's decision.
# issue 1317: the Windows-box reasoning above covers stream/resolume; the Linux strih-snv runs OBS as
# a supervised systemd --user unit (strih-obs.service, Restart=on-failure), so its embedded recovery
# is a plain-ssh `systemctl --user restart` (recovery_plan_for picks it by the box's fleet class).
#
# ALL "should we alert?" logic lives in the PURE scripts/lib/obs-watchdog-decision.sh (unit-tested);
# this script only GATHERS the verdict (via obs-liveness-probe.py) and fires the alert.
#
# SHIPS DISABLED — see systemd/obs-liveness-watchdog.README.md. The SUPERVISOR installs + live-
# verifies it (confirm detect -> confirm -> alert with a genuine wedge, and no false positive
# against a healthy box) before turning the timer on. Do NOT enable it as part of merging this PR.
#
# Usage:
#   scripts/obs-liveness-watchdog.sh            # one pass: measure -> decide -> alert
#   scripts/obs-liveness-watchdog.sh --dry-run  # measure + decide + LOG only; never alert
#   scripts/obs-liveness-watchdog.sh --help

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help|-h)
    sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "obs-liveness-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# ── config (all env-overridable) ─────────────────────────────────────────────
# issue 1584: the box addresses are their fleet facts (scripts/lib/obs-fleet.sh), never a literal. An
# explicit STRIH_HOST / STREAM_HOST wins; a fleet list without the row is named by the lookup and leaves
# the address empty, and measure_boxes SKIPs that box by name (the other boxes are still watched).
STRIH_HOST="${STRIH_HOST:-}"
[ -n "$STRIH_HOST" ] || STRIH_HOST="$(obs_fleet_host_required strih-snv obs-liveness-watchdog.sh STRIH_HOST)" || STRIH_HOST=""
STREAM_HOST="${STREAM_HOST:-}"
[ -n "$STREAM_HOST" ] || STREAM_HOST="$(obs_fleet_host_required stream-snv obs-liveness-watchdog.sh STREAM_HOST)" || STREAM_HOST=""
# Topology v2 (#459, EPIC #466, was 60 pre-#459 -- final mixed 60+30 topology, #11): strih is now
# cut-to-stream only at 30fps; the 60fps low-latency IMAG role moved to the new imag-nb box
# (#458/#463). stream is unaffected, still 30fps.
STRIH_TARGET_FPS="${STRIH_TARGET_FPS:-30}"
STREAM_TARGET_FPS="${STREAM_TARGET_FPS:-30}"
# #1296: resolume (RESOLUME-SNV, a genlock cg-obs box) renders at 60fps when live. It is polled for
# render liveness ONLY while obs_fleet_is_home resolume holds (a traveling box away must never be
# probed -> never a false wedge verdict); see measure_boxes below.
RESOLUME_TARGET_FPS="${RESOLUME_TARGET_FPS:-60}"
WINDOW_S="${OBS_WATCHDOG_WINDOW_S:-4}"
CONFIRM_THRESHOLD="${OBS_WATCHDOG_CONFIRM_THRESHOLD:-2}"
ALERT_THROTTLE_PASSES="${OBS_WATCHDOG_ALERT_THROTTLE_PASSES:-10}"

PROBE_PY="${OBS_LIVENESS_PROBE:-$HERE/obs-liveness-probe.py}"
NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${OBS_WATCHDOG_REPO:-zbynekdrlik/camera-box}"

STATE_DIR="${OBS_WATCHDOG_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${OBS_WATCHDOG_STATE_FILE:-$STATE_DIR/camera-box-obs-watchdog.state}"

log() { printf '%s [obs-liveness-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# ── measure (delegates to the python probe + the obs-watchdog-gate binary) ──
# measure_boxes -> sets $VERDICT_LINES to one "<VERDICT> <box>: <reasons>" line per box (the
# obs-watchdog-gate stdout, one line per box regardless of exit code — see its own doc comment).
# #1296: the box SET is DERIVED from the ONE declared fleet list (scripts/lib/obs-fleet.sh) —
# obs_fleet_boxes obs-liveness = strih-snv, stream, resolume (issue 1317: strih-snv is the production
# strih since M4). strih-snv/stream keep their own
# STRIH_HOST/STREAM_HOST (+ per-box target fps) exactly as before; resolume (a genlock cg-obs box)
# is added ONLY while obs_fleet_is_home resolume holds, so a traveling box that is away is never
# polled and never produces a false wedge verdict (the #391 "no probe output = nothing to decide"
# short-circuit only covers a box the probe TRIED and couldn't reach).
measure_boxes() {
  local -a box_args=() vs_lines=()
  local pair name host fps vs_line
  for pair in $(obs_fleet_boxes obs-liveness); do
    name="${pair%%|*}"
    host="${pair##*|}"
    case "$name" in
      # issue 1317 (M4): the production strih is the Linux strih-snv (the Windows `strih` row is
      # retired from the fleet list). It keeps the strih knobs: STRIH_HOST (default = its .202
      # address) + the 30 fps cut-to-stream target. GetStats over OBS-WS is platform-neutral.
      strih-snv) host="$STRIH_HOST"; fps="$STRIH_TARGET_FPS" ;;
      stream-snv) host="$STREAM_HOST"; fps="$STREAM_TARGET_FPS" ;;
      resolume-snv)
        # away -> do not poll a traveling box; rc 2 = another machine answers there (issue 1357)
        local poll_rc=0
        obs_fleet_poll_now resolume-snv 2>/dev/null || poll_rc=$?
        if [ "$poll_rc" = 2 ]; then
          log "resolume-snv: UNKNOWN -- identity check failed ($OBS_FLEET_IDENTITY_REASON), not polled (issue 1357)"
          continue
        fi
        [ "$poll_rc" = 0 ] || continue
        fps="$RESOLUME_TARGET_FPS"
        # RESIDUAL (#1296 review): unlike network-reach (whose promotion AND page condition are BOTH
        # keyed on .201 liveness, so they cannot contradict), THIS is a PAGING watchdog whose
        # promotion signal (is_home = OBS-WS :4455 answers) DIFFERS from its page condition (render
        # wedged). resolume.lan currently resolves to the SAME IP `bridge` lists in
        # targets.md (event-LAN DHCP collision) — so if a render-wedged, password-authenticating OBS
        # answered :4455 at .201 while resolume is off, this could page "resolume WEDGED" for a box
        # that is not resolume. NARROW (needs .201 to be an authenticating OBS-WS that is
        # render-wedged) and GUARDED operationally: this watchdog ships DISABLED, and the supervisor
        # CONFIRMS resolume's identity (getent hosts resolume.lan + its OBS profile / its own :8899
        # bundle-state name, rig-state-inspection.md §2 — never "the shared OBS-WS password worked")
        # BEFORE enabling it (targets.md RESOLUME-SNV checklist, .claude/skills/ops). A future
        # identity-confirm-before-poll (read resolume's own :8899 bundle-state profile name) would
        # close it in code; until then it is a documented, supervisor-gated residual.
        # CLOSED IN CODE (issue 1357): obs_fleet_poll_now reads the computer name that answers at
        # resolume.lan and returns 2 unless it is the row's OBS_FLEET_IDENTITY name.
        ;;
      *) fps="${OBS_LIVENESS_DEFAULT_FPS:-30}" ;;
    esac
    if [ -z "$host" ]; then
      log "$name: SKIP -- no address (issue 1584: the fleet list / override gives none, named above), not polled"
      continue
    fi
    if obs_switched_off "$host"; then
      vs_line="$(vswitcher_verdict_line "$name" "$host" "$(read_state_field "${name}_vswitcher" 0)")"
      case "$vs_line" in
        off) write_state_field "${name}_vswitcher" 0 ;;
        ?*) write_state_field "${name}_vswitcher" 1; vs_lines+=("$vs_line") ;;
      esac
      [[ "$vs_line" == *:* ]] || log "$name: its OBS is switched off and vswitcher does not cut (issue 1656) -- not polled"
      continue
    fi
    box_args+=(--box "${name}=${host}:${fps}")
  done
  # issue 1584: no box with an address (every row missing / empty, or none home) = nothing measured; the
  # probe is never run with an empty --box list (its argparse refusal read as a probe failure)
  POLLED_BOXES=$(( ${#box_args[@]} / 2 + ${#vs_lines[@]} ))
  VERDICT_LINES=""
  if [ "${#box_args[@]}" -gt 0 ]; then
    VERDICT_LINES="$(python3 "$PROBE_PY" "${box_args[@]}" \
      --window-s "$WINDOW_S")" || true
  fi
  if [ "${#vs_lines[@]}" -gt 0 ]; then
    VERDICT_LINES="${VERDICT_LINES:+$VERDICT_LINES$'\n'}$(printf '%s\n' "${vs_lines[@]}")"
  fi
}

# vswitcher_verdict_line NAME HOST WAS_ON -> the verdict of the vswitcher that cuts in the place of a switched-off
# OBS (issue 1656), in the shape of the probe's lines. "off" = it says itself that it is off. Nothing = no answer
# and WAS_ON is not 1: OBS may be off with nobody cutting. After it was seen on, no answer is a fault.
vswitcher_verdict_line() {
  local doc
  doc="$(curl -fsS --max-time 5 "http://${2}:${VSWITCHER_PORT:-8780}/api/status" 2>/dev/null)" || doc=""
  python3 -c 'import json, sys
name, was_on, doc = sys.argv[1:]
try:
    d = json.loads(doc)
    state, health, why = d["state"], d["health"], "; ".join(d.get("problems") or [])
except (ValueError, KeyError, TypeError, AttributeError):
    if was_on == "1":
        print("VSWITCHER-UNREACHABLE %s: no status on its page" % name)
    sys.exit()
if state != "on":
    print("off")
elif health == "bad":
    print("VSWITCHER-BAD %s: %s" % (name, " ".join(why.split()) or "no reason given"))
else:
    print("HEALTHY %s: vswitcher %s %s" % (name, health, " ".join(why.split())))' "$1" "$3" "$doc"
}

# parse_verdict_line <line> -> echoes "box|label|reasons"
parse_verdict_line() {
  local line="$1" label rest box reasons
  label="${line%% *}"
  rest="${line#* }"
  box="${rest%%:*}"
  reasons="${rest#*: }"
  printf '%s|%s|%s\n' "$box" "$label" "$reasons"
}

# ── read / write per-box persisted state ──────────────────────────────────────
# State file format (key=value, one per line), per box <b>:
#   <b>_confirm=<n>       — consecutive-wedge confirmation counter
#   <b>_alert_sig=<str>   — fingerprint of the last-alerted condition (throttle dedup)
#   <b>_alert_passes=<n>  — passes elapsed since the last alert for the same sig
# read_state_field and write_state_field live in scripts/lib/watchdog-common.sh.

# ── the recovery plan embedded in every alert (agent-driven — see header) ────
# recovery_plan_for BOX LABEL -> the recovery guidance text embedded in the alert. #89: a
# GPU-DEVICE-REMOVED verdict gets DEDICATED, CORRECT guidance — an OBS-only restart
# (launch-obs-genlock.sh --force) typically does NOT clear a DXGI device-removed GPU (a full
# PC reboot is required, see probe::obs_log_audit::ObsLogAudit::diagnosis /
# .claude/skills/obs-ops "GPU wedge on stream box"). Suggesting the generic OBS-restart command
# for THIS cause is actively misleading (wastes an agent's time on a fix that won't work), so it
# is REPLACED for this one verdict; every other verdict keeps the original #391 command.
recovery_plan_for() {
  local box="$1" label="$2"
  if [[ "$label" == VSWITCHER-* ]]; then
    printf 'ssh newlevel@%s "strih-cutter status"   # vswitcher cuts there (issue 1656); "strih-cutter obs" gives the picture back to OBS' "$(obs_fleet_host "$box" 2>/dev/null || printf '%s' "$box")"
    return 0
  fi
  # issue 1317: the recovery is CLASS-resolved from the fleet list, BEFORE any verdict-specific
  # text (the #89 DXGI / PC-reboot guidance below is Windows-only). A linux-genlock box (strih-snv,
  # the production strih since M4) runs OBS as a supervised systemd --user unit (`<role>-obs.service`,
  # e.g. strih-obs.service) reached over plain ssh -- the Windows launch program + win-* MCP Shell
  # below do not apply to it (launch-obs-genlock.sh refuses a Linux box name). The list-units check
  # comes first because `systemctl --user restart '<pattern>'` exits 0 when NOTHING matches.
  if [ "$(obs_fleet_class "$box" 2>/dev/null || true)" = "linux-genlock" ]; then
    printf "ssh newlevel@%s \"systemctl --user list-units --all --no-legend --plain '*-obs.service' | grep -q . && systemctl --user restart '*-obs.service'\"   # Linux genlock box (%s verdict): restarts its supervised OBS unit (strih-obs.service on strih-snv); a non-zero exit = no OBS unit loaded; verify :4455 + renderAdvanced after" "$(obs_fleet_host "$box" 2>/dev/null || printf '%s' "$box")" "$label"
    return
  fi
  if [ "$label" = "GPU-DEVICE-REMOVED" ]; then
    printf '#89: GPU device removed (DXGI TDR/driver-internal-error) on %s — an OBS-only restart typically does NOT clear this; a full PC reboot of the box is required (agent/human-driven, see .claude/skills/obs-ops "GPU wedge on stream box")' "$box"
    return
  fi
  printf 'bash scripts/launch-obs-genlock.sh --box %s --force   # paste the printed PowerShell program into the win-%s MCP Shell' "$box" "$box"
}

# ── main pass ────────────────────────────────────────────────────────────────
main() {
  log "pass start (dry_run=$DRY_RUN, threshold=$CONFIRM_THRESHOLD, window=${WINDOW_S}s)"

  measure_boxes
  if [ "${POLLED_BOXES:-0}" -eq 0 ]; then
    log "no box with an address to poll this pass (issue 1584: the fleet list / overrides name none, see above) — nothing to decide"
    return 0
  fi
  if [ -z "${VERDICT_LINES:-}" ]; then
    log "ERROR: no verdict lines from obs-liveness-probe.py (probe/binary failure) — nothing to decide this pass"
    return 0
  fi

  local line
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    local parsed box label reasons
    parsed="$(parse_verdict_line "$line")"
    box="${parsed%%|*}"
    parsed="${parsed#*|}"
    label="${parsed%%|*}"
    reasons="${parsed#*|}"

    local wedged=0
    [ "$label" != "HEALTHY" ] && wedged=1
    log "$box: verdict=$label reasons='$reasons'"

    local prev_confirm
    prev_confirm="$(read_state_field "${box}_confirm" 0)"
    local decision confirm act
    decision="$(obs_watchdog_confirm "$prev_confirm" "$wedged" "$CONFIRM_THRESHOLD")"
    confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
    act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
    write_state_field "${box}_confirm" "${confirm:-0}"
    log "$box: confirm=$prev_confirm -> $confirm act=$act"

    [ "${act:-0}" = "1" ] || continue

    local current_sig="${box}:${label}"
    local prior_sig prior_passes throttle_out alert_now new_sig new_passes
    prior_sig="$(read_state_field "${box}_alert_sig" "")"
    prior_passes="$(read_state_field "${box}_alert_passes" 0)"
    throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
    alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
    new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
    new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
    write_state_field "${box}_alert_sig" "$new_sig"
    write_state_field "${box}_alert_passes" "$new_passes"

    if [ "$DRY_RUN" -eq 1 ]; then
      log "[dry-run] WOULD alert: $box CONFIRMED $label (alert_now=$alert_now) — recovery: $(recovery_plan_for "$box" "$label")"
      continue
    fi

    if [ "${alert_now:-0}" = "1" ]; then
      local msg what="OBS zamrznuté" who="OBS"
      [[ "$label" != VSWITCHER-* ]] || { what="Vswitcher má poruchu"; who="Vswitcher"; }
      msg="🚨 $what ($REPO_SLUG): $who na **$box** je **$label**. Dôvod: ${reasons:-none}. Potvrdené počas ${CONFIRM_THRESHOLD} po sebe idúcich kontrol (nie je to jednorazový výkyv). Rieši Claude automaticky (plán obnovy: \`$(recovery_plan_for "$box" "$label")\`), ty nemusíš nič robiť."
      log "ALERT: firing Discord notification for $box ($label)"
      python3 "$NOTIFY" notify --body "$msg" --dedup-key "$(watchdog_notify_key "obs-liveness-$box-$label" "$(date +%s)")" >/dev/null 2>&1 \
        || log "ALERT: airuleset.py notify failed (non-fatal)"
    else
      log "ALERT: suppressed by throttle for $box (passes=${prior_passes}/${ALERT_THROTTLE_PASSES} — same condition persists)"
    fi
  done <<EOF
$VERDICT_LINES
EOF

  log "pass end"
}

# Run the pass only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
