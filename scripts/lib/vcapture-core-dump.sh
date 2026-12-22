# shellcheck shell=bash
# airuleset:script-ok source-only lib (no top-level set -euo pipefail: it is sourced into setup-device.sh
# and deploy-fleet.sh, which run under their own errexit).
#
# scripts/lib/vcapture-core-dump.sh -- issue 1638 (vstack issue 101): an abort of the capture program leaves a
# core dump vstack can read. PP cam7's vcapture died with SIGABRT on 18.12.2026 and left nothing: the unit set
# no LimitCORE (the soft core limit read 0), and the process ran in `/`, read-only under ProtectSystem=strict,
# while the box's core_pattern is `core` (the working directory).
#
# The drop-in vcapture.service.d/core-dump.conf:
#   LimitCORE=infinity             the soft limit too (systemd's default soft core limit is 0)
#   RuntimeDirectory=vcapture      systemd creates /run/vcapture (tmpfs, already in ReadWritePaths) before the
#                                  chdir; vcapture's frame tap socket (/run/vcapture/frames.sock) lives there too
#   RuntimeDirectoryPreserve=yes   the directory, and a core in it, survive the Restart=always restart that
#                                  follows an abort (the default removes it on every stop); a reboot clears it
#   WorkingDirectory=/run/vcapture the kernel writes `core` here
#
# vcapture_core_dropin_text -> the drop-in's text.
# vcapture_core_dropin_cmds -> a bash snippet (the box root shell), run as root on a WRITABLE root: it writes the drop-in when
#   it is missing or differs, then reloads systemd; a box that already has it is left alone (no reload), and so
#   is a root without vcapture.service (nothing to add a drop-in to: the issue-1599 migrate or setup-device's
#   STEP 7 writes the unit first). The
#   new limit and directory take effect at the next start of vcapture (deploy-fleet restarts it anyway).
#   rc != 0 = the write failed (the caller treats the box as failed).
# Seam: VCAPTURE_CORE_ROOT = a root prefix for the files (the test's fake box); unset on a real box.
# Tests: tests/python/test_vcapture_core_dump_1638.py.

vcapture_core_dropin_text() {
  printf '%s\n' \
    '# camera-box issue 1638 (vstack issue 101): an abort of vcapture leaves a core in /run/vcapture' \
    '[Service]' \
    'LimitCORE=infinity' \
    'RuntimeDirectory=vcapture' \
    'RuntimeDirectoryPreserve=yes' \
    'WorkingDirectory=/run/vcapture'
}

vcapture_core_dropin_cmds() {
  printf '_vc_d="${VCAPTURE_CORE_ROOT:-}/etc/systemd/system/vcapture.service.d"\n'
  printf '_vc_want=%q\n' "$(vcapture_core_dropin_text)"
  cat <<'EOF'
if [ -e "${_vc_d%.d}" ] && [ "$(cat "$_vc_d/core-dump.conf" 2>/dev/null)" != "$_vc_want" ]; then
  mkdir -p "$_vc_d" || exit 1
  printf '%s\n' "$_vc_want" > "$_vc_d/core-dump.conf.tmp" || exit 1
  mv -f "$_vc_d/core-dump.conf.tmp" "$_vc_d/core-dump.conf" || exit 1
  echo "vcapture-core: wrote vcapture.service.d/core-dump.conf (issue 1638)"
  systemctl daemon-reload || exit 1
fi
EOF
}
