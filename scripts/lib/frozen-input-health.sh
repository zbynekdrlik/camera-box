#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines pure functions only, no top-level statements) --
# matches the sibling scripts/lib/*.sh convention (network-reach-health.sh, obs-watchdog-decision.sh,
# optical-chain-health.sh) of deliberately NOT setting `set -euo pipefail` here: sourcing this file
# executes it in the CALLER's shell, so strict mode here would leak into whichever caller sources it.
# The caller sets its own strict mode.
#
# scripts/lib/frozen-input-health.sh -- issue 1052: is an OBS input frozen, from two reads of its
# `genlock-fifo audit '<src>': received=N` counter. The release test's frozen-camera gate uses it
# (scripts/lib/frozen-cam-received.sh); the dev1 watchdog it was written for went to dcontroller (issue 1642).
#
# Source-only: a pure function, no side effects at source time.

# frozen_input_classify <prev_received> <curr_received> <expected_live 0|1> <sender_reachable 0|1>
#   -> stdout: FROZEN | ADVANCING | UNKNOWN | SKIP
#   Decides a single watched source from two consecutive per-pass `received=` samples.
#     SKIP      -- out of scope this pass: the input is not expected live (an idle/paused input may
#                  legitimately stop), OR the sender box is not reachable (issue-1001 already owns the
#                  page -- never double-page a downstream symptom). Checked FIRST, before any counter
#                  comparison. ANY value other than "1" for either flag is treated as out-of-scope.
#     UNKNOWN   -- nothing to decide: no prior sample (first pass), an unreadable current sample (the
#                  audit line was absent / the log read failed), or curr < prev (the cumulative
#                  counter reset because OBS restarted). Reseed; NEVER page on a missing/reset reading.
#     ADVANCING -- curr > prev: the input received new frames this window -> healthy.
#     FROZEN    -- curr == prev (both numeric): the received counter did not move across the pass
#                  while the input is expected live and the box is reachable -> frozen on last frame.
frozen_input_classify() {
  local prev="${1:-}" curr="${2:-}" expected_live="${3:-0}" sender_reachable="${4:-0}"

  # Out-of-scope gates first (independent of the counter values).
  if [ "$expected_live" != "1" ] || [ "$sender_reachable" != "1" ]; then
    printf 'SKIP\n'
    return 0
  fi

  # Need a numeric prior AND current sample to compare; anything else -> seed/UNKNOWN, never page.
  case "$prev" in '' | *[!0-9]*) printf 'UNKNOWN\n'; return 0 ;; esac
  case "$curr" in '' | *[!0-9]*) printf 'UNKNOWN\n'; return 0 ;; esac

  # Cumulative counter reset (OBS restarted) -> reseed, never a false FROZEN.
  if [ "$curr" -lt "$prev" ]; then
    printf 'UNKNOWN\n'
  elif [ "$curr" -gt "$prev" ]; then
    printf 'ADVANCING\n'
  else
    printf 'FROZEN\n'
  fi
}
