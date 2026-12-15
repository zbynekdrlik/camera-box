#!/usr/bin/env bash
# scripts/vdisplay-install.sh -- issue 1598, vstack issue 51: vstack's vdisplay onto ONE media box (header below).
set -euo pipefail
#
#   scripts/vdisplay-install.sh --plan|--apply|--verify --box NAME
#   scripts/vdisplay-install.sh --plan|--apply|--verify --box ADDR --screen CONNECTOR='MACHINE (SOURCE)' \
#       --audio auto|PCM [--cpus 0,1] [--bandwidth full|preview] [--user USER]
#
# NAME is a box of scripts/mediabox-boxes/: what it shows is its row of scripts/vdisplay-screens.txt, and no other
# setting is taken. A camera box (read-only root) goes through scripts/lib/vdisplay-cambox.sh: the rig lease and the
# broadcast check before it is dialed, one rw window, one display owner; its fact says whether vdisplay is on, so
# the same --apply switches it on and off. --verify reads back and changes nothing; on a camera box it also reads
# the capture counters (:8896) --capture-secs apart (default 60), with or without vdisplay.
# The rest of this header is the plain media box (a read-write root):
# --plan prints every remote command and the whole remote program and contacts nothing. --apply runs them:
#   [1] `ssh USER@ADDR true` (reachable?; a declared box: then its config is read, the source picked there stays), [2] the program to a 0600 /tmp file on the box, [3] that file run as
#   root (`sudo -S`, the password on stdin, never in argv), [4] the file removed (also on every exit), then
#   [5] the read-back from here: GET http://ADDR:8790/api/status until the screen shows the source with its
#   picture AND sound counters moving, [6] GET /api/sources (vdisplay's own PCM + connector listing),
#   [7] GET http://ADDR:8898/status: the box's dsync must be there and locked, else the run FAILS and names
#   scripts/mediabox-dsync.sh (mediabox-besiedka-snv ran a day without a clock, 14.-15.12.2026),
#   [8] scripts/mediabox-net.sh --verify of the box at that address: its netplan files and its live network must be
#   the standard ones, else the run FAILS too. An address of no box in scripts/mediabox-boxes/ gets a WARNING.
# The program (scripts/lib/vdisplay-install.sh, vdisplay_install_program) checks first and writes nothing on
# a refusal (a READ-ONLY root, an unknown connector, a core not online, not x86_64); then packages (avahi,
# libavahi-client3, libasound2t64, alsa-utils), the NDI runtime from a cambox peer (setup-device's peer order,
# the shared ndi-runtime recipe, the fleet NDI pin), the PCM (auto = the connector's own HDMI PCM by EDID ==
# ELD, issue 1424), the pinned binary + unit (sha256-proved, scripts/vdisplay-release.pin), the config, enable
# + (re)start. A second --apply changes nothing (`RESULT-BOX: changed=none`).
#
# Env: BOX_PW (the box login + sudo password, default newlevel), CAM_PW (the cambox peers' root password, used
# only when the box has no NDI runtime, default newlevel), CAMERA_BOX_NDI_PEER (the first peer, default
# 10.77.9.61 like setup-device), SSH_TIMEOUT (default 10).
# Exit: 0 installed and read back (ok, or warn with WARNING lines); 1 refused, failed or the read-back failed;
# 2 usage.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"          # CAMERA_SET + camera_resolve: the cambox peers of the NDI runtime
# shellcheck source=scripts/lib/vdisplay-install.sh
. "$HERE/lib/vdisplay-install.sh"
# shellcheck source=scripts/lib/mediabox-dsync.sh
. "$HERE/lib/mediabox-dsync.sh"  # mediabox_dsync_remote_state / _box_of: no success without a locked clock
# shellcheck source=scripts/lib/vdisplay-cambox.sh
. "$HERE/lib/vdisplay-cambox.sh"  # vdisplay_cambox_main / _fact: a camera box

usage() {
  cat <<'EOF'
Usage: scripts/vdisplay-install.sh --plan|--apply|--verify --box NAME [--capture-secs N]
       scripts/vdisplay-install.sh --plan|--apply|--verify --box ADDR --screen CONNECTOR='MACHINE (SOURCE)'
         --audio off|auto|PCM [--cpus LIST] [--bandwidth full|preview] [--user USER]
  --plan       print every remote command and the remote program; nothing is run, the box is not contacted
  --apply      install vdisplay on the box (as root through sudo) and read it back over its API (:8790)
  --verify     read the box back (picture, sound, clock; a camera box: every file, the cores, the display owner,
               the capture counters); changes nothing
  --box        a box of scripts/mediabox-boxes/ (its settings: scripts/vdisplay-screens.txt, no other argument),
               or an address (IPv4 or a host name) with the settings below
  --capture-secs  --verify of a camera box: seconds between the two reads of its capture counters (default 60)
  --screen     ONE screen: the DRM connector (HDMI-A-1, the kernel's spelling) = the exact NDI source name
  --audio      off = no sound, or auto = the connector's own HDMI PCM (its EDID matched to the PCM's ELD), or an ALSA PCM id
               the box lists (aplay -L), e.g. hdmi:CARD=PCH,DEV=0
  --cpus       the cores vdisplay runs on (0,1 or 0-1); left out = every core
  --bandwidth  full (default) or preview (NDI's light proxy stream)
  --user       the ssh login (default newlevel; root runs the program without sudo)
Env: BOX_PW (default newlevel), CAM_PW (default newlevel), CAMERA_BOX_NDI_PEER (default 10.77.9.61), SSH_TIMEOUT.
Exit 0 done and read back, 1 refused/failed, 2 usage.
EOF
}

die() { echo "ERROR: $*" >&2; usage >&2; exit 2; }

ACTION="" BOX="" SCREEN="" AUDIO="" CPUS_ARG="" BW="full" LOGIN="newlevel" CAP_SECS=""
_seen=" "
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify)
      [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"
      ACTION="${1#--}" ;;
    --box | --screen | --audio | --cpus | --bandwidth | --user | --capture-secs)
      [ "$#" -ge 2 ] || die "$1 needs a value"
      case "$_seen" in *" $1 "*) die "$1 is given twice (one box, one screen per run)" ;; esac
      _seen="$_seen$1 "
      case "$1" in
        --box) BOX="$2" ;;
        --screen) SCREEN="$2" ;;
        --audio) AUDIO="$2" ;;
        --cpus) CPUS_ARG="$2" ;;
        --bandwidth) BW="$2" ;;
        --user) LOGIN="$2" ;;
        --capture-secs) CAP_SECS="$2" ;;
      esac
      shift ;;
    -h | --help) usage; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[ -n "$BOX" ] || die "--box is required"
REPO_ROOT="$(cd "$HERE/.." && pwd)"
CAMBOX=no NAMED=no
if [[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] && [ -f "$HERE/mediabox-boxes/$BOX.env" ]; then
  NAMED=yes
  case "$_seen" in
    *" --screen "* | *" --audio "* | *" --cpus "* | *" --bandwidth "* | *" --user "*)
      die "$BOX is a declared box: its settings are its row of $VDISPLAY_SCREENS_FILE, not arguments" ;;
  esac
  SERVICES=" $(vdisplay_cambox_fact "$REPO_ROOT" "$BOX" MEDIABOX_SERVICES) " || exit 2
  case "$SERVICES" in
    *" camera-box "*) CAMBOX=yes ;;
    *" vdisplay "*) ;;
    *) die "$BOX does not declare vdisplay (MEDIABOX_SERVICES of scripts/mediabox-boxes/$BOX.env) and is no camera box" ;;
  esac
fi
[ -z "$CAP_SECS" ] || { [ "$CAMBOX" = yes ] && [ "$ACTION" = verify ]; } || die "--capture-secs goes with --verify of a camera box"
[[ "${CAP_SECS:-60}" =~ ^[0123456789]{1,4}$ ]] || die "--capture-secs takes seconds, got '$CAP_SECS'"
if [ "$CAMBOX" = yes ]; then
  rc=0
  vdisplay_cambox_main "$ACTION" "$BOX" "$REPO_ROOT" "${CAP_SECS:-60}" || rc=$?
  exit "$rc"
fi
if [ "$NAMED" = yes ]; then
  ROW="$(vdisplay_screen_row "$REPO_ROOT" "$BOX")" || exit 2
  IFS='|' read -r CONN SOURCE AUDIO CPUS_ARG BW <<<"$ROW"
  case "$CONN$CPUS_ARG" in auto* | *,HDMI* | *,DP* | *housekeeping) die "$BOX is no camera box: its row of $VDISPLAY_SCREENS_FILE names ONE port and its cores" ;; esac
  [ "$CPUS_ARG" != all ] || CPUS_ARG=""
  SCREEN="$CONN=$SOURCE"
  BOX="$(vdisplay_cambox_fact "$REPO_ROOT" "$BOX" MEDIABOX_LAN_IP)" || exit 2
fi
[ -n "$SCREEN" ] || die "--screen is required"
[ -n "$AUDIO" ] || die "--audio is required (off, auto, or an ALSA PCM id)"
[[ "$BOX" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-]+$ ]] || die "'$BOX' is no address or host name"
[[ "$LOGIN" =~ ^[abcdefghijklmnopqrstuvwxyz_][abcdefghijklmnopqrstuvwxyz0123456789_-]*$ ]] || die "'$LOGIN' is no login name"
case "$SCREEN" in *=*) ;; *) die "--screen takes CONNECTOR='MACHINE (SOURCE)', got '$SCREEN'" ;; esac
CONN="${SCREEN%%=*}"
SOURCE="${SCREEN#*=}"
vdisplay_connector_ok "$CONN" \
  || die "'$CONN' is no DRM connector name: the kernel's spelling and case, e.g. HDMI-A-1, HDMI-A-2, DP-1 (never auto)"
vdisplay_ndi_source_ok "$SOURCE" || die "'$SOURCE' is no exact NDI source name 'MACHINE (SOURCE)', e.g. 'STRIH-SNV (2ME PGM)'"
vdisplay_pcm_ok "$AUDIO" || die "'$AUDIO' is no ALSA PCM id (or off, auto)"
# A box declared silent stays silent: another program plays there (mediabox-besiedka-snv: dlisten, vstack issue 76).
if NAME="$(mediabox_dsync_box_of "$BOX" 2>/dev/null)" && [ "$AUDIO" != off ] \
  && [[ "$(vdisplay_screen_row "$REPO_ROOT" "$NAME" 2>/dev/null || true)" = *"|off|"* ]]; then
  die "$NAME declares its vdisplay sound off ($VDISPLAY_SCREENS_FILE): --audio '$AUDIO' is refused"
fi
CPUS=""
if [ -n "$CPUS_ARG" ]; then
  CPUS="$(vdisplay_cpus_list "$CPUS_ARG")" || die "--cpus '$CPUS_ARG' (the line above)"
fi
case "$BW" in full | preview) ;; *) die "--bandwidth is full or preview, got '$BW'" ;; esac

PIN="$(vdisplay_pin "$REPO_ROOT")" || { echo "ERROR: no valid vdisplay pin (the line above)" >&2; exit 2; }
read -r TAG _ _ <<<"$PIN"
CAM_PW="${CAM_PW:-newlevel}"
BOX_PW="${BOX_PW:-newlevel}"
NDI_PEER="${CAMERA_BOX_NDI_PEER:-10.77.9.61}"
mapfile -t PEERS < <(NDI_PEER="$NDI_PEER" ndi_bootstrap_peer_list "$BOX")
[ "${#PEERS[@]}" -gt 0 ] || { echo "ERROR: no cambox peer for the NDI runtime (CAMERA_BOX_NDI_PEER, CAMERA_SET)" >&2; exit 2; }

SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout="${SSH_TIMEOUT:-10}" -o ServerAliveInterval=10 -o ServerAliveCountMax=6)
TARGET="${LOGIN}@${BOX}"
STAGE_CMD='umask 077 && f="$(mktemp /tmp/vdisplay-install.XXXXXX)" && cat >"$f" && printf "%s\n" "$f"'
run_cmd() { if [ "$LOGIN" = root ]; then printf 'bash %s' "$1"; else printf 'sudo -S -p "" bash %s' "$1"; fi; }
box_ssh() { SSHPASS="$BOX_PW" sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }
# show ARG... -> the command as one shell line: plain words bare, any other word single-quoted.
show() {
  local a out=""
  for a in "$@"; do
    if [[ "$a" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./:=@,+-]+$ ]]; then out="$out $a"; else out="$out ${a@Q}"; fi
  done
  printf '%s' "${out# }"
}

set_header() {
  HEADER="vdisplay $TAG -> $BOX (ssh $TARGET$([ "$LOGIN" = root ] || echo ', sudo')): screen $CONN <- '$SOURCE', audio $AUDIO, cpus ${CPUS:-all}, bandwidth $BW (issue 1598)"
}
set_header

if [ "$ACTION" = plan ]; then
  PROGRAM="$(vdisplay_install_program "$REPO_ROOT" "$CONN" "$SOURCE" "$AUDIO" "$CPUS" "$BW" "$VDISPLAY_PW_REDACTED" "${PEERS[@]}")" \
    || { echo "ERROR: the program could not be built (the line above)" >&2; exit 2; }
  RP="/tmp/vdisplay-install.XXXXXX"
  echo "PLAN: $HEADER"
  echo "PLAN: nothing below runs in --plan; --apply runs, in order:"
  echo "  [1] $(show sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" true)"
  echo "  [2] $(show sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$STAGE_CMD")  < the program below"
  if [ "$LOGIN" = root ]; then
    echo "  [3] $(show sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$(run_cmd "$RP")")"
  else
    echo "  [3] printf '%s\\n' \"\$BOX_PW\" | $(show sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$(run_cmd "$RP")")"
  fi
  echo "  [4] $(show sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "rm -f -- $RP")  (also on every exit)"
  echo "  [5] $(show curl -fsS --max-time 5 "http://${BOX}:${VDISPLAY_PORT}/api/status")  every ${VDISPLAY_READBACK_INTERVAL_S:-2} s until the screen flows, at most ${VDISPLAY_READBACK_TRIES:-30} reads"
  echo "  [6] $(show curl -fsS --max-time 20 "http://${BOX}:${VDISPLAY_PORT}/api/sources")"
  echo "  [7] $(show curl -fsS --max-time 5 "http://${BOX}:8898/status")  the box's dsync must be locked"
  if NAME="$(mediabox_dsync_box_of "$BOX")"; then
    echo "  [8] $(show scripts/mediabox-net.sh --verify --box "$NAME" --user "$LOGIN")  the box's network must be the standard one"
    echo "  [9] $(show scripts/mediabox-dante-filter.sh --verify --box "$NAME" --user "$LOGIN")  its Dante leg must be filtered, avahi off it"
  else
    echo "  [8] no network check: $BOX is no box of scripts/mediabox-boxes/"
  fi
  echo "  (sshpass reads the password from SSHPASS=\$BOX_PW, never argv; the cambox peers' password shows as $VDISPLAY_PW_REDACTED)"
  echo "PLAN: the program ([3], as root on the box):"
  echo "----- program -----"
  printf '%s\n' "$PROGRAM"
  echo "----- end of program -----"
  echo "RESULT: plan only -- nothing was run and $BOX was not contacted. Apply: scripts/vdisplay-install.sh --apply with the same arguments."
  exit 0
fi

command -v curl >/dev/null 2>&1 || { echo "ERROR: curl is required (the read-back)" >&2; exit 2; }
# clock_check -> rc 0 when the box's dsync is locked; else the RESULT line.
clock_check() {
  local clock why name
  clock="$(mediabox_dsync_remote_state "$BOX")"
  [ "$clock" != locked ] || return 0
  if [ "$clock" = missing ]; then why="no dsync answers on $BOX:8898"; else why="its dsync is not locked"; fi
  name="$(mediabox_dsync_box_of "$BOX")" || name="<its name in scripts/mediabox-boxes/>"
  echo "RESULT: FAILED -- vdisplay $TAG runs on $BOX, but the box has no good clock: $why. Install it: scripts/mediabox-dsync.sh --apply --box $name, then run this again" >&2
  return 1
}
LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/vdisplay-install.XXXXXX")"
RP=""
cleanup() {
  if [ -n "$RP" ]; then
    box_ssh "rm -f -- $RP" </dev/null >/dev/null 2>&1 || echo "WARNING: could not remove $RP on $BOX" >&2
  fi
  rm -rf -- "$LOCAL_TMP"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# keep_picked FILE -> SOURCE = the source FILE (a config, or a status) names for the screen. A declared box's row says
# what its FIRST install shows; later the operator picks the source over vdisplay's API (Companion, dcontroller).
keep_picked() {
  local got
  got="$(python3 -I "$HERE/vdisplay_readback.py" source "$1" --key "$CONN")" || return 1
  if [ "$got" = "$SOURCE" ] || ! vdisplay_ndi_source_ok "$got"; then return 0; fi
  echo "NOTE: $CONN of $BOX shows '$got', picked on the box (first install: '$SOURCE'); it stays"
  SOURCE="$got"
  set_header
}
if [ "$ACTION" = verify ]; then
  if [ "$NAMED" = yes ] && curl -fsS --max-time 5 -o "$LOCAL_TMP/status.json" "http://${BOX}:${VDISPLAY_PORT}/api/status" 2>/dev/null; then
    keep_picked "$LOCAL_TMP/status.json" || exit 1
  fi
  vdisplay_readback "$BOX" "$CONN" "$SOURCE" "$AUDIO" "${TAG#v}" \
    || { echo "RESULT: FAILED -- the read-back of vdisplay on $BOX (the FAIL lines above)" >&2; exit 1; }
  clock_check || exit 1
  echo "RESULT: vdisplay $TAG on $BOX verified"
  exit 0
fi
command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass is required" >&2; exit 2; }
box_ssh true </dev/null >/dev/null 2>&1 || { echo "RESULT: FAILED -- $TARGET is unreachable over ssh (or the login is refused); nothing was touched" >&2; exit 1; }
if [ "$NAMED" = yes ]; then
  box_ssh "cat $VDISPLAY_CONFIG 2>/dev/null || [ ! -e $VDISPLAY_CONFIG ]" </dev/null >"$LOCAL_TMP/config.json" \
    || { echo "RESULT: FAILED -- $VDISPLAY_CONFIG of $BOX cannot be read (which source is picked there?); nothing was changed" >&2; exit 1; }
  keep_picked "$LOCAL_TMP/config.json" || exit 1
fi
PROGRAM="$(vdisplay_install_program "$REPO_ROOT" "$CONN" "$SOURCE" "$AUDIO" "$CPUS" "$BW" "$CAM_PW" "${PEERS[@]}")" \
  || { echo "ERROR: the program could not be built (the line above)" >&2; exit 2; }
echo "== $HEADER =="
RP="$(printf '%s\n' "$PROGRAM" | box_ssh "$STAGE_CMD")" || { RP=""; echo "RESULT: FAILED -- the program could not be copied to $BOX; nothing was changed" >&2; exit 1; }
[[ "$RP" =~ ^/tmp/vdisplay-install\.[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789]+$ ]] \
  || { echo "RESULT: FAILED -- the box answered '$RP' for the program's path; nothing was changed" >&2; RP=""; exit 1; }

rc=0
if [ "$LOGIN" = root ]; then
  box_ssh "$(run_cmd "$RP")" </dev/null 2>&1 | tee "$LOCAL_TMP/program.out" || rc=$?
else
  printf '%s\n' "$BOX_PW" | box_ssh "$(run_cmd "$RP")" 2>&1 | tee "$LOCAL_TMP/program.out" || rc=$?
fi
if [ "$rc" != 0 ]; then
  echo "RESULT: FAILED on $BOX (rc $rc; the FAIL line above names the step)." >&2
  exit 1
fi
PCM="$(sed -n 's/^RESOLVED pcm=\([^ ]*\) .*/\1/p' "$LOCAL_TMP/program.out" | tail -1)"
[ -n "$PCM" ] || { echo "RESULT: FAILED -- the program on $BOX named no PCM (no RESOLVED line)" >&2; exit 1; }

rb=0
vdisplay_readback "$BOX" "$CONN" "$SOURCE" "$PCM" "${TAG#v}" || rb=$?
if [ "$rb" != 0 ]; then
  echo "RESULT: FAILED -- vdisplay $TAG is installed on $BOX, but its read-back fails (the FAIL lines above); journalctl -u vdisplay on the box" >&2
  exit 1
fi
clock_check || exit 1
if NAME="$(mediabox_dsync_box_of "$BOX")"; then
  BOX_PW="$BOX_PW" "$HERE/mediabox-net.sh" --verify --box "$NAME" --user "$LOGIN" || {
    echo "RESULT: FAILED -- vdisplay $TAG runs on $BOX, but the network of $NAME is not the standard one (the FAIL lines above). Write it: scripts/mediabox-net.sh --apply --box $NAME, then run this again" >&2
    exit 1
  }
  drc=0
  BOX_PW="$BOX_PW" "$HERE/mediabox-dante-filter.sh" --verify --box "$NAME" --user "$LOGIN" || drc=$?
  if [ "$drc" = 1 ]; then
    echo "RESULT: FAILED -- vdisplay $TAG runs on $BOX, but the Dante leg of $NAME is open (the FAIL lines above): NDI sources are heard at their Dante address and give no picture. Run scripts/mediabox-dante-filter.sh --apply --box $NAME, then run this again" >&2
    exit 1
  elif [ "$drc" != 0 ]; then
    echo "RESULT: FAILED -- vdisplay $TAG runs on $BOX, but the Dante leg of $NAME could not be checked (the line above names the cause); run this again" >&2
    exit 1
  fi
else
  echo "WARNING: [issue 1598] $BOX is no box of scripts/mediabox-boxes/: its network was not checked" >&2
fi
if [ "$PCM" = off ]; then SOUND="its sound off"; else SOUND="its sound on $PCM"; fi
echo "RESULT: vdisplay $TAG runs on $BOX: screen $CONN shows '$SOURCE' with $SOUND (read back over http://${BOX}:${VDISPLAY_PORT}/api/status)."
