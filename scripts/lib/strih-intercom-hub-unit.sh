#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + constants only, no top-level statements) --
# the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/strih-intercom-hub-unit.sh -- issue 1412: the intercom-hub unit per box ROLE, and verify
# item 16's crash-loop grade; issue 1424: verify item 9's grade of the hub's HDMI audio legs; issue
# 1401: verify item 16's grade of the hub's memory lock; issue 1467: verify item 16's hub version vs the
# checkout + the decode_rejects note; issue 1438: verify item 9's grade of the hub's card leg (the
# cutters' USB card opened through ALSA).
#
# issue 1487: the role drop-in 20-no-janus-credential.conf this lib wrote (issue 1412: it reset the base
# unit's Janus room credential on a stream box) is gone with intercom v1.9.43, whose unit loads no Janus
# credential; setup-strih step 14 removes a leftover (scripts/lib/strih-janus-remove.sh).

if ! declare -F strih_dante_ptp_pin_ready >/dev/null; then
  # shellcheck source=scripts/lib/strih-dante-ptp.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-dante-ptp.sh"   # issue 1485: the in-process PTP pin threshold
fi

# _strih_hub_show_field TEXT KEY -> the value of KEY= in a `systemctl show` text ('' when absent).
_strih_hub_show_field() {
  sed -n "/^${2}=/{s/^${2}=//p;q}" <<<"$1"
}

# strih_intercom_hub_loop_verdict SAMPLE1 SAMPLE2 -> rc 0 + the reason on stdout when the hub is
# crash-looping between the two `systemctl show -p ActiveState,SubState,NRestarts,Result` samples:
# either sample `failed`, either in `auto-restart`, or NRestarts climbing. rc 1 (nothing printed) for a
# steady, an inactive (enable-only) or an unreadable unit. Pure.
strih_intercom_hub_loop_verdict() {
  local s1="${1-}" s2="${2-}" s a sub n r n1 n2
  for s in "$s1" "$s2"; do
    a="$(_strih_hub_show_field "$s" ActiveState)"
    sub="$(_strih_hub_show_field "$s" SubState)"
    n="$(_strih_hub_show_field "$s" NRestarts)"
    r="$(_strih_hub_show_field "$s" Result)"
    if [ "$a" = failed ]; then
      printf 'failed (Result=%s, NRestarts=%s)' "${r:-?}" "${n:-?}"
      return 0
    fi
    if [ "$sub" = auto-restart ]; then
      printf 'crash-looping (%s auto-restart, Result=%s, NRestarts=%s)' "${a:-?}" "${r:-?}" "${n:-?}"
      return 0
    fi
  done
  n1="$(_strih_hub_show_field "$s1" NRestarts)"
  n2="$(_strih_hub_show_field "$s2" NRestarts)"
  if [[ "$n1" =~ ^[0123456789]+$ ]] && [[ "$n2" =~ ^[0123456789]+$ ]] && [ "$n2" -gt "$n1" ]; then
    printf 'restarting (NRestarts %s -> %s within %ss)' "$n1" "$n2" "${STRIH_HUB_LOOP_WINDOW_S:-6}"
    return 0
  fi
  return 1
}

# strih_intercom_hub_crash_loop -> verify item 16's live read: sample the unit, and when it is not plainly
# inactive sample it again after STRIH_HUB_LOOP_WINDOW_S (default 6 s: longer than the unit's
# RestartSec=5, so one restart lands inside it). rc 0 + the reason when it crash-loops, rc 1 otherwise.
strih_intercom_hub_crash_loop() {
  local q=(show -p ActiveState -p SubState -p NRestarts -p Result intercom-hub) s1 s2
  s1="$(systemctl "${q[@]}" 2>/dev/null || true)"
  s2="$s1"
  case "$(_strih_hub_show_field "$s1" ActiveState)" in
    active|activating|failed|deactivating)
      sleep "${STRIH_HUB_LOOP_WINDOW_S:-6}"
      s2="$(systemctl "${q[@]}" 2>/dev/null || true)" ;;
  esac
  strih_intercom_hub_loop_verdict "$s1" "$s2"
}

# strih_intercom_hub_install_fingerprint [BIN] [UNIT] [DROPIN_DIR] [TOML] -> one `<sha256|absent>  <path>`
# line per file the hub loads at its start: the binary, the unit, every DROPIN_DIR/*.conf, the routing TOML
# and every other *.toml beside it (turn.toml), defaults the installed paths, sorted by path. A missing file
# reads `absent`, a removed drop-in leaves the list. Not covered (known limit): /etc/ndi's discovery
# config. Read-only, always rc 0, also under the caller's failglob / nullglob.
strih_intercom_hub_install_fingerprint() {
  local bin="${1:-/usr/local/bin/intercom-hub}" unit="${2:-/etc/systemd/system/intercom-hub.service}"
  local dir="${3:-/etc/systemd/system/intercom-hub.service.d}" toml="${4:-/etc/intercom-hub/intercom.toml}"
  local f s
  local -a files=("$bin" "$unit" "$toml") more=()
  mapfile -t more < <(compgen -G "${dir}/*.conf" || true; compgen -G "$(dirname -- "$toml")/*.toml" || true)
  for f in "${more[@]}"; do [ "$f" = "$toml" ] || files+=("$f"); done
  for f in "${files[@]}"; do
    s="$(sha256sum -- "$f" 2>/dev/null | cut -d' ' -f1 || true)"
    printf '%s  %s\n' "${s:-absent}" "$f"
  done | LC_ALL=C sort -k2
}

# The fingerprint of the install the RUNNING hub was started on, keyed by its InvocationID: setup records
# it whenever it starts, restarts or finds the hub current, so a setup run that failed after writing new
# files still restarts the hub on the next run (review round 1). STRIH_HUB_LOADED_FILE = the record (test
# seam), STRIH_HUB_INVOCATION_ID = the invocation (shared seam with the media clock grade).
_strih_hub_loaded_file() { printf '%s' "${STRIH_HUB_LOADED_FILE:-/var/lib/camera-box/intercom-hub.loaded}"; }
_strih_hub_invocation() {
  printf '%s' "${STRIH_HUB_INVOCATION_ID-$(systemctl show -p InvocationID --value intercom-hub 2>/dev/null || true)}"
}

# strih_intercom_hub_record_loaded [fingerprint args] -> writes `invocation=<id>` + the fingerprint for the
# running hub; nothing for a hub without an invocation. Always rc 0 (a failed write is a WARNING: the next
# run then compares against its own first fingerprint, as without a record).
strih_intercom_hub_record_loaded() {
  local f inv fp tmp=""
  f="$(_strih_hub_loaded_file)"; inv="$(_strih_hub_invocation)"
  [ -n "$inv" ] || return 0
  fp="$(strih_intercom_hub_install_fingerprint "$@")"
  if ! { mkdir -p -- "$(dirname -- "$f")" && tmp="$(mktemp -- "${f}.XXXXXX")" \
       && printf 'invocation=%s\n%s\n' "$inv" "$fp" > "$tmp" && mv -f -- "$tmp" "$f"; } 2>/dev/null; then
    [ -z "$tmp" ] || rm -f -- "$tmp" 2>/dev/null || true
    echo "  WARNING: could not record the running hub's install in ${f}" >&2
  fi
  return 0
}

# _strih_hub_started_epoch -> the running hub's main process start (epoch seconds), empty when unreadable.
_strih_hub_started_epoch() {
  local v
  v="$(systemctl show -p ExecMainStartTimestamp --value --timestamp=unix intercom-hub 2>/dev/null || true)"
  v="${v#@}"; v="${v%%.*}"
  [[ "$v" =~ ^[0123456789]+$ ]] && printf '%s' "$v"
  return 0
}

# _strih_hub_newest_mtime FINGERPRINT -> the newest mtime (epoch seconds) of the fingerprint's present files.
_strih_hub_newest_mtime() {
  local l m newest=""
  while IFS= read -r l; do
    [ -n "$l" ] && [ "${l%%  *}" != absent ] || continue
    m="$(stat -c %Y -- "${l#*  }" 2>/dev/null || true)"
    if [[ "$m" =~ ^[0123456789]+$ ]] && { [ -z "$newest" ] || [ "$m" -gt "$newest" ]; }; then newest="$m"; fi
  done <<<"$1"
  printf '%s' "$newest"
}

# _strih_hub_loaded_before -> the recorded fingerprint when it belongs to the hub's CURRENT invocation, else
# nothing (no record, or the hub restarted outside setup: it then loaded the files on disk at its start).
_strih_hub_loaded_before() {
  local f inv first
  f="$(_strih_hub_loaded_file)"; inv="$(_strih_hub_invocation)"
  [ -n "$inv" ] && [ -f "$f" ] || return 0
  first="$(head -n 1 -- "$f" 2>/dev/null || true)"
  [ "$first" = "invocation=${inv}" ] || return 0
  tail -n +2 -- "$f" 2>/dev/null || true
}

# strih_intercom_hub_restart_if_changed BEFORE [fingerprint args] -> setup-strih's restart of a RUNNING hub
# (issue 1485, 4.11.2026: a new pinned release was installed and the old process kept running), run after
# the last step that writes a hub file (16i's TURN drop-in). The baseline is the record of the install the
# running hub was started on, else BEFORE = the fingerprint setup took before it wrote any hub file.
# Changed + active = `systemctl try-restart intercom-hub` (never a start of a stopped hub) + the crash-loop
# probe; unchanged = the hub is never touched (issue 1418); no baseline = nothing restarted, named. rc 1 +
# a named line when the restart fails or the hub crash-loops after it; rc 0 otherwise.
strih_intercom_hub_restart_if_changed() {
  local before="${1-}" now l changed="" loop rec
  shift || true
  if ! systemctl is-active --quiet intercom-hub; then
    echo "  intercom-hub.service is not running -- nothing to restart"
    return 0
  fi
  rec="$(_strih_hub_loaded_before)"
  [ -z "$rec" ] || before="$rec"
  if [ -z "$before" ]; then
    echo "  intercom-hub.service: no install fingerprint to compare against -- not restarted"
    return 0
  fi
  now="$(strih_intercom_hub_install_fingerprint "$@")"
  if [ "$now" = "$before" ] && [ -z "$rec" ]; then
    # review round 2: with no record, this run's own fingerprint says nothing about what the RUNNING
    # process loaded (the first rollout: new files on disk, the old process up). Its start time decides.
    local start newest
    start="$(_strih_hub_started_epoch)"; newest="$(_strih_hub_newest_mtime "$now")"
    if [ -z "$start" ] || [ -z "$newest" ]; then
      echo "  intercom-hub.service: no record of the install it runs and its start time is unreadable -- not restarted, not recorded"
      return 0
    fi
    if [ "$start" -lt "$newest" ]; then
      changed="the install (the running hub started before its files were written; no record of what it loaded)"
    fi
  fi
  if [ "$now" = "$before" ] && [ -z "$changed" ]; then
    echo "  intercom-hub.service: binary, unit, drop-ins and routing files unchanged -- the running hub is left alone"
    strih_intercom_hub_record_loaded "$@"
    return 0
  fi
  while IFS= read -r l; do   # an `if`, never `&&`: a false last test would end the loop rc 1 under set -e
    if [ -n "$l" ] && [[ $'\n'"${before}"$'\n' != *$'\n'"${l}"$'\n'* ]]; then
      changed="${changed}${changed:+, }${l#*  }"
    fi
  done <<<"$now"
  while IFS= read -r l; do
    if [ -n "$l" ] && [[ $'\n'"${now}"$'\n' != *"  ${l#*  }"$'\n'* ]]; then
      changed="${changed}${changed:+, }${l#*  } (removed)"
    fi
  done <<<"$before"
  if ! systemctl try-restart intercom-hub; then
    echo "strih-intercom-hub-unit: systemctl try-restart intercom-hub failed after ${changed} changed" >&2
    return 1
  fi
  if loop="$(strih_intercom_hub_crash_loop)"; then
    echo "strih-intercom-hub-unit: intercom-hub.service ${loop} after the restart on ${changed}" >&2
    return 1
  fi
  strih_intercom_hub_record_loaded "$@"
  echo "  intercom-hub.service restarted: ${changed} changed, the running hub loads the new install"
}

# strih_intercom_hub_hdmi_leg_grade STATE_URL -> verify item 9's rows for the hub's HDMI audio legs
# (issue 1424 part 3, the strih-pp vestibule on HDMI-1) through the caller's ok / bad / note: one row per
# `alsa_hdmi` participant on the hub's /api/state. PASS = resolved to its hw PCM, aplay running, blocks
# written; FAIL names why the leg is silent (the hub's own reason). A hub without such a participant
# prints nothing; an unreadable hub is a NOTE (item 16 FAILs a dead hub). STRIH_HUB_HDMI_STATE_FILE reads
# the JSON from a file instead (the test seam). Always rc 0.
strih_intercom_hub_hdmi_leg_grade() {
  local url="${1:?hub state url required}" json rows row
  if [ -n "${STRIH_HUB_HDMI_STATE_FILE:-}" ]; then
    json="$(cat -- "$STRIH_HUB_HDMI_STATE_FILE" 2>/dev/null || true)"
  else
    json="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"
  fi
  if [ -z "$json" ]; then
    note "(hdmi-leg) the intercom hub state at ${url} is not readable -- the HDMI audio legs are graded when the hub answers"
    return 0
  fi
  rows="$(printf '%s' "$json" | python3 -c '
import json, sys
try:
    ps = json.load(sys.stdin).get("participants", [])
except Exception as e:
    print("FAIL\tthe intercom hub state is not JSON (%s)" % e)
    sys.exit(0)
for p in ps:
    if p.get("adapter") != "alsa_hdmi":
        continue
    h = p.get("hdmi") or {}
    la = p.get("local_audio") or {}
    name, conn = p.get("name", "?"), h.get("connector", "?")
    if not h.get("resolved"):
        print("FAIL\t%s on %s is silent: %s -- journalctl -u intercom-hub names it (issue 1424)" % (name, conn, h.get("reason", "no hdmi facet")))
    elif not h.get("running"):
        print("FAIL\t%s on %s resolved to %s but aplay is not playing (a busy PCM, or it never read) -- journalctl -u intercom-hub (issue 1424)" % (name, conn, h.get("hw")))
    elif not la.get("tx_blocks"):
        print("FAIL\t%s on %s (%s): aplay plays but no audio block was written yet" % (name, conn, h.get("hw")))
    else:
        print("OK\t%s on %s plays on %s (pipe %s frames, xruns %s)" % (name, conn, h.get("hw"), la.get("pipe_depth_frames", 0), h.get("xruns", 0)))
' 2>&1 || true)"
  # The leg runs aplay + amixer (alsa-utils, setup-strih step 4b): a box without them never plays.
  if [ -n "$rows" ] && ! { command -v aplay && command -v amixer; } >/dev/null 2>&1; then
    bad "(hdmi-leg) aplay/amixer missing -- apt-get install alsa-utils (setup-strih.sh step 4b, issue 1424)"
  fi
  while IFS= read -r row; do
    case "$row" in
      OK$'\t'*) ok "(hdmi-leg) ${row#*$'\t'}" ;;
      FAIL$'\t'*) bad "(hdmi-leg) ${row#*$'\t'}" ;;
      '') ;;
      *) bad "(hdmi-leg) grading the hub state failed: ${row}" ;;
    esac
  done <<<"$rows"
  return 0
}

# strih_intercom_hub_refusal_line OUTPUT -> the line of a refusing hub's output that says why: clap's
# `error:` line (a hub from before --check-config; clap's LAST line is only its --help hint), else the
# last non-empty line (anyhow's `Caused by:` cause). Always rc 0.
strih_intercom_hub_refusal_line() {
  local out="${1-}" line
  line="$(printf '%s\n' "$out" | grep -m1 '^error:' || true)"
  if [ -z "$line" ]; then
    line="$(printf '%s\n' "$out" | grep -v '^[[:space:]]*$' | tail -n 1 || true)"
  fi
  printf '%s\n' "${line#"${line%%[![:space:]]*}"}"
}

# strih_intercom_hub_config_install SRC DST BIN -> setup-strih step 13's install of the routing TOML
# (issue 1438). Step 13 installs the pinned release's binary first (issue 1487), so BIN normally loads SRC.
# A routing file the installed hub refuses would crash-loop it at its next restart, so the file is
# installed only when the hub loads it (`BIN --check-config --config SRC`, bounded): a refusal keeps the
# installed DST and gets one WARNING that names the reinstall. With no hub binary the file is installed.
# Prints what it did; rc 0, or 1 when the copy itself fails.
strih_intercom_hub_config_install() {
  local src="${1:?routing file required}" dst="${2:?install path required}" bin="${3:?hub binary required}" why said
  if [ -x "$bin" ] && ! why="$(timeout 15 "$bin" --check-config --config "$src" 2>&1)"; then
    said="$(strih_intercom_hub_refusal_line "$why")"
    if [ -f "$dst" ]; then
      echo "  WARNING: the installed hub ${bin} cannot load ${src} -- KEPT the installed ${dst}. The pinned release is not a pair: fix scripts/intercom-release.pin, then re-run step 13. Hub said: ${said}" >&2
      return 0
    fi
    echo "  WARNING: the installed hub ${bin} cannot load ${src} and no routing file is installed yet -- installing it; reinstall the hub before starting it. Hub said: ${said}" >&2
  fi
  install -Dm644 "$src" "$dst" || return 1
  echo "  routing file ${src} installed -> ${dst}"
}

# strih_intercom_hub_alsa_leg_grade STATE_URL -> verify item 9's rows for the hub's card legs (issue
# 1438: the cutters' USB card -- strih-snv's MiniFuse 4, strih-pp's MG-XU -- opened by the hub itself
# through ALSA, aplay for the cans and arecord for the talkback, no PipeWire) through the caller's
# ok / bad / note: one row per `alsa` participant on the hub's /api/state. PASS = the card is on the box
# and every side the participant uses moves audio (the format and the xruns named); FAIL = the card is
# not on the box, a side is down (its named reason) or not moving audio, or the hub has no alsa facet
# (a binary from before the card leg); a cutters participant still on `pipewire` (the rollback) is a
# NOTE; an unreadable hub is a NOTE (item 16 FAILs a dead hub). STRIH_HUB_ALSA_STATE_FILE reads the JSON
# from a file instead (the test seam). Always rc 0.
strih_intercom_hub_alsa_leg_grade() {
  local url="${1:?hub state url required}" json rows row
  if [ -n "${STRIH_HUB_ALSA_STATE_FILE:-}" ]; then
    json="$(cat -- "$STRIH_HUB_ALSA_STATE_FILE" 2>/dev/null || true)"
  else
    json="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"
  fi
  if [ -z "$json" ]; then
    note "(card-leg) the intercom hub state at ${url} is not readable -- the cutters' card leg is graded when the hub answers"
    return 0
  fi
  rows="$(printf '%s' "$json" | python3 -c '
import json, sys
try:
    ps = json.load(sys.stdin).get("participants", [])
except Exception as e:
    print("FAIL\tthe intercom hub state is not JSON (%s)" % e)
    sys.exit(0)
for p in ps:
    name = p.get("name", "?")
    if p.get("adapter") == "pipewire" and p.get("role") == "cutters":
        print("NOTE\t%s are on the pipewire adapter (the issue-1438 rollback path) -- the card leg is not graded" % name)
        continue
    if p.get("adapter") != "alsa":
        continue
    a = p.get("alsa")
    if not a:
        print("FAIL\t%s: the hub reports no alsa facet (a hub binary from before issue 1438) -- reinstall the hub" % name)
        continue
    card, pcm = a.get("card", "?"), a.get("pcm", "?")
    if not a.get("present"):
        print("FAIL\t%s: card %s is not on the box -- plug it in; the hub opens it by itself within 30 s (issue 1438)" % (name, card))
        continue
    sides, bad = [], []
    for side, tool in (("playback", "aplay"), ("capture", "arecord")):
        s = a.get(side)
        if s is None:
            continue
        if not s.get("running"):
            why = s.get("state", "?")
            if why == "ready":
                why = "%s is not moving audio (a PCM another process holds, or it never read)" % tool
            bad.append("%s %s: %s" % (side, tool, why))
        else:
            sides.append("%s %s %s, xruns %s" % (side, s.get("format"), s.get("hw_channels"), s.get("xruns", 0)))
    if bad:
        print("FAIL\t%s on %s: %s -- journalctl -u intercom-hub names it (issue 1438)" % (name, pcm, "; ".join(bad)))
    else:
        print("OK\t%s on %s: %s" % (name, pcm, "; ".join(sides)))
' 2>&1 || true)"
  # The leg runs aplay + arecord (alsa-utils, setup-strih step 4b): a box without them never plays.
  if [ -n "$rows" ] && ! { command -v aplay && command -v arecord; } >/dev/null 2>&1; then
    bad "(card-leg) aplay/arecord missing -- apt-get install alsa-utils (setup-strih.sh step 4b, issue 1438)"
  fi
  while IFS= read -r row; do
    case "$row" in
      OK$'\t'*) ok "(card-leg) ${row#*$'\t'}" ;;
      FAIL$'\t'*) bad "(card-leg) ${row#*$'\t'}" ;;
      NOTE$'\t'*) note "(card-leg) ${row#*$'\t'}" ;;
      '') ;;
      *) bad "(card-leg) grading the hub state failed: ${row}" ;;
    esac
  done <<<"$rows"
  return 0
}

# strih_intercom_hub_memlock_grade STATE_URL -> verify item 16's memory-lock row (issue 1401, design
# 6265012279) through the caller's ok / bad / note. On 14.10.2026 stream-pp ran out of memory and the
# unlocked hub's SCHED_FIFO hub-mix thread stalled in page faults (711 lost ticks in 6 s). The hub locks
# its memory before it starts hub-mix and publishes the outcome as `memory_locked` on /api/state: a JSON
# true PASSes; false FAILs (the running hub's unit has no LimitMEMLOCK=infinity, or the hub was not
# restarted since setup-strih step 13 installed it); a hub that does not report it FAILs (a binary from
# before the lock); an unreadable hub is a NOTE (the item's unit rows grade a dead hub).
# STRIH_HUB_MEMLOCK_STATE_FILE reads the JSON from a file instead (the test seam). Always rc 0.
strih_intercom_hub_memlock_grade() {
  local url="${1:?hub state url required}" json row
  if [ -n "${STRIH_HUB_MEMLOCK_STATE_FILE:-}" ]; then
    json="$(cat -- "$STRIH_HUB_MEMLOCK_STATE_FILE" 2>/dev/null || true)"
  else
    json="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"
  fi
  if [ -z "$json" ]; then
    note "(intercom-hub) the hub state at ${url} is not readable -- its memory lock is graded when the hub answers"
    return 0
  fi
  row="$(printf '%s' "$json" | python3 -c '
import json, sys
try:
    state = json.load(sys.stdin)
except Exception as e:
    print("FAIL\tthe intercom hub state is not JSON (%s)" % e)
    sys.exit(0)
if not isinstance(state, dict):
    print("FAIL\tthe intercom hub state is not a JSON object")
elif "memory_locked" not in state:
    print("FAIL\tthe running hub does not report memory_locked (a binary from before issue 1401) -- deploy the current intercom-hub and restart it")
elif state["memory_locked"] is True:
    print("OK\tmemory locked (mlockall): the hub-mix thread never waits on a page fault")
else:
    print("FAIL\tmemory NOT locked (memory_locked=%s): under memory pressure hub-mix stalls in page faults (issue 1401) -- the unit needs LimitMEMLOCK=infinity, then systemctl restart intercom-hub; journalctl -u intercom-hub names the errno" % json.dumps(state["memory_locked"]))
' 2>&1 || true)"
  case "$row" in
    OK$'\t'*) ok "(intercom-hub) ${row#*$'\t'}" ;;
    FAIL$'\t'*) bad "(intercom-hub) ${row#*$'\t'}" ;;
    *) bad "(intercom-hub) grading the hub memory lock failed: ${row:-no output}" ;;
  esac
  return 0
}

# strih_intercom_hub_version_grade BASE_URL BOX [ROOT] [BIN] -> verify item 16's version + decode rows
# (issue 1467, issue 1487: graded against the pinned intercom release) through the caller's ok / note;
# never a FAIL there (the capability row at its end can be), always rc 0. 23.10.2026 the FOH console's 24-bit VBAN stream was dropped silently by a
# hub binary built before the 24-bit decode. So:
#   * the RUNNING hub's version (BASE_URL/api/version), else the version setup-strih recorded next to the
#     binary (BIN.version), against the pin (scripts/intercom-release.pin at ROOT, default the tree this
#     lib lives in): the same = a PASS, anything else = a NOTE with the reinstall line (setup keeps the
#     old binary as BIN.pre-<version>); nothing readable = a NOTE;
#   * a VBAN participant with decode_rejects > 0 on /api/state (a known stream the hub cannot decode)
#     = a NOTE naming the legs; an unreadable state adds nothing (the memory-lock row reports it).
# STRIH_HUB_VERSION_JSON_FILE / STRIH_HUB_DECODE_STATE_FILE read the JSON from files (the test seams).
strih_intercom_hub_version_grade() {
  local base="${1:?hub base url required}" box="${2:-<box>}"
  local root="${3:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
  local bin="${4:-/usr/local/bin/intercom-hub}" want="" tag vjson recorded="" sjson rows row tmp
  tag="$(strih_intercom_pin_tag "$root" 2>/dev/null || true)"
  want="${tag#v}"
  if [ -n "${STRIH_HUB_VERSION_JSON_FILE:-}" ]; then
    vjson="$(cat -- "$STRIH_HUB_VERSION_JSON_FILE" 2>/dev/null || true)"
  else
    vjson="$(curl -fsS --max-time 3 "${base}/api/version" 2>/dev/null || true)"
  fi
  [ -f "${bin}.version" ] && recorded="$(sed -n 's/^version=//p' "${bin}.version" 2>/dev/null | head -n 1 || true)"
  if [ -n "${STRIH_HUB_DECODE_STATE_FILE:-}" ]; then
    sjson="$(cat -- "$STRIH_HUB_DECODE_STATE_FILE" 2>/dev/null || true)"
  else
    sjson="$(curl -fsS --max-time 3 "${base}/api/state" 2>/dev/null || true)"
  fi
  # The two JSON answers go to python as FILES (an environment string is capped at 128 KB, issue 1467
  # review); python reads its program from the heredoc.
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/strih-hub-version.XXXXXX" 2>/dev/null)" || {
    note "(intercom-hub) the hub version is not graded: no temp dir"
    return 0
  }
  printf '%s' "$vjson" > "$tmp/version.json" 2>/dev/null || true
  printf '%s' "$sjson" > "$tmp/state.json" 2>/dev/null || true
  rows="$(python3 - "$want" "$recorded" "$bin" "$root" "$box" "$tmp/version.json" "$tmp/state.json" <<'PYHUBV' 2>&1 || true
import json, sys
want, recorded, binp, root, box, vfile, sfile = sys.argv[1:8]

def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

running = ""
try:
    running = str(load(vfile)["version"])
except Exception:
    running = ""
have, source = (running, "runs") if running else (recorded if recorded not in ("", "unknown") else "", "recorded")
if not have:
    print("NOTE\tthe hub version is not readable (no /api/version answer, no recorded %s.version) -- not graded against the pinned release %s" % (binp, want or "unknown"))
elif not want:
    print("NOTE\tthe hub %s %s, the pin scripts/intercom-release.pin is not readable" % (source, have))
elif have != want:
    verb = "runs" if source == "runs" else "is installed (recorded version, the hub does not answer)"
    print("NOTE\tthe hub %s %s, not the pinned release %s -- a VBAN format it cannot decode reads as a silent leg (issue 1467); reinstall: sudo %s/scripts/setup-strih.sh --box %s (step 13 installs the pinned release), then sudo systemctl restart intercom-hub"
          % (verb, have, want, root, box))
else:
    print("OK\thub %s %s, the pinned release" % ("runs" if source == "runs" else "recorded", have))

try:
    state = load(sfile)
    legs = [(p.get("name", "?"), int(p.get("decode_rejects") or 0)) for p in state.get("participants", [])
            if isinstance(p, dict)]
except Exception:
    legs = []
bad = ["%s=%d" % (n, c) for n, c in legs if c > 0]
if bad:
    print("NOTE\tdecode_rejects %s -- a known VBAN stream the hub cannot decode (its packets are dropped; journalctl -u intercom-hub names the stream, sender and reason, issue 1467)" % " ".join(bad))
PYHUBV
)"
  rm -rf -- "$tmp" 2>/dev/null || true
  while IFS= read -r row; do
    case "$row" in
      OK$'\t'*) ok "(intercom-hub) ${row#*$'\t'}" ;;
      NOTE$'\t'*) note "(intercom-hub) ${row#*$'\t'}" ;;
      '') ;;
      *) note "(intercom-hub) grading the hub version failed: ${row}" ;;
    esac
  done <<<"$rows"
  strih_intercom_hub_cap_grade "$bin"
  return 0
}

# strih_intercom_hub_cap_grade BIN -> verify item 16's capability row (issue 1485, ROZHODNUTE 6628785864):
# the hub's dstack device follows Dante PTP in process and binds UDP 319, so once the intercom pin carries
# STRIH_DANTE_PTP_FIRST_DSTACK (strih-dante-ptp.sh) the released unit must grant EXACTLY
# `AmbientCapabilities=CAP_NET_BIND_SERVICE` + `CapabilityBoundingSet=CAP_NET_BIND_SERVICE` and the binary no
# file capability (the unit is the one grant): missing, or any other capability, FAILs. Below the threshold
# a NOTE names the state. The dsync service stays the only writer of the system clock. Always rc 0.
# Seams: STRIH_HUB_AMBIENT_CAPS / STRIH_HUB_BOUNDING_CAPS (the unit's two properties, systemctl show).
strih_intercom_hub_cap_grade() {
  local bin="${1:-/usr/local/bin/intercom-hub}" file="" amb bnd want=cap_net_bind_service why="" state
  if command -v getcap >/dev/null 2>&1; then file="$(getcap "$bin" 2>/dev/null || true)"; fi
  amb="${STRIH_HUB_AMBIENT_CAPS-$(systemctl show -p AmbientCapabilities --value intercom-hub 2>/dev/null || true)}"
  bnd="${STRIH_HUB_BOUNDING_CAPS-$(systemctl show -p CapabilityBoundingSet --value intercom-hub 2>/dev/null || true)}"
  amb="$(printf '%s' "${amb,,}" | xargs 2>/dev/null || true)"; bnd="$(printf '%s' "${bnd,,}" | xargs 2>/dev/null || true)"
  [ "$amb" = "$want" ] || why="${why}AmbientCapabilities='${amb:-none}' "
  [ "$bnd" = "$want" ] || why="${why}CapabilityBoundingSet='${bnd:-none}' "
  [ -z "$file" ] || why="${why}a file capability on the binary (${file}) "
  state="AmbientCapabilities=${amb:-none}, CapabilityBoundingSet=$( [ "${#bnd}" -le 40 ] && printf '%s' "${bnd:-none}" || printf 'the full set' ), file: ${file:-none}"
  if ! strih_dante_ptp_pin_ready intercom; then
    note "(intercom-hub) capabilities not graded: the intercom pin's dstack $(v="$(strih_dante_ptp_pin_dstack intercom)"; printf '%s' "${v:-unreadable}") is below ${STRIH_DANTE_PTP_FIRST_DSTACK} (no in-process PTP follower yet); ${state}"
  elif [ -z "$why" ]; then
    ok "(intercom-hub) exactly CAP_NET_BIND_SERVICE (ambient + bounding set, no file capability): the dstack device binds UDP 319 for its in-process PTP follower"
  else
    bad "(intercom-hub) capabilities: ${why% } -- the unit must grant exactly AmbientCapabilities=CAP_NET_BIND_SERVICE + CapabilityBoundingSet=CAP_NET_BIND_SERVICE (the intercom release's unit; reinstall it with setup-strih.sh step 13)"
  fi
  return 0
}

# strih_intercom_hub_media_clock_grade -> verify item 16's `(intercom-dante) media clock` row on a box whose
# facts declare the hub's Dante device (`*-intercom=` in STRIH_DANTE_DEVICES): the last dstack `media clock
# source` line of the hub's CURRENT invocation's journal (strih-dante-ptp.sh); only those lines are kept
# (a weeks-long invocation is never held in a variable). A hub that is not running (no InvocationID) is a
# NOTE, never a second FAIL beside item 16's active row; a journal that cannot be read is its own row
# (FAIL once the intercom pin is READY), never read as "no line". Always rc 0.
# Seams: STRIH_HUB_JOURNAL_FILE (the journal text instead of journalctl), STRIH_HUB_INVOCATION_ID,
# STRIH_HUB_JOURNAL_EUID / STRIH_HUB_JOURNAL_GROUPS (the euid + groups the journal is read as: root or a
# member of systemd-journal / adm reads it; anyone else is named, never read as "no line").
strih_intercom_hub_media_clock_grade() {
  local devs inv text rc
  devs="$(strih_lx_dante_devices 2>/dev/null || true)"
  case " ${devs} " in *-intercom=*) ;; *) return 0 ;; esac
  if [ -n "${STRIH_HUB_JOURNAL_FILE:-}" ]; then
    text="$({ cat -- "$STRIH_HUB_JOURNAL_FILE"; printf '\nJOURNAL-RC %s\n' "$?"; } 2>/dev/null | LC_ALL=C grep -a -E 'media clock|^JOURNAL-RC ' || true)"
  else
    inv="${STRIH_HUB_INVOCATION_ID-$(systemctl show -p InvocationID --value intercom-hub 2>/dev/null || true)}"
    if [ -z "$inv" ]; then
      note "(intercom-dante) media clock: the hub is not running (no InvocationID), not graded"
      return 0
    fi
    if [ "${STRIH_HUB_JOURNAL_EUID:-$(id -u)}" != 0 ] \
         && ! [[ " ${STRIH_HUB_JOURNAL_GROUPS-$(id -nG 2>/dev/null || true)} " =~ \ (systemd-journal|adm)\  ]]; then
      # journalctl exits 0 with only a hint for a user who may not read the system journal
      if strih_dante_ptp_pin_ready intercom; then
        bad "(intercom-dante) media clock: the hub's journal is not readable as $(id -un) -- run verify-strih as root"
      else
        note "(intercom-dante) media clock: the hub's journal is not readable as $(id -un), and the intercom pin is below ${STRIH_DANTE_PTP_FIRST_DSTACK}"
      fi
      return 0
    fi
    text="$({ timeout 20 journalctl --no-pager -o cat "_SYSTEMD_INVOCATION_ID=${inv}"; printf '\nJOURNAL-RC %s\n' "$?"; } 2>/dev/null \
      | LC_ALL=C grep -a -E 'media clock|^JOURNAL-RC ' || true)"
  fi
  rc="$(printf '%s\n' "$text" | sed -n 's/^JOURNAL-RC //p' | tail -n 1)"
  if [ "${rc:-?}" != 0 ]; then
    if strih_dante_ptp_pin_ready intercom; then
      bad "(intercom-dante) media clock: the hub's journal could not be read (rc ${rc:-?}; journalctl as root, bounded 20 s) -- not graded"
    else
      note "(intercom-dante) media clock: the hub's journal could not be read (rc ${rc:-?}), and the intercom pin is below ${STRIH_DANTE_PTP_FIRST_DSTACK}"
    fi
    return 0
  fi
  # a here-string, never a pipe: the grader must run in THIS shell, or its `bad` counts in a subshell and
  # verify-strih ends ALL CLEAR under a FAIL row (4.11.2026; tests/python/test_verify_fail_counted_1485.py)
  strih_dante_media_clock_grade "(intercom-dante)" intercom <<<"$text"
}

# --- issue 1439: the stream role runs no intercom hub ------------------------------------------------
# Design revision 6338127636 (owner 22.10.2026: "naco tam je dalsia vrstva?"): on the stream role the
# console's VBAN program goes straight into the OBS obs-vban source, so setup-strih step 13 installs no
# hub there and moves a hub an earlier run left behind aside (never deleted: the files stay under
# STRIH_HUB_ASIDE_DIR/<UTC stamp>/<their absolute path>), and verify item 16 grades "no hub". The paths
# are seams for the tests (STRIH_HUB_UNIT_FILE / _DROPIN_DIR / _BIN / _CONFIG_DIR / _ASIDE_DIR).

# strih_intercom_hub_leftovers -> the hub files present on this box, one path per line (nothing = none).
strih_intercom_hub_leftovers() {
  local p
  for p in "${STRIH_HUB_UNIT_FILE:-/etc/systemd/system/intercom-hub.service}" \
           "${STRIH_HUB_DROPIN_DIR:-/etc/systemd/system/intercom-hub.service.d}" \
           "${STRIH_HUB_BIN:-/usr/local/bin/intercom-hub}" "${STRIH_HUB_CONFIG_DIR:-/etc/intercom-hub}"; do
    if [ -e "$p" ] || [ -L "$p" ]; then printf '%s\n' "$p"; fi
  done
}

# strih_intercom_hub_remove -> setup-strih step 13 on a box that runs no hub: stop + disable a running /
# enabled hub (BEFORE its unit file moves, so the WantedBy link goes with it), then move every hub file
# aside, then daemon-reload. Idempotent: a box without a hub prints one line and touches nothing. rc 1 +
# a stderr line when a stop / disable / move fails (nothing after it is done).
strih_intercom_hub_remove() {
  local aside="${STRIH_HUB_ASIDE_DIR:-/var/lib/camera-box/intercom-hub-removed}" stamp p dest moved=0 state
  # Every state with a job or a process is stopped, not only "active" (`is-active --quiet`): a restart
  # loop reads activating, and a hub still shutting down can hold the console's UDP port.
  state="$(systemctl is-active intercom-hub 2>/dev/null || true)"
  case "$state" in
    active|activating|reloading|deactivating)
      systemctl stop intercom-hub || { echo "strih-intercom-hub-unit: could not stop intercom-hub.service" >&2; return 1; }
      echo "  stopped intercom-hub.service (${state}; the stream role runs no hub, issue 1439)" ;;
  esac
  if systemctl is-enabled --quiet intercom-hub 2>/dev/null; then
    systemctl disable intercom-hub || { echo "strih-intercom-hub-unit: could not disable intercom-hub.service" >&2; return 1; }
    echo "  disabled intercom-hub.service"
  fi
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  while IFS= read -r p; do
    [ -n "$p" ] || continue
    dest="${aside%/}/${stamp}${p}"
    if ! { mkdir -p "$(dirname "$dest")" && mv -T -- "$p" "$dest"; }; then
      echo "strih-intercom-hub-unit: could not move ${p} aside to ${dest}" >&2; return 1
    fi
    echo "  moved ${p} aside to ${dest}"
    moved=1
  done < <(strih_intercom_hub_leftovers)
  if [ "$moved" = 1 ]; then
    systemctl daemon-reload || { echo "strih-intercom-hub-unit: daemon-reload failed after moving the hub aside" >&2; return 1; }
  else
    echo "  no intercom hub on this box -- nothing to remove"
  fi
  return 0
}

# strih_intercom_hub_absent_grade WHY -> verify item 16 on a box that runs no hub (WHY = the step gate's
# reason) through the caller's ok / bad: PASS when no hub file is left and the unit is not running, FAIL
# naming what is left (a running hub keeps the console's UDP port from the OBS vban source). Always rc 0.
strih_intercom_hub_absent_grade() {
  local why="${1-}" left state
  left="$(strih_intercom_hub_leftovers | tr '\n' ' ')"
  state="$(systemctl is-active intercom-hub 2>/dev/null || true)"
  case "$state" in active|activating|reloading|deactivating) left="${left}(intercom-hub.service ${state}) " ;; esac
  if [ -z "$left" ]; then
    ok "(intercom-hub) no intercom hub on this box (${why})"
  else
    bad "(intercom-hub) this box runs no hub (${why}), but ${left% } is still there -- re-run setup-strih.sh step 13, then restart OBS (issue 1439)"
  fi
  return 0
}

# strih_intercom_hub_dante_rx_grade URL -> verify-strih item 16's `(intercom-dante)` row on a box whose
# hub carries a Dante device (STRIH_DANTE_DEVICES names `<box>-intercom`, issue 1485), through the
# caller's ok / bad / note. Reads /api/state twice STRIH_HUB_DANTE_WAIT_S (3) apart: every declared RX
# channel of the hub's dlink participant must be `connected` and its `written` must grow (intercom 1.9.9's
# participants[].dlink.rx[]; the intercom project's own grade). A connected channel that writes nothing
# is the "flow is lost" case of 3.11.2026. Seams: STRIH_HUB_DANTE_STATE_FILE1/2. Always rc 0.
strih_intercom_hub_dante_rx_grade() {
  local url="${1:?hub state url required}" devs j1 j2 row
  devs="$(strih_lx_dante_devices 2>/dev/null || true)"
  case " ${devs} " in *-intercom=*) ;; *) return 0 ;; esac
  if [ -n "${STRIH_HUB_DANTE_STATE_FILE1:-}" ]; then
    j1="$(cat -- "$STRIH_HUB_DANTE_STATE_FILE1" 2>/dev/null || true)"
    j2="$(cat -- "${STRIH_HUB_DANTE_STATE_FILE2:-}" 2>/dev/null || true)"
  else
    j1="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"
    sleep "${STRIH_HUB_DANTE_WAIT_S:-3}"
    j2="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"
  fi
  if [ -z "$j1" ] || [ -z "$j2" ]; then
    bad "(intercom-dante) the hub state at ${url} is not readable twice -- the Dante channels cannot be graded"
    return 0
  fi
  row="$(python3 -c '
import json, sys
def rx(text):
    s = json.loads(text)
    for p in s.get("participants", []):
        d = p.get("dlink")
        if isinstance(d, dict):
            return p.get("name"), d.get("rx")
    return None, None
try:
    n, a = rx(sys.argv[1]); _, b = rx(sys.argv[2])
except Exception as e:
    print("FAIL\tthe hub state is not JSON (%s)" % e); sys.exit(0)
if n is None:
    print("FAIL\tthe hub has no dlink participant although the box declares a hub Dante device"); sys.exit(0)
if not isinstance(a, list) or not isinstance(b, list) or not b:
    print("FAIL\t%s carries no per-channel rx[] (a hub before intercom 1.9.9) -- deploy the pinned hub" % n); sys.exit(0)
before = {c.get("rx"): c for c in a if isinstance(c, dict)}
bad, good = [], []
for c in b:
    k = c.get("rx"); w = c.get("written"); w0 = before.get(k, {}).get("written")
    tag = "rx%s %s/%s" % (k, c.get("tx_device"), c.get("tx_channel"))
    if c.get("state") != "connected":
        bad.append("%s state=%s" % (tag, c.get("state")))
    elif not isinstance(w, int) or not isinstance(w0, int) or w <= w0:
        bad.append("%s connected but written did not grow (%s -> %s): the flow is lost" % (tag, w0, w))
    else:
        good.append("rx%s" % k)
if bad:
    print("FAIL\t%s: %s" % (n, "; ".join(bad)))
else:
    print("PASS\t%s: %d channel(s) connected, written growing (%s)" % (n, len(good), ", ".join(good)))
' "$j1" "$j2" 2>/dev/null || true)"
  case "$row" in
    PASS$'\t'*) ok "(intercom-dante) ${row#PASS$'\t'}" ;;
    FAIL$'\t'*) bad "(intercom-dante) ${row#FAIL$'\t'}" ;;
    *) bad "(intercom-dante) the Dante channel grade printed nothing" ;;
  esac
}

# strih_intercom_hub_headset_grade URL -> the `(intercom-headset)` rows (issue 1539) off the hub's level
# page (`/api/levels`, loopback only): `cameras[].headset`, what each camera's box reports it really
# plays (intercom issue 53). Silent while fed, a test tone not heard or an unknown state FAILs and names
# the camera; a camera that does not report (switched off, or an in-program intercom) is a note, never a
# pass. It starts no tone. A loose jack stays invisible to it. Seam: STRIH_HUB_LEVELS_FILE. Always rc 0.
strih_intercom_hub_headset_grade() {
  local url="${1:?hub levels url required}" doc rows row
  if [ -n "${STRIH_HUB_LEVELS_FILE:-}" ]; then doc="$(cat -- "$STRIH_HUB_LEVELS_FILE" 2>/dev/null || true)"
  else doc="$(curl -fsS --max-time 3 "$url" 2>/dev/null || true)"; fi
  rows="$(python3 -c '
import json, sys
try:
    cams = [(c["name"], c["headset"]["state"], (c["headset"].get("tone") or {}).get("result")) for c in json.loads(sys.argv[1])["cameras"]]
    assert cams
except Exception as e:
    print("FAIL\tthe hub gives no headset proof (%s)" % type(e).__name__); sys.exit(0)
bad, good, off = [], [], []
for name, state, tone in cams:
    if state in ("no_proof", "reports_stopped", "gone"):
        off.append("%s %s" % (name, state))
    elif state != "ok":
        bad.append("%s %s" % (name, state))
    elif tone in ("not_heard", "no_report"):
        bad.append("%s test tone %s" % (name, tone))
    else:
        good.append(name + (" (test tone heard)" if tone == "heard" else ""))
if bad: print("FAIL\tthe headset does not play: " + ", ".join(bad))
if good: print("PASS\tthe headset path works on " + ", ".join(good))
if off: print("NOTE\tno headset report (the camera is off, its intercom service is stopped, or its intercom runs in camera-box): " + ", ".join(off))
' "$doc" 2>/dev/null || true)"
  [ -n "$rows" ] || rows=$'FAIL\tthe headset grade printed nothing'
  while IFS= read -r row; do
    case "$row" in
      PASS$'\t'*) ok "(intercom-headset) ${row#PASS$'\t'}" ;;
      NOTE$'\t'*) note "(intercom-headset) ${row#NOTE$'\t'}" ;;
      *) bad "(intercom-headset) ${row#FAIL$'\t'}" ;;
    esac
  done <<<"$rows"
}

# issue 1579 (intercom#69, 7.12.2026): hub >= v1.9.50 answers every PUT /api/config with 403 unless
# /etc/intercom-hub/site.toml names the controllers allowed to write it = dcontroller's server, the venue
# companion PC (the box fact STRIH_COMPANION_HOST). The file is kept out of the public intercom repo.
# strih_intercom_hub_site_text CTRL -> the file; nothing + rc 1 unless CTRL is a dotted IPv4 address.
strih_intercom_hub_site_text() {
  local ctrl="${1-}" LC_ALL=C d='0123456789'
  [[ $ctrl =~ ^[$d]{1,3}\.[$d]{1,3}\.[$d]{1,3}\.[$d]{1,3}$ ]] || { echo "hub site.toml: controller '${ctrl}' is not an IPv4 address" >&2; return 1; }
  printf '[control]\ncontrollers = ["%s"]\n' "$ctrl"
}

# strih_intercom_hub_site_install CTRL [DST] [OWNER] -> setup-strih step 13: DST (default
# /etc/intercom-hub/site.toml) 0644 through the compare-then-rewrite install. rc 1 on a bad CTRL or a failed write.
strih_intercom_hub_site_install() {
  local ctrl="${1-}" dst="${2:-/etc/intercom-hub/site.toml}" owner="${3:-root:root}"
  obs_box_write_if_changed_rendered "$dst" 0644 "$owner" "hub site.toml" strih_intercom_hub_site_text "$ctrl" || return 1
}

# strih_intercom_hub_site_grade CTRL [DST] -> verify item 16's row through the caller's ok / bad: DST
# byte-identical to the render for CTRL. Always rc 0.
strih_intercom_hub_site_grade() {
  local ctrl="${1-}" dst="${2:-/etc/intercom-hub/site.toml}" want have
  if ! want="$(strih_intercom_hub_site_text "$ctrl" 2>/dev/null && printf x)"; then
    bad "(hub-site) no controller to grade ${dst} against (STRIH_COMPANION_HOST '${ctrl}')"; return 0
  fi
  if [ ! -f "$dst" ]; then
    bad "(hub-site) ${dst} missing -- every PUT /api/config from dcontroller gets 403 (issue 1579): setup-strih.sh step 13"; return 0
  fi
  have="$(cat -- "$dst" 2>/dev/null && printf x)" || have=""
  if [ "$have" = "$want" ]; then ok "(hub-site) ${dst} names the controller ${ctrl}"
  else bad "(hub-site) ${dst} does not name exactly the controller ${ctrl} (issue 1579): setup-strih.sh step 13"; fi
  return 0
}
