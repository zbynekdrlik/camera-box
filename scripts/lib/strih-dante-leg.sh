#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + constants only, no top-level statements) --
# the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/strih-dante-leg.sh -- issue 1485 (owner 2.11.2026: each application is its own Dante
# device). The Dante variant of the leg in scripts/lib/strih-vban-leg.sh, selected by the box fact
# STRIH_DANTE_DEVICES (`none` = that lib renders byte-identically to issue 1439).
#
# The address: a real /24 with `ipv4.route-table` = the leg's table, so the connected route sits in
# that table and only sockets bound to the leg's address reach it (`from <subnet> lookup <table>`). A
# plain /24 in main would pull everything this box sends to the audio VLAN from its rig address (the
# dantesync NTP replies to mbc and fohabl) onto the leg. Issue 1553 (owner HARD rule 30.11.2026): the
# address is a DHCP lease (fact `dhcp:<subnet>`); the helpers below read the lease live. Issue 1584 (owner
# 9.12.2026, SNV only): or a static address in the OS (fact `static:<addr>/24`, strih_vban_leg_addr_norm).
#
# The filter (issue 1519, dstack #264): dstack's GENERIC Dante-leg filter, a pinned artifact
# (scripts/lib/strih-dante-leg-filter.sh), never a per-box ruleset of ours. Every dstack device binds fixed
# ports from its slot (dstack >= 0.6.117), so the file names no device: Dante's ports, the flow range
# 29800-31847, PTP 319/320, the multicast groups, ssh + the MCP agent (issue 1517). VBAN on the Dante leg is
# retired (the loader refuses a leg VBAN sender on a Dante box).

if ! declare -F strih_dante_leg_filter_apply >/dev/null; then
  # shellcheck source=scripts/lib/strih-dante-leg-filter.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-dante-leg-filter.sh"
fi

# strih_dante_leg_declared -> rc 0 when the LOADED box declares Dante devices ON a leg. A Dante box with no
# leg (issue 1536, PP's flat network: the devices on the rig NIC) is rc 1, so nothing keyed on this (dstack's
# leg filter, the /24, rp_filter, the dante-leg grade) ever runs against the shared rig NIC.
strih_dante_leg_declared() {
  local v l
  v="$(strih_lx_dante_devices 2>/dev/null)" || return 1
  l="$(strih_lx_program_vban_leg 2>/dev/null)" || return 1
  [ -n "$v" ] && [ "$v" != none ] && [ -n "$l" ] && [ "$l" != none ]
}

# strih_vban_leg_is_dhcp ADDR -> rc 0 when the leg takes its address by DHCP (issue 1553, owner HARD rule
# 30.11.2026: every PC's Dante leg is DHCP, never a fixed address; the fact is `dhcp:<subnet>`).
strih_vban_leg_is_dhcp() { [[ "${1-}" == dhcp:* ]]; }

# strih_vban_leg_addr_norm FACT -> the leg address every reader of this lib works with: `static:A.B.C.D/24` (issue
# 1584, the SNV static Dante leg) becomes the bare `A.B.C.D` (the static branch: ipv4.method manual + that address
# at the Dante leg's /24, the rule from it), `dhcp:<subnet>` and a bare VBAN-only address pass unchanged. Pure.
strih_vban_leg_addr_norm() {
  local v="${1-}"
  case "$v" in static:*) v="${v#static:}"; printf '%s' "${v%/*}" ;; *) printf '%s' "$v" ;; esac
}

# _strih_vban_leg_in_net ADDR IP -> rc 0 when IP is the leg's address: the fact's own IPv4 (static), or any host
# of the fact's /24 (DHCP).
_strih_vban_leg_in_net() {
  if strih_vban_leg_is_dhcp "$1"; then
    local n
    n="$(strih_vban_leg_net "$1")"; n="${n%.0/24}"
    [ "${2%.*}" = "$n" ]
  else
    [ "$2" = "$1" ]
  fi
}

# _strih_vban_leg_live_addr IF ADDR -> the IPv4 the leg IF carries now (no prefix; '' when none): the static
# fact itself, or (DHCP) the first address of the fact's /24 on IF -- the lease, read live, never a fact.
_strih_vban_leg_live_addr() {
  local ifc="$1" addr="$2" line a
  if ! strih_vban_leg_is_dhcp "$addr"; then printf '%s' "$addr"; return 0; fi
  while read -r line; do
    a="${line#*inet }"; [ "$a" != "$line" ] || continue
    a="${a%% *}"; a="${a%/*}"
    if _strih_vban_leg_in_net "$addr" "$a"; then printf '%s' "$a"; return 0; fi
  done < <(ip -4 -o addr show dev "$ifc" 2>/dev/null || true)
  return 0
}

# _strih_vban_leg_addr_words ADDR -> the leg address for a setup / verify line: `A.B.C.D/plen` (static) or
# `DHCP in A.B.C.0/24`.
_strih_vban_leg_addr_words() {
  if strih_vban_leg_is_dhcp "$1"; then printf 'DHCP in %s' "$(strih_vban_leg_net "$1")"
  else printf '%s/%s' "$1" "$(_strih_vban_leg_plen)"; fi
}

# _strih_vban_leg_await_lease IF ADDR -> on a DHCP leg, wait for IF to hold a lease of the fact's subnet,
# bounded by STRIH_VBAN_LEG_LEASE_WAIT_S (30 s): `connection up` and `device reapply` return before the
# DHCP answer, so a read-back right after them would see no address (issue 1553 review round 1). rc 0
# always: the read-back grades what it finds. A static leg returns at once.
_strih_vban_leg_await_lease() {
  strih_vban_leg_is_dhcp "${2-}" || return 0
  local max="${STRIH_VBAN_LEG_LEASE_WAIT_S:-30}" i
  [[ "$max" =~ ^[0123456789]{1,4}$ ]] || max=30
  for ((i = 0; i < max; i++)); do
    if [ -n "$(_strih_vban_leg_live_addr "$1" "$2")" ]; then
      [ "$i" = 0 ] || echo "  ${1}: the DHCP lease came after ~${i} s"
      return 0
    fi
    sleep 1
  done
  return 0
}

# _strih_vban_leg_wsdd_stop -> a wsdd still running (gvfsd starts it; its package purged or not) is
# stopped and waited for: it catches SIGTERM and needs a few seconds (live stream-snv 12.11.2026), so
# SIGTERM, up to 10 s, then SIGKILL. rc 0 always; one line when it stopped one.
_strih_vban_leg_wsdd_stop() {
  local pids i
  pids="$(pgrep -f '/usr/bin/wsdd( |$)' 2>/dev/null | tr '\n' ' ' || true)"
  [ -n "${pids// /}" ] || return 0
  # shellcheck disable=SC2086  # the pids, one word each
  env kill $pids 2>/dev/null || true
  for ((i = 0; i < 20; i++)); do
    pgrep -f '/usr/bin/wsdd( |$)' >/dev/null 2>&1 || break
    sleep 0.5
  done
  # shellcheck disable=SC2086
  if pgrep -f '/usr/bin/wsdd( |$)' >/dev/null 2>&1; then env kill -KILL $pids 2>/dev/null || true; fi
  echo "  wsdd stopped (pid ${pids% }): nothing but Dante on the Dante leg (issue 1507)"
}
