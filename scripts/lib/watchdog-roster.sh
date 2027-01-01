#!/usr/bin/env bash
# scripts/lib/watchdog-roster.sh -- issue 1319: the ONE source of truth for the dev1 `--user`
# production-critical alert-watchdog TIMERS the development-handover check
# (scripts/rig-dev-handover-check.sh item 16) verifies are enabled + active + fired recently.
#
# WHY a roster lib: the owner's 15.9. complaint was that av-step + avsync-lineup timers had NEVER
# been installed on dev1 and NOTHING reported it. The handover check reads this file.
#
# Format: each WATCHDOG_TIMERS entry is "<timer-unit>:<scope>" where scope is:
#   core -- always required
#   imag -- imag-nb scoped; ignorable once imag is retired (issue 1316). Marked here so the check
#           can drop it via RDH_IMAG_RETIRED / classify_watchdogs(imag_retired=True) without a code
#           change. imag-nb currently returns next year, so it is LIVE (counted) today.
# This file is SOURCED (no `set -euo pipefail`, no execution) -- it only declares the array.

# shellcheck disable=SC2034  # consumed by the sourcing orchestrator, not this file
WATCHDOG_TIMERS=(
  imag-obs-alert-watchdog.timer:imag            # issue 882  -- imag OBS down / drift (imag-scoped)
)
