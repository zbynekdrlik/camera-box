#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, sets no shell options: sourcing runs it
# in the CALLER's shell -- recording-e2e.sh under `set -euo pipefail` -- which owns the strict mode).
#
# scripts/lib/e2e-production-load.sh -- issue 1569 (owner 1.12.2026): the full-path E2E measures the
# rig UNDER THE EVENT'S LOAD, not an idle rig filming a QR. During a service every cameraman watches the
# intercom preview EITHER on a monitor plugged into his cambox OR on his phone (never both; about two
# monitors, every other cameraman a phone), and Štefan keeps the shading panel open, with every camera's
# preview, and shades actively. This lib starts that load before StartRecord and stops it after the
# recording; the run fails before StartRecord when the load cannot be proven running.
#
#   e2e_load_plan "CAMS" "DISPLAYS"  (pure) -> `displays=<cams>` + `phones=<n>`; DISPLAYS empty = the
#       first two of CAMS. rc 1 (named) for a display camera outside CAMS or no camera at all.
#   e2e_production_load_start DIR STRIH STREAM PROBE_DIR SECS
#       issue 1651: a camera whose OWN monitor already shows the intercom (vcapture's :8896/video.json,
#       display.state `receiving`) is a monitor of the load as it is: a second NDI receiver on that box
#       takes the picture from one of the two. Its presented pictures must grow; the report gives their
#       rate over the run. Every other cambox monitor = an `ndi-recv-probe` receiving `<STRIH_NDI_PREFIX> (interkom)` on that cambox
#       (the same NDI receive the cambox HDMI preview runs); the phones = scripts/e2e-load/phones.sh, MJPEG
#       viewers of the hub's :8790/interkom.mjpeg; Štefan = scripts/e2e-load/shading.sh against the panel
#       :8770. The phone and shading loops run on the stream box (a LAN client; dev1 reaches the venue
#       through routers). One login per box to start, one to prove it runs after E2E_LOAD_SETTLE_S.
#       rc 1 = the load is not running (the caller aborts the run before StartRecord).
#   e2e_production_load_stop DIR  -> stops everything DIR/e2e-load.state records, writes DIR/e2e-load.txt
#       (each generator's own totals) and prints it. Fail-open (rc 0) and idempotent.
#
# issue 1656: with vswitcher the phones' picture is in the call and the hub has no MJPEG. E2E_LOAD_PHONE_BIN = the
# program `intercom-phone` of the intercom release: it then runs on the stream box in the place of phones.sh, and the
# report has its line per phone (`phone=1 pictures=... skipped=... reconnects=...`).
# Knobs: E2E_PRODUCTION_LOAD (1; 0 = off, a loud line that the run does not model the event),
# E2E_LOAD_DISPLAY_CAMS, E2E_LOAD_PHONES (default: cameras minus monitors), E2E_LOAD_SETTLE_S (15).
# Credentials: CAM_PW (cambox root), STREAM_USER / STREAM_PW, always through SSHPASS (never an argv).
# Test seams: E2E_LOAD_VIDEO_URL (`{cam}` = the camera's name), E2E_LOAD_CAM_DIR (/dev/shm), E2E_LOAD_STREAM_DIR (/tmp) = where the boxes keep the files.

_E2E_LOAD_LIB="${BASH_SOURCE[0]%/*}"

e2e_load_plan() {
  local cams="${1-}" displays="${2-}" c n=0 d=0 out=""
  for c in $cams; do n=$((n + 1)); done
  [ "$n" -gt 0 ] || { echo "e2e-load: no strih camera to load" >&2; return 1; }
  if [ -z "$displays" ]; then
    for c in $cams; do
      [ "$d" -lt 2 ] || break
      out="${out:+$out }$c"; d=$((d + 1))
    done
  else
    for c in $displays; do
      case " $cams " in
        *" $c "*) ;;
        *) echo "e2e-load: monitor camera '$c' is not one of this run's cameras ($cams)" >&2; return 1 ;;
      esac
      case " $out " in *" $c "*) continue ;; esac
      out="${out:+$out }$c"; d=$((d + 1))
    done
  fi
  printf 'displays=%s\nphones=%s\n' "$out" "$((n - d))"
}

# _e2e_load_ssh PW USER@HOST < script -> run the script on the box with bash; the password via SSHPASS.
_e2e_load_ssh() {
  SSHPASS="$1" timeout 60 sshpass -e ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ConnectTimeout=10 -o LogLevel=ERROR "$2" bash -s
}

# _e2e_load_scp PW SRC USER@HOST:DST
_e2e_load_scp() {
  SSHPASS="$1" timeout 60 sshpass -e scp -q -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ConnectTimeout=10 -o LogLevel=ERROR "$2" "$3"
}

# _e2e_load_kill_text PIDFILE -> the box-side lines that end a load's session: TERM the group (the loops
# print their totals on it), wait up to 10 s for the group to end, then KILL what is left. A loop that
# outlives its TERM (seen under heavy parallel load, dcontroller#259) never outlives the stop.
_e2e_load_kill_text() {
  printf 'p="$(cat %q 2>/dev/null || true)"; if [ -n "$p" ]; then kill -- "-$p" 2>/dev/null || true; for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do kill -0 -- "-$p" 2>/dev/null || break; sleep 0.5; done; kill -KILL -- "-$p" 2>/dev/null || true; fi\n' "$1"
}

# _e2e_load_start_text DIR NAME SECS WORD... -> the box-side lines that start WORD... detached in its own
# session under nice + timeout SECS+60 (the pidfile holds the session leader: the stop kills the group).
_e2e_load_start_text() {
  local dir="$1" name="$2" secs="$3"
  shift 3
  local pid="$dir/e2e-load-$name.pid" log="$dir/e2e-load-$name.log" inner
  local cmd
  cmd="timeout $((secs + 60)) $(printf '%q ' "$@")"
  # issue 1553: E2E_LOAD_RUNNER=background (the stream-box stand-ins) runs through the box's background
  # runner (rig-background.slice, nice 19, ionice idle): a phone's stand-in must never take CPU from OBS
  # (live 8.12.2026: nice 10 on any CPU made stream-obs's Dante pump 14 ms late). A box without the runner
  # (a test fake) keeps nice 10.
  if [ "${E2E_LOAD_RUNNER:-}" = background ]; then
    inner="echo \$\$ > $(printf '%q' "$pid"); R=/usr/local/sbin/obs-box-background-run; if [ -x \$R ]; then exec sudo -n /usr/local/sbin/obs-box-background-run $cmd; else exec nice -n 10 $cmd; fi"
  else
    inner="echo \$\$ > $(printf '%q' "$pid"); exec nice -n 10 $cmd"
  fi
  printf 'p="$(cat %q 2>/dev/null || true)"; [ -z "$p" ] || kill -- "-$p" 2>/dev/null || true\n' "$pid"
  printf 'rm -f %q; setsid -f bash -c %q > %q 2>&1 < /dev/null\n' "$pid" "$inner" "$log"
}

# _e2e_load_check_text DIR NAME [NEEDLE] -> prints `ok NAME` when the session leader lives (and, with a
# NEEDLE, its log already holds that text), else `down NAME <last log line>`.
_e2e_load_check_text() {
  printf 'p="$(cat %q 2>/dev/null || true)"; l=%q\n' "$1/e2e-load-$2.pid" "$1/e2e-load-$2.log"
  printf 'if [ -n "$p" ] && [ -d "/proc/$p" ] && { [ -z %q ] || grep -aqF -- %q "$l"; }; then echo "ok %s"; else echo "down %s $(tail -n 1 "$l" 2>/dev/null)"; fi\n' \
    "${3-}" "${3-}" "$2" "$2"
}

# _e2e_load_cam_ip CAM -> its IP, resolved in a subshell: camera_resolve sets CAMERA_NAME / CAMERA_IP,
# which recording-e2e.sh uses for the SOURCE camera.
_e2e_load_cam_ip() {
  ( camera_resolve "$1" >/dev/null && printf '%s\n' "$CAMERA_IP" )
}

# _e2e_load_own_read CAM IP -> `STATE PICTURES EPOCH_MS` of the camera's own monitor, read on the box;
# `unreadable 0 0` when its page does not say.
_e2e_load_own_read() {
  local url="${E2E_LOAD_VIDEO_URL:-http://127.0.0.1:8896/video.json}" text
  url="${url//\{cam\}/$1}"
  text="$(printf 'curl -fsS --max-time 5 %q\n' "$url" | _e2e_load_ssh "${CAM_PW:-}" "root@$2" 2>/dev/null)" || text=""
  python3 -I -c 'import json, sys, time
try:
    d = json.loads(sys.argv[1])["display"]
    print(d["state"], int(d["frames_presented"]), int(time.time() * 1000))
except (ValueError, KeyError, TypeError):
    print("unreadable 0 0")' "$text"
}

e2e_production_load_start() {
  local dir="${1-}" strih="${2-}" stream="${3-}" probe_dir="${4-}" secs="${5-}"
  local cam_dir="${E2E_LOAD_CAM_DIR:-/dev/shm}" st_dir="${E2E_LOAD_STREAM_DIR:-/tmp}"
  local settle="${E2E_LOAD_SETTLE_S:-15}" state="$dir/e2e-load.state" plan displays phones cams c src out ip
  local st_dest="${STREAM_USER:-newlevel}@${stream}" ok=1
  local want own own_rows="" ostate oframes ot row n
  # The loops run ON the stream box: these URLs are strih as the stream box sees it (its LAN address).
  # Each loop's preflight refuses a URL that gives no picture / no preview, and the check below then
  # fails the start by that line (owner 18.12.2026, PP).
  local phone_bin="${E2E_LOAD_PHONE_BIN:-}" hub="${E2E_LOAD_HUB_URL:-http://${strih}:8790}" how="on the hub MJPEG"
  local -a phone_cmd
  local mjpeg="${E2E_LOAD_MJPEG_URL:-http://${strih}:8790/interkom.mjpeg}"
  local panel="${E2E_LOAD_PANEL_URL:-http://${strih}:8770}"
  if [ "${E2E_PRODUCTION_LOAD:-1}" = 0 ]; then
    echo "[5/8 load] issue 1569: production load OFF (E2E_PRODUCTION_LOAD=0) -- this run does NOT model the event load"
    return 0
  fi
  [[ "$secs" =~ ^[0123456789]{1,6}$ ]] || { echo "ERROR: [5/8 load] bad load duration '$secs'" >&2; return 1; }
  [[ "$settle" =~ ^[0123456789]{1,3}$ ]] || settle=15
  cams="$(camera_active_excluding "cam2 ${PREFLIGHT_EXCLUDED_CAMS:-}")" || return 1
  if [ ! -f "$probe_dir/ndi-recv-probe" ]; then
    echo "ERROR: [5/8 load] issue 1569: no ndi-recv-probe in $probe_dir -- the cambox monitors cannot be loaded" >&2
    return 1
  fi
  want="${E2E_LOAD_DISPLAY_CAMS:-}"
  own=""
  for c in $cams; do
    ip="$(_e2e_load_cam_ip "$c")" || return 1
    read -r ostate oframes ot <<<"$(_e2e_load_own_read "$c" "$ip")"
    case "$ostate" in
      receiving) own="${own:+$own }$c"; own_rows+="own $c $ip $oframes $ot"$'\n' ;;
      unreadable) echo "    NOTE: $c does not say what its own monitor shows; a monitor of the load there may take its picture (issue 1651)" ;;
    esac
  done
  if [ -z "$want" ] && [ -n "$own" ]; then
    # every camera that has its own monitor, then the others up to the two monitors of an event
    want="$own"
    n="$(wc -w <<<"$own")"
    for c in $cams; do
      [ "$n" -lt 2 ] || break
      case " $own " in *" $c "*) continue ;; esac
      want="$want $c"; n=$((n + 1))
    done
  fi
  plan="$(e2e_load_plan "$cams" "$want")" || return 1
  displays="$(sed -n 's/^displays=//p' <<<"$plan")"
  phones="${E2E_LOAD_PHONES:-$(sed -n 's/^phones=//p' <<<"$plan")}"
  [[ "$phones" =~ ^[0123456789]{1,2}$ ]] || { echo "ERROR: [5/8 load] bad phone count '$phones'" >&2; return 1; }
  phone_cmd=(bash "$st_dir/e2e-load-phones.sh" "$phones" "$secs" "$mjpeg")
  if [ -n "$phone_bin" ]; then
    [ -x "$phone_bin" ] || { echo "ERROR: [5/8 load] no phone program at $phone_bin (issue 1656)" >&2; return 1; }
    phone_cmd=("$st_dir/e2e-load-phone" --hub "$hub" --phones "$phones" --seconds "$secs"); how="in the call of the hub"; mjpeg="$hub"
  fi
  src="${E2E_LOAD_INTERKOM_SOURCE:-}"
  if [ -z "$src" ]; then
    src="$( . "$_E2E_LOAD_LIB/strih-box-facts.sh" && strih_box_load "${E2E_LOAD_STRIH_BOX:-strih-snv}" >/dev/null \
      && strih_lx_ndi_prefix )" || { echo "ERROR: [5/8 load] cannot read the strih NDI prefix from the box facts" >&2; return 1; }
    src="$src (interkom)"
  fi
  echo "[5/8 load] issue 1569: the event load for ${secs}s -- cambox monitors on ${displays:-none} ('$src'), ${phones} phone(s) ${how} (phones on ${mjpeg}), the shading panel + active shading over: ${cams} (panel ${panel})"
  : > "$state"
  for c in $displays; do
    row="$(grep "^own $c " <<<"$own_rows" || true)"
    if [ -n "$row" ]; then
      printf '%s\n' "$row" >> "$state"
      continue
    fi
    ip="$(_e2e_load_cam_ip "$c")" || return 1
    printf 'cam %s %s\n' "$c" "$ip" >> "$state"
    _e2e_load_scp "${CAM_PW:-}" "$probe_dir/ndi-recv-probe" "root@${ip}:${cam_dir}/ndi-recv-probe" \
      || { echo "ERROR: [5/8 load] could not copy ndi-recv-probe to $c (${ip})" >&2; return 1; }
    { printf 'chmod 755 %q\n' "$cam_dir/ndi-recv-probe"
      _e2e_load_start_text "$cam_dir" display "$secs" "$cam_dir/ndi-recv-probe" "$src" "$secs"
    } | _e2e_load_ssh "${CAM_PW:-}" "root@${ip}" \
      || { echo "ERROR: [5/8 load] could not start the monitor receiver on $c" >&2; return 1; }
  done
  printf 'stream %s\n' "$stream" >> "$state"
  for c in phones shading; do
    _e2e_load_scp "${STREAM_PW:-}" "$_E2E_LOAD_LIB/../e2e-load/$c.sh" "${st_dest}:${st_dir}/e2e-load-$c.sh" \
      || { echo "ERROR: [5/8 load] could not copy the $c loop to the stream box" >&2; return 1; }
  done
  if [ -n "$phone_bin" ] && [ "$phones" != 0 ]; then
    _e2e_load_scp "${STREAM_PW:-}" "$phone_bin" "${st_dest}:${st_dir}/e2e-load-phone" \
      || { echo "ERROR: [5/8 load] could not copy the phone program to the stream box" >&2; return 1; }
  fi
  # shellcheck disable=SC2086  # the camera names are single words by construction (camera-set.sh)
  { [ "$phones" = 0 ] || E2E_LOAD_RUNNER=background _e2e_load_start_text "$st_dir" phones "$secs" "${phone_cmd[@]}"
    E2E_LOAD_RUNNER=background _e2e_load_start_text "$st_dir" shading "$secs" bash "$st_dir/e2e-load-shading.sh" "$secs" "$panel" $cams
  } | _e2e_load_ssh "${STREAM_PW:-}" "$st_dest" \
    || { echo "ERROR: [5/8 load] could not start the phone / shading loops on the stream box" >&2; return 1; }
  sleep "$settle"
  for c in $displays; do
    ip="$(_e2e_load_cam_ip "$c")" || return 1
    row="$(grep "^own $c " <<<"$own_rows" || true)"
    if [ -n "$row" ]; then
      read -r ostate oframes ot <<<"$(_e2e_load_own_read "$c" "$ip")"
      if [ "$ostate" = receiving ] && [ "$oframes" -gt "$(cut -d' ' -f4 <<<"$row")" ]; then
        echo "    $c monitor: ok own (its own intercom receiver, $oframes pictures)"
      else
        echo "    $c monitor: down own (its own monitor reads $ostate, $oframes pictures)"
        ok=0
      fi
      continue
    fi
    out="$(_e2e_load_check_text "$cam_dir" display "connected to" | _e2e_load_ssh "${CAM_PW:-}" "root@${ip}" 2>&1)" || out="down display (no answer)"
    echo "    $c monitor: $out"
    [[ "$out" == "ok display" ]] || ok=0
  done
  out="$({ [ "$phones" = 0 ] || _e2e_load_check_text "$st_dir" phones; _e2e_load_check_text "$st_dir" shading; } \
    | _e2e_load_ssh "${STREAM_PW:-}" "$st_dest" 2>&1)" || out="down stream-box (no answer)"
  printf '    stream box: %s\n' "$(tr '\n' ';' <<<"$out")"
  grep -q '^down' <<<"$out" && ok=0
  [ "$phones" = 0 ] || grep -qx 'ok phones' <<<"$out" || ok=0
  grep -qx 'ok shading' <<<"$out" || ok=0
  if [ "$ok" != 1 ]; then
    echo "ERROR: [5/8 load] issue 1569: the event load is NOT running -- a run without it does not test the event" >&2
    return 1
  fi
  echo "    ok: the event load runs (issue 1569)"
}

e2e_production_load_stop() {
  local dir="${1-}" state="${1-}/e2e-load.state" report="${1-}/e2e-load.txt" kind name host out
  local f0 t0 f1 t1 ostate
  local cam_dir="${E2E_LOAD_CAM_DIR:-/dev/shm}" st_dir="${E2E_LOAD_STREAM_DIR:-/tmp}"
  [ -n "$dir" ] && [ -s "$state" ] || return 0
  : > "$report"
  while read -r kind name host f0 t0; do
    case "$kind" in
      own)
        read -r ostate f1 t1 <<<"$(_e2e_load_own_read "$name" "$host")"
        if [ "$ostate" = receiving ] && [ "$t1" -gt "$t0" ]; then
          out="$(awk -v f="$((f1 - f0))" -v t="$((t1 - t0))" 'BEGIN { printf "%.1f fps (%d pictures / %.1fs)", f * 1000 / t, f, t / 1000 }')"
        else
          out="reads $ostate at the stop"
        fi
        printf '%s monitor: its own intercom receiver, %s\n' "$name" "$out" >> "$report" ;;
      cam)
        out="$( { _e2e_load_kill_text "$cam_dir/e2e-load-display.pid"
                  printf 'tail -n 1 %q 2>/dev/null; rm -f %q %q\n' \
          "$cam_dir/e2e-load-display.log" "$cam_dir/e2e-load-display.pid" "$cam_dir/ndi-recv-probe"; } \
          | _e2e_load_ssh "${CAM_PW:-}" "root@${host}" 2>&1)" || out="(no answer)"
        printf '%s monitor: %s\n' "$name" "$out" >> "$report" ;;
      stream)
        out="$( { for n in phones shading; do
                    _e2e_load_kill_text "$st_dir/e2e-load-$n.pid"
                  done
                  printf 'sleep 1; for n in phones shading; do grep -ahE "^($n:|phone=)" %q/e2e-load-$n.log 2>/dev/null; rm -f %q/e2e-load-$n.pid %q/e2e-load-$n.sh; done; rm -f %q/e2e-load-phone; true\n' "$st_dir" "$st_dir" "$st_dir" "$st_dir"
                } | _e2e_load_ssh "${STREAM_PW:-}" "${STREAM_USER:-newlevel}@${name}" 2>&1)" || out="(no answer)"
        printf 'stream box %s:\n%s\n' "$name" "$out" >> "$report" ;;
    esac
  done < "$state"
  rm -f "$state"
  echo "[load] issue 1569: the event load stopped:"
  sed 's/^/    /' "$report"
  return 0
}
