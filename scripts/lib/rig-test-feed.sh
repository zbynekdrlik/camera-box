#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines a constant + pure builders, no top-level statements besides the
# defaults) -- the scripts/lib/*.sh convention: strict mode belongs to the caller (rig-mode.sh / recording-e2e.sh).
#
# scripts/lib/rig-test-feed.sh -- issue 1482: HOW the SNV rig's cameras see cam2's test pattern. Owner 25.10.2026:
# "aby sme nemuseli mat 24/7 zapnutu kameru a nicit jej snimace tak sme ruobili priame preponie hdmi kableom medzi
# cam2 a hdmi spliterom ... kedze uz nemame monitor s jackom tak sme vytiahli zvuk jackom priamo z cam2 boxu", then
# "a nech to mas zabudovane do test/event modu korektne". ONE fact, RIG_TEST_FEED:
#   optical  a camera films cam2's monitor; the QPSK marker plays from the monitor's speaker (cam2's HDMI PCM,
#            hw:CARD=PCH,DEV=3, the #725 live resolution); cam2 keeps its intercom.
#   direct   (the wiring since 25.10.2026, the default) cam2's HDMI goes straight into the splitter; the marker
#            plays from cam2's USB jack (the CSCTEK dongle, RIG_DIRECT_MARKER_DEVICE, default hw:CARD=HID,DEV=0),
#            which is also cam2's intercom headset device, so in TEST cam2 runs NO intercom (owner ROZHODNUTE
#            25.10.2026 on issue 1482) and the E2E skips the test-camera exposure enforce (no camera in the path).
# What TEST / EVENT do with it (rig-mode.sh):
#   TEST   a camera-box drop-in of its own sets CAMERA_BOX_INTERCOM=off (direct), the transient painter gets the
#          jack as --audio-marker-device, and the steady-state cam2-painter.service gets a drop-in naming
#          it (FRAME_PROBE_AUDIO_MARKER_DEVICE); optical removes both drop-ins.
#   EVENT  removes both drop-ins before its camera-box restart, so cam2 is back
#          to its configured intercom and the painter unit to its live HDMI resolution.
# The stop is temporary and never changes cam2's declared intercom mode (issue 1566,
# scripts/lib/cambox-intercom.sh). On a cam2 declared `service`, TEST direct also stops that service and
# proves it let go of the card, and EVENT starts it again after the camera-box restart. On in-program and
# off, every command is unchanged.
# Both drop-ins are PERSISTENT, in /etc/systemd/system (issue 1482, 30.10.2026): the painter unit is enabled and
# survives a reboot, so its marker device must too. Live 29.10.2026 18:58 cam2 rebooted with them in /run: the
# painter came back on the HDMI PCM, the intercom took the jack, the program-audio guard read FOREIGN and the E2E
# [0/8] program-audio preflight refused. cam2's root is READ-ONLY, so a write or a removal opens a remount-rw
# window closed by the ONE verified close (ro_window_close_cmds, scripts/lib/ro-window.sh); a drop-in already in
# its wanted state opens no window. The old /run copies (the *_LEGACY paths) are removed on every TEST and EVENT.

RIG_TEST_FEED="${RIG_TEST_FEED:-direct}"
RIG_DIRECT_MARKER_DEVICE="${RIG_DIRECT_MARKER_DEVICE:-hw:CARD=HID,DEV=0}"
RIG_OPTICAL_MARKER_DEVICE="${RIG_OPTICAL_MARKER_DEVICE:-hw:CARD=PCH,DEV=3}"
RIG_TEST_FEED_PAINTER_DROPIN="${RIG_TEST_FEED_PAINTER_DROPIN:-/etc/systemd/system/cam2-painter.service.d/zz-rig-direct-marker.conf}"
RIG_TEST_FEED_INTERCOM_DROPIN="${RIG_TEST_FEED_INTERCOM_DROPIN:-/etc/systemd/system/camera-box.service.d/zz-rig-direct-intercom-off.conf}"
RIG_TEST_FEED_PAINTER_DROPIN_LEGACY="${RIG_TEST_FEED_PAINTER_DROPIN_LEGACY:-/run/systemd/system/cam2-painter.service.d/zz-rig-direct-marker.conf}"
RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY="${RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY:-/run/systemd/system/camera-box.service.d/zz-rig-direct-intercom-off.conf}"
# issue 1569 (owner 2.12.2026: strih-pp, which fed the program to an HDMI output, stays off): in EVENT the free
# painter box cam2 is the PROGRAM MONITOR. Its camera-box shows the strih program NDI output on its HDMI; it sends
# nothing to strih (cam2 is on no strih list). TEST removes this drop-in before its camera-box restart, so the
# painter owns the HDMI again; EVENT writes it in the same verified rw window that removes the direct-feed drop-ins.
RIG_EVENT_PROGRAM_DISPLAY_DROPIN="${RIG_EVENT_PROGRAM_DISPLAY_DROPIN:-/etc/systemd/system/camera-box.service.d/zz-event-program-display.conf}"
RIG_EVENT_PROGRAM_SOURCE="${RIG_EVENT_PROGRAM_SOURCE:-STRIH-SNV (2ME PGM)}"
RIG_EVENT_CAMERA_BOX_BIN="${RIG_EVENT_CAMERA_BOX_BIN:-/usr/local/bin/camera-box}"

# rig_event_program_display_text -> the EVENT drop-in: the provisioned cam2-no-display.conf opt-out is unset
# (camera-box reads ANY value of CAMERA_BOX_NO_DISPLAY as "off") and camera-box runs with the program source as
# an explicit --display, which it takes by exact name (vstack:cambox/src/ndi_display.rs follows_strih_lan: only the default
# cameraman preview follows strih.lan's interkom). rc 2 for a source with a quote, `$`, `%` or `\` (systemd
# expands `$`/`%` and the line quotes the source).
rig_event_program_display_text() {
  local src="$RIG_EVENT_PROGRAM_SOURCE"
  case "$src" in
    "" | *'"'* | *'$'* | *'%'* | *'\'*) echo "rig-test-feed: RIG_EVENT_PROGRAM_SOURCE='${src}' must be a plain NDI name (issue 1569)" >&2; return 2 ;;
  esac
  printf '%s\n' "[Service]" \
    "# camera-box issue 1569: EVENT shows the strih program on cam2's HDMI (TEST removes this file)" \
    "UnsetEnvironment=CAMERA_BOX_NO_DISPLAY" "ExecStart=" "ExecStart=${RIG_EVENT_CAMERA_BOX_BIN} --display \"${src}\""
}

# The box this whole file is about: the painter box.
RIG_TEST_FEED_BOX="cam2"

# _rig_test_feed_switch_lib -> loads the intercom switch lib into THIS shell. Every caller runs it
# itself: a load inside a $(...) subshell would leave the caller without the functions.
_rig_test_feed_switch_lib() {
  if ! declare -F cambox_intercom_rig_cmds >/dev/null; then
    # shellcheck source=scripts/lib/cambox-intercom-switch.sh
    . "${BASH_SOURCE[0]%/*}/cambox-intercom-switch.sh"
  fi
}

# rig_test_feed_intercom_refusal -> rc 1 and the reason on stdout when cam2's declared intercom mode
# cannot run from this checkout: no valid mode in the table, or a mode this checkout cannot apply
# (none since stage 2; the check stays for a future mode). rc 0 and nothing printed when it can run. Pure: reads only the
# repo's table, touches no box. The ONE decision behind the dev1 precheck and the remote gate.
rig_test_feed_intercom_refusal() {
  local mode why
  _rig_test_feed_switch_lib
  if ! mode="$(cambox_intercom_mode "$RIG_TEST_FEED_BOX" 2>/dev/null)"; then
    printf '%s' "no valid intercom mode is declared for ${RIG_TEST_FEED_BOX} (CAMERA_INTERCOM_MODES in scripts/camera-set.sh)"
    return 1
  fi
  case "$mode" in in-program | off) return 0 ;; esac
  if ! why="$(cambox_intercom_mode_available "$mode" 2>&1)"; then
    printf '%s' "${RIG_TEST_FEED_BOX} is declared ${mode}: ${why#cambox-intercom: }"
    return 1
  fi
  return 0
}

# rig_test_feed_intercom_precheck -> rig-mode TEST runs this on dev1 BEFORE its first state change
# (next to the #789 gate): a refused mode ends TEST with rc 1 while the rig is still exactly as it was.
# Review 1566 round 2: the remote gate alone came after the relay stop, the program-audio mode, the
# painter stop and the no-display drop-in, so its "nothing was changed" was false.
rig_test_feed_intercom_precheck() {
  local why
  if ! why="$(rig_test_feed_intercom_refusal)"; then
    echo "FAIL: [issue 1566] ${why}; rig-mode TEST refused before any change on the rig" >&2
    return 1
  fi
  return 0
}

if ! declare -F display_owner >/dev/null; then
  # shellcheck source=scripts/lib/display-owner.sh
  . "${BASH_SOURCE[0]%/*}/display-owner.sh"
fi

# rig_test_feed_display_precheck -> rig-mode TEST, on dev1, before its first state change (vstack issue 51): TEST's
# painter takes cam2's HDMI (DRM master), so a cam2 whose fact gives the HDMI to vdisplay is refused.
rig_test_feed_display_precheck() {
  local owner
  owner="$(display_owner "$RIG_TEST_FEED_BOX")" \
    || { echo "FAIL: [vstack 51] the display owner of ${RIG_TEST_FEED_BOX} cannot be read (above); rig-mode TEST refused before any change on the rig" >&2; return 1; }
  [ "$owner" != vdisplay ] \
    || { echo "FAIL: [vstack 51] ${RIG_TEST_FEED_BOX} declares vdisplay (scripts/mediabox-boxes/${RIG_TEST_FEED_BOX}.env), which drives the HDMI the TEST painter needs; rig-mode TEST refused before any change on the rig. Take vdisplay off that line and run scripts/vdisplay-install.sh --apply --box ${RIG_TEST_FEED_BOX} first" >&2; return 1; }
}

# rig_test_feed_display_gate_cmds -> remote bash, the BACKSTOP on cam2: its drop-in still there although the fact no
# longer declares vdisplay (the switch back was not applied).
rig_test_feed_display_gate_cmds() {
  printf 'if [ -e %q ]; then echo "FAIL: [vstack 51] vdisplay still drives %s'"'"'s HDMI: run scripts/vdisplay-install.sh --apply --box %s first; the painter was not started" >&2; exit 1; fi;\n' \
    "$DISPLAY_OWNER_DROPIN" "$RIG_TEST_FEED_BOX" "$RIG_TEST_FEED_BOX"
}

# _rig_test_feed_service_cmds gate|pause|resume -> remote bash for cam2's declared intercom mode (issue
# 1566); NOTHING for in-program and off, so their commands stay byte-identical. A refused mode is one
# statement that ends the remote script (exit 1). In TEST it is only a BACKSTOP: the dev1 precheck
# above already refused, and when this one fires, earlier TEST steps may have run, so its text says
# only that THIS step wrote nothing. `gate` prints nothing for a mode that can run; pause / resume then
# print its step.
_rig_test_feed_service_cmds() {
  local mode why
  _rig_test_feed_switch_lib
  if ! why="$(rig_test_feed_intercom_refusal)"; then
    printf 'echo %q >&2; exit 1;\n' "FAIL: [issue 1566] ${why}; this step stopped before cam2's intercom drop-in was written or removed (earlier TEST steps may already have run)"
    return 0
  fi
  mode="$(cambox_intercom_mode "$RIG_TEST_FEED_BOX" 2>/dev/null)"
  case "$mode" in in-program | off) return 0 ;; esac
  [ "$1" = gate ] && return 0
  cambox_intercom_rig_cmds "$1"
}

# rig_test_feed_service_resume_cmds -> EVENT, after the painter stopped and camera-box restarted: cam2's
# declared service back. Empty for in-program and off, and then rig-mode sends nothing.
rig_test_feed_service_resume_cmds() {
  _rig_test_feed_service_cmds resume
}

# rig_test_feed_dropin_paths -> every direct-feed drop-in path, one per line (the /etc pair, then the legacy /run
# pair): the EVENT contract's item 8 lists them as cam2 test artifacts, so a drop-in a failed EVENT removal left
# behind (cam2's intercom kept OFF on air) fails the contract by name.
rig_test_feed_dropin_paths() {
  printf '%s\n' "$RIG_TEST_FEED_PAINTER_DROPIN" "$RIG_TEST_FEED_INTERCOM_DROPIN" \
    "$RIG_TEST_FEED_PAINTER_DROPIN_LEGACY" "$RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY"
}

# The verified close of an rw window (issue 1407). Lazy-sourced, the cam2-painter-ro-persist.sh pattern.
command -v ro_window_close_cmds >/dev/null 2>&1 \
  || . "${BASH_SOURCE[0]%/*}/ro-window.sh"

# _rig_test_feed_persist_cmds LABEL [FILE WANT]... -> remote bash that brings each persistent FILE to WANT (its
# exact content; an empty WANT = the file must not exist) on cam2's READ-ONLY root. The remount-rw window opens
# only when a FILE differs, holds only the writes (mkdir, a temp file + rename, rm, rmdir), and closes through
# ro_window_close_cmds. A refused rw remount, a failed write or a root left writable fails loud (exit 1); nothing
# is started or reloaded here. Every statement ends with `;` (the `$(...)` trailing-newline gotcha). The text needs
# bash on the box (`printf %q` renders a multi-line WANT as $'...'); root's shell on every cambox is bash.
# A failed window exits 1 BEFORE the caller's daemon-reload; the CONSEQUENCE below names what stays in force.
_rig_test_feed_persist_cmds() {
  local label="$1" i f q w d n
  shift
  local -a files=() wants=()
  while [ "$#" -ge 2 ]; do files+=("$1"); wants+=("$2"); shift 2; done
  printf '_rtf_need=0;\n'
  for i in "${!files[@]}"; do
    q="$(printf '%q' "${files[$i]}")"
    if [ -n "${wants[$i]}" ]; then
      w="$(printf '%q' "${wants[$i]}")"
      printf '[ "$(cat %s 2>/dev/null || true)" = "$(printf %%s %s)" ] || _rtf_need=1;\n' "$q" "$w"
    else
      printf '[ ! -e %s ] || _rtf_need=1;\n' "$q"
    fi
  done
  printf 'if [ "$_rtf_need" = 1 ]; then\n'
  printf '  if ! mount -o remount,rw /; then echo "FAIL: [issue 1482] could not remount / read-write to %s (cam2 has a read-only root)" >&2; exit 1; fi;\n' "$label"
  printf '  _rtf_rc=0;\n'
  for i in "${!files[@]}"; do
    f="${files[$i]}"
    q="$(printf '%q' "$f")"
    d="$(printf '%q' "$(dirname "$f")")"
    if [ -n "${wants[$i]}" ]; then
      w="$(printf '%q' "${wants[$i]}")"
      n="$(printf '%q' "$f.new")"
      printf '  { mkdir -p %s && printf %%s %s > %s && mv -f %s %s; } || { _rtf_rc=$?; rm -f %s; };\n' \
        "$d" "$w" "$n" "$n" "$q" "$n"
    else
      printf '  if [ -e %s ]; then rm -f %s || _rtf_rc=$?; rmdir %s 2>/dev/null || true; fi;\n' "$q" "$q" "$d"
    fi
  done
  ro_window_close_cmds "issue 1482" "cam2" \
    "A cambox must never run on a writable root, and the direct-feed drop-ins may not be in their wanted state: a left intercom-off drop-in keeps cam2's intercom OFF, a left marker drop-in keeps the painter on the jack, until this is cleared." \
    "stop that holder on cam2, run 'mount -o remount,ro /' there until 'findmnt -no OPTIONS /' reads ro, then re-run rig-mode.sh (never reboot a cambox remotely)."
  printf '  if [ "$_rtf_rc" -ne 0 ]; then echo "FAIL: [issue 1482] could not %s (rc=$_rtf_rc) even inside the remount-rw window (the root is back read-only)" >&2; exit 1; fi;\n' "$label"
  printf '  echo "[issue 1482] %s: persisted in /etc, survives a cam2 reboot (root back read-only: $_row_opts)";\n' "$label"
  printf 'else\n'
  printf '  echo "[issue 1482] %s: already in place (no rw window)";\n' "$label"
  printf 'fi;\n'
}

# rig_test_feed -> `optical` | `direct` (rc 0); anything else is named on stderr, rc 2 (never guessed).
rig_test_feed() {
  case "$RIG_TEST_FEED" in
    optical | direct) printf '%s' "$RIG_TEST_FEED" ;;
    *) echo "rig-test-feed: RIG_TEST_FEED='${RIG_TEST_FEED}' is neither optical nor direct (issue 1482)" >&2; return 2 ;;
  esac
}

# rig_test_feed_marker_device -> the ALSA device the QPSK marker plays to in this feed.
rig_test_feed_marker_device() {
  local f
  f="$(rig_test_feed)" || return 2
  if [ "$f" = direct ]; then printf '%s' "$RIG_DIRECT_MARKER_DEVICE"; else printf '%s' "$RIG_OPTICAL_MARKER_DEVICE"; fi
}

# rig_test_feed_intercom_dropin_cmds -> remote bash for rig-mode TEST, run on cam2 BEFORE its camera-box restart:
# the direct feed writes camera-box's own intercom drop-in (CAMERA_BOX_INTERCOM=off), the optical feed removes
# it. A drop-in of its own, NOT a line in the no-display drop-in: every E2E cleanup clears that one to restore
# the preview, and the intercom would come back and take the jack from the marker after every run. Only EVENT
# removes this one (rig_test_feed_painter_dropin_clear_cmds).
rig_test_feed_intercom_dropin_cmds() {
  local f q
  f="$(rig_test_feed)" || return 2
  rig_test_feed_display_gate_cmds
  _rig_test_feed_service_cmds gate
  q="$(printf '%q' "$RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY")"
  printf 'rm -f %s;\n' "$q"
  # issue 1569: the EVENT program-monitor drop-in goes in the same window (the painter owns the HDMI in TEST)
  if [ "$f" = direct ]; then
    _rig_test_feed_persist_cmds "write the intercom-off drop-in" \
      "$RIG_TEST_FEED_INTERCOM_DROPIN" $'[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n' \
      "$RIG_EVENT_PROGRAM_DISPLAY_DROPIN" ""
    printf 'echo "[issue 1482] direct feed: cam2 camera-box runs no intercom (the jack belongs to the QPSK marker)";\n'
    _rig_test_feed_service_cmds pause
  else
    _rig_test_feed_persist_cmds "remove the intercom-off drop-in" "$RIG_TEST_FEED_INTERCOM_DROPIN" "" \
      "$RIG_EVENT_PROGRAM_DISPLAY_DROPIN" ""
    _rig_test_feed_service_cmds resume
  fi
}

# rig_test_feed_burn_setenv -> the systemd-run argument the E2E's cam2 burn camera-box needs: a transient unit
# never reads camera-box.service's drop-ins, so in the direct feed its intercom would open the jack and the QPSK
# marker fails "Device or resource busy". Empty in the optical feed. Ends in a space (it prefixes the next arg).
rig_test_feed_burn_setenv() {
  local f
  f="$(rig_test_feed)" || return 2
  if [ "$f" = direct ]; then printf '%s' '--setenv=CAMERA_BOX_INTERCOM=off '; fi
}

# The A/V offset the direct feed reads when PRODUCTION A/V is 0. The direct feed differs from production only at the
# SOURCE (cam2 HDMI instead of the camera, the QPSK marker from the jack instead of a mic); every hop after it
# (splitter, grabber, cambox, JPEG XS, strih, stream, mbc) is shared, so this value does not move with any pin.
# Measured 25.-27.10.2026 at the production pins the camera+monitor feed had tuned to 0 (NDI 2ME PGM 1087, mbc 66):
# -38..-52 ms, median -46.5, uniform over the cameras. Never re-baseline it to a run's result: the old -74 did that
# and hid a 28 ms video lead after the JPEG XS switch (ROZHODNUTE 6687710720 on issue 1482).
RIG_DIRECT_AV_EXPECTED_MS="${RIG_DIRECT_AV_EXPECTED_MS:--46}"

# rig_test_feed_av_expected_ms -> the A/V gate's expected offset for this feed (0 camera+monitor, the direct leg)
# plus the layout's marker lag (issue 1569: the joint picture pin waits for the dsg sound, the marker does not go
# through dsg; 0 in the separate layout). rc 1 when the facts are neither layout. RIG_LAYOUT_ROOT = tests only.
rig_test_feed_av_expected_ms() {
  local f lag base=0 here
  f="$(rig_test_feed)" || return 2
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || return 1
  lag="$(python3 -B "$here/rig_layout.py" --root "${RIG_LAYOUT_ROOT:-${here%/*}}" marker-lag)" || return 1
  [ "$f" != direct ] || base="$RIG_DIRECT_AV_EXPECTED_MS"
  # awk, not $(( )): an override may carry decimals
  awk -v a="$base" -v b="$lag" 'BEGIN { printf "%g", a + b }'
}

# rig_test_feed_painter_dropin_cmds -> remote bash (run as root on cam2, BEFORE the steady-state handoff): the
# direct feed writes the cam2-painter.service drop-in naming the jack, the optical feed removes it; then
# daemon-reload. Fails loud (exit 1) when the jack is not in aplay -l in the direct feed.
rig_test_feed_painter_dropin_cmds() {
  local f dev card pcm l
  f="$(rig_test_feed)" || return 2
  l="$(printf '%q' "$RIG_TEST_FEED_PAINTER_DROPIN_LEGACY")"
  if [ "$f" != direct ]; then
    printf 'rm -f %s; rmdir "$(dirname %s)" 2>/dev/null || true;\n' "$l" "$l"
    _rig_test_feed_persist_cmds "remove the painter marker drop-in" "$RIG_TEST_FEED_PAINTER_DROPIN" ""
    printf 'systemctl daemon-reload;\n'
    printf 'echo "[issue 1482] optical feed: cam2-painter.service resolves its HDMI marker device live";\n'
    return 0
  fi
  dev="$RIG_DIRECT_MARKER_DEVICE"
  card="${dev#hw:CARD=}"; card="${card%%,*}"; pcm="${dev##*DEV=}"
  cat <<EOF
if ! aplay -l 2>/dev/null | grep -Eq '^card [0-9]+: ${card} .*, device ${pcm}:'; then
  echo "FAIL: [issue 1482] direct feed: the marker jack ${dev} is not in cam2's aplay -l -- is the USB audio dongle plugged in?" >&2
  exit 1
fi
rm -f ${l}; rmdir "\$(dirname ${l})" 2>/dev/null || true;
EOF
  _rig_test_feed_persist_cmds "write the painter marker drop-in" \
    "$RIG_TEST_FEED_PAINTER_DROPIN" "[Service]"$'\n'"Environment=FRAME_PROBE_AUDIO_MARKER_DEVICE=${dev}"$'\n'
  cat <<EOF
systemctl daemon-reload;
echo "[issue 1482] direct feed: cam2-painter.service plays the QPSK marker to the jack ${dev} (${RIG_TEST_FEED_PAINTER_DROPIN})";
EOF
}

# rig_test_feed_painter_dropin_clear_cmds -> remote bash for EVENT, run BEFORE its camera-box restart: remove the
# painter drop-in and the intercom drop-in (the persistent ones in ONE verified rw window, plus the old /run
# copies), then daemon-reload (the restart brings cam2's configured intercom back). A failed window exits 1, which
# rig-mode.sh records (#868) and folds into the EVENT exit.
rig_test_feed_painter_dropin_clear_cmds() {
  local l i p
  p="$(rig_event_program_display_text)" || return 2
  l="$(printf '%q' "$RIG_TEST_FEED_PAINTER_DROPIN_LEGACY")"
  i="$(printf '%q' "$RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY")"
  printf 'rm -f %s %s; rmdir "$(dirname %s)" 2>/dev/null || true;\n' "$l" "$i" "$l"
  # issue 1569: in the same window, cam2 becomes the program monitor (its camera-box restart follows)
  _rig_test_feed_persist_cmds "remove the direct-feed drop-ins and write the program-monitor drop-in" \
    "$RIG_TEST_FEED_PAINTER_DROPIN" "" "$RIG_TEST_FEED_INTERCOM_DROPIN" "" \
    "$RIG_EVENT_PROGRAM_DISPLAY_DROPIN" "$p"$'\n'
  printf 'echo "[issue 1569] cam2 is the program monitor: its HDMI shows %s after the camera-box restart";\n' \
    "$RIG_EVENT_PROGRAM_SOURCE"
  printf 'systemctl daemon-reload || true;\n'
}

# rig_test_feed_jack_present APLAY_TEXT DEVICE -> rc 0 iff APLAY_TEXT (`aplay -l`) lists DEVICE (hw:CARD=X,DEV=N).
rig_test_feed_jack_present() {
  local text="${1-}" dev="${2-}" card pcm
  card="${dev#hw:CARD=}"; card="${card%%,*}"; pcm="${dev##*DEV=}"
  [ -n "$card" ] && [ -n "$pcm" ] || return 1
  grep -Eq "^card [0-9]+: ${card} .*, device ${pcm}:" <<<"$text"
}

# rig_test_feed_skips_test_camera -> rc 0 (and one line naming why) when the E2E must skip the test-camera
# exposure enforce: the direct feed has no camera in the path.
rig_test_feed_skips_test_camera() {
  [ "$(rig_test_feed 2>/dev/null)" = direct ] || return 1
  echo "[0/8] test-camera exposure enforce SKIPPED: RIG_TEST_FEED=direct -- cam2's HDMI goes straight into the splitter, no camera in the path (issue 1482)"
}

# rig_test_feed_dropin_reload_cmds DROPIN... -> remote bash (cam2, root): for every unit whose drop-in
# dir one of DROPIN sits in, when systemd still has a removed / changed drop-in loaded
# (NeedDaemonReload=yes): ONE daemon-reload, then try-restart of exactly those units. The EVENT purge
# removes a leftover drop-in with a plain rm; without this, systemd keeps the loaded override (cam2's
# intercom stays OFF on air) while the contract reads the file gone. Nothing changes when no unit needs
# it. Never fatal.
rig_test_feed_dropin_reload_cmds() {
  local p d units="" u
  for p in "$@"; do
    d="${p%/*}"; u="${d##*/}"; u="${u%.d}"
    case " $units " in *" $u "*) ;; *) units="${units}${units:+ }${u}" ;; esac
  done
  printf 'stale="";
'
  for u in $units; do
    printf '[ "$(systemctl show -p NeedDaemonReload --value %s 2>/dev/null)" = yes ] && stale="$stale %s";
' "$u" "$u"
  done
  printf 'if [ -n "$stale" ]; then systemctl daemon-reload || true; for u in $stale; do systemctl try-restart "$u" || true; echo "drop-in reload: $u restarted onto its current drop-ins"; done; fi;
'
}

