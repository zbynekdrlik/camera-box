#!/usr/bin/env bash
# airuleset:script-ok source-only pure-function lib (defines functions only, no top-level
# statements) -- matches the sibling scripts/lib/*.sh convention (cg-chain-verify.sh,
# v4l2-neutral.sh, asio-starve-health.sh) of deliberately NOT setting `set -euo pipefail` here:
# sourcing this file runs it in the CALLER's shell, so strict mode here would leak into whichever
# caller sources it. The caller sets its own strict mode.
#
# scripts/lib/genlock-forced-table-audit.sh -- #1303 part 4: the REPORT-ONLY per-box-class
# certified-table AUDIO-parity classifier for the genlock deploy preflight.
#
# It is a byte-for-byte bash REPLICA of the canonical Rust table vstack:cambox/src/genlock_forced_table_audit.rs
# (the cg-chain-verify.sh shell-replica-pinned-to-Rust idiom); tests/genlock_forced_table_audit_1303.rs
# pins the two together over a fixed vector set so they can never drift. Given a box class and a
# `name<TAB>ndi_audio<TAB>yuv_range<TAB>yuv_colorspace` TSV on stdin (enumerated over OBS-WS by the
# deploy preflight, GetInputList + GetInputSettings), it prints a per-input verdict + summary so a
# program-audio box (cg OBS: sp-*/cg/music inputs) is never shipped with ndi_audio=false (the
# #1303 event-morning live defect) and a camera box is never shipped with audio bleeding into the
# mixer. It NEVER writes and NEVER exits non-zero on a mismatch -- it is print-only, never a gate.

# genlock_forced_table_is_camera NAME -> rc 0 iff NAME is a camera NDI input (a `(usb)` capture-card
# suffix, or "cam" + a digit). Mirror of is_camera_input in the Rust module.
genlock_forced_table_is_camera() {
  local n
  n="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  case "$n" in
    *'(usb)'*) return 0 ;;
  esac
  case "$n" in
    *cam*) case "$n" in *[0-9]*) return 0 ;; esac ;;
  esac
  return 1
}

# genlock_forced_table_is_program NAME -> rc 0 iff NAME is a program/music/SongPlayer input whose
# audio must be enabled. Mirror of is_program_audio_input in the Rust module (same 8 keys).
genlock_forced_table_is_program() {
  local n k
  n="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  for k in "sp-" "songplayer" "pgm" "program" "mbc" "vban" "ndiar" "cg"; do
    case "$n" in *"$k"*) return 0 ;; esac
  done
  return 1
}

# genlock_forced_table_is_program_video BOX NAME -> rc 0 iff NAME on BOX is a program VIDEO input
# (the yuv-advisory eligibility, decoupled from the audio expectation): a non-camera source that is
# program-keyed on any box, OR any non-camera input on the cg box. Mirror of is_program_video_input.
genlock_forced_table_is_program_video() {
  local box="${1:-}" name="${2:-}"
  genlock_forced_table_is_camera "$name" && return 1
  genlock_forced_table_is_program "$name" && return 0
  [ "$box" = "resolume" ] && return 0
  return 1
}

# genlock_forced_table_expected BOX NAME -> "audio" | "silent". The per-box CERTIFIED table (owner
# ruling 2026-09-15): the cg OBS (resolume) is the ONLY program-audio box -- camera inputs silent,
# program inputs (the 8 keys) audio, otherwise the cg default (audio); strih/stream/imag carry the
# mastered mix over Dante/ASIO so EVERY NDI input is silent. Mirror of expected_audio in the Rust
# module.
genlock_forced_table_expected() {
  local box="${1:-}" name="${2:-}"
  case "$box" in
    resolume)
      if genlock_forced_table_is_camera "$name"; then
        echo "silent"; return 0
      fi
      if genlock_forced_table_is_program "$name"; then
        echo "audio"; return 0
      fi
      # the cg box's default for an unrecognised input is audio (a program-audio box).
      echo "audio"
      ;;
    *)
      # strih/stream/imag: every NDI input silent (program audio arrives over Dante/ASIO).
      echo "silent"
      ;;
  esac
}

# genlock_forced_table_verdict BOX NAME NDI_AUDIO -> OK | MISMATCH-PROGRAM-SILENT |
# MISMATCH-CAMERA-AUDIBLE | MISMATCH-AUDIBLE. NDI_AUDIO is "true"/"false" (case-insensitive). When a
# silent-expected input is audible, a CAMERA input yields MISMATCH-CAMERA-AUDIBLE and any other input
# (a program/music source on a Dante-fed silent box) yields the generic MISMATCH-AUDIBLE (the
# double-audio defect). Mirror of audio_verdict in the Rust module.
genlock_forced_table_verdict() {
  local box="${1:-}" name="${2:-}" ndi_audio exp
  ndi_audio="$(printf '%s' "${3:-}" | tr '[:upper:]' '[:lower:]')"
  exp="$(genlock_forced_table_expected "$box" "$name")"
  if [ "$exp" = "audio" ] && [ "$ndi_audio" = "false" ]; then
    echo "MISMATCH-PROGRAM-SILENT"; return 0
  fi
  if [ "$exp" = "silent" ] && [ "$ndi_audio" = "true" ]; then
    if genlock_forced_table_is_camera "$name"; then
      echo "MISMATCH-CAMERA-AUDIBLE"
    else
      echo "MISMATCH-AUDIBLE"
    fi
    return 0
  fi
  echo "OK"
}

# genlock_forced_table_audit BOX  (stdin: name<TAB>ndi_audio<TAB>yuv_range<TAB>yuv_colorspace lines)
#   Prints a per-input verdict line + a summary. REPORT-ONLY: never writes, ALWAYS returns 0 even on
#   a mismatch (the deploy preflight must never block the swap). A program input with a forced
#   yuv_range=partial gets a report-only NOTE (colour-shift risk on a full-range sender).
genlock_forced_table_audit() {
  local box="${1:-}" name ndi_audio yuv_range exp verdict mism=0 total=0
  echo "# genlock forced-table AUDIO audit (report-only, #1303 part 4) -- box=${box}"
  # 4th read field (yuv_colorspace) is caught by `_` and intentionally not classified.
  while IFS=$'\t' read -r name ndi_audio yuv_range _; do
    [ -n "$name" ] || continue
    total=$((total + 1))
    exp="$(genlock_forced_table_expected "$box" "$name")"
    verdict="$(genlock_forced_table_verdict "$box" "$name" "$ndi_audio")"
    local note="" yr
    # trim leading/trailing whitespace then lowercase -- matches the Rust module's
    # yuv_partial_on_program (`yuv_range.trim().eq_ignore_ascii_case("partial")`).
    yr="${yuv_range:-}"
    yr="${yr#"${yr%%[![:space:]]*}"}"
    yr="${yr%"${yr##*[![:space:]]}"}"
    yr="$(printf '%s' "$yr" | tr '[:upper:]' '[:lower:]')"
    # yuv advisory is a VIDEO concern, decoupled from the audio expectation (a program video input on
    # a Dante-fed box is silent but still colour-shifts at partial range).
    if [ "$yr" = "partial" ] && genlock_forced_table_is_program_video "$box" "$name"; then
      note="  NOTE yuv_range=partial on a program source (verify the sender's declared range)"
    fi
    case "$verdict" in
      OK) : ;;
      *)  mism=$((mism + 1)) ;;
    esac
    echo "${name}: expected=${exp} ndi_audio=${ndi_audio} -> ${verdict}${note}"
  done
  echo "# summary: ${total} input(s), ${mism} MISMATCH"
  return 0
}
