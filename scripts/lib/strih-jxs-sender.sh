#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements that act) -- the
# scripts/lib/*.sh convention: sourcing runs in the CALLER's shell (setup-strih / verify-strih, `set -euo
# pipefail`), so strict mode here would leak into it. Every function is safe as a bare statement under the
# caller's errexit.
#
# scripts/lib/strih-jxs-sender.sh -- issue 1561 (owner 28.11.2026: "a teiz by to malo ist zo strih do stream nie
# zo vzduchu nejaka cudna camera 100"): every JPEG XS input takes datagrams only from its DECLARED sender, from
# the box facts. The receiver filter is vstack#47 (`cbjxs_set_sender`, `foreign_sender` count); obs#134 (obs
# v0.4.77+) hands it the source setting `jxs_sender` and logs it:
#   [distroav] jxs-source '<name>': takes datagrams only from <ipv4> (vstack#47, obs#134)
#   [distroav] jxs-source '<name>': takes datagrams from any sender (vstack#47, obs#134)
#   [distroav] jxs-source '<name>': sender "<v>" refused (<rc>): ... -- keeps taking datagrams ...
# and every 5 s window line carries `foreign_sender=N` (this window's datagrams from another address).
#
#   strih_jxs_venue_strih_fact KEY -> the KEY of the ONE strih-role fact file of the loaded box's venue.
#   strih_jxs_program_sender       -> the program input's sender: the venue strih's STRIH_IP (the address its
#                                     program output sends from).
#   strih_jxs_camera_sender N      -> a camera input's sender: camN's address from camera_resolve
#                                     (scripts/camera-set.sh, the static IP setup-device gives the box).
#   strih_jxs_sender_verify_row LOG -> verify item 49's `(jxs-sender)` rows: the live counter (the newest
#                                     binding line names the declared sender) + the gate (foreign_sender
#                                     summed over the last STRIH_JXS_WINDOWS windows is 0).
# Tests: tests/python/test_jxs_sender_1561.py.

# strih_jxs_venue_strih_fact KEY -> the value of KEY in the ONE strih-role fact file whose STRIH_VENUE is the
# loaded box's venue. rc 1 + a named stderr line for none, two, a file that does not parse or an empty value:
# the stream box's program input is bound to that box, so a guess would bind it to nothing. Runs in a
# subshell (the loader's globals stay as they are).
strih_jxs_venue_strih_fact() {
  local key="${1-}" venue
  venue="$(strih_box_fact STRIH_VENUE)" || return 1
  (
    set +f
    shopt -u nullglob failglob 2>/dev/null || true
    # ONE grep over every fact file first: only a strih-role file can be the venue's strih, so a directory of
    # many names (the pipefail SIGPIPE test pads it with 8000) costs one process, not a parse each
    cands="$(grep -lx 'STRIH_ROLE=strih' "$(strih_box_dir)"/*.env 2>/dev/null || true)"
    hits="" value=""
    while IFS= read -r f; do
      [ -f "$f" ] || continue
      parsed="$(strih_box_parse_file "$f" 2>/dev/null)" || { echo "strih-jxs: ${f} does not parse (issue 1561)" >&2; exit 1; }
      frole="" fvenue="" fvalue=""
      while IFS= read -r line; do
        case "$line" in
          STRIH_ROLE=*) frole="${line#*=}" ;;
          STRIH_VENUE=*) fvenue="${line#*=}" ;;
          "${key}="*) fvalue="${line#*=}" ;;
        esac
      done <<<"$parsed"
      [ "$frole" = strih ] && [ "$fvenue" = "$venue" ] || continue
      hits="${hits:+${hits} }${f##*/}" value="$fvalue"
    done <<<"$cands"
    case "$hits" in
      "") echo "strih-jxs: venue ${venue} has no strih box -- the program input has no sender to take (issue 1561)" >&2; exit 1 ;;
      *" "*) echo "strih-jxs: venue ${venue} has two strih boxes (${hits}) -- the program input takes one sender (issue 1561)" >&2; exit 1 ;;
    esac
    [ -n "$value" ] || { echo "strih-jxs: ${hits} carries no ${key} (issue 1561)" >&2; exit 1; }
    printf '%s\n' "$value"
  )
}

# strih_jxs_program_sender -> the venue strih's STRIH_IP: the stream's `JXS PGM src` takes the program only from
# it (rc 1 as strih_jxs_venue_strih_fact).
strih_jxs_program_sender() {
  strih_jxs_venue_strih_fact STRIH_IP
}

# strih_jxs_camera_sender N -> the sender a strih's `JXS camN src` takes: camN's camera_resolve address, the static
# IP setup-device STEP 2 gives the box (the same at both venues: the PP LAN 10.77.8.0/23 holds the cameras'
# 10.77.9.6N; dev1's 10.76.x view is a NAT, never the box's own address). rc 1 + a named line for a camera
# camera_resolve does not know. Runs in a subshell (camera-set.sh's globals stay out of the caller).
#
# Known limit (obs v0.4.82, jxs-source.cpp jxs_pick_modified): the Kamera list writes only jxs_port + jxs_camera,
# so a LIVE pick of another camera takes that camera's port with this camera's sender, and the input stays black
# (its datagrams count as foreign_sender, verify item 49's (jxs-sender) row FAILs) until the next OBS start
# (the seeder gives a pick the picked camera's sender) or rig-mode TEST / EVENT (--enforce-mapping).
strih_jxs_camera_sender() {
  local n="${1-}"
  (
    if ! declare -F camera_resolve >/dev/null; then
      # shellcheck disable=SC2034  # read by camera-set.sh: a given set reads no fact file and prints no NOTE
      CAMERA_ACTIVE_SET="cam${n}"
      # shellcheck source=scripts/camera-set.sh
      . "${BASH_SOURCE[0]%/*}/../camera-set.sh" || exit 1
    fi
    camera_resolve "cam${n}" >/dev/null 2>&1 || { echo "strih-jxs: camera cam${n} is unknown to camera_resolve -- its input has no sender to take (issue 1561)" >&2; exit 1; }
    printf '%s\n' "$CAMERA_IP"
  )
}

# _strih_jxs_declared_senders -> one `<input name>\t<sender>` line per JPEG XS input the loaded box's facts
# declare (the manifest's own render, so verify grades what setup wrote); nothing for none. rc 1 when the
# facts do not render.
_strih_jxs_declared_senders() {
  local man
  man="$(strih_jxs_seed_manifest_json)" || return 1
  [ -n "$man" ] || return 0
  python3 -c '
import json, sys
for e in json.loads(sys.stdin.read())["inputs"]:
    print("%s\t%s" % (e["name"], e["settings"].get("jxs_sender", "-")))
' <<<"$man"
}

# _strih_jxs_sender_state LOG NAME WINDOWS RUNNING_S -> `<state>|<binding>|<windows>|<foreign>` for the input NAME:
# state running|stopped|absent (the issue-1387 rule: running = its newest window line at most RUNNING_S older
# than the log's newest timestamped line); binding = the address of its newest `takes datagrams only from`
# line, `any` for a `from any sender` line, `refused` when a refusal is newer than both, `-` for none;
# foreign = foreign_sender summed over its last WINDOWS window lines (`-` when its newest window has no
# foreign_sender key: an OBS before v0.4.77).
_strih_jxs_sender_state() {
  awk -v N="${2-}" -v W="${3:-12}" -v R="${4:-30}" '
    function tod(s,   a) {
      if (s !~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]/) return -1
      split(substr(s, 1, 8), a, ":")
      return a[1] * 3600 + a[2] * 60 + a[3]
    }
    BEGIN { tag = "jxs-source '\''" N "'\'': "; bind = "-"; n = 0; seen = -1 }
    {
      t = tod($0)
      if (t >= 0) last = t
      i = index($0, tag)
      if (i == 0) next
      rest = substr($0, i + length(tag))
      if (index(rest, "takes datagrams only from ") == 1) {
        b = substr(rest, 27); sub(/ .*/, "", b); bind = b; next
      }
      if (index(rest, "takes datagrams from any sender") == 1) { bind = "any"; next }
      if (index(rest, "sender \"") == 1 && index(rest, "\" refused (") > 0) { bind = "refused"; next }
      if (index(rest, "fps=") != 1) next
      n++
      seen = t
      if (match(rest, / foreign_sender=[0-9]+/)) ring[n % W] = substr(rest, RSTART + 16, RLENGTH - 16) + 0
      else ring[n % W] = "-"
    }
    END {
      if (n == 0) { printf "absent|%s|0|0\n", bind; exit }
      c = n < W ? n : W
      sum = 0
      if (ring[n % W] == "-") sum = "-"
      else for (r = 0; r < c; r++) if (ring[(n - r) % W] != "-") sum += ring[(n - r) % W]
      age = last - seen
      if (seen < 0 || last < 0) age = 0
      if (age < 0) age += 86400
      printf "%s|%s|%d|%s\n", (age <= R ? "running" : "stopped"), bind, c, sum
    }' "${1-}" 2>/dev/null || true
}

# strih_jxs_sender_verify_row LOG -> verify item 49's `(jxs-sender)` rows, one per JPEG XS input the box's facts
# declare (owner 8.12.2026: a feature works only with a LIVE counter showing it ON and a gate that FAILs when it
# is off). A running input PASSes only when its newest binding line names its declared sender AND no window of
# its last minute counted a foreign_sender datagram. An input that writes no window line is a NOTE (its sender
# is off: the lost-slices row grades it). Calls the caller's ok / bad / note; always rc 0.
strih_jxs_sender_verify_row() {
  local log="${1-}" rows name want state bind windows foreign
  if ! rows="$(_strih_jxs_declared_senders)"; then
    bad "(jxs-sender) the box facts do not render the JPEG XS inputs' senders (above) (issue 1561)"
    return 0
  fi
  [ -n "$rows" ] || return 0
  if [ -z "$log" ] || [ ! -r "$log" ]; then
    note "(jxs-sender) no OBS log to read the JPEG XS inputs' sender binding from (issue 1561)"
    return 0
  fi
  while IFS=$'\t' read -r name want; do
    [ -n "$name" ] || continue
    IFS='|' read -r state bind windows foreign <<<"$(_strih_jxs_sender_state "$log" "$name" "${STRIH_JXS_WINDOWS:-12}" "${STRIH_JXS_RUNNING_S:-30}")"
    if [ -z "$want" ]; then
      note "(jxs-sender) '${name}': the facts declare no sender for it -- it takes datagrams from any sender (issue 1561)"
    elif [ "${state:-absent}" != running ]; then
      note "(jxs-sender) '${name}': no window line in the last ${STRIH_JXS_RUNNING_S:-30} s of the OBS log -- not running, its binding is not graded (issue 1561)"
    elif [ "$bind" = "$want" ] && [ "$foreign" = 0 ]; then
      ok "(jxs-sender) '${name}': takes datagrams only from ${want} (the declared sender), foreign_sender=0 over its last ${windows} window(s)"
    elif [ "$bind" != "$want" ]; then
      case "$bind" in
        any) bind="any sender (the filter is OFF)" ;;
        refused) bind="a refused sender value (the filter kept its previous state)" ;;
        -) bind="no binding line (the filter was never set: an OBS before v0.4.77, or the input runs with jxs_sender empty)" ;;
      esac
      bad "(jxs-sender) '${name}': the running OBS takes datagrams from ${bind}, not only from ${want} -- the launch seeder heals jxs_sender at the next OBS start (obs_jxs_inputs.py --bootstrap now when off air) (issue 1561)"
    elif [ "$foreign" = - ]; then
      bad "(jxs-sender) '${name}': its window line carries no foreign_sender= -- the running OBS predates the sender filter (obs v0.4.77); deploy the pinned OBS (issue 1561)"
    else
      bad "(jxs-sender) '${name}': foreign_sender=${foreign} over its last ${windows} window(s) -- datagrams from another address than ${want} reached its port (dropped by the filter); find the host that sends there (issue 1561)"
    fi
  done <<<"$rows"
  return 0
}
