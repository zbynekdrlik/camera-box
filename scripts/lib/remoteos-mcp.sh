#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements) -- the
# scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak
# into it. Each caller (setup-strih.sh / verify-strih.sh) owns its own strict mode; every function
# here returns a status instead of exiting.
#
# scripts/lib/remoteos-mcp.sh -- reads the RemoteOS MCP control-channel agent (remoteos-mcp.service on
# :8092). The agent is the separate zbynekdrlik/remoteos-mcp project's: it installs, keys and upgrades it
# on every box itself (the OBS boxes since issue 1479, owner 14.12.2026; the camera and media boxes since
# 22.12.2026, issue 1599; zbynekdrlik/remoteos-mcp#174). camera-box never installs it.
#
#   remoteos_mcp_owned_verdict ACTIVE HEALTH_JSON UNAUTH_CODE -> `ok <version>, ...` | `FAIL: ...`

remoteos_mcp_port() { printf '8092'; }

# remoteos_mcp_unauth_code -> the HTTP status an UNAUTHENTICATED POST /mcp gets on the local agent
# (401 = authentication is on; `000` = no answer). An empty REMOTEOS_AUTH_KEY would turn remoteos's
# authentication OFF on a 0.0.0.0 full-shell agent, so verify item 8 probes it.
remoteos_mcp_unauth_code() {
    curl -s -o /dev/null -w '%{http_code}' --max-time 5 -X POST "http://127.0.0.1:$(remoteos_mcp_port)/mcp" 2>/dev/null || true
}

# remoteos_mcp_health_body -> the body of the local agent's GET /health (`{"status":"ok","version":...}`),
# or nothing when it gives no 2xx answer within 5 s (curl -f: an HTTP error is no body). Always rc 0.
# issue 1479: the read half setup-strih step 10 + verify-strih item 8 keep on a box whose agent
# remoteos-mcp owns (remoteos_mcp_owned_verdict).
remoteos_mcp_health_body() {
    curl -fs --max-time 5 "http://127.0.0.1:$(remoteos_mcp_port)/health" 2>/dev/null || true
}

# _remoteos_mcp_auth_fail UNAUTH_CODE -> nothing (rc 0) when the unauthenticated /mcp probe was refused
# (401), else the `FAIL: ...` line (rc 1): no answer (`000` / empty) = unverified, any other code = OFF.
_remoteos_mcp_auth_fail() {
    case "${1-}" in
        401) return 0 ;;
        ''|000) echo "FAIL: authentication unverified (no answer to the unauthenticated /mcp probe)" ;;
        *) echo "FAIL: authentication is OFF (an unauthenticated /mcp request answered ${1})" ;;
    esac
    return 1
}

# _remoteos_mcp_health_fields HEALTH_JSON -> ONE line: `ok <version>` (a JSON object whose "status" is
# "ok"), `status <status>` (any other status, or none), or `unreadable` (not a JSON object). Both values
# come off the network, so anything outside [A-Za-z0-9._+-]{1,64} prints as `version-unknown` / `?` --
# never an escape sequence or a second line in the operator's terminal. Always rc 0.
_remoteos_mcp_health_fields() {
    printf '%s' "${1-}" | LC_ALL=C python3 -I -c '
import json, re, sys
def safe(v, unknown):
    return v if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._+-]{1,64}", v, re.ASCII) else unknown
try:
    d = json.loads(sys.stdin.buffer.read())
except Exception:
    d = None
if not isinstance(d, dict):
    print("unreadable")
elif d.get("status") != "ok":
    print("status " + safe(d.get("status"), "?"))
else:
    print("ok " + safe(d.get("version"), "version-unknown"))
' 2>/dev/null || echo unreadable
}

# remoteos_mcp_owned_verdict ACTIVE HEALTH_JSON UNAUTH_CODE -> `ok <version>, active, unauthenticated
# /mcp refused` (rc 0) or `FAIL: <reason>` (rc 1), the first broken fact named. The agent is
# remoteos-mcp's, so camera-box grades only what the agent shows from outside: the service active, its /health answering
# "status":"ok" (with the version it runs) and authentication on. Never the unit / venv / key files:
# they are remoteos-mcp's layout.
# ACTIVE = `systemctl is-active` (first line); HEALTH_JSON = remoteos_mcp_health_body;
# UNAUTH_CODE = remoteos_mcp_unauth_code (401 = authentication on). Pure.
remoteos_mcp_owned_verdict() {
    local act="${1-}" health="${2-}" unauth="${3-}" fields
    act="${act%%$'\n'*}"
    if [ "$act" != active ]; then echo "FAIL: remoteos-mcp.service is '${act:-unknown}', not active"; return 1; fi
    if [ -z "$health" ]; then
        echo "FAIL: /health unreadable (no 2xx answer on :$(remoteos_mcp_port))"; return 1
    fi
    fields="$(_remoteos_mcp_health_fields "$health")"
    case "$fields" in
        "ok "*) ;;
        "status "*) echo "FAIL: /health status is '${fields#status }', not ok"; return 1 ;;
        *) echo "FAIL: /health unreadable (not a JSON object)"; return 1 ;;
    esac
    _remoteos_mcp_auth_fail "$unauth" || return 1
    echo "ok ${fields#ok }, active, unauthenticated /mcp refused"
    return 0
}
