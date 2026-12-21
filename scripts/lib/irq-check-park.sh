#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only) -- sourcing runs in the CALLER's shell
# (rig-mode.sh / recording-e2e.sh, `set -euo pipefail`), so strict mode here would leak into it.
#
# scripts/lib/irq-check-park.sh -- issue 1629: no NIC IRQ moves on an OBS box while its output counts.
#
# strih-nic-irq-rebalance-check.timer (every 5 min, issue 1425) re-places the rig NIC's IRQs when the map is
# skewed. On 19.12.2026 it moved two under 168780 pkt/s and Dante lost packets for 0.7 s. So the EVENT switch
# and the E2E's recording window run the check ONCE and park its timer; the TEST switch and the E2E's cleanup
# start it again and read it back (what camera-box stops, camera-box starts: issue 1627).
#
#   irq_check_park HOST...   -> per box: run the check once, stop the timer, read `inactive`
#   irq_check_rearm HOST...  -> per box: start the timer, read `active`
# One line per box; rc 1 when any box did not read back. Every ssh is bounded (IRQ_CHECK_TIMEOUT, 40 s).
# The timer stays ENABLED: a box rebooted in EVENT mode checks again until the next switch parks it.
# The PP boxes have no mode switch here: `. scripts/lib/irq-check-park.sh; irq_check_park 10.76.8.202 10.76.8.204`.
# Env: IRQ_CHECK_USER / IRQ_CHECK_PW (the rig's shared login by default). Tests: test_irq_check_park_1629.py.

_IRQ_CHECK_UNIT=strih-nic-irq-rebalance-check

# _irq_check_remote WANT COMMANDS HOST -> run COMMANDS as root on HOST, then the timer must read WANT.
_irq_check_remote() {
  local want="$1" cmds="$2" host="$3" pw="${IRQ_CHECK_PW:-newlevel}" out
  out="$(printf '%s\n' "$pw" | SSHPASS="$pw" timeout "${IRQ_CHECK_TIMEOUT:-40}" sshpass -e \
    ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 \
    "${IRQ_CHECK_USER:-newlevel}@$host" \
    "sudo -S -p '' bash -c '$cmds; systemctl is-active $_IRQ_CHECK_UNIT.timer'" 2>&1)" || true
  out="$(tail -n 1 <<<"$out")"
  if [ "$out" = "$want" ]; then
    echo "[irq-check] $host: $_IRQ_CHECK_UNIT.timer $out"
    return 0
  fi
  echo "WARNING issue 1629: $host: $_IRQ_CHECK_UNIT.timer reads '${out:-nothing}', want '$want'" >&2
  return 1
}

irq_check_park() {
  local host rc=0
  for host in "$@"; do
    _irq_check_remote inactive "systemctl start $_IRQ_CHECK_UNIT.service; systemctl stop $_IRQ_CHECK_UNIT.timer" "$host" || rc=1
  done
  return "$rc"
}

irq_check_rearm() {
  local host rc=0
  for host in "$@"; do
    _irq_check_remote active "systemctl start $_IRQ_CHECK_UNIT.timer" "$host" || rc=1
  done
  return "$rc"
}
