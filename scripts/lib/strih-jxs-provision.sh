#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + overridable constants only) -- the
# scripts/lib/*.sh convention: sourcing runs in the CALLER's shell (setup-strih / verify-strih,
# `set -euo pipefail`), so strict mode here would leak into it. Every function is safe as a bare
# statement under the caller's errexit.
#
# scripts/lib/strih-jxs-provision.sh -- issue 1387: the JPEG XS path on the Linux OBS workstation boxes,
# provisioned from the box FACTS (scripts/strih-boxes/<box>.env, the ONE loader strih-box-facts.sh).
# Until this lib the strih inputs, their 36 ms pin, the strih program output's settings file and the
# stream's `JXS PGM src` were hand state (the slice runbooks over obs-websocket + a hand-written file).
#
#   setup-strih step 6 (strih_jxs_provision, ONE call line):
#     * installs scripts/obs_jxs_inputs.py (the launch-time seeder strih-obs-start.sh runs after the
#       strih_scenes seed) and renders /opt/camera-box/jxs-seed.json from the facts: `JXS camN src` per
#       STRIH_JXS_CAMERAS entry on the strih role (port, camera N, STRIH_JXS_CAMERA_PIN_MS, grid ON),
#       `JXS PGM src` on the stream role (STRIH_JXS_PROGRAM_PORT, camera = the program stream id,
#       STRIH_JXS_PROGRAM_PIN_MS, grid OFF); a box that declares none gets no manifest;
#     * on the strih role, upserts ~/.config/obs-studio/plugin_config/distroav/jxs-output.json (the
#       ONLY persistent store of the program output, vendor/distroav/src/jxs-output.cpp): enabled +
#       jxs_target = the VENUE's stream box (the stream-role fact file of this box's STRIH_VENUE: its
#       name (SNV) or STRIH_IP (PP) + STRIH_JXS_PROGRAM_PORT) + jxs_stream_id; the operator's bpp / cores / pace keys are
#       kept. A venue whose stream box declares no program port gets an enabled file DISABLED (every
#       other key kept), anything else left alone. setup runs as root in the user's tree: a symlinked
#       file is refused, the reads are O_NOFOLLOW, an unparseable file is moved aside (mv -T).
#   verify-strih item 49 (strih_jxs_config_verify_row, next to the lost-slices row): `(jxs-seed)`,
#     `(jxs-inputs)` + `(jxs-place)` + (strih) `(jxs-output-live)` over obs-websocket
#     (obs_jxs_inputs.py --verify against the facts' render and the derived target; an unreachable
#     websocket FAILs while an obs process runs), `(jxs-output)` (the file the output is made from),
#     and `(jxs-cores)`: a `jxs_cores_derived` record left by the removed issue-1485 Dante CPU reservation
#     FAILs (step 6 removes it), and so does a jxs_cores that is not the OBS mask (issue 1569, below).
#   issue 1569 (the strih CPU map, 1.12.2026): the program encoder's threads take jxs_cores, and the sender
#     reads an empty value as EVERY online CPU, so they escaped OBS's own mask onto the NIC IRQ CPUs (live
#     strih-snv: jxs-send on CPU 2-3 at ~39 % softirq, the paced send slowed, dropped_busy up to 430 program
#     frames per 10 min). Step 6 writes jxs_cores = the OBS mask (/etc/strih-isolated-cpus.conf, the file the
#     launcher's taskset reads); verify FAILs any other value. A box whose mask file does not exist yet (a
#     first setup run: step 11 writes it) keeps the operator's value and is not graded on it.
# Tests: tests/python/test_strih_jxs_provision_1387.py, tests/python/test_obs_jxs_inputs_1387.py.

# Overridable (test seams); the defaults are the box paths.
STRIH_JXS_OBS_MASK_FILE="${STRIH_JXS_OBS_MASK_FILE:-/etc/strih-isolated-cpus.conf}"
STRIH_JXS_SEED_MANIFEST="${STRIH_JXS_SEED_MANIFEST:-/opt/camera-box/jxs-seed.json}"
STRIH_JXS_SEEDER_BIN="${STRIH_JXS_SEEDER_BIN:-/usr/local/bin/obs_jxs_inputs.py}"
# The program link's stream id: the strih output's jxs_stream_id AND the stream input's jxs_camera
# (CB_JXS_OUT_STREAM_ID_DEFAULT in vendor/distroav/src/jxs-output-decide.h, pinned by pytest).
STRIH_JXS_PROGRAM_STREAM_ID=100
# The strih output's settings file under the OBS config dir.
STRIH_JXS_OUTPUT_REL="plugin_config/distroav/jxs-output.json"

# issue 1553 (vstack#45): the program sender's nice + EEVDF slice, its RLIMIT_NICE grant and verify rows.
if ! declare -F strih_jxs_send_sched_rows >/dev/null; then
  # shellcheck source=scripts/lib/strih-jxs-send-sched.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-jxs-send-sched.sh"
fi
# issue 1561: each input's declared sender (jxs_sender) + verify item 49's `(jxs-sender)` rows.
if ! declare -F strih_jxs_program_sender >/dev/null; then
  # shellcheck source=scripts/lib/strih-jxs-sender.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-jxs-sender.sh"
fi

# strih_jxs_checkout -> the checkout root this lib lives in (scripts/lib/../..).
strih_jxs_checkout() {
  (cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
}

# strih_jxs_input_name (the input naming rule) lives in strih-box-facts.sh (issue 1387 slice 1b).

# _strih_jxs_entry NAME PORT CAMERA PIN GRID MAX_BPP HOLD SENDER [LABEL] -> one manifest entry (JSON object, one line).
# MAX_BPP = the receiver bpp cap the input reports (0 = none): STRIH_JXS_CAMERA_MAX_BPP on a camera input
# (issue 1569 audit), always 0 on the program input. HOLD = jxs_hold_ms, the receiver's hold for the
# sender's resends (issue 1553): strih_jxs_program_resend_hold on the program input, strih_jxs_camera_resend_hold
# on a camera input (vstack#64: the cambox sender resends since vstack v0.1.40; 0 = the switch off).
# SENDER (issue 1561, obs#134 / vstack#47) = jxs_sender, the one IPv4 address the input takes datagrams from
# (strih_jxs_program_sender / strih_jxs_camera_sender, scripts/lib/strih-jxs-sender.sh; empty = any sender).
# LABEL (issue 1561) = what the input receives, by name (the program input: `<venue strih prefix> program`, which
# the obs Kamera list shows since obs#134); no LABEL = no key (the camera entries).
_strih_jxs_entry() {
  printf '{"name": "%s", "scene": "%s", ' "$1" "${1% src}"
  [ -z "${9-}" ] || printf '"label": "%s", ' "$9"
  printf '"settings": {"jxs_port": %s, "jxs_camera": %s, "jxs_max_bpp": %s, "jxs_hold_ms": %s, "jxs_sender": "%s", "genlock_fifo": true, "genlock_latency_ms_src": %s, "genlock_grid": %s}}' \
    "$2" "$3" "$6" "$7" "${8-}" "$4" "$5"
}

# strih_jxs_program_label -> `<STRIH_NDI_PREFIX> program` of the ONE strih-role fact file of the loaded box's
# STRIH_VENUE (issue 1561: the stream's program input names its sender, never "cam100"); rc 1 as
# strih_jxs_venue_strih_fact (no strih in the venue, or two).
strih_jxs_program_label() {
  local prefix
  prefix="$(strih_jxs_venue_strih_fact STRIH_NDI_PREFIX)" || return 1
  printf '%s program\n' "$prefix"
}

# strih_jxs_seed_manifest_json -> the loaded box's declared JPEG XS inputs as the jxs-seed.json text
# obs_jxs_inputs.py reads; NOTHING (rc 0) when the box declares none. rc 1 when the facts do not load.
strih_jxs_seed_manifest_json() {
  local jc pin cbpp chold pport ppin phold psender plabel csender e n port ents=""
  jc="$(strih_box_fact STRIH_JXS_CAMERAS)" || return 1
  pin="$(strih_box_fact STRIH_JXS_CAMERA_PIN_MS)" || return 1
  cbpp="$(strih_box_fact STRIH_JXS_CAMERA_MAX_BPP)" || return 1
  pport="$(strih_box_fact STRIH_JXS_PROGRAM_PORT)" || return 1
  ppin="$(strih_box_fact STRIH_JXS_PROGRAM_PIN_MS)" || return 1
  if [ "$jc" != none ]; then
    chold="$(strih_jxs_camera_resend_hold)" || return 1
    for e in $jc; do
      n="${e%%:*}"; port="${e#*:}"
      csender="$(strih_jxs_camera_sender "$n")" || return 1
      ents="${ents:+${ents}, }$(_strih_jxs_entry "$(strih_jxs_input_name "$n")" "$port" "$n" "$pin" true "$cbpp" "$chold" "$csender")"
    done
  fi
  if [ "$pport" != none ]; then
    phold="$(strih_jxs_program_resend_hold)" || return 1
    [ "$phold" != none ] || phold=0
    psender="$(strih_jxs_program_sender)" || return 1
    plabel="$(strih_jxs_program_label)" || return 1
    ents="${ents:+${ents}, }$(_strih_jxs_entry "$(strih_jxs_input_name PGM)" "$pport" "$STRIH_JXS_PROGRAM_STREAM_ID" "$ppin" false 0 "$phold" "$psender" "$plabel")"
  fi
  [ -n "$ents" ] || return 0
  printf '{"issue": 1387, "inputs": [%s]}\n' "$ents"
}

# strih_jxs_program_target [pin] -> where the loaded STRIH box sends its JPEG XS program: `<box>.lan:<port>` at SNV,
# `<STRIH_IP>:<port>` at PP, of the ONE stream-role fact file of the same STRIH_VENUE that declares STRIH_JXS_PROGRAM_PORT, or `none`
# (the stream role; a venue with no stream box, or one that declares none). With `pin` (issue 1553): that
# stream box's STRIH_JXS_PROGRAM_PIN_MS instead; with `resend`: its STRIH_JXS_PROGRAM_RESEND switch (both
# `none` where the target is none). rc 1 + a stderr line for
# two stream boxes in one venue or a fact file that does not parse. Runs in a subshell (the loader's
# globals stay as they are).
strih_jxs_program_target() {
  local role venue want="${1-}"
  role="$(strih_box_fact STRIH_ROLE)" || return 1
  venue="$(strih_box_fact STRIH_VENUE)" || return 1
  if [ "$role" != strih ]; then
    printf 'none\n'
    return 0
  fi
  (
    set +f
    shopt -u nullglob failglob 2>/dev/null || true
    hits="" target=none pin=none resend=none
    for f in "$(strih_box_dir)"/*.env; do
      [ -f "$f" ] || continue
      parsed="$(strih_box_parse_file "$f")" || { echo "strih-jxs: ${f} does not parse (issue 1387)" >&2; exit 1; }
      frole="" fvenue="" fip="" fport="" fpin="" fresend=""
      while IFS= read -r line; do
        case "$line" in
          STRIH_ROLE=*) frole="${line#*=}" ;;
          STRIH_VENUE=*) fvenue="${line#*=}" ;;
          STRIH_IP=*) fip="${line#*=}" ;;
          STRIH_JXS_PROGRAM_PORT=*) fport="${line#*=}" ;;
          STRIH_JXS_PROGRAM_PIN_MS=*) fpin="${line#*=}" ;;
          STRIH_JXS_PROGRAM_RESEND=*) fresend="${line#*=}" ;;
        esac
      done <<<"$parsed"
      [ "$frole" = stream ] && [ "$fvenue" = "$venue" ] || continue
      hits="${hits:+${hits} }${f##*/}"
      case "${fport:-none}" in
        none) target=none pin=none resend=none ;;
        *)
          # issue 1584 (owner 22.12.2026: names, not typed addresses): the SNV router serves <box>.lan for every
          # fixed box, the sender resolves it at each start and its retry covers a router that is not up yet.
          # PP keeps the address: its router (admin Marcel) serves no such names.
          case "$fvenue" in snv) fhost="${f##*/}" fhost="${fhost%.env}.lan" ;; *) fhost="$fip" ;; esac
          target="${fhost}:${fport}" pin="${fpin:-none}" resend="${fresend:-none}" ;;
      esac
    done
    case "$hits" in
      *" "*) echo "strih-jxs: venue ${venue} has two stream boxes (${hits}) -- the program link has one target (issue 1387)" >&2; exit 1 ;;
    esac
    case "$want" in pin) printf '%s\n' "$pin" ;; resend) printf '%s\n' "$resend" ;; *) printf '%s\n' "$target" ;; esac
  )
}

# strih_jxs_program_resend_hold -> the loaded box's program-link resend reserve R in ms (issue 1553,
# ROZHODNUTE 7522032124): the stream box's STRIH_JXS_PROGRAM_RESEND off = 0; on = strih_jxs_resend_hold_from_pin
# of its program pin (the strih reads both from its venue's stream fact file, the stream box its own); `none`
# where no program link exists (no port / no pin). The SAME R on both ends. rc 1 when the facts do not load.
strih_jxs_program_resend_hold() {
  local resend=none role pin
  role="$(strih_box_fact STRIH_ROLE)" || return 1
  if [ "$role" = strih ]; then
    pin="$(strih_jxs_program_target pin)" || return 1
    resend="$(strih_jxs_program_target resend)" || return 1
  elif [ "$(strih_box_fact STRIH_JXS_PROGRAM_PORT)" = none ]; then
    pin=none
  else
    pin="$(strih_box_fact STRIH_JXS_PROGRAM_PIN_MS)" || return 1
    resend="$(strih_box_fact STRIH_JXS_PROGRAM_RESEND)" || return 1
  fi
  if [ "$pin" = none ]; then
    printf 'none\n'
  elif [ "$resend" = off ]; then
    printf '0\n'
  else
    strih_jxs_program_hold_of_pin "$pin" || return 1
  fi
}

# strih_jxs_camera_resend_hold -> the loaded box's camera-link resend reserve R in ms (issue 1553, vstack#64):
# strih_jxs_camera_resend_hold_of over its STRIH_JXS_CAMERAS, STRIH_JXS_CAMERA_PIN_MS and STRIH_JXS_CAMERA_RESEND:
# `none` with no camera link (a stream box, a strih without cameras), 0 with the switch off, else derived from the
# camera pin (strih-snv 70 -> 27). Each of its camboxes reads the SAME value from this fact file
# (cambox_jxs_resend_hold). rc 1 when the facts do not load or derive nothing.
strih_jxs_camera_resend_hold() {
  local jc pin sw
  jc="$(strih_box_fact STRIH_JXS_CAMERAS)" || return 1
  pin="$(strih_box_fact STRIH_JXS_CAMERA_PIN_MS)" || return 1
  sw="$(strih_box_fact STRIH_JXS_CAMERA_RESEND)" || return 1
  strih_jxs_camera_resend_hold_of "$jc" "$pin" "$sw"
}

# strih_jxs_obs_mask -> the OBS mask (the first line of STRIH_JXS_OBS_MASK_FILE, whitespace dropped), or
# nothing when the file is absent / unreadable / not a cpulist (issue 1569).
strih_jxs_obs_mask() {
  local m=""
  m="$(head -n 1 "$STRIH_JXS_OBS_MASK_FILE" 2>/dev/null | tr -d '[:space:]' || true)"
  case "$m" in ''|*[!0123456789,-]*) return 0 ;; esac
  printf '%s\n' "$m"
}

# strih_jxs_output_render FILE TARGET STREAM_ID [disable] [CORES] -> the jxs-output.json text (+ newline) with
# enabled, jxs_target and jxs_stream_id set, every other key of the existing FILE kept (the operator's
# bpp / cores / pace), the plugin's keys defaulted when absent; the plugin's key order first, then any
# other key. `disable` keeps every other key and sets enabled false. setup runs as root in the desktop
# user's tree, so FILE is opened O_NOFOLLOW and must be a regular file: rc 4 (nothing printed) for a
# symlink or anything else; rc 3 when it is not a JSON object.
# jxs_cores is the operator's (empty = every online CPU). The issue-1485 Dante CPU reservation (removed:
# no CPU pinning since dstack v0.6.28) wrote a derived value + a `jxs_cores_derived` record: a value that
# still equals its record is reset to "", and the record is always dropped (in `disable` mode too).
# CORES (issue 1569, not in `disable` mode) replaces jxs_cores: step 6 passes the OBS mask.
# HOLD CAP (issue 1553, not in `disable` mode) = the derived R (strih_jxs_program_resend_hold) and
# STRIH_JXS_PROGRAM_RESEND_CAP: written as resend_hold_ms / resend_cap (the sender's resend reserve); an empty or
# `none` value leaves that key as it is, `drop` removes it (step 6 drops the cap with the resend off: hold 0).
# NICE SLICE (issue 1553, vstack#45 / obs#124, not in `disable` mode) = STRIH_JXS_SEND_NICE / _SLICE_100US: written as
# send_nice / send_slice_100us with send_fifo_prio 0 (issue 1357: rtprio stays off); empty or `none` = no change.
strih_jxs_output_render() {
  python3 - "${1-}" "${2-}" "${3-}" "${4-}" "${5-}" "${6-}" "${7-}" "${8-}" "${9-}" <<'PY'
import json, os, stat, sys
path, target, mode, cores = sys.argv[1], sys.argv[2], sys.argv[4], sys.argv[5]
sched = [(k, v) for k, v in (("send_nice", sys.argv[8]), ("send_slice_100us", sys.argv[9])) if v not in ("", "none")]
resend = [(k, v) for k, v in (("resend_hold_ms", sys.argv[6]), ("resend_cap", sys.argv[7]))
          if v not in ("", "none")]
drop = [k for k, v in resend if v == "drop"]
resend = [(k, v) for k, v in resend if v != "drop"]
sid = int(sys.argv[3] or 0)


def drop_derived(out, old):
    derived = old.get("jxs_cores_derived")
    if isinstance(derived, str) and (old.get("jxs_cores", "") or "") == derived:
        out["jxs_cores"] = ""
    out.pop("jxs_cores_derived", None)
    return out


old = {}
try:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
except FileNotFoundError:
    fd = None
except OSError:
    sys.exit(4)  # ELOOP: a symlink, never followed
if fd is not None:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        sys.exit(4)
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        try:
            old = json.load(fh)
        except ValueError:
            sys.exit(3)
    if not isinstance(old, dict):
        sys.exit(3)
if mode == "disable":
    out = dict(old, enabled=False)
else:
    out = {"enabled": True, "jxs_target": target, "jxs_stream_id": sid,
           "jxs_bpp_min": old.get("jxs_bpp_min", 0), "jxs_bpp_max": old.get("jxs_bpp_max", 0),
           "jxs_cores": old.get("jxs_cores", ""), "jxs_pace_mbps": old.get("jxs_pace_mbps", 0)}
    for k, v in old.items():
        out.setdefault(k, v)
out = drop_derived(out, old)
if cores and mode != "disable":
    out["jxs_cores"] = cores
if mode != "disable":
    for k, v in resend:
        out[k] = int(v)
    for k in drop:
        out.pop(k, None)
    for k, v in sched:
        out[k] = int(v)
    if sched:
        out["send_fifo_prio"] = 0
print(json.dumps(out))
PY
}

# strih_jxs_provision OBS_CFG DESKTOP_USER USER_HOME CHECKOUT -> setup-strih step 6 (module doc). rc 1 + a
# named line on a failed step; the caller fails the run.
strih_jxs_provision() {
  local cfg="${1:?OBS config dir required}" user="${2:?desktop user required}" home="${3:?user home required}"
  local src="${4:?checkout dir required}/scripts/obs_jxs_inputs.py" man target out rc st file mask rhold rcap sfacts snice sslice
  [ -f "$src" ] || { echo "strih-jxs: ${src} not found next to the scripts (issue 1387)" >&2; return 1; }
  mkdir -p "$(dirname "$STRIH_JXS_SEEDER_BIN")" "$(dirname "$STRIH_JXS_SEED_MANIFEST")" || return 1
  st="$(strih_session_apps_put "$src" "$STRIH_JXS_SEEDER_BIN" 0755)" || return 1
  echo "  JPEG XS seeder ${STRIH_JXS_SEEDER_BIN}: ${st} (strih-obs-start.sh runs it after the strih_scenes seed)"
  man="$(strih_jxs_seed_manifest_json)" || { echo "strih-jxs: the box facts do not load (issue 1387)" >&2; return 1; }
  if [ -z "$man" ]; then
    rm -f "$STRIH_JXS_SEED_MANIFEST" || return 1
    echo "  JPEG XS inputs: none declared by this box's facts -- no manifest, the seeder does nothing"
  elif [ -f "$STRIH_JXS_SEED_MANIFEST" ] && [ "$(cat "$STRIH_JXS_SEED_MANIFEST")" = "$man" ]; then
    echo "  JPEG XS inputs: ${STRIH_JXS_SEED_MANIFEST} unchanged"
  else
    printf '%s\n' "$man" >"${STRIH_JXS_SEED_MANIFEST}.new" && chmod 0644 "${STRIH_JXS_SEED_MANIFEST}.new" \
      && mv -f "${STRIH_JXS_SEED_MANIFEST}.new" "$STRIH_JXS_SEED_MANIFEST" \
      || { rm -f "${STRIH_JXS_SEED_MANIFEST}.new"; echo "strih-jxs: cannot write ${STRIH_JXS_SEED_MANIFEST}" >&2; return 1; }
    echo "  JPEG XS inputs: ${STRIH_JXS_SEED_MANIFEST} written (the next OBS start creates / heals them)"
  fi
  target="$(strih_jxs_program_target)" || return 1
  strih_jxs_send_nice_grant_apply "$user" || return 1
  if [ "$(strih_box_fact STRIH_ROLE)" != strih ]; then
    return 0
  fi
  file="${cfg}/${STRIH_JXS_OUTPUT_REL}"
  # root in the desktop user's tree: a planted symlink is never followed (read or write).
  if [ -L "$file" ]; then
    echo "strih-jxs: ${file} is a symlink -- refusing to read or write through it as root (issue 1387)" >&2
    return 1
  fi
  if [ "$target" = none ]; then
    if [ "$(_strih_jxs_output_state "$file")" = enabled ]; then
      # converge to what verify grades: a venue with no program declares the link off
      out="$(strih_jxs_output_render "$file" none 0 disable)" || { echo "strih-jxs: cannot render ${file}" >&2; return 1; }
      printf '%s\n' "$out" | obs_box_write_if_changed "$file" 0644 "${user}:$(id -gn "$user")" \
        "JPEG XS program output (disabled: the venue declares no STRIH_JXS_PROGRAM_PORT)" || return 1
    else
      echo "  JPEG XS program output: the venue's stream box declares no STRIH_JXS_PROGRAM_PORT -- nothing enabled, ${file} left as it is"
    fi
    return 0
  fi
  strih_user_home_dir "$home" "$user" "${file%/*}" || return 1
  mask="$(strih_jxs_obs_mask)"
  rhold="$(strih_jxs_program_resend_hold)" || return 1
  case "$rhold" in none) rcap="" ;; 0) rcap=drop ;; *) rcap="$STRIH_JXS_PROGRAM_RESEND_CAP" ;; esac
  echo "  JPEG XS program output: resend_hold_ms = ${rhold} (the stream pin's A/V slack, issue 1553; the running output takes it at its next start)"
  sfacts="$(strih_jxs_send_sched_facts)" || return 1
  snice="${sfacts%% *}" sslice="${sfacts#* }"
  echo "  JPEG XS program output: send_nice ${snice}, send_slice_100us ${sslice}, send_fifo_prio 0 (vstack#45, issue 1553; the running output takes them at its next start)"
  if [ -n "$mask" ]; then
    echo "  JPEG XS program output: jxs_cores = the OBS mask ${mask} (issue 1569; the running output takes it at its next start)"
  else
    echo "  JPEG XS program output: no OBS mask in ${STRIH_JXS_OBS_MASK_FILE} yet -- jxs_cores kept; the next setup run sets it (issue 1569)"
  fi
  rc=0
  out="$(strih_jxs_output_render "$file" "$target" "$STRIH_JXS_PROGRAM_STREAM_ID" "" "$mask" "$rhold" "$rcap" "$snice" "$sslice")" || rc=$?
  if [ "$rc" = 3 ]; then
    # moved aside (a rename never follows a link at the destination; -T never moves INTO a directory)
    mv -T "$file" "${file}.bak-$(date +%Y%m%dT%H%M%S)" || return 1
    echo "  WARN: ${file} is not a JSON object -- moved aside, rewritten"
    rc=0
    out="$(strih_jxs_output_render "$file" "$target" "$STRIH_JXS_PROGRAM_STREAM_ID" "" "$mask" "$rhold" "$rcap" "$snice" "$sslice")" || rc=$?
  fi
  [ "$rc" = 0 ] && [ -n "$out" ] || { echo "strih-jxs: cannot render ${file} (rc ${rc}: 4 = not a regular file)" >&2; return 1; }
  printf '%s\n' "$out" | obs_box_write_if_changed "$file" 0644 "${user}:$(id -gn "$user")" "JPEG XS program output (-> ${target})" || return 1
}

# _strih_jxs_output_state FILE -> enabled | disabled | absent | unreadable (a symlink or anything that is
# not a regular JSON object). O_NOFOLLOW, like the render.
_strih_jxs_output_state() {
  python3 - "${1-}" <<'PY' 2>/dev/null || printf 'unreadable\n'
import json, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
except FileNotFoundError:
    print("absent"); sys.exit(0)
except OSError:
    print("unreadable"); sys.exit(0)
if not stat.S_ISREG(os.fstat(fd).st_mode):
    print("unreadable"); sys.exit(0)
try:
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        d = json.load(fh)
except ValueError:
    print("unreadable"); sys.exit(0)
print("enabled" if isinstance(d, dict) and d.get("enabled") is True else "disabled" if isinstance(d, dict) else "unreadable")
PY
}

# strih_jxs_config_verify_row USER_HOME -> verify-strih item 49's config rows (the caller's ok / bad /
# note); always rc 0.
strih_jxs_config_verify_row() {
  local home="${1-}" co man tmp out line level text target file have
  local -a seed_args
  co="$(strih_jxs_checkout)"
  man="$(strih_jxs_seed_manifest_json)" || { bad "(jxs-seed) the box facts do not load -- cannot grade the JPEG XS path (issue 1387)"; return 0; }
  # (jxs-seed): the installed manifest = the facts' render, the installed seeder = the checkout's.
  if [ -z "$man" ]; then
    if [ -e "$STRIH_JXS_SEED_MANIFEST" ]; then
      bad "(jxs-seed) ${STRIH_JXS_SEED_MANIFEST} exists, but this box's facts declare no JPEG XS input -- re-run setup-strih.sh step 6 (issue 1387)"
    else
      note "(jxs-seed) this box's facts declare no JPEG XS input (STRIH_JXS_CAMERAS / STRIH_JXS_PROGRAM_PORT none) -- nothing to grade (issue 1387)"
    fi
  elif [ ! -f "$STRIH_JXS_SEED_MANIFEST" ] || [ "$(cat "$STRIH_JXS_SEED_MANIFEST" 2>/dev/null)" != "$man" ]; then
    bad "(jxs-seed) ${STRIH_JXS_SEED_MANIFEST} is missing or differs from the box facts -- re-run setup-strih.sh step 6 (issue 1387)"
  elif ! cmp -s "$STRIH_JXS_SEEDER_BIN" "${co}/scripts/obs_jxs_inputs.py"; then
    bad "(jxs-seed) ${STRIH_JXS_SEEDER_BIN} is missing or differs from the checkout -- re-run setup-strih.sh step 6 (issue 1387)"
  else
    ok "(jxs-seed) ${STRIH_JXS_SEED_MANIFEST} = the box facts, the launch seeder installed"
  fi
  # The venue's program target (strih role only; `none` elsewhere).
  target=none
  if [ "$(strih_box_fact STRIH_ROLE)" = strih ]; then
    target="$(strih_jxs_program_target)" || { bad "(jxs-output) the venue's program target does not resolve (above) (issue 1387)"; target=unresolved; }
  fi
  # (jxs-inputs) + (jxs-place) + (jxs-output-live): over obs-websocket (verify-strih's WS_HOST), against
  # the FACTS' render (never the installed copy) and the derived program target.
  if [ -n "$man" ] || { [ "$target" != none ] && [ "$target" != unresolved ]; }; then
    tmp="$(mktemp -d)" || { bad "(jxs-inputs) cannot create a scratch dir"; return 0; }
    [ -z "$man" ] || printf '%s\n' "$man" >"${tmp}/jxs-seed.json"
    seed_args=(--verify --manifest "${tmp}/jxs-seed.json" --host "${WS_HOST:-127.0.0.1}" --port "${STRIH_JXS_OBS_PORT:-4455}")
    case "$target" in none | unresolved) ;; *) seed_args+=(--output-target "$target" --output-stream-id "$STRIH_JXS_PROGRAM_STREAM_ID") ;; esac
    out="$(timeout 30 python3 "${co}/scripts/obs_jxs_inputs.py" "${seed_args[@]}" 2>&1 || true)"
    rm -rf "$tmp"
    [ -n "$out" ] || bad "(jxs-inputs) obs_jxs_inputs.py --verify printed nothing (issue 1387)"
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      level="${line%% *}"; text="${line#* }"
      case "$level" in
        PASS) ok "$text" ;;
        NOTE)
          # an unreachable websocket is a NOTE only while OBS is down (the studio-mode row's rule)
          if [[ "$text" == "(jxs-inputs) OBS WebSocket "* ]] && strih_operator_obs_running; then
            bad "${text%% -- OBS not running?*} -- OBS runs but its websocket does not answer (issue 1387)"
          else
            note "$text"
          fi
          ;;
        FAIL) bad "$text" ;;
        *) bad "(jxs-inputs) unexpected verifier output: ${line}" ;;
      esac
    done <<<"$out"
  fi
  # (jxs-output): the program output's settings file (the plugin re-creates the output from it at every
  # OBS start) vs the venue's stream box.
  case "$target" in unresolved) return 0 ;; esac
  [ "$(strih_box_fact STRIH_ROLE)" = strih ] || return 0
  file="${home}/.config/obs-studio/${STRIH_JXS_OUTPUT_REL}"
  have="$(_strih_jxs_output_fields "$file")"
  if [ "$target" = none ]; then
    case "$have" in
      "true "*) bad "(jxs-output) ${file} enables the program output (${have}), but the venue declares no JPEG XS program (STRIH_JXS_PROGRAM_PORT none) -- hand state; setup-strih step 6 disables it (issue 1387)" ;;
      *) note "(jxs-output) the venue declares no JPEG XS program (STRIH_JXS_PROGRAM_PORT none) -- nothing to grade (issue 1387)" ;;
    esac
  elif [ "$have" = "true ${target} ${STRIH_JXS_PROGRAM_STREAM_ID}" ]; then
    ok "(jxs-output) ${file}: enabled, the program to ${target} (stream id ${STRIH_JXS_PROGRAM_STREAM_ID}) -- the venue's stream box"
  else
    bad "(jxs-output) ${file} reads '${have:-unreadable}', not 'true ${target} ${STRIH_JXS_PROGRAM_STREAM_ID}' (enabled, target, stream id) -- re-run setup-strih.sh step 6, then restart OBS (issue 1387)"
  fi
  case "$have" in "true "*) _strih_jxs_cores_row "$file"; _strih_jxs_resend_row "$file"; strih_jxs_send_sched_rows "$file" "$(stat -c %U "$home" 2>/dev/null || true)" ;; esac
  return 0
}

# _strih_jxs_resend_row FILE -> verify item 49's `(jxs-resend)` row (issue 1553): the program output's
# resend_hold_ms = the derived R (strih_jxs_program_resend_hold) and resend_cap = STRIH_JXS_PROGRAM_RESEND_CAP (whole
# numbers); with the stream box's STRIH_JXS_PROGRAM_RESEND off: resend_hold_ms 0 and no resend_cap. Absent or
# another value FAILs
# (setup-strih step 6 writes them, the output takes them at its next start).
_strih_jxs_resend_row() {
  local file="${1-}" hold cap have
  hold="$(strih_jxs_program_resend_hold)" || { bad "(jxs-resend) the resend hold does not derive from the box facts (above, issue 1553)"; return 0; }
  if [ "$hold" = none ]; then
    note "(jxs-resend) no program link in the venue's stream facts -- no resend reserve to grade (issue 1553)"
    return 0
  fi
  cap="$STRIH_JXS_PROGRAM_RESEND_CAP"
  [ "$hold" != 0 ] || cap=-  # off: no resend_cap at all
  have="$(python3 - "$file" <<'PY' 2>/dev/null || true
import json, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(0)
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        d = json.load(fh)
except (OSError, ValueError):
    sys.exit(0)
if isinstance(d, dict):
    print(" ".join(str(v) if type(v) is int else "-" for v in (d.get("resend_hold_ms"), d.get("resend_cap"))))
PY
)"
  if [ "$hold" = 0 ] && [ "$have" = "0 -" ]; then
    ok "(jxs-resend) ${file}: resend_hold_ms 0, no resend_cap -- the resend is switched off (the stream box's STRIH_JXS_PROGRAM_RESEND off)"
  elif [ "$have" = "${hold} ${cap}" ]; then
    ok "(jxs-resend) ${file}: resend_hold_ms ${hold}, resend_cap ${cap} = the stream pin's A/V slack (the program link's resend reserve)"
  else
    bad "(jxs-resend) ${file}: resend_hold_ms / resend_cap read '${have:-unreadable}', not '${hold} ${cap}' (- = absent; ${hold} = the stream pin - one frame - 60 ms) -- re-run setup-strih.sh step 6, then Stop/StartOutput (issue 1553)"
  fi
}

# _strih_jxs_cores_row FILE -> verify item 49's `(jxs-cores)` row (issue 1485): a `jxs_cores_derived` record
# left by the removed Dante CPU reservation FAILs (setup-strih step 6 resets the derived value and drops it).
# Issue 1569: with an OBS mask file, a jxs_cores other than the mask FAILs (empty = every CPU, so the
# encoder threads run on the NIC IRQ CPUs too); no mask file = not graded on it.
_strih_jxs_cores_row() {
  local file="${1-}" rec cores mask
  rec="$(_strih_jxs_output_key "$file" jxs_cores_derived)"
  cores="$(_strih_jxs_output_key "$file" jxs_cores)"
  mask="$(strih_jxs_obs_mask)"
  if [ -n "$rec" ]; then
    bad "(jxs-cores) ${file}: jxs_cores_derived '${rec}' is a leftover of the removed Dante CPU reservation -- re-run setup-strih.sh step 6 (it resets jxs_cores to every CPU), then Stop/StartOutput (issue 1485)"
  elif [ -n "$mask" ] && [ "$cores" != "$mask" ]; then
    bad "(jxs-cores) ${file}: jxs_cores '${cores}' is not the OBS mask ${mask} (${STRIH_JXS_OBS_MASK_FILE}): the program encoder's threads may run on the housekeeping / NIC IRQ CPUs (issue 1569, strih-cpu-map.md) -- re-run setup-strih.sh step 6, then Stop/StartOutput"
  elif [ -n "$mask" ]; then
    ok "(jxs-cores) ${file}: jxs_cores '${cores}' = the OBS mask, no derived record"
  else
    ok "(jxs-cores) ${file}: jxs_cores '$(_strih_jxs_output_key "$file" jxs_cores)' is the operator's (empty = every online CPU), no derived record"
  fi
}

# _strih_jxs_output_key FILE KEY -> the string value of KEY (empty when absent, not a string, or the file
# unreadable). O_NOFOLLOW: verify runs as root.
_strih_jxs_output_key() {
  python3 - "${1-}" "${2-}" <<'PY' 2>/dev/null || true
import json, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(0)
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        d = json.load(fh)
except (OSError, ValueError):
    sys.exit(0)
v = d.get(sys.argv[2]) if isinstance(d, dict) else None
print(v if isinstance(v, str) else "")
PY
}

# _strih_jxs_output_fields FILE -> `<enabled> <jxs_target> <jxs_stream_id>` (JSON spellings), or absent |
# unreadable (a symlink, not a regular file, not a JSON object). O_NOFOLLOW: verify runs as root too.
_strih_jxs_output_fields() {
  python3 - "${1-}" <<'PY' 2>/dev/null || printf 'unreadable\n'
import json, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
except FileNotFoundError:
    print("absent"); sys.exit(0)
except OSError:
    print("unreadable"); sys.exit(0)
if not stat.S_ISREG(os.fstat(fd).st_mode):
    print("unreadable"); sys.exit(0)
try:
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        d = json.load(fh)
except ValueError:
    print("unreadable"); sys.exit(0)
if not isinstance(d, dict):
    print("unreadable"); sys.exit(0)
print("%s %s %s" % (json.dumps(d.get("enabled")), d.get("jxs_target"), json.dumps(d.get("jxs_stream_id"))))
PY
}

# --- issue 1387 (4.11.2026): after a reboot the program output failed once (`did not start`, ENETUNREACH:
# OBS started before the rig NIC had a carrier) and nothing graded it. Both rows run on verify item 49's line.

# The program output's name as the plugin logs it (obs_jxs_inputs.OUTPUT_NAME, pinned by pytest).
STRIH_JXS_OUTPUT_NAME="camera-box JPEG XS program"

# strih_jxs_output_start_row USER_HOME LOG -> verify item 49's `(jxs-output-start)` row (the caller's ok / bad /
# note), strih role with an ENABLED jxs-output.json only (nothing printed otherwise; `(jxs-output)` grades the
# file). The newest start-state line of the OBS log decides: `started --` = PASS; FAIL for `did not start:
# <reason>` (the one-shot output before obs v0.4.14), `cannot start the sender to ... -- retried every 2 s`
# (v0.4.14 retrying: the output is INACTIVE meanwhile) and `-- the sender is restarted` (a live sender death)
# with no later start; none = NOTE. Always rc 0.
strih_jxs_output_start_row() {
  local home="${1-}" log="${2-}" name="$STRIH_JXS_OUTPUT_NAME" last t reason
  [ "$(strih_box_fact STRIH_ROLE 2>/dev/null)" = strih ] || return 0
  case "$(_strih_jxs_output_fields "${home}/.config/obs-studio/${STRIH_JXS_OUTPUT_REL}")" in "true "*) ;; *) return 0 ;; esac
  if [ -z "$log" ] || [ ! -r "$log" ]; then
    note "(jxs-output-start) no OBS log to read the program output's start from (issue 1387)"
    return 0
  fi
  last="$(LC_ALL=C grep -a -E "jxs-output '${name}': (started -- |cannot start the sender to .* -- retried every |.* -- the sender is restarted)|jxs-output: '${name}' did not start: " "$log" | tail -n 1 || true)"
  t="${last%%: *}"
  case "$last" in
    *" did not start: "*)
      reason="${last#*" did not start: "}"
      reason="${reason% (issue 1387)}"
      bad "(jxs-output-start) '${name}' did not start at ${t}: ${reason} -- and no later start: the program link is down (the stream box gets no JPEG XS program); start it with StartOutput '${name}' over obs-websocket, or restart strih-obs.service (issue 1387)"
      ;;
    *" -- retried every "*)
      reason="${last#*"': cannot start the sender to "}"
      reason="${reason%% -- retried every *}"
      bad "(jxs-output-start) '${name}' is retrying since ${t} (cannot start the sender to ${reason}), INACTIVE: the stream box gets no JPEG XS program until it starts; fix the cause (the rig network, the target) (issue 1387)"
      ;;
    *" -- the sender is restarted"*)
      reason="${last#*"jxs-output '${name}': "}"
      reason="${reason%% -- the sender is restarted*}"
      bad "(jxs-output-start) '${name}': the sender is restarted since ${t} (${reason}) and has not started again: the program link is down (issue 1387)"
      ;;
    *": started -- "*)
      ok "(jxs-output-start) '${name}' started at ${t} (the newest start line of the OBS log)"
      ;;
    *)
      note "(jxs-output-start) no start line of '${name}' in the newest OBS log -- an OBS without the output, or before FINISHED_LOADING; (jxs-output-live) grades the running output (issue 1387)"
      ;;
  esac
  return 0
}

# strih_obs_dropin_verify_row USER_HOME -> verify item 49's `(obs-net-wait)` row: the strih-obs.service drop-in
# (10-box-facts.conf, setup-strih step 8) is byte-identical to strih_obs_box_facts_dropin_text, which since
# issue 1387 carries STRIH_RIG_IP: strih-obs-start.sh waits for that address before it starts OBS. Always rc 0.
strih_obs_dropin_verify_row() {
  local f="${1-}/.config/systemd/user/strih-obs.service.d/10-box-facts.conf" want ip
  if ! want="$(strih_obs_box_facts_dropin_text 2>/dev/null)"; then
    bad "(obs-net-wait) the box facts do not render the strih-obs drop-in (issue 1387)"
    return 0
  fi
  ip="$(strih_lx_ip 2>/dev/null || true)"
  if [ -f "$f" ] && [ "$(cat "$f" 2>/dev/null)" = "$want" ]; then
    ok "(obs-net-wait) ${f}: OBS waits for the rig address ${ip} before it starts"
  else
    bad "(obs-net-wait) ${f} is missing or differs from the box facts (no STRIH_RIG_IP: OBS starts before the rig network is up) -- re-run setup-strih.sh step 8 (issue 1387)"
  fi
  return 0
}
