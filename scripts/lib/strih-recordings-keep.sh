#!/usr/bin/env bash
# airuleset:script-ok source-only library (never executed directly) -- sourced by strih-provision.sh for
# setup-strih.sh step 16m and verify-strih.sh item 50. Like every sibling in scripts/lib/ it must NOT set
# -euo pipefail: sourcing runs it in the CALLER's shell.
#
# scripts/lib/strih-recordings-keep.sh -- issue 1565 (owner 29.11.2026): the INSTALL and the GRADE of the
# keep-last-two rule for operator recordings on the two strih boxes. The rule itself is
# scripts/strih-recordings-keep.sh; this lib never deletes a recording. Details and the steps for
# enabling it: .claude/rules/strih-recordings-keep.md.
#
#   * facts: STRIH_RECORDINGS_KEEP (2..99) and STRIH_RECORDINGS_KEEP_TIMER (disabled | enabled) on a
#     strih box; both `none` on a stream box, which must have nothing of this installed;
#   * strih_recordings_keep_install ROOT USER: the files, and the timer in its declared state. A run that
#     changes nothing calls nothing. Any change is made with the timer AND a run stopped (a run that
#     waits for its 30-minute retry too).
#   * Persistent=true compares the timer's stamp file with the calendar when the timer STARTS: an old
#     stamp means "a night was missed" and fires the service at once. So the stamp is set to now right
#     before the start (never only removed: systemd then falls back to when the timer was last active).
#     No stamp written = the timer is not started.
#   * strih_recordings_keep_grade_report ROOT USER: verify-strih's rows.
#
# Seams (tests; the deleting script has none): STRIH_REC_KEEP_ROOT (a prefix of /usr/local and /etc),
# STRIH_REC_KEEP_OWNER, STRIH_REC_KEEP_STAMP_DIR, STRIH_REC_KEEP_STATUS_CMD; systemctl from PATH.
# Needs scripts/lib/obs-box-write.sh (sourced here when absent).

if ! declare -F _obs_box_write_text >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-write.sh"
fi

STRIH_REC_KEEP_SERVICE=strih-recordings-keep.service
STRIH_REC_KEEP_TIMER_UNIT=strih-recordings-keep.timer
STRIH_REC_KEEP_DIR=/usr/local/lib/camera-box/recordings-keep
# What is installed: <mode> <path>. Its content is strih_recordings_keep_render's.
STRIH_REC_KEEP_FILES=(
  "0755 ${STRIH_REC_KEEP_DIR}/strih-recordings-keep.sh"
  "0644 ${STRIH_REC_KEEP_DIR}/strih_recordings_guard.py"
  "0644 ${STRIH_REC_KEEP_DIR}/obs_phase2.py"
  "0644 /etc/camera-box/strih-recordings-keep.conf"
  "0644 /etc/systemd/system/${STRIH_REC_KEEP_SERVICE}"
  "0644 /etc/systemd/system/${STRIH_REC_KEEP_TIMER_UNIT}"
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

# _strih_rec_keep_idle UNIT -> 0 iff UNIT is provably not active and not waiting for a retry ("activating").
_strih_rec_keep_idle() {
  case "$(systemctl is-active "$1" 2>/dev/null || true)" in inactive | failed | unknown) return 0 ;; *) return 1 ;; esac
}

# strih_recordings_keep_remove -> a box without the rule: timer and service off, our files gone.
strih_recordings_keep_remove() {
  local entry dest gone=0
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    dest="${STRIH_REC_KEEP_ROOT:-}${entry#* }"
    if [ -e "$dest" ] || [ -L "$dest" ]; then gone=1; fi
  done
  if [ "$gone" = 0 ]; then echo "  SKIP recordings keep: STRIH_RECORDINGS_KEEP none (issue 1565)"; return 0; fi
  if [ -e "${STRIH_REC_KEEP_ROOT:-}/etc/systemd/system/${STRIH_REC_KEEP_TIMER_UNIT}" ]; then
    systemctl stop "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot stop the timer"; return 1; }
    systemctl disable "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot disable the timer"; return 1; }
  fi
  if [ -e "${STRIH_REC_KEEP_ROOT:-}/etc/systemd/system/${STRIH_REC_KEEP_SERVICE}" ]; then
    systemctl stop "$STRIH_REC_KEEP_SERVICE" || { _strih_rec_keep_err "cannot stop the service"; return 1; }
  fi
  for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
    rm -f -- "${STRIH_REC_KEEP_ROOT:-}${entry#* }" || { _strih_rec_keep_err "cannot remove ${entry#* }"; return 1; }
  done
  systemctl daemon-reload || { _strih_rec_keep_err "daemon-reload failed"; return 1; }
  echo "  recordings keep: removed (STRIH_RECORDINGS_KEEP none, issue 1565)"
}

# strih_recordings_keep_install ROOT USER -> setup-strih step 16m. rc 1 with a named reason on any
# failure; a failure never leaves a timer running that this run has stopped.
strih_recordings_keep_install() {
  local root="${1:?root required}" user="${2-}" keep want drift entry mode path dest stamp owner="${STRIH_REC_KEEP_OWNER:-root:root}"
  keep="$(strih_recordings_keep_count)" && want="$(strih_recordings_keep_timer)" \
    || { _strih_rec_keep_err "the box facts STRIH_RECORDINGS_KEEP / _TIMER cannot be read"; return 1; }
  if [ "$keep" = none ]; then strih_recordings_keep_remove; return; fi
  drift="$(strih_recordings_keep_drift "$root" "$user" "$keep")" || return 1

  if [ -z "$drift" ]; then
    case "$want" in
      enabled)
        if systemctl is-enabled -q "$STRIH_REC_KEEP_TIMER_UNIT" && systemctl is-active -q "$STRIH_REC_KEEP_TIMER_UNIT"; then
          echo "  recordings keep: unchanged (the newest ${keep} stay, timer enabled)"; return 0
        fi ;;
      disabled)
        if ! systemctl is-enabled -q "$STRIH_REC_KEEP_TIMER_UNIT" && _strih_rec_keep_idle "$STRIH_REC_KEEP_TIMER_UNIT" \
          && _strih_rec_keep_idle "$STRIH_REC_KEEP_SERVICE"; then
          echo "  recordings keep: unchanged (the newest ${keep} would stay, timer disabled)"; return 0
        fi ;;
    esac
  fi

  # Something changes: first nothing may run, or fire, on half-replaced files.
  if [ -e "${STRIH_REC_KEEP_ROOT:-}/etc/systemd/system/${STRIH_REC_KEEP_TIMER_UNIT}" ]; then
    systemctl stop "$STRIH_REC_KEEP_TIMER_UNIT" "$STRIH_REC_KEEP_SERVICE" \
      || { _strih_rec_keep_err "cannot stop the recordings timer and service"; return 1; }
  fi
  if [ -n "$drift" ]; then
    for entry in "${STRIH_REC_KEEP_FILES[@]}"; do
      mode="${entry%% *}"; path="${entry#* }"; dest="${STRIH_REC_KEEP_ROOT:-}${path}"
      install -d -m 0755 -- "${dest%/*}" || { _strih_rec_keep_err "cannot create ${dest%/*}"; return 1; }
      obs_box_write_if_changed_rendered "$dest" "$mode" "$owner" "recordings keep" \
        strih_recordings_keep_render "$root" "$user" "$keep" "$path" || return 1
    done
    systemctl daemon-reload || { _strih_rec_keep_err "daemon-reload failed, the recordings timer stays stopped"; return 1; }
  fi
  if [ "$want" != enabled ]; then
    if systemctl is-enabled -q "$STRIH_REC_KEEP_TIMER_UNIT"; then
      systemctl disable "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot disable the recordings timer"; return 1; }
    fi
    echo "  recordings keep: installed, timer disabled. Nothing is deleted (a dry run first, then STRIH_RECORDINGS_KEEP_TIMER, issue 1565)"
    return 0
  fi
  stamp="${STRIH_REC_KEEP_STAMP_DIR:-/var/lib/systemd/timers}/stamp-${STRIH_REC_KEEP_TIMER_UNIT}"
  if ! install -d -m 0755 -- "${stamp%/*}" || ! touch -- "$stamp"; then
    _strih_rec_keep_err "cannot set the stamp ${stamp}, so the recordings timer is not started: it could fire at once"; return 1
  fi
  systemctl enable "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot enable the recordings timer"; return 1; }
  systemctl start "$STRIH_REC_KEEP_TIMER_UNIT" || { _strih_rec_keep_err "cannot start the recordings timer"; return 1; }
  echo "  recordings keep: timer enabled, next run at 05:30 (the newest ${keep} operator recordings stay)"
}

# --- verify-strih item 50 ------------------------------------------------------------------------------
# One directory listing, one statfs and a few systemctl reads: nothing here opens or walks recordings.
STRIH_REC_KEEP_RESERVE=20000000000       # the free space on top of the largest operator recording
STRIH_REC_KEEP_MIN_FREE=45000000000      # the free space needed on a box with no recording yet

# _strih_rec_keep_value TEXT KEY -> KEY's value in KEY=value lines (empty when absent).
_strih_rec_keep_value() {
  local line
  while IFS= read -r line; do
    if [ "${line%%=*}" = "$2" ]; then printf '%s\n' "${line#*=}"; return 0; fi
  done <<<"$1"
}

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
  local drift unit f
  if ! drift="$(strih_recordings_keep_drift "$1" "$2" "$3" 2>&1)"; then
    bad "(rec-keep-install) the wanted files cannot be rendered: ${drift//$'\n'/; }"; return 0
  fi
  for unit in "$STRIH_REC_KEEP_SERVICE" "$STRIH_REC_KEEP_TIMER_UNIT"; do
    for f in "${STRIH_REC_KEEP_ROOT:-}/etc/systemd/system/${unit}.d"/*; do
      if [ -e "$f" ]; then drift="${drift:+$drift$'\n'}the drop-in ${f}"; fi
    done
  done
  if [ -n "$drift" ]; then
    bad "(rec-keep-install) missing, different or extra: ${drift//$'\n'/, } -- re-run setup-strih.sh step 16m (remove a drop-in by hand)"
  else
    ok "(rec-keep-install) the script, its helpers, the keep count $3 and both units are this checkout's"
  fi
}

_strih_rec_keep_grade_timer() {   # WANT SHOW
  local enabled active svc
  enabled="$(systemctl is-enabled "$STRIH_REC_KEEP_TIMER_UNIT" 2>/dev/null || true)"
  active="$(systemctl is-active "$STRIH_REC_KEEP_TIMER_UNIT" 2>/dev/null || true)"
  svc="$(_strih_rec_keep_value "$2" ActiveState)"
  case "$1:${enabled%%$'\n'*}:${active%%$'\n'*}:${svc}" in
    enabled:enabled:active:*) ok "(rec-keep-timer) enabled + active, as STRIH_RECORDINGS_KEEP_TIMER declares" ;;
    disabled:disabled:inactive:inactive | disabled:disabled:inactive:failed)
      ok "(rec-keep-timer) disabled, as STRIH_RECORDINGS_KEEP_TIMER declares: nothing is deleted on this box" ;;
    *) bad "(rec-keep-timer) STRIH_RECORDINGS_KEEP_TIMER is $1, but the timer is '${enabled:-unread}' / '${active:-unread}' and the service '${svc:-unread}' -- re-run setup-strih.sh step 16m" ;;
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
  if [ -z "$state" ] || [ "$state" = failed ] || [ "$result" != success ] \
    || ! [[ "$mono" =~ ^[0123456789]+$ ]] || ! [[ "$status" =~ ^[0123456789]+$ ]]; then
    bad "(rec-keep-run) the last run failed or cannot be read (state '${state}', result '${result}', exit '${status}', start '${mono}') -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  elif [ "$sub" = running ]; then
    note "(rec-keep-run) it is running now -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  elif [[ "$mono" =~ ^0+$ ]]; then
    note "(rec-keep-run) it has not run since this boot (an older run: journalctl -u ${STRIH_REC_KEEP_SERVICE})"
  elif [ "$status" = 3 ]; then
    note "(rec-keep-run) the last run was held by a normal state and tries again every 30 min -- journalctl -u ${STRIH_REC_KEEP_SERVICE} says why"
  elif [ "$status" = 0 ]; then
    ok "(rec-keep-run) the last run succeeded"
  else
    bad "(rec-keep-run) the last run ended with exit ${status} -- journalctl -u ${STRIH_REC_KEEP_SERVICE}"
  fi
}

_strih_rec_keep_grade_space() {   # USER KEEP
  local out rc=0 err dir keep n largest plan free need what
  err="$(mktemp)" || { bad "(rec-keep-space) no temp file for the status read"; return 0; }
  out="$(_strih_rec_keep_status "$1" 2>"$err")" || rc=$?
  what="$(tr '\n' ' ' < "$err" || true)"
  rm -f -- "$err"
  dir="$(_strih_rec_keep_value "$out" dir)"; keep="$(_strih_rec_keep_value "$out" keep)"
  n="$(_strih_rec_keep_value "$out" recordings)"; largest="$(_strih_rec_keep_value "$out" largest)"
  plan="$(_strih_rec_keep_value "$out" plan)"; free="$(_strih_rec_keep_value "$out" free)"
  if [ "$rc" != 0 ] || [ -z "$dir" ] || ! [[ "$n" =~ ^[0123456789]{1,6}$ ]] \
    || ! [[ "$largest" =~ ^[0123456789]{1,17}$ ]] || ! [[ "$free" =~ ^[0123456789]{1,17}$ ]]; then
    bad "(rec-keep-space) the recordings status cannot be read (exit ${rc}): ${what:-no output}"; return 0
  fi
  n=$((10#$n)); largest=$((10#$largest)); free=$((10#$free))
  if [ "$keep" != "$2" ]; then
    bad "(rec-keep-space) the installed keep count is '${keep}', the fact says $2 -- re-run setup-strih.sh step 16m"; return 0
  fi
  if [ "$plan" != ok ]; then
    bad "(rec-keep-space) the rule refuses to plan on ${dir}, so it would never delete (plan '${plan:-unread}'): ${what:-no reason given}"; return 0
  fi
  if [ "$n" -gt 0 ] && [ "$largest" -eq 0 ]; then
    bad "(rec-keep-space) ${dir} has ${n} operator recordings but their largest size reads 0"; return 0
  fi
  if [ "$n" -gt 0 ]; then
    need=$((largest + STRIH_REC_KEEP_RESERVE)); what="the largest of ${n} recordings + $((STRIH_REC_KEEP_RESERVE / 1000000000)) GB"
  else
    need="$STRIH_REC_KEEP_MIN_FREE"; what="no recording there yet"
  fi
  if [ "$free" -ge "$need" ]; then
    ok "(rec-keep-space) ${dir}: $((free / 1000000000)) GB free, the next recording needs $((need / 1000000000)) GB (${what})"
  else
    bad "(rec-keep-space) ${dir}: only $((free / 1000000000)) GB free, the next recording needs $((need / 1000000000)) GB (${what}) -- it may not fit"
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
  show="$(systemctl show -p ActiveState -p SubState -p Result -p ExecMainStatus -p ExecMainStartTimestampMonotonic \
    "$STRIH_REC_KEEP_SERVICE" 2>/dev/null)" || show=""
  _strih_rec_keep_grade_install "$root" "$user" "$keep"
  _strih_rec_keep_grade_timer "$want" "$show"
  _strih_rec_keep_grade_run "$show"
  _strih_rec_keep_grade_space "$user" "$keep"
  return 0
}
