#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + three constants only) -- sourcing runs in the
# CALLER's shell (rig-mode.sh, recording-e2e.sh, both `set -euo pipefail`), so strict mode here would
# leak into it. Every public function is safe as a bare statement under errexit.
#
# scripts/lib/rig-pin-conformance.sh -- issue 1588 (owner 10.12.2026): the ONE rig pin conformance gate.
# Every pinned rig app on every rig box that answers, against its pin, plus every strih `Cam N` scene on
# a live camera source. The decision is scripts/rig_pin_conformance.py (pure, pytest); this lib renders
# the pins on dev1 from THIS checkout and reads the boxes.
#
# WHY: on 10.12.2026 cam2/cam5 ran camera-box 1.8.25, cam5's relay and the strih shading service sat off
# their pins and Cam 2 / Cam 5 showed a JPEG XS input nothing sent to, while every gate read green: each
# one derives its boxes from CAMERA_ACTIVE_SET (the layout said cam2/cam5 were not there) and none read
# the relay / intercom / service pins or a scene's sender before an event.
#
# Which boxes: EVERY camera camera_resolve knows (`_cambox_intercom_known`, never CAMERA_ACTIVE_SET),
# dialed at its camera_resolve address, plus the strih + stream the caller names (a fact file of that
# role must declare the address). One box that does not answer is a NOTE when it is outside the layout
# (the strih fact file's STRIH_CAMERAS + the caller's CAMERA_ACTIVE_SET), a FAIL inside it, a NOTE when
# CAMBOX_OFFLINE_ACK / rig-fleet.txt acks it. The same rule covers the scenes: a `Cam N` scene with no
# delivering camera source FAILs, unless camN is such a NOTE box (not at this venue).
#
# The pins (every one read through its existing reader, never a second copy):
#   camera-box        origin/main's capture-release.pin version OR this checkout's (the run's candidate: the E2E
#                     aligns the measured set to it) -- the issue-875 gate's accepted pair
#   dsync             dantesync_install_pinned_version (DANTESYNC_VERSION_PIN, dantesync-version-gate.sh)
#   bkshading-relay   shading_pin_version_for_box <camN> (scripts/shading-release-boxes.txt -> a pin file)
#   intercom-cambox   only on a camera whose CAMERA_INTERCOM_MODES line is `service`:
#                     cambox_intercom_build_for (the release tag, or the declared test build's commit)
#   bkshading-service the strih: shading_pin_version_for_box <strih fact box>
#
# issue 1592: the same read carries each camera's own :8896/video.json, so every camera of the layout is
# also graded on its INPUT (1920x1080 @ 60, a fresh capture window, not black): the 12.12.2026 cam4 ran on
# its Teradek receiver's 720p25 and cam1 / cam3 went black, and no gate read the input.
#
# The reads: ONE ssh per box (rig_pin_read_cmd, `--version` of each program, no service touched), in
# parallel, each bounded by RIG_PIN_SSH_TIMEOUT (20 s); sshpass outermost so a test's PATH stub stays in
# front. The scene facet: event_jxs_windows_json (the EVENT contract's bounded strih log tail) for the
# JPEG XS receive counters + one obs-websocket read of the scenes (rig_pin_conformance.py scenes). A
# scene FAIL that may heal by itself (a JPEG XS input whose camera-box just restarted, e.g. after the
# E2E's parity align) re-reads the counters RIG_PIN_SCENE_TRIES times (3), RIG_PIN_SCENE_WAIT_S (10 s)
# apart; any other FAIL is final at once.
#
# Public API:
#   rig_pin_conformance_gate HERE CAM_PW STRIH STRIH_USER STRIH_PW STREAM STREAM_USER STREAM_PW [OBS_PW]
#       -> the rows; rc 0 = every row PASS / NOTE, 1 = a FAIL. Never exits the caller.
#   rig_pin_conformance_event_check HERE -> rig-mode EVENT: runs the gate with rig-mode's names and, on
#       a FAIL, sets EVENT_ASSERT_PASS=1 and puts one Slovak line on top of the Discord confirmation.
# Seams (tests): RIG_PIN_CAMERA_BOX_ACCEPT (the accepted camera-box versions), RIG_PIN_SCENE_FACTS (a
# gathered scene-facts JSON instead of the obs-websocket read), STRIH_BOXES_DIR (the fact files).

_RPC_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/capture-release.sh
. "$_RPC_LIB/capture-release.sh"
RIG_PIN_SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5)
# The home strih: camera-set.sh's default measured set and camera_resolve's addresses are this box's rig.
RIG_PIN_HOME_STRIH="strih-snv"

# rig_pin_read_cmd -> the remote bash text: `camera-box=`, `relay=`, `root=` (bkshading_relay_versions_cmd,
# reused: the installed binaries), `dsync=` (dsync, else the pre-rename dantesync binary), `intercom-cambox=`
# (each the installed program's first --version line, `absent` when it is not installed, `unreadable` when
# it answers nothing), `bkshading-service=` (the RUNNING service's 127.0.0.1:8770/api/version first, its
# top-level "version" key read with json as verify item 31 reads it, else the installed binary), `video=`
# (issue 1592: the box's own camera-box counter page 127.0.0.1:8896/video.json on ONE line, `unreadable`
# when it answers nothing, `no-curl` without curl; only a camera's is graded, by rig_pin_conformance.py
# grade_input -- read inside this ssh, so the input costs no second login), then `END`. Every statement
# ends with `;`.
rig_pin_read_cmd() {
  # shellcheck source=scripts/lib/bkshading-relay-version.sh
  ( . "$_RPC_LIB/bkshading-relay-version.sh" && bkshading_relay_versions_cmd )
  # shellcheck disable=SC2016  # every $ here expands on the box
  printf '%s\n' \
    'd=absent; for b in dsync dantesync; do if command -v "$b" >/dev/null 2>&1; then d=$(timeout 10 "$b" --version 2>/dev/null | tail -n 1) || d=""; [ -n "$d" ] || d=unreadable; break; fi; done; echo "dsync=$d";' \
    'i=absent; if [ -e /usr/local/bin/intercom-cambox ]; then i=$(timeout 10 /usr/local/bin/intercom-cambox --version 2>/dev/null | head -n 1) || i=""; [ -n "$i" ] || i=unreadable; fi; echo "intercom-cambox=$i";' \
    's=absent; v=""; if command -v curl >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then v=$(curl -fsS --max-time 3 http://127.0.0.1:8770/api/version 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); v=d.get(\"version\") if isinstance(d,dict) else None; print(v if isinstance(v,str) else \"\")" 2>/dev/null) || v=""; fi; if [ -n "$v" ]; then s="bkshading $v"; elif [ -e /opt/bkshading/bkshading ]; then s=$(timeout 10 /opt/bkshading/bkshading --version 2>/dev/null | head -n 1) || s=""; [ -n "$s" ] || s=unreadable; fi; echo "bkshading-service=$s";' \
    'vj=no-curl; if command -v curl >/dev/null 2>&1; then vj=$(curl -fsS --max-time 3 http://127.0.0.1:8896/video.json 2>/dev/null | tr -d "\r\n") || vj=""; [ -n "$vj" ] || vj=unreadable; fi; echo "video=$vj";' \
    'echo END;'
}

# rig_pin_fact_box ROLE HOST -> the fact box (strih-snv) whose STRIH_ROLE is ROLE and whose STRIH_IP or
# STRIH_HOSTNAME is HOST (a `.lan` suffix ignored); nothing when no fact file declares it.
rig_pin_fact_box() {
  local role="${1-}" host="${2-}"
  (
    set +e +f
    # shellcheck source=scripts/lib/strih-box-facts.sh
    . "$_RPC_LIB/strih-box-facts.sh" || exit 0
    h="${host%.lan}"
    while IFS= read -r b; do
      parsed="$(strih_box_parse_file "$(strih_box_dir)/${b}.env" 2>/dev/null)" || continue
      case $'\n'"$parsed"$'\n' in *$'\nSTRIH_ROLE='"$role"$'\n'*) ;; *) continue ;; esac
      case $'\n'"$parsed"$'\n' in
        *$'\nSTRIH_IP='"$host"$'\n'* | *$'\nSTRIH_HOSTNAME='"$h"$'\n'*) printf '%s\n' "$b"; exit 0 ;;
      esac
    done < <(strih_box_known 2>/dev/null)
  )
}

# _rig_pin_emit APP CMD... -> `expect<TAB>APP<TAB>v` per word CMD prints, or ONE `error<TAB>APP<TAB>why`
# when it fails or prints nothing (fail-closed: an unreadable pin FAILs the app, never skips it).
_rig_pin_emit() {
  local app="$1" out err rc=0
  shift
  err="$(mktemp)" || { printf 'error\t%s\tno temp file\n' "$app"; return 0; }
  out="$("$@" 2>"$err")" || rc=$?
  if [ "$rc" -ne 0 ] || [ -z "${out//[[:space:]]/}" ]; then
    printf 'error\t%s\t%s\n' "$app" "$(tr '\t\n' '  ' <"$err" | cut -c1-200)"
  else
    local w
    for w in $out; do printf 'expect\t%s\t%s\n' "$app" "$w"; done
  fi
  rm -f -- "$err"
}

# _rig_pin_camera_box_accept ROOT -> the accepted camera-box builds, X.Y.Z+g<commit> as `vcapture --version`
# prints them (issue 1593: the number alone let a dev build of the same version pass): origin/main's capture
# pin and this checkout's pin (deduplicated); nothing when neither reads.
_rig_pin_camera_box_accept() {
  if [ -n "${RIG_PIN_CAMERA_BOX_ACCEPT:-}" ]; then printf '%s\n' "$RIG_PIN_CAMERA_BOX_ACCEPT"; return 0; fi
  local root="$1" main cand
  main="$(capture_release_expected_of_text "$(git -C "$root" show "origin/main:${CAPTURE_RELEASE_PIN}" 2>/dev/null || true)")"
  cand="$(capture_release_expected "$root" 2>/dev/null || true)"
  if [ -n "$main" ] && [ "$main" != "$cand" ]; then printf '%s %s\n' "$main" "$cand"; else printf '%s\n' "$cand"; fi
}

# _rig_pin_intercom_expect ROOT CAMERA -> the intercom-cambox lines for CAMERA: nothing unless its
# declared mode is `service`; then `release X.Y.Z` or `commit <sha>`; an unreadable mode / build = error.
_rig_pin_intercom_expect() {
  local root="$1" cam="$2" mode build kind a b
  if ! mode="$(cambox_intercom_mode "$cam" 2>&1)"; then
    printf 'error\tintercom-cambox\t%s\n' "$(printf '%s' "$mode" | tr '\t\n' '  ' | cut -c1-200)"
    return 0
  fi
  [ "$mode" = service ] || return 0
  if ! build="$(cambox_intercom_build_for "$root" "$cam" 2>&1)"; then
    printf 'error\tintercom-cambox\t%s\n' "$(printf '%s' "$build" | tr '\t\n' '  ' | cut -c1-200)"
    return 0
  fi
  read -r kind a b _ <<<"$build"
  case "$kind" in
    release) printf 'expect\tintercom-cambox\trelease %s\n' "${a#v}" ;;
    test) printf 'expect\tintercom-cambox\tcommit %s\n' "$b" ;;
    *) printf 'error\tintercom-cambox\tan unknown build line: %s\n' "$build" ;;
  esac
}

# rig_pin_plan DIR STRIH STREAM -> one DIR/<NN>-<box>.plan per box (scripts/rig_pin_conformance.py
# parse_plan). Everything is rendered in a subshell, so no lib it sources and no variable it sets reaches
# the caller.
rig_pin_plan() {
  local dir="${1:?plan dir required}" strih="${2-}" stream="${3-}" caller_set="${CAMERA_ACTIVE_SET-}"
  local caller_ack="${CAMBOX_OFFLINE_ACK-}" caller_exclude="${CAMERA_MEASURE_EXCLUDE-}"
  (
    set +e +f
    root="$(cd "$_RPC_LIB/../.." && pwd)"
    # shellcheck source=scripts/lib/shading-release.sh
    . "$_RPC_LIB/shading-release.sh"
    # shellcheck source=scripts/lib/cambox-intercom-release.sh
    . "$_RPC_LIB/cambox-intercom-release.sh"
    # shellcheck source=scripts/lib/dantesync-install.sh
    . "$_RPC_LIB/dantesync-install.sh"
    # shellcheck source=scripts/lib/cambox-offline-ack.sh
    . "$_RPC_LIB/cambox-offline-ack.sh"
    CAMBOX_OFFLINE_ACK="$(cambox_offline_ack_effective "$caller_ack" "$root/rig-fleet.txt")"
    cams="$(_cambox_intercom_known 2>/dev/null)"
    # shellcheck disable=SC2034  # read by camera-set.sh: a given set prints no NOTE
    CAMERA_ACTIVE_SET=cam2
    unset CAMERA_MEASURE_EXCLUDE
    # shellcheck source=scripts/camera-set.sh
    . "$root/scripts/camera-set.sh" >/dev/null 2>&1
    layout=" $(_camera_set_home_cameras 2>/dev/null) ${caller_set} "
    cb="$(_rig_pin_camera_box_accept "$root")"
    n=10
    for c in $cams; do
      ip="$(camera_resolve "$c" >/dev/null 2>&1 && printf '%s' "$CAMERA_IP")"
      {
        printf 'name\t%s\nrole\tcambox\ndial\t%s\n' "$c" "$ip"
        case "$layout" in *" $c "*) printf 'layout\t1\n' ;; *) printf 'layout\t0\n' ;; esac
        r="$(cambox_offline_ack_reason "$c")"
        [ -z "$r" ] || printf 'ack\t%s\n' "$r"
        # issue 1592: a camera the caller took out of measurement (issue 1547, no picture): its input is a NOTE
        case " $caller_exclude " in *" $c "*) printf 'excluded\tCAMERA_MEASURE_EXCLUDE\n' ;; esac
        _rig_pin_emit camera-box printf '%s' "$cb"
        _rig_pin_emit dsync dantesync_install_pinned_version
        _rig_pin_emit bkshading-relay shading_pin_version_for_box "$root" "$c"
        _rig_pin_intercom_expect "$root" "$c"
      } >"$dir/${n}-${c}.plan"
      n=$((n + 1))
    done
    for rb in "strih|$strih" "stream|$stream"; do
      role="${rb%%|*}" host="${rb#*|}"
      if [ -z "$host" ]; then
        printf 'name\t%s\nrole\t%s\nlayout\t1\nerror\tdsync\tno %s address was given\n' "$role" "$role" "$role" \
          >"$dir/${n}-${role}.plan"
        n=$((n + 1))
        continue
      fi
      box="$(rig_pin_fact_box "$role" "$host")"
      {
        printf 'name\t%s\nrole\t%s\nlayout\t1\n' "${box:-$role}" "$role"
        if [ -z "$box" ]; then
          printf 'error\tdsync\tno fact file in scripts/strih-boxes declares the %s box %s\n' "$role" "$host"
        else
          printf 'dial\t%s\n' "$host"
          _rig_pin_emit dsync dantesync_install_pinned_version
          [ "$role" != strih ] || _rig_pin_emit bkshading-service shading_pin_version_for_box "$root" "$box"
        fi
      } >"$dir/${n}-${role}.plan"
      n=$((n + 1))
    done
  )
}

# rig_pin_reads DIR CAM_PW STRIH_USER STRIH_PW STREAM_USER STREAM_PW -> DIR/<NN>-<box>.read for every
# plan with a dial address (empty when the box did not answer), all boxes at once.
rig_pin_reads() {
  local dir="$1" campw="$2" su="$3" sp="$4" tu="$5" tp="$6" cmd f k v role host user pw
  local -a pids=()
  cmd="$(rig_pin_read_cmd)"
  for f in "$dir"/*.plan; do
    [ -e "$f" ] || continue
    role="" host=""
    while IFS=$'\t' read -r k v; do
      case "$k" in role) role="$v" ;; dial) host="$v" ;; esac
    done <"$f"
    [ -n "$host" ] || continue
    case "$role" in
      cambox) user=root pw="$campw" ;;
      strih) user="$su" pw="$sp" ;;
      *) user="$tu" pw="$tp" ;;
    esac
    (sshpass -p "$pw" timeout "${RIG_PIN_SSH_TIMEOUT:-20}" ssh -n "${RIG_PIN_SSH_OPTS[@]}" "${user}@${host}" "$cmd" \
      >"${f%.plan}.read" 2>/dev/null || true) &
    pids+=("$!")
  done
  for k in "${pids[@]}"; do wait "$k" || true; done
}

# _rig_pin_count VALUE DEFAULT -> VALUE when it is a whole number (read base 10), else DEFAULT.
_rig_pin_count() {
  case "${1-}" in
    '' | *[!0123456789]*) printf '%s' "$2" ;;
    *) printf '%s' "$((10#$1))" ;;
  esac
}

# rig_pin_scenes HERE DIR STRIH STRIH_USER STRIH_PW OBS_PW -> the scene rows of the last read; rc 0 = no
# FAIL. Re-reads the JPEG XS counters while the only FAILs are inputs whose sender has not delivered a
# window yet (the grade's exit 3), at most RIG_PIN_SCENE_TRIES reads; the scenes are read over
# obs-websocket once. Each grade (with its obs-websocket read) is bounded by RIG_PIN_SCENE_READ_TIMEOUT
# (90 s; each request waits at most 10 s): a read that does not finish is a FAIL row.
rig_pin_scenes() {
  local here="$1" dir="$2" strih="$3" su="$4" sp="$5" obspw="${6-}" tries wait bound try rc=1 out=""
  local -a src
  local vsw=0
  # issue 1676: where vswitcher cuts, the OBS of the strih is off; its cameras are read from vswitcher's page
  # shellcheck source=scripts/lib/vswitcher-chosen.sh
  if [ -z "${RIG_PIN_SCENE_FACTS:-}" ] && ( . "$_RPC_LIB/vswitcher-chosen.sh" && vswitcher_chosen "$strih" "$su" "$sp" ); then vsw=1; fi
  tries="$(_rig_pin_count "${RIG_PIN_SCENE_TRIES-}" 3)"
  wait="$(_rig_pin_count "${RIG_PIN_SCENE_WAIT_S-}" 10)"
  bound="$(_rig_pin_count "${RIG_PIN_SCENE_READ_TIMEOUT-}" 90)"
  [ "$bound" -ge 1 ] || bound=90
  [ "$tries" -ge 1 ] || tries=1
  for ((try = 1; try <= tries; try++)); do
    if [ "$vsw" = 1 ]; then
      rc=0
      sshpass -p "$sp" timeout "${RIG_PIN_SSH_TIMEOUT:-20}" ssh -n "${RIG_PIN_SSH_OPTS[@]}" "${su}@${strih}" \
        'curl -s -m 5 http://127.0.0.1:8780/api/v1/cameras' >"$dir/vswitcher.json" 2>/dev/null || true
      out="$(python3 "$here/rig_pin_conformance.py" scenes --plans-dir "$dir" --vswitcher-file "$dir/vswitcher.json")" || rc=$?
      [ "$rc" -eq 3 ] && [ "$try" -lt "$tries" ] || break
      echo "[pin] vswitcher does not get every camera yet (read $try of $tries) -- its capture program may be starting, re-reading in ${wait} s"
      sleep "$wait"
      continue
    fi
    # shellcheck source=/dev/null  # scripts/lib/event-jxs-facet.sh, linted on its own: following it pulls the
    # strih-jxs-provision closure into this lib's analysis (issue 1395 memory bound)
    ( . "$_RPC_LIB/event-jxs-facet.sh" && event_jxs_windows_json "$su" "$sp" strih "$strih" ) >"$dir/jxs.json" 2>/dev/null \
      || printf '{"strih": null}\n' >"$dir/jxs.json"
    if [ -n "${RIG_PIN_SCENE_FACTS:-}" ]; then
      src=(--facts-file "$RIG_PIN_SCENE_FACTS")
    elif [ -s "$dir/scenes.json" ]; then
      src=(--facts-file "$dir/scenes.json")
    else
      src=(--host "$strih" --facts-out "$dir/scenes.json")
    fi
    rc=0
    out="$(OBS_PASSWORD="$obspw" timeout "$bound" python3 "$here/rig_pin_conformance.py" scenes "${src[@]}" \
      --plans-dir "$dir" --jxs-facet "$dir/jxs.json")" || rc=$?
    if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then
      out="FAIL (scene) strih / scenes: the strih OBS scene read did not finish within ${bound} s"
      break
    fi
    [ "$rc" -eq 3 ] && [ "$try" -lt "$tries" ] || break
    echo "[pin] a JPEG XS camera scene has no frames yet (read $try of $tries) -- its sender may be starting, re-reading in ${wait} s"
    sleep "$wait"
  done
  printf '%s\n' "$out"
  [ "$rc" -eq 0 ]
}

# rig_pin_conformance_gate HERE CAM_PW STRIH STRIH_USER STRIH_PW STREAM STREAM_USER STREAM_PW [OBS_PW]
rig_pin_conformance_gate() {
  local here="${1:-$_RPC_LIB/..}" campw="${2-}" strih="${3-}" su="${4-}" sp="${5-}" stream="${6-}"
  local tu="${7-}" tp="${8-}" obspw="${9-}" dir rc=0 rc2=0
  echo "[pin] issue 1588: rig pin conformance -- every pinned app on every rig box that answers (every cambox camera_resolve knows + strih ${strih:-?} + stream ${stream:-?}) and every strih Cam N scene on a live camera source"
  local box
  box="$(rig_pin_fact_box strih "$strih")"
  if [ -n "$strih" ] && [ -n "$box" ] && [ "$box" != "$RIG_PIN_HOME_STRIH" ]; then
    echo "FAIL (pin) ${box} / gate: this gate reads the home rig's cameras at their ${RIG_PIN_HOME_STRIH} addresses (camera_resolve); the strih passed (${strih}) is ${box} -- not graded"
    echo "[pin] FAIL: the rig is NOT verified on its pins -- issue 1588"
    return 1
  fi
  if ! dir="$(mktemp -d "${TMPDIR:-/tmp}/rig-pin.XXXXXX")"; then
    echo "FAIL (pin) - / gate: no temp directory -- the rig pins are unverified"
    return 1
  fi
  rig_pin_plan "$dir" "$strih" "$stream" || true
  # issue 1592: a camera input with no capture window yet / a page that does not answer (a camera-box that
  # is starting: the E2E's parity align may have just restarted it) / a black picture (the painter align
  # blanks the filmed monitor while it swaps the painter) is the python's exit 3 -- re-read the boxes like
  # the scenes, at most RIG_PIN_SCENE_TRIES reads RIG_PIN_SCENE_WAIT_S apart.
  local tries wait try out_boxes=""
  tries="$(_rig_pin_count "${RIG_PIN_SCENE_TRIES-}" 3)"
  wait="$(_rig_pin_count "${RIG_PIN_SCENE_WAIT_S-}" 10)"
  [ "$tries" -ge 1 ] || tries=1
  for ((try = 1; try <= tries; try++)); do
    rig_pin_reads "$dir" "$campw" "$su" "$sp" "$tu" "$tp" || true
    rc=0
    out_boxes="$(python3 "$here/rig_pin_conformance.py" boxes --dir "$dir")" || rc=$?
    [ "$rc" -eq 3 ] && [ "$try" -lt "$tries" ] || break
    echo "[pin] a camera input is not settled yet (read $try of $tries): no capture window, or a black picture while camera-box or the painter restarts -- re-reading in ${wait} s"
    sleep "$wait"
  done
  printf '%s\n' "$out_boxes"
  rig_pin_scenes "$here" "$dir" "$strih" "$su" "$sp" "$obspw" || rc2=$?
  rm -rf -- "$dir"
  if [ "$rc" -eq 0 ] && [ "$rc2" -eq 0 ]; then
    echo "[pin] PASS: every answering rig box carries its pinned apps, every Cam N scene of the layout shows a live camera source, and every layout camera's input reads 1920x1080 @ 60, not black"
    return 0
  fi
  echo "[pin] FAIL: the rig is NOT ready (see the FAIL rows above: a box / app off its pin, a Cam N scene of the layout without a live camera source, or a layout camera's input off 1920x1080 @ 60 / black) -- issues 1588 + 1592"
  return 1
}

# rig_pin_conformance_event_check HERE -> the EVENT switch's call (rig-mode.sh, inside the EVENT-assert
# phase, after the contract's own verdict): a FAIL fails the EVENT switch (EVENT_ASSERT_PASS=1) and puts
# one Slovak line ON TOP of the owner's Discord confirmation. PASS or FAIL, the black scenes of cameras
# that answer outside the layout get one line at the END (ROZHODNUTE 11.12.2026: noted, never failed, but
# a wrong layout must be visible). Always returns 0.
rig_pin_conformance_event_check() {
  local here="${1:-$_RPC_LIB/..}" out rc=0 note="" layout=""
  out="$(rig_pin_conformance_gate "$here" "${CAM_PW:-newlevel}" "${STRIH_IP-}" "${STRIH_LX_USER:-newlevel}" \
    "${STRIH_LX_PW:-newlevel}" "${STREAM_IP-}" "${STREAM_USER:-newlevel}" "${STREAM_PW:-newlevel}" \
    "${OBS_WS_PASSWORD:-}")" || rc=$?
  printf '%s\n' "$out"
  layout="$(printf '%s\n' "$out" | python3 "$here/rig_pin_conformance.py" layout 2>/dev/null)" || layout=""
  if [ -n "$layout" ] && declare -F event_mode_discord_note_add >/dev/null; then
    event_mode_discord_note_add "${EVENT_ASSERT_DISCORD_MSG_PATH:-}" "$layout" end || true
  fi
  [ "$rc" -ne 0 ] || return 0
  # shellcheck disable=SC2034  # the EVENT verdict rig-mode.sh folds into its exit
  EVENT_ASSERT_PASS=1
  echo "WARNING issue 1588: the rig pin conformance gate FAILED (the FAIL rows above) -- EVENT mode exits non-zero; its RESULT line reads CONTRACT FAILED for this gate too." >&2
  note="$(printf '%s\n' "$out" | python3 "$here/rig_pin_conformance.py" phone 2>/dev/null)" || note=""
  [ -n "$note" ] || note="⚠️ Kontrola verzií v rigu (pin) ZLYHALA. Rig NIE JE pripravený na event. Napíš Claudovi, nech to skontroluje."
  if declare -F event_mode_discord_note_add >/dev/null; then
    event_mode_discord_note_add "${EVENT_ASSERT_DISCORD_MSG_PATH:-}" "$note" top || true
  fi
  return 0
}
