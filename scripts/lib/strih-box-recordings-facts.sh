#!/usr/bin/env bash
# airuleset:script-ok source-only lib (the recordings, lights and power limit fact validators of the strih box-fact loader, no
# top-level statements) -- sourced in the CALLER's shell, so it sets no strict mode. Its own file because
# scripts/lib/strih-box-facts.sh, which sources it, is at its 1000-line budget (issue 1565).
# scripts/avsync-dev2-install.sh ships it to dev2 with the loader.

# _strih_box_recordings_ok NAME ROLE GB -> rc 0 for the room vswitcher keeps free by deleting old recordings
# (VSWITCHER_KEEP_FREE_GB, issue 1732): 10..999 or none on the strih role, none on the stream role, which must
# not delete recordings. rc 1 + a named line otherwise.
_strih_box_recordings_ok() {
  local LC_ALL=C
  if [ "$3" = none ]; then return 0; fi
  if [ "$2" = strih ] && [[ "$3" =~ ^[123456789][0123456789]{1,2}$ ]]; then return 0; fi
  echo "strih-box $1: STRIH_RECORDINGS_KEEP_FREE_GB '$3' must be 10..999 or none, and none on the stream role (issue 1732)" >&2
  return 1
}

# _strih_box_lights_ok NAME ROLE URL -> rc 0 for the address of the venue's stage lights in the shading panel
# (`[venue] lights_url`, shading v1.9.0): an http address or none, and none on the stream role.
_strih_box_lights_ok() {
  local LC_ALL=C
  if [ "$3" = none ]; then return 0; fi
  if [ "$2" = strih ] && [[ "$3" =~ ^http://[abcdefghijklmnopqrstuvwxyz0123456789.-]+:[0123456789]{1,5}/[abcdefghijklmnopqrstuvwxyz0123456789/_-]+$ ]]; then return 0; fi
  echo "strih-box $1: STRIH_SHADING_LIGHTS_URL '$3' must be http://HOST:PORT/PATH or none, and none on the stream role (issue 1599)" >&2
  return 1
}

# _strih_box_power_limit_ok NAME WATTS -> rc 0 for the processor's steady power limit that this box's cooling holds
# (issue 1753): 35..150 or none = the firmware's own (strih_lx_pl1_watts).
_strih_box_power_limit_ok() {
  local LC_ALL=C
  if [ "$2" = none ]; then return 0; fi
  if [[ "$2" =~ ^[123456789][0123456789]{1,2}$ ]] && [ "$2" -ge 35 ] && [ "$2" -le 150 ]; then return 0; fi
  echo "strih-box $1: STRIH_POWER_LIMIT_W '$2' must be 35..150 or none (issue 1753)" >&2
  return 1
}

# _strih_box_vswitcher_screens_ok NAME ROLE WINDOW MODES -> rc 0 for the window with vswitcher's page (yes or no) and the
# modes of its screens (`CONNECTOR=WxH@Hz ...` or none, issue 1760); no and none on the stream role.
_strih_box_vswitcher_screens_ok() {
  local LC_ALL=C m
  case "$2:$3" in strih:yes | *:no) ;; *)
    echo "strih-box $1: STRIH_VSWITCHER_PAGE_WINDOW '$3' must be yes or no, and no on the stream role (issue 1760)" >&2; return 1 ;;
  esac
  if [ "$4" = none ]; then return 0; fi
  if [ "$2" = strih ] && [ -n "$4" ]; then
    for m in $4; do [[ "$m" =~ ^[A-Za-z0-9-]+=[0-9]{3,4}x[0-9]{3,4}@[0-9]{2,3}$ ]] || { m=""; break; }; done
    if [ -n "$m" ]; then return 0; fi
  fi
  echo "strih-box $1: STRIH_VSWITCHER_SCREEN_MODES '$4' must be CONNECTOR=WxH@Hz ... or none, and none on the stream role (issue 1760)" >&2
  return 1
}

# _strih_box_streamer_bits_ok NAME ROLE BITS -> rc 0 for the rate of streamer's picture, bits a second (issue 1794):
# 5000000..80000000, or none = the engine's own; none on the strih role, which has no streamer.
_strih_box_streamer_bits_ok() {
  local LC_ALL=C
  if [ "$3" = none ]; then return 0; fi
  if [ "$2" = stream ] && [[ "$3" =~ ^[123456789][0123456789]{6,7}$ ]] && [ "$3" -ge 5000000 ] && [ "$3" -le 80000000 ]; then return 0; fi
  echo "strih-box $1: STRIH_STREAMER_PICTURE_BITS '$3' must be 5000000..80000000 or none, and none on the strih role (issue 1794)" >&2
  return 1
}
