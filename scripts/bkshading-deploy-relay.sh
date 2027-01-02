#!/usr/bin/env bash
# scripts/bkshading-deploy-relay.sh — deploy the pinned bkshading RELAY release to a cambox (808 M3).
# Full header below `set -euo pipefail` (kept early for pre-write-script-check.sh).
set -euo pipefail

# ---------------------------------------------------------------------------------------------
# WHY: scripts/bkshading-provision-relay.sh installs the systemd unit + gphoto2 + env (enable-only)
# and leaves the relay binary to this script. It takes the relay of the pinned shading release
# (issue 1487, scripts/shading-release.pin, scripts/lib/shading-release.sh: the exact tag, sha256 proved
# against the pin and the release's .sha256, no fallback) and places it on a cambox at
# /usr/local/bin/bkshading-relay.
#
# It copies the verified binary into the box's memory (/dev/shm) and runs ONE program there, in one ssh call:
# bkshading_relay_live_program of scripts/lib/bkshading-deploy-runtime.sh, the same one a camera runs when it
# installs its pin itself (issue 1791). An ACTIVE relay is stopped for the swap and started again after the
# verified read-only close; a stopped one stays stopped (issue 1311) and a disabled one disabled. A read-write
# root (an SBC before its first read-only reboot) is never remounted for it; the link file of a REST cambox closes the root it was given. A lost ssh does not stop the program.
# USB / USB-Ethernet transports only —
# no wireless-pairing transport (owner hard rule). Per approval-scope.md the binary deploy + the ro-root remount it
# performs are the standing-approved WORK — this script does NOT ask permission and does NOT gate on
# "is it off-air"; the operator who runs it guards live timing. It does NOT reboot the host.
#
# Usage:  scripts/bkshading-deploy-relay.sh --host <ip> [--box <name>] [--arch amd64|arm64]
#                                           [--binary <path>] [--dry-run] [--force-live]
#   --host <ip>       (required) the cambox/SBC to deploy the relay to (e.g. 10.77.9.63).
#   --box <name>      issue 1452: the box's name (camN, or the SBC's hostname) -- picks ITS pin from
#                     scripts/shading-release-boxes.txt (the REST relay v0.2.x only where its camera
#                     serves REST); none = the fleet default pin. Before anything changes, the box's own
#                     hostname is read: a box whose name maps to ANOTHER pin is refused (a forgotten
#                     --box), never deployed the wrong release.
#   --arch <a>        target arch of the release asset: `amd64` (default; cambox) or `arm64`
#                     (SBC/handheld zero-class arm64 SBC, issue 808 SBC milestone).
#                     The remount cycle follows the target's own root mode, never a flag.
#   --binary <path>   an already-fetched relay binary (deploy-fleet.sh fetches once for the whole
#                     fleet). Its sha256 must equal the pin: any other bytes are refused.
#   --dry-run         print the plan and touch no box (no ssh/scp; without --binary it still
#                     fetches the release asset, to show its sha256).
#   (exit 6)          the rig lease is held by a live E2E (issue 1371): no deploy, no bypass. A lease
#                     held by THIS run itself (RIG_LEASE_REPO/RIG_LEASE_RUN_ID, else GITHUB_REPOSITORY/
#                     GITHUB_RUN_ID; issue 1452, the post-merge deploy job) is ours and goes through.
#                     BKSHADING_DEPLOY_LEASE_RESOURCE=<atom> (deploy-fleet --venue sets <venue>-cams):
#                     a holder whose declared issue-1450 `resources` do not name it goes through too.
#   --force-live      BYPASS the rig-busy guard and deploy even while a broadcast is live. Supervisor
#                     override ONLY, logged loudly — a relay deploy/restart during live production can
#                     fork-wedge the cambox (gphoto2 PTP on the shared xHCI bus, 2026-09-13 #1229).
#   -h | --help       show this header.
# SBC/handheld example: scripts/bkshading-deploy-relay.sh --host <sbc> --arch arm64
#
# Env: SSH_PASS (default newlevel), STRIH_HOST/STREAM_HOST (rig-busy OBS-WS hosts, default
#      the strih-snv / stream-snv fleet facts), OBS_PASSWORD (default ""). Overridable for Tier-0 tests (inject fakes):
#      BKSHADING_DEPLOY_SSH, BKSHADING_DEPLOY_SCP, BKSHADING_DEPLOY_SSHPASS_PREFIX,
#      BKSHADING_DEPLOY_OBS_PHASE2_DIR (dir holding obs_phase2.py for the rig-busy guard).
#
# Exit codes: 0 = relay deployed + byte-verified AND the root back in its previous mode (read-only
# when it was) AND the relay back in its previous state; 1 = a step failed / the root mode or relay
# state could not be read / sha256 mismatch / the ro remount failed (holder named) / the restore
# failed; 2 = bad args. A box never provisioned for the relay: run
# scripts/bkshading-provision-relay.sh --install on a cambox (setup-device.sh does it on a fresh
# install), shading's scripts/bkshading-provision-sbc.sh --install (shading repo) on a handheld SBC.
# ---------------------------------------------------------------------------------------------

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/bkshading-deploy-runtime.sh
. "$HERE/lib/bkshading-deploy-runtime.sh" # the program of the swap, with the relay's path and the link file
# shellcheck source=scripts/lib/shading-release.sh
. "$HERE/lib/shading-release.sh" # the pinned shading release (issue 1487)
# shellcheck source=scripts/lib/stray-session-check.sh
. "$HERE/lib/stray-session-check.sh" # stray_session_check_assert() — the ONE shared rig-busy guard
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh" # obs_fleet_host: the --box venue's strih/stream for the guard (issue 1506)
# shellcheck source=scripts/lib/remote-logging.sh
. "$HERE/lib/remote-logging.sh" # remote_log_camera_venue: the venue of --box (issue 1506)
# shellcheck source=scripts/lib/rig-lease.sh
. "$HERE/lib/rig-lease.sh"  # issue 1371: the rig lease an E2E holds while it owns the camboxes
# shellcheck source=scripts/lib/ro-window.sh
. "$HERE/lib/ro-window.sh" # ro_window_close_cmds / ro_window_holders — the ONE verified ro close (issue 1407)

RELAY_DEST="$(bkshading_relay_bin_path)"     # /usr/local/bin/bkshading-relay (one source of truth)
RELAY_STAGE="/dev/shm/bkshading-relay.deploy.$$"   # on the box, in memory: a copy that breaks leaves nothing on its disk
# Rig-busy guard inputs (mirror scripts/rig-busy-gate.sh's own defaults). The guard reuses the
# shared obs_phase2.py rig-busy-check; RIG_BUSY_HERE names the dir holding obs_phase2.py (this
# script's own scripts/ dir), overridable so a Tier-0 test can point it at a fake.
# issue 1506: unset = the guard reads the strih/stream of the --box camera's own venue (resolved at the
# preflight); with no --box (an SBC/handheld relay) the home venue's pair. A caller-set pair wins.
STRIH_HOST="${STRIH_HOST:-}"
STREAM_HOST="${STREAM_HOST:-}"
OBS_PASSWORD="${OBS_PASSWORD:-}"
RIG_BUSY_HERE="${BKSHADING_DEPLOY_OBS_PHASE2_DIR:-$HERE}"
SSH_PASS="${SSH_PASS:-newlevel}"
ARCH="amd64"   # default: cambox; --arch arm64 = SBC/handheld relay

# Overridable command surfaces (real defaults; the test injects fakes + an empty sshpass prefix).
SSH_BIN="${BKSHADING_DEPLOY_SSH:-ssh}"
SCP_BIN="${BKSHADING_DEPLOY_SCP:-scp}"
# sshpass prefix as an ARRAY (not a word-split string), so a password with whitespace is safe
# (deploy-fleet.sh quotes `-p "$SSH_PASS"`; a word-split string here would not). The env var, when
# SET (even empty — a test), replaces the prefix verbatim: empty -> the fakes run bare (no sshpass);
# unset -> wrap ssh/scp with the fleet password.
if [ -n "${BKSHADING_DEPLOY_SSHPASS_PREFIX+set}" ]; then
  read -r -a SSHPASS_PREFIX <<<"$BKSHADING_DEPLOY_SSHPASS_PREFIX"
else
  SSHPASS_PREFIX=(sshpass -p "$SSH_PASS")
fi

HOST=""
BOX=""
BINARY=""
DRY_RUN=0
FORCE_LIVE=0   # --force-live: bypass the rig-busy guard (supervisor-only, logged loudly)

# require_val: a flag needs a following value; without one, fail with the bad-args exit 2 + a
# message (NOT a bare `shift 2` that aborts under set -e with exit 1 and no diagnostic).
require_val() { [ "$1" -ge 2 ] || { echo "ERROR: $2 requires a value (see --help)" >&2; exit 2; }; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --host) require_val "$#" --host; HOST="$2"; shift 2 ;;
    --box) require_val "$#" --box; BOX="$2"; shift 2 ;;
    --arch) require_val "$#" --arch; ARCH="$2"; shift 2 ;;
    --binary) require_val "$#" --binary; BINARY="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --force-live) FORCE_LIVE=1; shift ;;
    -h | --help)
      grep -E '^# ' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "unknown argument: $1 (see --help)" >&2; exit 2 ;;
  esac
done

if [ -z "$HOST" ]; then
  echo "ERROR: --host <ip> is required. Usage: bkshading-deploy-relay.sh --host <ip> [--arch amd64|arm64] [--binary <path>] [--dry-run]" >&2
  exit 2
fi

# Validate the arch and name its release asset.
case "$ARCH" in
  amd64 | arm64) ;;
  *) echo "ERROR: --arch must be amd64 or arm64 (got: $ARCH)" >&2; exit 2 ;;
esac
ASSET="$(shading_relay_asset_for_arch "$ARCH")"
# issue 1452: the pin of THIS box (scripts/shading-release-boxes.txt). Every lib call below reads it
# through SHADING_RELEASE_PIN_FILE, so the fetch and the two sha256 proofs are the same code for any pin.
PIN_SEAM="${SHADING_RELEASE_PIN_FILE:-}"
PIN_FILE="$(shading_pin_file_for_box "$HERE/.." "$BOX")" || exit 2
SHADING_RELEASE_PIN_FILE="$PIN_FILE"
export SHADING_RELEASE_PIN_FILE

# The provisioning a box needs before its relay runs: the cambox relay canon, or the SBC one.
if [ "$ARCH" = "arm64" ]; then
  PROVISION_HINT="on the SBC run shading's scripts/bkshading-provision-sbc.sh --install (if not yet) + reboot"
else
  PROVISION_HINT="on the box run scripts/bkshading-provision-relay.sh --install --rig-mode <test|event> (if not yet) + reboot"
fi

ssh_box() { "${SSHPASS_PREFIX[@]}" "$SSH_BIN" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 "root@$1" "$2"; }
scp_box() { "${SSHPASS_PREFIX[@]}" "$SCP_BIN" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 "$2" "root@$1:$3"; }

# --- resolve the relay binary: the pinned release, or a --binary carrying exactly its bytes ---
if [ -z "$BINARY" ]; then
  BINARY="$(shading_release_relay "$HERE/.." "$ARCH")" || { echo "ERROR: no verified relay of the pinned shading release (above)" >&2; exit 1; }
fi
[ -f "$BINARY" ] || { echo "ERROR: relay binary not found: $BINARY" >&2; exit 1; }
shading_release_file_ok "$HERE/.." "$ASSET" "$BINARY" || exit 1
chmod +x "$BINARY" 2>/dev/null || true

LOCAL_SHA="$(sha256sum "$BINARY" | awk '{print $1}')"

# --- dry-run: print the plan, touch nothing ---
if [ "$DRY_RUN" -eq 1 ]; then
  STEPS="rig-busy guard  ->  scp (staged $RELAY_STAGE)  ->  one program on the box: read the relay state + the root mode (findmnt -no OPTIONS /)  ->  sha256 of the copy  ->  stop the relay if active  ->  [read-only root] mount -o remount,rw /  ->  copy beside + atomic mv  ->  sha256 byte-verify  ->  [read-only root] mount -o remount,ro / + the root mode READ (a root left writable FAILS LOUD naming the writers, nothing started)  ->  start the relay again if it was active"
  cat <<PLAN
DRY-RUN — bkshading relay deploy plan:
  host           : $HOST
  arch           : $ARCH (asset $ASSET, shading $(shading_pin_tag "$HERE/.."))
  pin            : ${PIN_FILE##*/} (box '${BOX:-<none: the fleet default>}'; the box's own hostname is checked against it before the swap)
  source binary  : $BINARY (sha256 $LOCAL_SHA)
  deploy target  : root@$HOST:$RELAY_DEST
  steps          : $STEPS
  root mode      : read on the box; a read-only root gets the remount cycle, a read-write root none, an unreadable one refuses before the box is touched
  relay state    : an ACTIVE relay is stopped for the swap and started again after; a stopped relay stays stopped (never started)
  next step      : $PROVISION_HINT
PLAN
  exit 0
fi

# --- rig-lease PREFLIGHT (issue 1371, 14.10.2026): NEVER touch a cambox while an E2E holds the rig
# lease. A live holder (holder.json present, heartbeat fresh, its run not known finished) owns the
# camboxes: it pauses the relay, records, restores. A deploy in that window remounts the root and
# swaps the binary under the run (it happened on cam5 during run 38579117744). --force-live is a
# BROADCAST override only and does NOT bypass this; wait for the release. RIG_LEASE_DIR is the
# shared lib's seam (tests point it at a scratch dir).
# issue 1452: a lease held by THIS run itself (the post-merge deploy job takes it through
# rig-busy-gate.sh before deploy-fleet.sh, which calls this script per box) is ours, not a foreign
# holder: the identity is rig-busy-gate.sh's own (RIG_LEASE_REPO/RIG_LEASE_RUN_ID, else the Actions
# GITHUB_REPOSITORY/GITHUB_RUN_ID); an operator shell has neither and is refused as before.
OWN_LEASE_RUN="${RIG_LEASE_RUN_ID:-${GITHUB_RUN_ID:-}}"
# issue 1538: a --box camera without an explicit resource declares its own venue's cameras
# (`<venue>-cams`, the issue-1450 atom), so a lease held only for another box never blocks it. A camera
# with no venue keeps the whole-rig refusal; a holder without `resources` still holds every box.
if [ -z "${BKSHADING_DEPLOY_LEASE_RESOURCE:-}" ] && [ -n "$BOX" ]; then
  _lease_venue="$(remote_log_camera_venue "$BOX" 2>/dev/null)" && [ -n "$_lease_venue" ] \
    && BKSHADING_DEPLOY_LEASE_RESOURCE="${_lease_venue}-cams"
fi
# issue 1599: several holders may share the rig, so the question is "does another live run hold this box",
# never who the top holder.json names. A lease that cannot be read refuses too.
_lease_rc=0
_lease_holder="$(rig_lease_atom_holder "${BKSHADING_DEPLOY_LEASE_RESOURCE:-all}" "$OWN_LEASE_RUN")" || _lease_rc=$?
case "$_lease_rc" in
  0)
    echo "ERROR: the rig lease is held by $_lease_holder -- an E2E owns the camboxes; no relay deploy to $HOST until it releases (re-run then). --force-live does not bypass the lease." >&2
    exit 6 ;;
  1) echo "no other run holds ${BKSHADING_DEPLOY_LEASE_RESOURCE:-the rig} -- proceeding with the relay deploy to $HOST" ;;
  *)
    echo "ERROR: the rig lease cannot be read ($_lease_holder) -- no relay deploy to $HOST." >&2
    exit 6 ;;
esac

# --- rig-busy PREFLIGHT (2026-09-13 escalation): NEVER deploy a cambox relay while a broadcast may
# be LIVE. A relay deploy DURING live production fork-wedged cam1 (gphoto2 PTP contention with the
# grabber on the single shared xHCI controller cascades into D-state gphoto2 + fork-exhaustion).
# Reuse the SAME shared rig-busy guard recording-e2e.sh uses (obs_phase2.py rig-busy-check via
# stray_session_check_assert) — refuse on a busy rig unless --force-live (supervisor-only, logged
# loudly); the guard fail-OPENs (WARN + proceed) only when NO box is readable, never on a transient.
if [ "$FORCE_LIVE" = 1 ]; then
  echo "WARNING: --force-live — BYPASSING the rig-busy guard for the bkshading relay deploy to $HOST." >&2
  echo "         A relay deploy/restart during a LIVE broadcast can fork-wedge the cambox (2026-09-13 escalation); supervisor override only." >&2
else
  if [ -z "$STRIH_HOST" ] || [ -z "$STREAM_HOST" ]; then
    if [ -n "$BOX" ]; then
      _guard_hosts="$(stray_session_hosts_for_camera "$BOX")" || {
        echo "ERROR: [preflight] the strih/stream of ${BOX}'s venue cannot be resolved -- refusing the relay deploy to $HOST (issue 1506)" >&2
        exit 1
      }
    else
      # issue 1584: each box its own required lookup -- one assignment of two substitutions took the LAST
      # one's status, so a fleet list without the strih row let the guard read the stream box alone
      _guard_strih="$(obs_fleet_host_required strih-snv bkshading-deploy-relay.sh STRIH_HOST)" || exit 1
      _guard_stream="$(obs_fleet_host_required stream-snv bkshading-deploy-relay.sh STREAM_HOST)" || exit 1
      _guard_hosts="$_guard_strih $_guard_stream"
    fi
    STRIH_HOST="${_guard_hosts%% *}" STREAM_HOST="${_guard_hosts##* }"
  fi
  stray_session_check_assert "$RIG_BUSY_HERE" "$STRIH_HOST" "$STREAM_HOST" "the bkshading relay deploy to $HOST"
fi

# --- real deploy: the copy, then the one program on the box ---
if [ "${SSHPASS_PREFIX[0]:-}" = "sshpass" ]; then
  command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass required (apt-get install sshpass)" >&2; exit 1; }
fi

echo "[bkshading-deploy-relay] deploying $BINARY ($ARCH) -> root@$HOST:$RELAY_DEST (staged via $RELAY_STAGE)"

# issue 1452: the box names itself; its own pin must be the one this deploy carries (a cam3 deployed
# without --box would otherwise get the fleet default, a PP box given --box cam3 the REST relay its camera
# cannot serve). An unreadable name keeps the pin --box chose (or the default), and says so.
BOX_SELF="$(ssh_box "$HOST" "uname -n 2>/dev/null || true" 2>/dev/null || true)"
BOX_SELF="$(printf '%s' "$BOX_SELF" | tr -d '[:space:]')"
if [ -n "$BOX_SELF" ]; then
  SELF_PIN="$(SHADING_RELEASE_PIN_FILE="$PIN_SEAM" shading_pin_file_for_box "$HERE/.." "$BOX_SELF")" || exit 1
  if [ "$SELF_PIN" != "$PIN_FILE" ]; then
    echo "ERROR: $HOST names itself '$BOX_SELF', whose pin is ${SELF_PIN##*/}, but this deploy carries ${PIN_FILE##*/} (--box '${BOX:-<none>}') -- pass --box $BOX_SELF; nothing changed on the box (issue 1452)" >&2
    exit 1
  fi
  echo "box $HOST names itself '$BOX_SELF': pin ${PIN_FILE##*/} (issue 1452)"
elif [ -z "$BOX" ]; then
  echo "ERROR: could not read the box's own name on $HOST and no --box was given -- its relay pin cannot be chosen; pass --box <name>; nothing changed on the box (issue 1452)" >&2
  exit 1
else
  echo "NOTE: could not read the box's own name on $HOST -- deploying the pin of --box '$BOX' (${PIN_FILE##*/}) as given (issue 1452)"
fi

if ! scp_box "$HOST" "$BINARY" "$RELAY_STAGE"; then
  echo "ERROR: scp of relay binary to $HOST failed -- nothing changed on the box" >&2
  ssh_box "$HOST" "rm -f $RELAY_STAGE" || true
  exit 1
fi
# issue 1452: a REST-pin relay finds the camera through the camera link file, which the program puts in place on a
# cambox. The SBC gets it from shading's bkshading-provision-sbc.sh --install (its root may be read-write by design).
LINK=""
if [ "$ARCH" = amd64 ] && [ "$(shading_pin_transport "$HERE/..")" = rest ]; then LINK=rest; fi
PROGRAM="$(bkshading_relay_live_program "$RELAY_STAGE" "$LOCAL_SHA" "$LINK")"
RC=0
OUT="$(ssh_box "$HOST" "trap 'rm -f $RELAY_STAGE || true' EXIT
$PROGRAM" 2>&1)" || RC=$?
printf '%s\n' "${OUT:-<no output>}" | sed 's/^/       /'
# A cambox (the amd64 relay) always runs read-only (setup-device.sh STEP 18). An rw cambox root is a
# leftover (the 25.9.2026 cam6/cam7 class): the swap leaves it rw (the link file of a REST pin closes it) and says so.
if [ "$ARCH" = amd64 ] && [[ "$OUT" == *"root before the swap: rw"* ]]; then
  echo "WARNING: the root on $HOST was read-WRITE -- a cambox runs read-only (setup-device.sh STEP 18)." >&2
  echo "         When 'findmnt -no OPTIONS /' still says rw there, find the writer ('fuser -vm /') and run 'mount -o remount,ro /'." >&2
fi
if [ "$RC" -gt 1 ]; then   # the program ends only with 0 or 1: this is the transport (ssh 255, sshpass 5/6)
  echo "ERROR: ssh to $HOST FAILED during the swap (rc $RC). The program goes on there by itself: read /run/bkshading-relay-deploy.*.log on the box, 'findmnt -no OPTIONS /' must say ro" >&2
  exit 1
fi
if [ "$RC" -ne 0 ]; then
  if ro_window_close_failed "$OUT"; then
    HOLDERS="$(ro_window_holders "$OUT")"
    echo "ERROR: the ro remount FAILED on $HOST -- the box root stays read-WRITE; holder(s): ${HOLDERS:-none named}" >&2
  fi
  echo "ERROR: the relay deploy to $HOST FAILED (the FAIL line above says at what)" >&2
  exit 1
fi
echo "OK: relay deployed + byte-verified (executable) on $HOST ($RELAY_DEST, sha256 $LOCAL_SHA)"
[ -z "$LINK" ] || echo "OK: the camera link file is in place on $HOST"
if [[ "$OUT" == *" left stopped, as it was"* ]]; then
  echo "relay was not running: left stopped. Next: $PROVISION_HINT;"
  echo "             it comes up at boot$([ "$ARCH" = arm64 ] || echo ' / rig-mode.sh event')."
fi
