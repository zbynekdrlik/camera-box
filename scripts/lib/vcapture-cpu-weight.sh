# shellcheck shell=bash
# airuleset:script-ok source-only lib (no top-level set -euo pipefail: it is sourced into setup-device.sh,
# deploy-fleet.sh and verify-device.sh, which run under their own errexit).
#
# scripts/lib/vcapture-cpu-weight.sh -- issue 1629 (vstack issue 97): the capture program goes first on the
# camera's CPU. Every service had cpu.weight 100 and every login (user.slice) as much as the whole
# system.slice, so an ssh login or a small job took the CPU from the JPEG XS encoder and slices left late
# (vcapture's nice counts only inside its own cgroup).
#
# Two drop-ins, the weights measured on the cameras on 19.12.2026 (lost slices in login / self-check windows
# 27 -> 0): system.slice 1000 (against user.slice 100) and vcapture.service 10000 (against its siblings' 100).
# A weight moves no thread to another core and changes no priority.
#
# vcapture_weight_dropin_cmds -> a bash snippet (the box root shell), run as root on a WRITABLE root: it writes
#   the drop-ins that are missing or differ, then reloads systemd once (the reload applies the weights to the
#   running units). A box that has both is left alone, and so is a root without vcapture.service. rc != 0 = the
#   write failed (the caller treats the box as failed).
# vcapture_weight_gather_snippet -> a read-only box snippet: `system=<w>`, `user=<w>`, `vcapture=<w>` read from
#   the live cgroups, then `files=yes|no` (both drop-ins on disk).
# vcapture_weight_verdict <block> -> `ok <text>` or `fail <text>`. Pure.
# Seam: VCAPTURE_WEIGHT_ROOT = a root prefix for the files (the test's fake box); unset on a real box.
# Tests: tests/python/test_vcapture_cpu_weight_1629.py.

VCAPTURE_WEIGHT_SLICE=1000
VCAPTURE_WEIGHT_SERVICE=10000

vcapture_weight_dropin_cmds() {
  printf '_vw_d="${VCAPTURE_WEIGHT_ROOT:-}/etc/systemd/system"; _vw_new=0\n'
  cat <<'EOF'
_vw_put() {
  [ "$(cat "$_vw_d/$1.d/cpu-weight.conf" 2>/dev/null)" != "$2" ] || return 0
  mkdir -p "$_vw_d/$1.d" && printf '%s\n' "$2" > "$_vw_d/$1.d/cpu-weight.conf.tmp" \
    && mv -f "$_vw_d/$1.d/cpu-weight.conf.tmp" "$_vw_d/$1.d/cpu-weight.conf" || return 1
  echo "vcapture-weight: wrote $1.d/cpu-weight.conf (issue 1629)"; _vw_new=1
}
if [ -e "$_vw_d/vcapture.service" ]; then
EOF
  printf '  _vw_put system.slice %q || exit 1\n' "[Slice]"$'\n'"CPUWeight=$VCAPTURE_WEIGHT_SLICE"
  printf '  _vw_put vcapture.service %q || exit 1\n' "[Service]"$'\n'"CPUWeight=$VCAPTURE_WEIGHT_SERVICE"
  cat <<'EOF'
  if [ "$_vw_new" = 1 ]; then systemctl daemon-reload || exit 1; fi
fi
EOF
}

vcapture_weight_gather_snippet() {
  cat <<'EOF'
_vw_r="${VCAPTURE_WEIGHT_ROOT:-}"; _vw_c="$_vw_r/sys/fs/cgroup"; _vw_d="$_vw_r/etc/systemd/system"
echo "system=$(cat "$_vw_c/system.slice/cpu.weight" 2>/dev/null)"
echo "user=$(cat "$_vw_c/user.slice/cpu.weight" 2>/dev/null)"
echo "vcapture=$(cat "$_vw_c/system.slice/vcapture.service/cpu.weight" 2>/dev/null)"
if [ -s "$_vw_d/system.slice.d/cpu-weight.conf" ] && [ -s "$_vw_d/vcapture.service.d/cpu-weight.conf" ]; then
  echo files=yes; else echo files=no; fi
EOF
}

vcapture_weight_verdict() {
  local block="$1" system user vcapture files text
  system="$(sed -n 's/^system=//p' <<<"$block")"
  user="$(sed -n 's/^user=//p' <<<"$block")"
  vcapture="$(sed -n 's/^vcapture=//p' <<<"$block")"
  files="$(sed -n 's/^files=//p' <<<"$block")"
  text="system.slice ${system:-unread}, user.slice ${user:-unread}, vcapture.service ${vcapture:-unread}, drop-ins on disk: ${files:-unread}"
  if [ "$system" = "$VCAPTURE_WEIGHT_SLICE" ] && [ "$user" = 100 ] \
    && [ "$vcapture" = "$VCAPTURE_WEIGHT_SERVICE" ] && [ "$files" = yes ]; then
    printf 'ok %s' "$text"
  else
    printf 'fail %s' "$text"
  fi
}
