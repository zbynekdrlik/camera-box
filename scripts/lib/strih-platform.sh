#!/usr/bin/env bash
# airuleset:script-ok source-only pure-function lib (never executed directly) -- must NOT set -e,
# which would propagate into recording-e2e.sh's own carefully-scoped set +e/-e regions when this
# is sourced there (same convention as scripts/lib/obs-session-visibility.sh).
#
# scripts/lib/strih-platform.sh -- issue 1351: resolve the strih box's OBS PLATFORM
# (windows | linux) after the M4 cut-over (strih role moved from the Windows STRIH-SNV PC to the
# Linux notebook strih-snv, running OBS under `strih-obs.service` on GNOME/Wayland),
# plus the Linux-side operator-session-visibility predicate that replaces the Windows-only
# obs64/AHK CIM probe (scripts/lib/obs-session-visibility.sh, #977/#958) for a Linux strih.
#
# Design-by: main (issue 1351, comment 5751246658) -- Approach 1: a per-box platform resolver +
# two branched touch-points in scripts/recording-e2e.sh, the Windows path kept byte-identical
# (#675 sourced-helper pattern -- every existing anchored line in recording-e2e.sh is unchanged;
# only NEW branching lines call into this lib).
#
# issue 1317 part 4: the ONE authority for "is this address the Linux strih" is the obs-fleet list
# (scripts/lib/obs-fleet.sh `obs_fleet_name_for_host`, alias-aware). Lazy-sourced so every caller of
# this lib (recording-e2e.sh, the strih log reader, the handover check, the tests) gets it.
command -v obs_fleet_name_for_host >/dev/null 2>&1 \
  || . "${BASH_SOURCE[0]%/*}/obs-fleet.sh"

# strih_platform HOST -> "windows" (default) | "linux". No network for an IP literal:
#   1. STRIH_PLATFORM env override wins outright (windows|linux only; any other/typo'd value is
#      IGNORED and falls through to the host-based resolution below -- never abort a live run on
#      a bad env value).
#   2. HOST equal to STRIH_LX_HOST (when the operator sets it -- an explicit ops/test override for
#      a strih-snv at another address) -> "linux".
#   3. HOST addressing a fleet row whose CLASS is linux-genlock (issue 1317 part 4:
#      `obs_fleet_class_for_host` -- its row address, `strih-snv`, `STRIH-SNV`, `strih-snv.lan`, and
#      `strih.lan`, the retired Windows PC's own name that the rig DNS points at strih-snv) ->
#      "linux". The SAME alias-aware lookup the Windows-tool class gate uses, so the two resolvers
#      cannot disagree; keyed on the row's CLASS, never a literal box name, so the next strih (a Linux
#      strih-pp) is one OBS_FLEET row with no code edit. A non-IP name is resolved through the fleet
#      lib's time-bounded getent seam; an IP literal never is.
#   4. otherwise -> "windows" (any other address -- a future Windows strih, parallel-run tolerant).
strih_platform() {
  local host="${1:-}"
  case "${STRIH_PLATFORM:-}" in
    windows|linux)
      printf '%s' "$STRIH_PLATFORM"
      return 0
      ;;
  esac
  if [ -n "$host" ] && [ -n "${STRIH_LX_HOST:-}" ] && [ "$host" = "$STRIH_LX_HOST" ]; then
    printf 'linux'
    return 0
  fi
  if [ -n "$host" ] && [ "$(obs_fleet_class_for_host "$host" 2>/dev/null || true)" = "linux-genlock" ]; then
    printf 'linux'
  else
    printf 'windows'
  fi
}

# ---- recording-e2e.sh [8/8] plan TEXT (issue 1317 part 4) -------------------------------------------
# The [8/8a] strih decode runs over plain ssh/scp on strih-snv (recording-verdict-on-strih-snv.sh, which
# also pulls the partial + pixel proofs back itself); the Windows strih ran it via the win-strih MCP.
# These print the platform-correct lines so the harness never tells an operator to run a win-strih
# FileDownload / Remove-Item against the Linux box. Kept here (not inline) per the recording-e2e.sh
# anchor discipline: new behavior in a sourced helper, the call site a single line.

# strih_lx_recording_cleanup_note INDENT HOST PATH [USER] -> the strih-snv #652 cleanup PLAN line: an
# `rm -f --` of the EXACT StopRecord path over plain ssh (never a glob, never a directory sweep).
# The line is pasted into a LOCAL shell and ssh then hands the joined command to the REMOTE shell, so
# the path is quoted for BOTH parses (review round 1): single-quoted for the remote shell (an embedded
# ' becomes '\''), and that remote command is one double-quoted argument for the local shell (\ " $ `
# escaped). An OBS default filename carries a space -- it stays exactly one argument remotely.
# The line itself is the shared shell_ssh_rm_plan_line (issue 1474: the stream-snv twin prints
# through it too).
strih_lx_recording_cleanup_note() {
  local indent="${1:-}" host="${2:-}" path="${3:-<unknown>}" user="${4:-${STRIH_USER:-newlevel}}"
  command -v shell_ssh_rm_plan_line >/dev/null 2>&1 || . "${BASH_SOURCE[0]%/*}/shell-quote.sh"
  shell_ssh_rm_plan_line "$indent" "strih-snv ssh:" "$user" "$host" "$path"
}

