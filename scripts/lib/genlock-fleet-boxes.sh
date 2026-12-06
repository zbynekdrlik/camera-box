#!/usr/bin/env bash
# airuleset:script-ok source-only lib (pure per-box constant functions, no top-level statements
# besides sourcing its sibling obs-fleet.sh) -- the scripts/lib/*.sh convention of NOT setting
# `set -euo pipefail` here: sourcing executes it in the CALLER's shell, and each caller
# (deploy-genlock-fleet.sh, launch-obs-genlock.sh, obs-self-heal-install.sh) sets its own strict mode.
#
# scripts/lib/genlock-fleet-boxes.sh -- issue 1317 part 3: the ONE per-box constant table of the
# genlock OBS planners. Before it, deploy-genlock-fleet.sh (then at 999 lines) carried the MCP/IP/AHK
# table inline and launch-obs-genlock.sh + obs-self-heal-install.sh each kept their own copy of the
# same facts, so retiring the Windows strih PC (M4 cut-over 20.9.2026 -- its address belongs to the
# Linux strih-snv now) meant three edits with nothing checking they agreed. Now every planner reads these
# functions, and the box ADDRESSES + the AHK fact come from the fleet list (scripts/lib/obs-fleet.sh:
# obs_fleet_host / obs_fleet_has_ahk), so a box is registered once.
#
# There is NO Windows `strih` entry any more: the production strih is strih-snv (a linux-genlock box,
# deployed by setup-strih.sh, launched by its strih-obs.service systemd user unit), and every Windows
# function below returns 2 for it -- a Windows program can never be emitted for the Linux strih.

# shellcheck source=scripts/lib/obs-fleet.sh
. "$(dirname "${BASH_SOURCE[0]}")/obs-fleet.sh"

# issue 1414: every BOX argument below is read through the obs-fleet alias table first
# (obs_fleet_canonical_name), so a pre-1414 name (stream, resolume, strih-lx) keeps addressing the
# renamed fleet row (stream-snv, resolume-snv, strih-snv). The retired Windows `strih` is no alias.
_fleet_box() { obs_fleet_canonical_name "${1:-}"; }

# fleet_box_mcp BOX -> the win-* MCP server that drives a WINDOWS genlock box (stream-snv,
# resolume-snv); rc 2 for any other name (a Linux box has no win-* MCP). issue 1474: only while the
# box's fleet row class is windows-genlock -- stream-snv is linux-genlock since issue 1462, so on the
# real fleet it names no MCP; a fleet whose stream box is Windows gets win-stream-snv again.
# issue 1505: the PP Windows OBS boxes resolume-pp (the PP CG PC) and grading-pp (the PP grading
# notebook) are registered too, so the deploy + launch planners emit their pinned-zip programs.
fleet_box_mcp() {
  local b; b="$(_fleet_box "${1:-}")"
  [ "$(obs_fleet_class "$b" 2>/dev/null || true)" = "windows-genlock" ] || return 2
  case "$b" in
    stream-snv)   echo "win-stream-snv" ;;
    resolume-snv) echo "win-resolume" ;;
    resolume-pp)  echo "win-resolume-pp" ;;
    grading-pp)   echo "win-grading-pp" ;;
    *)            return 2 ;;
  esac
}
# fleet_boxes_swap_obs_dll CSV -> 1 when the list holds a Windows box (one with a win-* MCP above AND a
# windows-genlock fleet row: the boxes a --fast deploy swapped obs.dll on until issue 1505 refused
# --fast for Windows boxes), else 0: the boxes fleet_win_split routes to the pinned zip. issue 1462: stream-snv runs the Linux stream role (its fleet row is
# linux-genlock) and takes the setup-strih arm, so it never counts, whatever the MCP table still names.
fleet_boxes_swap_obs_dll() {
  local b IFS=','
  for b in ${1:-}; do
    fleet_box_mcp "$b" >/dev/null 2>&1 || continue
    [ "$(obs_fleet_class "$(_fleet_box "$b")" 2>/dev/null)" = windows-genlock ] || continue
    echo 1; return 0
  done
  echo 0
}

# fleet_box_ip BOX -> the address a planner prints/dials. stream + resolume come from the fleet list
# (resolume's is the HOSTNAME resolume.lan -- NEVER a pinned literal IP: it is DHCP-drifting and
# currently collides with `bridge` at .201, targets.md, so a plan resolves + identity-confirms it
# live). imag keeps its ssh alias `imag`; strih-snv dials STRIH_LX_IP else the fleet host
# (a fixed box dials its address, never a DNS name). Every other setup-strih box (issue 1426:
# strih-pp, stream-pp) dials its obs-fleet row host, the NAME dev1 reaches the venue by
# (strih-pp.remote.lan through companion-pp), never its fact file's STRIH_IP (the venue address, not
# routable from dev1). rc 2 for an unknown name.
fleet_box_ip() {
  local b; b="$(_fleet_box "${1:-}")"
  case "$b" in
    stream-snv|resolume-snv|resolume-pp|grading-pp) obs_fleet_host "$b" && echo || return 2 ;;
    imag)                    echo "imag" ;;
    strih-snv)               fleet_strih_lx_ip ;;
    *)                       fleet_box_runs_setup_strih "$b" || return 2; obs_fleet_host "$b" && echo || return 2 ;;
  esac
}

# fleet_box_runs_setup_strih BOX -> rc 0 when BOX is an obs-fleet linux-genlock row with a fact file
# scripts/strih-boxes/<BOX>.env, i.e. a box setup-strih.sh provisions and the deploy planner rolls
# through the ONE Linux execute arm (scripts/lib/strih-snv-deploy.sh, issue 1426); rc 1 otherwise.
# imag is linux-genlock with no fact file (its own setup-imag path). Pure (reads the checkout).
fleet_box_runs_setup_strih() {
  local b; b="$(_fleet_box "${1:-}")"
  [ "$(obs_fleet_class "$b" 2>/dev/null)" = linux-genlock ] || return 1
  [ -f "$(dirname "${BASH_SOURCE[0]}")/../strih-boxes/$b.env" ]
}

# fleet_deploy_order -> every box the deploy planner accepts, in its canonical order, one per line:
# the setup-strih boxes in obs-fleet row order (strih-snv, strih-pp, stream-pp), then the Windows
# stream-snv, imag and the traveling Windows resolume-snv (issue 1426), then the PP Windows boxes
# resolume-pp and grading-pp (issue 1505). A new venue's Linux OBS box is one fleet row + one fact
# file, no edit here.
fleet_deploy_order() {
  local line b seen=" "
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    if fleet_box_runs_setup_strih "${line%%|*}"; then printf '%s\n' "${line%%|*}"; seen+="${line%%|*} "; fi
  done <<EOF
${OBS_FLEET}
EOF
  for b in stream-snv imag resolume-snv resolume-pp grading-pp; do
    case "$seen" in *" $b "*) ;; *) printf '%s\n' "$b" ;; esac
  done
}

# fleet_normalize_boxes CSV -> the requested boxes in canonical order (fleet_deploy_order), deduped
# and validated. Empty -> the DEFAULT fleet strih-snv,stream-snv ONLY. An unknown box is a fail-loud
# usage error (return 2).
#   * strih-snv = the production strih since the M4 cut-over (20.9.2026): the Linux notebook, a
#     linux-genlock box. issue 1317 part 3 made it the default strih and RETIRED the Windows `strih`
#     arm -- the STRIH-SNV PC is gone and its address is strih-snv's now, so a `strih` request is
#     refused by name (never a Windows robocopy/AHK program for the Linux box).
#   * strih-pp / stream-pp (issue 1426) = the PP Linux OBS boxes, the same setup-strih arm with their
#     own box name; named explicitly only (the PP venue is often powered off).
#   * resolume = RESOLUME-SNV, the traveling CG box (issue 1295): a windows-genlock box on the
#     Windows emit-only plan path, deployed ONLY when explicitly named (`--boxes resolume`) -- often
#     off/away and not a measured E2E source (targets.md), so never in the empty default.
#   * imag was dropped from the empty default (issue 1316, imag-nb returned to the owner); it stays
#     a VALID explicit target (`--boxes imag`) so the IMAG role's re-provisioning needs no code change.
fleet_normalize_boxes() {
  local csv="${1:-}" b c out="" want=" " order
  [ -n "$csv" ] || csv="strih-snv,stream-snv"
  order="$(fleet_deploy_order)"
  local IFS=','
  for b in $csv; do
    b="${b//[[:space:]]/}"
    [ -z "$b" ] && continue
    c="$(obs_fleet_canonical_name "$b")"   # issue 1414: a pre-1414 name addresses its renamed row
    if [ "$c" = strih ]; then
      echo "fleet_normalize_boxes: box 'strih' is the RETIRED Windows strih PC -- the strih is 'strih-snv' (Linux, $(obs_fleet_host strih-snv)) since the M4 cut-over (issue 1317)" >&2; return 2
    fi
    case $'\n'"$order"$'\n' in
      *$'\n'"$c"$'\n'*) want+="$c " ;;
      *) echo "fleet_normalize_boxes: unknown box '$b' (valid: ${order//$'\n'/, })" >&2; return 2 ;;
    esac
  done
  IFS=$'\n'
  for c in $order; do
    case "$want" in *" $c "*) out="${out:+$out,}$c" ;; esac
  done
  [ -n "$out" ] || { echo "fleet_normalize_boxes: empty box set" >&2; return 2; }
  printf '%s\n' "$out"
}

# fleet_split_setup_strih CSV -> two lines: the setup-strih boxes of CSV, then the others, each a
# comma list in CSV order (empty line when none). The deploy planner's execute mode rolls the first
# set through the Linux arm before it prints the Windows programs or deploys imag (issue 1426).
fleet_split_setup_strih() {
  local b lx="" rest="" IFS=','
  for b in ${1:-}; do
    if fleet_box_runs_setup_strih "$b"; then lx="${lx:+$lx,}$b"; else rest="${rest:+$rest,}$b"; fi
  done
  printf '%s\n%s\n' "$lx" "$rest"
}
# strih-snv: STRIH_LX_IP, else the obs-fleet host; no row = rc 2 (fail closed, never a guessed name).
fleet_strih_lx_ip() { local h="${STRIH_LX_IP:-}"; [ -n "$h" ] || h="$(obs_fleet_host strih-snv)" || return 2; [ -n "$h" ] && echo "$h" || return 2; }

# fleet_box_has_ahk BOX -> 1|0, the ONE obs-fleet AHK fact (resolume runs NL_STARTUP.ahk).
fleet_box_has_ahk() { obs_fleet_has_ahk "$(_fleet_box "${1:-}")"; echo; }

# fleet_box_ahk_script / fleet_box_ahk_prefer BOX -> the PER-BOX AHK relaunch identity passed into
# the shared scripts/lib/ahk-watchdog.sh primitive (issue 1295). resolume (RESOLUME-SNV) runs
# AutoHotkey v2 with its OWN NL_STARTUP.ahk (the path has a SPACE -- the relaunch PS wraps it in
# double quotes) and PREFERS the Startup .lnk ('lnk') so a path move on the traveling box cannot
# break the relaunch. Only meaningful when fleet_box_has_ahk BOX = 1; rc 2 for a box with no AHK
# watcher, so a caller asking for an identity that does not exist fails loud instead of silently
# relaunching another box's script.
fleet_box_ahk_script() { case "$(_fleet_box "${1:-}")" in resolume-snv) echo 'C:\Users\Resolume\Documents\_NLMEDIA resolume\_APPS\NL_STARTUP.ahk' ;; *) return 2 ;; esac; }
fleet_box_ahk_prefer() { case "$(_fleet_box "${1:-}")" in resolume-snv) echo "lnk" ;; *) return 2 ;; esac; }

# fleet_box_ahk_mode BOX -> guard|0, the AHK POLICY the deploy + launch planners pass as their
# HAS_AHK argument (issue 1372, owner ruling "ale ahk nespustaj"). A box whose owner runs an AHK
# watcher (fleet_box_has_ahk = 1, resolume) is `guard`: the programs stop AutoHotkey64 only if it is
# running, NEVER start or restart it, and the count is report-only. A box with none is `0`. The
# builders' managed stop->restart-verified mode `1` is never chosen by a planner any more: whether the
# watcher runs is the owner's choice. The obs-fleet `has_ahk` fact itself (what is INSTALLED, read by
# the session watchdog and the self-heal builder) is unchanged.
# issue 1505: resolume-pp (no win-* MCP read yet) takes the resolume convention `guard` too without
# claiming an installed watcher in the obs-fleet fact: guard stops AutoHotkey64 only if it runs and
# never starts it, so it is safe whether or not the PP CG PC has one. grading-pp has none (read live
# 15.11.2026), so it is `0` from the fact.
fleet_box_ahk_mode() {
  if [ "$(fleet_box_has_ahk "${1:-}")" = "1" ] || [ "$(_fleet_box "${1:-}")" = "resolume-pp" ]; then echo "guard"; else echo "0"; fi
}

# fleet_box_obs_profile BOX -> the OBS profile the launch program expects in the window title
# (`build <short sha> - <label>: <profile>`, the label localized, issue 1372): resolume's cg OBS runs profile `cg`. rc 2
# (no output) for a box with no pinned profile -- its launch program carries no title identity check.
# issue 1505: resolume-pp runs the cg OBS like resolume-snv. grading-pp's profile is `Grading`, but its
# obs64 window title reads its projector (`Projektor - Program`, read live 15.11.2026), so a title
# check would fail a good launch: no profile, no check.
fleet_box_obs_profile() { case "$(_fleet_box "${1:-}")" in resolume-snv|resolume-pp) echo "cg" ;; *) return 2 ;; esac; }

# fleet_resolume_identity_confirm_note -> the IDENTITY-CONFIRM preamble the resolume deploy plan
# prints (issue 1295). RESOLUME-SNV is a TRAVELING box addressed by HOSTNAME, and resolume.lan
# currently resolves to 10.77.9.201 -- the SAME IP `bridge` lists in targets.md (an event-LAN DHCP
# collision) -- so before uploading/deploying to it the supervisor MUST resolve it live AND confirm
# the box IDENTITY (its cg OBS profile), never "the shared OBS-WS password worked" (targets.md /
# rig-state-inspection.md §2). The PLANNER only EMITS this step; the supervisor runs it in the
# win-resolume MCP before STEP 0. PURE (no I/O).
fleet_resolume_identity_confirm_note() {
  cat <<'NOTE'
# STEP -1 (resolume ONLY -- box IDENTITY confirm, issue 1295): resolume.lan is a TRAVELING box on a
#         DHCP lease that currently resolves to 10.77.9.201 -- the SAME IP `bridge` lists in
#         targets.md (event-LAN collision). Resolve it LIVE and confirm it is REALLY the CG box
#         before touching it (never a pinned IP, never "the OBS-WS password worked" -- targets.md /
#         rig-state-inspection.md §2):
#           1. on dev1:           getent hosts resolume.lan      # the live address
#           2. in win-resolume MCP Shell, confirm the cg OBS identity (ONE of):
#                (gci "$env:APPDATA\obs-studio\basic\profiles" -Directory).Name   # expect 'cg'
#                # or over OBS-WS: GetVersion + the 'cg' profile / cg_scenes collection
#         Proceed to STEP 0 ONLY once the resolved address is confirmed to be RESOLUME-SNV.
NOTE
}

# fleet_box_identity_confirm_note BOX -> the STEP -1 identity confirm a Windows plan prints before STEP 0.
# resolume-snv keeps its own note above (the .201 `bridge` collision); every other TRAVELING Windows
# box (issue 1505: resolume-pp, grading-pp -- the PP boxes, DHCP-addressed) gets one generic line naming
# its address, its MCP and the computer name OBS_FLEET_IDENTITY declares. A fixed box prints nothing.
# Pure (no I/O); always rc 0, so a caller's `set -e` never trips on a box without a note.
fleet_box_identity_confirm_note() {
  local b want mcp host; b="$(_fleet_box "${1:-}")"
  if [ "$b" = "resolume-snv" ]; then fleet_resolume_identity_confirm_note; return 0; fi
  [ "$(obs_fleet_home_check "$b" 2>/dev/null || true)" = "traveling" ] || return 0
  want="$(obs_fleet_expected_identity "$b" 2>/dev/null)" || want="<undeclared in OBS_FLEET_IDENTITY>"
  mcp="$(fleet_box_mcp "$b" 2>/dev/null)" || mcp="<no win-* MCP>"
  host="$(obs_fleet_host "$b" 2>/dev/null)" || host="<no fleet row>"
  cat <<NOTE
# STEP -1 (${b} -- box IDENTITY confirm, issue 1505): ${b} is a TRAVELING box at ${host} (a DHCP
#         address/name of its venue). Before STEP 0, confirm in the ${mcp} MCP Shell that
#         \$env:COMPUTERNAME is ${want}; proceed ONLY when it is.
NOTE
}

# fleet_box_keepalive_tasks BOX -> the OBS keep-alive SCHEDULED-TASK names the deploy must disable so
# NONE of them respawns obs64 while the bytes are being copied (#1140). Per-box + CURATED, never all
# of a box's ~nine scheduled tasks: the stream box runs the #812 avsync-keepalive (~10 min) AND the
# #411 obs-self-heal (~2 min) -- avsync-keepalive is the named minimum, but the actual obs64 respawner
# is obs-self-heal (avsync-keepalive only relaunches the two avsync monitor scripts), so both must be
# named. resolume's respawner IS its AHK watcher (the has_ahk stop/restart path), so it lists none.
# The emitted program disables+restores ONLY a task that is PRESENT and ENABLED, so a name absent (or
# deliberately disabled) on the box is a harmless skip -- adding another box's keep-alive here later
# is a one-line change, not a hardcoded pile inline at the call site.
# Task names MUST be whitespace-free: the emitter word-splits this space-separated list.
fleet_box_keepalive_tasks() {
  case "$(_fleet_box "${1:-}")" in
    stream-snv) echo 'avsync-keepalive camera-box-obs-self-heal-stream' ;;
    *)      echo '' ;;
  esac
}
