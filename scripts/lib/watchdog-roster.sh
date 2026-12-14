#!/usr/bin/env bash
# scripts/lib/watchdog-roster.sh -- issue 1319: the ONE source of truth for the dev1 `--user`
# production-critical alert-watchdog TIMERS the development-handover check
# (scripts/rig-dev-handover-check.sh item 16) verifies are enabled + active + fired recently.
#
# WHY a roster lib: the owner's 15.9. complaint was that av-step + avsync-lineup timers had NEVER
# been installed on dev1 and NOTHING reported it. The `_PRODUCTION_CRITICAL_TIME_BUCKETED` set in
# tests/python/test_notify_dedup_key_sweep_1206.py is a TEST artefact (it asserts a notify-dedup
# property), NOT a runtime roster -- so this file is the runtime source of truth the check reads.
# Keep the two lists conceptually aligned, but this one is authoritative for the handover check.
#
# Format: each WATCHDOG_TIMERS entry is "<timer-unit>:<scope>" where scope is:
#   core -- always required
#   imag -- imag-nb scoped; ignorable once imag is retired (issue 1316). Marked here so the check
#           can drop it via RDH_IMAG_RETIRED / classify_watchdogs(imag_retired=True) without a code
#           change. imag-nb currently returns next year, so it is LIVE (counted) today.
# This file is SOURCED (no `set -euo pipefail`, no execution) -- it only declares the arrays and the
# read-only `watchdog_arm_line` probe (issue 1553, below).

# shellcheck disable=SC2034  # consumed by the sourcing orchestrator, not this file
WATCHDOG_TIMERS=(
  dantesync-clock-alert-watchdog.timer:core     # issue 1307 -- dante-clock loss / DNS / GM-move
  network-reach-alert-watchdog.timer:core       # issue 1001 -- strih/stream unreachable
  bundle-state-alert-watchdog.timer:core        # issue 732  -- :8899 bundle-state server down
  obs-liveness-watchdog.timer:core              # issue 391  -- broadcast-OBS render wedge
  audio-lag-alert-watchdog.timer:core           # issue 1226 -- OBS audio-timeline lag / band drift
  measurement-audio-alert-watchdog.timer:core   # issue 1310 -- mbc measurement-audio digital silence
  genlock-lock-alert-watchdog.timer:core        # issue 1299 -- fleet genlock LOCK facet
  render-freeze-alert-watchdog.timer:core       # issue 1320 -- PROGRAM render freeze / relock storm
  audio-mixer-alert-watchdog.timer:core         # issue 1381 -- audio mixer off real time / VBAN pacer loss
  obs-handles-alert-watchdog.timer:core         # issue 1406 -- OBS process handle leak (growth / ceiling)
  stream-output-stuck-alert-watchdog.timer:core # issue 1460 -- stream output stuck during a production
  obs-loss-alert-watchdog.timer:core            # issue 1553 -- JPEG XS / Dante / genlock loss, both venues
  capture-loss-alert-watchdog.timer:core        # issue 1592 -- camera frames lost at a cambox input, per 10 min
  av-step-alert-watchdog.timer:core             # issue 1319 -- absolute A/V-offset STEP + BAND arm
  avsync-lineup-alert-watchdog.timer:core       # issue 1319 -- A/V line-up
  avsync-heartbeat-alert-watchdog.timer:core    # issue 812  -- A/V-sync heartbeat stale
  frozen-input-alert-watchdog.timer:core        # issue 1052 -- frozen NDI input
  frozen-strih-input-alert-watchdog.timer:core  # issue 1052 -- frozen strih input
  optical-chain-alert-watchdog.timer:core       # issue 860  -- cam2 optical-injection dead
  splitter-port-alert-watchdog.timer:core       # issue 739  -- HDMI splitter-port no-signal
  grabber-stuck-alert-watchdog.timer:core       # issue 1128 -- fast-capture grabber STUCK
  imag-obs-alert-watchdog.timer:imag            # issue 882  -- imag OBS down / drift (imag-scoped)
)

# issue 1553 (owner 8.12.2026: a feature counts as working only with a live counter showing it ON and a gate
# that FAILs when it is off): the paging ARMS a roster watchdog ships DISABLED behind a unit drop-in. The timer
# above can run every 5 min while the arm only LOGS, so item 16 also reads each arm. Entry:
# "<service-unit>:<KEY>=<VALUE>", the exact Environment= token the drop-in sets (the unit's README names it).
# shellcheck disable=SC2034  # consumed by the sourcing orchestrator, not this file
WATCHDOG_REQUIRED_ARMS=(
  audio-mixer-alert-watchdog.service:AUDIO_MIXER_PROGRAM_RX_PAGE=1 # issue 1460 / 1495 -- program-audio RX loss page
)

# watchdog_arm_line <service-unit>:<KEY>=<VALUE> -> ONE raw line for the pure decider (read-only, dev1-local):
#   watchdog-arm <service> want=<KEY>=<VALUE> unit=<present|absent> armed=<yes|no>
# armed=yes only when the unit's Environment carries that exact token (a whole word: `KEY=10`, `XKEY=1` or
# `KEY=0` are not it). A unit systemd does not know reads unit=absent. Always returns 0.
watchdog_arm_line() {
  local entry="${1:-}" svc want load envs tok armed=no unit=present
  svc="${entry%%:*}"; want="${entry#*:}"
  load="$(systemctl --user show "$svc" -p LoadState --value 2>/dev/null || true)"
  [ "$load" = loaded ] || unit=absent
  if [ "$unit" = present ]; then
    envs="$(systemctl --user show "$svc" -p Environment --value 2>/dev/null || true)"
    for tok in $envs; do
      [ "$tok" = "$want" ] && armed=yes
    done
  fi
  printf 'watchdog-arm %s want=%s unit=%s armed=%s\n' "$svc" "$want" "$unit" "$armed"
  return 0
}
