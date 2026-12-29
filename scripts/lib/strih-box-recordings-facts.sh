#!/usr/bin/env bash
# airuleset:script-ok source-only lib (the recordings and lights fact validators of the strih box-fact loader, no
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
