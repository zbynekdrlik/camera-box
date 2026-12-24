#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only; the caller owns the strict mode)
# scripts/lib/vswitcher-chosen.sh -- issue 1656: which release test a strih gets.
#
#   vswitcher_chosen STRIH USER PW          rc 0 = the strih starts vswitcher, not OBS (what strih-cutter chose)
#   vswitcher_e2e_take_over HERE STRIH USER PW
#       recording-e2e.sh calls it before it touches the rig. A run that executes its verdict on such a strih goes on
#       as vswitcher-e2e.sh, in this same process and under the lease that is held already; otherwise it returns.
#       A strih that does not answer returns too: the normal checks say so.

vswitcher_chosen() {
  [ "$(SSHPASS="$3" timeout 20 sshpass -e ssh -n -o StrictHostKeyChecking=no -o ConnectTimeout=8 "$2@$1" \
    'systemctl --user is-enabled vswitcher.target 2>/dev/null' 2>/dev/null)" = enabled ]
}

vswitcher_e2e_take_over() {
  local here="$1" probe="${USE_PREBUILT_PROBE_DIR:-${PROBE_BIN_DIR:-target/release}}"
  [ "${E2E_EXECUTE_VERDICT:-0}" = 1 ] || return 0
  vswitcher_chosen "$2" "$3" "$4" || return 0
  echo "=== issue 1656: vswitcher cuts on the strih: this release test goes on as vswitcher-e2e.sh ==="
  [ -n "${USE_PREBUILT_PROBE_DIR:-}" ] || capture_release_fetch "$here/.." probe "$probe" || exit 1
  export RUN_ID OUTDIR CAM_PW STRIH_USER STRIH_PW STREAM_USER STREAM_PW E2E_EXECUTE_VERDICT PROBE_BIN_DIR="$probe"
  export VSWITCHER_E2E_LEASE="${RIG_LEASE_RUN_ID:-${GITHUB_RUN_ID:-}}"
  exec bash "$here/vswitcher-e2e.sh"
}
