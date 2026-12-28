#!/usr/bin/env bash
# airuleset:script-ok source-only library (never executed directly) -- sourced by strih-provision.sh for
# setup-strih.sh step 16m and verify-strih.sh item 50. Like every sibling in scripts/lib/ it must NOT set
# -euo pipefail: sourcing runs it in the CALLER's shell.
#
# scripts/lib/strih-recordings-keep.sh -- issues 1565 and 1726 (owner 28.12.2026): the INSTALL and the GRADE of
# the rule for operator recordings on the two strih boxes: they stay while there is room. The rule itself is
# scripts/strih-recordings-keep.sh; this lib never deletes a recording. Details and the steps for
# enabling it: .claude/rules/strih-recordings-keep.md.
#
#   * facts: STRIH_RECORDINGS_KEEP (2..99 service days that always stay) and STRIH_RECORDINGS_KEEP_TIMER (disabled |
#     enabled) on a strih box; both `none` on a stream box, which must have nothing of this installed
#     (scripts/lib/strih-box-recordings-facts.sh);
#   * the ORDER in setup-strih.sh, so that a run that fails, is killed, or is cut off by a power cut leaves
#     the rule off, also after a reboot:
#       1. strih_recordings_keep_off, before step 1;
#       2. strih_recordings_keep_install ROOT USER (step 16m): off again, then the files, the keep count
#          last. It never enables anything;
#       3. the final verify-strih.sh. setup gives it STRIH_REC_KEEP_SETUP=ready, which changes ONE row: a
#          timer declared `enabled` must then be exactly OFF. Every other verify wants it enabled + active;
#       4. strih_recordings_keep_turn_on, setup's last action, only after that verify has passed. It is the
#          ONE place that enables and starts the timer, and it checks the result with verify's own verdict.
#     Starting the timer runs nothing (Persistent=false).
#   * TWO switches, because systemctl itself may be what fails: the timer, and the keep-count file. The
#     script refuses to run without that file.
#   * strih_recordings_keep_grade_report ROOT USER: verify-strih's rows.
#
# Seams (tests; the deleting script has none): STRIH_REC_KEEP_ROOT (a prefix of /usr/local and /etc),
# STRIH_REC_KEEP_OWNER, STRIH_REC_KEEP_PYTHON (the import check), STRIH_REC_KEEP_STATUS_CMD; systemctl
# from PATH. STRIH_REC_KEEP_SETUP is no seam (above). Needs scripts/lib/obs-box-write.sh (sourced here when absent).

if ! declare -F _obs_box_write_text >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-write.sh"
fi

STRIH_REC_KEEP_SERVICE=strih-recordings-keep.service
STRIH_REC_KEEP_TIMER_UNIT=strih-recordings-keep.timer
STRIH_REC_KEEP_DIR=/usr/local/lib/camera-box/recordings-keep
STRIH_REC_KEEP_CONF=/etc/camera-box/strih-recordings-keep.conf
STRIH_REC_KEEP_WANTS="/etc/systemd/system/timers.target.wants/${STRIH_REC_KEEP_TIMER_UNIT}"
# Our own directories; setup creates and repairs them. Their parents belong to the system: only checked.
STRIH_REC_KEEP_OWN_DIRS=(/usr/local/lib/camera-box "$STRIH_REC_KEEP_DIR" /etc/camera-box)
# What is installed: <mode> <path>, the keep count LAST: without it the script refuses to run. The content
# is strih_recordings_keep_render's.
STRIH_REC_KEEP_FILES=(
  "0755 ${STRIH_REC_KEEP_DIR}/strih-recordings-keep.sh"
  "0644 ${STRIH_REC_KEEP_DIR}/strih_recordings_guard.py"
  "0644 ${STRIH_REC_KEEP_DIR}/obs_phase2.py"
  "0644 /etc/systemd/system/${STRIH_REC_KEEP_SERVICE}"
  "0644 /etc/systemd/system/${STRIH_REC_KEEP_TIMER_UNIT}"
  "0644 ${STRIH_REC_KEEP_CONF}"
)

strih_recordings_keep_count() { strih_box_fact STRIH_RECORDINGS_KEEP; }
strih_recordings_keep_timer() { strih_box_fact STRIH_RECORDINGS_KEEP_TIMER; }

_strih_rec_keep_err() { echo "strih-recordings-keep: $*" >&2; }

# strih_recordings_keep_render ROOT USER KEEP PATH -> the content PATH must have; rc 1 when a source is
# missing, or USER is root or not a plain user name.
strih_recordings_keep_render() {
  local LC_ALL=C root="$1" user="$2" keep="$3" path="$4" lower='abcdefghijklmnopqrstuvwxyz' digit='0123456789'
  case "${path##*/}" in
    strih-recordings-keep.sh | strih_recordings_guard.py | obs_phase2.py) cat -- "${root}/scripts/${path##*/}" ;;
    strih-recordings-keep.conf) printf 'STRIH_RECORDINGS_KEEP=%s\n' "$keep" ;;
    "$STRIH_REC_KEEP_TIMER_UNIT") cat -- "${root}/systemd/${path##*/}" ;;
    "$STRIH_REC_KEEP_SERVICE")
      if [ "$user" = root ] || ! [[ "$user" =~ ^[${lower}_][${lower}${digit}_-]{0,31}$ ]]; then
        _strih_rec_keep_err "the operator must be a plain user name, never root: '${user}'"; return 1
      fi
      [ "$(grep -c '^User=@USER@$' "${root}/systemd/${path##*/}.in")" = 1 ] \
        || { _strih_rec_keep_err "${root}/systemd/${path##*/}.in must hold exactly one User=@USER@ line"; return 1; }
      sed "s/^User=@USER@\$/User=${user}/" "${root}/systemd/${path##*/}.in" ;;
    *) return 1 ;;
  esac
}

# strih_recordings_keep_drift ROOT USER KEEP -> the installed paths that are missing or differ in content,
# mode or owner, one per line (none = all equal). rc 1 when the wanted content cannot be rendered.
strih_recordings_keep_drift() {
  local entry mode path dest want owner="${STRIH_REC_KEEP_OWNER:-root:root}"
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    mode="${entry%% *}"; path="${entry#* }"; dest="${STRIH_REC_KEEP_ROOT:-}${path}"
    want="$(strih_recordings_keep_render "$1" "$2" "$3" "$path" && printf x)" \
      || { _strih_rec_keep_err "cannot render ${path} from ${1} (${path##*/})"; return 1; }
    if [ ! -f "$dest" ] || [ -L "$dest" ] || [ "$(stat -c '%a %U:%G' -- "$dest" 2>/dev/null)" != "${mode#0} ${owner}" ] \
      || ! cmp -s -- "$dest" <(printf '%s' "${want%x}"); then
      printf '%s\n' "$dest"
    fi
  done
}

# _strih_rec_keep_value TEXT KEY -> KEY's value in KEY=value lines (empty when absent).
_strih_rec_keep_value() {
  local line
  while IFS= read -r line; do
    if [ "${line%%=*}" = "$2" ]; then printf '%s\n' "${line#*=}"; return 0; fi
  done <<<"$1"
}

# strih_recordings_keep_unsafe_dirs -> each directory from / down to our own ones that is missing, a
# symlink, not the owner's (root's), or writable by its group or by others; one line each, none = safe.
# Whoever can write to one of them could replace the deleting script or its keep count.
strih_recordings_keep_unsafe_dirs() {
  local root="${STRIH_REC_KEEP_ROOT:-}" owner="${STRIH_REC_KEEP_OWNER:-root:root}" target dir part st seen=" "
  local -a parts=()
  for target in "$STRIH_REC_KEEP_DIR" /etc/camera-box; do
    dir=""
    IFS=/ read -ra parts <<<"${target#/}"
    for part in "" "${parts[@]}"; do
      if [ -n "$part" ]; then dir="${dir}/${part}"; fi
      case "$seen" in *" ${dir:-/} "*) continue ;; esac
      seen="${seen}${dir:-/} "
      if [ -L "${root}${dir}" ] || [ ! -d "${root}${dir:-/}" ]; then
        echo "${root}${dir:-/} is missing or a symlink"
        continue
      fi
      st="$(stat -c '%U %a' -- "${root}${dir:-/}" 2>/dev/null)" || st=""
      if ! [[ "$st" =~ ^[^\ ]+\ [01234567]{3,4}$ ]] || [ "${st% *}" != "${owner%%:*}" ] || [ "$((8#${st#* } & 8#022))" -ne 0 ]; then
        echo "${root}${dir:-/} is not ${owner%%:*}'s, or is writable by its group or others (${st:-unread})"
      fi
    done
  done
}

# _strih_rec_keep_show UNIT -> "<LoadState> <ActiveState>", "unread unread" when systemd can't say.
_strih_rec_keep_show() {
  local out
  out="$(systemctl show -p LoadState -p ActiveState "$1" 2>/dev/null)" || out=""
  if [[ "$out" == *LoadState=?* ]] && [[ "$out" == *ActiveState=?* ]]; then
    printf '%s %s\n' "$(_strih_rec_keep_value "$out" LoadState)" "$(_strih_rec_keep_value "$out" ActiveState)"
  else
    echo "unread unread"
  fi
}

# strih_recordings_keep_off -> the rule is off now AND after a reboot: the timer disabled, its wants link
# and the keep count gone (what outlives a reboot goes first), then the timer and the service stopped.
# EVERY part is done even when another one fails. rc 0 only when all of it is proven.
strih_recordings_keep_off() {
  local root="${STRIH_REC_KEEP_ROOT:-}" rc=0 unit state
  if [ -e "${root}/etc/systemd/system/${STRIH_REC_KEEP_TIMER_UNIT}" ]; then
    systemctl disable "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot disable the timer"; rc=1; }
  fi
  rm -f -- "${root}${STRIH_REC_KEEP_WANTS}" || { _strih_rec_keep_err "cannot remove ${STRIH_REC_KEEP_WANTS}"; rc=1; }
  rm -f -- "${root}${STRIH_REC_KEEP_CONF}" || { _strih_rec_keep_err "cannot remove ${STRIH_REC_KEEP_CONF}"; rc=1; }
  for unit in "$STRIH_REC_KEEP_TIMER_UNIT" "$STRIH_REC_KEEP_SERVICE"; do
    state="$(_strih_rec_keep_show "$unit")"
    [ "$state" != "not-found inactive" ] || continue
    systemctl stop "$unit" || { _strih_rec_keep_err "cannot stop ${unit}"; rc=1; }
    state="$(_strih_rec_keep_show "$unit")"
    case "${state#* }" in
      inactive | failed) ;;
      *) _strih_rec_keep_err "${unit} is still '${state#* }' after its stop"; rc=1 ;;
    esac
  done
  return "$rc"
}

# _strih_rec_keep_write ROOT USER KEEP MODE PATH -> one installed file. obs_box_write_if_changed_rendered ends the whole
# setup through the caller's fail() when it can't write, so it runs in a subshell: the error comes back here.
_strih_rec_keep_write() {
  mkdir -p -- "${STRIH_REC_KEEP_ROOT:-}${5%/*}" || return 1
  ( obs_box_write_if_changed_rendered "${STRIH_REC_KEEP_ROOT:-}$5" "$4" "${STRIH_REC_KEEP_OWNER:-root:root}" \
      "recordings keep" strih_recordings_keep_render "$1" "$2" "$3" "$5" ) || return 1
  [ -f "${STRIH_REC_KEEP_ROOT:-}$5" ] && [ ! -L "${STRIH_REC_KEEP_ROOT:-}$5" ]
}

# strih_recordings_keep_import_check -> the INSTALLED guard can import its OBS client the way the service
# runs it (python3 -I, nothing is connected). rc 1 + the reason.
strih_recordings_keep_import_check() {
  local out rc=0
  out="$(timeout 30 "${STRIH_REC_KEEP_PYTHON:-/usr/bin/python3}" -I -B \
    "${STRIH_REC_KEEP_ROOT:-}${STRIH_REC_KEEP_DIR}/strih_recordings_guard.py" import-check 2>&1)" || rc=$?
  if [ "$rc" = 0 ] && [ "$out" = ok ]; then return 0; fi
  _strih_rec_keep_err "the installed guard can't import the OBS client (exit ${rc}: ${out:-no output}); the python3-websocket package comes with setup step 11"
  return 1
}

# strih_recordings_keep_remove -> a box without the rule (it is off already): our files go.
strih_recordings_keep_remove() {
  local entry dest gone=0
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    dest="${STRIH_REC_KEEP_ROOT:-}${entry#* }"
    if [ -e "$dest" ] || [ -L "$dest" ]; then
      rm -f -- "$dest" || { _strih_rec_keep_err "cannot remove ${dest}"; return 1; }
      gone=1
    fi
  done
  if [ "$gone" = 0 ]; then echo "  SKIP recordings keep: STRIH_RECORDINGS_KEEP none (issue 1565)"; return 0; fi
  systemctl daemon-reload || { _strih_rec_keep_err "daemon-reload failed"; return 1; }
  echo "  recordings keep: removed (STRIH_RECORDINGS_KEEP none, issue 1565)"
}

# _strih_rec_keep_put ROOT USER KEEP -> everything but the keep count and the timer, checked.
_strih_rec_keep_put() {
  local root="$1" user="$2" keep="$3" drift entry dir unsafe owner="${STRIH_REC_KEEP_OWNER:-root:root}"
  # every content is rendered once before anything is written
  drift="$(strih_recordings_keep_drift "$root" "$user" "$keep")" || return 1
  for dir in "${STRIH_REC_KEEP_OWN_DIRS[@]}"; do
    dir="${STRIH_REC_KEEP_ROOT:-}${dir}"
    if [ -L "$dir" ] || [ -L "${dir%/*}" ]; then _strih_rec_keep_err "${dir} or its parent is a symlink"; return 1; fi
    install -d -m 0755 -o "${owner%%:*}" -g "${owner#*:}" -- "$dir" || { _strih_rec_keep_err "cannot create or repair ${dir}"; return 1; }
  done
  unsafe="$(strih_recordings_keep_unsafe_dirs)" || { _strih_rec_keep_err "the directories cannot be checked"; return 1; }
  if [ -n "$unsafe" ]; then _strih_rec_keep_err "${unsafe//$'\n'/; }"; return 1; fi
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    [ "${entry#* }" != "$STRIH_REC_KEEP_CONF" ] || continue
    _strih_rec_keep_write "$root" "$user" "$keep" "${entry%% *}" "${entry#* }" \
      || { _strih_rec_keep_err "cannot write ${entry#* }"; return 1; }
  done
  if [ -n "$drift" ]; then
    systemctl daemon-reload || { _strih_rec_keep_err "daemon-reload failed"; return 1; }
  fi
  strih_recordings_keep_import_check || return 1
}

# strih_recordings_keep_install ROOT USER -> setup-strih step 16m: installed and OFF, ready to be turned
# on. rc 1 with a named reason on any failure, and then the rule is off too.
strih_recordings_keep_install() {
  local root="${1:?root required}" user="${2-}" keep want
  # OFF first, before a fact is read or a file is rendered. Nothing turns it on again before the end.
  strih_recordings_keep_off || { _strih_rec_keep_err "the recordings rule could not be turned off cleanly (above)"; return 1; }
  if ! keep="$(strih_recordings_keep_count)" || ! want="$(strih_recordings_keep_timer)"; then
    _strih_rec_keep_err "the box facts STRIH_RECORDINGS_KEEP / _TIMER cannot be read"; return 1
  fi
  if [ "$keep" = none ]; then strih_recordings_keep_remove; return; fi
  _strih_rec_keep_put "$root" "$user" "$keep" || return 1
  _strih_rec_keep_write "$root" "$user" "$keep" 0644 "$STRIH_REC_KEEP_CONF" \
    || { strih_recordings_keep_off || true; _strih_rec_keep_err "cannot write ${STRIH_REC_KEEP_CONF}"; return 1; }
  if [ "$want" != enabled ]; then
    echo "  recordings keep: installed, timer disabled: nothing is deleted (the dry run first, issue 1565)"
  else
    echo "  recordings keep: installed and off; the timer is turned on after the final verification has passed"
  fi
}

# strih_recordings_keep_turn_on -> turns the installed rule on when the box facts say so. The caller must
# have a verify-strih.sh that has just PASSED with STRIH_REC_KEEP_SETUP=ready. Then it enables and starts
# the timer, and checks it with verify's own timer verdict. rc 1 on any failure, and then the rule is off.
strih_recordings_keep_turn_on() {
  local keep want show row
  if ! keep="$(strih_recordings_keep_count)" || ! want="$(strih_recordings_keep_timer)"; then
    _strih_rec_keep_err "the box facts STRIH_RECORDINGS_KEEP / _TIMER cannot be read, so it is turned off again"
    strih_recordings_keep_off || true
    return 1
  fi
  if [ "$keep" = none ] || [ "$want" != enabled ]; then return 0; fi
  if ! systemctl enable "$STRIH_REC_KEEP_TIMER_UNIT" || ! systemctl start "$STRIH_REC_KEEP_TIMER_UNIT"; then
    _strih_rec_keep_err "the timer could not be enabled and started, so it is turned off again"
    strih_recordings_keep_off || true
    return 1
  fi
  show="$(systemctl show -p ActiveState "$STRIH_REC_KEEP_SERVICE" 2>/dev/null)" || show=""
  if ! row="$(_strih_rec_keep_timer_verdict enabled "$show")" || [[ "$row" != "PASS "?* ]] || [[ "$row" == *$'\n'* ]]; then
    _strih_rec_keep_err "verify's timer check does not pass (${row:-no answer}), so it is turned off again"
    strih_recordings_keep_off || true
    return 1
  fi
  echo "  recordings keep: timer enabled, next run at 05:30 (the newest ${keep} service days always stay, older recordings while there is room)"
}

# --- verify-strih item 50 ------------------------------------------------------------------------------
# One directory listing, one statfs and a few systemctl reads: nothing here opens or walks recordings.
# The space needed and "overdue" are the installed script's own answers (srk_need, SRK_OVERDUE_DAYS), so
# verify and the status command always agree.

# _strih_rec_keep_status USER -> the installed script's --status, run as USER (the recordings' owner).
_strih_rec_keep_status() {
  if [ -n "${STRIH_REC_KEEP_STATUS_CMD:-}" ]; then "$STRIH_REC_KEEP_STATUS_CMD"; return; fi
  local cmd=("${STRIH_REC_KEEP_ROOT:-}${STRIH_REC_KEEP_DIR}/strih-recordings-keep.sh" --status)
  if [ "$(id -un)" = "$1" ]; then timeout 30 "${cmd[@]}"; else timeout 30 sudo -n -u "$1" -- "${cmd[@]}"; fi
}

# A stream box: no file of ours, and systemd knows neither unit. An unread LoadState is a FAIL.
_strih_rec_keep_grade_absent() {
  local entry dest unit state found=""
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    dest="${STRIH_REC_KEEP_ROOT:-}${entry#* }"
    if [ -e "$dest" ] || [ -L "$dest" ]; then found="${found} ${dest}"; fi
  done
  for unit in "$STRIH_REC_KEEP_SERVICE" "$STRIH_REC_KEEP_TIMER_UNIT"; do
    state="$(systemctl show -p LoadState "$unit" 2>/dev/null)" || state=""
    [ "$state" = LoadState=not-found ] || found="${found} ${unit}(${state:-unread})"
  done
  if [ -n "$found" ]; then
    bad "(rec-keep) this box must not delete recordings (STRIH_RECORDINGS_KEEP none), but has:${found} -- re-run setup-strih.sh step 16m"
  else
    ok "(rec-keep) no recordings keep rule here (STRIH_RECORDINGS_KEEP none)"
  fi
}

_strih_rec_keep_grade_install() {   # ROOT USER KEEP
  local drift unit f unsafe
  if ! drift="$(strih_recordings_keep_drift "$1" "$2" "$3" 2>&1)"; then
    bad "(rec-keep-install) the wanted files cannot be rendered: ${drift//$'\n'/; }"; return 0
  fi
  for unit in "$STRIH_REC_KEEP_SERVICE" "$STRIH_REC_KEEP_TIMER_UNIT"; do
    for f in "${STRIH_REC_KEEP_ROOT:-}/etc/systemd/system/${unit}.d"/*; do
      if [ -e "$f" ]; then drift="${drift:+$drift$'\n'}the drop-in ${f}"; fi
    done
  done
  if ! unsafe="$(strih_recordings_keep_unsafe_dirs)"; then unsafe="the directories cannot be checked"; fi
  if [ -n "$unsafe" ]; then drift="${drift:+$drift$'\n'}${unsafe}"; fi
  if [ -n "$drift" ]; then
    bad "(rec-keep-install) missing, different, extra or unsafe: ${drift//$'\n'/, } -- re-run setup-strih.sh step 16m (a drop-in or a system directory's mode: by hand)"
  else
    ok "(rec-keep-install) the script, its helpers, the keep count $3 and both units are this checkout's, and only root can change them"
  fi
}

_strih_rec_keep_grade_client() {
  local why
  if why="$(strih_recordings_keep_import_check 2>&1)"; then
    ok "(rec-keep-client) the installed guard can import its OBS client (python3 -I)"
  else
    bad "(rec-keep-client) ${why//$'\n'/; } -- re-run setup-strih.sh"
  fi
}

# _strih_rec_keep_timer_verdict WANT SHOW -> one line, "PASS|NOTE|FAIL <row>", for WANT = enabled | disabled |
# ready. It calls no row printer, so it may run in a subshell: verify's row and the turn-on share it.
_strih_rec_keep_timer_verdict() {
  local enabled active svc
  enabled="$(systemctl is-enabled "$STRIH_REC_KEEP_TIMER_UNIT" 2>/dev/null || true)"
  active="$(systemctl is-active "$STRIH_REC_KEEP_TIMER_UNIT" 2>/dev/null || true)"
  svc="$(_strih_rec_keep_value "$2" ActiveState)"
  case "$1:${enabled%%$'\n'*}:${active%%$'\n'*}:${svc}" in
    enabled:enabled:active:*) echo "PASS (rec-keep-timer) enabled + active, as STRIH_RECORDINGS_KEEP_TIMER declares" ;;
    disabled:disabled:inactive:inactive | disabled:disabled:inactive:failed)
      echo "PASS (rec-keep-timer) disabled, as STRIH_RECORDINGS_KEEP_TIMER declares: nothing is deleted on this box" ;;
    ready:disabled:inactive:inactive | ready:disabled:inactive:failed)
      echo "NOTE (rec-keep-timer) off and ready: setup turns it on after this verification has passed" ;;
    *) echo "FAIL (rec-keep-timer) STRIH_RECORDINGS_KEEP_TIMER is $1, but the timer is '${enabled:-unread}' / '${active:-unread}' and the service '${svc:-unread}' -- run 'sudo scripts/strih-accept.sh' for this box with OBS running: it turns the timer on only after the verification has passed" ;;
  esac
}

_strih_rec_keep_grade_timer() {   # WANT SHOW
  local row
  row="$(_strih_rec_keep_timer_verdict "$1" "$2")" || row=""
  case "$row" in
    "PASS "?*) ok "${row#PASS }" ;;
    "NOTE "?*) note "${row#NOTE }" ;;
    "FAIL "?*) bad "${row#FAIL }" ;;
    *) bad "(rec-keep-timer) the timer cannot be checked (${row:-no answer})" ;;
  esac
}

# systemd keeps these per boot: 0 = the service has not run since the box booted.
_strih_rec_keep_grade_run() {   # SHOW
  local state sub result status mono
  state="$(_strih_rec_keep_value "$1" ActiveState)"
  sub="$(_strih_rec_keep_value "$1" SubState)"
  result="$(_strih_rec_keep_value "$1" Result)"
  status="$(_strih_rec_keep_value "$1" ExecMainStatus)"
  mono="$(_strih_rec_keep_value "$1" ExecMainStartTimestampMonotonic)"
  if [ -z "$state" ] || [ "$state" = failed ] || [ "$sub" = auto-restart ] || [ "$result" != success ] \
    || ! [[ "$mono" =~ ^[0123456789]+$ ]] || ! [[ "$status" =~ ^[0123456789]+$ ]]; then
    bad "(rec-keep-run) the last run failed or cannot be read (state '${state}', result '${result}', exit '${status}', start '${mono}') -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  elif [ "$state" = activating ] && [ "$sub" = start ]; then   # a oneshot that runs
    note "(rec-keep-run) it is running now -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  elif [[ "$mono" =~ ^0+$ ]]; then
    note "(rec-keep-run) it has not run since this boot (an older run: journalctl -u ${STRIH_REC_KEEP_SERVICE})"
  elif [ "$status" = 3 ]; then
    note "(rec-keep-run) the last run was held by a normal state (nothing was deleted after that) -- journalctl -u ${STRIH_REC_KEEP_SERVICE} says why"
  elif [ "$status" = 0 ]; then
    ok "(rec-keep-run) the last run succeeded"
  else
    bad "(rec-keep-run) the last run ended with exit ${status} -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  fi
}

# The free space and the overdue deletes, from ONE status read.
_strih_rec_keep_grade_status() {   # USER KEEP
  local out rc=0 err why dir keep days largest plan deletes free need after overdue problem=""
  err="$(mktemp)" || { bad "(rec-keep-space) no temp file for the status read"; bad "(rec-keep-overdue) no temp file for the status read"; return 0; }
  out="$(_strih_rec_keep_status "$1" 2>"$err")" || rc=$?
  why="$(tr '\n' ' ' < "$err" || true)"
  rm -f -- "$err"
  dir="$(_strih_rec_keep_value "$out" dir)"; keep="$(_strih_rec_keep_value "$out" keep)"
  days="$(_strih_rec_keep_value "$out" service_days)"; largest="$(_strih_rec_keep_value "$out" largest_day)"
  plan="$(_strih_rec_keep_value "$out" plan)"; deletes="$(_strih_rec_keep_value "$out" delete)"
  free="$(_strih_rec_keep_value "$out" free)"; need="$(_strih_rec_keep_value "$out" need)"
  after="$(_strih_rec_keep_value "$out" after)"; overdue="$(_strih_rec_keep_value "$out" overdue)"
  if [ "$rc" != 0 ] || [ -z "$dir" ] || ! [[ "$days" =~ ^[0123456789]{1,6}$ ]] || ! [[ "$deletes" =~ ^[0123456789]{1,6}$ ]] \
    || ! [[ "$largest" =~ ^[0123456789]{1,17}$ ]] || ! [[ "$free" =~ ^[0123456789]{1,17}$ ]] \
    || ! [[ "$after" =~ ^[0123456789]{1,17}$ ]] || ! [[ "$need" =~ ^[0123456789]{1,17}$ ]] || [ "$((10#$need))" -eq 0 ] || { [ "$overdue" != yes ] && [ "$overdue" != no ]; }; then
    problem="the recordings status cannot be read (exit ${rc}): ${why:-no output}"
  elif [ "$keep" != "$2" ]; then
    problem="the installed keep count is '${keep}', the fact says $2 -- re-run setup-strih.sh step 16m"
  elif [ "$plan" != ok ]; then
    problem="the plan refuses on ${dir}, so nothing would ever be deleted (plan '${plan:-unread}'): ${why:-no reason given}"
  elif [ "$((10#$days))" -gt 0 ] && [ "$((10#$largest))" -eq 0 ]; then
    problem="${dir}: ${days} service days but their largest size reads 0, so the status can't be trusted"
  fi
  if [ -n "$problem" ]; then
    bad "(rec-keep-space) ${problem}"
    bad "(rec-keep-overdue) ${problem}"
    return 0
  fi
  days=$((10#$days)); deletes=$((10#$deletes)); free=$((10#$free)); need=$((10#$need)); after=$((10#$after))
  if [ "$free" -ge "$need" ]; then
    ok "(rec-keep-space) ${dir}: $((free / 1000000000)) GB free, the next service needs $((need / 1000000000)) GB"
  elif [ "$after" -ge "$need" ]; then
    note "(rec-keep-space) ${dir}: $((free / 1000000000)) GB free, the next service needs $((need / 1000000000)) GB: the next run makes the room (${deletes} recordings)"
  else
    bad "(rec-keep-space) ${dir}: only $((free / 1000000000)) GB free, the next service needs $((need / 1000000000)) GB -- it may not fit, also after the next run"
  fi

  if [ "$overdue" = yes ]; then
    bad "(rec-keep-overdue) ${dir} holds ${days} service days and not the room for the next one: the deletes are overdue (${deletes} recordings). A box that is off at 05:30 needs a person's run in an agreed off-air slot: .claude/rules/strih-recordings-keep.md"
  elif [ "$deletes" -gt 0 ]; then
    note "(rec-keep-overdue) ${dir} holds ${days} service days; the next run would delete ${deletes} recording(s)"
  else
    ok "(rec-keep-overdue) ${dir} holds ${days} service days; nothing is due"
  fi
}

# strih_recordings_keep_grade_report ROOT USER -> verify-strih item 50, through the caller's ok / bad /
# note. Always rc 0. "Cannot read it" is always a FAIL.
strih_recordings_keep_grade_report() {
  local root="${1:?root required}" user="${2-}" keep want show
  if ! keep="$(strih_recordings_keep_count)" || ! want="$(strih_recordings_keep_timer)"; then
    bad "(rec-keep) the box facts STRIH_RECORDINGS_KEEP / _TIMER cannot be read"; return 0
  fi
  if [ "$keep" = none ]; then _strih_rec_keep_grade_absent; return 0; fi
  # Only setup's own final verification: the timer must still be off (see the top of this file).
  if [ "$want" = enabled ] && [ "${STRIH_REC_KEEP_SETUP:-}" = ready ]; then want=ready; fi
  show="$(systemctl show -p ActiveState -p SubState -p Result -p ExecMainStatus -p ExecMainStartTimestampMonotonic \
    "$STRIH_REC_KEEP_SERVICE" 2>/dev/null)" || show=""
  _strih_rec_keep_grade_install "$root" "$user" "$keep"
  _strih_rec_keep_grade_client
  _strih_rec_keep_grade_timer "$want" "$show"
  _strih_rec_keep_grade_run "$show"
  _strih_rec_keep_grade_status "$user" "$keep"
  return 0
}
