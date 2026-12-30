#!/usr/bin/env bash
# strih-cutter -- issue 1656: which program cuts on this strih, OBS or vswitcher. Run on the strih as the user of
# the desktop. Kept over a reboot. The two are never there together: both take the cameras' ports.
#
#   strih-cutter status      what is chosen and what runs (reads only)
#   strih-cutter vswitcher   OBS off, vswitcher on, the camera lamps and the intercom follow it; when it does not come up, back to OBS
#   strih-cutter obs         vswitcher off, OBS on, the lamps and the intercom follow OBS
#
# The picture is gone from the stop of one until the other has started. rc 0 = done and read back; 1 = not done
# (what runs is said); 4 = the change is done and the lamps or the intercom did not follow.
# The intercom restarts at a change (the crew hears nothing for some seconds): its hub for vswitcher is another release,
# because the phones' picture comes from the program that cuts (issue 1658, scripts/lib/strih-intercom-vswitcher.sh).
# OBS is switched through obs-rig (issue 1561), which keeps its "off" over a reboot.
# Seams (tests): STRIH_CUTTER_OBS_URL, STRIH_CUTTER_VS_URL, STRIH_CUTTER_WAIT_S, STRIH_CUTTER_STEADY_S, STRIH_CUTTER_TALLY_DIR,
# STRIH_CUTTER_HUB_LIB, STRIH_CUTTER_HUB_DROPINS; systemctl,
# curl and sudo on PATH.
set -euo pipefail

OBS_URL="${STRIH_CUTTER_OBS_URL:-http://127.0.0.1:8897}"
VS_URL="${STRIH_CUTTER_VS_URL:-http://127.0.0.1:8780}"
WAIT_S="${STRIH_CUTTER_WAIT_S:-40}"
STEADY_S="${STRIH_CUTTER_STEADY_S:-3}"
TALLY_DIR="${STRIH_CUTTER_TALLY_DIR:-/etc/systemd/system/strih-tally.service.d}"
HUB_LIB="${STRIH_CUTTER_HUB_LIB:-/usr/local/lib/intercom-vswitcher}"
HUB_LIVE="${STRIH_CUTTER_HUB_DROPINS:-/etc/systemd/system/intercom-hub.service.d}/60-vswitcher.conf"
HUB=intercom-hub.service
PICTURE=intercom-picture.service
OBS=strih-obs.service
ENGINE=vswitcher-engine.service
PARTS=("$ENGINE" vswitcher-live.service vswitcher-media.service vswitcher-pages.service vswitcher-view.service)
ALWAYS=(vswitcher-server.service vswitcher-tray.service)
PAGE_WINDOW=vswitcher-page-app.service   # issue 1760: where it is installed, the page is the only window of vswitcher

say() { echo "strih-cutter: $*"; }
user() { systemctl --user "$@"; }
# word UNIT -> its ActiveState; `unread` when systemd does not answer, never a guess
word() { user show -p ActiveState --value "$1" 2>/dev/null || echo unread; }

# wait_for WHAT COMMAND... -> rc 0 as soon as COMMAND succeeds, 1 after WAIT_S
wait_for() {
  local what="$1" n
  shift
  for ((n = 0; n < WAIT_S; n++)); do
    if "$@"; then return 0; fi
    sleep 1
  done
  say "after ${WAIT_S} s still not: ${what}" >&2
  return 1
}
gone() { case "$(word "$1")" in inactive | failed) return 0 ;; *) return 1 ;; esac; }
runs() { [ "$(word "$1")" = active ]; }
# the server answers also while the engine starts again and again, so the engine must stay the same process
vs_up() {
  local pid
  runs "$ENGINE" && curl -fsS -m 3 -o /dev/null "$VS_URL/api/status" 2>/dev/null || return 1
  pid="$(user show -p MainPID --value "$ENGINE")" && sleep "$STEADY_S" || return 1
  runs "$ENGINE" && [ "$(user show -p MainPID --value "$ENGINE")" = "$pid" ]
}

obs_switch() { curl -fsS -m 130 -o /dev/null -X PUT -H 'Content-Type: application/json' -d "{\"state\":\"$1\"}" "$OBS_URL/api/state"; }

# outputs -> vswitcher-output@CONNECTOR.service for each --output of engine.env
outputs() {
  local c
  { grep -oE -- '--output [^ =]+' "$HOME/.config/vswitcher/engine.env" || true; } | while read -r _ c; do
    printf 'vswitcher-output@%s.service\n' "$c"
  done
}

# tally SOURCE -> strih-tally follows obs | vswitcher; a box without strih-tally has nothing to do
tally() {
  local unit line addr="${VS_URL#*://}"
  unit="$(systemctl show -p FragmentPath --value strih-tally.service)" || return 1
  [ -n "$unit" ] || return 0
  if [ "$1" = vswitcher ]; then
    line="$(sed -n 's/^ExecStart=//p' "$unit" | sed -E "s#--obs [^ ]+#--vswitcher ws://${addr}/api/v1/ws#")"
    case "$line" in *" --vswitcher "*) ;; *) say "strih-tally's command line has no --obs to change" >&2; return 1 ;; esac
    sudo -n install -d -m 0755 "$TALLY_DIR" || return 1
    printf '%s\n' "# camera-box issue 1656: written by strih-cutter while vswitcher cuts" "[Service]" "ExecStart=" "ExecStart=$line" \
      | sudo -n tee "$TALLY_DIR/50-vswitcher.conf" >/dev/null || return 1
  else
    sudo -n rm -f "$TALLY_DIR/50-vswitcher.conf" || return 1
  fi
  sudo -n systemctl daemon-reload && sudo -n systemctl restart strih-tally.service
}

hub_up() {
  local pid
  systemctl is-active --quiet "$HUB" && pid="$(systemctl show -p MainPID --value "$HUB")" && sleep "$STEADY_S" || return 1
  systemctl is-active --quiet "$HUB" && [ "$(systemctl show -p MainPID --value "$HUB")" = "$pid" ]
}

# hub SOURCE -> the hub that takes the phones' picture from obs | vswitcher. A hub that does not run with vswitcher
# gives way to the one of OBS: the crew's sound comes before the phones' picture.
hub() {
  if [ "$1" = vswitcher ]; then
    [ -s "$HUB_LIB/hub.conf" ] || return 0   # not installed here
    if cmp -s "$HUB_LIB/hub.conf" "$HUB_LIVE"; then return 0; fi
    if sudo -n install -m 0644 "$HUB_LIB/hub.conf" "$HUB_LIVE" && sudo -n systemctl daemon-reload \
        && sudo -n systemctl enable --quiet --now "$PICTURE" && sudo -n systemctl restart "$HUB" \
        && wait_for "the intercom runs" hub_up; then
      return 0
    fi
    say "the intercom for vswitcher did not come up: back to the one of OBS" >&2
    hub obs || say "THE INTERCOM DOES NOT RUN: journalctl -u $HUB" >&2
    return 1
  fi
  [ -e "$HUB_LIVE" ] || return 0
  sudo -n rm -f "$HUB_LIVE" && sudo -n systemctl daemon-reload || return 1
  sudo -n systemctl restart "$HUB" && wait_for "the intercom runs" hub_up || return 1
  sudo -n systemctl disable --quiet --now "$PICTURE"
}

# The page and its icon go on (they say "off"). The parts are disabled too, not only the target: a press of "on" in
# the page starts the target, and next to OBS it must find nothing to start.
vs_off() {
  local out
  mapfile -t out < <(outputs)
  user stop vswitcher.target || return 1
  user disable --quiet vswitcher.target "${PARTS[@]}" "${out[@]}" || return 1
  wait_for "the engine of vswitcher has ended" gone "$ENGINE"
}

to_obs() {
  vs_off || { say "vswitcher could not be ended; OBS is left as it is ($(word "$OBS"))" >&2; return 1; }
  obs_switch on || { say "obs-rig did not switch OBS on" >&2; return 1; }
  wait_for "OBS runs" runs "$OBS"
}

to_vswitcher() {
  local out parts=("${PARTS[@]}")
  if [ ! -e "$HOME/.config/systemd/user/$ENGINE" ] || [ ! -s "$HOME/.config/vswitcher/engine.env" ]; then
    say "vswitcher is not installed here; nothing was changed" >&2; return 1
  fi
  if [ -e "$HOME/.config/systemd/user/$PAGE_WINDOW" ]; then parts=("${parts[@]/#vswitcher-view.service/$PAGE_WINDOW}"); fi
  mapfile -t out < <(outputs)
  obs_switch off || { say "obs-rig did not switch OBS off; nothing else was changed" >&2; return 1; }
  if wait_for "OBS has ended" gone "$OBS" \
      && user enable --quiet "${parts[@]}" "${out[@]}" vswitcher.target "${ALWAYS[@]}" \
      && user start "${ALWAYS[@]}" vswitcher.target \
      && wait_for "vswitcher runs and answers" vs_up; then
    return 0
  fi
  say "vswitcher did not come up: back to OBS" >&2
  if to_obs; then say "OBS runs again" >&2; else say "OBS DOES NOT RUN EITHER" >&2; fi
  return 1
}

status() {
  echo "OBS: $(word "$OBS"), switched $(curl -fsS -m 5 "$OBS_URL/api/status" 2>/dev/null \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo unread)"
  echo "vswitcher: engine $(word "$ENGINE"), $(user is-enabled vswitcher.target 2>/dev/null || true)"
  if [ -e "$TALLY_DIR/50-vswitcher.conf" ]; then echo "lamps: vswitcher"; else echo "lamps: OBS"; fi
  if [ -e "$HUB_LIVE" ]; then echo "intercom: the picture of vswitcher"; else echo "intercom: the picture of OBS"; fi
}

case "${1:-}" in
  status) status ;;
  obs | vswitcher)
    "to_$1" || exit 1
    say "$1 cuts now"
    late=0
    tally "$1" || { say "the camera lamps do not follow $1" >&2; late=4; }
    hub "$1" || { say "the intercom does not follow $1" >&2; late=4; }
    exit "$late" ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
