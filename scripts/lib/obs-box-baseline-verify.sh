#!/bin/bash
# airuleset:script-ok source-only lib -- the sourcing verify script owns strict mode; the gather is a read-only fact dump that must never abort mid-way
# obs-box-baseline-verify.sh (issue 1357) -- the ONE grader for the shared OBS-box appliance baseline.
#
# scripts/lib/obs-box-baseline.sh provisions every baseline item on every Linux OBS box; this lib grades
# every one of them, and BOTH acceptance gates call it: verify-imag.sh (runs on dev1, reads the box over
# ssh) and verify-strih.sh (runs on the box). So it is split the way scripts/lib/imag-power-envelope.sh
# is: a GATHER snippet (read-only bash text the caller runs on the box -- locally or over ssh -- that
# prints `key=value` facts) and a PURE verdict over those facts. A box missing ANY item FAILS its verify.
#
#   obs_box_baseline_gather_snippet BOX DESKTOP_USER OBS_UNIT -> the gather bash text
#   obs_box_baseline_gather_cmd     BOX DESKTOP_USER OBS_UNIT -> `bash -c <quoted snippet>` (ssh-ready)
#   obs_box_baseline_verdict        (stdin: the facts)        -> `item|OK|detail` / `item|FAIL|detail`
#                                                                lines, rc 1 when any item FAILs
#
# Items (the obs-box-baseline.sh functions they grade): timezone (the rig time zone from
# scripts/lib/rig-timezone.sh, read off the /etc/localtime link, issue 1415), net (network tuning), perf (governor +
# <BOX>-maxperf persistence), cstate (the PM QoS idle wake-up latency bound: the holder unit + no state
# deeper than the bound entered over a 1 s sample), nosleep, boot (boot safety net), kernel (preempt=full low-latency),
# affinity (AFFINITY-ONLY core reservation, no kernel isolcpus/nohz_full), rtprio (no retired
# render-tick rtprio grant, issue 1357), background (background work off the OBS cores, issue 1387), gpu (PRIME nvidia-primary on
# a dGPU box, the iGPU max-frequency pin otherwise), igpu-sink (no amdgpu Xorg DDX on a dGPU box, so its iGPU
# panel sink runs on modesetting, issue 1418), dejitter (oomd + off-hours + OBS ProcessPriority=High
# + the user-unit masks), crash (no operator crash popup), kiosk (lightdm + openbox installed, autologin
# -> openbox, no GNOME), websocket (python3-websocket for the OBS seeders), brightness (the kiosk
# panel-brightness keys),
# autostart (the openbox autostart contract), power (thermald purged + PL1 envelope units), touchpad,
# swap (a RAM-sized swapfile, active + in fstab, issue 1428), coredump (systemd-coredump capped so a crashing OBS
# never freezes its box, issue 1441), nic-standard (dstack's ONE NIC standard: the pinned standard, checker and
# setter, the obs-box launcher, the udev add rule, and dstack's checker exit 0 on this box, issue 1577).
# Fail-closed: a fact the gather could not read grades FAIL ("unreadable"), never a silent pass.

# (the directory is a pure parameter expansion -- no dirname/cd -- like obs-box-baseline.sh's own)
# shellcheck source=scripts/lib/obs-box-baseline.sh
if [ "${BASH_SOURCE[0]%/*}" != "${BASH_SOURCE[0]}" ]; then . "${BASH_SOURCE[0]%/*}/obs-box-baseline.sh"; else . ./obs-box-baseline.sh; fi

# obs_box_crash_popup_unit_ok ENABLED_STATE ACTIVE_STATE -> 0 iff one crash unit is quiet: its
# `systemctl is-enabled` FIRST line is masked / masked-runtime / disabled / not-found / empty (unit file
# absent) AND its `systemctl is-active` first line is inactive / failed. Anything else (enabled, static,
# an unreadable active state, an unknown token) returns 1 -- fail-closed.
obs_box_crash_popup_unit_ok() {
    local en="${1-}" act="${2-}"
    en="${en%%$'\n'*}"
    act="${act%%$'\n'*}"
    case "$en" in
        masked|masked-runtime|disabled|not-found|'') ;;
        *) return 1 ;;
    esac
    case "$act" in
        inactive|failed) return 0 ;;
        *) return 1 ;;
    esac
}

# obs_box_crash_popup_template_ok ENABLED_STATE -> 0 iff a TEMPLATE crash unit (`name@.service`) is
# blocked: its `systemctl is-enabled` first line is masked / masked-runtime, or not-found / empty (the
# package is absent). `static` (the 26.04 default -- pulled by systemd-coredump's OnSuccess=),
# `disabled` (disable does not stop an OnSuccess= pull) or anything else returns 1. The active state of
# a template name is not meaningful, so it is never graded.
obs_box_crash_popup_template_ok() {
    local en="${1-}"
    en="${en%%$'\n'*}"
    case "$en" in
        masked|masked-runtime|not-found|'') return 0 ;;
        *) return 1 ;;
    esac
}

# obs_box_crash_popup_member_ok UNIT ENABLED_STATE ACTIVE_STATE -> grade one obs_box_crash_popup_units
# member: a template (`*@.service`) by obs_box_crash_popup_template_ok (is-enabled only), any other unit
# by obs_box_crash_popup_unit_ok (is-enabled AND is-active).
obs_box_crash_popup_member_ok() {
    local unit="${1-}"
    case "$unit" in
        *@.service) obs_box_crash_popup_template_ok "${2-}" ;;
        *)          obs_box_crash_popup_unit_ok "${2-}" "${3-}" ;;
    esac
}

# obs_box_crash_reports_count [DIR] -> the number of regular `*.crash` files in DIR (default /var/crash).
# update-notifier re-raises the popup at login for reports ALREADY there, so the verify callers REPORT
# them; deleting them is a supervisor data action, never provisioning. A missing/unreadable DIR prints
# 0. Always rc 0 (safe as a bare assignment under set -e).
obs_box_crash_reports_count() {
    local dir="${1:-/var/crash}" n=0 f
    for f in "$dir"/*.crash; do
        if [ -f "$f" ]; then n=$((n + 1)); fi
    done
    printf '%s' "$n"
}

# obs_box_governor_ok GOVERNORS -> 0 iff the space/newline-separated per-core scaling_governor values
# are ALL `performance` and there is at least one (an empty/unreadable read is a FAIL, never a pass).
obs_box_governor_ok() {
    local g seen=0
    for g in ${1-}; do
        seen=1
        [ "$g" = performance ] || return 1
    done
    [ "$seen" = 1 ]
}

# obs_box_cmdline_has_word CMDLINE WORD -> 0 iff WORD is a whole whitespace-separated token of CMDLINE
# (`preempt=full` must never match `preempt=full_debug`, `isolcpus` matches `isolcpus=...`).
obs_box_cmdline_has_word() {
    local tok
    for tok in ${1-}; do
        case "$tok" in
            "$2"|"$2="*) return 0 ;;
        esac
    done
    return 1
}

# obs_box_holds_generic_kernel HOLDS -> 0 iff the space-separated `apt-mark showhold` list HOLDS carries
# at least one generic kernel package (linux-image-* / linux-headers-* / linux-generic-hwe-*) -- the
# boot-safety-net pin. An empty list (nothing held, or an unreadable read) returns 1.
obs_box_holds_generic_kernel() {
    local h
    for h in ${1-}; do
        case "$h" in
            linux-image-*|linux-headers-*|linux-generic-hwe-*) return 0 ;;
        esac
    done
    return 1
}

# obs_box_baseline_gather_snippet BOX DESKTOP_USER OBS_UNIT [SESSION] [BG_EXCLUDE] -> read-only bash text that, run ON the box
# as any user (no root needed), prints one `key=value` fact per line for obs_box_baseline_verdict. The
# detectors it needs (obs_box_has_discrete_nvidia, obs_box_crash_popup_units) are embedded from THIS lib
# via `declare -f` -- one source of truth on the provisioning AND the grading side. Every read is `|| true`
# guarded: a missing tool/file yields an empty value, which the verdict grades FAIL (unreadable).
obs_box_baseline_gather_snippet() {
    # issue 1466: SESSION = the lightdm autologin session the kiosk wrote (openbox, imag's only value; a strih
    # box passes its STRIH_DESKTOP, openbox | xfce).
    local box="${1-}" user="${2-}" unit="${3-}" session="${4:-openbox}" bg_exclude="${5:-none}"
    # issue 1425: BG_EXCLUDE = the CPUs kept out of rig-background.slice (a strih box's rig-NIC IRQ CPU), as at install.
    case "$session" in openbox|xfce) ;; *) echo "obs_box_baseline_gather_snippet: SESSION must be openbox or xfce" >&2; return 1 ;; esac
    if [ -z "$box" ] || [ -z "$user" ] || [ -z "$unit" ]; then
        echo "obs_box_baseline_gather_snippet: BOX DESKTOP_USER OBS_UNIT required" >&2
        return 1
    fi
    printf 'BOX=%q\nU=%q\nUNIT=%q\nSESSION=%q\nBG_EXCLUDE=%q\n' "$box" "$user" "$unit" "$session" "$bg_exclude"
    declare -f obs_box_has_discrete_nvidia obs_box_crash_popup_units obs_box_dejitter_user_units \
        obs_box_brightness_helper_text obs_box_backlight_udev_rule obs_box_brightness_keybinds_xml \
        obs_box_cpu_latency_bound_us rig_timezone_read obs_box_amdgpu_ddx_package obs_box_pkg_status \
        obs_box_gpu_ready_wait_path obs_box_gpu_ready_dropin_path obs_box_gpu_ready_wait_text obs_box_gpu_ready_dropin_text \
        obs_box_dsync_ready_dropin_path obs_box_dsync_ready_dropin_text \
        obs_box_cpulist_expand obs_box_cpulist_compress obs_box_background_cpus obs_box_background_smt_shared \
        obs_box_background_slice_name obs_box_background_slice_path obs_box_background_dropin_path \
        obs_box_background_run_path obs_box_background_memory_high obs_box_background_slice_text \
        obs_box_background_dropin_text obs_box_background_run_text \
        obs_box_coredump_size_max obs_box_coredump_dropin_path obs_box_coredump_dropin_text obs_box_coredump_effective
    # issue 1577: the sha256 the box must carry (dstack's three pinned files, read HERE) + dstack's gather
    nic_standard_expected "$(_nic_standard_root)"
    nic_standard_gather_functions
    cat <<'GATHER_EOF'
set +e
HOMEDIR="$(getent passwd "$U" 2>/dev/null | cut -d: -f6)"; [ -n "$HOMEDIR" ] || HOMEDIR="/home/$U"
fexists() { if [ -e "$1" ]; then echo 1; else echo 0; fi; }
first() { head -n1 2>/dev/null | tr -d '\r'; }
pkg() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null; }
echo "timezone=$(rig_timezone_read | first)"
echo "sysctl_conf=$(fexists /etc/sysctl.d/99-network-performance.conf)"
echo "rmem_max=$(sysctl -n net.core.rmem_max 2>/dev/null | first)"
echo "nic_hook=$(if [ -x /etc/networkd-dispatcher/routable.d/optimize-nic ]; then echo 1; else echo 0; fi)"
echo "cpu_perf_unit=$(systemctl is-enabled cpu-performance.service 2>/dev/null | first)"
echo "rc_local_nicstd=$(if [ -x /etc/rc.local ] && grep -qF "$(nic_standard_applier)" /etc/rc.local 2>/dev/null; then echo 1; else echo 0; fi)"
echo "rc_local_active=$(systemctl is-active rc-local.service 2>/dev/null | first)"
nic_standard_gather obs-box
echo "cpufreq_policies=$(ls /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null | wc -l)"
echo "governors=$(cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null | sort -u | tr '\n' ' ' | sed 's/ $//')"
echo "maxperf_active=$(systemctl is-active "${BOX}-maxperf.service" 2>/dev/null | first)"
echo "maxperf_udev=$(fexists "/etc/udev/rules.d/99-${BOX}-maxperf-pm.rules")"
echo "cstate_unit=$(systemctl is-enabled obs-box-cpu-latency.service 2>/dev/null | first)"
echo "cstate_active=$(systemctl is-active obs-box-cpu-latency.service 2>/dev/null | first)"
echo "cstate_bound=$(systemctl show -p Environment --value obs-box-cpu-latency.service 2>/dev/null | tr ' ' '\n' | sed -n 's/^OBS_BOX_CPU_LATENCY_US=//p' | first)"
# The kernel EFFECT of the bound, readable by any user (the request itself sits behind the root-only
# /dev/cpu_dma_latency, and a PM QoS request never marks a state disabled): the usage counters of every
# cpuidle state whose exit latency exceeds the baseline bound must not advance over a 1 s sample.
# _cs_sum prints "<states read> <usage sum of the deeper states>" (sum `x` when such a counter is unreadable).
# A CPU hot-(un)plugged between the two reads changes the summed set, so the delta can move either way;
# that grades FAIL (never a false pass) and a re-run clears it.
_cs_root=/sys/devices/system/cpu
_cs_bound="$(obs_box_cpu_latency_bound_us)"
_cs_sum() {
    local s l u n=0 sum=0
    for s in "$_cs_root"/cpu[0-9]*/cpuidle/state[0-9]*; do
        l="$(cat "$s/latency" 2>/dev/null)"
        case "$l" in ''|*[!0-9]*) continue ;; esac
        n=$((n + 1))
        [ "$l" -gt "$_cs_bound" ] || continue
        u="$(cat "$s/usage" 2>/dev/null)"
        case "$u" in ''|*[!0-9]*) echo "$n x"; return ;; esac
        sum=$((sum + u))
    done
    echo "$n $sum"
}
_cs_deep=""
for _cs_s in "$_cs_root"/cpu0/cpuidle/state[0-9]*; do
    _cs_l="$(cat "$_cs_s/latency" 2>/dev/null)"
    case "$_cs_l" in ''|*[!0-9]*) continue ;; esac
    if [ "$_cs_l" -gt "$_cs_bound" ]; then _cs_deep="${_cs_deep}${_cs_deep:+ }$(cat "$_cs_s/name" 2>/dev/null):${_cs_l}us"; fi
done
read -r _ _cs_a <<<"$(_cs_sum)"
sleep 1
read -r _cs_n _cs_b <<<"$(_cs_sum)"
echo "cstate_states=${_cs_n}"
echo "cpuidle_driver=$(cat "$_cs_root/cpuidle/current_driver" 2>/dev/null | first)"
echo "cstate_deep=${_cs_deep}"
echo "cstate_deep_delta=$(case "${_cs_a}${_cs_b}" in ''|*[!0-9]*) ;; *) echo $((_cs_b - _cs_a)) ;; esac)"
echo "ppd=$(systemctl is-enabled power-profiles-daemon.service 2>/dev/null | first)"
echo "sleep_target=$(systemctl is-enabled sleep.target 2>/dev/null | first)"
echo "logind_nosleep=$(fexists "/etc/systemd/logind.conf.d/99-${BOX}-no-sleep.conf")"
echo "logind_powerkey=$(fexists /etc/systemd/logind.conf.d/99-production-no-powerkey.conf)"
echo "kernel_lockdown=$(fexists "/etc/apt/apt.conf.d/51${BOX}-kernel-lockdown")"
echo "initrd_hook=$(if [ -x /etc/kernel/postinst.d/zz-camera-box-initrd-guarantee ]; then echo 1; else echo 0; fi)"
echo "holds=$(apt-mark showhold 2>/dev/null | tr '\n' ' ' | sed 's/ $//')"
echo "cmdline=$( { first < /proc/cmdline; } 2>/dev/null)"
echo "lowlatency_cfg=$(if grep -qw 'preempt=full' /etc/default/grub.d/99-lowlatency.cfg 2>/dev/null; then echo 1; else echo 0; fi)"
echo "isolated_cpus=$( { first < "/etc/${BOX}-isolated-cpus.conf"; } 2>/dev/null)"
echo "rtprio_grants=$(ls -1 /etc/security/limits.d/95-*-genlock-rtprio.conf 2>/dev/null | tr '\n' ' ' | sed 's/ $//')"
_op="$(pgrep -xo obs 2>/dev/null)"
echo "obs_running=$(if ! command -v pgrep >/dev/null 2>&1; then :; elif [ -n "$_op" ]; then echo 1; else echo 0; fi)"
echo "obs_rtprio_limit=$(if [ -n "$_op" ]; then awk '/^Max realtime priority/{print $4; exit}' "/proc/${_op}/limits" 2>/dev/null; fi)"
# issue 1387: background work off the OBS cores. The slice file and the runner byte-identical to their
# renderers, the runner allowed by sudo for the desktop user, the fbagent drop-in when fbagent exists,
# every running restic / fbagent inside the fence, OBS's own live mask outside it, no SMT pair shared.
_bg_online="$( { first < /sys/devices/system/cpu/online; } 2>/dev/null)"
_bg_obs="$( { first < "/etc/${BOX}-isolated-cpus.conf"; } 2>/dev/null)"
_bg_cpus="$(obs_box_background_cpus "$_bg_online" "$_bg_obs" "$BG_EXCLUDE" 2>/dev/null)"
_bg_slice="$(obs_box_background_slice_name)"
_bg_run="$(obs_box_background_run_path)"
echo "bg_online=${_bg_online}"
echo "bg_obs_conf=${_bg_obs}"
echo "bg_exclude=${BG_EXCLUDE}"
echo "bg_loaded=$(systemctl show -p LoadState --value "$_bg_slice" 2>/dev/null | first)"
echo "bg_allowed=$(systemctl show -p AllowedCPUs --value "$_bg_slice" 2>/dev/null | first | tr ' ' ',')"
echo "bg_enabled=$(systemctl is-enabled "$_bg_slice" 2>/dev/null | first)"
echo "bg_obs_running=$(if ! command -v pgrep >/dev/null 2>&1; then :; elif [ -n "$_op" ]; then echo 1; else echo 0; fi)"
echo "bg_file=$(if [ -n "$_bg_cpus" ] && cmp -s "$(obs_box_background_slice_path)" <(obs_box_background_slice_text "$_bg_cpus"); then echo 1; else echo 0; fi)"
echo "bg_helper=$(if [ -x "$_bg_run" ] && cmp -s "$_bg_run" <(obs_box_background_run_text); then echo 1; else echo 0; fi)"
echo "bg_sudo=$(if [ "$(id -u 2>/dev/null)" = 0 ]; then sudo -n -U "$U" -l "$_bg_run" >/dev/null 2>&1; else sudo -n -l "$_bg_run" >/dev/null 2>&1; fi && echo 1 || echo 0)"
echo "bg_fbagent=$(if ! command -v systemctl >/dev/null 2>&1; then :; elif [ -n "$(systemctl list-unit-files --no-legend 'fbagent@*' 2>/dev/null)" ]; then echo 1; else echo 0; fi)"
echo "bg_dropin=$(if cmp -s "$(obs_box_background_dropin_path)" <(obs_box_background_dropin_text); then echo 1; else echo 0; fi)"
echo "bg_pgrep=$(if command -v pgrep >/dev/null 2>&1; then echo 1; else echo 0; fi)"
_bg_procs=""
for _bg_c in restic fbagent; do
    for _bg_p in $(pgrep -x "$_bg_c" 2>/dev/null); do
        _bg_m="$(awk '/^Cpus_allowed_list:/{print $2; exit}' "/proc/${_bg_p}/status" 2>/dev/null)"
        if [ -d "/proc/${_bg_p}" ]; then _bg_procs="${_bg_procs}${_bg_procs:+ }${_bg_c}:${_bg_p}:${_bg_m:-unread}"; fi
    done
done
echo "bg_procs=${_bg_procs}"
echo "bg_obs_mask=$(if [ -n "$_op" ]; then awk '/^Cpus_allowed_list:/{print $2; exit}' "/proc/${_op}/status" 2>/dev/null; fi)"
echo "bg_smt_shared=$(if [ -z "$_bg_cpus" ]; then echo unread; else
    for _bg_f in /sys/devices/system/cpu/cpu[0-9]*/topology/thread_siblings_list; do
        _bg_n="${_bg_f#/sys/devices/system/cpu/cpu}"; printf '%s %s\n' "${_bg_n%%/*}" "$(cat "$_bg_f" 2>/dev/null)"
    done | obs_box_background_smt_shared "$_bg_cpus" "$_bg_obs"
fi)"
echo "bg_cgroup_cpus=$( { first < "/sys/fs/cgroup/${_bg_slice}/cpuset.cpus.effective"; } 2>/dev/null)"
echo "bg_iosched=$(cat /sys/block/nvme*/queue/scheduler 2>/dev/null | sort -u | tr '\n' ' ' | sed 's/ $//')"
echo "dgpu=$(if lspci -nn 2>/dev/null | obs_box_has_discrete_nvidia; then echo 1; else echo 0; fi)"
echo "prime=$(prime-select query 2>/dev/null | first)"
echo "display_gpus=$(lspci -nn 2>/dev/null | grep -Eic '(vga compatible controller|3d controller|display controller)')"
echo "igpu_unit=$(systemctl is-enabled "${BOX}-igpu-maxperf.service" 2>/dev/null | first)"
echo "amdgpu_ddx=$(obs_box_pkg_status "$(obs_box_amdgpu_ddx_package)")"
echo "oomd=$(systemctl is-enabled systemd-oomd.service 2>/dev/null | first)"
echo "offhours=$(fexists "/etc/systemd/system/apt-daily-upgrade.timer.d/${BOX}-offhours.conf")"
echo "process_priority=$(if grep -qx 'ProcessPriority=High' "${HOMEDIR}/.config/obs-studio/global.ini" 2>/dev/null; then echo 1; else echo 0; fi)"
_um=0; _ut=0
while IFS= read -r _uu; do
    [ -n "$_uu" ] || continue
    _ut=$((_ut + 1))
    if [ "$(readlink "${HOMEDIR}/.config/systemd/user/${_uu}" 2>/dev/null)" = /dev/null ]; then _um=$((_um + 1)); fi
done < <(obs_box_dejitter_user_units)
echo "user_masked=${_um}/${_ut}"
while IFS= read -r _cu; do
    [ -n "$_cu" ] || continue
    echo "crash_unit=${_cu}|$(systemctl is-enabled "$_cu" 2>/dev/null | first)|$(systemctl is-active "$_cu" 2>/dev/null | first)"
done < <(obs_box_crash_popup_units)
echo "coredump=$(pkg systemd-coredump)"
echo "lightdm=$(pkg lightdm)"
echo "openbox=$(pkg openbox)"
echo "dm=$(readlink -f /etc/systemd/system/display-manager.service 2>/dev/null)"
echo "dm_lightdm=$(readlink -f /lib/systemd/system/lightdm.service 2>/dev/null)"
_al="/etc/lightdm/lightdm.conf.d/50-${BOX}-autologin.conf"
echo "autologin=$(if grep -qxF "autologin-user=${U}" "$_al" 2>/dev/null && grep -qxF "autologin-session=${SESSION}" "$_al" 2>/dev/null; then echo 1; else echo 0; fi)"
# issue 1454: the GPU-ready wait in front of lightdm, byte-identical to the renderers, and this boot's
# Xorg core dumps (an Xorg abort made lightdm fall back to the login screen).
_gw="$(obs_box_gpu_ready_wait_path)"; _gd="$(obs_box_gpu_ready_dropin_path)"
echo "gpu_wait=$(if [ -x "$_gw" ] && cmp -s "$_gw" <(obs_box_gpu_ready_wait_text) && cmp -s "$_gd" <(obs_box_gpu_ready_dropin_text); then echo 1; else echo 0; fi)"
# issue 1483: lightdm ordered after dsync (its Type=notify READY = the boot date placed), byte-identical.
_dd="$(obs_box_dsync_ready_dropin_path)"
echo "dsync_ready=$(if cmp -s "$_dd" <(obs_box_dsync_ready_dropin_text); then echo 1; else echo 0; fi)"
# One per crashed Xorg (systemd-coredump logs "terminated abnormally" and/or "dumped core" per crash). An
# unreadable system journal (no PID 1 line this boot: a user outside adm/systemd-journal) prints empty,
# never 0.
echo "x_core=$(if [ -n "$(journalctl -b -q --no-pager -o cat -n 1 _PID=1 2>/dev/null)" ]; then
    journalctl -b -q --no-pager -o cat -t systemd-coredump 2>/dev/null \
        | grep -oE 'Process [0-9]+ \(Xorg\) of user [0-9]+ (terminated abnormally|dumped core)' \
        | grep -oE '^Process [0-9]+' | sort -u | wc -l
fi)"
# issue 1424: why the last X start aborted = the first error of the previous X log, when that log ends in an
# abort (the missing boot-time DRM node is in every log here, so it is never the reason).
_xo="${OBS_BOX_XORG_OLD_LOG:-/var/log/Xorg.0.log.old}"
echo "x_abort=$(if grep -aq "Server terminated with error" "$_xo" 2>/dev/null; then
    LC_ALL=C sed -nE "s/^\[ *[0-9.]+\] \(EE\) (.*[^ ]) *$/\1/p" "$_xo" | grep -avF "open /dev/dri/" | head -n 1
fi)"
echo "gdm3=$(pkg gdm3)"
echo "gnome_shell=$(pkg gnome-shell)"
echo "pyws=$(pkg python3-websocket)"
echo "pyws_import=$(if python3 -c 'from websocket import create_connection' >/dev/null 2>&1; then echo 1; else echo 0; fi)"
_bh=/usr/local/bin/obs-box-brightness
echo "brightness_helper=$(if [ -x "$_bh" ] && [ -n "$(obs_box_brightness_helper_text)" ] && cmp -s "$_bh" <(obs_box_brightness_helper_text); then echo 1; else echo 0; fi)"
_br=/etc/udev/rules.d/90-obs-box-backlight.rules
echo "brightness_rule=$(if [ -n "$(obs_box_backlight_udev_rule)" ] && cmp -s "$_br" <(obs_box_backlight_udev_rule); then echo 1; else echo 0; fi)"
_rcx="${HOMEDIR}/.config/openbox/rc.xml"; [ -f "$_rcx" ] || _rcx=/etc/xdg/openbox/rc.xml
_bk_want=0; _bk_have=0
while IFS= read -r _kl; do
    _kl="${_kl#"${_kl%%[![:space:]]*}"}"
    case "$_kl" in
        '<keybind'*)
            _bk_want=$((_bk_want + 1))
            if grep -qF -- "$_kl" "$_rcx" 2>/dev/null; then _bk_have=$((_bk_have + 1)); fi
            ;;
    esac
done < <(obs_box_brightness_keybinds_xml)
echo "brightness_keys=$(if [ "$_bk_want" -ge 1 ] && [ "$_bk_have" = "$_bk_want" ]; then echo 1; else echo 0; fi)"
echo "brightness_group=$(case " $(id -nG "$U" 2>/dev/null) " in *" video "*) echo 1 ;; *) echo 0 ;; esac)"
_as="${HOMEDIR}/.config/openbox/autostart"
echo "autostart_exec=$(if [ -x "$_as" ]; then echo 1; else echo 0; fi)"
echo "autostart_xset=$(if grep -qF 'xset s off -dpms s noblank' "$_as" 2>/dev/null; then echo 1; else echo 0; fi)"
echo "autostart_sentinel=$(if grep -qF '.config/obs-studio/.sentinel' "$_as" 2>/dev/null; then echo 1; else echo 0; fi)"
echo "autostart_unit=$(if grep -qF "systemctl --user start ${UNIT}" "$_as" 2>/dev/null; then echo 1; else echo 0; fi)"
echo "thermald=$(pkg thermald)"
echo "pe_unit=$(systemctl is-enabled imag-power-envelope.service 2>/dev/null | first)"
echo "pe_guard=$(systemctl is-enabled imag-power-envelope-guard.timer 2>/dev/null | first)"
echo "touchpad=$(_tp=/etc/X11/xorg.conf.d/30-touchpad-tap.conf; if grep -qF 'Option "Tapping" "on"' "$_tp" 2>/dev/null && grep -qF 'Option "ScrollPixelDistance" "15"' "$_tp" 2>/dev/null && grep -qF 'Option "AccelSpeed" "0.3"' "$_tp" 2>/dev/null; then echo 1; else echo 0; fi)"
echo "swap_bytes=$(swapon --show=SIZE --bytes --noheadings 2>/dev/null | awk '{s += $1} END {print s + 0}')"
echo "mem_bytes=$(awk '/^MemTotal:/{print $2 * 1024; exit}' /proc/meminfo 2>/dev/null)"
echo "swap_fstab=$(grep -cE '^[^#[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+swap[[:space:]]' /etc/fstab 2>/dev/null)"
# issue 1441: the coredump bound -- the drop-in byte-identical to its renderer, and what systemd will
# really use (the cat-config merge; an unreadable merge prints nothing)
echo "coredump_dropin=$(if cmp -s "$(obs_box_coredump_dropin_path)" <(obs_box_coredump_dropin_text); then echo 1; else echo 0; fi)"
echo "coredump_effective=$(systemd-analyze cat-config systemd/coredump.conf 2>/dev/null | obs_box_coredump_effective)"
echo "gather_done=1"
GATHER_EOF
}

# obs_box_baseline_gather_cmd BOX DESKTOP_USER OBS_UNIT -> `bash -c <%q-quoted snippet>`: one command
# string a caller hands to ssh (verify-imag.sh) or runs locally (verify-strih.sh), so both run the
# identical gather under bash regardless of the remote login shell.
obs_box_baseline_gather_cmd() {
    local snippet
    snippet="$(obs_box_baseline_gather_snippet "$@")" || return 1
    printf 'bash -c %q\n' "$snippet"
}

# _obs_box_fact KEY FACTS -> the value of the LAST `KEY=` line in FACTS (empty when absent).
_obs_box_fact() {
    local key="$1" line val=""
    while IFS= read -r line; do
        case "$line" in "${key}="*) val="${line#"${key}="}" ;; esac
    done <<<"${2-}"
    printf '%s' "$val"
}

# obs_box_baseline_verdict (stdin: the gather facts) -> one `item|OK|detail` or `item|FAIL|detail` line
# per baseline item, in provisioning order; rc 0 iff every item is OK. A gather that never completed
# (no `gather_done=1`: ssh died, snippet aborted) FAILS every item as unreadable -- never a pass.
obs_box_baseline_verdict() {
    local facts fails=0 v
    facts="$(cat)"
    _obs_box_item() {  # _obs_box_item NAME OK(0|1) DETAIL
        if [ "$2" = 1 ]; then printf '%s|OK|%s\n' "$1" "$3"; else printf '%s|FAIL|%s\n' "$1" "$3"; fails=$((fails + 1)); fi
    }
    _obs_box_f() { _obs_box_fact "$1" "$facts"; }
    if [ "$(_obs_box_f gather_done)" != 1 ]; then
        for v in timezone net perf cstate nosleep boot kernel affinity rtprio background gpu igpu-sink dejitter crash kiosk websocket brightness autostart power touchpad swap coredump nic-standard; do
            _obs_box_item "$v" 0 "unreadable (the baseline gather did not complete)"
        done
        return 1
    fi
    local ok tz_verdict why
    # timezone -- issue 1415: the box runs the rig time zone, read off the /etc/localtime link (never
    # timedatectl, whose read-back lies on a read-only root); graded by the ONE rig-timezone.sh verdict.
    # Set by setup step 1 (obs_box_timezone).
    ok=0; tz_verdict="$(rig_timezone_verdict "$(_obs_box_f timezone)")" && ok=1
    _obs_box_item timezone "$ok" "/etc/localtime -> '$(_obs_box_f timezone)' (rig zone ${RIG_TIMEZONE}): ${tz_verdict} -- setup step 1 sets it (obs_box_timezone)"
    # net -- sysctl drop-in present AND live, the NIC-standard dispatcher hook installed
    ok=0; [ "$(_obs_box_f sysctl_conf)" = 1 ] && [ "$(_obs_box_f rmem_max)" = 134217728 ] && [ "$(_obs_box_f nic_hook)" = 1 ] && ok=1
    _obs_box_item net "$ok" "sysctl_conf=$(_obs_box_f sysctl_conf) rmem_max=$(_obs_box_f rmem_max) nic_hook=$(_obs_box_f nic_hook)"
    # perf -- cpu-performance.service enabled, every core performance, the rc.local boot hook (dstack's NIC standard),
    # maxperf unit active + udev rule, power-profiles-daemon masked or absent (it resets the governor).
    # Whether rc-local.service ran it this boot is REPORTED (a release
    # without the rc-local generator never runs it; the udev add rule still covers every NIC).
    # issue 1412: a box with NO cpufreq driver (cpufreq_policies=0, the firmware runs the cores) has no
    # governor or governor unit to grade; an unreadable count stays strict.
    local gov_ok=0
    if [ "$(_obs_box_f cpufreq_policies)" = 0 ]; then gov_ok=1
    elif [ "$(_obs_box_f cpu_perf_unit)" = enabled ] && obs_box_governor_ok "$(_obs_box_f governors)"; then gov_ok=1; fi
    ok=0; [ "$gov_ok" = 1 ] \
        && [ "$(_obs_box_f rc_local_nicstd)" = 1 ] \
        && [ "$(_obs_box_f maxperf_active)" = active ] && [ "$(_obs_box_f maxperf_udev)" = 1 ] \
        && case "$(_obs_box_f ppd)" in masked|masked-runtime|not-found|'') true ;; *) false ;; esac && ok=1
    _obs_box_item perf "$ok" "cpu-performance=$(_obs_box_f cpu_perf_unit) cpufreq-policies=$(_obs_box_f cpufreq_policies) governors=[$(_obs_box_f governors)] rc.local-nic-standard=$(_obs_box_f rc_local_nicstd) rc-local.service=$(_obs_box_f rc_local_active) maxperf=$(_obs_box_f maxperf_active) udev=$(_obs_box_f maxperf_udev) power-profiles-daemon=$(_obs_box_f ppd)"
    # cstate -- the PM QoS idle wake-up latency bound (issue 1357): obs-box-cpu-latency.service enabled +
    # active with the baseline bound configured, at least one cpuidle state readable, and no state whose
    # exit latency exceeds the bound entered during the gather's 1 s sample (the kernel honours the held
    # request; a box with no deeper state trivially passes that part). Issue 1412: a box with NO cpuidle driver
    # (current_driver none, no states: strih-pp with C-states off in the BIOS) enters no deep state at all
    local cs_delta cs_states cs_bound
    cs_delta="$(_obs_box_f cstate_deep_delta)"
    cs_states="$(_obs_box_f cstate_states)"
    cs_bound="$(_obs_box_f cstate_bound)"
    ok=0; [ "$(_obs_box_f cstate_unit)" = enabled ] && [ "$(_obs_box_f cstate_active)" = active ] \
        && [ "$cs_bound" = "$(obs_box_cpu_latency_bound_us)" ] \
        && { { [[ "$cs_states" =~ ^[1-9][0-9]*$ ]] && [ "$cs_delta" = 0 ]; } \
            || { [ "$cs_states" = 0 ] && [ "$(_obs_box_f cpuidle_driver)" = none ]; }; } && ok=1
    _obs_box_item cstate "$ok" "obs-box-cpu-latency.service=$(_obs_box_f cstate_unit)/$(_obs_box_f cstate_active) bound=${cs_bound:-unset} us (baseline $(obs_box_cpu_latency_bound_us) us) cpuidle-states=${cs_states:-unreadable} deeper-than-bound=[$(_obs_box_f cstate_deep)] entries-in-1s=${cs_delta:-unreadable}"
    # nosleep -- sleep.target masked + both logind drop-ins
    ok=0; [ "$(_obs_box_f sleep_target)" = masked ] && [ "$(_obs_box_f logind_nosleep)" = 1 ] && [ "$(_obs_box_f logind_powerkey)" = 1 ] && ok=1
    _obs_box_item nosleep "$ok" "sleep.target=$(_obs_box_f sleep_target) no-sleep.conf=$(_obs_box_f logind_nosleep) no-powerkey.conf=$(_obs_box_f logind_powerkey)"
    # boot -- kernel lockdown + initrd-guarantee hook + at least one generic kernel package apt-held
    ok=0; [ "$(_obs_box_f kernel_lockdown)" = 1 ] && [ "$(_obs_box_f initrd_hook)" = 1 ] \
        && obs_box_holds_generic_kernel "$(_obs_box_f holds)" && ok=1
    _obs_box_item boot "$ok" "kernel-lockdown=$(_obs_box_f kernel_lockdown) initrd-hook=$(_obs_box_f initrd_hook) kernel-held=$(obs_box_holds_generic_kernel "$(_obs_box_f holds)" && echo yes || echo no)"
    # kernel -- preempt=full on the RUNNING cmdline + the lowlatency config drop-in + its package held
    ok=0; obs_box_cmdline_has_word "$(_obs_box_f cmdline)" preempt=full && [ "$(_obs_box_f lowlatency_cfg)" = 1 ] \
        && obs_box_cmdline_has_word "$(_obs_box_f holds)" lowlatency-kernel && ok=1
    _obs_box_item kernel "$ok" "preempt=full running=$(obs_box_cmdline_has_word "$(_obs_box_f cmdline)" preempt=full && echo yes || echo no) lowlatency.cfg=$(_obs_box_f lowlatency_cfg) lowlatency-kernel held=$(obs_box_cmdline_has_word "$(_obs_box_f holds)" lowlatency-kernel && echo yes || echo no)"
    # affinity -- a persisted OBS cpulist AND no kernel isolation (#842: isolcpus/nohz_full is the regression)
    ok=0; [[ "$(_obs_box_f isolated_cpus)" =~ ^[0-9][0-9,-]*$ ]] && ! obs_box_cmdline_has_word "$(_obs_box_f cmdline)" isolcpus \
        && ! obs_box_cmdline_has_word "$(_obs_box_f cmdline)" nohz_full && ok=1
    _obs_box_item affinity "$ok" "isolated-cpus=[$(_obs_box_f isolated_cpus)] kernel-isolation=$( { obs_box_cmdline_has_word "$(_obs_box_f cmdline)" isolcpus || obs_box_cmdline_has_word "$(_obs_box_f cmdline)" nohz_full; } && echo PRESENT || echo none)"
    # rtprio -- no retired render-tick rtprio grant (issue 1357: the pin serves only isolated cores, which the
    # affinity row forbids, and a grant re-opens the SCHED_FIFO starvation class; obs_box_rtprio_off removes it)
    # (the running OBS keeps a removed grant's limit until it restarts in a fresh session, so its live
    # soft limit counts too; no OBS running = nothing to grade there; a running OBS whose limit could
    # not be read, or no pgrep to tell, FAILs -- unreadable is never a pass)
    local rl orun live_ok=0
    rl="$(_obs_box_f obs_rtprio_limit)"
    orun="$(_obs_box_f obs_running)"
    case "$orun" in
        0) live_ok=1 ;;
        1) [ "$rl" = 0 ] && live_ok=1 ;;
    esac
    ok=0; [ -z "$(_obs_box_f rtprio_grants)" ] && [ "$live_ok" = 1 ] && ok=1
    _obs_box_item rtprio "$ok" "genlock rtprio grants=[$(_obs_box_f rtprio_grants)] OBS running=${orun:-unreadable} realtime limit=${rl:-unreadable}"
    # background -- issue 1387: background work off the OBS cores (obs_box_background_slice); the grade is
    # pure and fail-closed (scripts/lib/obs-box-background.sh)
    local bg_detail
    ok=0; bg_detail="$(obs_box_background_grade "$(_obs_box_f bg_online)" "$(_obs_box_f bg_obs_conf)" "$(_obs_box_f bg_loaded)" \
        "$(_obs_box_f bg_allowed)" "$(_obs_box_f bg_file)" "$(_obs_box_f bg_helper)" "$(_obs_box_f bg_sudo)" "$(_obs_box_f bg_fbagent)" \
        "$(_obs_box_f bg_dropin)" "$(_obs_box_f bg_pgrep)" "$(_obs_box_f bg_procs)" "$(_obs_box_f bg_obs_running)" "$(_obs_box_f bg_obs_mask)" \
        "$(_obs_box_f bg_smt_shared)" "$(_obs_box_f bg_cgroup_cpus)" "$(_obs_box_f bg_iosched)" "$(_obs_box_f bg_enabled)" \
        "$(_obs_box_f bg_exclude)")" && ok=1
    _obs_box_item background "$ok" "$bg_detail"
    # gpu -- a dGPU box renders NVIDIA-primary (PRIME); an iGPU-only box has nothing to select
    if [ "$(_obs_box_f dgpu)" = 1 ]; then
        # issue 1412: with the NVIDIA as the ONLY display adapter (strih-pp, a desktop) there is no PRIME
        # pair; prime-select nvidia answers "no integrated GPU detected" and the query stays on-demand.
        ok=0; { [ "$(_obs_box_f prime)" = nvidia ] || [ "$(_obs_box_f display_gpus)" = 1 ]; } && ok=1
        _obs_box_item gpu "$ok" "discrete NVIDIA present, prime-select=$(_obs_box_f prime) display-adapters=$(_obs_box_f display_gpus)"
    else
        ok=0; [ "$(_obs_box_f igpu_unit)" = enabled ] && ok=1
        _obs_box_item gpu "$ok" "no discrete NVIDIA GPU: the iGPU max-frequency pin unit=$(_obs_box_f igpu_unit)"
    fi
    # igpu-sink -- issue 1418: no amdgpu Xorg DDX on a dGPU box. Its package's own 10-amdgpu.conf puts the
    # reverse-PRIME iGPU panel sink on amdgpu (it beats any OutputClass), and that sink froze the strih-snv
    # panel 11/12.10.2026; the Intel notebook ran the sink on modesetting and was stable.
    if [ "$(_obs_box_f dgpu)" = 1 ]; then
        v="$(_obs_box_f amdgpu_ddx)"
        if [ -z "$v" ]; then
            _obs_box_item igpu-sink 0 "discrete NVIDIA box: the $(obs_box_amdgpu_ddx_package) status is unread (dpkg-query failed) -- cannot tell whether the amdgpu DDX drives the iGPU panel sink"
        elif obs_box_pkg_status_absent "$v"; then
            _obs_box_item igpu-sink 1 "discrete NVIDIA box: $(obs_box_amdgpu_ddx_package) not installed (status=${v}) -- the iGPU panel sink runs on modesetting"
        else
            _obs_box_item igpu-sink 0 "discrete NVIDIA box: $(obs_box_amdgpu_ddx_package) is on the box (status=${v}) -- its 10-amdgpu.conf puts the iGPU panel sink on the amdgpu DDX (the strih-snv freeze 11/12.10.2026), no OutputClass overrides it; setup removes it, then restart X"
        fi
    else
        _obs_box_item igpu-sink 1 "no discrete NVIDIA GPU: no reverse-PRIME panel sink to pin"
    fi
    # dejitter -- systemd-oomd masked, the apt-daily-upgrade off-hours pin, OBS ProcessPriority=High and
    # every obs_box_dejitter_user_units member masked for the desktop user
    local um
    um="$(_obs_box_f user_masked)"
    ok=0; [ "$(_obs_box_f oomd)" = masked ] && [ "$(_obs_box_f offhours)" = 1 ] && [ "$(_obs_box_f process_priority)" = 1 ] \
        && [[ "$um" =~ ^([1-9][0-9]*)/([0-9]+)$ ]] && [ "${BASH_REMATCH[1]}" = "${BASH_REMATCH[2]}" ] && ok=1
    _obs_box_item dejitter "$ok" "systemd-oomd=$(_obs_box_f oomd) apt-daily off-hours=$(_obs_box_f offhours) ProcessPriority=High:$(_obs_box_f process_priority) user units masked=${um:-?}"
    # crash -- every crash-popup unit quiet + systemd-coredump installed
    local line unit en act bad="" seen=0
    while IFS= read -r line; do
        case "$line" in crash_unit=*) ;; *) continue ;; esac
        seen=$((seen + 1))
        line="${line#crash_unit=}"
        IFS='|' read -r unit en act <<<"$line"
        obs_box_crash_popup_member_ok "$unit" "$en" "$act" || bad="${bad}${bad:+ }${unit}(${en:-?}/${act:-?})"
    done <<<"$facts"
    ok=0; [ "$seen" -ge 3 ] && [ -z "$bad" ] && [ "$(_obs_box_f coredump)" = "install ok installed" ] && ok=1
    _obs_box_item crash "$ok" "live crash units: ${bad:-none} (graded ${seen}); systemd-coredump='$(_obs_box_f coredump)'"
    # kiosk -- lightdm + openbox installed, DM is lightdm, autologin -> openbox for the desktop user,
    # no gdm3 / gnome-shell
    ok=0; [ "$(_obs_box_f lightdm)" = "install ok installed" ] && [ "$(_obs_box_f openbox)" = "install ok installed" ] \
        && [ -n "$(_obs_box_f dm)" ] && [ "$(_obs_box_f dm)" = "$(_obs_box_f dm_lightdm)" ] && [ "$(_obs_box_f autologin)" = 1 ] \
        && [ "$(_obs_box_f gdm3)" != "install ok installed" ] && [ "$(_obs_box_f gnome_shell)" != "install ok installed" ] \
        && [ "$(_obs_box_f gpu_wait)" = 1 ] && [ "$(_obs_box_f dsync_ready)" = 1 ] && [ "$(_obs_box_f x_core)" = 0 ] && ok=1
    why=""
    case "$(_obs_box_f x_core)" in '' | 0) ;; *)
        why="$(_obs_box_f x_abort)"; why=" last X start abort: ${why:-no reason in the log}" ;;
    esac
    _obs_box_item kiosk "$ok" "lightdm='$(_obs_box_f lightdm)' openbox='$(_obs_box_f openbox)' display-manager=$(_obs_box_f dm) autologin->session=$(_obs_box_f autologin) gdm3='$(_obs_box_f gdm3)' gnome-shell='$(_obs_box_f gnome_shell)' gpu-ready wait installed=$(_obs_box_f gpu_wait) dsync-ready order installed=$(_obs_box_f dsync_ready) Xorg core dumps this boot=$(_obs_box_f x_core)${why}"
    # websocket -- python3-websocket installed AND importable by the system python3 (issue 1361): the
    # strih/imag OBS launchers run a websocket scene seeder and strih-obs-start.sh refuses to start OBS
    # without it
    ok=0; [ "$(_obs_box_f pyws)" = "install ok installed" ] && [ "$(_obs_box_f pyws_import)" = 1 ] && ok=1
    _obs_box_item websocket "$ok" "python3-websocket='$(_obs_box_f pyws)' importable=$(_obs_box_f pyws_import)"
    # brightness -- the kiosk panel-brightness facet (issue 1357): the helper executable AND identical to
    # its renderer, the backlight udev rule identical to its renderer, every keybind line of the renderer in
    # the rc.xml openbox loads (the user's, else the stock one; zero renderer lines is a FAIL, never a pass),
    # the desktop user in `video`
    ok=0; [ "$(_obs_box_f brightness_helper)" = 1 ] && [ "$(_obs_box_f brightness_rule)" = 1 ] \
        && [ "$(_obs_box_f brightness_keys)" = 1 ] && [ "$(_obs_box_f brightness_group)" = 1 ] && ok=1
    _obs_box_item brightness "$ok" "helper=$(_obs_box_f brightness_helper) udev-rule=$(_obs_box_f brightness_rule) rc.xml-keybinds=$(_obs_box_f brightness_keys) video-group=$(_obs_box_f brightness_group)"
    # autostart -- the openbox autostart contract: executable, never-blank, sentinel clear, starts the OBS unit
    ok=0; [ "$(_obs_box_f autostart_exec)" = 1 ] && [ "$(_obs_box_f autostart_xset)" = 1 ] && [ "$(_obs_box_f autostart_sentinel)" = 1 ] \
        && [ "$(_obs_box_f autostart_unit)" = 1 ] && ok=1
    _obs_box_item autostart "$ok" "exec=$(_obs_box_f autostart_exec) xset-noblank=$(_obs_box_f autostart_xset) sentinel-clear=$(_obs_box_f autostart_sentinel) starts-obs-unit=$(_obs_box_f autostart_unit)"
    # power -- thermald purged + the PL1 envelope oneshot + its guard timer enabled
    ok=0; [ "$(_obs_box_f thermald)" != "install ok installed" ] && [ "$(_obs_box_f pe_unit)" = enabled ] && [ "$(_obs_box_f pe_guard)" = enabled ] && ok=1
    _obs_box_item power "$ok" "thermald='$(_obs_box_f thermald)' imag-power-envelope.service=$(_obs_box_f pe_unit) guard.timer=$(_obs_box_f pe_guard)"
    # touchpad -- the libinput InputClass: tap-to-click + the 23.10.2026 scroll step 15 + AccelSpeed 0.3
    # (issue 1465 item 5)
    ok=0; [ "$(_obs_box_f touchpad)" = 1 ] && ok=1
    _obs_box_item touchpad "$ok" "30-touchpad-tap.conf tapping+scroll15+accel0.3=$(_obs_box_f touchpad)"
    # swap -- issue 1428: active swap of at least 90 % of RAM AND an fstab entry (obs_box_swap); an
    # unreadable count is a FAIL, never a pass
    local sb mb
    sb="$(_obs_box_f swap_bytes)"; mb="$(_obs_box_f mem_bytes)"
    ok=0
    case "$sb$mb" in '' | *[!0-9]*) ;; *) [ "$((sb * 10))" -ge "$((mb * 9))" ] && [ "$sb" -gt 0 ] \
        && case "$(_obs_box_f swap_fstab)" in '' | 0 | *[!0-9]*) false ;; *) true ;; esac && ok=1 ;; esac
    _obs_box_item swap "$ok" "active swap=${sb:-unreadable} B, RAM=${mb:-unreadable} B, fstab swap lines=$(_obs_box_f swap_fstab) -- setup obs_box_swap (issue 1428)"
    # coredump -- issue 1441: the bound drop-in installed AND the effective config is the bound (Storage
    # external or none, both sizes = obs_box_coredump_size_max); an unread merge is a FAIL, never a pass
    local cd_want
    cd_want="$(obs_box_coredump_size_max)"
    ok=0
    case "$(_obs_box_f coredump_effective)" in "external,${cd_want},${cd_want}" | "none,${cd_want},${cd_want}")
        [ "$(_obs_box_f coredump_dropin)" = 1 ] && ok=1 ;; esac
    _obs_box_item coredump "$ok" "drop-in=$(_obs_box_f coredump_dropin) effective Storage,ProcessSizeMax,ExternalSizeMax=$(_obs_box_f coredump_effective) (want external,${cd_want},${cd_want}) -- setup obs_box_coredump_bound, or a later drop-in overrides it: systemd-analyze cat-config systemd/coredump.conf (issue 1441)"
    # nic-standard -- issue 1577 (dstack#465, owner 20.11.2026: one NIC setting for every project): the pinned
    # standard, checker and setter, the obs-box launcher and the udev add rule installed, AND dstack's own
    # checker exits 0 (every wired NIC, up or down: EEE off, pause rx/tx off, the Realtek entries; an
    # unreadable NIC is a checker FAIL)
    ok=0
    nic_standard_verdict "$(_obs_box_f nicstd_files)" "$(_obs_box_f nicstd_apply)" "$(_obs_box_f nicstd_udev)" \
        "$(_obs_box_f nicstd_check_rc)" "$(_obs_box_f nicstd_fail)" >/dev/null && ok=1
    _obs_box_item nic-standard "$ok" "$(nic_standard_verdict "$(_obs_box_f nicstd_files)" "$(_obs_box_f nicstd_apply)" \
        "$(_obs_box_f nicstd_udev)" "$(_obs_box_f nicstd_check_rc)" "$(_obs_box_f nicstd_fail)" || true)"
    [ "$fails" -eq 0 ]
}
