#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements but the guarded
# sources) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/nic-standard.sh -- dstack's ONE NIC standard on every camera-box Linux box (issue 1577,
# dstack #465; the owner 20.11.2026: "mali by sme mat jednotne funkcne nastavenia a nie ze co projekt to
# ine nastavenie"). camera-box keeps NO NIC value and NO setter of its own:
#   * the VALUES: dstack's docs/nic-standard.json at the tag of scripts/dstack-nic-standard.pin (v11: EEE
#     off and pause rx/tx off on every wired NIC, the Realtek entries), fetched by the exact tag and
#     sha256-proved (dstack_pinned_fetch), installed to /usr/local/lib/camera-box/nic-standard/;
#   * the SETTER: dstack's tools/linux/nic-standard-apply.py from the same tag, installed in the SAME folder
#     (it loads the checker from its own folder);
#   * the GRADE: dstack's read-only tools/linux/nic-standard-check.py from the same tag; exit 0 = every row
#     PASS (verify-strih item 32 / verify-imag (bb) row `nic-standard`, verify-device (bd));
#   * the LAUNCHER /usr/local/sbin/nic-standard-apply, rendered per ROLE (nic_standard_launcher_text): it
#     holds no value, it names the NICs with no Dante leg (`--no-dante`, nic_standard_no_dante) and execs
#     dstack's setter on the installed standard. It runs from the udev add rule, rc.local (OBS boxes), the
#     networkd-dispatcher hook and setup. The checker gets the SAME `--no-dante` list.
# ROLE: `obs-box` (no --no-dante: dstack ruled pause off for atlantic / ixgbe, dstack#465) or `cambox`
# (every onboard port, cambox_lan_nics: a cambox carries no Dante leg, dstack 7.12.2026).
# A value change is a dstack change + a pin bump here, never an edit of this lib.
#
# Seams: NIC_STANDARD_ROOT (the checkout), NIC_STANDARD_PIN_FILE, NIC_STANDARD_CACHE (default
# <root>/dstack-release), NIC_STANDARD_URL (the raw base; tests file://), NIC_STANDARD_DIR,
# NIC_STANDARD_APPLIER, NIC_STANDARD_UDEV_RULE, NIC_STANDARD_LEGACY_UDEV_RULE, NIC_STANDARD_OWNER,
# NIC_STANDARD_SYS (the sysfs root the launcher and the gather derive --no-dante from; tests only);
# udevadm / python3 from PATH.

if ! declare -F dstack_pinned_fetch >/dev/null; then
  # shellcheck source=scripts/lib/dstack-pinned.sh
  if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/dstack-pinned.sh"; else . ./dstack-pinned.sh; fi
fi
if ! declare -F _obs_box_write_text >/dev/null; then
  # shellcheck source=scripts/lib/obs-box-write.sh
  if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/obs-box-write.sh"; else . ./obs-box-write.sh; fi
fi
if ! declare -F cambox_lan_nics >/dev/null; then
  # shellcheck source=scripts/lib/cambox-dsync-unit.sh
  if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/cambox-dsync-unit.sh"; else . ./cambox-dsync-unit.sh; fi
fi

_nic_standard_root() { printf '%s' "${NIC_STANDARD_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; }

# nic_standard_pin ROOT KEY -> the pin's value of KEY (TAG | COMMIT | VERSION | JSON_SHA256 | CHECK_SHA256 |
# APPLY_SHA256).
nic_standard_pin() {
  dstack_pinned_value "${NIC_STANDARD_PIN_FILE:-${1:?tree required}/scripts/dstack-nic-standard.pin}" \
    "DSTACK_NIC_STANDARD_${2:?key required}" dstack-nic-standard
}

# The installed paths. The launcher path is a constant: the udev rule and the hooks name it.
nic_standard_dir() { printf '%s' "${NIC_STANDARD_DIR:-/usr/local/lib/camera-box/nic-standard}"; }
nic_standard_applier() { printf '%s' /usr/local/sbin/nic-standard-apply; }
_nic_standard_applier_dest() { printf '%s' "${NIC_STANDARD_APPLIER:-$(nic_standard_applier)}"; }
_nic_standard_udev_dest() { printf '%s' "${NIC_STANDARD_UDEV_RULE:-/etc/udev/rules.d/70-nic-standard.rules}"; }

# nic_standard_no_dante ROLE SYSROOT -> the NICs with no Dante leg, one per line (dstack's `--no-dante`: an
# autonegotiated pause is kept there, a forced one is still turned off). Derived ON the box at every run from
# the box's own fact, never a literal list: a cambox = every onboard `enp*` port (cambox_lan_nics, the
# netplan LAN rule; the cable sits in either port, issue 1439); an OBS box = none. An unknown role is rc 1.
nic_standard_no_dante() {
  local role="${1-}" sys="${2-}" list=""
  case "$role" in
    cambox) list="$(cambox_lan_nics "$sys" 2>/dev/null)" || list="" ;;
    obs-box) ;;
    *) echo "nic_standard_no_dante: unknown role '${role}' (cambox | obs-box)" >&2; return 1 ;;
  esac
  [ -z "$list" ] || printf '%s\n' "${list//,/$'\n'}"
}

# nic_standard_launcher_text ROLE -> /usr/local/sbin/nic-standard-apply for ROLE: dstack's setter on the
# installed standard with the role's `--no-dante` list, plus the caller's arguments (`--dry-run`). Called
# without an interface: dstack's setter walks every wired NIC for eee / pause anyway, and a positional
# IFACE only narrows its Realtek pass (a named non-Realtek NIC is a FAIL there).
nic_standard_launcher_text() {
  local role="${1-}"
  case "$role" in cambox | obs-box) ;; *)
    echo "nic_standard_launcher_text: unknown role '${role}' (cambox | obs-box)" >&2; return 1 ;; esac
  printf '%s\n' '#!/bin/bash' \
    "# camera-box (issue 1577): dstack's pinned NIC-standard setter, role ${role}; rendered by scripts/lib/nic-standard.sh." \
    "# It holds no NIC value: it names the NICs with no Dante leg (--no-dante) and runs dstack's setter." \
    'set -euo pipefail' \
    '# udev starts this with no PATH: the setter would not find ethtool (issue 1703)' \
    'export PATH="${PATH:+${PATH}:}/usr/sbin:/usr/bin:/sbin:/bin"'
  if [ "$role" = cambox ]; then declare -f cambox_lan_nics || return 1; fi
  declare -f nic_standard_no_dante || return 1
  printf '%s\n' "d=$(printf '%q' "$(nic_standard_dir)")" \
    "mapfile -t nd < <(nic_standard_no_dante ${role} \"\${NIC_STANDARD_SYS:-/sys}\")"
  if [ "$role" = cambox ]; then
    printf '%s\n' '[ "${#nd[@]}" -gt 0 ] || echo "nic-standard-apply: no onboard enp* port found: no --no-dante, every pause is set off (issue 1577)" >&2'
  fi
  printf '%s\n' 'a=(); for n in "${nd[@]}"; do a+=(--no-dante "$n"); done'
  # issue 1441: udev runs this while the card is down, and dstack's setter skips a card that is down unless told --all.
  # Set there it resets no link. A cambox is served by its networkd-dispatcher hook, which NetworkManager never runs.
  [ "$role" != obs-box ] || printf '%s\n' 'a+=(--all)'
  printf '%s\n' \
    'exec python3 -I "$d/nic-standard-apply.py" --standard "$d/nic-standard.json" "${a[@]}" "$@"'
}

# nic_standard_udev_rule -- the rule that runs the launcher the moment a wired NIC is added, before its link
# comes up (a set on an UP link may reset it; r8152 forgets its settings on every USB re-attach; the
# networkd-dispatcher hook never fires for a NetworkManager NIC). It replaces the dstack#465 follow-up's
# EEE-only 70-obs-box-eee-off.rules. A failed run only logs.
nic_standard_udev_rule() {
  printf '%s\n' '# camera-box (issue 1577): dstack NIC standard on every wired NIC at add, before the link is up' \
    "ACTION==\"add\", SUBSYSTEM==\"net\", TEST==\"device\", TEST!=\"wireless\", TEST!=\"phy80211\", RUN+=\"$(nic_standard_applier)\""
}

# nic_standard_hook_cmd -- the ONE line the boot / dispatcher hooks run (never fails its caller).
nic_standard_hook_cmd() { printf '%s || true\n' "$(nic_standard_applier)"; }

# nic_standard_ensure ROOT -> prints <cache>/<tag> once the standard, the checker and the setter there carry
# the pinned sha256 (fetched by the exact tag when missing). rc 1 + a named line otherwise.
nic_standard_ensure() {
  local root="${1:?tree required}" tag dir json_sha check_sha apply_sha base
  tag="$(nic_standard_pin "$root" TAG)" || return 1
  json_sha="$(nic_standard_pin "$root" JSON_SHA256)" || return 1
  check_sha="$(nic_standard_pin "$root" CHECK_SHA256)" || return 1
  apply_sha="$(nic_standard_pin "$root" APPLY_SHA256)" || return 1
  dir="${NIC_STANDARD_CACHE:-${root%/}/dstack-release}/${tag}"
  base="${NIC_STANDARD_URL:-https://raw.githubusercontent.com/zbynekdrlik/dstack}"
  dstack_pinned_fetch dstack-nic-standard "$dir" "$base" "$tag" docs/nic-standard.json "$json_sha" || return 1
  dstack_pinned_fetch dstack-nic-standard "$dir" "$base" "$tag" tools/linux/nic-standard-check.py "$check_sha" || return 1
  dstack_pinned_fetch dstack-nic-standard "$dir" "$base" "$tag" tools/linux/nic-standard-apply.py "$apply_sha" || return 1
  printf '%s\n' "$dir"
}

# nic_standard_install ROOT ROLE -- dstack's standard, checker and setter (0644, ONE folder) installed, the
# ROLE's launcher (0755) and the udev rule written (udev reloaded only on a change), the retired EEE-only
# rule removed. Every file through obs_box_write_if_changed (compare, rewrite only on a difference, one
# rename). rc 1 + a named line.
nic_standard_install() {
  local root="${1:?tree required}" role="${2-}" src dir owner out legacy changed=0 f
  nic_standard_launcher_text "$role" >/dev/null || return 1
  src="$(nic_standard_ensure "$root")" || return 1
  dir="$(nic_standard_dir)"; owner="${NIC_STANDARD_OWNER:-root:root}"
  mkdir -p "$dir" "$(dirname "$(_nic_standard_applier_dest)")" "$(dirname "$(_nic_standard_udev_dest)")" \
    || { echo "nic-standard: cannot create the install dirs" >&2; return 1; }
  for f in nic-standard.json nic-standard-check.py nic-standard-apply.py; do
    obs_box_write_if_changed "${dir}/${f}" 0644 "$owner" nic-standard <"${src}/${f}" || return 1
  done
  obs_box_write_if_changed_rendered "$(_nic_standard_applier_dest)" 0755 "$owner" nic-standard nic_standard_launcher_text "$role" || return 1
  out="$(obs_box_write_if_changed_rendered "$(_nic_standard_udev_dest)" 0644 "$owner" nic-standard-udev nic_standard_udev_rule)" || return 1
  printf '%s\n' "$out"
  case "$out" in *written*) changed=1 ;; esac
  legacy="${NIC_STANDARD_LEGACY_UDEV_RULE:-/etc/udev/rules.d/70-obs-box-eee-off.rules}"
  if [ -e "$legacy" ]; then
    rm -f "$legacy" || { echo "nic-standard: cannot remove the retired EEE-only rule ${legacy}" >&2; return 1; }
    echo "nic-standard: removed the retired EEE-only rule ${legacy} (the standard's rule covers EEE)"; changed=1
  fi
  if [ "$changed" = 1 ]; then
    udevadm control --reload-rules || echo "WARNING: udevadm reload failed; the NIC standard rule applies at the next boot"
  fi
}

# nic_standard_ensure_ethtool -- dstack's setter reads and sets every NIC through ethtool. The cambox image
# does not bake it in and setup-device STEP 16's package line comes later, so the cambox install installs it
# first (else every read is empty, FAIL). stdin is closed: the live apply arrives on `bash -s` stdin, which
# apt must never read. rc 1 + a named line.
nic_standard_ensure_ethtool() {
  command -v ethtool >/dev/null 2>&1 && return 0
  { apt-get update -qq && apt-get install -y -qq ethtool --no-upgrade; } </dev/null \
    || { echo "nic-standard: ethtool could not be installed -- dstack's NIC setter needs it (issue 1577)" >&2; return 1; }
}

# The networkd-dispatcher routable hook (the launcher on every routable event), ONE writer for every role:
# nic_standard_dispatcher_hook_text [WHERE] (default "this cambox", the box name on an OBS box) and
# nic_standard_hook_install [WHERE] (0755, written only when it differs). rc 1 + a named line.
_nic_standard_hook_dest() { printf '%s' "${NIC_STANDARD_DISPATCHER_HOOK:-/etc/networkd-dispatcher/routable.d/optimize-nic}"; }
nic_standard_dispatcher_hook_text() {
  printf '%s\n' '#!/bin/bash' \
    "# dstack's NIC standard (issue 1577) on ${1:-this cambox}, whenever an interface becomes routable." \
    "$(nic_standard_hook_cmd)"
}
nic_standard_hook_install() {
  local where="${1:-this cambox}" hook
  hook="$(_nic_standard_hook_dest)"
  mkdir -p "$(dirname "$hook")" || { echo "nic-standard: cannot create $(dirname "$hook")" >&2; return 1; }
  obs_box_write_if_changed_rendered "$hook" 0755 "${NIC_STANDARD_OWNER:-root:root}" nic-standard-hook \
    nic_standard_dispatcher_hook_text "$where" || return 1
}

# nic_standard_cambox_install ROOT -- the WHOLE cambox half, the ONE function setup-device STEP 14 and the live
# apply (scripts/cambox-nic-standard-apply.sh, inside its rw window) both call: ethtool, dstack's pinned files
# + the cambox launcher + the udev rule (nic_standard_install ROOT cambox), the routable hook. Files only;
# nothing is applied here (nic_standard_apply_now does that). rc 1 + a named line.
nic_standard_cambox_install() {
  local root="${1:?tree required}"
  nic_standard_ensure_ethtool || return 1
  nic_standard_install "$root" cambox || return 1
  nic_standard_hook_install "this cambox" || return 1
}

# nic_standard_apply_now -- run the installed launcher: dstack's dry run first (its plan, and a WARNING when it
# names a change that may reset a link), then the apply. rc 1 when the standard is unusable (the setter's
# exit 2) or nothing could run (126/127: the launcher or python3); a NIC it could not set is a WARNING here and a FAIL in verify (dstack's checker).
nic_standard_apply_now() {
  local app plan rc=0
  app="$(_nic_standard_applier_dest)"
  plan="$("$app" --dry-run 2>&1)" || rc=$?
  printf '%s\n' "$plan" | sed 's/^/  nic-standard (plan): /'
  case "$rc" in
    2) echo "nic-standard: the installed standard is unusable (above): ask dstack" >&2; return 1 ;;
    126 | 127) echo "nic-standard: the launcher or python3 cannot run (rc=$rc, above)" >&2; return 1 ;;
  esac
  case $'\n'"$plan" in *$'\nWARN'*)
    echo "  WARNING: nic-standard: the plan above changes an UP link, which may reset it (a short link drop; the atlantic NIC reset for ~8 s on a VLAN add, 23.10.2026)" ;;
  esac
  rc=0
  plan="$("$app" 2>&1)" || rc=$?
  printf '%s\n' "$plan" | sed 's/^/  nic-standard: /'
  case "$rc" in
    0) ;;
    2) echo "nic-standard: the installed standard is unusable: ask dstack" >&2; return 1 ;;
    126 | 127) echo "nic-standard: the launcher or python3 cannot run (rc=$rc, above)" >&2; return 1 ;;
    *) echo "  WARNING: nic-standard: a NIC is still outside dstack's standard (above, rc=$rc) -- verify FAILs it" ;;
  esac
}

# nic_standard_expected ROOT -> `NICSTD_JSON_SHA=.. NICSTD_CHECK_SHA=.. NICSTD_APPLY_SHA=..` shell assignments
# for a gather: the pin's sha256 of dstack's three files (empty when unreadable, which the verdict grades FAIL).
nic_standard_expected() {
  local root="${1:?tree required}" j c a
  j="$(nic_standard_pin "$root" JSON_SHA256 2>/dev/null)" || j=""
  c="$(nic_standard_pin "$root" CHECK_SHA256 2>/dev/null)" || c=""
  a="$(nic_standard_pin "$root" APPLY_SHA256 2>/dev/null)" || a=""
  printf 'NICSTD_JSON_SHA=%q\nNICSTD_CHECK_SHA=%q\nNICSTD_APPLY_SHA=%q\n' "$j" "$c" "$a"
}

# nic_standard_gather ROLE -- read-only, any user (the checker needs no root), ON the box; uses NICSTD_*_SHA.
# Prints nicstd_files= (dstack's three files carry the pinned sha256), nicstd_apply= (the launcher is ROLE's,
# byte for byte), nicstd_udev= (the rule is byte-identical), nicstd_check_rc= (dstack's checker exit, run
# with ROLE's --no-dante list) and nicstd_fail= (its FAIL lines, `; `-joined). A missing
# python3/timeout/file reads as a non-zero rc, never a pass.
nic_standard_gather() {
  local role="${1-}" d out rc=0 files=0 apply=0 udev=0 j c s n
  local -a nd=() a=()
  d="$(nic_standard_dir)"
  j="$(sha256sum "$d/nic-standard.json" 2>/dev/null | cut -d' ' -f1 || true)"
  c="$(sha256sum "$d/nic-standard-check.py" 2>/dev/null | cut -d' ' -f1 || true)"
  s="$(sha256sum "$d/nic-standard-apply.py" 2>/dev/null | cut -d' ' -f1 || true)"
  [ -n "${NICSTD_JSON_SHA:-}" ] && [ "$j" = "$NICSTD_JSON_SHA" ] && [ -n "${NICSTD_CHECK_SHA:-}" ] \
    && [ "$c" = "$NICSTD_CHECK_SHA" ] && [ -n "${NICSTD_APPLY_SHA:-}" ] && [ "$s" = "$NICSTD_APPLY_SHA" ] && files=1
  cmp -s "${NIC_STANDARD_APPLIER:-$(nic_standard_applier)}" <(nic_standard_launcher_text "$role" 2>/dev/null) && apply=1
  cmp -s "${NIC_STANDARD_UDEV_RULE:-/etc/udev/rules.d/70-nic-standard.rules}" <(nic_standard_udev_rule) && udev=1
  mapfile -t nd < <(nic_standard_no_dante "$role" "${NIC_STANDARD_SYS:-/sys}" 2>/dev/null || true)
  for n in "${nd[@]}"; do [ -z "$n" ] || a+=(--no-dante "$n"); done
  out="$(timeout 120 python3 -I "$d/nic-standard-check.py" --standard "$d/nic-standard.json" "${a[@]}" 2>&1)" || rc=$?
  printf 'nicstd_files=%s\nnicstd_apply=%s\nnicstd_udev=%s\nnicstd_check_rc=%s\nnicstd_fail=%s\n' \
    "$files" "$apply" "$udev" "$rc" "$(printf '%s\n' "$out" | { grep -E '^FAIL' || true; } | tr -s ' ' | tr '|' '/' | paste -sd ';' -)"
}

# nic_standard_gather_functions -- `declare -f` of every function nic_standard_gather needs on the box.
nic_standard_gather_functions() {
  declare -f nic_standard_dir nic_standard_applier cambox_lan_nics nic_standard_no_dante \
    nic_standard_launcher_text nic_standard_udev_rule nic_standard_gather
}

# nic_standard_gather_snippet ROOT ROLE -> a self-contained read-only bash text (for ssh / bash -c) printing
# the nicstd_* facts: the expected sha256 from ROOT + the gather and its helpers embedded by `declare -f`.
nic_standard_gather_snippet() {
  local role="${2-}"
  nic_standard_launcher_text "$role" >/dev/null || return 1
  nic_standard_expected "${1:?tree required}"
  nic_standard_gather_functions
  printf 'nic_standard_gather %s\n' "$role"
}

# nic_standard_verdict FILES LAUNCHER UDEV CHECK_RC FAIL_LINES -> one detail line; rc 0 iff the box carries
# dstack's pinned standard + checker + setter, the role's launcher, the rule, and dstack's checker exits 0. Pure.
nic_standard_verdict() {
  local files="${1-}" apply="${2-}" udev="${3-}" rc="${4-}" failed="${5-}" ok=0
  [ "$files" = 1 ] && [ "$apply" = 1 ] && [ "$udev" = 1 ] && [ "$rc" = 0 ] && ok=1
  printf 'dstack pinned standard+checker+setter=%s launcher=%s udev-add-rule=%s checker exit=%s%s -- setup installs them (nic_standard_install) and applies the standard (issue 1577)\n' \
    "$files" "$apply" "$udev" "${rc:-unread}" "${failed:+ FAIL: ${failed}}"
  [ "$ok" = 1 ]
}
