#!/usr/bin/env bash
# airuleset:script-ok source-only lib (the JPEG XS program-resend fact validator + the pure hold derivation of
# the strih box-fact loader, no top-level statements but constants) -- sourced in the CALLER's shell, so it
# sets no strict mode. Its own file because scripts/lib/strih-box-facts.sh, which sources it, is at its
# 1000-line budget (issue 1553). scripts/avsync-dev2-install.sh ships it to dev2 with the loader.

# issue 1553 (owner rule 30.11.2026: lost data on a link with an approved reserve is re-requested and resent;
# ROZHODNUTE 7522032124, 8.12.2026: the reserve uses the A/V-alignment slack, never a token 33 ms): the
# strih -> stream program link's resend reserve R lives INSIDE the stream box's program pin, a delay that
# exists anyway to line the picture up with the sound, so it adds no latency:
#   R = STRIH_JXS_PROGRAM_PIN_MS - one frame (33.333 ms at the program's 30 fps) - decode + margin (60 ms),
#   rounded to the ms, at least 0, at most 1000 (obs clamps resend_hold_ms and jxs_hold_ms at 1000:
#   cb_jxs_out_resend_hold_ms / cb_jxs_hold_ms). stream-snv's pin 893 gives 800; stream-pp's 100 gives 7.
# The SAME R goes to the strih's jxs-output.json resend_hold_ms (the sender's datagram history) and to the
# stream's `JXS PGM src` jxs_hold_ms (how long the receiver waits for the resends); resend_cap = 64, vstack#38's
# default. STRIH_JXS_PROGRAM_RESEND = on | off is the ONE fact: off writes R = 0 on both ends (resend off).
STRIH_JXS_RESEND_FRAME_US=33333
STRIH_JXS_RESEND_MARGIN_MS=60
STRIH_JXS_RESEND_HOLD_MAX_MS=1000
# shellcheck disable=SC2034  # read by strih-jxs-provision.sh (step 6 + the verify row)
STRIH_JXS_RESEND_CAP=64

# strih_box_jxs_resend_facts_ok VALUE PREFIX -> 0 iff STRIH_JXS_PROGRAM_RESEND is on or off; one
# `PREFIX...` stderr line otherwise.
strih_box_jxs_resend_facts_ok() {
  case "${1-}" in
    on|off) return 0 ;;
  esac
  echo "${2-}STRIH_JXS_PROGRAM_RESEND '${1-}' must be on or off (the program link's resend reserve, issue 1553)" >&2
  return 1
}

# strih_jxs_resend_hold_from_pin PIN_MS -> R in whole ms (above); rc 1 and no output when PIN_MS is not a
# whole number of at most 6 digits without a leading zero (digit sets spelled out: no locale digit).
strih_jxs_resend_hold_from_pin() {
  local LC_ALL=C pin="${1-}" us
  [[ "$pin" =~ ^(0|[123456789][0123456789]{0,5})$ ]] || return 1
  us=$(( pin * 1000 - STRIH_JXS_RESEND_FRAME_US - STRIH_JXS_RESEND_MARGIN_MS * 1000 ))
  if [ "$us" -le 0 ]; then
    printf '0\n'
  elif [ $(( (us + 500) / 1000 )) -ge "$STRIH_JXS_RESEND_HOLD_MAX_MS" ]; then
    printf '%s\n' "$STRIH_JXS_RESEND_HOLD_MAX_MS"
  else
    printf '%s\n' $(( (us + 500) / 1000 ))
  fi
}
