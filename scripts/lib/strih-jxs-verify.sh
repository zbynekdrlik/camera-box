#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements that act) --
# the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell (verify-strih, `set -euo
# pipefail`), so strict mode here would leak into it. Every function is safe as a bare statement under
# the caller's errexit: no grep / pipeline whose no-match exit leaks.
#
# scripts/lib/strih-jxs-verify.sh -- issue 1387 (owner 29.10.2026, comment 6509641172: "verify-strih
# riadok, ktorý FAILne pri lost_slices > 0 na bežiacom JPEG XS vstupe"): verify-strih item 49.
#
# Every camera_box_jxs_source (the DistroAV JPEG XS input, vendor/distroav/src/jxs-source.cpp) logs a
# 5 s window line into the OBS log:
#   HH:MM:SS.mmm: [distroav] jxs-source '<name>': fps=30.00 frames=150 lost_slices=0 concealed=0 ...
# A source is RUNNING when its newest window line is at most STRIH_JXS_RUNNING_S seconds older than the
# log's newest timestamped line (the windows come every 5 s; a removed source stops writing). For every
# running source the grade sums lost_slices over its last STRIH_JXS_WINDOWS windows (1 min): any loss
# FAILs naming the source -- concealment hides a lost slice on screen, the owner wants it seen; a running
# source whose newest window has frames=0 FAILs too (its sender is down, 4.11.2026). A source
# that stopped writing is a NOTE; no JPEG XS source at all is a NOTE (the link is optional). The OBS
# indicator reads DEGRADED from the same counters (jxs-state-table.h).
#
# Public API:
#   strih_jxs_lost_summary [WINDOWS [RUNNING_S [frames|sender]]] < LOG -> one `<state>|<name>|<windows>|<lost>`
#       line per source (state running|stopped), pure (awk only); `frames` / `sender` append fields (below)
#   strih_jxs_verify_row LOGFILE -> verify-strih item 49 (calls the caller's ok / bad / note)

STRIH_JXS_WINDOWS=12
STRIH_JXS_RUNNING_S=30

# strih_jxs_lost_summary [WINDOWS [RUNNING_S [MODE]]] -> reads an OBS log on stdin (module doc). A line's time is
# its leading HH:MM:SS(.mmm); an age crossing midnight wraps (the log's newest line is "now"). MODE `frames`
# appends a fifth field: the `frames=` of the source's newest window (issue 1387). MODE `sender` (issue 1561,
# obs#134 / vstack#47) appends that and three more: `<foreign>|<binding>|<camera>` = foreign_sender summed over
# the same last WINDOWS windows (`-` when the newest window has no foreign_sender key: an OBS before v0.4.77), the
# source's newest binding line (`takes datagrams only from <ip>` = the ip, `takes datagrams from any sender` =
# `any`, a `sender "..." refused` line = `refused`, none = `-`) and the `camera=` of its newest window (`-` for
# none). One pass for every source: the lost-slices row and the (jxs-sender) row read the log once each.
strih_jxs_lost_summary() {
  local windows="${1:-$STRIH_JXS_WINDOWS}" running_s="${2:-$STRIH_JXS_RUNNING_S}" fr=0 snd=0
  case "${3-}" in frames) fr=1 ;; sender) fr=1 snd=1 ;; esac
  awk -v W="$windows" -v R="$running_s" -v F="$fr" -v S="$snd" '
    function tod(s,   a) {
      if (s !~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]/) return -1
      split(substr(s, 1, 8), a, ":")
      return a[1] * 3600 + a[2] * 60 + a[3]
    }
    function bound(rest, tag,   j, nm) {
      j = index(rest, "'\'': " tag)
      if (j == 0) return ""
      nm = substr(rest, 1, j - 1)
      gsub(/\|/, "/", nm)
      return nm
    }
    {
      t = tod($0)
      if (t >= 0) last = t
      i = index($0, "jxs-source '\''")
      if (i == 0) next
      rest = substr($0, i + 12)
      if (S == 1) {
        nm = bound(rest, "takes datagrams only from ")
        if (nm != "") { b = substr(rest, index(rest, "takes datagrams only from ") + 26); sub(/ .*/, "", b); bind[nm] = b; next }
        nm = bound(rest, "takes datagrams from any sender")
        if (nm != "") { bind[nm] = "any"; next }
        nm = bound(rest, "sender \"")
        if (nm != "" && index(rest, "\" refused (") > 0) { bind[nm] = "refused"; next }
      }
      j = index(rest, "'\'': fps=")
      if (j == 0) next
      name = substr(rest, 1, j - 1)
      gsub(/\|/, "/", name)
      if (match(rest, / lost_slices=[0-9]+/) == 0) next
      lost = substr(rest, RSTART + 13, RLENGTH - 13) + 0
      if (!(name in n)) { order[++k] = name; n[name] = 0 }
      n[name]++
      ring[name, n[name] % W] = lost
      seen[name] = t
      newest[name] = (match(rest, / frames=[0-9]+/) ? substr(rest, RSTART + 8, RLENGTH - 8) + 0 : -1)
      if (S == 1) {
        fring[name, n[name] % W] = (match(rest, / foreign_sender=[0-9]+/) ? substr(rest, RSTART + 16, RLENGTH - 16) + 0 : "-")
        cam[name] = (match(rest, / camera=[0-9]+/) ? substr(rest, RSTART + 8, RLENGTH - 8) + 0 : "-")
      }
    }
    END {
      for (q = 1; q <= k; q++) {
        name = order[q]
        c = n[name] < W ? n[name] : W
        sum = 0
        for (r = 0; r < c; r++) sum += ring[name, (n[name] - r) % W]
        age = last - seen[name]
        if (seen[name] < 0 || last < 0) age = 0
        if (age < 0) age += 86400
        printf "%s|%s|%d|%d", (age <= R ? "running" : "stopped"), name, c, sum
        if (F == 1) printf "|%d", newest[name]
        if (S == 1) {
          fs = 0
          if (fring[name, n[name] % W] == "-") fs = "-"
          else for (r = 0; r < c; r++) if (fring[name, (n[name] - r) % W] != "-") fs += fring[name, (n[name] - r) % W]
          printf "|%s|%s|%s", fs, ((name in bind) ? bind[name] : "-"), cam[name]
        }
        printf "\n"
      }
    }'
}

# _strih_jxs_camera_of NAME -> N for a `JXS camN src` input name (rc 1 for any other name).
_strih_jxs_camera_of() {
  case "$1" in
    "JXS cam"*" src") local n="${1#JXS cam}"; n="${n% src}"
      case "$n" in ''|*[!0-9]*) return 1 ;; esac
      printf '%s' "$n" ;;
    *) return 1 ;;
  esac
}

# _strih_jxs_declares "N:PORT N:PORT ..." N -> rc 0 when camera N is declared.
_strih_jxs_declares() {
  local e
  for e in $1; do [ "${e%%:*}" = "$2" ] && return 0; done
  return 1
}

# strih_jxs_verify_row LOGFILE [STRIH_JXS_CAMERAS] -> verify-strih item 49: one row per JPEG XS source
# (or one NOTE). With the box's declaration, a silent input of a camera it does not declare is a NOTE.
strih_jxs_verify_row() {
  local log="${1-}" declared="${2-}" state name windows lost frames any=0 cam
  if [ -z "$log" ] || [ ! -r "$log" ]; then
    note "(jxs) no OBS log to read the JPEG XS sources from (issue 1387)"
    return 0
  fi
  while IFS='|' read -r state name windows lost frames; do
    [ -n "$name" ] || continue
    any=1
    if [ "$state" != running ]; then
      note "(jxs) '${name}': no window line in the last ${STRIH_JXS_RUNNING_S} s of the OBS log -- the source is not running (issue 1387)"
    elif [ "${frames:-0}" = 0 ] && [ -n "$declared" ] && cam="$(_strih_jxs_camera_of "$name")" \
         && ! _strih_jxs_declares "$declared" "$cam"; then
      # 8.12.2026: a rig layout (joint: JOINT_OFF) takes a camera off this box, the operator's collection
      # keeps its input, and it receives nothing by design.
      note "(jxs) '${name}': frames=0 -- camera ${cam} is not in this box's STRIH_JXS_CAMERAS (${declared}): its sender targets no input here by design (rig layout, issue 1569)"
    elif [ "${frames:-0}" = 0 ]; then
      # 4.11.2026: the stream's 'JXS PGM src' wrote fps=0.00 frames=0 windows for ~30 min while the strih
      # program output was dead (it never started after a reboot); lost_slices=0 read that as a PASS.
      bad "(jxs) '${name}': frames=0 in its newest window -- the source runs but receives nothing: its sender is down ('JXS PGM src': the strih program output, verify-strih item 49 (jxs-output-start) on the strih; a camera input: that cambox's JPEG XS target) (issue 1387)"
    elif [ "$lost" -gt 0 ]; then
      bad "(jxs) '${name}': lost_slices=${lost} in its last ${windows} window(s) -- the JPEG XS link loses datagrams (concealed on screen); read the sender's pace_src / rx_link_mbps and the source's link_mbps, then the switch port (issue 1387)"
    else
      ok "(jxs) '${name}': lost_slices=0 in its last ${windows} window(s)"
    fi
  done < <(strih_jxs_lost_summary "$STRIH_JXS_WINDOWS" "$STRIH_JXS_RUNNING_S" frames < "$log" || true)
  if [ "$any" = 0 ]; then
    note "(jxs) no JPEG XS source (camera_box_jxs_source) in the running OBS log -- nothing to grade (issue 1387)"
  fi
  return 0
}

# strih_jxs_camera_hold_verify_row LOGFILE -> verify-strih item 49's `(jxs-hold)` rows of the CAMERA link (issue
# 1553, vstack#64), strih role only: the newest window line of every declared `JXS camN src` input must carry
# `hold_ms=R` (strih_jxs_camera_resend_hold, the reserve its camboxes resend into). Another value or a line with no
# hold_ms FAILs, a camera with no window line in the running log is a NOTE (its cambox is off). No camera link
# (none declared) = nothing printed. Calls the caller's ok / bad / note; always rc 0.
strih_jxs_camera_hold_verify_row() {
  local log="${1-}" want jc e n input have
  [ "$(strih_box_fact STRIH_ROLE 2>/dev/null || true)" = strih ] || return 0
  jc="$(strih_box_fact STRIH_JXS_CAMERAS 2>/dev/null || true)"
  case "$jc" in '' | none) return 0 ;; esac
  if ! want="$(strih_jxs_camera_resend_hold 2>/dev/null)"; then
    bad "(jxs-hold) the camera link's resend reserve does not derive from the box facts (STRIH_JXS_CAMERA_PIN_MS + STRIH_JXS_CAMERA_RESEND, issue 1553)"
    return 0
  fi
  if [ -z "$log" ] || [ ! -r "$log" ]; then
    note "(jxs-hold) no OBS log to read the camera inputs' hold from (issue 1553)"
    return 0
  fi
  for e in $jc; do
    n="${e%%:*}"
    input="$(strih_jxs_input_name "$n")"
    have="$(_strih_jxs_window_hold "$log" "$input")"
    if [ -z "$have" ]; then
      note "(jxs-hold) no '${input}' window line in the running OBS log -- its camera sends nothing now, nothing to grade (issue 1553)"
    elif [ "$have" = - ]; then
      bad "(jxs-hold) '${input}': its window line carries no hold_ms= -- the running OBS predates the resend reserve (obs v0.4.70); deploy the pinned OBS (issue 1553)"
    elif [ "$have" = "$want" ]; then
      ok "(jxs-hold) '${input}': hold_ms=${have} = the camera link's derived resend reserve$([ "$want" = 0 ] && echo ' (the switch is off)')"
    else
      bad "(jxs-hold) '${input}': hold_ms=${have}, not ${want} (the camera pin's grid floor - one frame - 60 ms) -- the camera link loses its resend reserve; re-run setup-strih step 6 and restart OBS off air so the launch seeder writes jxs_hold_ms (issue 1553)"
    fi
  done
  return 0
}

# _strih_jxs_window_hold LOGFILE INPUT -> the hold_ms= of INPUT's newest `jxs-source` window line, `-` for a line
# without one, empty when INPUT wrote no window line.
_strih_jxs_window_hold() {
  awk -v N="jxs-source '${2-}': fps=" '
    index($0, N) { h = "-"; if (match($0, / hold_ms=[0-9]+/)) h = substr($0, RSTART + 9, RLENGTH - 9) }
    END { print h }' "${1-}" 2>/dev/null || true
}

# strih_jxs_hold_verify_row LOGFILE WANT [INPUT] -> verify-strih item 49's `(jxs-hold)` row (issue 1553): the
# newest `jxs-source '<INPUT>'` window line (default `JXS PGM src`, the stream's program input) must carry
# `hold_ms=WANT` (strih_jxs_program_resend_hold, the receiver's hold for the strih's resends); another value
# FAILs, a line with no hold_ms (an OBS before v0.4.70) FAILs, no such line is a NOTE. WANT empty or none =
# nothing graded, nothing printed. Calls the caller's ok / bad / note; always rc 0.
strih_jxs_hold_verify_row() {
  local log="${1-}" want="${2-}" input="${3:-JXS PGM src}" have
  case "$want" in '' | none) return 0 ;; esac
  [ "$(strih_box_fact STRIH_ROLE 2>/dev/null || true)" = strih ] && return 0  # its reserve: (jxs-resend)
  if [ -z "$log" ] || [ ! -r "$log" ]; then
    note "(jxs-hold) no OBS log to read '${input}' from (issue 1553)"
    return 0
  fi
  have="$(_strih_jxs_window_hold "$log" "$input")"
  if [ -z "$have" ]; then
    note "(jxs-hold) no '${input}' window line in the running OBS log -- the program input is not running, nothing to grade (issue 1553)"
  elif [ "$have" = - ]; then
    bad "(jxs-hold) '${input}': its window line carries no hold_ms= -- the running OBS predates the resend reserve (obs v0.4.70); deploy the pinned OBS (issue 1553)"
  elif [ "$have" = "$want" ]; then
    ok "(jxs-hold) '${input}': hold_ms=${have} = the derived resend hold (the receiver holds a frame for the strih's resends)"
  else
    bad "(jxs-hold) '${input}': hold_ms=${have}, not ${want} (the stream pin - one frame - 60 ms) -- the program link loses its resend reserve; restart OBS off air so the launch seeder writes jxs_hold_ms (issue 1553)"
  fi
  return 0
}
