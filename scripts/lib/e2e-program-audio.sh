#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, sets no shell options: sourcing runs it
# in the CALLER's shell -- recording-e2e.sh under `set -euo pipefail` -- which owns the strict mode).
#
# scripts/lib/e2e-program-audio.sh -- issue 1421 (owner 13.10.2026: CG/band songs reached the stream
# program next to the measurement signal, and no E2E term refused it): the full-path E2E reads the
# stream program-audio GUARD (scripts/program_audio_guard.py, the exit-code contract over the
# stream-snv sampler's :8891 verdict, issue 1404) before it touches the rig and every few seconds
# while it records. Anything but exit 0 (FOREIGN = non-measurement audio on the program, UNKNOWN =
# the program cannot be proven clean) fails the run, prints ONE operator request
# (E2E_PROGRAM_AUDIO_OPERATOR_MSG, the same text restreamer shows) and names every audible stream
# OBS input and the hop (scripts/foreign_audio_trace.py, read-only).
#
#   e2e_program_audio_preflight HERE STREAM_HOST           [0/8], rc 0 clean / 1 refused
#   e2e_program_audio_watch_start HERE STATE_DIR           right after StartRecord: background poll
#   e2e_program_audio_watch_stop HERE STREAM_HOST STATE_DIR  before StopRecord: rc 0 clean / 1 refused
#
# The poll interval (E2E_PROGRAM_AUDIO_POLL_S, 10 s) stays inside the guard's 30 s FOREIGN latch, so
# no FOREIGN window between two polls is missed. Issue 1569: a TRANSPORT miss (the guard's
# `reason=unreachable:` / `reason=broken HTTP response`, the dev1 -> strih-snv path, never the sampler's
# own verdict) is resolved by the next clean read when it comes within E2E_PROGRAM_AUDIO_MAX_GAP_MS
# (28000) of the previous clean one, and named in the watch log as bridged; a longer gap fails the run
# with the miss. Why 28 s: the sampler latches every FOREIGN window for 30 s and the endpoint recomputes
# its age per request, so a clean read at most 30 s after the previous clean REQUEST proves the gap; the
# two clean reads' judge times differ from their request times by a clean read's runtime (well under
# 1 s), and 2 s are kept as margin. Live (E2E 46748270415): clean 23:04:15, a 5 s timeout at 23:04:30,
# clean 23:04:40 = ~25 s. The final read is
# retried every E2E_PROGRAM_AUDIO_RETRY_S (2) inside the same bound. FOREIGN, a stale reading and a
# sampler UNKNOWN fail at once, as before. The loop is bounded and ends by itself once the
# E2E process is gone (an abort never leaves it polling). Test seams: E2E_PROGRAM_AUDIO_GUARD_CMD,
# E2E_PROGRAM_AUDIO_INVENTORY_CMD.

# The one operator request (Slovak, the rig operator's language). restreamer reuses this exact text.
E2E_PROGRAM_AUDIO_OPERATOR_MSG="ZASTAVENÉ: do stream programu (mbc / stream OBS) ide okrem meracieho signálu aj iný zvuk (hudba, CG, kapela). Stlm v mbc a v stream OBS všetko okrem meracieho signálu a spusti test znova."

_e2e_program_audio_guard() {
  local here="$1"
  if [ -n "${E2E_PROGRAM_AUDIO_GUARD_CMD:-}" ]; then
    timeout 20 "$E2E_PROGRAM_AUDIO_GUARD_CMD" 2>&1
  else
    timeout 20 python3 "$here/program_audio_guard.py" 2>&1
  fi
}

_e2e_program_audio_refuse() {
  local here="$1" stream="$2" line="$3"
  echo "!! issue 1421: stream program audio is NOT the measurement signal alone: ${line}" >&2
  echo "!! ${E2E_PROGRAM_AUDIO_OPERATOR_MSG}" >&2
  echo "   audible stream OBS inputs (peak over 10 s, read-only):" >&2
  if [ -n "${E2E_PROGRAM_AUDIO_INVENTORY_CMD:-}" ]; then
    timeout 40 "$E2E_PROGRAM_AUDIO_INVENTORY_CMD" "$stream" >&2 || echo "   (inventory unavailable)" >&2
  else
    timeout 40 python3 "$here/foreign_audio_trace.py" "$stream" >&2 || true   # issue 1553: "=>" names the hop; rc 1 = found
  fi
}

e2e_program_audio_preflight() {
  local here="$1" stream="$2" line="" rc=0
  if line="$(_e2e_program_audio_guard "$here")"; then rc=0; else rc=$?; fi
  echo "    ${line}"
  if [ "$rc" != 0 ]; then
    _e2e_program_audio_refuse "$here" "$stream" "$line"
    return 1
  fi
  echo "    ok: the stream program carries the measurement signal only (issue 1421)"
  return 0
}

_e2e_program_audio_ppid() {
  local st=""
  st="$(cat "/proc/$1/stat" 2>/dev/null)" || return 0
  st="${st##*) }"
  set -- $st
  printf '%s' "${2:-}"
}

_e2e_program_audio_now_ms() {
  local ns
  ns="$(date +%s%N)"
  printf '%s\n' "$((ns / 1000000))"
}

# _e2e_program_audio_transport LINE -> rc 0 when the guard could not READ the sampler (a transport
# miss on the dev1 -> strih-snv path), never for a verdict the sampler itself gave.
_e2e_program_audio_transport() {
  case "${1-}" in
    *"verdict=UNKNOWN "*"reason=unreachable: "* | *"verdict=UNKNOWN "*"reason=broken HTTP response"*) return 0 ;;
  esac
  return 1
}

# _e2e_program_audio_judge DIR RC LINE -> logs one read and keeps the watch state in DIR; prints
# `ok` (clean), `pending` (a transport miss still inside the bound) or `fail`. The first failure is
# kept in DIR/program-audio-watch.fail (the line the refusal names).
_e2e_program_audio_judge() {
  local dir="$1" rc="$2" line="$3" ts now last gap max="${E2E_PROGRAM_AUDIO_MAX_GAP_MS:-28000}"
  [[ "$max" =~ ^[0123456789]{1,7}$ ]] || max=28000
  ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  now="$(_e2e_program_audio_now_ms)"
  last="$(cat "$dir/program-audio-watch.last-clean" 2>/dev/null || true)"
  [[ "$last" =~ ^[0123456789]+$ ]] || last="$now"
  gap=$((now - last))
  echo "${ts} rc=${rc} ${line}" >>"$dir/program-audio-watch.log"
  _e2e_program_audio_fail() {
    [ -s "$dir/program-audio-watch.fail" ] || echo "${ts} $1" >"$dir/program-audio-watch.fail"
    echo fail
  }
  if [ "$rc" = 0 ]; then
    if [ -s "$dir/program-audio-watch.pending" ]; then
      if [ "$gap" -le "$max" ]; then
        echo "${ts} bridged: $(cat "$dir/program-audio-watch.pending") -- the next clean read came ${gap} ms after the previous clean one (<= ${max} ms, inside the sampler's 30 s FOREIGN latch), issue 1569" >>"$dir/program-audio-watch.log"
      else
        _e2e_program_audio_fail "$(cat "$dir/program-audio-watch.pending") -- no clean read for ${gap} ms (> ${max} ms, the gap is not proven)" >/dev/null
      fi
      rm -f "$dir/program-audio-watch.pending"
    fi
    printf '%s\n' "$now" >"$dir/program-audio-watch.last-clean"
    [ -s "$dir/program-audio-watch.fail" ] && { echo fail; return 0; }
    echo ok
    return 0
  fi
  if _e2e_program_audio_transport "$line"; then
    [ -s "$dir/program-audio-watch.pending" ] || echo "${ts} ${line}" >"$dir/program-audio-watch.pending"
    if [ "$gap" -gt "$max" ]; then
      _e2e_program_audio_fail "$(cat "$dir/program-audio-watch.pending") -- no clean read for ${gap} ms (> ${max} ms, the gap is not proven)"
      return 0
    fi
    [ -s "$dir/program-audio-watch.fail" ] && { echo fail; return 0; }
    echo pending
    return 0
  fi
  _e2e_program_audio_fail "$line"
}

e2e_program_audio_watch_start() {
  local here="$1" dir="$2" parent="$$"
  local poll="${E2E_PROGRAM_AUDIO_POLL_S:-10}"
  : >"$dir/program-audio-watch.log"
  rm -f "$dir/program-audio-watch.fail"
  rm -f "$dir/program-audio-watch.pending"
  _e2e_program_audio_now_ms >"$dir/program-audio-watch.last-clean"
  (
    set +e
    i=0
    me="$BASHPID"
    # the E2E is gone once this loop is no longer its child (reparented at its exit; a zombie
    # parent still answers kill -0, so the parent link is read, not the pid)
    while [ "$i" -lt 2160 ] && [ "$(_e2e_program_audio_ppid "$me")" = "$parent" ]; do
      line="$(_e2e_program_audio_guard "$here")"
      rc=$?
      _e2e_program_audio_judge "$dir" "$rc" "$line" >/dev/null
      sleep "$poll"
      i=$((i + 1))
    done
  ) &
  echo $! >"$dir/program-audio-watch.pid"
  echo "    issue 1421: stream program-audio watch started (every ${poll} s, log ${dir}/program-audio-watch.log)"
}

e2e_program_audio_watch_stop() {
  local here="$1" stream="$2" dir="$3" pid="" line="" rc=0
  if [ -f "$dir/program-audio-watch.pid" ]; then
    pid="$(cat "$dir/program-audio-watch.pid")"
    pkill -P "$pid" 2>/dev/null || true
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    rm -f "$dir/program-audio-watch.pid"
  fi
  local verdict="" retry="${E2E_PROGRAM_AUDIO_RETRY_S:-2}" n=0
  while :; do
    if line="$(_e2e_program_audio_guard "$here")"; then rc=0; else rc=$?; fi
    verdict="$(_e2e_program_audio_judge "$dir" "$rc" "$line (final)")"
    [ "$verdict" = pending ] && [ "$n" -lt 30 ] || break
    n=$((n + 1))
    sleep "$retry"
  done
  if [ -s "$dir/program-audio-watch.fail" ]; then
    _e2e_program_audio_refuse "$here" "$stream" "first failing poll: $(cat "$dir/program-audio-watch.fail")"
    return 1
  fi
  if [ "$verdict" != ok ]; then
    _e2e_program_audio_refuse "$here" "$stream" "final read: ${line}"
    return 1
  fi
  echo "    ok: the stream program carried the measurement signal only for the whole recording (issue 1421)"
  return 0
}
