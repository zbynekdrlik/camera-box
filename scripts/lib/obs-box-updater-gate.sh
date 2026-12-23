#!/bin/bash
# airuleset:script-ok source-only lib -- the sourcing setup/verify script owns strict mode (set -euo pipefail)
# obs-box-updater-gate.sh (issue 1553, remoteos-mcp issue 174) -- the remoteos updater never starts on an OBS box
# whose OBS streams or records: an item of the shared OBS-box baseline, sourced by scripts/lib/obs-box-baseline.sh.
# Graded by the `updater-gate` row of scripts/lib/obs-box-baseline-verify.sh.
#
# The updater's timer fires daily and 10 min after a boot; an upgrade took 31 s, 16 s of CPU and 742 MB
# (23.12.2026). systemd runs ExecCondition= first: exit 1..254 skips that run without a failure and the next
# timer run asks again (systemd.service(5)). remoteos writes only its unit file, never its .service.d.

obs_box_updater_gate_check_path() { printf '%s' /usr/local/sbin/obs-box-not-live; }
obs_box_updater_gate_dropin_path() { printf '%s' /etc/systemd/system/remoteos-mcp-updater.service.d/90-obs-box-not-live.conf; }

# obs_box_updater_gate_check_text -> the check: rc 0 when OBS neither streams nor records, or does not run;
# rc 1 when it does, and whenever a running OBS cannot be asked (never a guess).
obs_box_updater_gate_check_text() {
    cat <<'PYEOF'
#!/usr/bin/env python3
"""obs-box-not-live (camera-box issue 1553): exit 0 = OBS neither streams nor records, 1 = it does, or cannot be asked."""
import json
import os
import subprocess
import sys


def say(rc, why):
    print("obs-box-not-live: " + why)
    sys.exit(rc)


if subprocess.run(["pgrep", "-x", "obs"], stdout=subprocess.DEVNULL).returncode == 1:
    say(0, "no OBS runs")
try:
    from websocket import create_connection

    ws = create_connection(os.environ.get("OBS_NOT_LIVE_URL", "ws://127.0.0.1:4455"), timeout=5)
    if "authentication" in json.loads(ws.recv())["d"]:
        say(1, "OBS asks for a password, its outputs are unknown")
    ws.send(json.dumps({"op": 1, "d": {"rpcVersion": 1, "eventSubscriptions": 0}}))
    if json.loads(ws.recv())["op"] != 2:
        say(1, "OBS refused the connection, its outputs are unknown")
    for what in ("Stream", "Record"):
        ws.send(json.dumps({"op": 6, "d": {"requestType": "Get%sStatus" % what, "requestId": what}}))
        if json.loads(ws.recv())["d"]["responseData"]["outputActive"] is not False:
            say(1, "OBS is live: %s output active" % what.lower())
    ws.close()
except Exception as e:
    say(1, "OBS runs and cannot be asked: %r" % e)
say(0, "OBS neither streams nor records")
PYEOF
}

obs_box_updater_gate_dropin_text() {
    cat <<EOF
# camera-box shared OBS-box baseline (issue 1553): no remoteos upgrade while OBS streams or records
[Service]
ExecCondition=$(obs_box_updater_gate_check_path)
EOF
}

# obs_box_updater_gate [CHECK DROPIN OWNER] -- the item: both files, then a daemon-reload. The updater itself is
# never started or stopped. The arguments are test seams. rc 1 + a reason on stderr; the caller names the step.
# shellcheck disable=SC2120  # the arguments are passed only by the tests (temp paths)
obs_box_updater_gate() {
    local check="${1:-$(obs_box_updater_gate_check_path)}" dropin="${2:-$(obs_box_updater_gate_dropin_path)}" owner="${3:-root:root}"
    mkdir -p "${check%/*}" "${dropin%/*}" 2>/dev/null \
        || { echo "obs-box-baseline: updater gate (issue 1553): could not create ${dropin%/*}" >&2; return 1; }
    obs_box_write_if_changed_rendered "$check" 0755 "$owner" "updater gate check (issue 1553)" obs_box_updater_gate_check_text || return 1
    obs_box_write_if_changed_rendered "$dropin" 0644 "$owner" "updater gate (issue 1553)" obs_box_updater_gate_dropin_text || return 1
    systemctl daemon-reload || { echo "obs-box-baseline: updater gate (issue 1553): systemctl daemon-reload failed" >&2; return 1; }
}
