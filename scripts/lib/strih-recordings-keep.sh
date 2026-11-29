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
