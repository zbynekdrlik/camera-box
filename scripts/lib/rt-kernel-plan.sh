#!/usr/bin/env bash
# airuleset:script-ok sourced pure-function library (mirrors event-assert.sh /
# stale-artifact-guard.sh / camera-box-restart-verify.sh) -- pure decision/string builders only;
# `set -euo pipefail` must NEVER be set here because sourcing this file executes it in the CALLER's
# shell and would leak strict mode into whichever script sources it. Every function is pure: it
# reads only its args + emits to stdout, no side effects, no globals, no I/O.
#
# scripts/lib/rt-kernel-plan.sh -- issue 899: the low-latency kernel provisioning DECISION logic.
# Lane 1 (merged: vstack:rig/core/src/affinity.rs capture-IRQ routing) fixed defect 3; defect 1 (the fleet runs a
# stock PREEMPT_DYNAMIC kernel with no full preemption) remains.
#
# OWNER DECISION (2026-08-20): Ubuntu Pro / subscription is REJECTED ("linux has its own free
# realtime compiles, I will not pay Ubuntu"). The plan is now:
#   STEP 1 (this lane) -- linux-lowlatency-hwe-24.04, the official Ubuntu MAIN-archive low-latency
#     meta (FREE, no subscription). On 24.04 it is a CONFIG meta: it depends on the generic HWE
#     image + the `lowlatency-kernel` config package, which drops
#     /etc/default/grub.d/99-lowlatency.cfg = GRUB_CMDLINE_LINUX_DEFAULT="... preempt=full
#     rcu_nocbs=all" -- full preemption + a higher-HZ timer. Precedent: imag-nb already runs it
#     (setup-imag.sh step 7, issue 482). It gives most of the practical benefit for zero cost.
#   STEP 2 (only if a live measurement shows STEP 1 is not enough) -- a custom PREEMPT_RT kernel
#     built in CI (mainline >=6.12 has RT merged). Runbook/rule doc only in this lane, NOT code.
#
# preempt=full is NOT full PREEMPT_RT: it still does not thread hardirq/softirq handlers, so a
# hardirq can still preempt the prio-90 grab. That honest gap is why STEP 2 exists -- but STEP 1 is
# the free, low-risk first move, so it ships first and is measured (docs/runbooks/899-...).
#
# Applying STEP 1 is a reboot-class per-box change on a `ro`-root appliance with the issue-295/547
# brick-hardening + the single-kernel invariant (verify-device.sh check `(k)`), so it is the
# SUPERVISOR's coordinated deploy step (docs/runbooks/899-realtime-isolation.md), NEVER done from a
# code lane. This library only PLANS + describes the sequence; scripts/rt-kernel-upgrade.sh prints
# it per box (dry-run, read-only). Reboot/apply is unverified here by design.
#
# Pure functions (source + call directly; the twin is tests/rt_kernel_provision.rs, run_sourced):
#   rt_kernel_flavour                    -> the decided kernel package (single source of truth)
#   rt_kernel_readiness_verdict RUN CAND
#   rt_kernel_upgrade_plan RUN INST GEN GRUBDEF [CAND] [STALE]
#   rt_kernel_step_command TOKEN [STALE]
#   rt_kernel_hwe_image_meta / rt_kernel_line_held_metas / rt_kernel_line_gather_remote_snippet /
#   rt_kernel_line_verdict BLOCK  -> the fleet kernel LINE create-usb-linux.sh installs + holds and
#                                    verify-device.sh (aw) grades (issue 1446; tests/python/test_kernel_line_1446.py)
# Issue 1598: the kernel LINE is per Ubuntu release. Its names come from scripts/lib/appliance-release.sh
# (appliance_release_value, the ONE release table); every line function takes an optional RELEASE
# codename, default noble (the fleet today, and rt-kernel-upgrade.sh's planner, which is noble-only).

# The release table (sourced from this lib's own directory, like ro-window.sh below; create-usb-linux.sh
# copies it next to this file into the chroot).
# shellcheck source=scripts/lib/appliance-release.sh
command -v appliance_release_value >/dev/null 2>&1 \
  || . "${BASH_SOURCE[0]%/*}/appliance-release.sh"

# The one decided kernel flavour -- referenced by every other function + the driver + the runbook.
# STEP 1: the free official-archive low-latency meta (no Ubuntu Pro), matching the imag-nb precedent.
# rt_kernel_flavour [RELEASE] (issue 1598): the flavour of RELEASE's kernel line (default noble:
# linux-lowlatency-hwe-24.04); an unknown release prints nothing and returns 1.
rt_kernel_flavour() { appliance_release_value "${1:-noble}" kernel_flavour; }

# rt_kernel_pkg_installed "WANT ERR STATUS" -> rc 0 iff a dpkg `${Status}` reads the package as
# INSTALLED, whatever the want state: `install ok installed` AND `hold ok installed` (issue 1446: the
# fleet apt-HOLDS its kernel metas -- cam2's linux-image-generic read `hold ok installed`, and a read
# that took only `install ok installed` left the held meta out of the purge, which apt then refused).
# A package whose only open work is a trigger (`triggers-pending` / `triggers-awaited`, e.g. an
# image whose initramfs trigger has not run yet) is unpacked and configured, so it is installed too.
# A removed package with its config left (`deinstall ok config-files`) or a half install is not.
rt_kernel_pkg_installed() {
  case "${1:-}" in
    "install ok installed" | "hold ok installed") return 0 ;;
    "install ok triggers-pending" | "hold ok triggers-pending") return 0 ;;
    "install ok triggers-awaited" | "hold ok triggers-awaited") return 0 ;;
    *) return 1 ;;
  esac
}

# rt_kernel_line_unheld_metas [RELEASE] -> one line per fleet-kernel-line meta
# (rt_kernel_line_held_metas RELEASE, default noble) that dpkg reads as INSTALLED but whose want state
# is not `hold` (issue 1446 review: setup-device's `apt-mark hold ... || true` must not hide a hold that
# did not land). A meta that is not installed is not listed. Reads dpkg on the box it runs on; always
# rc 0 (an unknown release lists nothing).
rt_kernel_line_unheld_metas() {
  local m st
  for m in $(rt_kernel_line_held_metas "${1:-noble}"); do
    st="$(dpkg-query -W -f='${Status}' "$m" 2>/dev/null || true)"
    if rt_kernel_pkg_installed "$st" && [ "${st%% *}" != hold ]; then
      printf '%s\n' "$m"
    fi
  done
  return 0
}

# rt_kernel_gather_remote_snippet -> the shell text scripts/rt-kernel-upgrade.sh sends to a box over
# ONE ssh call; it prints `RUN INST GEN GRUB CAND STALE` (every read non-mutating):
#   RUN   1 iff the running kernel booted with preempt=full
#   INST  1 iff the lowlatency-kernel config package is installed
#   GEN   1 iff the HWE generic meta (linux-image-generic-hwe-24.04) is NOT installed -> installing
#         lowlatency-hwe pulls a new HWE image, superseding the running one
#   GRUB  GRUB_DEFAULT (first word, default 0); CAND 1 iff apt has a lowlatency-hwe candidate
#   STALE the OBSERVED superseded-generic set: every installed linux-image-<ver>-generic whose <ver>
#         is not `uname -r`, plus the linux-image-generic meta; comma-joined, `-` = none. Only
#         meaningful once rebooted; the planner reads it only in the run=1 branch.
# Every installed-test goes through rt_kernel_pkg_installed (embedded by `declare -f`). No entry
# holds a space, so the space-split of the facts downstream holds.
rt_kernel_gather_remote_snippet() {
  declare -f rt_kernel_pkg_installed
  cat <<'RT_GATHER'
_rt_st() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null || true; }
run=0; grep -qw "preempt=full" /proc/cmdline && run=1
inst=0; rt_kernel_pkg_installed "$(_rt_st lowlatency-kernel)" && inst=1
gen=1; rt_kernel_pkg_installed "$(_rt_st linux-image-generic-hwe-24.04)" && gen=0
cand=0; apt-cache policy linux-lowlatency-hwe-24.04 2>/dev/null | grep -qE "Candidate: [0-9]" && cand=1
gd="$(sed -nE "s/^GRUB_DEFAULT=(.*)/\1/p" /etc/default/grub 2>/dev/null | tr -d "\"" | head -1)"
gd="${gd:-0}"; gd="${gd%% *}"
kr="$(uname -r)"; stale=""
for p in $(dpkg-query -W -f='${Package}|${Status}\n' "linux-image-*-generic" 2>/dev/null |
  while IFS='|' read -r n st; do
    case "$n" in linux-image-[0123456789]*) rt_kernel_pkg_installed "$st" && printf '%s\n' "$n" ;; esac
  done); do
  v="${p#linux-image-}"; [ "$v" = "$kr" ] && continue
  stale="${stale:+$stale,}$v"
done
rt_kernel_pkg_installed "$(_rt_st linux-image-generic)" && stale="${stale:+$stale,}linux-image-generic"
stale="${stale:--}"
echo "$run $inst ${gen} ${gd} ${cand} ${stale}"
RT_GATHER
}

# --- the fleet kernel LINE (issue 1446): what create-usb-linux.sh installs + holds, what
# verify-device.sh (aw) grades. One kernel decision (rt_kernel_flavour above) for the planner, the
# base image and the acceptance gate.

# rt_kernel_hwe_image_meta [RELEASE] -> the generic image meta the flavour depends on (noble: the HWE
# meta linux-image-generic-hwe-24.04; resolute: linux-image-generic-7.0); its Depends names the ONE
# kernel image the fleet line runs (linux-image-<ver>-generic). Unknown release: nothing, rc 1.
rt_kernel_hwe_image_meta() { appliance_release_value "${1:-noble}" kernel_image_meta; }

# rt_kernel_line_held_metas [RELEASE] -> the metas of the fleet kernel line create-usb-linux.sh
# apt-HOLDs (space-separated): the flavour, the image + headers metas it depends on, and the
# lowlatency-kernel config package (preempt=full). Held so no apt run moves the kernel unasked. An
# unknown release prints nothing and returns 1 (never a half list).
rt_kernel_line_held_metas() {
  local rel="${1:-noble}" flavour image headers
  flavour="$(appliance_release_value "$rel" kernel_flavour)" || return 1
  image="$(appliance_release_value "$rel" kernel_image_meta)" || return 1
  headers="$(appliance_release_value "$rel" kernel_headers_meta)" || return 1
  printf '%s %s %s lowlatency-kernel' "$flavour" "$image" "$headers"
}

# rt_kernel_line_gather_remote_snippet [CMDLINE_PATH] [OS_RELEASE_PATH] -> the read-only shell text
# verify-device.sh (aw) sends to a cambox over ONE ssh call. It prints RAW facts, one `key=value` row
# each, graded on dev1 by rt_kernel_line_verdict:
#   release=<the box's os-release codename>   kernel=<uname -r>   cmdline=<the boot command line>
#   flavour=<dpkg Status of the flavour>   hwe=<dpkg Status of the image meta>
#   hwe_depends=<Depends of the image meta>   end
# Issue 1598: the box names its OWN release (os_release_codename of its os-release) and reads the
# kernel-line packages of that release (appliance_release_value, embedded by `declare -f` -- the same
# table create-usb-linux.sh installed from). An unknown release reads empty package facts; the verdict
# fails it by its release row. An unknown package reads an empty value. CMDLINE_PATH (default
# /proc/cmdline) and OS_RELEASE_PATH (default /etc/os-release) let a test plant both. Nothing here writes.
rt_kernel_line_gather_remote_snippet() {
  printf '_rtl_cmdline=%q\n_rtl_osr=%q\n' "${1:-/proc/cmdline}" "${2:-/etc/os-release}"
  declare -f appliance_release_value os_release_codename
  cat <<'RT_LINE_GATHER'
_rtl() { [ -n "$2" ] || return 0; dpkg-query -W -f="\${$1}" "$2" 2>/dev/null || true; }
_rtl_rel="$(os_release_codename "$(cat "$_rtl_osr" 2>/dev/null || true)" || true)"
_rtl_flavour="$(appliance_release_value "$_rtl_rel" kernel_flavour || true)"
_rtl_hwe="$(appliance_release_value "$_rtl_rel" kernel_image_meta || true)"
printf 'release=%s\n' "$_rtl_rel"
printf 'kernel=%s\n' "$(uname -r 2>/dev/null)"
printf 'cmdline=%s\n' "$(cat "$_rtl_cmdline" 2>/dev/null || true)"
printf 'flavour=%s\n' "$(_rtl Status "$_rtl_flavour")"
printf 'hwe=%s\n' "$(_rtl Status "$_rtl_hwe")"
printf 'hwe_depends=%s\n' "$(_rtl Depends "$_rtl_hwe")"
echo end
RT_LINE_GATHER
}

# _rt_line_image_from_depends DEPENDS -> the kernel version (uname -r form) of the ONE
# linux-image-<digit>... entry in a dpkg Depends value, read through `(= ver)` constraints and
# `a | b` alternatives; rc 1 (nothing printed) when there is none or more than one. Pure.
_rt_line_image_from_depends() {
  local deps="${1:-}" item alt found="" n=0 IFS
  local LC_ALL=C
  IFS=','
  for item in $deps; do
    IFS='|'
    for alt in $item; do
      alt="${alt%%(*}"
      alt="${alt//[[:space:]]/}"
      if [[ $alt =~ ^linux-image-([0123456789][^[:space:]]*)$ ]]; then
        if [ "${BASH_REMATCH[1]}" != "$found" ]; then
          found="${BASH_REMATCH[1]}"
          n=$((n + 1))
        fi
      fi
    done
    IFS=','
  done
  if [ "$n" -ne 1 ]; then
    return 1
  fi
  printf '%s' "$found"
}

# rt_kernel_line_verdict BLOCK -> grade one rt_kernel_line_gather_remote_snippet read. Prints ONE
# `OK: ...` line (rc 0) when the flavour is installed (install|hold ok installed, through
# rt_kernel_pkg_installed), the running kernel booted with preempt=full (the LAST preempt= token of
# the command line, the one the kernel takes; a whole word of the
# command line) and `uname -r` is the image the installed image meta depends on. Otherwise one
# `FAIL: ...` line per broken fact (rc 1). Fail-closed: an empty, cut (no `end`) or kernel-less read
# is one FAIL, never graded further; a missing fact row FAILs as unreadable. Issue 1598: the
# flavour and image meta are the ones of the box's own release (the `release=` row, through
# appliance_release_value); a release the appliance does not know is one FAIL, never graded against
# another release's names. Pure.
rt_kernel_line_verdict() {
  local block="${1:-}" line key val kernel="" cmdline="" flavour="" hwe="" deps="" fails="" target
  local have_end=0 seen=" " flv hwem preempt="" tok release=""
  local -a toks=()
  while IFS= read -r line; do
    case "$line" in
      end) have_end=1; continue ;;
      *=*) key="${line%%=*}"; val="${line#*=}" ;;
      *) continue ;;
    esac
    case "$key" in
      release) release="$val" ;;
      kernel) kernel="$val" ;;
      cmdline) cmdline="$val" ;;
      flavour) flavour="$val" ;;
      hwe) hwe="$val" ;;
      hwe_depends) deps="$val" ;;
      *) continue ;;
    esac
    seen="$seen$key "
  done <<<"$block"
  if [ "$have_end" -ne 1 ] || [ -z "$kernel" ]; then
    printf 'FAIL: the kernel-line read was cut or could not be read (no end row or no running kernel) -- cannot certify this box runs the fleet kernel line\n'
    return 1
  fi
  case "$seen" in
    *" release "*) ;;
    *)
      printf 'FAIL: the release fact could not be read -- cannot name the kernel line %s should run\n' "$kernel"
      return 1
      ;;
  esac
  if ! flv="$(appliance_release_value "$release" kernel_flavour)" \
    || ! hwem="$(appliance_release_value "$release" kernel_image_meta)"; then
    printf "FAIL: this box runs Ubuntu '%s', not an appliance release (%s) -- cannot read which kernel line %s should run\n" \
      "${release:-<unknown>}" "$(appliance_releases)" "$kernel"
    return 1
  fi
  for key in cmdline flavour hwe hwe_depends; do
    case "$seen" in
      *" $key "*) ;;
      *) fails="${fails}FAIL: the $key fact could not be read -- cannot certify the fleet kernel line on $kernel"$'\n' ;;
    esac
  done
  if ! rt_kernel_pkg_installed "$flavour"; then
    fails="${fails}FAIL: $flv is not installed (dpkg Status '${flavour:-<none>}') -- this box is off the fleet kernel line (HWE + lowlatency-kernel)"$'\n'
  fi
  # The kernel takes the LAST preempt= on its command line, so a later preempt=none overrides an
  # earlier preempt=full. read -a splits without pathname expansion of a token.
  IFS=$' \t' read -r -a toks <<<"$cmdline"
  for tok in ${toks[@]+"${toks[@]}"}; do
    case "$tok" in
      preempt=*) preempt="${tok#preempt=}" ;;
    esac
  done
  if [ "$preempt" != "full" ]; then
    fails="${fails}FAIL: the running kernel $kernel did not boot with preempt=full (the lowlatency-kernel boot mode; last preempt= on the command line: '${preempt:-<none>}')"$'\n'
  fi
  if ! rt_kernel_pkg_installed "$hwe"; then
    fails="${fails}FAIL: $hwem is not installed (dpkg Status '${hwe:-<none>}'), so no image depends on it -- this box is off the fleet kernel line"$'\n'
  elif ! target="$(_rt_line_image_from_depends "$deps")"; then
    fails="${fails}FAIL: cannot read the ONE kernel image $hwem depends on (Depends '${deps:-<none>}')"$'\n'
  elif [ "$kernel" != "$target" ]; then
    fails="${fails}FAIL: the running kernel $kernel is not $target, the image $hwem depends on (a newer HWE image installed but not booted, or another kernel running)"$'\n'
  fi
  if [ -n "$fails" ]; then
    printf '%s' "$fails"
    return 1
  fi
  printf 'OK: %s booted with preempt=full = the image %s depends on; %s %s (%s)\n' \
    "$kernel" "$hwem" "$flv" "$flavour" "$release"
}

# The ONE verified close of a read-only-root rw window (issue 1407), printed into every mutating
# step's program below. Sourcing it only defines functions (it lazy-sources ro-root.sh the same way).
# shellcheck source=scripts/lib/ro-window.sh
command -v ro_window_close_cmds >/dev/null 2>&1 \
  || . "${BASH_SOURCE[0]%/*}/ro-window.sh"

# _rt_truthy VALUE -> exit 0 iff VALUE is a truthy token (1/yes/true), else exit 1. Set-e-safe:
# used only as an `if` condition, never bare.
_rt_truthy() {
  case "${1:-}" in
    1|y|yes|true|Y|YES|TRUE) return 0 ;;
    *) return 1 ;;
  esac
}

# _rt_stale_present VALUE -> exit 0 iff VALUE is a non-empty OBSERVED-stale token (not the empty or
# `-` sentinel gather_facts emits when nothing superseded is installed). Set-e-safe: used only as an
# `if` condition, never bare.
_rt_stale_present() {
  case "${1:-}" in
    ''|'-') return 1 ;;
    *) return 0 ;;
  esac
}

# _rt_purge_pkglist STALE -> the space-joined, double-quoted apt package list for the OBSERVED
# superseded-generic set. STALE is the comma-joined token gather_facts read off the box: each entry
# is either a kernel version in `uname -r` form (e.g. 6.8.0-134-generic -> its image + modules +
# modules-extra) or the literal `linux-image-generic` meta (purged verbatim). Empty / `-` -> "".
# Pure: reads only its arg, emits to stdout, no side effects; set-e-safe (empty -> no iterations).
_rt_purge_pkglist() {
  local stale="${1:-}" out="" e
  local IFS=','
  for e in $stale; do
    case "$e" in
      ''|'-') continue ;;
      linux-image-generic) out="$out \"linux-image-generic\"" ;;
      *) out="$out \"linux-image-$e\" \"linux-modules-$e\" \"linux-modules-extra-$e\"" ;;
    esac
  done
  printf '%s' "${out# }"
}

# _rt_window_program STEP WORK [WHY] -> the self-contained program the supervisor pastes into the
# box's root shell for ONE mutating step (issue 1407 design addendum item 3). It opens the rw window,
# runs WORK there keeping its exit status, ALWAYS closes the window with the shared verified close
# (scripts/lib/ro-window.sh: the ro remount, the root mode READ back, the writers named and exit 1 on
# a root left writable), and only then reports WORK's own failure. The old one-liners ended
# `&& mount -o remount,ro /`: never verified, and skipped entirely once an earlier step failed, so a
# failed apt or grub step left the cambox on a writable root. The program runs in a child
# `bash -s <<'RT_KERNEL_STEP'`, so an exit inside it ends that child, never the root session it was
# pasted into. That heredoc is also the child's STDIN, so WORK runs as a function reading /dev/null:
# a step that reads stdin (a dpkg or debconf prompt) would otherwise eat the rest of the program,
# the verified close included (review round 1). A WORK still holding an unreplaced `<...>`
# placeholder (`<OLD_VER>`, `<Advanced...>`) refuses before the root is touched; the check reads the
# function as the supervisor edited it. WHY (optional) becomes a comment line. Print-only: nothing in
# this lib runs it.
# shellcheck disable=SC2016  # every $ here is remote text, printed literally for the box's shell
_rt_window_program() {
  local step="$1" work="$2" why="${3:-}" close
  close="$(ro_window_close_cmds "issue 899" "\$(hostname 2>/dev/null || echo this box)" \
    "The $step step may have changed files on it." \
    "the root is still read-WRITE: stop that writer, put the root back read-only until 'findmnt -no OPTIONS /' reads ro, then re-run the $step step.")"
  printf '%s\n' "bash -s <<'RT_KERNEL_STEP'"
  if [ -n "$why" ]; then printf '# %s\n' "$why"; fi
  printf '%s\n' '_rt_work() {' "  $work" '}'
  case "$work" in
    *'<'[A-Za-z]*'>'*)
      printf 'if declare -f _rt_work | grep -q '"'"'<[A-Za-z][^>]*>'"'"'; then echo "FAIL: [issue 899] replace the placeholder in the %s step first; nothing was changed" >&2; exit 2; fi\n' "$step"
      ;;
  esac
  printf '%s\n' '_rt_rc=0' 'if mount -o remount,rw /; then'
  printf '%s\n' '  _rt_work </dev/null || _rt_rc=$?'
  printf '%s\n' 'else' '  _rt_rc=$?' 'fi'
  printf '%s\n' "$close"
  printf 'if [ "$_rt_rc" -ne 0 ]; then echo "FAIL: [issue 899] the %s step failed (rc=$_rt_rc); the root reads ro again -- fix the cause, then re-run this step" >&2; exit "$_rt_rc"; fi\n' "$step"
  printf 'echo "OK: [issue 899] %s done; the root reads ro again"\n' "$step"
  printf '%s\n' 'RT_KERNEL_STEP'
}

# rt_kernel_readiness_verdict RUNNING_LOWLAT LOWLAT_INSTALLED CANDIDATE_PRESENT -> one verdict token.
# Describes whether a box CAN be upgraded to the low-latency profile right now. There is NO Ubuntu
# Pro axis any more (the free main-archive package needs no subscription). The verdict is kept
# CONSISTENT with rt_kernel_upgrade_plan's own blocked condition (`!inst && !cand`) by taking the
# INSTALLED axis too: a box that already has the config package installed is `ready` to finish the
# upgrade even if the apt candidate has since aged out -- so the readiness header can NEVER read
# `no-rt-candidate` while the plan below correctly proceeds because it is already installed.
#   already-lowlatency : the box already runs the low-latency profile (preempt=full active)
#   ready              : the config package is installed OR a linux-lowlatency-hwe-24.04 candidate is
#                        apt-resolvable (free, no Pro)
#   no-rt-candidate    : NOT installed AND no apt candidate (fail-closed -- kept from the pro-attach
#                        design for the genuinely-missing-package case)
rt_kernel_readiness_verdict() {
  local run="${1:-}" inst="${2:-}" cand="${3:-}"
  if _rt_truthy "$run"; then printf 'already-lowlatency'; return 0; fi
  if ! _rt_truthy "$inst" && ! _rt_truthy "$cand"; then printf 'no-rt-candidate'; return 0; fi
  printf 'ready'
}

# rt_kernel_upgrade_plan RUNNING_LOWLAT LOWLAT_INSTALLED SUPERSEDED_GENERIC GRUB_DEFAULT [RT_CANDIDATE] [STALE]
# -> the ORDERED atomic per-box plan, one token per line, OR a single noop:/blocked: token.
#
# Axes (all 1/0 except GRUB_DEFAULT which is `saved` or a number, and STALE which is a token):
#   RUNNING_LOWLAT      : preempt=full is already the ACTIVE boot mode.
#   LOWLAT_INSTALLED    : the `lowlatency-kernel` config package is already installed (skip install).
#   SUPERSEDED_GENERIC  : the install will pull a NEW generic HWE image alongside the running one, so
#                         after reboot the OLD image is superseded and must be purged to restore the
#                         single-kernel invariant. True on today's cam fleet (the HWE generic meta is
#                         NOT installed -> a new HWE image comes in); FALSE on an imag-like box that
#                         already tracks the HWE meta (config-only install, no new image, no purge).
#                         GEN is a PRE-install PREDICTION; it drives the purge ONLY in the pre-install
#                         (RUNNING_LOWLAT=0) branch, where "installed image != uname -r" is not yet a
#                         valid stale signal (uname -r is still the OLD kernel before the reboot).
#   RT_CANDIDATE (5th, default 1 = present): whether linux-lowlatency-hwe-24.04 is apt-resolvable.
#                         Not installed AND no candidate -> `blocked:no-rt-candidate` (the fail-closed
#                         shape kept from the pro-attach design), so the plan agrees with readiness.
#   STALE (6th, default none): the OBSERVED superseded-generic set gather_facts read off the box
#                         (comma-joined `<ver>` entries + the literal `linux-image-generic` meta; `-`
#                         / empty = none). Consulted ONLY in the RUNNING_LOWLAT=1 branch, where the
#                         box has already rebooted into the new kernel so `uname -r` IS the desired
#                         kernel and "installed image != uname -r" correctly identifies genuinely
#                         superseded images. When it is non-empty on an already-lowlatency box, the
#                         plan emits the purge (+ single-kernel re-check) instead of a plain noop --
#                         the cam5 (2026-09-03) case the predictive GEN could not see (GEN read 0,
#                         a stale 6.8.0-134-generic still installed, single-kernel invariant violated).
#
# The order is the SAFE atomic sequence: install the config meta (which drops preempt=full) + pin
# GRUB to the new image + regen (initrd-guaranteed, #295) + reboot INTO it, CONFIRM preempt=full is
# active, and only THEN purge the now-superseded old generic image and re-check the single-kernel
# invariant. Never purge the kernel you are still running. Per-box GRUB drift is honoured: `saved`
# boxes pin via grub-set-default, a numeric GRUB_DEFAULT pins the new menuentry.
rt_kernel_upgrade_plan() {
  local run="${1:-}" inst="${2:-}" gen="${3:-}" grubdef="${4:-}" cand="${5:-1}" stale="${6:-}"
  if _rt_truthy "$run"; then
    # Already preempt=full. GEN (the pre-install prediction) is moot now; decide the purge on the
    # OBSERVED stale set. A stale generic still installed here means the reboot happened but the old
    # image was never purged -> restore the single-kernel invariant; otherwise nothing to do.
    if _rt_stale_present "$stale"; then
      printf 'purge-superseded-generic\n'
      printf 'verify-single-kernel\n'
      return 0
    fi
    printf 'noop:already-lowlatency\n'; return 0
  fi
  if ! _rt_truthy "$inst" && ! _rt_truthy "$cand"; then
    printf 'blocked:no-rt-candidate\n'; return 0
  fi
  if ! _rt_truthy "$inst"; then printf 'install-lowlatency\n'; fi
  printf 'verify-lowlatency-config\n'
  if [ "$grubdef" = "saved" ]; then printf 'grub-pin:saved\n'; else printf 'grub-pin:menuentry\n'; fi
  printf 'safe-grub-regen\n'
  printf 'reboot-into-lowlatency\n'
  printf 'confirm-running-lowlatency\n'
  if _rt_truthy "$gen"; then printf 'purge-superseded-generic\n'; fi
  printf 'verify-single-kernel\n'
  printf 'post-verify\n'
}

# rt_kernel_step_command TOKEN [STALE] -> the concrete shell the SUPERVISOR runs for one plan token,
# or a `# SUPERVISOR:` note for the reboot-class / post-reboot gates. Every step that changes the box
# prints ONE self-contained program (_rt_window_program: the rw window, the work, the shared verified
# ro close whatever the work did; issue 1407), after its note line when it has one, so each token is
# copy-pasteable into the box's root shell. `unknown-token` for
# anything unrecognised (fail-loud, never a silent empty command). STALE (optional 2nd arg) is used
# ONLY by `purge-superseded-generic`: when the OBSERVED stale set is passed, the note names those
# exact packages; with no STALE arg it keeps the per-box `<OLD_VER>` placeholder note (back-compat).
rt_kernel_step_command() {
  local stale="${2:-}"
  case "${1:-}" in
    install-lowlatency)
      # --allow-change-held-packages: the cam boxes hold their kernel packages (issue 295/487),
      # and the lowlatency meta depends on the HWE packages, so the install must be allowed to move
      # the hold -- exactly as setup-imag.sh step 7 does (#820). This ADDS the lowlatency config
      # (preempt=full) and, on a box without the HWE generic meta, a new generic HWE image. Then
      # it re-holds the whole fleet kernel line (rt_kernel_line_held_metas, issue 1446). A box
      # already past this step (inst=1) is never re-held by the planner: setup-device's hold covers it.
      _rt_window_program install-lowlatency \
        'mkdir -p /root/apt-tmp /root/tmpbig && export TMPDIR=/root/tmpbig && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -o Dir::Cache::archives=/root/apt-tmp -y --allow-change-held-packages linux-lowlatency-hwe-24.04 && apt-mark hold '"$(rt_kernel_line_held_metas)" \
        '/var/cache+/tmp are tmpfs (512M/100M) -> cache .debs + build initrd on the rootfs (issue 899 supervisor finding 2026-08-22)' ;;
    verify-lowlatency-config)
      printf '# SUPERVISOR: assert the config package landed -- test -f /etc/default/grub.d/99-lowlatency.cfg AND grep -q preempt=full /etc/default/grub.d/99-lowlatency.cfg (refuse to trust it otherwise, mirrors setup-imag.sh step 7)' ;;
    grub-pin:saved)
      printf '%s\n' '# SUPERVISOR: GRUB_DEFAULT=saved box (cam2/cam3) -- pick the NEW HWE generic entry id in /boot/grub/grub.cfg (the newest kernel version), put it in place of the <Advanced...> placeholder below, then run:'
      _rt_window_program grub-pin:saved 'grub-set-default "<Advanced...>the new kernel>"' ;;
    grub-pin:menuentry)
      printf '# SUPERVISOR: numeric GRUB_DEFAULT box (cam1: =0) -- entry 0 is grub-sorted newest-first, so update-grub makes the new HWE image default; confirm GRUB_DEFAULT still points at it in /etc/default/grub' ;;
    safe-grub-regen)
      # The #295 safe pattern: guarantee every installed kernel has an initrd BEFORE update-grub,
      # then update-grub once (the preempt=full grub.d drop applies to every entry).
      _rt_window_program safe-grub-regen \
        'mkdir -p /root/tmpbig && export TMPDIR=/root/tmpbig && for v in /boot/vmlinuz-*; do k="${v#/boot/vmlinuz-}"; [ -e "/boot/initrd.img-$k" ] || update-initramfs -c -k "$k"; done && update-grub' \
        '#295: initrd-guarantee before grub; /tmp tmpfs (100M) -> TMPDIR on the rootfs (issue 899, 2026-08-22)' ;;
    reboot-into-lowlatency)
      printf '# SUPERVISOR: reboot the box (reboot-class, one box at a time, in a window with NO live E2E; the old generic entry stays in GRUB as rollback). A cambox: a PHYSICAL power cycle at the rig (a short power-button press = a clean shutdown, then power on), never a remote reboot -- a warm reboot can hang it on the USB firmware' ;;
    confirm-running-lowlatency)
      printf '# SUPERVISOR: after reboot, confirm preempt=full is ACTIVE: grep -qw preempt=full /proc/cmdline AND (cat /sys/kernel/debug/sched/preempt shows "(full)"); uname -r is still *-generic (the config meta keeps the generic image), NOT *-lowlatency' ;;
    purge-superseded-generic)
      # NEVER a wildcard generic purge -- the NEW running kernel is ALSO a generic image, so a glob
      # would remove the kernel the box is running. When gather_facts has read the OBSERVED stale set
      # off the box (2nd arg), name those EXACT packages; otherwise keep the per-box `<OLD_VER>` note.
      if _rt_stale_present "$stale"; then
        printf '%s\n' '# SUPERVISOR: restore single-kernel (check (k)) -- purge ONLY the OBSERVED superseded generic package(s) below. NEVER a wildcard generic purge (that removes the new running kernel).'
        _rt_window_program purge-superseded-generic \
          "DEBIAN_FRONTEND=noninteractive apt-get purge -y --allow-change-held-packages $(_rt_purge_pkglist "$stale")"
      else
        printf '%s\n' '# SUPERVISOR: restore single-kernel (check (k)) -- purge ONLY the specific pre-upgrade image (the old uname -r noted before the upgrade; put it in place of <OLD_VER> below). NEVER a wildcard generic purge (that removes the new running kernel).'
        _rt_window_program purge-superseded-generic \
          'DEBIAN_FRONTEND=noninteractive apt-get purge -y --allow-change-held-packages "linux-image-<OLD_VER>" "linux-modules-<OLD_VER>"'
      fi ;;
    verify-single-kernel)
      printf '# SUPERVISOR: re-run verify-device.sh -- check (k) single-kernel invariant is restored; check (ac) still WARNs "not PREEMPT_RT" (EXPECTED -- preempt=full is STEP 1, full RT is STEP 2)' ;;
    post-verify)
      printf '# SUPERVISOR: run the full verify-device.sh acceptance gate + a full E2E, AND the before/after 10-min emit-jitter+underrun measurement (docs/runbooks/899-realtime-isolation.md) to decide whether STEP 2 (custom PREEMPT_RT) is needed' ;;
    noop:already-lowlatency)
      printf '# nothing to do -- box already runs the low-latency profile (preempt=full active)' ;;
    blocked:no-rt-candidate)
      printf '%s\n' '# BLOCKED: linux-lowlatency-hwe-24.04 has no apt candidate -- refresh the apt index with the program below, confirm the main archive is reachable, then re-plan'
      _rt_window_program blocked:no-rt-candidate 'apt-get update' ;;
    *)
      printf 'unknown-token' ;;
  esac
}
