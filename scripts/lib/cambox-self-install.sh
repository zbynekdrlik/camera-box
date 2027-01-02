#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's
# shell, so strict mode here would leak into it; each function that writes runs in its own strict subshell.
#
# scripts/lib/cambox-self-install.sh -- issue 1791: what a computer with a read-only root does when it installs by itself,
# and the machine service and the updater also where the root is writable (strih-self-install.sh has the rest of a strih).
# Called on the box by scripts/mediabox-install-rows.sh out of a bundle. Every write lies in one window of ro-window.sh;
# nothing is started before the root reads read-only again. vcapture goes the way of deploy-fleet.sh: the new file beside
# the running one, its version and commit proved, a rename, the window closed, the start.
# While a window of ours is open its mark lies in memory (CAMBOX_SELF_MARK): a root that did not close, also because the
# run was killed, is closed by the next one. A writable root without the mark is somebody else's work and is left alone.
# The small programs (the intercom, the tally light, autofocus, shading's relay) keep the installers they have on a camera:
# each stops its service, opens and closes a window of its own and starts again. Here they get the mark, and their files from
# a cache. While the rig has the card for its TEST the intercom gets its files only, in a window of this lib.
# Seam (tests): CAMBOX_SELF_ROOT, a prefix of the box's paths; mount, findmnt, sync and systemctl on PATH.
# Tests: tests/python/test_cambox_self_install_1791.py.

_CSI_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$_CSI_HERE/ro-root.sh"
. "$_CSI_HERE/ro-window.sh"
. "$_CSI_HERE/capture-release.sh"
. "$_CSI_HERE/vcapture-core-dump.sh"
. "$_CSI_HERE/vcapture-cpu-weight.sh"
. "$_CSI_HERE/cambox-state.sh"

_CSI_MARK="${CAMBOX_SELF_MARK:-/run/mediabox-install/window}"
_csi_root_mode() { ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)"; }

# _csi_window CONSEQUENCE -> defines rw_open / rw_close / rw_end and reads the root mode; rc 1 on an unreadable root and
# on one that somebody else has open.
_csi_window() {
  eval "$(ro_window_lazy_defs "issue 1791" "$(hostname)" "$1" "find the writer above, stop it and remount / read-only")"
  RW_ROOT="$(_csi_root_mode)"
  case "$RW_ROOT" in
    ro) ;;
    rw) [ -e "$_CSI_MARK" ] || { echo "FAIL: [issue 1791] the root is writable: somebody is at work here; nothing was changed" >&2; return 1; } ;;
    *) echo "FAIL: [issue 1791] the root reads neither read-only nor writable; nothing was changed" >&2; return 1 ;;
  esac
}

_csi_open() {
  # shellcheck disable=SC2034  # read by rw_close of the evaluated text
  if [ "$RW_ROOT" = rw ]; then RW_WINDOW=1; else mkdir -p "${_CSI_MARK%/*}"; : > "$_CSI_MARK"; rw_open; fi
}
_csi_close() { rw_close; rm -f -- "$_CSI_MARK"; }

# _csi_writable ROOT BOX -> rc 0 when the root of BOX is writable by design: no window, no mark.
_csi_writable() { [ -e "$1/scripts/strih-boxes/$2.env" ]; }

# _csi_marked CMD... -> CMD, which opens and closes a window of its own, under our mark. rc 1 when the root did not close.
_csi_marked() {
  local rc=0
  mkdir -p "${_CSI_MARK%/*}"
  : > "$_CSI_MARK"
  "$@" || rc=$?
  if [ "$(_csi_root_mode)" = ro ]; then rm -f -- "$_CSI_MARK"; else echo "FAIL: [issue 1791] the root did not close" >&2; rc=1; fi
  return "$rc"
}

# cambox_self_renew ROOT BOX -> mediabox-install itself as ROOT has it, called by the run that is going on.
cambox_self_renew() (
  set -euo pipefail
  . "$_CSI_HERE/mediabox-install.sh"
  if _csi_writable "$1" "$2"; then mediabox_install_setup "$1" "$2" renew; exit; fi
  _csi_window "mediabox-install may be the former one."
  if [ "$RW_ROOT" = rw ]; then _csi_open; _csi_close; fi     # a killed run left it open
  _csi_marked mediabox_install_setup "$1" "$2" renew
)

# cambox_self_keep FROM TO -> TO holds the bundles, archives and state.json of FROM. What is new comes whole (a copy beside,
# then a rename), then state.json, and only then goes what FROM no longer has: cut off at any point, TO is usable.
cambox_self_keep() (
  set -euo pipefail
  from="$1" to="$2"
  _csi_window "The state of the self-install may be the former one."
  trap rw_end EXIT
  _csi_open
  mkdir -p "$to/bundles" "$to/archives"
  while IFS= read -r -d '' item; do
    [ ! -e "$to/$item" ] || continue
    mkdir -p "$to/${item%/*}"
    rm -rf -- "$to/.new"
    cp -a -- "$from/$item" "$to/.new"
    sync -f "$to/.new"      # before the name: a power cut must not leave it under its name with empty files
    mv -T -- "$to/.new" "$to/$item"
  done < <(cd "$from" && find bundles archives -mindepth 1 \( -path 'bundles/*' -prune -o -path 'archives/*/*' -prune \) -print0)
  sync -f "$to"
  cp -- "$from/state.json" "$to/.state.json.new"
  mv -f -- "$to/.state.json.new" "$to/state.json"
  while IFS= read -r -d '' item; do
    [ -e "$from/$item" ] || rm -rf -- "${to:?}/$item"
  done < <(cd "$to" && find bundles archives -mindepth 1 \( -path 'bundles/*' -prune -o -path 'archives/*/*' -prune \) -print0)
  _csi_close
)

# cambox_self_install_vcapture ROOT CACHE -> the pinned vcapture runs. CACHE/vX.Y.Z holds its archive, proved by the caller.
cambox_self_install_vcapture() (
  set -euo pipefail
  root="$1" bin="${CAMBOX_SELF_ROOT:-}/usr/local/bin/vcapture"
  archive="$2/v$(capture_release_version "$root")/vcapture-linux-amd64.tar.gz"
  _csi_window "vcapture was stopped for the change."
  tmp="$(mktemp -d)"
  # shellcheck disable=SC2154
  trap 'rc=$?; rm -rf -- "$tmp"; rw_end "$rc"' EXIT
  tar -xzf "$archive" -C "$tmp" vcapture 2>/dev/null || tar -xzf "$archive" -C "$tmp" ./vcapture
  capture_release_check_binary "$root" "$tmp/vcapture" >/dev/null
  _csi_open
  eval "$(vcapture_core_dropin_cmds)"
  eval "$(vcapture_weight_dropin_cmds)"
  eval "$(vcapture_state_dropin_cmds)"
  install -m 0755 "$tmp/vcapture" "$bin.new"
  cmp -s "$tmp/vcapture" "$bin.new" || { rm -f -- "$bin.new"; echo "FAIL: [issue 1791] the copy of vcapture is not whole" >&2; exit 1; }
  rw_holder vcapture.service
  mv -f -- "$bin.new" "$bin"
  _csi_close
  systemctl reset-failed vcapture.service 2>/dev/null || true   # a version that died at every start used up the unit's starts
  systemctl restart vcapture.service
  # shellcheck disable=SC2034  # read by rw_end of the evaluated text
  RW_STOPPED=""
  echo "  vcapture $(capture_release_expected "$root") is installed"
)

# cambox_self_grade_vcapture ROOT -> `OK|FAIL|text` per line. Always rc 0.
cambox_self_grade_vcapture() {
  local root="$1" bin="${CAMBOX_SELF_ROOT:-}/usr/local/bin/vcapture" got
  if got="$(capture_release_check_binary "$root" "$bin" 2>&1)"; then echo "OK|(vcapture-release) $got"
  else echo "FAIL|(vcapture-release) ${got//$'\n'/; }"; fi
  if systemctl is-enabled --quiet vcapture.service 2>/dev/null; then echo "OK|(vcapture-service) it starts with the computer"
  else echo "FAIL|(vcapture-service) vcapture.service is not enabled"; fi
  # a camera that stays writable loses its disk at the next power cut; the former version does not change that, it is said
  got="$(_csi_root_mode)"
  if [ "$got" = ro ]; then echo "OK|(root) read-only"; else echo "NOTE|(root) it reads $got"; fi
}

# --- the small programs: PROGRAM is also the name of its unit ------------------------------------------

_csi_libs() {  # PROGRAM -> its own installer
  case "$1" in
    intercom-cambox) . "$_CSI_HERE/cambox-intercom-switch.sh" ;;
    cambox-tally | strih-tally) . "$_CSI_HERE/cambox-tally.sh" ;;
    mediabox-status) . "$_CSI_HERE/mediabox-status.sh" ;;
    autofocus) . "$_CSI_HERE/cambox-autofocus.sh" ;;
    bkshading-relay) . "$_CSI_HERE/bkshading-deploy-runtime.sh"; . "$_CSI_HERE/shading-release.sh" ;;
  esac
}

# _csi_relay ROOT BOX CACHE -> shading-release.sh works with the pin of BOX and CACHE; sets file (the relay in CACHE), sha.
_csi_relay() {
  SHADING_RELEASE_PIN_FILE="$(shading_pin_file_for_box "$1" "$2")" || return 1
  export SHADING_RELEASE_PIN_FILE SHADING_RELEASE_CACHE="$3"
  file="$(shading_relay_asset_for_arch amd64)" && sha="$(shading_pin_sha256 "$1" "$file")" && file="$3/$(shading_pin_tag "$1")/$file"
}

# _csi_aside PROGRAM -> rc 0 when PROGRAM is the intercom and the rig has its card: its service stays down whatever is done.
_csi_aside() { [ "$1" = intercom-cambox ] && ! _cic_rig_free; }

# cambox_self_about ROOT PROGRAM BOX -> nothing when PROGRAM may be changed here; `no|` = not meant for BOX; `absent|` = no
# unit that loads (a first install needs its secrets; a cut can leave an empty one); `waits|why` = somebody switched it off;
# `aside|what its file says of its version` = the rig has its card, only its files may be changed; `down|why` = it should run
# and fails; `stopped|why` = it should run and somebody, or a run that was cut off, stopped it.
cambox_self_about() {
  local root="$1" program="$2" box="$3" rc=0 is
  _csi_libs "$program"
  case "$program" in
    intercom-cambox) is="$(cambox_intercom_mode "$box")" || return 1; [ "$is" = service ] || rc=1 ;;
    autofocus) autofocus_wanted "$root" "$box" || rc=$? ;;
    *) is="$(sed -n 's/^MEDIABOX_SERVICES=//p' "$root/scripts/mediabox-boxes/$box.env" 2>/dev/null || true)"
       case " $is " in *" $program "*) ;; *) rc=1 ;; esac ;;
  esac
  [ "$rc" -le 1 ] || return 1
  is="$(systemctl show -p LoadState -p ActiveState -p UnitFileState -p ConditionResult "$program.service")" || return 1
  is=" ${is//$'\n'/ } "
  if [ "$rc" = 1 ]; then echo "no|"; return 0; fi
  if [[ "$is" != *" LoadState=loaded "* ]]; then echo "absent|"; return 0; fi
  case "$is" in
    *" UnitFileState=enabled "*) ;;
    *) echo "waits|its service is not enabled"; return 0 ;;
  esac
  if [[ "$is" == *" ActiveState=inactive "* ]] && _csi_aside "$program"; then
    echo "aside|$("$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_BIN" --version 2>/dev/null | head -n 1 || true)"
    return 0
  fi
  case "$is" in
    *" ActiveState=inactive "*" ConditionResult=no "* | *" ConditionResult=no "*" ActiveState=inactive "*) echo "waits|it stands aside for the test of the rig" ;;
    *" ActiveState=inactive "*) echo "stopped|its service does not run" ;;
    *" ActiveState=failed "*) echo "down|its service failed" ;;
    *" ActiveState=activating "*) echo "down|its service starts again and again" ;;
  esac
}

# cambox_self_kept ROOT PROGRAM BOX CACHE -> rc 0 when CACHE/vX.Y.Z holds the pinned files whole. It needs no network.
cambox_self_kept() {
  local root="$1" program="$2" cache="$4" tag sha kind name file
  _csi_libs "$program"
  case "$program" in
    intercom-cambox)
      read -r tag sha <<<"$(cambox_intercom_release_pin "$root")"
      [ -n "$sha" ] && [ "$(_cambox_intercom_file_sha "$cache/$tag/$CAMBOX_INTERCOM_ASSET")" = "$sha" ]
      ;;
    mediabox-status) (cd "$root/bin" 2>/dev/null && sha256sum --status -c mediabox-status.sha256) ;;
    cambox-tally | strih-tally)
      tag="$(tally_pin_tag "$root")" || return 1
      for kind in firmware service; do
        name="$(tally_asset_name "$root" "$kind")" && sha="$(tally_pin_sha256 "$root" "$name")" || return 1
        [ "$(_tally_sha "$cache/$tag/$name")" = "$sha" ] || return 1
      done
      ;;
    autofocus)
      tag="$(autofocus_pin_tag "$root")" && sha="$(autofocus_want_sha "$root")" || return 1
      [ "$(cd "$cache/$tag" 2>/dev/null && sha256sum autofocus autofocus.service | cut -d' ' -f1 | tr '\n' ' ')" = "$sha " ]
      ;;
    bkshading-relay)
      _csi_relay "$root" "$3" "$cache" && [ "$(_shading_sha "$file")" = "$sha" ]
      ;;
  esac
}

# cambox_self_prepare ROOT PROGRAM BOX CACHE -> CACHE/vX.Y.Z holds the pinned release, proved by its own fetch.
cambox_self_prepare() {
  local root="$1" program="$2" box="$3" tag file sha
  _csi_libs "$program"
  case "$program" in
    intercom-cambox) CAMBOX_INTERCOM_CACHE="$4" cambox_intercom_expect "$root" "$box" >/dev/null ;;
    cambox-tally | strih-tally) TALLY_RELEASE_CACHE="$4" tally_release_ensure "$root" >/dev/null ;;
    autofocus) tag="$(autofocus_pin_tag "$root")" && autofocus_fetch "$root" "$4/$tag" ;;
    bkshading-relay) _csi_relay "$root" "$box" "$4" && shading_release_fetch "$root" "${file##*/}" >/dev/null ;;   # not run: /run is noexec
  esac
}

# _csi_machine_stage ROOT BOX DIR -> DIR holds the machine service of the bundle ROOT with what the facts of BOX give.
_csi_machine_stage() { mediabox_status_stage "$1" "$2" "$1/bin/mediabox-status" "bundle $(tr -d '{}" ' < "$1/BUNDLE.json")" "$3"; }

# _csi_stage ROOT PROGRAM BOX CACHE DIR PHASE (`provision`: the intercom's files only) -> what the program's own deploy script puts on a camera, in DIR, from CACHE, and
# on stdout the on-box program it then runs. No secret is staged: the camera keeps those it has.
_csi_stage() {
  local root="$1" program="$2" box="$3" cache="$4" dir="$5" facts file sha
  cambox_self_kept "$root" "$program" "$box" "$cache" || { echo "$program: $cache holds no whole release; nothing was changed" >&2; return 1; }
  case "$program" in
    mediabox-status)
      _csi_machine_stage "$root" "$box" "$dir" >&2 || return 1
      mediabox_status_program "$dir"
      ;;
    intercom-cambox)
      facts="$(CAMBOX_INTERCOM_CACHE="$cache" cambox_intercom_stage "$root" "$box" "$dir")" || return 1
      cambox_intercom_program "$6" "$box" "$facts" "$dir"
      ;;
    cambox-tally)
      export TALLY_RELEASE_CACHE="$cache"
      tally_release_service "$root" "$dir/svc" || return 1
      cp "$dir/svc/scripts/cambox_tally.py" "$dir/svc/systemd/cambox-tally.service" "$dir/svc/scripts/rig_contract.py" "$dir/" || return 1
      cambox_tally_dropin_for "$root" "$box" "$dir/cambox-tally.service" > "$dir/zz-camera-box.conf" || return 1
      tally_fw_fetch "$dir/fw" "$root" || return 1
      cambox_tally_live_program "$dir"
      ;;
    autofocus)   # 68 MB: linked, /tmp of a camera holds 100
      cache="$cache/$(autofocus_pin_tag "$root")" || return 1
      ln -s "$cache/autofocus" "$cache/autofocus.service" "$dir/" || return 1
      autofocus_stage_relay "$root" "$box" "$dir" || return 1
      autofocus_live_program "$dir"
      ;;
    bkshading-relay)
      _csi_relay "$root" "$box" "$cache" || return 1
      bkshading_relay_live_program "$file" "$sha" "$(shading_pin_transport "$root")" start
      ;;
  esac
}

# cambox_self_install ROOT PROGRAM BOX CACHE -> the pinned PROGRAM runs, put there by its own installer.
cambox_self_install() (
  set -euo pipefail
  program="$2"
  _csi_libs "$program"
  if _csi_writable "$1" "$3"; then
    dir="$(mktemp -d)"
    trap 'rm -rf -- "$dir"' EXIT
    text="$(_csi_stage "$1" "$program" "$3" "$4" "$dir" live)"
    bash -s <<<"$text"
    exit
  fi
  phase=live left="$program was not changed."
  if _csi_aside "$program"; then phase=provision left="Nothing of $program was started, its files may be changed."; fi
  _csi_window "$left"
  dir="$(mktemp -d)"
  trap 'rc=$?; rm -rf -- "$dir"; rw_end "$rc"' EXIT
  text="$(_csi_stage "$1" "$program" "$3" "$4" "$dir" "$phase")"
  if [ "$phase" = provision ]; then      # files in a window of ours; nothing starts, and systemd reads the unit for the day it does
    rc=0
    _csi_open
    bash -s <<<"$text" || rc=$?
    _csi_close
    systemctl daemon-reload
    exit "$rc"
  fi
  if [ "$RW_ROOT" = rw ]; then _csi_open; _csi_close; fi     # a killed run left it open; these installers want it read-only
  # a run that was cut off left the intercom down, which its installer takes for a state nobody declared
  if [ "$program" = intercom-cambox ] && _cic_unit_read "$program.service" && _cic_is_down; then
    systemctl start "$program.service" || true
  fi
  _csi_marked bash -s <<<"$text"
)

# _csi_read SNIPPET -> what the read-only text SNIPPET prints says of this box.
_csi_read() (
  for v in CAMBOX_TALLY_BIN_PATH CAMBOX_TALLY_SERVICE_PATH CAMBOX_TALLY_CONTRACT_PATH CAMBOX_TALLY_DROPIN_PATH TALLY_FW_DIR \
    TALLY_FW_CONF AUTOFOCUS_BIN_PATH AUTOFOCUS_UNIT_PATH AUTOFOCUS_RELAY_DROPIN AUTOFOCUS_MIC_DROPIN AUTOFOCUS_MIC_KEY; do
    [ -z "${!v:-}" ] || printf -v "$v" %s "${CAMBOX_SELF_ROOT:-}${!v}"
  done
  bash -c "$("$1")" || true
)

# cambox_self_grade ROOT PROGRAM BOX CACHE -> one row by the same verdict verify-device gives. Always rc 0.
cambox_self_grade() {
  local root="$1" program="$2" box="$3" block said file sha dir
  _csi_libs "$program"
  case "$program" in
    intercom-cambox)
      block="$(_csi_read cambox_intercom_gather_remote_snippet)"
      # the status page is judged by the caller, who knows what was wrong before
      said="$(CAMBOX_INTERCOM_CACHE="$4" cambox_intercom_expect "$root" "$box" || true)"
      said="$(cambox_intercom_verdict "$block" service "$box" "$said" | grep -v '^FAIL: the status page ' || true)"
      said="${said:-ok}"
      ;;
    cambox-tally)
      export TALLY_RELEASE_CACHE="$4"
      block="$(_csi_read cambox_tally_gather_snippet)"
      said="$(cambox_tally_verdict "$block" "$(cambox_tally_want_sha "$root" "$box")" "$(tally_fw_want "$root")")"
      [ "$said" != ok ] || said="$(cambox_tally_contract_verdict "$block" "$root" "$box")"
      ;;
    autofocus)
      block="$(_csi_read autofocus_gather_snippet)"
      said="$(autofocus_verdict "$block" "$root" "$box")"
      ;;
    mediabox-status)    # its files and facts, also with another program of this computer unwell; verify-device judges that too
      dir="$(mktemp -d)"
      if ! said="$(_csi_machine_stage "$root" "$box" "$dir" 2>&1 >/dev/null)" \
        || ! said="$(mediabox_status_changes "$dir" "${MEDIABOX_STATUS_ROOT:-}")"; then said="it cannot be compared: $said"
      elif [ -n "$said" ] && [ "$said" != boot ]; then said="not as the bundle has it: $said"
      elif ! systemctl is-enabled --quiet mediabox-status.service; then said="its service is not enabled"
      else said=ok; fi
      rm -rf -- "$dir"
      ;;
    bkshading-relay)    # its files; verify-device also reads the relay's settings, which hold a secret
      said=ok
      block="${BKSHADING_RELAY_ROOT:-}$(bkshading_relay_bin_path)"
      if ! _csi_relay "$root" "$box" "$4" || [ "$(_shading_sha "$block")" != "$sha" ] || ! [ -x "$block" ]; then
        said="$block is not the pinned relay"
      elif [ "$(shading_pin_transport "$root")" = rest ] \
        && [ "$(_shading_sha "$(bkshading_camera_link_network_path)")" != "$(bkshading_camera_link_sha)" ]; then
        said="$(bkshading_camera_link_network_path) is not the one of the contract: the relay cannot find the camera"
      fi
      ;;
  esac
  case "$said" in
    ok* | on\ * | off\ *) echo "OK|($program-release) it is the pinned one" ;;
    *) echo "FAIL|($program-release) ${said//$'\n'/; }" ;;
  esac
}
