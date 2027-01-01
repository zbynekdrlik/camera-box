#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants, builders and the setup entry; the only top-level statements are
# the guarded sources) -- the scripts/lib convention: sourcing runs in the CALLER's shell, so strict mode here
# would leak. Every function checks its own return codes.
#
# scripts/lib/mediabox-status.sh -- issue 1602: installing the machine service `mediabox-status` (:8893) on a
# media box. The callers:
#   scripts/mediabox-status-deploy.sh   one live box of any kind (camera box, OBS box, display box)
#   setup-strih.sh                      mediabox_status_setup ... live     (the same program, on the box itself)
#   setup-device.sh                     mediabox_status_setup ... enable   (files + enable, never a start)
#   verify-device.sh / verify-strih.sh  mediabox_status_gather_snippet + mediabox_status_rows
# What is installed (MEDIABOX_STATUS_ROOT is the tests' prefix on the box):
#   /usr/local/bin/mediabox-status            the CI artifact of a main or dev ci.yml run
#   /etc/mediabox/mediabox-status.release     `sha256=` + `source=`: what that binary is and where it came from
#   /etc/systemd/system/mediabox-status.service, /etc/sysusers.d/mediabox-status.conf (the unit's user)
#   /etc/mediabox/machine.json, services.json  generated from the facts (scripts/mediabox_manifest.py)
#   /etc/NetworkManager/dispatcher.d/62-mediabox-dante-lease   only where the Dante leg is DHCP
#   /usr/local/sbin/rig-awake, rig-awake.service, /etc/udev/rules.d/99-rig-awake.rules   issue 1614: nothing on the box sleeps or
#     saves power. One of the units the agent watches: a box that can sleep is a problem on :8893.
#   /usr/local/sbin/power-cut, power-cut.service   issue 1615: the box comes back by itself after a power cut. Its
#     `install` writes fstab, the kernel options and the apt hook inside the same rw window (`boot` in the changes).
#   /usr/local/sbin/mediabox-update, mediabox-update.service + .timer   issue 1791: fetches the list of wanted versions to /run
# Every file is compared first and written only when it differs (a rename in its directory, never half a
# file). An unchanged, enabled, running box: nothing is opened, written or restarted (changed=none).
# Tests: tests/python/test_mediabox_status_install_1602.py.

_MEDIABOX_STATUS_LIB="${BASH_SOURCE[0]%/*}"
[ "$_MEDIABOX_STATUS_LIB" != "${BASH_SOURCE[0]}" ] || _MEDIABOX_STATUS_LIB=.
if ! declare -F ro_window_close_cmds >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "$_MEDIABOX_STATUS_LIB/ro-window.sh"
fi
if ! declare -F ci_run_latest_success >/dev/null; then
  # shellcheck source=scripts/lib/ci-run-resolve.sh
  . "$_MEDIABOX_STATUS_LIB/ci-run-resolve.sh"
fi

MEDIABOX_STATUS_ARTIFACT="mediabox-status-linux-amd64"
MEDIABOX_STATUS_REPO="zbynekdrlik/mediabox"

# mediabox_status_fetch RUN BRANCH DEST -> DEST/mediabox-status + DEST/source from the ci.yml run RUN (empty =
# the newest usable run of BRANCH, ci_run_latest_success). A run of another branch is refused: only a main or
# dev build reaches a box. rc 1 + a named line.
mediabox_status_fetch() {
  local run="${1-}" branch="${2:-main}" dest="${3:?dest required}" info head sha wf
  command -v gh >/dev/null 2>&1 || { echo "mediabox-status: no gh here: give the binary (--binary PATH / MEDIABOX_STATUS_BINARY)" >&2; return 1; }
  if [ -z "$run" ]; then
    run="$(ci_run_latest_success "$MEDIABOX_STATUS_REPO" "$branch" ci.yml "$MEDIABOX_STATUS_ARTIFACT")" || return 1
  fi
  [[ "$run" =~ ^[0123456789]+$ ]] || { echo "mediabox-status: '$run' is no ci.yml run id" >&2; return 1; }
  info="$(gh run view "$run" --repo "$MEDIABOX_STATUS_REPO" --json headBranch,headSha,workflowName \
    --jq '"\(.headBranch) \(.headSha) \(.workflowName)"' </dev/null)" \
    || { echo "mediabox-status: run $run cannot be read (above)" >&2; return 1; }
  read -r head sha wf <<<"$info"
  case "$head" in main | dev) ;; *) echo "mediabox-status: run $run built the branch '$head' (${wf}), not main or dev -- refused" >&2; return 1 ;; esac
  gh run download "$run" --repo "$MEDIABOX_STATUS_REPO" -n "$MEDIABOX_STATUS_ARTIFACT" --dir "$dest" </dev/null \
    && [ -s "$dest/mediabox-status" ] \
    || { echo "mediabox-status: run $run gave no $MEDIABOX_STATUS_ARTIFACT artifact" >&2; return 1; }
  printf 'ci-run %s %s %s\n' "$run" "$head" "${sha:0:12}" >"$dest/source"
}

# mediabox_status_is_elf FILE -> rc 0 for a Linux binary.
mediabox_status_is_elf() {
  local magic
  magic="$(head -c 4 -- "$1" 2>/dev/null | tr -d '\0\177')" || return 1
  [ "$magic" = ELF ]
}

# mediabox_status_stage ROOT BOX BINARY SOURCE STAGE -> STAGE (an existing directory) holds everything the box
# gets, from the tree ROOT (its scripts/ + systemd/). rc 1 + a named line; BOX must have a fact.
mediabox_status_stage() {
  local root="${1:?tree required}" box="${2:?box required}" bin="${3:?binary required}" src="${4:?source required}"
  local st="${5:?stage required}" net sha
  mediabox_status_is_elf "$bin" || { echo "mediabox-status: $bin is no Linux binary" >&2; return 1; }
  cp -- "$bin" "$st/mediabox-status" && chmod 0755 "$st/mediabox-status" || return 1
  sha="$(sha256sum "$st/mediabox-status")" || return 1
  src="${src//[$'\n\r']/ }"
  printf 'sha256=%s\nsource=%s\n' "${sha%% *}" "$src" >"$st/mediabox-status.release" || return 1
  cp -- "$root/systemd/mediabox-status.service" "$root/systemd/mediabox-status.sysusers" "$root/systemd/rig-awake.service" \
    "$root/systemd/power-cut.service" "$root/systemd/mediabox-update.service" "$root/systemd/mediabox-update.timer" \
    "$root/systemd/99-rig-awake.rules" "$st/" || return 1
  cp -- "$root/scripts/rig-awake.sh" "$st/rig-awake" || return 1
  cp -- "$root/scripts/power-cut.sh" "$st/power-cut" || return 1
  cp -- "$root/scripts/mediabox-update.sh" "$st/mediabox-update" || return 1
  python3 "$root/scripts/mediabox_manifest.py" --box "$box" --out-dir "$st" \
    || { echo "mediabox-status: the facts of '$box' do not generate (above)" >&2; return 1; }
  # issue 1614: the owner's power exceptions of this box (none = an empty file), read by rig-awake
  python3 "$root/scripts/mediabox_manifest.py" --box "$box" --print rig-awake >"$st/rig-awake.conf" || return 1
  net="$(python3 "$root/scripts/mediabox_status_grade.py" --box "$box" --root "$root" --print-dante-net)" || return 1
  # mediabox_status_grade.py lease_hook() renders the same bytes for the read-back
  [ -z "$net" ] || {
    [[ "$net" =~ ^[0123456789.]+/[0123456789]+$ ]] || { echo "mediabox-status: '$net' is no Dante subnet ($box)" >&2; return 1; }
    sed "s#__DANTE_NET__#${net}#" "$root/scripts/mediabox-dante-lease.py" >"$st/62-mediabox-dante-lease" || return 1
  }
}

# --- on the box (emitted into the program by declare -f, or run by setup-device) ----------------------------

# _ms_items -> `STAGED-FILE|INSTALLED PATH|MODE`, one per line.
_ms_items() {
  cat <<'ITEMS'
mediabox-status|/usr/local/bin/mediabox-status|0755
mediabox-status.release|/etc/mediabox/mediabox-status.release|0644
mediabox-status.service|/etc/systemd/system/mediabox-status.service|0644
mediabox-status.sysusers|/etc/sysusers.d/mediabox-status.conf|0644
machine.json|/etc/mediabox/machine.json|0644
services.json|/etc/mediabox/services.json|0644
62-mediabox-dante-lease|/etc/NetworkManager/dispatcher.d/62-mediabox-dante-lease|0755
rig-awake|/usr/local/sbin/rig-awake|0755
rig-awake.conf|/etc/rig-awake.conf|0644
rig-awake.service|/etc/systemd/system/rig-awake.service|0644
99-rig-awake.rules|/etc/udev/rules.d/99-rig-awake.rules|0644
power-cut|/usr/local/sbin/power-cut|0755
power-cut.service|/etc/systemd/system/power-cut.service|0644
mediabox-update|/usr/local/sbin/mediabox-update|0755
mediabox-update.service|/etc/systemd/system/mediabox-update.service|0644
mediabox-update.timer|/etc/systemd/system/mediabox-update.timer|0644
ITEMS
}

# _ms_same NAME STAGED INSTALLED MODE -> rc 0 when the installed file needs no write: the same bytes and mode.
# The record: the same sha256 line (the same build from another run is no change). machine.json: the same
# identity without the leased Dante address, which the lease hook owns.
_ms_same() {
  [ -f "$3" ] && [ ! -L "$3" ] && [ "$(stat -c %a "$3")" = "${4#0}" ] || return 1
  case "$1" in
    mediabox-status.release) [ "$(head -n 1 "$2")" = "$(head -n 1 "$3")" ] ;;
    machine.json)
      python3 -c '
import json, sys
def load(p):
    d = json.load(open(p))
    lease = d.pop("dante_address", None) if d.get("dante") == "dhcp" else None
    d["addresses"] = [a for a in d["addresses"] if a != lease]
    return d
sys.exit(0 if load(sys.argv[1]) == load(sys.argv[2]) else 1)' "$2" "$3" 2>/dev/null ;;
    *) cmp -s "$2" "$3" ;;
  esac
}

# mediabox_status_changes STAGE ROOT -> the names of the staged files that differ from the box, space-separated;
# `user` when the unit's user does not exist.
mediabox_status_changes() {
  local st="$1" root="$2" name path mode out=""
  while IFS='|' read -r name path mode; do
    [ -f "$st/$name" ] || continue
    _ms_same "$name" "$st/$name" "$root$path" "$mode" || out="$out $name"
  done <<<"$(_ms_items)"
  getent passwd mediabox-status >/dev/null 2>&1 || out="$out user"
  ! POWER_CUT_ROOT="$root" bash "$st/power-cut" pending >/dev/null 2>&1 || out="$out boot"
  printf '%s\n' "${out# }"
}

# mediabox_status_stop -> stops the unit unless systemd knows none. Before every write that replaces the binary:
# the replaced inode of a running agent keeps a read-only root writable (EBUSY). Never asked as `is-active`: a
# crash-looping agent reads `activating`, and systemd would start it again inside the window.
mediabox_status_stop() {
  [ "$(systemctl show -p LoadState --value mediabox-status.service 2>/dev/null || true)" != not-found ] || return 0
  systemctl stop mediabox-status.service \
    || { echo "FAIL: [issue 1602] systemctl stop mediabox-status.service failed; nothing was changed" >&2; return 1; }
}

# mediabox_status_put STAGE ROOT CHANGES -> writes CHANGES (a rename in the target's directory), puts the
# current Dante lease back into a rewritten machine.json, enables the unit. rc 1 + a named line.
mediabox_status_put() {
  local st="$1" root="$2" changes="$3" name path mode dir
  while IFS='|' read -r name path mode; do
    case " $changes " in *" $name "*) ;; *) continue ;; esac
    path="$root$path"
    dir="${path%/*}"
    if ! mkdir -p "$dir" || ! install -m "$mode" "$st/$name" "$dir/.$name.new" || ! mv -f "$dir/.$name.new" "$path"; then
      rm -f -- "$dir/.$name.new"
      echo "FAIL: [issue 1602] writing $path failed" >&2
      return 1
    fi
  done <<<"$(_ms_items)"
  if ! getent passwd mediabox-status >/dev/null 2>&1 && ! systemd-sysusers "$root/etc/sysusers.d/mediabox-status.conf"; then
    echo "FAIL: [issue 1602] the user mediabox-status could not be created" >&2
    return 1
  fi
  if [ -f "$st/62-mediabox-dante-lease" ]; then
    MEDIABOX_STATUS_ROOT="$root" python3 "$st/62-mediabox-dante-lease" \
      || echo "WARNING: [issue 1602] the leased Dante address could not be written (above)" >&2
  fi
  case " $changes " in *" boot "*)
    POWER_CUT_ROOT="$root" bash "$st/power-cut" install \
      || { echo "FAIL: [issue 1615] the power-cut protection could not be written (above)" >&2; return 1; } ;;
  esac
  for name in mediabox-status.service rig-awake.service power-cut.service mediabox-update.timer; do
    systemctl enable "$name" || { echo "FAIL: [issue 1602] systemctl enable $name failed" >&2; return 1; }
  done
}

# mediabox_status_program STAGE -> the program (bash, as root) that installs STAGE, a directory ON the box.
# Reads the root mode: `ro` = one rw window with the verified close, `rw` = plain writes, anything else is
# refused. The service is stopped before the first write (a replaced running binary would hold a read-only
# root open) and started after the close. Last line: RESULT-BOX: changed=<names|none>.
mediabox_status_program() {
  local stage="${1:?stage required}"
  printf 'set -euo pipefail\n_ms_main() {\n_ms_stage=%q\n' "$stage"
  declare -f ro_root_mount_mode _ms_items _ms_same mediabox_status_changes mediabox_status_stop mediabox_status_put
  cat <<'PROG'
fail() { echo "FAIL: [issue 1602] $*" >&2; exit 1; }
_ms_root="${MEDIABOX_STATUS_ROOT:-}"
# The ssh may go away at any moment, also inside the rw window: no signal and no lost reader ends the program
# before its close. The output also goes to a log on /run; `tee -p` keeps writing it when nobody reads.
trap '' HUP INT TERM PIPE
_ms_log="${MEDIABOX_LOG_DIR:-/run}/mediabox-status-install.$$.log"
exec > >(tee -p -a "$_ms_log") 2> >(tee -p -a "$_ms_log" >&2)
_ms_unit=mediabox-status.service
[ "$(id -u)" = 0 ] || fail "the program must run as root; nothing was changed"
[ "$(uname -m)" = x86_64 ] || fail "this box is no x86_64 box; nothing was changed"
[ ! -L "$_ms_root/etc/systemd/system/$_ms_unit" ] || fail "$_ms_unit is masked (a symlink); nothing was changed"
_ms_changed="$(mediabox_status_changes "$_ms_stage" "$_ms_root")"
for _ms_u in "$_ms_unit" rig-awake.service power-cut.service mediabox-update.timer; do
  systemctl is-enabled --quiet "$_ms_u" >/dev/null 2>&1 || { _ms_changed="${_ms_changed:+$_ms_changed }enabled"; break; }
done
if [ -z "$_ms_changed" ]; then
  if systemctl is-active --quiet "$_ms_unit" >/dev/null 2>&1; then
    echo "RESULT-BOX: changed=none"
    return 0
  fi
  systemctl start "$_ms_unit" || fail "systemctl start $_ms_unit failed: journalctl -u $_ms_unit"
  echo "RESULT-BOX: changed=started"
  return 0
fi
_ms_mode="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")"
case "$_ms_mode" in ro | rw) ;; *) fail "the root mount reads neither ro nor rw; nothing was changed" ;; esac
_ms_was=no   # whether a refused or failed install starts the old agent again; never whether to stop
case "$(systemctl show -p ActiveState --value "$_ms_unit" 2>/dev/null || true)" in active | activating | reloading) _ms_was=yes ;; esac
mediabox_status_stop || exit 1
if [ "$_ms_mode" = ro ] && ! mount -o remount,rw /; then
  [ "$_ms_was" = no ] || systemctl start "$_ms_unit" || true
  fail "the rw remount was refused; nothing was changed"
fi
_ms_rc=0
mediabox_status_put "$_ms_stage" "$_ms_root" "$_ms_changed" || _ms_rc=$?
if [ "$_ms_mode" = ro ]; then
PROG
  ro_window_close_cmds "issue 1602" "\$(hostname)" "mediabox-status was NOT started." \
    "find the writer above, stop it, remount ro until findmnt reads ro, then run scripts/mediabox-status-deploy.sh again"
  cat <<'PROG'
fi
systemctl daemon-reload || fail "systemctl daemon-reload failed; $_ms_unit was not started"
if [ "$_ms_rc" != 0 ]; then
  [ "$_ms_was" = no ] || systemctl start "$_ms_unit" || true
  fail "the install failed (the line above)"
fi
systemctl start "$_ms_unit" || fail "systemctl start $_ms_unit failed: journalctl -u $_ms_unit"
# issue 1614: only writes to /sys, on every run that changed a file. A box that can still sleep fails the install.
systemctl restart rig-awake.service || fail "this box can still sleep (issue 1614): journalctl -u rig-awake"
systemctl restart power-cut.service || fail "this box does not come back by itself after a power cut (issue 1615): journalctl -u power-cut"
systemctl restart mediabox-update.timer || fail "the timer that fetches the list of versions does not run (issue 1791)"
echo "RESULT-BOX: changed=$_ms_changed"
}
_ms_main </dev/null
PROG
}

# mediabox_status_gather_snippet ROOT BOX [WAIT_S] -> the read-only program that prints what the grader needs,
# BOX's units baked in from the facts of ROOT. Every statement ends with `;`. WAIT_S: how long the API may
# take to answer (right after a start). A user unit is looked up as a file in the user unit paths; a home
# this login may not read gives `unreadable`.
mediabox_status_gather_snippet() {
  local root="${1:?tree required}" box="${2:?box required}" wait="${3:-0}" facts ip units retry=""
  [[ "$wait" =~ ^[0123456789]+$ ]] || wait=0
  [ "$wait" -eq 0 ] || retry="--retry $wait --retry-delay 1 --retry-connrefused --retry-max-time $wait"
  facts="$(python3 "$root/scripts/mediabox_manifest.py" --box "$box" --print services)" || return 1
  ip="$(python3 "$root/scripts/mediabox_manifest.py" --box "$box" --print machine \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["addresses"][0])')" || return 1
  units="$(python3 -c '
import json, sys
for s in json.loads(sys.argv[1])["services"]:
    for u in s["units"]:
        print(s["id"], u, s["user"] or "-")' "$facts")" || return 1
  printf '_msg_ip=%q; _msg_retry=%q; _msg_units=%q;\n' "$ip" "$retry" "$units"
  cat <<'GATHER'
_msg_r="${MEDIABOX_STATUS_ROOT:-}"; _msg_d="$_msg_r/etc/mediabox";
_msg_sha() { local s; s="$(sha256sum "$1" 2>/dev/null)" || s=none; printf '%s\n' "${s%% *}"; };
echo "SHA $(_msg_sha "$_msg_r/usr/local/bin/mediabox-status")";
echo "RECORDSHA $(sed -n 's/^sha256=//p' "$_msg_d/mediabox-status.release" 2>/dev/null || true)";
echo "SOURCE $(sed -n 's/^source=//p' "$_msg_d/mediabox-status.release" 2>/dev/null || true)";
echo "UNITSHA $(_msg_sha "$_msg_r/etc/systemd/system/mediabox-status.service")";
echo "MACHINE $(tr -d '\n' <"$_msg_d/machine.json" 2>/dev/null || true)";
echo "SERVICES $(tr -d '\n' <"$_msg_d/services.json" 2>/dev/null || true)";
if [ -x "$_msg_r/etc/NetworkManager/dispatcher.d/62-mediabox-dante-lease" ]; then echo "HOOK $(_msg_sha "$_msg_r/etc/NetworkManager/dispatcher.d/62-mediabox-dante-lease")"; else echo "HOOK none"; fi;
echo "AWAKESHA $(cat "$_msg_r/usr/local/sbin/rig-awake" "$_msg_r/etc/systemd/system/rig-awake.service" "$_msg_r/etc/udev/rules.d/99-rig-awake.rules" 2>/dev/null | sha256sum | cut -d" " -f1)";
echo "AWAKE $("$_msg_r/usr/local/sbin/rig-awake" check 2>&1 | head -c 2000 | tr '\n' ' ' || true)";
echo "CUTSHA $(cat "$_msg_r/usr/local/sbin/power-cut" "$_msg_r/etc/systemd/system/power-cut.service" 2>/dev/null | sha256sum | cut -d" " -f1)";
echo "UPDATESHA $(cat "$_msg_r/usr/local/sbin/mediabox-update" "$_msg_r/etc/systemd/system/mediabox-update.service" "$_msg_r/etc/systemd/system/mediabox-update.timer" 2>/dev/null | sha256sum | cut -d" " -f1)";
echo "CUT $(POWER_CUT_ROOT="$_msg_r" "$_msg_r/usr/local/sbin/power-cut" check 2>&1 | head -c 2000 | tr '\n' ' ' || true)";
echo "ENABLED $(systemctl is-enabled mediabox-status.service 2>/dev/null || true)";
echo "ACTIVE $(systemctl is-active mediabox-status.service 2>/dev/null || true)";
while read -r _msg_id _msg_u _msg_w; do
  if [ "$_msg_w" = - ]; then
    _msg_l="$(systemctl show -p LoadState --value "$_msg_u" 2>/dev/null || true)";
  else
    _msg_l=not-found; _msg_h="$(getent passwd "$_msg_w" | cut -d: -f6 || true)"; _msg_c="$_msg_h/.config/systemd/user";
    if [ -z "$_msg_h" ]; then _msg_l=no-user-$_msg_w;
    elif [ -d "$_msg_r$_msg_h" ] && [ ! -x "$_msg_r$_msg_h" ]; then _msg_l=unreadable; fi;
    for _msg_p in "$_msg_c" /etc/systemd/user /usr/local/lib/systemd/user /usr/lib/systemd/user; do
      if [ -e "$_msg_r$_msg_p/$_msg_u" ]; then
        _msg_l=loaded; [ "$(readlink "$_msg_r$_msg_p/$_msg_u" || true)" != /dev/null ] || _msg_l=masked; break;
      fi;
    done;
  fi;
  _msg_a=-; [ "$_msg_w" != - ] || _msg_a="$(systemctl show -p ActiveState --value "$_msg_u" 2>/dev/null || true)";
  echo "UNIT $_msg_id $_msg_u ${_msg_l:-unread} ${_msg_a:-unread}";
done <<<"$_msg_units";
# shellcheck disable=SC2086
echo "API $(curl -fsS $_msg_retry --max-time 5 "http://$_msg_ip:8893/api/status" 2>/dev/null | head -c 262144 | tr -d '\n' || true)";
GATHER
}

# mediabox_status_rows ROOT BOX BLOCK [WANT_SHA] -> the grader's rows (`OK|..`, `NOTE|..`, `FAIL|..`); rc 1 when
# the facts of BOX do not load.
mediabox_status_rows() {
  local root="${1:?tree required}" box="${2:?box required}" block="${3-}" want="${4-}"
  printf '%s\n' "$block" | python3 "$root/scripts/mediabox_status_grade.py" --box "$box" --root "$root" ${want:+--want-sha "$want"}
}

# mediabox_status_report ROOT BOX BLOCK -> every row through the caller's ok / bad / note functions (verify-strih,
# and verify-device through its own wrappers). A grader that gives no row is a `bad`.
mediabox_status_report() {
  local rows state text n=0
  rows="$(mediabox_status_rows "$@")" || rows=""
  while IFS='|' read -r state text; do
    case "$state" in
      OK) ok "(mediabox-status) $text" ;;
      NOTE) note "(mediabox-status) $text" ;;
      FAIL) bad "(mediabox-status) $text -- scripts/mediabox-status-deploy.sh --apply --box $2 (issue 1602)" ;;
      *) continue ;;
    esac
    n=$((n + 1))
  done <<<"$rows"
  [ "$n" -gt 0 ] || bad "(mediabox-status) could not be graded: no row for $2 (issue 1602)"
}

# mediabox_status_grade_here ROOT BOX -> verify-strih's one call: gather on this box, then the report.
mediabox_status_grade_here() {
  local snip block=""
  snip="$(mediabox_status_gather_snippet "$1" "$2")" && block="$(bash -c "$snip")" || block=""
  mediabox_status_report "$1" "$2" "$block"
}

# mediabox_status_installed_ok -> rc 0 when the installed binary is the one its record names.
mediabox_status_installed_ok() {
  local pre="${MEDIABOX_STATUS_ROOT:-}" sha
  sha="$(sha256sum "$pre/usr/local/bin/mediabox-status" 2>/dev/null)" || return 1
  grep -qsFx "sha256=${sha%% *}" "$pre/etc/mediabox/mediabox-status.release"
}

# mediabox_status_setup_precheck [BINARY] [RUN] -> fetches and checks the binary mediabox_status_setup will
# install and keeps it in the directory MEDIABOX_STATUS_READY (binary + source). The setup scripts call it
# before they install anything: a run without the artifact, a lane run or a failed lookup never leaves a
# half-provisioned box. The binary: BINARY / MEDIABOX_STATUS_BINARY (a local file), else the CI artifact (RUN /
# MEDIABOX_STATUS_RUN, else the newest usable main run) when gh and GH_TOKEN are here, else the installed one
# when it is the recorded one (a re-run without a token keeps it and still renews the facts). Else rc 1.
MEDIABOX_STATUS_READY=""
mediabox_status_setup_precheck() {
  local d
  [ -z "$MEDIABOX_STATUS_READY" ] || return 0
  d="$(mktemp -d)" || { echo "mediabox-status: mktemp failed" >&2; return 1; }
  if ! _mediabox_status_ready_in "$d" "${1:-${MEDIABOX_STATUS_BINARY:-}}" "${2:-${MEDIABOX_STATUS_RUN:-}}"; then
    rm -rf -- "$d"
    return 1
  fi
  MEDIABOX_STATUS_READY="$d"
}

# _mediabox_status_ready_in DIR BINARY RUN -> the body of the precheck: DIR/mediabox-status + DIR/source.
_mediabox_status_ready_in() {
  local d="$1" bin="$2" run="$3" pre="${MEDIABOX_STATUS_ROOT:-}" src
  if [ -z "$bin" ] && command -v gh >/dev/null 2>&1 && [ -n "${GH_TOKEN:-}" ]; then
    mediabox_status_fetch "$run" main "$d" || return 1
  else
    if [ -n "$bin" ]; then
      [ -f "$bin" ] || { echo "mediabox-status: no file $bin" >&2; return 1; }
      src="file ${bin##*/}"
    elif mediabox_status_installed_ok; then
      echo "  no gh / GH_TOKEN here: the installed, recorded mediabox-status stays"
      bin="$pre/usr/local/bin/mediabox-status"
      src="$(sed -n 's/^source=//p' "$pre/etc/mediabox/mediabox-status.release")" || return 1
    else
      echo "mediabox-status: no binary for this box: run scripts/mediabox-status-deploy.sh --apply on it from dev1 first, or stage the CI artifact $MEDIABOX_STATUS_ARTIFACT (gh run download <ci.yml run> -n $MEDIABOX_STATUS_ARTIFACT) and name the file (MEDIABOX_STATUS_BINARY)" >&2
      return 1
    fi
    cp -- "$bin" "$d/mediabox-status" && printf '%s\n' "${src:-unnamed}" >"$d/source" || return 1
  fi
  mediabox_status_is_elf "$d/mediabox-status" || { echo "mediabox-status: ${bin:-the artifact of run $run} is no Linux binary" >&2; return 1; }
}

# mediabox_status_setup ROOT BOX live|enable [BINARY] [RUN] -> the setup scripts' one call, as root ON the box:
# installs what the precheck made ready (run here when the caller did not).
# live = the whole program (restarts only on a change); enable = the files + enable, no start: an agent whose
# binary changes is stopped first and starts at the next boot.
mediabox_status_setup() {
  local root="${1:?tree required}" box="${2:?box required}" mode="${3:?mode required}" rc=0
  mediabox_status_setup_precheck "${4-}" "${5-}" || return 1
  _mediabox_status_setup_in "$MEDIABOX_STATUS_READY" || rc=1
  rm -rf -- "$MEDIABOX_STATUS_READY"
  MEDIABOX_STATUS_READY=""
  return "$rc"
}

# _mediabox_status_setup_in READY -> the body of mediabox_status_setup (reads its locals).
_mediabox_status_setup_in() {
  local w="$1" pre="${MEDIABOX_STATUS_ROOT:-}" src changes
  src="$(cat "$w/source")" && mkdir "$w/stage" || return 1
  mediabox_status_stage "$root" "$box" "$w/mediabox-status" "$src" "$w/stage" || return 1
  if [ "$mode" = live ]; then
    mediabox_status_program "$w/stage" >"$w/program.sh" && bash "$w/program.sh"
    return
  fi
  changes="$(mediabox_status_changes "$w/stage" "$pre")" || return 1
  case " $changes " in *" mediabox-status "*) mediabox_status_stop || return 1 ;; esac
  mediabox_status_put "$w/stage" "$pre" "$changes" && systemctl daemon-reload || return 1
  echo "  mediabox-status: wrote ${changes:-nothing (unchanged)}, enabled; a new binary starts at the next boot"
}
