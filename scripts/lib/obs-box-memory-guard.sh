#!/bin/bash
# airuleset:script-ok source-only lib -- the sourcing setup/verify script owns strict mode (set -euo pipefail)
# obs-box-memory-guard.sh (issues 1704, 1706) -- the picture keeps its memory: an item of the shared OBS-box
# baseline, sourced by scripts/lib/obs-box-baseline.sh, graded by the `memory-guard` row of its verify.
#
# On 27.12.2026 the remoteos agent of strih-snv took 20 GB for one copied file and the program missed 323
# pictures while the engine was in swap. Two drop-ins:
#   * the agent and every command a session runs through it get 2 GB and no swap (the agent holds 0.3 GB).
#     The unit is remoteos-mcp's; only the drop-in is ours. OOMPolicy=continue: a greedy command ends alone.
#   * the user's manager may lock memory without a bound, so vswitcher's units can (mlockall). The running
#     manager keeps its old limit until the next start of the box.

obs_box_memory_guard_agent_max() { printf '%s' 2147483648; }
obs_box_memory_guard_agent_path() { printf '%s' /etc/systemd/system/remoteos-mcp.service.d/90-obs-box-memory.conf; }
obs_box_memory_guard_user_path() { printf '%s' /etc/systemd/system/user@.service.d/vswitcher-memlock.conf; }

obs_box_memory_guard_agent_text() {
    cat <<EOF
# camera-box shared OBS-box baseline (issue 1704): a mistake over the gateway ends here, not in the picture
[Service]
MemoryMax=$(obs_box_memory_guard_agent_max)
MemorySwapMax=0
OOMPolicy=continue
EOF
}

obs_box_memory_guard_user_text() {
    cat <<'EOF'
# camera-box shared OBS-box baseline (issue 1706): vswitcher's user units may keep their memory in place
[Service]
LimitMEMLOCK=infinity
EOF
}

# obs_box_memory_guard [AGENT_DROPIN USER_DROPIN OWNER] -- the item: both files, then a daemon-reload, which
# puts the agent's bound in force without a restart. The arguments are test seams. rc 1 + a reason on stderr.
# shellcheck disable=SC2120  # the arguments are passed only by the tests (temp paths)
obs_box_memory_guard() {
    local agent="${1:-$(obs_box_memory_guard_agent_path)}" user="${2:-$(obs_box_memory_guard_user_path)}" owner="${3:-root:root}"
    mkdir -p "${agent%/*}" "${user%/*}" 2>/dev/null \
        || { echo "obs-box-baseline: memory guard (issue 1704): could not create ${agent%/*} and ${user%/*}" >&2; return 1; }
    obs_box_write_if_changed_rendered "$agent" 0644 "$owner" "memory bound of the remoteos agent (issue 1704)" obs_box_memory_guard_agent_text || return 1
    obs_box_write_if_changed_rendered "$user" 0644 "$owner" "memory lock of the user's units (issue 1706)" obs_box_memory_guard_user_text || return 1
    systemctl daemon-reload || { echo "obs-box-baseline: memory guard (issue 1704): systemctl daemon-reload failed" >&2; return 1; }
}
