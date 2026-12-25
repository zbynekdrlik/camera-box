#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only; the caller, rig-mode.sh, owns the strict mode)
# scripts/lib/rig-mode-vswitcher.sh -- issue 1676: TEST and EVENT on a strih where vswitcher cuts, OBS switched off.
#
#   strih_cutter_resolve HOST   asks the strih once who cuts and sets STRIH_CUTTER (vswitcher | obs). A strih that
#                               does not answer is taken for an OBS one, whose steps then fail by name.
#   strih_vswitcher             rc 0 = vswitcher cuts
#   vswitcher_facts ACTION HOST [ARG...]   scripts/vswitcher_rig_facts.py

STRIH_CUTTER="${STRIH_CUTTER:-obs}"

strih_cutter_resolve() {
  local doc
  STRIH_CUTTER=obs
  doc="$(curl -fsS --max-time 5 "http://${1}:${STRIH_VSWITCHER_PORT:-8780}/api/status" 2>/dev/null || true)"
  if [[ "$doc" =~ \"app\":\ ?\"vswitcher\" && "$doc" =~ \"state\":\ ?\"on\" ]]; then STRIH_CUTTER=vswitcher; fi
  echo "[strih ${1}] ${STRIH_CUTTER} cuts (issue 1676)"
}

strih_vswitcher() { [ "${STRIH_CUTTER:-obs}" = vswitcher ]; }

vswitcher_facts() {
  local action="$1" host="$2" here
  shift 2
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || return 1
  python3 "$here/vswitcher_rig_facts.py" "$action" --host "$host" --port "${STRIH_VSWITCHER_PORT:-8780}" "$@"
}
