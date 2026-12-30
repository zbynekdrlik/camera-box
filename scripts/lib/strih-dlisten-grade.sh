#!/usr/bin/env bash
# strih-dlisten-grade.sh -- verify-strih item 9's vestibule row on a box whose media-box facts declare
# dstack's `dlisten` (intercom#85, owner 18.12.2026: the strih-pp vestibule TV plays the program from
# dsg through dlisten on the Blackmagic HDMI output; the intercom hub's alsa_hdmi leg goes away).
# dstack installs and owns dlisten (scripts/mediabox-services/dlisten.env); camera-box only grades it,
# with the read dstack wrote on intercom#85: /api/status `flowing` true, `health` ok, `pinned` set and
# named by `line`, `underruns` and `output_gaps` not rising, and the PCM `line` names RUNNING.
#
# Sourced by verify-strih.sh, which defines ok / bad / note. Values reach bash as arguments only.
set -euo pipefail

# strih_dlisten_declared [ROOT BOX] -> rc 0 when scripts/mediabox-boxes/BOX.env lists dlisten in
# MEDIABOX_SERVICES (the box's declared services, scripts/mediabox_manifest.py's grammar). ROOT defaults
# to this lib's checkout, BOX to the loaded strih box (strih_box_loaded_name): a verify item calls it
# bare, so a sliced item under test needs no verify-strih top-level variable.
strih_dlisten_declared() {
  local root="${1:-}" box="${2:-}" f line
  [ -n "$root" ] || root="$(cd "${BASH_SOURCE[0]%/*}/../.." && pwd)" || return 1
  if [ -z "$box" ]; then
    declare -F strih_box_loaded_name >/dev/null || return 1
    box="$(strih_box_loaded_name 2>/dev/null)" || return 1
  fi
  [ -n "$box" ] || return 1
  f="${root}/scripts/mediabox-boxes/${box}.env"
  [ -f "$f" ] || return 1
  line="$(grep -E '^MEDIABOX_SERVICES=' "$f" | tail -n 1)" || return 1
  case " ${line#MEDIABOX_SERVICES=} " in
    *" dlisten "*) return 0 ;;
  esac
  return 1
}

# _strih_dlisten_read URL N -> the Nth status read (STRIH_DLISTEN_STATUS_FILES = space-separated files,
# the test seam), else a curl of URL. Empty on failure.
_strih_dlisten_read() {
  local url="$1" n="$2" f i=0
  if [ -n "${STRIH_DLISTEN_STATUS_FILES:-}" ]; then
    for f in $STRIH_DLISTEN_STATUS_FILES; do
      i=$((i + 1))
      [ "$i" = "$n" ] && { cat -- "$f" 2>/dev/null || true; return 0; }
    done
    return 0
  fi
  curl -fsS --max-time 3 "$url" 2>/dev/null || true
}

# strih_dlisten_grade URL -> one (vestibule) row through ok / bad / note. Two reads
# STRIH_DLISTEN_GAP_S apart (default 2) prove the counters do not rise; the PCM state comes from
# STRIH_DLISTEN_PROC_ROOT (default /proc). Always rc 0.
strih_dlisten_grade() {
  local url="${1:?dlisten status url required}" a b row
  a="$(_strih_dlisten_read "$url" 1)"
  if [ -z "$a" ]; then
    bad "(vestibule) dlisten does not answer on ${url} -- systemctl status dlisten; dstack owns it (intercom#85)"
    return 0
  fi
  sleep "${STRIH_DLISTEN_GAP_S:-2}"
  b="$(_strih_dlisten_read "$url" 2)"
  row="$(python3 -c '
import json, os, re, sys
a, b, proc = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    s1 = json.loads(a)
    s2 = json.loads(b) if b else None
except Exception as e:
    print("FAIL\tdlisten status is not JSON (%s)" % e); sys.exit(0)
if s2 is None:
    print("FAIL\tdlisten answered once, then not -- systemctl status dlisten"); sys.exit(0)
line, pinned = s2.get("line", ""), s2.get("pinned") or ""
why = []
# ALSA names an HDMI output by its screen; with the screen off only `HDMI <n>` is left (dstack issue 733)
screen_off = bool(pinned) and re.search(r", HDMI \d+ \[", line) is not None and pinned not in line
if s2.get("app") != "dlisten":
    why.append("app is %r, not dlisten" % s2.get("app"))
if s2.get("health") != "ok":
    why.append("health %r, problems %s" % (s2.get("health"), s2.get("problems")))
if s2.get("flowing") is not True:
    why.append("not flowing")
if not pinned:
    why.append("no pinned output")
elif pinned not in line and not screen_off:
    why.append("plays %r, not its pinned %r" % (line, pinned))
for k in ("underruns", "output_gaps"):
    if int(s2.get(k) or 0) > int(s1.get(k) or 0):
        why.append("%s rose %s -> %s" % (k, s1.get(k), s2.get(k)))
m = re.search(r"alsa:(?:hw|plughw):CARD=([^,\]]+),DEV=(\d+)", line)
if not m:
    why.append("its line names no hw PCM: %r" % line)
else:
    st = os.path.join(proc, "asound", m.group(1), "pcm%sp" % m.group(2), "sub0", "status")
    try:
        txt = open(st).read()
    except OSError:
        txt = ""
    if "state: RUNNING" not in txt:
        why.append("%s is not RUNNING (%s)" % (st, (txt.splitlines() or ["closed"])[0]))
if why:
    print("FAIL\tdlisten (vestibule): " + "; ".join(why) + " -- dstack owns dlisten (intercom#85)")
elif screen_off:
    print("NOTE\tdlisten %s plays, but the screen of %r is off (dstack issue 733)" % (s2.get("version"), pinned))
else:
    print("OK\tdlisten %s plays the vestibule on %s (depth %s ms, %s underruns, %s output gaps)" % (
        s2.get("version"), pinned, s2.get("depth_ms"), s2.get("underruns", 0), s2.get("output_gaps", 0)))
' "$a" "$b" "${STRIH_DLISTEN_PROC_ROOT:-/proc}" 2>&1 || true)"
  case "$row" in
    OK$'\t'*) ok "(vestibule) ${row#*$'\t'}" ;;
    NOTE$'\t'*) note "(vestibule) ${row#*$'\t'}" ;;
    FAIL$'\t'*) bad "(vestibule) ${row#*$'\t'}" ;;
    *) bad "(vestibule) grading dlisten failed: ${row}" ;;
  esac
  return 0
}
