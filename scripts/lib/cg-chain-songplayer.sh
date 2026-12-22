#!/usr/bin/env bash
# shellcheck disable=SC2034  # the CG_SP_BURN_ON / CG_SP_BURN_OWED flags are read by cg-chain-e2e.sh
# airuleset:script-ok source-only lib (defines functions only, no top-level statement) — the
# scripts/lib/*.sh convention of NOT setting `set -euo pipefail` in a sourced file: it runs in the
# CALLER's shell (recording-e2e.sh, which sets it). Every function returns 0 on its best-effort paths
# unless its comment says "MUST be called from an `if`".
#
# scripts/lib/cg-chain-songplayer.sh — issue 1302: the SongPlayer half of the opt-in CG_CHAIN=1 E2E
# profile, sourced by scripts/lib/cg-chain-e2e.sh (never on its own; its functions call that lib's
# cg_chain_cg_scene / cg_chain_state_file / cg_chain_scene_py / cg_chain_burn_obs_timeout at run
# time). Two parts:
#   (a)  the SongPlayer burn API: the toggle POST (HTTP code + body logged), the /health read-back
#        polled by wall time, 404 / 409 named and never retried;
#   (b2) SongPlayer's OWN program over its HTTP API (issue 1628): snapshot, cut by source, BOTH
#        programs read back, and the restore after the recording.
# The rule: .claude/rules/cg-burn-node-role.md.

# ---- (a) the SongPlayer burn API ---------------------------------------------------------------

# The SongPlayer API base (env CG_CHAIN_SONGPLAYER_API, default http://resolume.lan:8920 — the
# SongPlayer app on RESOLUME-SNV), with any trailing slash dropped. Pure.
cg_chain_songplayer_api_base() {
  local base="${CG_CHAIN_SONGPLAYER_API:-http://resolume.lan:8920}"
  printf '%s' "${base%/}"
}

# The SongPlayer output whose burn this run toggles (env CG_CHAIN_SONGPLAYER_OUTPUT). Pure.
cg_chain_songplayer_output() {
  printf '%s' "${CG_CHAIN_SONGPLAYER_OUTPUT:-SP-fast}"
}

# The burn-toggle URL. on/off travels in the JSON body, never the URL. Pure.
cg_chain_songplayer_burn_url() {
  printf '%s/api/v1/ndi/burn' "$(cg_chain_songplayer_api_base)"
}

# The health URL whose per-output `burn_on` confirms a toggle. Pure.
cg_chain_songplayer_health_url() {
  printf '%s/api/v1/ndi/health' "$(cg_chain_songplayer_api_base)"
}

# The burn-toggle JSON body for $1 (on|off): {"output":"<out>","on":true|false}. Returns 1 (and
# prints nothing) on any other action, so a typo can never POST. Pure (python json.dumps escapes the
# output name correctly).
cg_chain_songplayer_burn_body() {
  case "$1" in
    on | off) ;;
    *) return 1 ;;
  esac
  python3 -c 'import json,sys; print(json.dumps({"output": sys.argv[1], "on": sys.argv[2] == "on"}, separators=(",", ":")))' \
    "$(cg_chain_songplayer_output)" "$1"
}

# Read a /api/v1/ndi/health JSON document on STDIN and print the `burn_on` of output $1:
# `true` / `false`, or `unknown` when the JSON does not parse, the output is absent, or its
# `burn_on` is missing / not a boolean. Never fails the caller (ALWAYS returns 0).
cg_chain_health_burn_on() {
  python3 -c '
import json, sys
out = sys.argv[1]
try:
    doc = json.load(sys.stdin)
except Exception:
    print("unknown", end="")
    sys.exit(0)
rows = doc if isinstance(doc, list) else []
for row in rows:
    if isinstance(row, dict) and row.get("ndi_name") == out:
        v = row.get("burn_on")
        print("true" if v is True else "false" if v is False else "unknown", end="")
        sys.exit(0)
print("unknown", end="")
' "$1" 2>/dev/null || printf 'unknown'
  return 0
}

# The CURRENT `burn_on` of the configured output, read live from the health endpoint:
# `true` / `false` / `unknown` (an unreachable endpoint reads `unknown`). ALWAYS returns 0.
cg_chain_songplayer_burn_state() {
  local body
  body="$(curl -fsS -m "${CG_CHAIN_BURN_TIMEOUT:-10}" "$(cg_chain_songplayer_health_url)" 2>/dev/null || true)"
  printf '%s' "$body" | cg_chain_health_burn_on "$(cg_chain_songplayer_output)"
  return 0
}

# ---- bounded polls (issue 1302 slice 3) ----------------------------------------------------------
#
# SongPlayer confirms a burn toggle on /health "within 1 s" and a cut lands on a frame boundary, so
# one read right after a request misses a state that is only late. Every read-back here is a POLL bounded by wall time, never a fixed number of reads.

# A non-negative integer env value $1 of at most 6 digits (a leading zero is never octal), else the
# default $2 -- a longer value would wrap bash's 64-bit arithmetic in the budget math. Pure.
_cg_chain_uint_or() {
  case "${1:-}" in
    '' | *[!0-9]* | ???????*) printf '%s' "$2" ;;
    *) printf '%s' "$((10#$1))" ;;
  esac
}

# The burn read-back budget in seconds after an accepted toggle (env CG_CHAIN_BURN_READBACK_S,
# default 3 = three times SongPlayer's own "within 1 s"; 0 = one read). Pure.
cg_chain_burn_readback_secs() {
  _cg_chain_uint_or "${CG_CHAIN_BURN_READBACK_S:-}" 3
}

# The program read-back budget in seconds after a program cut (env CG_CHAIN_PROGRAM_READBACK_S,
# default 5; 0 = one read). Pure.
cg_chain_program_readback_secs() {
  _cg_chain_uint_or "${CG_CHAIN_PROGRAM_READBACK_S:-}" 5
}

# The interval of both polls in ms (env CG_CHAIN_READBACK_POLL_MS, default 500; 0 or garbage = 500).
# Pure.
cg_chain_readback_poll_ms() {
  local ms
  ms="$(_cg_chain_uint_or "${CG_CHAIN_READBACK_POLL_MS:-}" 500)"
  if [ "$ms" = 0 ]; then ms=500; fi
  printf '%s' "$ms"
}

# A MONOTONIC clock in ms (the kernel's uptime, centisecond resolution). The poll budgets are
# elapsed time: the wall clock steps (a dsync date step, a runner's NTP) and a stopped or stepped-back
# wall clock kept a poll going past its budget. Pure (reads the clock).
_cg_chain_now_ms() {
  local up rest
  read -r up rest </proc/uptime
  printf '%s' "$((10#${up%.*} * 1000 + 10#${up#*.} * 10))"
}

# One more poll round fits the budget: returns 0 after sleeping the interval when the next read,
# $3 ms from now, still lands within $2 seconds of the start $1 (ms); returns 1 (no sleep) when it
# would not. Callers loop `read; match && break; _cg_chain_poll_next ... || break`.
_cg_chain_poll_next() {
  local start="$1" budget_s="$2" poll_ms="$3" now
  now="$(_cg_chain_now_ms)"
  [ $((now - start + poll_ms)) -le $((budget_s * 1000)) ] || return 1
  sleep "$((poll_ms / 1000)).$(printf '%03d' $((poll_ms % 1000)))"
  return 0
}

# Poll the configured output's `burn_on` until it reads $1 (true|false) or the burn read-back
# budget runs out. At least one read. Prints the last state read. ALWAYS returns 0.
cg_chain_songplayer_burn_poll() {
  local want="$1" budget poll start state
  budget="$(cg_chain_burn_readback_secs)"
  poll="$(cg_chain_readback_poll_ms)"
  start="$(_cg_chain_now_ms)"
  while :; do
    state="$(cg_chain_songplayer_burn_state)"
    [ "$state" != "$want" ] || break
    _cg_chain_poll_next "$start" "$budget" "$poll" || break
  done
  printf '%s' "$state"
  return 0
}

# The response body on STDIN as ONE log line: CR/LF folded to spaces, at most 200 characters. Pure.
cg_chain_http_body_line() {
  local s
  s="$(tr '\r\n' '  ')"
  printf '%s' "${s:0:200}"
}

# POST the JSON body $1 to SongPlayer's $2 (the burn toggle, the dashboard program cut) and print
# `<http code><TAB><body line>`. The code is `000` when no HTTP answer came back, and the body line
# then carries curl's own error. The body is kept for every code (no `-f`): a 404 / 409 says why.
# ALWAYS returns 0.
cg_chain_songplayer_post() {
  local body="$1" url="$2" tmp code line
  if ! tmp="$(mktemp "${TMPDIR:-/tmp}/cg-sp-post.XXXXXX")"; then
    printf '000\tcould not create a temp file for the answer'
    return 0
  fi
  code="$(curl -sS -o "$tmp" -w '%{http_code}' -m "${CG_CHAIN_BURN_TIMEOUT:-10}" -X POST \
    -H 'Content-Type: application/json' -d "$body" "$url" 2>"$tmp.err")" || true
  case "$code" in [0-9][0-9][0-9]) ;; *) code=000 ;; esac
  if [ "$code" = 000 ]; then
    line="$(cg_chain_http_body_line <"$tmp.err")"
  else
    line="$(cg_chain_http_body_line <"$tmp")"
  fi
  rm -f -- "$tmp" "$tmp.err"
  printf '%s\t%s' "$code" "$line"
  return 0
}

# The named reason of a burn toggle SongPlayer refused (HTTP $1), or nothing for any other code.
# 404 / 409 are final answers, never retried (SongPlayer's burn registry: 404 = no pipeline has that
# NDI output, 409 = the output is not paced, and a burn is painted only on the paced path). Pure.
cg_chain_burn_refusal_reason() {
  local out
  out="$(cg_chain_songplayer_output)"
  case "$1" in
    404) printf "HTTP 404: SongPlayer has no output '%s'" "$out" ;;
    409) printf "HTTP 409: pacing is disabled on '%s' (SongPlayer paints the burn only on the paced path)" "$out" ;;
  esac
  return 0
}

# Toggle the SongPlayer output burn $1 (on|off) and VERIFY it on the health endpoint. Up to
# CG_CHAIN_BURN_ATTEMPTS (default 3) POST rounds, CG_CHAIN_BURN_RETRY_SLEEP seconds apart (default
# 1). Every POST prints its own line: `[cg_chain] SongPlayer burn <on|off> attempt k: HTTP <code>
# <body>`. After a 2xx the health endpoint is POLLED (cg_chain_songplayer_burn_poll) until it reads
# the wanted state; after any other code one read decides (the state is authoritative over the
# answer); after no answer (000) nothing is read. A 404 / 409 is a named failure and is not retried.
# A verified toggle prints one VERIFIED line. An ON that never reads back true is a loud WARNING
# (the cg_chain section then proves nothing). An OFF that never reads back false is a loud LEAK line
# naming the manual off command — the burn must NEVER stay on the LED wall; an OFF answered 404
# owes nothing (no pipeline has that output, so no burn is painted anywhere) unless its one /health
# read still says `true` (SongPlayer's registry also answers NotFound on a poisoned lock): that is
# a LEAK. ALWAYS returns 0
# (never aborts the run or cleanup()).
cg_chain_songplayer_burn() {
  local action="$1" url body want attempts i tries=0 state=unknown resp code line reason=""
  url="$(cg_chain_songplayer_burn_url)"
  if ! body="$(cg_chain_songplayer_burn_body "$action")"; then
    echo "[cg_chain] WARNING: SongPlayer burn action '$action' is not on|off — nothing sent" >&2
    return 0
  fi
  # CG_SP_BURN_ON = 1 only after a VERIFIED ON (cg_chain_record_start turns the cg OBS hop burn on
  # only then); every other outcome of a sent toggle leaves it 0. CG_SP_BURN_OWED = "this run owes the
  # SongPlayer burn an OFF" (cleanup()'s first pass keys on it): 1 from the moment an ON is sent,
  # cleared only by a verified OFF, set again by an OFF that never verified.
  CG_SP_BURN_ON=0
  if [ "$action" = on ]; then
    CG_SP_BURN_OWED=1
    want=true
  else
    want=false
  fi
  attempts="${CG_CHAIN_BURN_ATTEMPTS:-3}"
  case "$attempts" in '' | *[!0-9]* | 0) attempts=3 ;; esac
  for ((i = 1; i <= attempts; i++)); do
    tries="$i"
    resp="$(cg_chain_songplayer_post "$body" "$url")"
    code="${resp%%$'\t'*}"
    line="${resp#*$'\t'}"
    echo "[cg_chain] SongPlayer burn $action attempt $i: HTTP $code${line:+ $line}"
    reason="$(cg_chain_burn_refusal_reason "$code")"
    case "$code" in
      2??) state="$(cg_chain_songplayer_burn_poll "$want")" ;;
      000) state=unknown ;;
      *) state="$(cg_chain_songplayer_burn_state)" ;;
    esac
    if [ "$state" = "$want" ]; then
      if [ "$action" = on ]; then CG_SP_BURN_ON=1; else CG_SP_BURN_OWED=0; fi
      echo "[cg_chain] SongPlayer burn $action VERIFIED (burn_on=$state on $(cg_chain_songplayer_output), $(cg_chain_songplayer_health_url))"
      return 0
    fi
    if [ -n "$reason" ]; then break; fi
    if [ "$i" -lt "$attempts" ]; then sleep "${CG_CHAIN_BURN_RETRY_SLEEP:-1}"; fi
  done
  if [ "$action" = on ]; then
    if [ -n "$reason" ]; then
      echo "[cg_chain] WARNING: SongPlayer refused the burn ON — $reason; not retried (burn_on=$state) — the cg_chain section will prove nothing this run" >&2
    else
      echo "[cg_chain] WARNING: SongPlayer burn ON not confirmed after $tries attempt(s) (burn_on=$state on $(cg_chain_songplayer_output)) — the cg_chain section will prove nothing this run" >&2
    fi
  elif [ "$code" = 404 ] && [ "$state" != true ]; then
    CG_SP_BURN_OWED=0
    echo "[cg_chain] SongPlayer burn off: nothing to turn off — $reason, so no burn is painted on it"
  else
    CG_SP_BURN_OWED=1
    echo "[cg_chain] LEAK: SongPlayer burn still not OFF after $tries attempt(s)${reason:+ ($reason; not retried)} (burn_on=$state on $(cg_chain_songplayer_output)) — the burn may still be on the LED wall; turn it off: curl -X POST -H 'Content-Type: application/json' -d '$body' $url" >&2
  fi
  return 0
}

# ---- (b2) SongPlayer's OWN program, cut over its HTTP API (issue 1302 slice 3, issue 1628) ----
#
# Since SongPlayer 221 L4b (live 29.9.2026) SongPlayer plays what is on ITS OWN program: a cg OBS
# program cut over :4455 starts or pauses nothing in SongPlayer. `POST /api/v1/program/cut
# {"source":N}` is the way in (its obs-websocket facade is gone, songplayer issue 410). So the record
# start cuts cg OBS over :4455 first (the hard cut + its own snapshot, unchanged), then cuts
# SongPlayer, then reads BOTH programs back; the cleanup cuts SongPlayer back to its snapshotted
# source before the cg OBS :4455 restore. SongPlayer's program has ONE identity here, the `source`:
# a playlist id, -1 for the NDI input "OBS manuál", -2 for "Blank".

# SongPlayer's program API (GET: `source` = what is on SP-program). Pure.
cg_chain_songplayer_program_url() {
  printf '%s/api/v1/program' "$(cg_chain_songplayer_api_base)"
}

# SongPlayer's program cut (POST {"source":N}). Pure.
cg_chain_songplayer_cut_url() {
  printf '%s/cut' "$(cg_chain_songplayer_program_url)"
}

# SongPlayer's playlist catalog. Pure.
cg_chain_songplayer_playlists_url() {
  printf '%s/api/v1/playlists' "$(cg_chain_songplayer_api_base)"
}

# True iff $1 is a source id SongPlayer can cut to: a non-zero integer. Pure.
cg_chain_is_source() {
  [[ "${1:-}" =~ ^-?[1-9][0-9]{0,17}$ ]]
}

# Read a GET /api/v1/program document on STDIN and print its `source` ('' when null / absent). A
# document that does not parse as a JSON object prints nothing and returns 1. Pure.
cg_chain_program_source() {
  python3 -c '
import json, sys
try:
    doc = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(doc, dict):
    sys.exit(1)
source = doc.get("source")
print(source if isinstance(source, int) and not isinstance(source, bool) else "", end="")
' 2>/dev/null
}

# Read a GET /api/v1/playlists document on STDIN and print the id of the ACTIVE playlist whose
# `ndi_output_name`, lowercased, is scene $1. Returns 1 (prints nothing) unless exactly one matches.
# A scene that is no playlist (the production scene among them) can so never be cut to. Pure.
cg_chain_playlist_id() {
  python3 -c '
import json, sys
try:
    doc = json.load(sys.stdin)
except Exception:
    sys.exit(1)
ids = [r["id"] for r in (doc if isinstance(doc, list) else [])
       if isinstance(r, dict) and r.get("is_active") is True
       and str(r.get("ndi_output_name") or "").lower() == sys.argv[1].lower()
       and type(r.get("id")) is int and r["id"] > 0]
if len(ids) != 1:
    sys.exit(1)
print(ids[0], end="")
' "$1" 2>/dev/null
}

# SongPlayer's live program source; returns 1 (prints nothing) when the program API is unreachable
# or answers something unreadable. MUST be called from an `if`.
cg_chain_songplayer_program_read() {
  local doc
  doc="$(curl -fsS -m "${CG_CHAIN_BURN_TIMEOUT:-10}" "$(cg_chain_songplayer_program_url)" 2>/dev/null)" || return 1
  printf '%s' "$doc" | cg_chain_program_source
}

# The playlist id of the measurement scene, read live from SongPlayer's catalog; returns 1 when the
# catalog is unreadable or names no such active playlist. MUST be called from an `if`.
cg_chain_scene_source() {
  local doc
  doc="$(curl -fsS -m "${CG_CHAIN_BURN_TIMEOUT:-10}" "$(cg_chain_songplayer_playlists_url)" 2>/dev/null)" || return 1
  printf '%s' "$doc" | cg_chain_playlist_id "$(cg_chain_cg_scene)"
}

# Retire a restored snapshot $1 (renamed `.restored`, so a second cleanup pass is a no-op). A rename
# that fails is a loud WARNING, never an abort under the caller's `set -e`. ALWAYS returns 0.
_cg_chain_retire_snapshot() {
  mv -f -- "$1" "$1.restored" 2>/dev/null \
    || echo "[cg_chain] WARNING: could not retire the snapshot $1 (the next cleanup pass checks the restore again)" >&2
  return 0
}

# Cut SongPlayer's program to source $1; the HTTP code + body are logged. Returns 0 on a 2xx, 1
# otherwise. MUST be called from an `if`.
_cg_chain_sp_cut() {
  local resp code line
  resp="$(cg_chain_songplayer_post "{\"source\":$1}" "$(cg_chain_songplayer_cut_url)")"
  code="${resp%%$'\t'*}"
  line="${resp#*$'\t'}"
  echo "[cg_chain] SongPlayer program cut -> source $1: HTTP $code${line:+ $line}"
  case "$code" in 2??) return 0 ;; *) return 1 ;; esac
}

# The command that cuts SongPlayer's program to source $1 by hand (for the WARNING lines). Pure.
_cg_chain_sp_cut_by_hand() {
  printf "curl -X POST -H 'Content-Type: application/json' -d '{\"source\":%s}' %s" "$1" "$(cg_chain_songplayer_cut_url)"
}

# Put SongPlayer's program on the measurement scene's playlist. The program is read FIRST and
# snapshotted (cg_chain_state_file sp-program: {"source": N}) before the cut; an unreadable program =
# no cut (a mutation is never made without a snapshot to undo it). A playlist ALREADY on program is
# cut to anyway with NO snapshot: SongPlayer re-kicks a playlist paused out of band and changes
# nothing a restore would undo. Returns 0 when the cut was accepted (or a re-kick failed on a program
# already there, with a WARNING), 1 with a WARNING otherwise. MUST be called from an `if`.
cg_chain_sp_program_select() {
  local scene state want prev
  scene="$(cg_chain_cg_scene)"
  state="$(cg_chain_state_file sp-program)"
  if ! want="$(cg_chain_scene_source)"; then
    echo "[cg_chain] WARNING: SongPlayer names no single active playlist for '$scene' ($(cg_chain_songplayer_playlists_url)) — its program is not cut" >&2
    return 1
  fi
  if ! prev="$(cg_chain_songplayer_program_read)"; then
    echo "[cg_chain] WARNING: could not read SongPlayer's program ($(cg_chain_songplayer_program_url)) — not cut (no snapshot to restore from)" >&2
    return 1
  fi
  if [ "$prev" = "$want" ]; then
    if _cg_chain_sp_cut "$want"; then
      echo "[cg_chain] SongPlayer program already on air on '$scene' (source $want) — re-kick, no snapshot"
    else
      echo "[cg_chain] WARNING: SongPlayer re-kick of '$scene' (source $want) failed — its program is on the scene, but a playlist paused out of band stays paused" >&2
    fi
    return 0
  fi
  if ! { printf '{"source": %s}\n' "${prev:-null}" >"$state.tmp" && mv -f -- "$state.tmp" "$state"; }; then
    echo "[cg_chain] WARNING: could not write the SongPlayer program snapshot ($state) — its program is not cut" >&2
    return 1
  fi
  if _cg_chain_sp_cut "$want"; then
    echo "[cg_chain] SongPlayer program -> '$scene' (source $want) OK (was source ${prev:-none})"
    return 0
  fi
  echo "[cg_chain] WARNING: SongPlayer cut to '$scene' (source $want) failed — SongPlayer may not play '$scene' in the cg recording" >&2
  return 1
}

# Read BOTH programs back after the cuts until they agree with the cg scene: SongPlayer's program
# `source` = the scene's playlist id, and cg OBS's program scene over :4455 (obs_phase2.py
# program-scene, each call under cg_chain_burn_obs_timeout). Polled every cg_chain_readback_poll_ms
# for up to cg_chain_program_readback_secs. $1=cg-host $2=obs_phase2.py. Returns 0 on a match; 1 with
# a loud WARNING naming both reads otherwise — the caller keeps the cg burn OFF. MUST be called from
# an `if`.
cg_chain_program_readback() {
  local host="$1" py="$2" scene want budget poll start sp cg pw=()
  scene="$(cg_chain_cg_scene)"
  if ! want="$(cg_chain_scene_source)"; then want=""; fi
  budget="$(cg_chain_program_readback_secs)"
  poll="$(cg_chain_readback_poll_ms)"
  if [ -n "${CG_CHAIN_OBS_PASSWORD:-}" ]; then pw=(--password "$CG_CHAIN_OBS_PASSWORD"); fi
  start="$(_cg_chain_now_ms)"
  while :; do
    if ! sp="$(cg_chain_songplayer_program_read)"; then sp=unreadable; fi
    cg="$(timeout "$(cg_chain_burn_obs_timeout)" python3 "$py" program-scene --host "$host" \
      ${pw[@]+"${pw[@]}"} 2>/dev/null | tail -n 1)" || cg=""
    if [ -n "$want" ] && [ "$sp" = "$want" ] && [ "$cg" = "$scene" ]; then
      echo "[cg_chain] programs read back: SongPlayer source $sp ('$scene') + cg OBS ($host) '$cg'"
      return 0
    fi
    _cg_chain_poll_next "$start" "$budget" "$poll" || break
  done
  echo "[cg_chain] WARNING: program mismatch after the cut — SongPlayer program source '${sp:-none}' (want ${want:-unknown}), cg OBS program '${cg:-unreadable}', want '$scene' — the cg burn stays OFF this run" >&2
  return 1
}

# True iff SongPlayer's live program is on source $1, polled like the other read-backs
# (cg_chain_program_readback_secs). Returns 1 when it never reads back. MUST be called from an `if`.
_cg_chain_sp_program_back() {
  local source="$1" budget poll start now_source
  budget="$(cg_chain_program_readback_secs)"
  poll="$(cg_chain_readback_poll_ms)"
  start="$(_cg_chain_now_ms)"
  while :; do
    if now_source="$(cg_chain_songplayer_program_read)" && [ "$now_source" = "$source" ]; then
      return 0
    fi
    _cg_chain_poll_next "$start" "$budget" "$poll" || return 1
  done
}

# Cut SongPlayer's program back to this run's snapshotted source and retire the snapshot (renamed
# `.restored`, so the cleanup() second pass is a no-op) only once the program READS BACK on it: an
# accepted cut alone is no proof. No snapshot = nothing to do; a program already back is not cut
# again. A snapshot with no source (nothing was on SP-program) cannot be put back: a WARNING. Any
# restore that fails or never reads back keeps the snapshot and names the manual command. ALWAYS
# returns 0.
cg_chain_sp_program_restore() {
  local state source accepted=accepted
  state="$(cg_chain_state_file sp-program)"
  [ -f "$state" ] || return 0
  if ! source="$(cg_chain_program_source <"$state")"; then
    echo "[cg_chain] WARNING: SongPlayer program snapshot $state is unreadable — SongPlayer's program NOT restored; check it at $(cg_chain_songplayer_program_url)" >&2
    return 0
  fi
  if ! cg_chain_is_source "$source"; then
    echo "[cg_chain] WARNING: nothing was on SongPlayer's program before this run — nothing can put that back, it stays as it is now (snapshot kept at $state)" >&2
    return 0
  fi
  if CG_CHAIN_PROGRAM_READBACK_S=0 _cg_chain_sp_program_back "$source"; then
    _cg_chain_retire_snapshot "$state"
    echo "[cg_chain] SongPlayer program already back on source $source"
    return 0
  fi
  if ! _cg_chain_sp_cut "$source"; then accepted=refused; fi
  if _cg_chain_sp_program_back "$source"; then
    _cg_chain_retire_snapshot "$state"
    echo "[cg_chain] SongPlayer program restored -> source $source"
  else
    echo "[cg_chain] WARNING: SongPlayer program restore to source $source did not read back (the cut was $accepted) — snapshot kept at $state (restore by hand: $(_cg_chain_sp_cut_by_hand "$source"))" >&2
  fi
  return 0
}
