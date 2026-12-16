#!/usr/bin/env bash
# airuleset:script-ok source-only lib (the JPEG XS link fact validators -- the program/camera resend switches and,
# issue 1553, the program sender's scheduling -- + the pure hold derivation of the strih box-fact loader, no
# top-level statements but constants) -- sourced in the CALLER's shell, so it
# sets no strict mode. Its own file because scripts/lib/strih-box-facts.sh, which sources it, is at its
# 1000-line budget (issue 1553). scripts/avsync-dev2-install.sh ships it to dev2 with the loader.

# issue 1553 (owner rule 30.11.2026: lost data on a link with an approved reserve is re-requested and resent;
# ROZHODNUTE 7522032124, 8.12.2026: the reserve uses the A/V-alignment slack, never a token 33 ms): the
# strih -> stream program link's resend reserve R lives INSIDE the stream box's program pin, a delay that
# exists anyway to line the picture up with the sound, so it adds no latency:
#   R = STRIH_JXS_PROGRAM_PIN_MS - one frame (33.333 ms at the program's 30 fps) - decode + margin (60 ms),
#   rounded to the ms, at least 0, at most 1000 (obs clamps resend_hold_ms and jxs_hold_ms at 1000:
#   cb_jxs_out_resend_hold_ms / cb_jxs_hold_ms). stream-snv's pin 893 gives 800; stream-pp's 163 gives 70.
# The SAME R goes to the strih's jxs-output.json resend_hold_ms (the sender's datagram history) and to the
# stream's `JXS PGM src` jxs_hold_ms (how long the receiver waits for the resends); resend_cap =
# STRIH_JXS_PROGRAM_RESEND_CAP. STRIH_JXS_PROGRAM_RESEND = on | off on the STREAM box (the receiver) is the ONE switch: off writes
# R = 0 on both ends (resend off). The strih carries `none` and reads its venue stream box's switch the way it
# reads that box's pin (strih_jxs_program_target resend), so the two ends can never disagree.
STRIH_JXS_RESEND_FRAME_US=33333
STRIH_JXS_RESEND_MARGIN_MS=60
STRIH_JXS_RESEND_HOLD_MAX_MS=1000
# shellcheck disable=SC2034  # read by strih-jxs-provision.sh (step 6 + the verify row)
STRIH_JXS_RESEND_CAP=64
# issue 1553, stream-pp 16.12.2026 18:08-19:20: 679 of 743 damaged pictures were in 5 s windows where one frame
# missed more than 64 datagrams (vstack's default cap, the camera link's). A 4 bpp 1080p frame has about 770, so the
# program link's sender may resend 512 of a frame; vstack's 10 % per second budget still bounds it.
# shellcheck disable=SC2034  # read by strih-jxs-provision.sh (step 6 + the verify row)
STRIH_JXS_PROGRAM_RESEND_CAP=512
# The smallest program reserve a resend that is ON may run with: one program frame (33.333 ms, rounded up). With R = 7
# the stream-pp resend read "on" and 1567 of the 1564 slices it asked for came too late (owner 16.12.2026: the
# smallest reserve that safely works, 70 ms there; 800 at SNV is only mbc's latency).
STRIH_JXS_PROGRAM_RESEND_HOLD_MIN_MS=34

# issue 1553 (vstack#64, vstack v0.1.40: the cambox sender resends on CAMERA_BOX_JXS_RESEND_HOLD_MS): the camera ->
# strih link's resend reserve, DERIVED from the strih's camera pin by the same rule. The program input runs the
# genlock grid OFF, so its stamp-to-present budget is its pin. The camera inputs run the per-second grid
# (genlock_grid on), whose floor is GENLOCK_N2_AGE_BASE_NS (50 ms, the vendored libobs define, pinned by pytest)
# + the pin, before the grid rounds it up to a whole frame. So the camera reserve =
# strih_jxs_resend_hold_from_pin (age base + STRIH_JXS_CAMERA_PIN_MS): strih-snv's 70 gives 27 ms
# (120 - 33.333 - 60); the old 36 gave 0, so the owner's one more frame (2.12.2026) is this reserve.
# STRIH_JXS_CAMERA_RESEND = on | off on a strih that declares STRIH_JXS_CAMERAS (the receiver, the program link's
# rule), `none` otherwise. Off = 0 on both ends (resend off). The SAME value goes to the strih's `JXS camN src`
# jxs_hold_ms and to each of its camboxes' CAMERA_BOX_JXS_RESEND_HOLD_MS (+ CAMERA_BOX_JXS_RESEND_CAP), which
# scripts/lib/cambox-jxs-target.sh reads from the camera's venue strih fact file: the two ends never disagree.
STRIH_JXS_CAMERA_AGE_BASE_MS=50

# strih_box_jxs_camera_resend_facts_ok VALUE JXS_CAMERAS PREFIX -> 0 iff STRIH_JXS_CAMERA_RESEND is on or off
# while STRIH_JXS_CAMERAS declares cameras, none while it is none; one `PREFIX...` stderr line otherwise.
strih_box_jxs_camera_resend_facts_ok() {
  case "${2-}:${1-}" in
    none:none) return 0 ;;
    none:*) echo "${3-}STRIH_JXS_CAMERA_RESEND '${1-}' must be none while STRIH_JXS_CAMERAS is none (no camera link to resend on, issue 1553)" >&2; return 1 ;;
    *:on | *:off) return 0 ;;
  esac
  echo "${3-}STRIH_JXS_CAMERA_RESEND '${1-}' must be on or off while STRIH_JXS_CAMERAS declares cameras (the camera link's resend reserve: one switch, on the strih, issue 1553)" >&2
  return 1
}

# strih_jxs_camera_resend_hold_of JXS_CAMERAS PIN RESEND -> the camera link's resend reserve in whole ms (above):
# `none` when JXS_CAMERAS is none (no camera link), 0 when RESEND is off, else derived from PIN. rc 1 and no
# output for another RESEND or a PIN that is not a whole number of at most 6 digits (digit sets spelled out).
strih_jxs_camera_resend_hold_of() {
  local LC_ALL=C jc="${1-}" pin="${2-}" sw="${3-}"
  if [ "$jc" = none ]; then
    printf 'none\n'
    return 0
  fi
  case "$sw" in
    off) printf '0\n'; return 0 ;;
    on) ;;
    *) echo "strih-jxs: STRIH_JXS_CAMERA_RESEND '${sw}' is not on or off -- no camera resend reserve (issue 1553)" >&2; return 1 ;;
  esac
  [[ "$pin" =~ ^(0|[123456789][0123456789]{0,5})$ ]] \
    || { echo "strih-jxs: the camera pin '${pin}' derives no resend reserve (issue 1553)" >&2; return 1; }
  strih_jxs_resend_hold_from_pin "$(( pin + STRIH_JXS_CAMERA_AGE_BASE_MS ))"
}

# strih_box_jxs_resend_facts_ok VALUE ROLE PREFIX -> 0 iff STRIH_JXS_PROGRAM_RESEND is on or off on a stream
# box, none on any other role (the strih follows its venue stream box's switch); one `PREFIX...` stderr line
# otherwise.
strih_box_jxs_resend_facts_ok() {
  local want="none"
  [ "${2-}" = stream ] && want="on or off"
  case "${2-}:${1-}" in
    stream:on|stream:off) return 0 ;;
    stream:*) ;;
    *:none) return 0 ;;
  esac
  echo "${3-}STRIH_JXS_PROGRAM_RESEND '${1-}' must be ${want} on the ${2:-unknown} role (the program link's resend reserve: one switch, on the stream box, issue 1553)" >&2
  return 1
}

# strih_box_jxs_link_facts_ok ROLE JXS_CAMERAS PROGRAM_RESEND CAMERA_RESEND SEND_NICE SEND_SLICE CAMERA_SENDER_BIND
# PREFIX -> 0 iff every JPEG XS link fact this lib validates fits (the loader's one call; every refused fact is named).
strih_box_jxs_link_facts_ok() {
  local bad=0
  strih_box_jxs_resend_facts_ok "${3-}" "${1-}" "${8-}" || bad=1
  strih_box_jxs_camera_resend_facts_ok "${4-}" "${2-}" "${8-}" || bad=1
  strih_box_jxs_send_facts_ok "${5-}" "${6-}" "${1-}" "${8-}" || bad=1
  # issue 1561 (supervisor decision 10.12.2026): the strih camera inputs' sender binding switch, on | off on
  # every box (a stream box has no camera input, so its value changes nothing; every box ships off)
  case "${7-}" in
    on | off) ;;
    *) echo "${8-}STRIH_JXS_CAMERA_SENDER_BIND '${7-}' must be on or off (the strih camera inputs' sender binding, issue 1561)" >&2; bad=1 ;;
  esac
  return "$bad"
}

# strih_box_jxs_send_facts_ok NICE SLICE ROLE PREFIX -> 0 iff the program sender's scheduling facts fit the role
# (issue 1553, vstack#45 / obs#124; scripts/lib/strih-jxs-send-sched.sh): on the strih role (it sends the JPEG XS
# program) STRIH_JXS_SEND_NICE is a whole number -20..19 (jxs-send's nice, 0 = unchanged; obs clamps send_nice
# there) and STRIH_JXS_SEND_SLICE_100US 0..255 (jxs-send's EEVDF slice in 0.1 ms, 0 = the kernel's own); on any
# other role both are none. Digit sets spelled out (a bracket range follows the locale). One `PREFIX...` stderr
# line per refused fact.
strih_box_jxs_send_facts_ok() {
  local LC_ALL=C nice="${1-}" sl="${2-}" role="${3-}" p="${4-}" bad=0
  if [ "$role" != strih ]; then
    [ "$nice" = none ] || { echo "${p}STRIH_JXS_SEND_NICE '${nice}' must be none on the ${role:-unknown} role (only the strih sends the JPEG XS program, issue 1553)" >&2; bad=1; }
    [ "$sl" = none ] || { echo "${p}STRIH_JXS_SEND_SLICE_100US '${sl}' must be none on the ${role:-unknown} role (only the strih sends the JPEG XS program, issue 1553)" >&2; bad=1; }
    return "$bad"
  fi
  if ! [[ "$nice" =~ ^(0|-?[123456789][0123456789]?)$ ]] || [ "${nice#-}" -gt 20 ] || [ "$nice" -gt 19 ]; then
    echo "${p}STRIH_JXS_SEND_NICE '${nice}' must be the program sender's nice, a whole number -20..19 (0 = unchanged, issue 1553)" >&2; bad=1
  fi
  if ! [[ "$sl" =~ ^(0|[123456789][0123456789]{0,2})$ ]] || [ "$sl" -gt 255 ]; then
    echo "${p}STRIH_JXS_SEND_SLICE_100US '${sl}' must be the program sender's EEVDF slice in 0.1 ms, a whole number 0..255 (0 = the kernel's own, issue 1553)" >&2; bad=1
  fi
  return "$bad"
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

# strih_jxs_program_hold_of_pin PIN_MS -> R of a program link whose resend is ON; rc 1 and one stderr line when PIN_MS
# derives nothing or a reserve under STRIH_JXS_PROGRAM_RESEND_HOLD_MIN_MS (both ends and verify-strih refuse it).
strih_jxs_program_hold_of_pin() {
  local r
  r="$(strih_jxs_resend_hold_from_pin "${1-}")" \
    || { echo "strih-jxs: the program pin '${1-}' derives no resend hold (issue 1553)" >&2; return 1; }
  if [ "$r" -lt "$STRIH_JXS_PROGRAM_RESEND_HOLD_MIN_MS" ]; then
    echo "strih-jxs: the program pin ${1} leaves a ${r} ms resend reserve, under one program frame (${STRIH_JXS_PROGRAM_RESEND_HOLD_MIN_MS} ms): the resends come too late -- raise STRIH_JXS_PROGRAM_PIN_MS (and STRIH_PROGRAM_AUDIO_SYNC_MS by the same), or switch STRIH_JXS_PROGRAM_RESEND off (issue 1553)" >&2
    return 1
  fi
  printf '%s\n' "$r"
}
