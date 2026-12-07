#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements but the guarded
# sources) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/nic-standard.sh -- dstack's ONE NIC standard on every camera-box Linux box (issue 1577,
# dstack #465; the owner 20.11.2026: "mali by sme mat jednotne funkcne nastavenia a nie ze co projekt to
# ine nastavenie"). camera-box keeps NO NIC value of its own:
#   * the VALUES: dstack's docs/nic-standard.json at the tag of scripts/dstack-nic-standard.pin (v10: EEE
#     off and pause rx/tx off on every wired NIC), fetched by the exact tag and sha256-proved
#     (dstack_pinned_fetch), installed to /usr/local/lib/camera-box/nic-standard/;
#   * the GRADE: dstack's read-only tools/linux/nic-standard-check.py from the same tag, installed beside
#     it; exit 0 = every row PASS (verify-strih item 32 / verify-imag (bb) row `nic-standard`, verify-device);
#   * the SETTER: camera-box's scripts/nic_standard_apply.py installed as /usr/local/sbin/nic-standard-apply,
#     which reads the installed standard and changes only a NIC that reads outside it. It runs from the
#     udev add rule (before the link is up), rc.local (boot), the networkd-dispatcher hook and setup.
# A value change is a dstack change + a pin bump here, never an edit of this lib.
#
# Seams: NIC_STANDARD_ROOT (the checkout), NIC_STANDARD_PIN_FILE, NIC_STANDARD_CACHE (default
# <root>/dstack-release), NIC_STANDARD_URL (the raw base; tests file://), NIC_STANDARD_DIR,
# NIC_STANDARD_APPLIER, NIC_STANDARD_UDEV_RULE, NIC_STANDARD_LEGACY_UDEV_RULE, NIC_STANDARD_OWNER;
# udevadm / python3 from PATH.

if ! declare -F dstack_pinned_fetch >/dev/null; then
  # shellcheck source=scripts/lib/dstack-pinned.sh
  if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/dstack-pinned.sh"; else . ./dstack-pinned.sh; fi
fi
if ! declare -F obs_box_write_if_changed >/dev/null; then
  # shellcheck source=scripts/lib/obs-box-write.sh
  if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/obs-box-write.sh"; else . ./obs-box-write.sh; fi
fi

_nic_standard_root() { printf '%s' "${NIC_STANDARD_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; }

# nic_standard_pin ROOT KEY -> the pin's value of KEY (TAG | COMMIT | VERSION | JSON_SHA256 | CHECK_SHA256).
nic_standard_pin() {
  dstack_pinned_value "${NIC_STANDARD_PIN_FILE:-${1:?tree required}/scripts/dstack-nic-standard.pin}" \
    "DSTACK_NIC_STANDARD_${2:?key required}" dstack-nic-standard
}

# The installed paths. The applier path is a constant: the udev rule and the hooks name it.
nic_standard_dir() { printf '%s' "${NIC_STANDARD_DIR:-/usr/local/lib/camera-box/nic-standard}"; }
nic_standard_applier() { printf '%s' /usr/local/sbin/nic-standard-apply; }
_nic_standard_applier_dest() { printf '%s' "${NIC_STANDARD_APPLIER:-$(nic_standard_applier)}"; }
_nic_standard_udev_dest() { printf '%s' "${NIC_STANDARD_UDEV_RULE:-/etc/udev/rules.d/70-nic-standard.rules}"; }

# nic_standard_udev_rule -- the rule that runs the setter on every wired NIC the moment the device is added,
# before its link comes up (a set on an UP link renegotiates it; r8152 forgets its settings on every USB
# re-attach; the networkd-dispatcher hook never fires for a NetworkManager NIC). It replaces the dstack#465
# follow-up's EEE-only 70-obs-box-eee-off.rules. A failed run only logs.
nic_standard_udev_rule() {
  printf '%s\n' '# camera-box (issue 1577): dstack NIC standard (EEE off, pause off) on every wired NIC at add, before the link is up' \
    "ACTION==\"add\", SUBSYSTEM==\"net\", TEST==\"device\", TEST!=\"wireless\", TEST!=\"phy80211\", RUN+=\"$(nic_standard_applier) \$name\""
}

# nic_standard_hook_cmd [IFACE_EXPR] -- the ONE line the boot / dispatcher hooks run (never fails its caller).
nic_standard_hook_cmd() { printf '%s %s|| true\n' "$(nic_standard_applier)" "${1:+$1 }"; }

# nic_standard_ensure ROOT -> prints <cache>/<tag> once the standard and the checker there carry the pinned
# sha256 (fetched by the exact tag when missing). rc 1 + a named line otherwise.
nic_standard_ensure() {
  local root="${1:?tree required}" tag dir json_sha check_sha base
  tag="$(nic_standard_pin "$root" TAG)" || return 1
  json_sha="$(nic_standard_pin "$root" JSON_SHA256)" || return 1
  check_sha="$(nic_standard_pin "$root" CHECK_SHA256)" || return 1
  dir="${NIC_STANDARD_CACHE:-${root%/}/dstack-release}/${tag}"
  base="${NIC_STANDARD_URL:-https://raw.githubusercontent.com/zbynekdrlik/dstack}"
  dstack_pinned_fetch dstack-nic-standard "$dir" "$base" "$tag" docs/nic-standard.json "$json_sha" || return 1
  dstack_pinned_fetch dstack-nic-standard "$dir" "$base" "$tag" tools/linux/nic-standard-check.py "$check_sha" || return 1
  printf '%s\n' "$dir"
}

# nic_standard_install ROOT -- the standard + checker (0644) and the setter (0755) installed, the udev rule
# written (udev reloaded only on a change), the retired EEE-only rule removed. Every file through
# obs_box_write_if_changed (compare, rewrite only on a difference, one rename). rc 1 + a named line.
nic_standard_install() {
  local root="${1:?tree required}" src dir owner out legacy changed=0
  src="$(nic_standard_ensure "$root")" || return 1
  dir="$(nic_standard_dir)"; owner="${NIC_STANDARD_OWNER:-root:root}"
  mkdir -p "$dir" "$(dirname "$(_nic_standard_applier_dest)")" "$(dirname "$(_nic_standard_udev_dest)")" \
    || { echo "nic-standard: cannot create the install dirs" >&2; return 1; }
  obs_box_write_if_changed "${dir}/nic-standard.json" 0644 "$owner" nic-standard <"${src}/nic-standard.json" || return 1
  obs_box_write_if_changed "${dir}/nic-standard-check.py" 0644 "$owner" nic-standard <"${src}/nic-standard-check.py" || return 1
  obs_box_write_if_changed "$(_nic_standard_applier_dest)" 0755 "$owner" nic-standard <"${root%/}/scripts/nic_standard_apply.py" || return 1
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

# nic_standard_apply_now -- run the installed setter on every wired NIC: the dry run first (what changes, and
# a WARNING for an UP link a change renegotiates), then the apply. rc 1 when the standard is unusable
# (the setter's exit 2); a NIC it could not set is a WARNING here and a FAIL in verify (dstack's checker).
nic_standard_apply_now() {
  local app plan rc=0
  app="$(_nic_standard_applier_dest)"
  plan="$("$app" --standard "$(nic_standard_dir)/nic-standard.json" --dry-run 2>&1)" || rc=$?
  printf '%s\n' "$plan" | sed 's/^/  nic-standard (plan): /'
  [ "$rc" != 2 ] || { echo "nic-standard: the installed standard is unusable (above): ask dstack" >&2; return 1; }
  case "$plan" in *"link UP"*)
    echo "  WARNING: nic-standard: a pause/EEE change on an UP link renegotiates it (a short link drop; the atlantic NIC reset for ~8 s on a VLAN add, 23.10.2026)" ;;
  esac
  rc=0
  plan="$("$app" --standard "$(nic_standard_dir)/nic-standard.json" 2>&1)" || rc=$?
  printf '%s\n' "$plan" | sed 's/^/  nic-standard: /'
  case "$rc" in
    0) ;;
    2) echo "nic-standard: the installed standard is unusable: ask dstack" >&2; return 1 ;;
    *) echo "  WARNING: nic-standard: a NIC is still outside dstack's standard (above, rc=$rc) -- verify FAILs it" ;;
  esac
}

# nic_standard_expected ROOT -> `NICSTD_JSON_SHA=.. NICSTD_CHECK_SHA=.. NICSTD_APPLY_SHA=..` shell assignments
# for a gather (computed on the caller's side from the pin and the repo's setter; empty when unreadable,
# which the verdict grades FAIL).
nic_standard_expected() {
  local root="${1:?tree required}" j c a
  j="$(nic_standard_pin "$root" JSON_SHA256 2>/dev/null)" || j=""
  c="$(nic_standard_pin "$root" CHECK_SHA256 2>/dev/null)" || c=""
  a="$(dstack_pinned_sha "${root%/}/scripts/nic_standard_apply.py")"
  printf 'NICSTD_JSON_SHA=%q\nNICSTD_CHECK_SHA=%q\nNICSTD_APPLY_SHA=%q\n' "$j" "$c" "$a"
}

# nic_standard_gather -- read-only, any user (the checker needs no root), ON the box; uses NICSTD_*_SHA.
# Prints nicstd_files= (both dstack files carry the pinned sha256), nicstd_apply= (the setter is the repo's),
# nicstd_udev= (the rule is byte-identical), nicstd_check_rc= (dstack's checker exit) and nicstd_fail= (its
# FAIL lines, `; `-joined). A missing python3/timeout/file reads as a non-zero rc, never a pass.
nic_standard_gather() {
  local d out rc=0 files=0 apply=0 udev=0 j c a
  d="$(nic_standard_dir)"
  j="$(sha256sum "$d/nic-standard.json" 2>/dev/null | cut -d' ' -f1 || true)"
  c="$(sha256sum "$d/nic-standard-check.py" 2>/dev/null | cut -d' ' -f1 || true)"
  a="$(sha256sum "${NIC_STANDARD_APPLIER:-$(nic_standard_applier)}" 2>/dev/null | cut -d' ' -f1 || true)"
  [ -n "${NICSTD_JSON_SHA:-}" ] && [ "$j" = "$NICSTD_JSON_SHA" ] && [ -n "${NICSTD_CHECK_SHA:-}" ] && [ "$c" = "$NICSTD_CHECK_SHA" ] && files=1
  [ -n "${NICSTD_APPLY_SHA:-}" ] && [ "$a" = "$NICSTD_APPLY_SHA" ] && apply=1
  cmp -s "${NIC_STANDARD_UDEV_RULE:-/etc/udev/rules.d/70-nic-standard.rules}" <(nic_standard_udev_rule) && udev=1
  out="$(timeout 120 python3 -I "$d/nic-standard-check.py" --standard "$d/nic-standard.json" 2>&1)" || rc=$?
  printf 'nicstd_files=%s\nnicstd_apply=%s\nnicstd_udev=%s\nnicstd_check_rc=%s\nnicstd_fail=%s\n' \
    "$files" "$apply" "$udev" "$rc" "$(printf '%s\n' "$out" | { grep -E '^FAIL' || true; } | tr -s ' ' | tr '|' '/' | paste -sd ';' -)"
}

# nic_standard_gather_snippet ROOT -> a self-contained read-only bash text (for ssh / bash -c) printing the
# nicstd_* facts: the expected sha256 from ROOT + the gather and its helpers embedded by `declare -f`.
nic_standard_gather_snippet() {
  nic_standard_expected "${1:?tree required}"
  declare -f nic_standard_dir nic_standard_applier nic_standard_udev_rule nic_standard_gather
  printf '%s\n' nic_standard_gather
}

# nic_standard_verdict FILES APPLY UDEV CHECK_RC FAIL_LINES -> one detail line; rc 0 iff the box carries the
# pinned standard, the repo's setter, the rule, and dstack's checker exits 0. Pure.
nic_standard_verdict() {
  local files="${1-}" apply="${2-}" udev="${3-}" rc="${4-}" failed="${5-}" ok=0
  [ "$files" = 1 ] && [ "$apply" = 1 ] && [ "$udev" = 1 ] && [ "$rc" = 0 ] && ok=1
  printf 'dstack pinned standard+checker=%s setter=%s udev-add-rule=%s checker exit=%s%s -- setup installs them (nic_standard_install) and applies the standard (issue 1577)\n' \
    "$files" "$apply" "$udev" "${rc:-unread}" "${failed:+ FAIL: ${failed}}"
  [ "$ok" = 1 ]
}
