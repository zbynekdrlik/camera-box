#!/usr/bin/env bash
# airuleset:script-ok source-only lib (the Dante fact validators of the strih box-fact loader; no top-level
# statements) -- the sibling scripts/lib/*.sh convention of NOT setting `set -euo pipefail` here: sourcing
# runs in the CALLER's shell. scripts/lib/strih-box-facts.sh sources it and calls the validators from
# strih_box_validate. Moved verbatim out of the loader (issue 1502) so the loader stays under its
# 1000-line budget.

# strih_box_obs_devices DEVICES -> the name of every `*-obs` device in DEVICES (STRIH_DANTE_DEVICES' value), one
# per line; nothing without one. The ONE rule of what a program Dante device is (issue 1570). Pure.
strih_box_obs_devices() {
  local d
  for d in ${1-}; do
    case "$d" in *-obs=*) printf '%s\n' "${d%%=*}" ;; esac
  done
}

# _strih_box_program_device NAME ROLE DEVICES -> issue 1570: the program device's name (nothing without one) +
# rc 0 when DEVICES holds no `*-obs` device, or exactly one named `<role>-obs` or `<box name>-obs` (the box name
# = NAME, the fact file's, which STRIH_HOSTNAME must equal). Any other name (another box's, the other role's),
# or a second one, is no program device: no name, rc 1 + a line.
_strih_box_program_device() {
  local name="$1" role="$2" got
  got="$(strih_box_obs_devices "$3")"
  case "$got" in "" | "${role}-obs" | "${name}-obs") printf '%s' "$got"; return 0 ;; esac
  echo "strih-box ${name}: STRIH_DANTE_DEVICES: the program device must be the one '*-obs' device, named ${role}-obs or ${name}-obs (found: ${got//$'\n'/ }) (issue 1570)" >&2
  return 1
}

# _strih_box_dante_names_unique NAME DEVICES -> issue 1570: rc 0 when no Dante device name in DEVICES (the
# program device and the intercom's) is in another box's fact file (strih_box_dir). rc 1 + one line per shared
# name, or when a fact file cannot be read (never "no collision"). A collision stops only the boxes in it.
_strih_box_dante_names_unique() {
  local name="$1" file other v d rc=0 LC_ALL=C IFS=$' \t\n'   # read -a splits on whitespace whatever the caller's IFS
  local -A mine=()
  local -a words=()
  read -r -a words <<<"${2-}"   # split on whitespace, never globbed
  for d in "${words[@]}"; do case "$d" in *=*) mine["${d%%=*}"]=1 ;; esac; done
  [ "${#mine[@]}" -gt 0 ] || return 0
  for file in "$(strih_box_dir)"/*.env; do
    other="${file##*/}"; other="${other%.env}"
    if [ ! -f "$file" ] || [ "$other" = "$name" ]; then continue; fi
    v="$(sed -n 's/^STRIH_DANTE_DEVICES=//p' "$file" 2>/dev/null)" \
      || { echo "strih-box ${name}: cannot read ${file}: whether its Dante device names are used twice is unknown (issue 1570)" >&2; rc=1; continue; }
    read -r -a words <<<"$v"   # another box's RAW value: never globbed (review round 1)
    for d in "${words[@]}"; do
      case "$d" in *=*) d="${d%%=*}" ;; *) continue ;; esac
      [ -z "${mine[$d]:-}" ] \
        || { echo "strih-box ${name}: the Dante device name '${d}' is also in ${other}'s facts -- one network could show two devices with one name (issue 1570)" >&2; rc=1; }
    done
  done
  return "$rc"
}

# _strih_box_dante_devices_ok NAME VALUE LEG SENDER -> rc 0 for `none`, or for `name=arc:cmc:flows` devices
# (space-joined) with no leg VBAN sender, every port 1024..65535, the ARC port in dstack's slot range 4440-4471
# and no two devices sharing one. Issue 1519 (dstack #264): a device's flow ports are the fixed block of its slot
# (29800-31847, from the ARC port), so no RX range is declared; VBAN on a Dante leg is retired (dstack's generic
# filter admits no VBAN). Issue 1536 (dstack 18.11.2026, PP's flat network): LEG may be none -- the devices then
# run on the rig NIC and no leg filter is loaded (it would cut the LAN); LEG is not graded here (the leg's own
# rules below the call). rc 1 + a named line otherwise.
_strih_box_dante_devices_ok() {
  local name="$1" v="$2" sender="${4:-none}" d dev ports arc cmc flows p seen=" " rc=0 dg='[0123456789]'
  [ "$v" != none ] || return 0
  if [ "$sender" != none ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_SENDER must be none on a Dante box: dstack's generic leg filter admits no VBAN (issue 1519)" >&2; rc=1
  fi
  for d in $v; do
    dev="${d%%=*}"; ports="${d#*=}"
    if [ "$d" = "$dev" ] || [[ ! "$dev" =~ ^[abcdefghijklmnopqrstuvwxyz][abcdefghijklmnopqrstuvwxyz0123456789-]*$ ]] \
       || [[ ! "$ports" =~ ^${dg}{4,5}:${dg}{4,5}:${dg}{4,5}$ ]]; then
      echo "strih-box ${name}: STRIH_DANTE_DEVICES '${d}' must be name=arc:cmc:flows (issue 1519: no RX range)" >&2; rc=1; continue
    fi
    IFS=: read -r arc cmc flows <<<"$ports"
    for p in "$arc" "$cmc" "$flows"; do
      if [ "$((10#$p))" -lt 1024 ] || [ "$((10#$p))" -gt 65535 ]; then
        echo "strih-box ${name}: STRIH_DANTE_DEVICES '${d}': port '${p}' must be 1024..65535" >&2; rc=1; continue 2
      fi
    done
    if [ "$((10#$arc))" -lt 4440 ] || [ "$((10#$arc))" -gt 4471 ]; then
      echo "strih-box ${name}: STRIH_DANTE_DEVICES '${d}': the ARC port must sit in dstack's slots 4440-4471 (no rx/tx port base is written, issue 1519)" >&2; rc=1; continue
    fi
    for p in "$arc" "$cmc" "$flows"; do
      case "$seen" in *" ${p} "*) echo "strih-box ${name}: STRIH_DANTE_DEVICES: port ${p} is used twice" >&2; rc=1 ;; esac
      seen="${seen}${p} "
    done
  done
  return "$rc"
}

# _strih_box_dante_terms_ok NAME PROG NET RBUF TX TRACK -> issues 1510 + 1513 (obs v0.4.27): PROG=1 needs NET (a: 0.25/0.5/1/2/5)
# + RBUF (b: 0 < ms <= 50, <= 6 decimals, no leading 0) explicit, TX none or `L,R` (two labels) + TRACK 1..6, never without RBUF; PROG=0 all none.
_strih_box_dante_terms_ok() {
  local n="strih-box $1:" prog="$2" net="$3" rb="$4" tx="$5" tr="$6" rc=0 d='[0123456789]' l r k
  if [ "$prog" = 0 ]; then
    for k in NETWORK_LATENCY_MS:"$net" RECEIVE_BUFFER_MS:"$rb" TX:"$tx" TX_TRACK:"$tr"; do
      [ "${k#*:}" = none ] || { echo "$n STRIH_DANTE_${k%%:*} must be none: no *-obs program device in STRIH_DANTE_DEVICES" >&2; rc=1; }
    done; return "$rc"; fi
  case "$net" in 0.25 | 0.5 | 1 | 2 | 5) ;; *) echo "$n STRIH_DANTE_NETWORK_LATENCY_MS '${net}' must be explicit for the program device: Dante Controller's 0.25, 0.5, 1, 2 or 5 ms (issue 1510)" >&2; rc=1 ;; esac
  if [[ ! "$rb" =~ ^(0|[123456789]${d}?)(\.${d}{1,6})?$ ]] || [[ "$rb" =~ ^[0.]+$ ]] || [ "$((10#${rb%%.*}))" -gt 50 ] || [[ "$rb" =~ ^50\.0*[123456789] ]]; then
    echo "$n STRIH_DANTE_RECEIVE_BUFFER_MS '${rb}' must be explicit for the program device: ms above 0 and at most 50, up to 6 decimals (issue 1510)" >&2; rc=1; fi
  [ "$tx" != none ] || { [ "$tr" = none ] || { echo "$n STRIH_DANTE_TX_TRACK must be none without STRIH_DANTE_TX" >&2; rc=1; }; return "$rc"; }
  l="${tx%%,*}"; r="${tx#*,}"
  if [ "$l" = "$tx" ] || [[ "$r" == *,* || -z "$l" || -z "$r" || "$l$r" == " "* || "$l" == *" " || "$r" == [\ ]* || "$r" == *" " ]] || [ "$l" = "$r" ] || [[ "$l$r" == *[\"\\]* ]] || [ "${#l}" -gt 31 ] || [ "${#r}" -gt 31 ]; then
    echo "$n STRIH_DANTE_TX '${tx}' must be two different channel labels 'L,R' (1..31 characters each, no quote or backslash, no space first or last)" >&2; rc=1; fi
  [[ "$tr" =~ ^[123456]$ ]] || { echo "$n STRIH_DANTE_TX_TRACK '${tr}' must be the OBS track sent, 1..6" >&2; rc=1; }
  [ "$rb" != none ] || { echo "$n STRIH_DANTE_TX needs an explicit STRIH_DANTE_RECEIVE_BUFFER_MS: a TX without it lowers the RX latency to 8.365 ms (issue 1513)" >&2; rc=1; }
  return "$rc"
}

# _strih_box_dante_margin_ok NAME PROG MARGIN -> issue 1425 (obs#96, obs v0.4.61 loader 0..=50): the RX hand-off margin
# `rx_stamp_margin_ms` is none or ms 0..50, up to 6 decimals, no leading zero (TOML refuses `05.0`); PROG=0 none.
_strih_box_dante_margin_ok() {
  local n="strih-box $1:" prog="$2" m="$3" d='[0123456789]'
  [ "$m" != none ] || return 0
  if [ "$prog" = 0 ]; then
    echo "$n STRIH_DANTE_RX_STAMP_MARGIN_MS must be none: no *-obs program device in STRIH_DANTE_DEVICES" >&2; return 1; fi
  if [[ ! "$m" =~ ^(0|[123456789]${d}?)(\.${d}{1,6})?$ ]] || [ "$((10#${m%%.*}))" -gt 50 ] || [[ "$m" =~ ^50\.0*[123456789] ]]; then
    echo "$n STRIH_DANTE_RX_STAMP_MARGIN_MS '${m}' must be none or ms 0..50, up to 6 decimals (obs#96, issue 1425)" >&2; return 1; fi
  return 0
}

# _strih_box_dante_work_margin_ok NAME PROG MARGIN -> issue 1708 (obs#210, obs v1.1.0 loader 15..=42.6): how late OBS may
# still take a received block, `rx_work_margin_ms`: none (obs's 15 ms) or ms 15..42.6, up to 6 decimals; PROG=0 none.
_strih_box_dante_work_margin_ok() {
  local n="strih-box $1:" prog="$2" m="$3" d='[0123456789]'
  [ "$m" != none ] || return 0
  if [ "$prog" = 0 ]; then
    echo "$n STRIH_DANTE_RX_WORK_MARGIN_MS must be none: no *-obs program device in STRIH_DANTE_DEVICES" >&2; return 1; fi
  if [[ ! "$m" =~ ^[1234]${d}(\.${d}{1,6})?$ ]] || ! LC_ALL=C awk -v m="$m" 'BEGIN { exit !(m >= 15 && m <= 42.6) }'; then
    echo "$n STRIH_DANTE_RX_WORK_MARGIN_MS '${m}' must be none or ms 15..42.6, up to 6 decimals (obs#210, issue 1708)" >&2; return 1; fi
  return 0
}

# _strih_box_dante_resend_ok NAME PROG RESEND -> issue 1553 (dstack#524, the receiver half in dstack v0.6.264): the source
# devices the program device asks again for a lost packet, `none` or space-separated Dante device names (dstack's
# valid_device_name: 1..31 of letters, digits and `-`, no `-` first or last; each once, case ignored); PROG=0 none. The
# set is spelled out under LC_ALL=C (a bracket range follows the locale, issue 1302).
_strih_box_dante_resend_ok() {
  local n="strih-box $1:" prog="$2" v="$3" d seen=" " lc LC_ALL=C
  local al='abcdefghijklmnopqrstuvwxyz' au='ABCDEFGHIJKLMNOPQRSTUVWXYZ' dg='0123456789'
  [ "$v" != none ] || return 0
  if [ "$prog" = 0 ]; then
    echo "$n STRIH_DANTE_RESEND_FROM must be none: no *-obs program device in STRIH_DANTE_DEVICES" >&2; return 1; fi
  [ -n "$v" ] || { echo "$n STRIH_DANTE_RESEND_FROM is empty: none or Dante device names" >&2; return 1; }
  for d in $v; do
    lc="${d,,}"
    if [ "${#d}" -gt 31 ] || ! [[ "$d" =~ ^[${al}${au}${dg}]([${al}${au}${dg}-]*[${al}${au}${dg}])?$ ]]; then
      echo "$n STRIH_DANTE_RESEND_FROM '${d}' is not a Dante device name (1..31 letters, digits, -; no - first or last; dstack#524)" >&2; return 1; fi
    [ "$lc" != none ] || { echo "$n STRIH_DANTE_RESEND_FROM mixes none into a device list" >&2; return 1; }
    case "$seen" in *" ${lc} "*) echo "$n STRIH_DANTE_RESEND_FROM names ${d} twice" >&2; return 1 ;; esac
    seen="${seen}${lc} "
  done
  return 0
}

# _strih_box_audio_sync_ok NAME ROLE VALUE [AUDIO_INPUT] -> issue 1569: STRIH_PROGRAM_AUDIO_SYNC_MS = the OBS Sync
# Offset of the program-audio input (ms, POSITIVE delays the audio), the box's A/V alignment: the launch seeder
# sets it (program_audio_vban.ensure_audio_sync_offset), verify reads it back. The stream role declares it; a
# strih may keep none (its input is left as it is) or, since issue 1553 (ROZHODNUTE 7553152348), declare the
# camera pin's added frame, which needs a program-audio input to land on (STRIH_PROGRAM_AUDIO_INPUT, the 4th
# argument; `none` = a hub-fed strih). OBS's range is -950..20000 ms; the digit set is spelled out (a bracket
# range follows the locale). rc 1 with the reason on stderr.
_strih_box_audio_sync_ok() {
  local name="$1" role="$2" v="$3" input="${4-}"
  if [ "$v" = none ]; then
    [ "$role" != stream ] && return 0
    echo "strih-box ${name}: STRIH_PROGRAM_AUDIO_SYNC_MS must be the program audio's OBS sync offset in ms on the stream role, not none (issue 1569)" >&2
    return 1
  fi
  if [[ ! "$v" =~ ^-?(0|[123456789][0123456789]{0,4})$ ]] || [ "$v" -lt -950 ] || [ "$v" -gt 20000 ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_AUDIO_SYNC_MS '${v}' must be none or the OBS sync offset in ms (an integer -950..20000)" >&2
    return 1
  fi
  if [ "$input" = none ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_AUDIO_SYNC_MS '${v}' needs a program-audio input, but STRIH_PROGRAM_AUDIO_INPUT is none: no program-audio input to set it on (issue 1553)" >&2
    return 1
  fi
  return 0
}

# strih_lx_program_audio_sync_ms -> the loaded box's STRIH_PROGRAM_AUDIO_SYNC_MS (issue 1569).
strih_lx_program_audio_sync_ms() { strih_box_fact STRIH_PROGRAM_AUDIO_SYNC_MS; }

# _strih_box_dante_leg_addr_ok NAME DEVICES LEG_ADDR [VENUE] [RIG_IP] -> a Dante leg's STRIH_PROGRAM_VBAN_LEG_ADDR is one of
# two forms, never a bare address (a bare IPv4 stays the VBAN-only leg's, the console unicasts VBAN to it, so both
# forms are refused there):
#   * `dhcp:A.B.C.0/24` -- issue 1553 (owner HARD rule 30.11.2026, comments 7288560339 / 7288585461): the subnet the
#     lease and the table-70 rule live in, never a host;
#   * `static:A.B.C.D/24` -- issue 1584 (owner 9.12.2026, comment 7561943431: the SNV PCs take a static address in
#     the OS on both legs, so the rig survives a router / DHCP outage). SNV only (VENUE `snv`): PP stays DHCP.
#     A.B.C.D is a host of its /24 (1..254), ASCII digits, no leading zero, and neither the rig address RIG_IP
#     (STRIH_IP) nor a host of its /24 (the bare VBAN-leg address's rule, issue 1584 review).
# rc 1 + one stderr line.
_strih_box_dante_leg_addr_ok() {
  local name="$1" dev="$2" la="$3" venue="${4-}" rig="${5-}" sub="${3#dhcp:}"
  if [ "$dev" = none ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}': dhcp: / static: are a Dante leg's (STRIH_DANTE_DEVICES); a VBAN-only leg keeps the fixed IPv4 the console sends to (issue 1553)" >&2
    return 1
  fi
  if [ "${la#static:}" != "$la" ]; then
    _strih_box_static_leg_ok "$name" "$la" "$venue" "$rig"
    return
  fi
  if [ "$sub" = "$la" ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}': a Dante leg is DHCP (owner 30.11.2026, issue 1553) or, on SNV, static:<A.B.C.D>/24 (owner 9.12.2026, issue 1584), never a bare address -- write dhcp:<A.B.C>.0/24 or static:<A.B.C.D>/24" >&2
    return 1
  fi
  if [[ ! "$sub" =~ ^(.+)\.0/24$ ]] || ! _strih_box_ipv4 "${BASH_REMATCH[1]}.0"; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}' must be dhcp:<A.B.C>.0/24 (the Dante leg's DHCP subnet, issue 1553)" >&2
    return 1
  fi
}

# _strih_box_static_leg_ok NAME LEG_ADDR VENUE [RIG_IP] -> rc 0 iff LEG_ADDR is `static:A.B.C.D/24` on an `snv` box (issue
# 1584): four octets of ASCII digits (spelled out, never a locale range: ci-testing-gotchas.md), no leading zero,
# each <= 255, the host part 1..254, the prefix exactly 24 (the leg's route lives in table 70 as one /24). rc 1 +
# one stderr line otherwise.
_strih_box_static_leg_ok() {
  local name="$1" la="$2" venue="${3-}" rig="${4-}" a o n=0 LC_ALL=C
  local oct='(0|[123456789][0123456789]{0,2})'
  if [ "$venue" != snv ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}': static: is for the SNV boxes only (owner 9.12.2026, issue 1584); venue '${venue}' keeps dhcp:<A.B.C>.0/24" >&2
    return 1
  fi
  a="${la#static:}"
  if [[ ! "$a" =~ ^${oct}\.${oct}\.${oct}\.${oct}/24$ ]]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}' must be static:<A.B.C.D>/24 (ASCII digits, no leading zero; issue 1584)" >&2
    return 1
  fi
  a="${a%/24}"
  for o in ${a//./ }; do
    n=$((n + 1))
    if [ "$o" -gt 255 ]; then
      echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}': octet ${o} is over 255 (issue 1584)" >&2
      return 1
    fi
  done
  if [ "$n" -ne 4 ] || [ "${a##*.}" -lt 1 ] || [ "${a##*.}" -gt 254 ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}': the address must be a host of its /24 (1..254, issue 1584)" >&2
    return 1
  fi
  # the leg's address is never the rig's: the table-70 rule `from <addr>` would claim the box's rig traffic
  if [ -n "$rig" ] && [ "$a" = "$rig" ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}' must not be the rig address STRIH_IP (${rig}) (issue 1584)" >&2
    return 1
  fi
  if [ -n "$rig" ] && [ "${a%.*}" = "${rig%.*}" ]; then
    echo "strih-box ${name}: STRIH_PROGRAM_VBAN_LEG_ADDR '${la}' must not be in the rig address's /24 (STRIH_IP ${rig}): the leg is another network (issue 1584)" >&2
    return 1
  fi
}
