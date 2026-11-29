#!/usr/bin/env bash
# strih-recordings-status.sh -- issue 1565: the recordings status of ONE strih box, read from dev1.
# Read-only; details below.
set -euo pipefail
#
# Usage:  LINUX_BOX_PW=... scripts/strih-recordings-status.sh --box strih-snv|strih-pp
#
# It runs the box's INSTALLED script with --report: one directory listing and one free-space read. It
# takes no lease or lock and doesn't ask OBS, so it's safe on a box that is ready for a service. It is a
# person's command before an event. No timer, no service, and nothing on dev1 is written.
#
# Exit: 0 = the box answered completely, as the right box, and its last line is STATUS OK
#       1 = it answered STATUS PROBLEM (overdue deletes, too little space, or a plan that refuses)
#       3 = STATUS UNKNOWN: unreachable, the wrong box, not installed, unreadable, or cut off. Never "OK".
#       2 = usage
#
# The box and its address come from the fleet list (scripts/lib/obs-fleet.sh). The password is
# LINUX_BOX_PW from the environment only, passed on with `sshpass -e`, never in argv. The user is
# LINUX_BOX_USER (default newlevel), the recordings' owner: the script refuses to run as root.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-fleet.sh
. "${HERE}/lib/obs-fleet.sh"

REMOTE_SCRIPT=/usr/local/lib/camera-box/recordings-keep/strih-recordings-keep.sh
TIMEOUT_S=40
KILL_S=5

usage() { echo "usage: LINUX_BOX_PW=... strih-recordings-status.sh --box strih-snv|strih-pp   ($1)" >&2; exit 2; }

if [ "$#" -ne 2 ] || [ "$1" != --box ]; then usage "exactly one --box"; fi
BOX="$2"
case "$BOX" in strih-snv | strih-pp) ;; *) usage "'${BOX}' is not a strih box" ;; esac
[ -n "${LINUX_BOX_PW:-}" ] || usage "LINUX_BOX_PW is not set"
HOST="$(obs_fleet_host "$BOX")" || usage "'${BOX}' is not in the fleet list"
[ -n "$HOST" ] || usage "'${BOX}' has no address in the fleet list"
command -v sshpass >/dev/null || usage "sshpass is not installed"

rc=0
out="$(SSHPASS="$LINUX_BOX_PW" sshpass -e timeout -k "$KILL_S" "$TIMEOUT_S" ssh -o StrictHostKeyChecking=no \
  -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 "${LINUX_BOX_USER:-newlevel}@${HOST}" \
  "hostname -s && exec ${REMOTE_SCRIPT} --report" </dev/null)" || rc=$?

# The first line is the box's own name, the last one its status, and the exit code must agree with it.
name="${out%%$'\n'*}"
last="${out##*$'\n'}"
if [ "$name" = "$BOX" ]; then
  case "${rc}:${last}" in
    "0:STATUS OK") printf '%s\n' "$out"; exit 0 ;;
    "1:STATUS PROBLEM: "?*) printf '%s\n' "$out"; exit 1 ;;
  esac
fi
# Nothing the box printed is repeated here: a half answer could end in an OK.
if [ -z "$out" ]; then why="no answer"
elif [ "$name" != "$BOX" ]; then why="the machine at ${HOST} did not say that it is ${BOX}"
else why="its answer is incomplete or unreadable, or the rule isn't installed"; fi
echo "STATUS UNKNOWN: ${BOX} (${HOST}): ${why} (exit ${rc})"
exit 3
