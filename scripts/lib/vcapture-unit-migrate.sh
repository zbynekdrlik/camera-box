# shellcheck shell=bash
# airuleset:script-ok source-only lib (no top-level set -euo pipefail: it is sourced into setup-device.sh
# and deploy-fleet.sh, which run under their own errexit).
#
# scripts/lib/vcapture-unit-migrate.sh -- issue 1599, owner 18.12.2026: the capture program is vstack's
# `vcapture` (v1.9.7), and its service on the box is `vcapture.service`. A camera box provisioned before
# that runs `/usr/local/bin/camera-box` under `camera-box.service` (+ `camera-box.service.d/`). This is the
# ONE move from the old names to the new ones, shared by setup-device.sh (before its unit step) and
# deploy-fleet.sh (inside its rw window, before the binary swap).
#
# vcapture_unit_migrate_cmds -> a POSIX shell snippet, run as root on a WRITABLE root. On a box with the
# old unit it: stops + disables camera-box.service, writes vcapture.service from it (the binary path, the
# journal identifier and the description renamed), moves every drop-in to vcapture.service.d/ (the same
# renames), renames `camera-box.service` in every other unit / drop-in that names it (After=, Wants=,
# Conflicts=), deletes the old unit, its wants links and drop-in dir, moves the old binary to
# /usr/local/bin/vcapture when no vcapture is there yet (so the unit always starts a whole build), deletes
# any old binary left, reloads systemd and enables vcapture.service. It never STARTS the program: the
# caller starts it after its own steps (deploy-fleet: after the verified ro close). A box already on the
# new names: nothing happens. rc != 0 = a step failed (the caller treats the box as failed).
# Seam: VCAPTURE_MIGRATE_ROOT = a root prefix for the files (the test's fake box); unset on a real box.
vcapture_unit_migrate_cmds() {
  cat <<'EOF'
_vm_r="${VCAPTURE_MIGRATE_ROOT:-}"
_vm_d="$_vm_r/etc/systemd/system"
_vm_b="$_vm_r/usr/local/bin"
_vm_ren() {
  sed -e 's#/usr/local/bin/camera-box\([^-.a-zA-Z0-9_]\)#/usr/local/bin/vcapture\1#g' \
      -e 's#/usr/local/bin/camera-box$#/usr/local/bin/vcapture#' \
      -e 's#camera-box\.service#vcapture.service#g' \
      -e 's#^SyslogIdentifier=camera-box$#SyslogIdentifier=vcapture#' \
      -e 's#^Description=Camera Box - USB Video Capture to NDI$#Description=vcapture - USB video capture to NDI and JPEG XS (vstack)#' "$1"
}
if [ -e "$_vm_d/camera-box.service" ] || [ -d "$_vm_d/camera-box.service.d" ]; then
  echo "vcapture-migrate: camera-box.service -> vcapture.service (issue 1599)"
  systemctl stop camera-box.service 2>/dev/null || true
  systemctl disable camera-box.service >/dev/null 2>&1 || true
  if [ -e "$_vm_d/camera-box.service" ]; then
    _vm_ren "$_vm_d/camera-box.service" > "$_vm_d/vcapture.service.tmp" || exit 1
    mv -f "$_vm_d/vcapture.service.tmp" "$_vm_d/vcapture.service" || exit 1
  fi
  if [ -d "$_vm_d/camera-box.service.d" ]; then
    mkdir -p "$_vm_d/vcapture.service.d" || exit 1
    for _vm_f in "$_vm_d"/camera-box.service.d/*; do
      [ -f "$_vm_f" ] || continue
      _vm_ren "$_vm_f" > "$_vm_d/vcapture.service.d/${_vm_f##*/}" || exit 1
    done
  fi
  find "$_vm_d" -type f \( -name '*.service' -o -name '*.conf' -o -name '*.timer' -o -name '*.path' \) \
    -exec grep -lF 'camera-box.service' {} + 2>/dev/null | while IFS= read -r _vm_u; do
      sed -i 's#camera-box\.service#vcapture.service#g' "$_vm_u" || exit 1
    done || exit 1
  rm -rf "$_vm_d/camera-box.service.d" || exit 1
  rm -f "$_vm_d/camera-box.service" "$_vm_d"/*.wants/camera-box.service || exit 1
  systemctl daemon-reload || exit 1
  systemctl enable vcapture.service >/dev/null 2>&1 || exit 1
fi
if [ -e "$_vm_b/camera-box" ]; then
  if [ ! -e "$_vm_b/vcapture" ]; then
    mv -f "$_vm_b/camera-box" "$_vm_b/vcapture" || exit 1
    echo "vcapture-migrate: /usr/local/bin/camera-box -> /usr/local/bin/vcapture (the same build until the swap)"
  else
    rm -f "$_vm_b/camera-box" || exit 1
    echo "vcapture-migrate: the old /usr/local/bin/camera-box removed"
  fi
fi
sync
EOF
}
