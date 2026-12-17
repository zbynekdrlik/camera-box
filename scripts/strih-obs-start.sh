#!/usr/bin/env bash
# strih-obs-start.sh -- strih-snv supervised OBS launcher (issue 1317); extended header below.
set -euo pipefail
#
# WHY: systemd/strih-obs.service (ExecStart=/usr/local/bin/strih-obs-start.sh) supervises OBS on the
# Linux strih notebook, Restart=on-failure. This is the sibling of imag-obs-start.sh (issue 882) but
# for the strih-snv box, whose facts differ (see the Design comment on issue 1317):
#   * the plain Xorg `:0` session of the lightdm-autologin openbox kiosk (issue 1357 -- the SAME
#     appliance session imag runs; the GNOME Wayland session and its WAYLAND_DISPLAY path are gone):
#     DISPLAY=:0 when the X0 socket exists, else FAIL LOUD (OBS is started by the openbox autostart, so
#     no X server is a hard error);
#   * the OBS binary is installed into the /usr prefix at /usr/bin/obs (setup-strih.sh step 4 --
#     issue 1317; /opt/obs-genlock stays the staged copy + marker home). STRIH_OBS_BIN overrides it;
#   * NO taskset CPU pin unless STRIH_ISOLATED_CPUS / /etc/strih-isolated-cpus.conf exists (never a
#     guessed pin -- the imag #841 lesson); since issue 1357 the shared baseline's obs_box_cpu_affinity
#     persists the TOPOLOGY-DERIVED P-core block there (AFFINITY-ONLY, like imag's taskset pin);
#   * issue 1346 (owner 24.9.2026): the HDMI output is the in-OBS DRM-lease output (issue 1152),
#     selectable Program / built-in Multiview. When ~/.camera-box/drm-output.json arms it, the
#     launcher takes that connector OUT of the X layout before the OBS launch (the lease takes the
#     idle connector -- the imag-obs-start.sh precedent); a dormant config changes nothing.
#
# Idempotent: OBS already running -> prints a note and exits 0 (never a second instance).
# On launch: clear crash sentinels -> launch obs -> wait <=90 s for the :4455 WebSocket (fail loud if
# obs dies during startup) -> `wait` on the obs pid so the unit's lifetime IS obs's lifetime (Type=
# simple, issue 882): a segfault -> non-zero -> Restart=on-failure; an operator quit -> 0 -> left
# alone.
#
# BASH_SOURCE-guarded (like setup-strih.sh): when sourced (the unit tests) it defines only the pure
# strih_resolve_session_env function and returns -- it never runs the live launch flow.

LOG=/tmp/strih-obs-start.log
OBS_BIN="${STRIH_OBS_BIN:-/usr/bin/obs}"
OBS_CFG="$HOME/.config/obs-studio"
SCN="${STRIH_SCENES_BIN:-/usr/local/bin/strih_scenes.py}"   # issue 1317: the input/scene/Studio seeder

# strih_obs_log_rotate LOG -> the last 5 MB of LOG go to LOG.prev and LOG starts empty. OBS repeats its whole log on
# stdout and /tmp is RAM: never shortened, it was 465 MB on strih-snv after three days. LOG is cut in place (this
# script and OBS append to the same open file); a failed copy leaves LOG as it is.
strih_obs_log_rotate() {
  [ -s "$1" ] || return 0
  tail -c 5242880 -- "$1" > "$1.prev" && : > "$1" || echo "WARN: $1 could not be shortened"
}

# strih_resolve_session_env -> print the resolved graphical-session display env assignment (one
# KEY=VALUE line) to stdout and return 0; return non-zero (printing nothing) when no X socket exists.
# issue 1357: X11 ONLY -- the kiosk is plain Xorg (openbox), exactly like imag; a Wayland socket is
# deliberately ignored (the GNOME Wayland session is purged, and OBS must never land on XWayland again).
# Test seam: STRIH_X11_SOCKET_DIR (default /tmp/.X11-unix) for the X-socket probe.
strih_resolve_session_env() {
  local xdir="${STRIH_X11_SOCKET_DIR:-/tmp/.X11-unix}"
  if [ -e "${xdir}/X0" ]; then
    printf 'DISPLAY=:0\n'
    return 0
  fi
  return 1
}

# strih_wait_rig_address IP BOUND_S -> wait until `ip -o -4 addr show` lists the rig address IP and
# `ip -4 route show` its connected route (issue
# 1387, 4.11.2026: after a reboot OBS started 4 s before the 10 GbE rig NIC had a carrier and the JPEG XS
# program output failed once with ENETUNREACH). The same condition the dantesync unit's ExecStartPre
# waits on (issue 1439). Polls once a second, at most BOUND_S seconds (a non-number = 120). rc 0 = the
# address is up (one line names how long it took), 1 = not up after the bound, 2 = no IP or not an
# IPv4 address (nothing waited). A user unit cannot order on the system network-online.target, so the
# launcher waits itself. Test seams: `ip` and `sleep` from PATH.
strih_wait_rig_address() {
  local ip="${1-}" bound="${2-}" d='[0123456789]{1,3}' i out src_re
  [[ "$ip" =~ ^${d}\.${d}\.${d}\.${d}$ ]] || return 2
  src_re="src[[:space:]]${ip//./\\.}([[:space:]]|$)"
  [[ "$bound" =~ ^[0123456789]{1,5}$ ]] || bound=120
  for ((i = 0; i <= bound; i++)); do
    out="$(ip -o -4 addr show 2>/dev/null || true)"
    # the address AND its connected route (`... src IP ...`): NetworkManager adds a noprefixroute
    # address before the prefix route, and ENETUNREACH is a missing route.
    if [[ "$out" == *" ${ip}/"* ]] && [[ "$(ip -4 route show 2>/dev/null || true)" =~ $src_re ]]; then
      printf 'rig network: %s up after %d s\n' "$ip" "$i"
      return 0
    fi
    [ "$i" -lt "$bound" ] || break
    sleep 1
  done
  return 1
}

# strih_obs_shutdown_watch PID LOGDIR SINCE_EPOCH BOUND_S DUMP_DIR -> issue 1512: while OBS (PID) lives,
# watch this session's log (the newest *.txt in LOGDIR written since SINCE_EPOCH, never an older
# session's). Once it carries `==== Shutting down` and OBS is still alive BOUND_S later, write a dump
# for the obs project (obs#40: threads, per-task wait channels, children, a best-effort gdb backtrace)
# into DUMP_DIR, then SIGKILL OBS. rc 0 always; DUMP_DIR exists only when it killed.
# BEFORE (issue 1553) = strih_obs_logs_before, listed before the launch: the names of the logs that were there. The
# session's log is then the one file whose name is new. Times alone are not enough: after a PC start the clock can be
# behind (stream-pp 17.12.2026: 79 s), so the log of the run before the restart read newer than the launch, its
# `==== Shutting down` was taken for this one's, and a healthy OBS was killed and left closed.
strih_obs_logs_before() { # LOGDIR -> its *.txt names, one per line
  find "$1" -maxdepth 1 -name '*.txt' -printf '%f\n' 2>/dev/null || true
}
strih_obs_shutdown_watch() {
  local pid="$1" logdir="$2" since="$3" bound="$4" dump="$5" log="" seen="" t off=0 size
  local before="${6-}" listed="${6+1}"
  [[ "$bound" =~ ^[0123456789]{1,4}$ ]] && [ "$bound" -gt 0 ] || bound=60
  while kill -0 "$pid" 2>/dev/null; do
    if [ -z "$log" ]; then
      if [ -n "$listed" ]; then
        log="$(strih_obs_logs_before "$logdir" | grep -vxF -f <(printf '%s\n' "$before") | sort | tail -n 1 || true)"
        log="${log:+${logdir}/${log}}"
      else
        log="$(find "$logdir" -maxdepth 1 -name '*.txt' -newermt "@${since}" -printf '%T@ %p\n' 2>/dev/null \
          | sort -rn | head -n 1 | cut -d' ' -f2- || true)"
      fi
    fi
    # only what was appended since the last look (+ 64 bytes, so a line written in two pieces is
    # still read whole): a multi-day OBS log is hundreds of MB, never re-read every second
    if [ -z "$seen" ] && [ -n "$log" ]; then
      size="$(stat -c %s "$log" 2>/dev/null || echo 0)"
      if [ "$size" -gt "$off" ]; then
        if tail -c "+$(( off > 64 ? off - 63 : 1 ))" "$log" 2>/dev/null | grep -qF '==== Shutting down'; then
          seen="$SECONDS"
        fi
        off="$size"
      fi
    fi
    if [ -n "$seen" ] && [ $((SECONDS - seen)) -ge "$bound" ]; then
      echo "WARN issue 1512: obs (pid ${pid}) still alive ${bound} s after '==== Shutting down' -- dumping to ${dump}, then SIGKILL"
      mkdir -p "$dump"
      top -H -b -n 1 -p "$pid" >"${dump}/obs-hang-threads.txt" 2>&1 || true
      for t in /proc/"$pid"/task/*; do
        echo "$t $(cat "$t/comm" 2>/dev/null) $(cat "$t/wchan" 2>/dev/null)"
      done >"${dump}/obs-hang-tasks.txt" 2>&1 || true
      ps -o pid,stat,wchan:32,etime,cmd --ppid "$pid" >"${dump}/obs-hang-children.txt" 2>&1 || true
      timeout 30 gdb -p "$pid" -batch -ex 'set pagination off' -ex 'thread apply all bt' \
        >"${dump}/obs-hang-bt.txt" 2>&1 || echo "gdb backtrace not taken (rc $?; ptrace_scope or no gdb)" >>"${dump}/obs-hang-bt.txt"
      kill -KILL "$pid" 2>/dev/null || true
      return 0
    fi
    sleep 1
  done
  return 0
}

# strih_launcher_housekeeping_place FILE PID -> issue 1425: put PID (this launcher, whose shutdown watch
# above runs stat / tail / grep / sleep every second for OBS's whole run) on the housekeeping TASK CPUs FILE
# names (/etc/strih-housekeeping-cpus.conf, setup-strih step 11b: the rig NIC IRQ CPU kept out, design
# 7116063669) at nice 10, off OBS's CPUs. OBS itself
# was already started with its own mask, so nothing of OBS moves. No file / `none` = nothing (a box with
# no housekeeping CPUs); a malformed list or a failed taskset / renice is one WARN line. Always rc 0.
# Test seams: taskset / renice from PATH.
strih_launcher_housekeeping_place() {
  local file="$1" pid="$2" cpus
  [ -r "$file" ] || return 0
  cpus="$(head -n 1 "$file" 2>/dev/null | tr -d '[:space:]' || true)"
  case "$cpus" in
    '' | none) return 0 ;;
    *[!0123456789,-]*) echo "WARN issue 1425: ${file} reads '${cpus}', not a cpulist -- the shutdown watch stays where it is"; return 0 ;;
  esac
  if taskset -cp "$cpus" "$pid" >/dev/null 2>&1 \
     && { renice --priority 10 -p "$pid" >/dev/null 2>&1 || renice -n 10 -p "$pid" >/dev/null 2>&1; }; then
    echo "issue 1425: the launcher (pid ${pid}, its shutdown watch) runs on the housekeeping CPUs ${cpus} at nice 10"
  else
    echo "WARN issue 1425: could not put the launcher (pid ${pid}) on the housekeeping CPUs ${cpus} at nice 10 (taskset / renice failed)"
  fi
  return 0
}

# strih_launcher_irq_rebalance_arm FILE TIMER -> issue 1425 (design 7182688018): every OBS start re-creates the
# NDI / JPEG XS / Dante flows, so the rig NIC's heavy RSS queues move and the measured IRQ map goes stale. Arm
# the root timer TIMER (setup-strih step 11b) that runs the same re-balance once, 180 s from now, when the
# cameras + the program flow; a restart re-arms it, so an OBS restart loop ends in ONE move. Only on a box with
# housekeeping CPUs (FILE lists them) and the timer installed. The one sudoers line of the housekeeping lib
# allows exactly this command; a refusal is one WARN line, never fatal to OBS. Always rc 0. Test seam: sudo
# from PATH.
strih_launcher_irq_rebalance_arm() {
  local file="$1" timer="$2" cpus
  [ -r "$file" ] && [ -e "$timer" ] || return 0
  cpus="$(head -n 1 "$file" 2>/dev/null | tr -d '[:space:]' || true)"
  case "$cpus" in '' | none) return 0 ;; esac
  if sudo -n /usr/bin/systemctl restart --no-block "${timer##*/}" >/dev/null 2>&1; then
    echo "issue 1425: the rig NIC IRQs are re-placed under load 180 s after this OBS start (${timer##*/} armed)"
  else
    echo "WARN issue 1425: could not arm ${timer##*/} (sudo refused or systemctl failed) -- the IRQ map of the previous flow set stays"
  fi
  return 0
}

# --- source-guard: when sourced (the unit tests), define funcs only -- never run the launch flow ---
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0 2>/dev/null || true
fi

exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') strih-obs-start ==="
echo "genlock build sha: $(cat /opt/obs-genlock/GENLOCK_BUILD_SHA.txt 2>/dev/null || echo unknown)"

# Idempotent: never a second OBS instance.
if pgrep -x obs >/dev/null; then
  echo "OBS uz bezi -- nic nerobim."
  exit 0
fi

strih_obs_log_rotate "$LOG"

# Resolve + export the Xorg display (DISPLAY=:0, else FAIL LOUD).
if ! SESSION_ENV="$(strih_resolve_session_env)"; then
  echo "FAIL: no X display found (no X0 socket under '${STRIH_X11_SOCKET_DIR:-/tmp/.X11-unix}'). OBS runs on the Xorg :0 openbox kiosk session -- refusing to launch OBS with no display."
  exit 1
fi
while IFS= read -r _kv; do
  [ -n "$_kv" ] || continue
  export "${_kv?}"
  echo "session display: $_kv"
done <<< "$SESSION_ENV"

# issue 1387: the rig network first (STRIH_RIG_IP from the box-facts drop-in). Fail-open: a timeout is a
# loud WARN and OBS starts anyway (the operator still gets a local OBS; verify item 49 names a program
# output that then could not start).
if strih_wait_rig_address "${STRIH_RIG_IP:-}" "${STRIH_RIG_NET_WAIT_S:-120}"; then
  :
elif [ "$?" = 1 ]; then
  echo "WARN issue 1387: the rig address ${STRIH_RIG_IP} is not up after ${STRIH_RIG_NET_WAIT_S:-120} s -- starting OBS anyway; the JPEG XS program output may fail to start (verify-strih item 49 (jxs-output-start))"
else
  echo "NOTE issue 1387: no rig address in STRIH_RIG_IP ('${STRIH_RIG_IP:-}') -- not waiting for the network (re-run setup-strih.sh step 8 for the drop-in)"
fi

rm -rf "$OBS_CFG/.sentinel"/* 2>/dev/null || true

# Optional CPU pin -- ONLY from an explicit source (STRIH_ISOLATED_CPUS env or the persisted file);
# never a guessed taskset range (the imag #841 lesson: a hand-tuned pin was silently wrong on a
# different-core box). No source -> no taskset at all.
ISOLATED_CPUS="${STRIH_ISOLATED_CPUS:-}"
if [ -z "$ISOLATED_CPUS" ] && [ -r /etc/strih-isolated-cpus.conf ]; then
  ISOLATED_CPUS="$(cat /etc/strih-isolated-cpus.conf 2>/dev/null || true)"
fi

# --profile / --collection ONLY when those OBS dirs exist -- a fresh box has none, so the launcher
# must fall back to the default (never pass a flag for a profile/collection OBS has not seeded yet).
STRIH_OBS_PROFILE="${STRIH_OBS_PROFILE:-strih-snv}"
STRIH_OBS_COLLECTION="${STRIH_OBS_COLLECTION:-strih-snv}"
OBS_ARGS=(--disable-shutdown-check)
if [ -d "${OBS_CFG}/basic/profiles/${STRIH_OBS_PROFILE}" ]; then
  OBS_ARGS+=(--profile "$STRIH_OBS_PROFILE")
  echo "OBS profile '${STRIH_OBS_PROFILE}' present -- using it"
else
  echo "OBS profile '${STRIH_OBS_PROFILE}' not present -- launching with the default profile"
fi
if [ -f "${OBS_CFG}/basic/scenes/${STRIH_OBS_COLLECTION}.json" ]; then
  OBS_ARGS+=(--collection "$STRIH_OBS_COLLECTION")
  echo "OBS scene collection '${STRIH_OBS_COLLECTION}' present -- using it"
else
  echo "OBS scene collection '${STRIH_OBS_COLLECTION}' not present -- launching with the default collection"
fi

[ -x "$OBS_BIN" ] || { echo "FAIL: OBS binary '${OBS_BIN}' not found/executable -- install the genlock bundle (setup-strih.sh step 4) first"; exit 1; }

# issue 1357: no GPU env here. The Xorg server runs PRIME nvidia-PRIMARY (the shared baseline's
# obs_box_nvidia_prime), so OBS renders on the RTX 5050 directly -- the issue-1352 XWayland PRIME
# render-offload exports are gone with the GNOME Wayland session they worked around.

# issue 1317 (imag issue 1156 pattern): PREFLIGHT the seed's Python import chain BEFORE launching
# OBS. This wrapper launches OBS and only AFTERWARD runs the seeder; if a module
# the seed imports is missing on the box (e.g. python3-websocket -- strih_scenes imports it at module
# load), the seed would die on ModuleNotFoundError AFTER OBS is already up -> set -e aborts this
# script -> Restart=on-failure relaunches -> a HEALTHY OBS flaps on the live cut. Failing HERE, before
# any launch, fails the unit cleanly and never touches a running OBS. Loading strih_scenes from the
# REAL on-box install dir transitively validates the websocket dep too. obs_phase2 is imported LAZILY
# by strih_scenes (an older box may lack it -> the seed degrades to a direct set), so it is not
# required by this preflight.
if ! python3 -c "import sys; sys.path.insert(0, '/usr/local/bin'); import strih_scenes"; then
  echo "FAIL: strih_scenes import preflight failed -- a seed dependency is missing on the box (e.g. python3-websocket). Refusing to launch OBS (a broken seed would Restart-loop it). Fix: re-run setup-strih.sh (step 6 installs strih_scenes.py; python3-websocket is a runtime dep)."
  exit 1
fi

# issue 1346: DRM-lease mode. Classify the config with the ONE Python grammar (strih_scenes mirrors the
# vendored C module's own contract: full JSON parse, "enabled": true, a non-empty connector) -- the
# import was proven by the preflight above. Armed -> take the connector out of the X layout NOW, so
# the desktop never extends onto HDMI and the in-OBS lease finds it idle. Best effort + LOUD: a
# failed xrandr never aborts the unit (the verify-strih drm-output item names a lease that did not
# go live). issue 1424 part 2: the config may arm SEVERAL connectors (an "outputs" array, e.g. strih-pp's
# HDMI-0 Multiview + HDMI-1 Program) -- every one leaves the X layout (an X CRTC on any of them makes
# its vk-direct acquire fail).
DRM_CONNECTORS="$(python3 -c "import sys; sys.path.insert(0, '/usr/local/bin'); import strih_scenes; print(' '.join(strih_scenes.drm_output_lease_connectors(strih_scenes.drm_output_config_text())))" 2>/dev/null || true)"
for DRM_CONNECTOR in $DRM_CONNECTORS; do
  echo "drm-lease mode ENABLED (${DRM_CONNECTOR} = an in-OBS DRM-lease HDMI output) -- taking it out of the X layout"
  xrandr --output "$DRM_CONNECTOR" --off 2>/dev/null \
    || echo "WARN issue 1346: xrandr --output ${DRM_CONNECTOR} --off failed -- if ${DRM_CONNECTOR} is still active in X the in-OBS lease may fail (continuing, never aborting the unit)"
done

# issue 1569: the GPU at P0 while OBS runs -- PowerMizer = Prefer Maximum Performance on this X display (an X
# attribute, lost with the X server, so every launch sets it). Never blocks OBS: a failure is a loud WARN.
if [ -x /usr/local/bin/obs-box-gpu-perf ]; then
  timeout 30 /usr/local/bin/obs-box-gpu-perf || echo "WARN issue 1569: obs-box-gpu-perf failed -- the GPU may idle below P0 under OBS load (verify-strih (gpu-powermizer))"
else
  echo "NOTE issue 1569: /usr/local/bin/obs-box-gpu-perf not installed (no discrete NVIDIA GPU, or setup-strih.sh step 11d not run)"
fi

OBS_LOGS_BEFORE="$(strih_obs_logs_before "${HOME}/.config/obs-studio/logs")" # issue 1553: the shutdown watch below
if [ -n "$ISOLATED_CPUS" ]; then
  echo "launching: taskset -c ${ISOLATED_CPUS} ${OBS_BIN} ${OBS_ARGS[*]}"
  taskset -c "$ISOLATED_CPUS" "$OBS_BIN" "${OBS_ARGS[@]}" &
else
  echo "launching: ${OBS_BIN} ${OBS_ARGS[*]} (no CPU pin -- neither STRIH_ISOLATED_CPUS nor /etc/strih-isolated-cpus.conf is set)"
  "$OBS_BIN" "${OBS_ARGS[@]}" &
fi
OBS_PID=$!
OBS_LAUNCH_EPOCH="$(( $(date +%s) - 2 ))"
echo "obs launched (pid $OBS_PID)"

deadline=$((SECONDS + 90))
until (exec 3<>/dev/tcp/127.0.0.1/4455) 2>/dev/null; do
  if ! pgrep -x obs >/dev/null; then
    echo "FAIL: obs proces zmizol pocas nabehu"
    exit 1
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "FAIL: OBS WebSocket (port 4455) nenabehol do 90 s"
    exit 1
  fi
  sleep 3
done
exec 3<&- 3>&- 2>/dev/null || true
echo "OK: OBS bezi (pid $OBS_PID), WS :4455 up."

# issue 1317: seed the collection (idempotent) now that OBS's WebSocket is up -- CreateScene +
# CreateInput per manifest input with the certified genlock settings (genlock_fifo/ndi_sync=2/floor 3)
# + read-back-verified ndi_source_name + Studio Mode. The import chain was proven by the launch
# preflight above (imag issue 1156 pattern), so a MISSING-DEP failure is already ruled out here.
# sleep 2 lets the WS ident handshake layer settle before the seed connects (imag's same settle).
# --host defaults to 127.0.0.1 inside strih_scenes.py.
#
# BEST-EFFORT (issue 1317 review): OBS is ALREADY launched (pid $OBS_PID). A RUNTIME seed failure --
# a transient WS hiccup, a corrupt strih-seed.json, or the WS demanding auth after a config regen
# (a documented strih incident) -- must NOT abort this wrapper under `set -euo pipefail`, because that
# would SIGTERM the cgroup (the live OBS) and Restart=on-failure would FLAP a healthy cut. An
# empty-but-running OBS is strictly better than a flapping one; verify-strih item 4b reports the
# unseeded state and the seed is idempotently re-tried on the next launch. Loud WARN, never fatal.
sleep 2
if python3 "$SCN" --bootstrap; then
  echo "OK: scenes seednute (strih_scenes.py --bootstrap)."
else
  echo "WARN issue 1317: strih_scenes.py --bootstrap FAILED (non-fatal) -- OBS stays UP; collection may be unseeded. Re-seed: python3 ${SCN} --bootstrap. NOT aborting the unit (would flap a live OBS)."
fi
# issue 1387: the JPEG XS inputs the box facts declare (setup-strih step 6 renders the manifest; a box
# that declares none has no manifest). Created in their own holding scene when absent, the declared
# settings (port, camera, pin, grid) healed onto an existing one; never an operator scene. Best effort
# like the seed above: a failure is a WARN, never a reason to stop a live OBS.
JXS_SEED="${STRIH_JXS_SEEDER_BIN:-/usr/local/bin/obs_jxs_inputs.py}"
JXS_MANIFEST="${STRIH_JXS_SEED_MANIFEST:-/opt/camera-box/jxs-seed.json}"
if [ -f "$JXS_MANIFEST" ]; then
  if python3 "$JXS_SEED" --bootstrap --manifest "$JXS_MANIFEST"; then
    echo "OK: JPEG XS inputs seeded (obs_jxs_inputs.py --bootstrap)."
  else
    echo "WARN issue 1387: obs_jxs_inputs.py --bootstrap FAILED (non-fatal) -- OBS stays UP. Re-seed: python3 ${JXS_SEED} --bootstrap."
  fi
fi

# #882: BLOCK until obs itself exits, then propagate ITS exit status -- makes obs (not this wrapper)
# the process a Type=simple unit tracks. A signal death (segfault) reports non-zero and
# Restart=on-failure relaunches; a clean exit(0) (operator quit) reports 0 and is left alone.
# issue 1512: a GUI close that hangs after `==== Shutting down` is bounded; the operator asked for
# the close, so after that kill the wrapper exits 0 and Restart=on-failure leaves OBS closed.
echo "supervising obs (pid $OBS_PID) -- exit propagated to systemd for Restart=on-failure (#882)"
HANG_DUMP="${HOME}/.camera-box/obs-hang-$(date +%Y%m%d-%H%M%S)"
strih_launcher_housekeeping_place "${STRIH_HOUSEKEEPING_CPUS_FILE:-/etc/strih-housekeeping-cpus.conf}" "$$"
strih_launcher_irq_rebalance_arm "${STRIH_HOUSEKEEPING_CPUS_FILE:-/etc/strih-housekeeping-cpus.conf}" \
  "${STRIH_IRQ_REBALANCE_OBS_TIMER:-/etc/systemd/system/strih-nic-irq-rebalance-obs.timer}"
strih_obs_shutdown_watch "$OBS_PID" "${HOME}/.config/obs-studio/logs" "$OBS_LAUNCH_EPOCH" \
  "${STRIH_OBS_SHUTDOWN_BOUND_S:-60}" "$HANG_DUMP" "$OBS_LOGS_BEFORE"
OBS_EXIT=0
wait "$OBS_PID" || OBS_EXIT=$?
echo "=== $(date '+%F %T') obs exited (code $OBS_EXIT) ==="
if [ -d "$HANG_DUMP" ]; then
  echo "issue 1512: obs was killed in its hung shutdown (dump ${HANG_DUMP}) -- exit 0, the close was asked for"
  exit 0
fi
exit "$OBS_EXIT"
