#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants + pure functions, no other top-level statement) -- the scripts/lib
# convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/display-owner.sh -- vstack issue 51 (tracked on issue 1599): who drives a camera box's HDMI.
# Three programs can: camera-box's own preview (fbdev writes to /dev/fb0, ON by default on every camera box, no
# --display needed: vstack:cambox/src/main.rs), the rig's painter / program monitor on cam2, and vstack's vdisplay (DRM master).
# Two at once overwrite or lock out each other, so the box fact names ONE owner:
#   `vdisplay` in MEDIABOX_SERVICES of scripts/mediabox-boxes/<cam>.env -> vdisplay
#   else cam2                                                          -> rig (TEST painter, EVENT monitor)
#   else                                                               -> camera-box (its preview)
# vdisplay takes over through ONE camera-box drop-in with CAMERA_BOX_NO_DISPLAY=1, the opt-out camera-box checks
# before --display and its config. Removing the file gives the HDMI back exactly as it was: no other file changes.
# Writer: scripts/lib/vdisplay-cambox.sh. Readers: rig-test-feed.sh (TEST refuses), cambox-intercom-burn.sh (an
# E2E burn unit reads no drop-in). Tests: tests/python/test_vdisplay_cambox_1599.py.

# Sorts after every other camera-box drop-in (zz-event-program-display.conf unsets the opt-out).
DISPLAY_OWNER_DROPIN="${DISPLAY_OWNER_DROPIN:-/etc/systemd/system/camera-box.service.d/zzz-vdisplay-owns-hdmi.conf}"
_DISPLAY_OWNER_LIB="${BASH_SOURCE[0]%/*}"
[ "$_DISPLAY_OWNER_LIB" != "${BASH_SOURCE[0]}" ] || _DISPLAY_OWNER_LIB=.

# display_owner_dropin_text -> the drop-in. The empty UnsetEnvironment= resets the list the EVENT drop-in fills.
display_owner_dropin_text() {
  printf '%s\n' "# vstack issue 51: vdisplay drives this box's HDMI, so camera-box runs without its preview." \
    "# Written and removed by scripts/vdisplay-install.sh --apply --box <name>; never by hand." \
    "[Service]" "UnsetEnvironment=" "Environment=CAMERA_BOX_NO_DISPLAY=1"
}

# display_owner BOX -> vdisplay | rig | camera-box; rc 1 + the reason for a camera box whose fact cannot be read.
# DISPLAY_OWNER_FACTS = the facts directory (default: this tree's scripts/mediabox-boxes).
display_owner() {
  local box="${1-}" file line services=""
  file="${DISPLAY_OWNER_FACTS:-$_DISPLAY_OWNER_LIB/../mediabox-boxes}/${box}.env"
  [ -r "$file" ] || { echo "display-owner: no readable box fact for '${box}' (scripts/mediabox-boxes/${box}.env)" >&2; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in MEDIABOX_SERVICES=*) services="${line#*=}" ;; esac
  done <"$file"
  [ -n "$services" ] || { echo "display-owner: ${box} declares no MEDIABOX_SERVICES" >&2; return 1; }
  case " $services " in *" vdisplay "*) echo vdisplay; return 0 ;; esac
  if [ "$box" = cam2 ]; then echo rig; else echo camera-box; fi
}
