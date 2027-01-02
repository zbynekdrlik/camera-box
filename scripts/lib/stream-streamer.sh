#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/stream-streamer.sh -- issue 1744: streamer (zbynekdrlik/streamer) on a stream box, the program that takes
# over the broadcast from OBS (owner 28.12.2026). setup-strih step 16p puts the pinned release
# (scripts/streamer-release.pin) beside OBS and does not start it: both want the port of the strih's program, the
# Dante device and the encoder. Which program makes the broadcast is changed on the box by `stream-program`
# (scripts/stream-program.sh). Every box of the role `stream` gets it.
#
# What is true of the box comes from the facts OBS uses, so the two cannot drift apart:
#   engine.env   the broadcast to OBS's own address and key, the strih, the JPEG XS port, how long a picture waits for
#                what is sent again (the hold of OBS's input), the delays of picture and sound, Dante's network card,
#                RX1 and RX2 of OBS's own Dante device (the site file of strih-dante-input.sh), the room that stays
#                free on the disk; --pre and --post come with presenter issue 1185. What people change on the page
#                Nastavenia counts more than these first values (issue 1747)
#   out.env      the home folder, where OBS records too
#   <unit>.d/10-mediabox.conf   the cores of OBS, and no start while OBS runs or is switched on
#   streamer.target.d + streamer-gate.service   a target has no condition, so it needs a unit that has one
#   user@.service.d/streamer-rtprio.conf        the user's units may ask for a real-time priority; only the engine's does
#   strih-obs.service.d/30-streamer.conf        OBS does not start beside a streamer that runs
#
# Seams (tests): those of released-app.sh, STREAM_STREAMER_ROOT (a prefix of /etc, /run and /usr/local),
# STRIH_DANTE_INPUT_IFACE, STRIH_DANTE_INPUT_SITE_FILE; dpkg-query, apt-get, systemd-tmpfiles, prlimit and systemctl on PATH.
# Tests: tests/python/test_stream_streamer_1744.py.

STREAMER_PARTS=(streamer-engine.service streamer-final.service streamer-ndi.service streamer-out.service streamer-pages.service
  streamer-server.service streamer-tray.service streamer-view.service)   # final since 1.1.0: PGM on the page as it goes out
STREAMER_UNITS=("${STREAMER_PARTS[@]}" streamer.target streamerpages.slice)
STREAMER_SHARE_GROUP=video
# who may change a running broadcast; dcontroller-page is only the press a person confirmed in its page (streamer issue 30); mcontrol-page is its name from 3.1.2027 on (issue 1728)
STREAMER_PEOPLE="companion,page,dcontroller-page,mcontrol-page"
STREAMER_KEEP_FREE_GB=20   # the recordings lie on the disk of the system
# Chromium of streamer-pages, then the icon (streamer docs/INSTALL.md)
STREAMER_PACKAGES=(libasound2t64 libatk-bridge2.0-0t64 libatspi2.0-0t64 libcairo2 libcups2t64 libgbm1 libnss3
  libpango-1.0-0 libxcomposite1 libxdamage1 libxfixes3 libxkbcommon0 libxrandr2 libgtk-3-0t64 libayatana-appindicator3-1)

if ! declare -F released_app_fetch >/dev/null; then
  # shellcheck source=scripts/lib/released-app.sh
  . "$(dirname "${BASH_SOURCE[0]}")/released-app.sh"
fi
if ! declare -F mediabox_install_grade_row >/dev/null; then
  # shellcheck source=scripts/lib/mediabox-install.sh
  . "$(dirname "${BASH_SOURCE[0]}")/mediabox-install.sh"
fi
if ! declare -F nstack_grade_row >/dev/null; then
  # shellcheck source=scripts/lib/nstack-release.sh
  . "$(dirname "${BASH_SOURCE[0]}")/nstack-release.sh"
fi

# stream_streamer_wanted -> rc 0 on a stream box, 1 on another, 2 when the facts are unreadable.
stream_streamer_wanted() {
  local role
  role="$(strih_box_role)" || return 2
  [ "$role" = stream ]
}

# _stream_streamer_hears -> `"CHANNEL@DEVICE" "CHANNEL@DEVICE"`, left and right as OBS hears them; without it the new
# device hears nothing and the broadcast is silent. A subscription made in Dante Controller counts more.
_stream_streamer_hears() {
  local rows dev chan out=()
  rows="$(strih_dante_input_site_rows "$(strih_dante_input_site_file)")" || return 1
  while IFS=$'\t' read -r _ dev chan; do out+=("\"${chan}@${dev}\""); done <<<"$rows"
  [ "${#out[@]}" -ge 2 ] || { echo "streamer: OBS hears ${#out[@]} Dante channel, the broadcast needs left and right" >&2; return 1; }
  printf '%s\n' "${out[*]:0:2}"
}

# stream_streamer_engine_env -> engine.env from the loaded facts; rc 1 + a line when one is missing.
stream_streamer_engine_env() {
  local box key strih port latency hold sound iface hears v bits
  box="$(strih_lx_hostname)" && key="$(obs_box_stream_key)" && strih="$(strih_jxs_venue_strih_fact STRIH_HOSTNAME)" \
    && port="$(strih_box_fact STRIH_JXS_PROGRAM_PORT)" && latency="$(strih_box_fact STRIH_JXS_PROGRAM_PIN_MS)" \
    && hold="$(strih_jxs_program_resend_hold)" && sound="$(strih_box_fact STRIH_PROGRAM_AUDIO_SYNC_MS)" \
    && iface="$(_strih_dante_input_iface)" && hears="$(_stream_streamer_hears)" \
    && bits="$(strih_box_fact STRIH_STREAMER_PICTURE_BITS)" || return 1
  for v in "$port" "$latency" "$hold" "$sound"; do
    [[ "$v" =~ ^[0123456789]+$ ]] || { echo "streamer: a port or a delay of ${box} is '${v}', not a number (STRIH_JXS_PROGRAM_*, STRIH_PROGRAM_AUDIO_SYNC_MS)" >&2; return 1; }
  done
  if [ "$bits" = none ]; then bits=""; else bits=" --picture-bits ${bits}"; fi   # issue 1794
  printf '%s\n' "# mediabox issue 1744, written by setup-strih step 16p from the facts of this box" \
    "OPTIONS=--box ${box} --restreamer ${OBS_BOX_STREAM_RTMP_SERVER}/${key} --strih ${strih} --listen 0.0.0.0:${port} --hold-ms ${hold} --latency-ms ${latency} --sound-ms ${sound} --dante ${iface} --dante-name ${box}-streamer --people ${STREAMER_PEOPLE} --keep-free-gb ${STREAMER_KEEP_FREE_GB}${bits} --hears ${hears}"
}
stream_streamer_out_env() {
  printf '%s\n' "# mediabox issue 1744, written by setup-strih step 16p" "FOLDER=$1"
}

stream_streamer_dropin_text() {
  local mask
  mask="$(released_app_obs_cores streamer)" || return 1
  printf '%s\n' "# mediabox issue 1744: the cores OBS has on this box, and never together with OBS" \
    "[Service]" "CPUAffinity=${mask}" "ExecCondition=${RELEASED_APP_OBS_OFF}"
}
stream_streamer_target_text() {
  printf '%s\n' "# mediabox issue 1744: does not start while OBS runs or is switched on" \
    "[Unit]" "Requires=streamer-gate.service" "After=streamer-gate.service"
}
stream_streamer_gate_text() {
  printf '%s\n' "# mediabox issue 1744: fails while OBS runs or is switched on, and streamer.target with it" \
    "[Unit]" "Description=streamer may start: OBS is off and gone (stream-program status)" "" \
    "[Service]" "Type=oneshot" "ExecStart=${RELEASED_APP_OBS_OFF}"
}
# only a streamer that runs holds OBS back, never one that is only chosen: OBS wins a doubt
stream_streamer_obs_text() {
  printf '%s\n' "# mediabox issue 1744: never beside streamer (stream-program changes between the two)" \
    "[Service]" "ExecCondition=/bin/sh -c '! systemctl --user is-active --quiet streamer-engine.service'"
}

# issue 1777 (streamer issue 34): soft 0, so nobody has the priority who does not ask for it, and OBS keeps none (issue 1357).
STREAMER_RTPRIO=10
# issue 1794: streamer's own file with the rate; beside the option in engine.env its engine does not start
STREAMER_TRIAL=.config/systemd/user/streamer-engine.service.d/90-rate-trial.conf
_stream_streamer_rtprio_file() { printf '%s' "${STREAM_STREAMER_ROOT:-}/etc/systemd/system/user@.service.d/streamer-rtprio.conf"; }
stream_streamer_rtprio_text() {
  printf '%s\n' "# mediabox issue 1777: streamer's engine comes before the other programs (its unit asks with LimitRTPRIO=)" \
    "[Service]" "LimitRTPRIO=0:${STREAMER_RTPRIO}"
}
# _stream_streamer_rtprio_now USER -> `PID SOFT HARD` of the user's running manager; nothing when none runs.
_stream_streamer_rtprio_now() {
  local pid have
  pid="$(systemctl show -p MainPID --value "user@$(id -u "$1").service" 2>/dev/null || true)"
  case "$pid" in '' | 0 | *[!0123456789]*) return 0 ;; esac
  have="$(prlimit --pid "$pid" --rtprio --noheadings --output SOFT,HARD 2>/dev/null || true)"
  echo "$pid $have"
}
# the file, and the manager that runs, which would otherwise wait for the next start of the computer. Never lowered.
_stream_streamer_rtprio_apply() {
  local file before pid soft hard; file="$(_stream_streamer_rtprio_file)"
  before="$(cat "$file" 2>/dev/null || true)"
  install -d "${file%/*}" && obs_box_write_if_changed_rendered "$file" 0644 "$(id -un):$(id -gn)" streamer stream_streamer_rtprio_text || return 1
  [ "$before" = "$(cat "$file")" ] || systemctl daemon-reload || { echo "streamer: systemctl daemon-reload failed" >&2; return 1; }
  read -r pid soft hard <<<"$(_stream_streamer_rtprio_now "$1")" || true
  [ -n "$pid" ] && ! _strih_jxs_rlimit_at_least "$hard" "$STREAMER_RTPRIO" || return 0
  prlimit --pid "$pid" --rtprio="${soft:-0}:${STREAMER_RTPRIO}" \
    || echo "  WARN: streamer's engine gets its priority only when the computer starts again (prlimit refused, issue 1777)"
}

# stream_streamer_files HOME -> `PATH under HOME|MODE|RENDERER ARG...` of each file that is ours.
# issue 1762 (owner 30.12.2026): streamer's page as a window. Not named streamer-*, stream-program waits for the end of all
# of those before it starts OBS. Without --ignore-gpu-blocklist it takes two cores. It takes only the
# processor time nothing else wants, and no CPUWeight=: one weight changes the share of every other service (issue 1760).
STREAMER_WINDOW="window-streamer.service"
stream_streamer_window_text() {
  cat <<'UNIT'
# mediabox issue 1762, written by setup-strih step 16p
[Unit]
Description=streamer: its page as a window on the screen
PartOf=streamer.target
After=streamer-server.service
StartLimitIntervalSec=0

[Service]
Environment=DISPLAY=:0
CPUSchedulingPolicy=idle
# else Chrome shows its page of errors
ExecStartPre=/usr/bin/curl -fsS --retry 30 --retry-delay 1 --retry-connrefused -m 40 -o /dev/null http://127.0.0.1:8785/api/status
ExecStart=/usr/bin/google-chrome-stable --app=http://127.0.0.1:8785/ --user-data-dir=%h/.local/share/streamer-window --class=streamer-window --no-first-run --no-default-browser-check --disable-session-crashed-bubble --password-store=basic --start-maximized --lang=sk --ignore-gpu-blocklist
Restart=always
RestartSec=3
TimeoutStopSec=5

[Install]
WantedBy=streamer.target
UNIT
}

stream_streamer_files() {
  local u units=.config/systemd/user conf=.config/streamer
  for u in "${STREAMER_PARTS[@]}" "$STREAMER_WINDOW"; do echo "$units/$u.d/10-mediabox.conf|0644|stream_streamer_dropin_text"; done
  echo "$units/$STREAMER_WINDOW|0644|stream_streamer_window_text"
  echo "$units/streamer.target.d/10-mediabox.conf|0644|stream_streamer_target_text"
  echo "$units/streamer-gate.service|0644|stream_streamer_gate_text"
  echo "$units/strih-obs.service.d/30-streamer.conf|0644|stream_streamer_obs_text"
  echo "$conf/engine.env|0600|stream_streamer_engine_env"   # the key of the broadcast
  echo "$conf/out.env|0644|stream_streamer_out_env $1"
}

_stream_streamer_missing_packages() {
  local p
  for p in "${STREAMER_PACKAGES[@]}"; do
    # one line for each architecture: stream-snv has libraries of i386 beside ours
    dpkg-query -W -f '${Architecture} ${db:Status-Status}\n' "$p" 2>/dev/null | grep -qxE '(amd64|all) installed' || printf '%s\n' "$p"
  done
}

# _stream_streamer_state HOME -> one hash of what the running streamer was started from.
_stream_streamer_state() {
  # nothing of it is there before the first install
  { readlink "$1/.local/lib/streamer" || true
    cat "$1"/.config/systemd/user/streamer*.{service,target,slice} "$1"/.config/systemd/user/streamer*.d/* "$1"/.config/streamer/*.env "$(_stream_streamer_rtprio_file)" || true
  } 2>/dev/null | sha256sum
}

# stream_streamer_install ROOT HOME USER -> setup-strih step 16p. rc 1 + a stderr line on the first failure. It starts
# nothing; a streamer that makes the broadcast is restarted when something of it changed.
_stream_streamer_window_state() {
  cat "$1/.config/systemd/user/$STREAMER_WINDOW" "$1/.config/systemd/user/$STREAMER_WINDOW.d"/* 2>/dev/null | sha256sum || true
}

stream_streamer_install() {
  local root="${1:?tree required}" home="${2:?home required}" user="${3:?user required}"
  local tag archive group lib units path mode render missing before window u rc=0 fs="${STREAM_STREAMER_ROOT:-}"
  local own; own="$(id -un):$(id -gn)"
  stream_streamer_wanted || rc=$?
  [ "$rc" != 2 ] || return 1
  [ "$rc" = 0 ] || { echo "  no streamer on this box (the role is not stream)"; return 0; }
  # every text is rendered once before anything is written
  while IFS='|' read -r path mode render; do
    # shellcheck disable=SC2086  # a renderer and its argument; the home of a user has no space
    $render >/dev/null || return 1
  done < <(stream_streamer_files "$home")
  tag="$(released_app_tag streamer "$root")" && archive="$(released_app_fetch streamer "$root")" && group="$(id -gn "$user")" || return 1
  mapfile -t missing < <(_stream_streamer_missing_packages)
  if [ "${#missing[@]}" -gt 0 ]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}" \
      || { echo "streamer: apt-get install ${missing[*]} failed" >&2; return 1; }
  fi
  before="$(_stream_streamer_state "$home")" window="$(_stream_streamer_window_state "$home")"
  lib="$home/.local/lib" units="$home/.config/systemd/user"
  install -d -o "$user" -g "$group" "$home/.local" "$lib" "$home/.local/state" "$home/.local/state/streamer" \
    "$home/.local/state/streamer-pages" "$home/.config" "$home/.config/systemd" "$units" "$home/.config/streamer" || return 1
  released_app_unpack streamer "$archive" "$tag" "$lib" "$user" && released_app_link streamer "$tag" "$lib" "$user" || return 1
  for u in "${STREAMER_UNITS[@]}"; do
    obs_box_write_if_changed "$units/$u" 0644 "$user:$group" streamer < "$lib/streamer/systemd/$u" || return 1
  done
  while IFS='|' read -r path mode render; do
    install -d -o "$user" -g "$group" "$(dirname "$home/$path")" || return 1
    # shellcheck disable=SC2086  # as above
    obs_box_write_if_changed_rendered "$home/$path" "$mode" "$user:$group" streamer $render || return 1
  done < <(stream_streamer_files "$home")
  rm -f "$home/$STREAMER_TRIAL" "$home/.config/streamer/pages.env" || return 1   # nothing reads it since 0.13.0 (issue 1747)
  install -d "$fs/etc/tmpfiles.d" "$fs/usr/local/bin" || return 1
  obs_box_write_if_changed_rendered "$fs/etc/tmpfiles.d/streamer-share.conf" 0644 "$own" streamer \
    released_app_share_text streamer "$user" "$STREAMER_SHARE_GROUP" || return 1
  systemd-tmpfiles --create "$fs/etc/tmpfiles.d/streamer-share.conf" \
    || { echo "streamer: /run/vstack/share could not be made" >&2; return 1; }
  obs_box_write_if_changed "$fs/usr/local/bin/stream-program" 0755 "$own" streamer < "${root%/}/scripts/stream-program.sh" || return 1
  _stream_streamer_rtprio_apply "$user" || return 1
  if ! strih_session_apps_user_systemctl "$user" daemon-reload \
      || ! strih_session_apps_user_systemctl "$user" enable --quiet "${STREAMER_PARTS[@]}" "$STREAMER_WINDOW"; then
    echo "  WARN: the parts of streamer are not enabled -- once ${user} is logged in, run step 16p again"
  elif [ "$before" != "$(_stream_streamer_state "$home")" ]; then
    # does nothing while streamer is off; `restart` would start it
    strih_session_apps_user_systemctl "$user" try-restart streamer.target \
      || { echo "streamer: it makes the broadcast and did not start again -- stream-program status" >&2; return 1; }
  elif [ "$window" != "$(_stream_streamer_window_state "$home")" ] \
      && strih_session_apps_user_systemctl "$user" is-active --quiet streamer.target; then
    strih_session_apps_user_systemctl "$user" restart "$STREAMER_WINDOW" \
      || echo "  WARN: the window of streamer did not start -- systemctl --user status ${STREAMER_WINDOW}"
  fi
  echo "  streamer ${tag} is installed; which program makes the broadcast was not changed"
}

# stream_streamer_grade_rows ROOT HOME USER -> `OK|FAIL|NOTE|text` per line. Always rc 0.
stream_streamer_grade_rows() {
  local root="$1" home="$2" user="$3" bad="" u path mode render want got rc=0 fs="${STREAM_STREAMER_ROOT:-}"
  stream_streamer_wanted 2>/dev/null || rc=$?
  [ "$rc" != 2 ] || { echo "FAIL|(streamer) the box facts are unreadable"; return 0; }
  [ "$rc" = 0 ] || { echo "NOTE|(streamer) not on this box (the role is not stream)"; return 0; }
  released_app_grade_row streamer "$root" "$home" 16p
  for u in "${STREAMER_UNITS[@]}"; do
    cmp -s "$home/.config/systemd/user/$u" "$home/.local/lib/streamer/systemd/$u" || bad="$bad $u"
  done
  for u in "${STREAMER_PARTS[@]}" "$STREAMER_WINDOW"; do
    [ -L "$home/.config/systemd/user/streamer.target.wants/$u" ] || bad="$bad $u(not enabled)"
  done
  while IFS='|' read -r path mode render; do
    # shellcheck disable=SC2086  # as in the install
    want="$($render 2>/dev/null)" || want=""
    [ -n "$want" ] && [ "$(cat "$home/$path" 2>/dev/null)" = "$want" ] && [ "0$(stat -c %a "$home/$path")" = "$mode" ] \
      || bad="$bad ${path#.config/}"
  done < <(stream_streamer_files "$home")
  [ ! -e "$home/$STREAMER_TRIAL" ] || bad="$bad ${STREAMER_TRIAL##*/} is still there"
  cmp -s "$fs/usr/local/bin/stream-program" "${root%/}/scripts/stream-program.sh" || bad="$bad stream-program"
  got="$(_stream_streamer_missing_packages | tr '\n' ' ')"
  [ -z "$got" ] || bad="$bad packages: ${got% }"
  if [ -z "$bad" ]; then echo "OK|(streamer-config) its units, their conditions, its options and stream-program are as the facts say"
  else echo "FAIL|(streamer-config) not as the facts say:${bad} -- re-run setup-strih.sh step 16p"; fi
  got="$(stat -c '%U:%G %a' "$fs/run/vstack/share" 2>/dev/null || true)"
  if [ "$got" = "${user}:${STREAMER_SHARE_GROUP} 750" ]; then echo "OK|(streamer-share) /run/vstack/share is ${got}"
  else echo "FAIL|(streamer-share) /run/vstack/share is '${got:-absent}', wanted ${user}:${STREAMER_SHARE_GROUP} 750 -- systemd-tmpfiles --create"; fi
  read -r _ _ got <<<"$(_stream_streamer_rtprio_now "$user")" || true
  if [ "$(cat "$(_stream_streamer_rtprio_file)" 2>/dev/null)" != "$(stream_streamer_rtprio_text)" ]; then
    echo "FAIL|(streamer-priority) $(_stream_streamer_rtprio_file) is not as rendered -- re-run setup-strih.sh step 16p"
  elif [ -n "$got" ] && ! _strih_jxs_rlimit_at_least "$got" "$STREAMER_RTPRIO"; then
    echo "FAIL|(streamer-priority) the session that runs allows ${got}, wanted ${STREAMER_RTPRIO}: step 16p again, or when the computer starts"
  else echo "OK|(streamer-priority) its engine may have a real-time priority up to ${STREAMER_RTPRIO}"; fi
  if stream_streamer_chosen "$home"; then echo "NOTE|(streamer-state) streamer is chosen on this box"
  else echo "NOTE|(streamer-state) OBS is chosen on this box"; fi
}

# stream_streamer_chosen HOME -> rc 0 when stream-program chose streamer (issue 1777: verify-strih asks it)
stream_streamer_chosen() { [ -L "${1:?home}/.config/systemd/user/default.target.wants/streamer.target" ]; }

# stream_streamer_live_grade STATUS_JSON PIN_TAG -> one row about the streamer that makes the broadcast. Only "ok" passes.
stream_streamer_live_grade() {
  local got state ver health why
  got="$(printf '%s' "${1-}" | python3 -c 'import json, sys
d = json.load(sys.stdin)
print(d["state"], d["version"], d["health"], " ".join("; ".join(d["problems"]).split()))' 2>/dev/null)" || got=""
  read -r state ver health why <<< "$got" || true
  if [ -z "$health" ]; then bad "(streamer-live) no status on http://127.0.0.1:8785/api/status -- stream-program status"
  elif [ "v$ver" != "${2-}" ]; then bad "(streamer-live) runs v${ver}, the pin is ${2:-unreadable}"
  elif [ "$state" != on ]; then bad "(streamer-live) it is chosen and switched ${state}: nothing makes the broadcast"
  elif [ "$health" != ok ]; then bad "(streamer-live) v${ver} says ${health}: ${why:-no reason given}"
  else ok "(streamer-live) v${ver} makes the broadcast, no problem told"; fi
}

# stream_streamer_rate_grade OUTPUTS_JSON BITS -> one row: the running engine writes the picture at the rate of the facts (issue 1794)
stream_streamer_rate_grade() {
  local got want="${2-}"
  got="$(printf '%s' "${1-}" | python3 -c 'import json, sys; print(json.load(sys.stdin)["encoding"]["picture"]["kbit"])' 2>/dev/null)" || got=""
  if [ -z "$got" ]; then bad "(streamer-rate) no rate on http://127.0.0.1:8785/api/v1/outputs -- stream-program status"
  elif [ "$want" = none ]; then ok "(streamer-rate) its picture has ${got} kbit/s, its own"
  elif [ "${got}000" = "$want" ]; then ok "(streamer-rate) its picture has ${got} kbit/s"
  else bad "(streamer-rate) its picture has ${got} kbit/s, the fact says ${want%000} -- re-run setup-strih.sh step 16p"; fi
}

stream_streamer_grade_report() {
  local s d
  while IFS='|' read -r s d; do
    case "$s" in OK) ok "$d" ;; NOTE) note "$d" ;; *) bad "$d" ;; esac
  done < <(stream_streamer_grade_rows "$@"; mediabox_install_grade_row "$1" "$(strih_box_loaded_name)"; nstack_grade_row "$1")   # issue 1791
}
