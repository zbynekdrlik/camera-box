#!/bin/bash
# shellcheck extended-analysis=false # issue 1395: dataflow over this file's sourced closure passed 1 GB RSS, see scripts/lib/shellcheck-pin.sh
# verify-strih.sh (issue 1317) -- see the extended header below the strict-mode line.
# strih-snv acceptance gate: RUN ON the box, read-only, fail loud on any missing item.
set -euo pipefail
#
# The imag verify-imag.sh pattern: pure decision predicates live in scripts/lib/strih-provision.sh
# (sourced + unit-tested from tests/strih_provision_pure_functions.rs); this flow feeds LIVE reads
# into them and prints one PASS/FAIL line per acceptance item. Exit 0 = all clear, 1 = a gate item
# failed. Latency pins are REPORT-ONLY (per-source latency is the operator's A/V-align domain).
#
# Usage (on the box):  ./verify-strih.sh [--box <name>]   (default box: strih-snv; issue 1361 -- the
#                      box's facts come from scripts/strih-boxes/<name>.env; a TODO_OWNER fact refuses)
#                      [STRIH_LX_HOST / OBS_WS_HOST override the WS target]

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/strih-box-facts.sh
. "${HERE}/lib/strih-box-facts.sh"   # issue 1361: the ONE per-box fact loader (--box <name>)
# shellcheck source=scripts/lib/strih-provision.sh
. "${HERE}/lib/strih-provision.sh"
# shellcheck source=scripts/lib/strih-dantesync.sh
. "${HERE}/lib/strih-dantesync.sh"   # issue 1372: item 6c grades the dantesync unit
# shellcheck source=scripts/lib/strih-nic-driver.sh
. "${HERE}/lib/strih-nic-driver.sh"   # issue 1391: item 36 grades the rig NIC driver + its links
# shellcheck source=scripts/lib/strih-dlisten-grade.sh
. "${HERE}/lib/strih-dlisten-grade.sh"   # intercom#85: item 9's vestibule row on a box that declares dlisten
# shellcheck source=scripts/lib/strih-drm-output.sh
. "${HERE}/lib/strih-drm-output.sh"   # issue 1346: item 4c grades the DRM-lease HDMI output
# shellcheck source=scripts/lib/ndi-discovery.sh
. "${HERE}/lib/ndi-discovery.sh"   # issue 1342: item 34 grades the receiver-side NDI config (networks.ips)
# issue 1359: the REPORT-ONLY CEF keyring item (14b) grades the OBS CEF password-store switch.
# shellcheck source=scripts/lib/strih-cef-keyring.sh
. "${HERE}/lib/strih-cef-keyring.sh"
# issue 1357: the ONE grader for the shared OBS-box appliance baseline (verify-imag.sh runs it too).
# shellcheck source=scripts/lib/obs-box-baseline-verify.sh
. "${HERE}/lib/obs-box-baseline-verify.sh"
. "${HERE}/lib/obs-release.sh"   # issue 1553: the running OBS build == the pin
# issue 1479: item 8 grades the agent remoteos-mcp owns (the owned verdict); issue 1361: item 35 the Downstream Keyer plugin.
# shellcheck source=scripts/lib/remoteos-mcp.sh
. "${HERE}/lib/remoteos-mcp.sh"
# shellcheck source=scripts/lib/mediabox-status.sh
. "${HERE}/lib/strih-obs-rig.sh"   # issue 1561: item 49 grades the on/off of OBS
. "${HERE}/lib/obs-box-nstack.sh"   # issue 1667: item 49, whose NDI library OBS runs on
. "${HERE}/lib/mediabox-status.sh"   # issue 1602: item 46 grades the machine service
# shellcheck source=scripts/lib/obs-downstream-keyer.sh
. "${HERE}/lib/obs-downstream-keyer.sh"
# issue 1399: item 28's collection reads (moved out of this file, which sits at its line budget).
# shellcheck source=scripts/lib/strih-obs-collection.sh
. "${HERE}/lib/strih-obs-collection.sh"
# issue 1317: the dantesync item grades a FRESH offset via the SHARED freshness-aware verdict (the
# cambox verify-device (d) shape) instead of reading a Windows/imag dantesync JSON config file a
# flag-based Linux client never creates. clock-offset-guard.sh has its own source-guard, so sourcing
# it defines only its pure functions (dantesync_offset_verdict / ptp_locked_from_journal).
# shellcheck source=scripts/clock-offset-guard.sh
. "${HERE}/clock-offset-guard.sh"

# --- issue 1361: select + load the box facts BEFORE the source-guard (a sourced verify -- the unit
# tests -- sees the same facts the real run uses). An invalid / TODO_OWNER fact refuses here.
STRIH_FACT_BOX="$(strih_box_cli_box "$@")" || { echo "usage: verify-strih.sh [--box <name>]" >&2; exit 1; }
strih_box_load "$STRIH_FACT_BOX" \
  || { echo -e "${RED}FAIL: box '${STRIH_FACT_BOX}': scripts/strih-boxes/${STRIH_FACT_BOX}.env is missing, invalid or still has TODO_OWNER facts (listed above)${NC}" >&2; exit 1; }
STRIH_FACT_BOX="$(strih_box_loaded_name)"   # issue 1414: an old box name loaded its renamed box
obs_box_role_apply || { echo "verify-strih: the role / venue facts of box ${STRIH_FACT_BOX} could not be applied (issue 1412)" >&2; exit 1; }

# --- source-guard: when sourced (the unit tests), stop here -- never run the live checks ----------
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0 2>/dev/null || true
fi

FAILS=0
ok()   { echo -e "  ${GREEN}PASS${NC} $1"; }
bad()  { echo -e "  ${RED}FAIL${NC} $1"; FAILS=$((FAILS+1)); }
note() { echo -e "  ${YELLOW}NOTE${NC} $1"; }
WARNS=0   # issue 1606: a legal state that needs a look (strih-tally switched off): counted, named in the summary, never a FAIL
warn() { echo -e "  ${YELLOW}WARN${NC} $1"; WARNS=$((WARNS+1)); }

WS_HOST="${OBS_WS_HOST:-127.0.0.1}"
GENLOCK_DIR="${STRIH_GENLOCK_DIR:-/opt/obs-genlock}"   # installed bundle root (setup-strih.sh step 4)
USER_HOME="/home/${STRIH_LX_USER:-newlevel}"
export OBS_RIG_CONFIG_FILE="${USER_HOME}/.local/state/obs-rig/config.json"   # issue 1644: the settings saved through :8899
OBS_LOG_DIR="${OBS_LOG_DIR:-${USER_HOME}/.config/obs-studio/logs}"
newest_log() { ls -1t "${OBS_LOG_DIR}"/*.txt 2>/dev/null | head -1; }
tcp_open()   { timeout 4 bash -c "exec 3<>/dev/tcp/${1}/${2}" 2>/dev/null; }
# The ONE "is OBS running" predicate (item 1): the supervisor unit OR an obs process.
obs_running() {
  systemctl --user is-active strih-obs.service >/dev/null 2>&1 \
    || pgrep -x obs >/dev/null 2>&1 \
    || pgrep -f 'bin/64bit/obs\|/obs$' >/dev/null 2>&1
}

NDI_PREFIX_V="$(strih_lx_ndi_prefix)"
echo -e "${GREEN}=== verify-strih.sh (issue 1317) acceptance gate -- box $(strih_lx_hostname) ===${NC}"

# 0) launcher pair present + executable (issue 1317): strih-obs.service ExecStart/ExecStop reference
#    /usr/local/bin/strih-obs-start.sh + strih-obs-stop.sh; a missing/dangling launcher makes the
#    unit flap 203/EXEC. Checked FIRST so a dangling ExecStart names ITSELF here, instead of only
#    surfacing as the generic "OBS not running under the supervisor" item below.
LAUNCHER_BIN_DIR="${STRIH_LAUNCHER_BIN_DIR:-/usr/local/bin}"
if _lp_missing="$(strih_launcher_pair_ok "$LAUNCHER_BIN_DIR")"; then
  ok "strih-obs launcher pair present + executable in ${LAUNCHER_BIN_DIR}"
else
  bad "strih-obs launcher pair not installed in ${LAUNCHER_BIN_DIR} (${_lp_missing//$'\n'/, }) -- strih-obs.service ExecStart would flap 203/EXEC; re-run setup-strih.sh step 8"
fi

# 0b) runtime libraries resolve + the recorded runtime packages are installed (issue 1317). The
#     bundle is installed into its /usr prefix (setup-strih.sh step 4), so the loader must resolve
#     EVERY dependency of /usr/bin/obs, the bundle's libobs.so.30 and distroav.so -- an unresolved
#     soname IS the 13-soname load failure this fixes. And every package RUNTIME_PACKAGES.txt records
#     (Qt6/ffmpeg/GL) must be dpkg-installed. Checked BEFORE the "OBS running" item so a bundle that
#     cannot load names WHY instead of only surfacing as the generic "OBS not running" below.
STRIH_LIBDIR="${STRIH_LIBDIR:-/usr/lib/x86_64-linux-gnu}"
STRIH_OBS_BIN_PATH="${STRIH_OBS_BIN_PATH:-/usr/bin/obs}"
if command -v ldd >/dev/null 2>&1; then
  _unresolved=""
  for _obj in "$STRIH_OBS_BIN_PATH" "${STRIH_LIBDIR}/libobs.so.30" "${STRIH_LIBDIR}/obs-plugins/distroav.so"; do
    [ -e "$_obj" ] || continue
    _u="$(ldd "$_obj" 2>/dev/null | strih_ldd_unresolved || true)"
    [ -n "$_u" ] && _unresolved="${_unresolved}${_unresolved:+, }${_u//$'\n'/, }"
  done
  if [ -z "$_unresolved" ]; then
    ok "OBS runtime libraries all resolve (ldd over /usr/bin/obs + libobs.so.30 + distroav.so)"
  else
    bad "OBS has UNRESOLVED runtime libraries -- the bundle cannot load (install the runtime packages / re-run setup-strih.sh step 4): ${_unresolved}"
  fi
else
  note "ldd absent -- cannot check runtime library resolution"
fi
RUNTIME_PKGS_FILE="${GENLOCK_DIR}/RUNTIME_PACKAGES.txt"
if [ -f "$RUNTIME_PKGS_FILE" ]; then
  _missing_pkg=""
  while IFS= read -r _pkg; do
    [ -n "$_pkg" ] || continue
    dpkg -s "$_pkg" >/dev/null 2>&1 || { _missing_pkg="$_pkg"; break; }
  done < <(strih_runtime_packages_from_file "$RUNTIME_PKGS_FILE")
  if [ -z "$_missing_pkg" ]; then
    ok "all bundle runtime packages installed (RUNTIME_PACKAGES.txt)"
  else
    bad "bundle runtime package '${_missing_pkg}' is NOT installed (RUNTIME_PACKAGES.txt) -- re-run setup-strih.sh step 4"
  fi
else
  bad "RUNTIME_PACKAGES.txt missing under ${GENLOCK_DIR} -- a strih bundle always records it since issue 1317; rebuild + re-provision"
fi

# 1) OBS running under the supervisor.
# issue 1656: with vswitcher chosen (strih-cutter), its own page is graded and the rows of a RUNNING OBS are left out
CUTTER=obs; if strih_vswitcher_cuts "$USER_HOME"; then CUTTER=vswitcher; elif stream_streamer_chosen "$USER_HOME"; then CUTTER=streamer; fi   # issue 1777: streamer, the same on a stream computer
if [ "$CUTTER" = vswitcher ]; then
  if obs_running; then bad "vswitcher is chosen and OBS runs next to it -- strih-cutter status"; else ok "OBS is off, vswitcher cuts"; fi
  strih_vswitcher_live_grade "$(curl -fsS --max-time 5 http://127.0.0.1:8780/api/status 2>/dev/null || true)" "$(vswitcher_pin_tag "${HERE}/.." 2>/dev/null || true)"
  strih_vswitcher_cameras_grade "$(curl -fsS --max-time 5 http://127.0.0.1:8780/api/v1/cameras 2>/dev/null || true)" "$(strih_box_fact STRIH_CAMERAS)"
  strih_intercom_picture_live_grade "$(curl -fsS --max-time 5 http://127.0.0.1:8790/api/state 2>/dev/null || true)"   # issue 1658
elif [ "$CUTTER" = streamer ]; then
  if obs_running; then bad "streamer is chosen and OBS runs next to it -- stream-program status"; else ok "OBS is off, streamer makes the broadcast"; fi; stream_streamer_live_grade "$(curl -fsS --max-time 5 http://127.0.0.1:8785/api/status 2>/dev/null || true)" "$(released_app_tag streamer "${HERE}/.." 2>/dev/null || true)"; stream_streamer_rate_grade "$(curl -fsS --max-time 5 http://127.0.0.1:8785/api/v1/outputs 2>/dev/null || true)" "$(strih_box_fact STRIH_STREAMER_PICTURE_BITS)"
elif obs_running; then
  ok "OBS running (strih-obs.service / obs process)"
else
  bad "OBS not running under the strih-obs.service supervisor"
fi

LOG="$(newest_log)"   # 2) render tick ENABLED + DistroAV loaded in the newest OBS log (item 47 reads it too).
if [ -n "$LOG" ] && [ -f "$LOG" ]; then
  strih_lx_render_tick_ok    < "$LOG" && ok "genlock render tick ENABLED (newest log)" || bad "genlock render tick not enabled in the newest log"
  strih_lx_distroav_loaded_ok < "$LOG" && ok "DistroAV/NDI loaded (newest log)" || bad "DistroAV not loaded in the newest log"
else
  bad "no OBS log found under ${OBS_LOG_DIR}"
fi

[ "$CUTTER" != obs ] || { tcp_open "$WS_HOST" 4455 && ok "obs-websocket :4455 answering" || bad "obs-websocket :4455 not answering on ${WS_HOST}"; }   # 3) OBS-WebSocket

# 4) NDI outputs namespaced with the box's own prefix (STRIH-SNV (...) on strih-snv). Live enum via
#    obs_phase2.py when present; fall back to the seed manifest (what the box will publish).
if [ -f /opt/camera-box/strih-seed.json ] && command -v python3 >/dev/null 2>&1; then
  LIVE_OUTS="$(python3 -c 'import json,sys; d=json.load(open("/opt/camera-box/strih-seed.json")); print("\n".join(d.get("outputs",[])))' 2>/dev/null || true)"
  if [ -n "$LIVE_OUTS" ]; then
    all_ns=1
    while IFS= read -r o; do [ -n "$o" ] || continue; strih_lx_output_name_ok "$o" || all_ns=0; done <<< "$LIVE_OUTS"
    [ "$all_ns" = 1 ] && ok "all declared NDI outputs are ${NDI_PREFIX_V}-namespaced" || bad "a declared NDI output is not ${NDI_PREFIX_V}-namespaced"
  else
    note "no outputs in strih-seed.json to check"
  fi
else
  note "strih-seed.json / python3 absent -- run setup-strih.sh step 6 first"
fi

# 4b) seeded NDI INPUTS present as genlock_fifo sources (issue 1317) -- REPORT-ONLY. Runs the seeder's
#     own read-only --verify-parity (the imag verify_parity grep-qxF whole-line shape) and reports the
#     verdict. A not-yet-launched box (OBS/WS down) yields no OK line -> NOTE, never a hard FAIL: the
#     seed is a LAUNCH-time action (strih-obs-start.sh --bootstrap), not a provisioning artifact, so
#     the acceptance gate must not depend on OBS being live during verify.
SCN_BIN="${STRIH_SCENES_BIN:-/usr/local/bin/strih_scenes.py}"
if [ -f "$SCN_BIN" ] && command -v python3 >/dev/null 2>&1; then
  SEED_PARITY="$(python3 "$SCN_BIN" --host "$WS_HOST" --verify-parity 2>/dev/null || true)"
  # issue 1317: surface the per-input CLASS (cameras genlocked, 2ME PGM/PVW feedback non-genlocked) --
  # REPORT-ONLY, so a mis-classed input is visible in the acceptance output without gating.
  CLASS_LINE="$(printf '%s\n' "$SEED_PARITY" | grep '^strih ndi input classes:' | head -1 || true)"
  [ -n "$CLASS_LINE" ] && note "seeded input classes -- ${CLASS_LINE#strih ndi input classes: }"
  if printf '%s\n' "$SEED_PARITY" | grep -qxF "strih ndi inputs: OK"; then
    ok "all seed NDI inputs present in their expected class (cameras genlocked, 2ME feedback non-genlocked; strih_scenes.py --verify-parity)"
  else
    PARITY_LINE="$(printf '%s\n' "$SEED_PARITY" | grep '^strih ndi inputs:' | head -1 || true)"
    note "seed-input parity not confirmed over WS (OBS/WS down, or a drift) -- report-only: ${PARITY_LINE:-<no verdict line>}"
  fi
else
  note "strih_scenes.py / python3 absent -- run setup-strih.sh step 6 first (seed-input parity report skipped)"
fi

# 4c) issue 1346: the fixed HDMI output = the in-OBS DRM output, Program / built-in Multiview. SKIP with
#     no HDMI monitor (kernel status for lease, X RandR for vk-direct, design 5840508308). Armed: the
#     config (the ONE strih_scenes grammar) + `program scanout LIVE` (+ `multiview bind LIVE`) in the
#     newest OBS log. issue 1424 part 2: an "outputs" array is graded per output by the lib (all helpers:
#     scripts/lib/strih-drm-output.sh).
DRM_CONF_V="${USER_HOME}/.camera-box/drm-output.json"
DRM_BACKEND_FACT="$(strih_lx_hdmi_output_backend 2>/dev/null || echo "?")"
DRM_XRANDR_V=""
if [ "$DRM_BACKEND_FACT" = vk-direct ]; then
  DRM_XRANDR_V="$(strih_drm_xrandr_query "$USER_HOME" "${USER_HOME##*/}")"
fi
DRM_HDMI=0
if [ "$DRM_BACKEND_FACT" = vk-direct ] && [ -z "$DRM_XRANDR_V" ]; then
  DRM_HDMI="?"   # the X view vk-direct needs was not readable: UNKNOWN by name, never "no HDMI"
elif strih_drm_hdmi_connected /sys/class/drm "$DRM_BACKEND_FACT" "$DRM_XRANDR_V"; then
  DRM_HDMI=1
fi
DRM_SUMMARY="? program"   # no classifier at all (strih_scenes / python3 missing) = unclassified
if [ -f "$SCN_BIN" ] && command -v python3 >/dev/null 2>&1; then
  DRM_SUMMARY="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import strih_scenes as s; t = s.drm_output_config_text(sys.argv[2]); print(s.drm_output_lease_connector(t) or "-", s.drm_output_view_token(t))' \
    "$(dirname "$SCN_BIN")" "$DRM_CONF_V" 2>/dev/null || echo "? program")"
fi
DRM_ARMED="${DRM_SUMMARY%% *}"
DRM_VIEW_V="${DRM_SUMMARY##* }"
# issue 1346: the config's backend against the box fact STRIH_HDMI_OUTPUT_BACKEND (a lease config on the
# NVIDIA-driven HDMI never goes live). "?" = not read (an older installed strih_scenes) -- the check skips.
DRM_BACKEND_V="?"
if [ -f "$SCN_BIN" ] && command -v python3 >/dev/null 2>&1; then
  DRM_BACKEND_V="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import strih_scenes as s; print(s.drm_output_backend_token(s.drm_output_config_text(sys.argv[2])))' \
    "$(dirname "$SCN_BIN")" "$DRM_CONF_V" 2>/dev/null || echo "?")"
fi
DRM_LIVE=0
DRM_MV_LIVE=0
DRM_LOG="$(newest_log || true)"
if [ -n "$DRM_LOG" ]; then
  # byte-safe: OBS logs carry raw invalid UTF-8 (the imag-display-path.sh grep form)
  LC_ALL=C grep -aqF 'drm-output: program scanout LIVE' "$DRM_LOG" 2>/dev/null && DRM_LIVE=1
  LC_ALL=C grep -aqF 'drm-output: multiview bind LIVE' "$DRM_LOG" 2>/dev/null && DRM_MV_LIVE=1
fi
# issue 1346 review: `program scanout LIVE` stays in the log after the vk-direct present loop died.
DRM_VK_DEAD=0
if [ -n "$DRM_LOG" ] && strih_drm_vk_present_dead < "$DRM_LOG"; then
  DRM_VK_DEAD=1
fi
DRM_VERDICT="$(strih_drm_output_verdict "$DRM_HDMI" "$DRM_ARMED" "$DRM_VIEW_V" "$DRM_LIVE" "$DRM_MV_LIVE" "$DRM_BACKEND_V" "$DRM_BACKEND_FACT" "$DRM_VK_DEAD" || true)"
[ "$DRM_BACKEND_FACT" != none ] || DRM_VERDICT=skip-no-output   # issue 1412: a stream box has no fixed HDMI output
if strih_drm_outputs_verify_dispatch "$DRM_VERDICT" "$USER_HOME" "$SCN_BIN" "$DRM_CONF_V" "$DRM_LOG" \
     "$DRM_BACKEND_FACT" "$DRM_XRANDR_V"; then DRM_VERDICT=per-output; fi
case "$DRM_VERDICT" in
  per-output)         ;;  # issue 1424 part 2: graded per output just above
  skip-no-output)     note "HDMI output: not graded -- STRIH_HDMI_OUTPUT_BACKEND=none (this box has no fixed HDMI output)" ;;
  ok)                 ok   "HDMI output: ${DRM_ARMED} live (backend ${DRM_BACKEND_V}), view ${DRM_VIEW_V} (${DRM_CONF_V} + the newest OBS log)"; drm_output_audio_verify_report "$USER_HOME" "${USER_HOME##*/}" "$DRM_LOG" "" "" "$DRM_VIEW_V" ;;  # issue 1424
  x-unreadable)       bad  "HDMI output: the box fact is vk-direct, which detects the HDMI monitor through X RandR, but xrandr on :0 answered nothing (Xorg down, or ${USER_HOME}/.Xauthority unreadable for $(id -un)) -- cannot grade the HDMI output" ;;
  skip-no-hdmi)       note "HDMI output: SKIP -- no HDMI monitor connected, the DRM-lease output stays dormant (attach one and re-run setup-strih.sh step 6)" ;;
  hdmi-unplugged)     note "HDMI output: ${DRM_ARMED} is armed in ${DRM_CONF_V} but no HDMI monitor is connected (report-only)" ;;
  classify-failed)    bad  "HDMI output: could not classify ${DRM_CONF_V} (strih_scenes.py / python3 missing or its import failed) -- re-run setup-strih.sh step 6" ;;
  config-missing)     bad  "HDMI output: an HDMI monitor is connected but ${DRM_CONF_V} does not arm the DRM lease -- re-run setup-strih.sh (step 6)" ;;
  view-invalid)       bad  "HDMI output: ${DRM_CONF_V} \"view\" is not program or multiview (OBS falls back to Program) -- fix it in OBS Tools > HDMI výstup" ;;
  backend-invalid)    bad  "HDMI output: ${DRM_CONF_V} \"backend\" is not lease or vk-direct (OBS keeps the output dormant) -- re-run setup-strih.sh step 6" ;;
  backend-drift)      bad  "HDMI output: ${DRM_CONF_V} uses backend ${DRM_BACKEND_V} but the box fact STRIH_HDMI_OUTPUT_BACKEND is ${DRM_BACKEND_FACT} -- re-run setup-strih.sh step 6" ;;
  present-dead)       bad  "HDMI output: the vk-direct present loop died in the newest OBS log ('vk-direct present loop exited' with no stop after it) -- read its drm-output: lines, then restart strih-obs.service" ;;
  lease-not-live)     bad  "HDMI output: ${DRM_ARMED} is armed but the newest OBS log never reached 'drm-output: program scanout LIVE' -- read its drm-output: lines, then restart strih-obs.service" ;;
  multiview-not-live) bad  "HDMI output: the view is multiview but the newest OBS log has no 'drm-output: multiview bind LIVE' (the built-in Multiview never reached the scanout)" ;;
  *)                  bad  "HDMI output: unknown verdict '${DRM_VERDICT}'" ;;
esac
# The operator's LAPTOP projector (the Multiview on the eDP panel) persists via SaveProjectors
# (setup-strih.sh step 7) -- report-only.
if grep -qi '^SaveProjectors=true' "$(dirname "$OBS_LOG_DIR")/user.ini" 2>/dev/null; then
  ok "laptop projector persistence: SaveProjectors=true pre-seeded in user.ini"
else
  note "laptop projector persistence: SaveProjectors=true NOT pre-seeded in user.ini (re-run setup-strih.sh step 16g)"
fi

# 5) Certified latency pins vs scripts/latency-pins-baseline.json (strih-snv key) -- REPORT-ONLY.
BASELINE="${HERE}/latency-pins-baseline.json"
if command -v python3 >/dev/null 2>&1 && [ -f "$BASELINE" ]; then
  PIN_BOX_V="$(strih_lx_hostname)"
  FLOOR="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); b=d.get(sys.argv[2],{}); print(b.get("_all_camera_ndi_inputs_ms","?"))' "$BASELINE" "$PIN_BOX_V" 2>/dev/null || echo '?')"
  note "latency-pins-baseline.json ${PIN_BOX_V} floor = ${FLOOR} ms (report-only; aligner owns any offset)"
else
  note "latency baseline / python3 absent -- pin verify is report-only"
fi

# 6) dantesync unit ACTIVE + a FRESH in-bound clock offset (issue 1317 -- the cambox verify-device
#    (d) shape). A flag-based Linux client has NO dantesync JSON config file (that is a Windows/imag
#    artifact), so this asserts the RUNNING state: the unit is active AND the journal shows a fresh
#    offset within bound via the SHARED dantesync_offset_verdict/freshest_offset_us. A `stale`/`absent`
#    offset with the PTP servo LOCKED is disciplined near-zero (the #550 reasoning) -> PASS; not
#    locked -> FAIL (no trustworthy clock signal). setup-strih.sh step 2 refuses an ambiguous
#    role+args shape (strih_lx_dantesync_role_ok) at install time; the role itself is graded in 6b.
#    Issue 1372: strih-snv is the fleet DATE master, whose `(date authority, ..., step bound Nus)`
#    journal line is graded through the shared dantesync_journal_clock_verdict
#    (clock-offset-guard.sh) by the capability its OWN :8898/status reports: a micro-capable
#    dantesync 1.11.x master on the micro bound + margin and its falling_behind/paused flags; a
#    dantesync 1.12.0 master in daily mode on the daily bound + margin and its nightly schedule (a
#    dead schedule reads DATE MASTER OUT); without a readable /status on the step bound + margin,
#    named as such. Never the 2 ms UTC bound.
DS_ACTIVE="$(systemctl is-active dsync 2>/dev/null || true)"
if [ "$DS_ACTIVE" != active ]; then
  bad "dsync.service not active (state='${DS_ACTIVE:-<none>}') -- clock undisciplined/free-running"
else
  DS_JOURNAL="$(journalctl -u dsync --no-pager -n 400 -o short-iso 2>/dev/null || true)"
  # Issue 1372: the date master's journal reads `[NTP] offset:-2140us (date authority, fleet line
  # ..., step bound 50000us)` on every release since 1.9.0 -- the line cannot tell a 1.11.x master
  # (micro-corrections, DATE_MASTER_MICRO_BOUND_MS) from a 1.10.0 one (step bound). The box's own
  # :8898/status can (the same read as 6b), so it rides along: the grade, the printed bound and the
  # verdict all come from ONE decision (dantesync_journal_date_note / _clock_verdict). Any other
  # journal line shape keeps the CLOCK_GUARD_BOUND_US + stability grade.
  DS_CLOCK_STATUS="$(curl -s --max-time 4 http://127.0.0.1:8898/status 2>/dev/null || true)"
  DS_DATE_NOTE="$(dantesync_journal_date_note "$DS_JOURNAL" "$DATE_MASTER_MARGIN_US" "$DS_CLOCK_STATUS")"
  DS_BOUND_TXT="${CLOCK_GUARD_BOUND_US:-2000}us bound"
  [ -n "$DS_DATE_NOTE" ] && DS_BOUND_TXT="$DS_DATE_NOTE"
  case "$(dantesync_journal_clock_verdict "$DS_JOURNAL" "${DANTESYNC_OFFSET_FRESHNESS_S:-300}" "${CLOCK_GUARD_BOUND_US:-2000}" "${DANTESYNC_STABILITY_US:-2000}" "$DATE_MASTER_MARGIN_US" "$DS_CLOCK_STATUS")" in
    ok)
      ok "dantesync active + FRESH clock offset within ${DS_BOUND_TXT}" ;;
    falling_behind)
      bad "dantesync DATE MASTER OUT -- ${DS_BOUND_TXT}" ;;
    date_out)
      bad "dantesync DATE MASTER OUT -- ${DS_BOUND_TXT}" ;;
    paused)
      note "dantesync DATE MASTER PAUSED (WARN) -- ${DS_BOUND_TXT}" ;;
    unknown)
      bad "dantesync DATE MASTER UNKNOWN -- ${DS_BOUND_TXT}" ;;
    stale|absent)
      if [ "$(ptp_locked_from_journal "$DS_JOURNAL")" = LOCKED ]; then
        ok "dantesync active + PTP servo LOCKED (no fresh [NTP] line; offset disciplined near-zero, #550)"
      else
        bad "dantesync active but NO fresh clock offset and PTP servo not LOCKED -- no trustworthy clock signal"
      fi ;;
    *)
      bad "dantesync clock offset OUTSIDE the ${DS_BOUND_TXT} / unstable -- a REAL clock desync" ;;
  esac
fi

# 7) bundle-state :8899.
tcp_open "$WS_HOST" 8899 && ok "bundle-state :8899 answering" || bad "bundle-state :8899 not answering"
[ "$CUTTER" != obs ] || obs_release_running_row "${HERE}/.." "http://${WS_HOST}:8899/bundle-state.json"

# 8) remoteos-mcp agent (issue 1479): the agent is remoteos-mcp's -- it installs, keys and upgrades it on the OBS
#    boxes itself (owner 14.12.2026, zbynekdrlik/remoteos-mcp#174) -- so this grades only what the agent shows from
#    outside: the service active, /health "status":"ok" (with its version) and an unauthenticated /mcp request
#    refused (401; an empty key turns auth OFF). Never its unit / venv / key files (remoteos-mcp's layout); a FAIL
#    is remoteos-mcp's to fix, setup-strih step 10 never installs it.
_rm_verdict="$(remoteos_mcp_owned_verdict "$(systemctl is-active remoteos-mcp 2>/dev/null || true)" "$(remoteos_mcp_health_body)" "$(remoteos_mcp_unauth_code)")" || true
case "$_rm_verdict" in
  ok*) ok "remoteos-mcp ${_rm_verdict#ok } (remoteos-mcp owns + upgrades it)" ;;
  *) bad "remoteos-mcp ${_rm_verdict#FAIL: } -- the agent is remoteos-mcp's: ask remoteos-mcp to enroll / repair this box (zbynekdrlik/remoteos-mcp#174)" ;;
esac

# 9) program audio by the FACTS (issue 1439): a box declaring the console's VBAN program -> its obs-vban source; a hub-fed one
#    (issue 1344) -> strih-program sink + pulse capture + hub program rx (FOH level: supervisor). Hub boxes: HDMI legs + the card leg.
if [ "$CUTTER" != obs ]; then
  note "program audio of OBS: not graded, ${CUTTER} makes the picture (its sound is in the ${CUTTER}-live row)"
elif strih_program_audio_declared; then   # issue 1485: the Dante device strih-obs, else the console's VBAN
  strih_program_audio_grade "$SCN_BIN" "$WS_HOST" "$LOG"
else
  AUDIO_SINK=0
  # 22.9.2026: setup-strih step 17 runs this gate as ROOT, whose pw-cli cannot see the OPERATOR's PipeWire
  # session (the null sink) -> a false "sink missing" FAIL. Probe that session (sudo -u + its XDG_RUNTIME_DIR).
  if command -v pw-cli >/dev/null 2>&1; then
    if [ "$(id -u)" = 0 ]; then
      PW_LS="$(sudo -u "${STRIH_LX_USER:-newlevel}" XDG_RUNTIME_DIR="/run/user/$(id -u "${STRIH_LX_USER:-newlevel}")" pw-cli ls Node 2>/dev/null || true)"
    else
      PW_LS="$(pw-cli ls Node 2>/dev/null || true)"
    fi
    printf '%s\n' "$PW_LS" | grep -q '"strih-program"' && AUDIO_SINK=1
  fi
  AUDIO_KIND="$(python3 "$SCN_BIN" --host "$WS_HOST" --audio-input-kind 2>/dev/null || echo absent)"
  # intercom#86: an OFF hub answers only /api/status (404 on /api/state), so say that before the rows that cannot read it.
  if curl -fsS --max-time 3 "http://${WS_HOST}:8790/api/status" 2>/dev/null | python3 -c 'import sys,json; sys.exit(0 if json.load(sys.stdin).get("state")=="off" else 1)' 2>/dev/null; then
    bad "intercom-hub is switched OFF (contract state off): switch it on from dcontroller, then verify again"
  fi
  if systemctl is-active intercom-hub >/dev/null 2>&1; then   # hub active (M4+): the real program-feed rx off /api/state
    if curl -fsS --max-time 3 "http://${WS_HOST}:8790/api/state" 2>/dev/null \
         | python3 -c 'import sys,json; ps=json.load(sys.stdin).get("participants",[]); refs=[p for p in ps if p.get("name")=="foh_dante"] or [p for p in ps if p.get("name")=="fohabl"] or [p for p in ps if p.get("role")=="program_ref"]; sys.exit(0 if any(p.get("rx_packets",0)>0 for p in refs) else 1)'; then   # issue 1412: a PP box feeds from resolume-pp; issue 1485: a Dante box feeds from foh_dante, fohabl routed nowhere
      AUDIO_RX=1
    else
      AUDIO_RX=0
    fi
  else
    # enable-only phase (hub enabled-not-started until the M4 cut-over): grade only the structural sink + OBS input.
    AUDIO_RX=1
  fi
  AUDIO_VERDICT="$(strih_lx_program_audio_verdict "$AUDIO_SINK" "$AUDIO_RX" "$AUDIO_KIND" unknown na || true)"
  case "$AUDIO_VERDICT" in
    PASS*) ok   "program audio: $AUDIO_VERDICT" ;;
    NOTE*) note "program audio: $AUDIO_VERDICT" ;;
    *)     bad  "program audio: $AUDIO_VERDICT" ;;
  esac
fi
if WHY="$(obs_box_step_applies 13)"; then
  if strih_dlisten_declared; then
    strih_dlisten_grade "http://127.0.0.1:8711/api/status"   # intercom#85: dlisten plays the vestibule (hub >= v1.9.68 has no HDMI leg)
  fi
  strih_intercom_hub_alsa_leg_grade "http://${WS_HOST}:8790/api/state"   # issue 1438: the cutters' card, opened through ALSA
fi
strih_vban_leg_grade   # the leg (issue 1439)
# 9b) MiniFuse period + quantum drop-ins (issue 1345, FAIL) + the live quantum (a NOTE); stream role: the locked PipeWire (1465).
strih_pipewire_purge_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(pipewire-purge) the grader did not print all of its rows"   # issue 1440: a box with no PipeWire
if ! WHY="$(obs_box_step_applies 12-strih-audio)"; then
  stream_operator_audio_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(operator-audio) the grader did not print all of its rows"
elif strih_pipewire_purge_applies >/dev/null 2>&1; then :   # issue 1440: purged, graded by the line above
else
for _q_pair in \
  "${USER_HOME}/.config/wireplumber/wireplumber.conf.d/51-minifuse-output-period.conf|strih_wireplumber_minifuse_output_period_conf" \
  "${USER_HOME}/.config/pipewire/pipewire.conf.d/51-strih-quantum-1024.conf|strih_pipewire_quantum_conf"; do
  _q_file="${_q_pair%%|*}"; _q_fn="${_q_pair##*|}"
  if [ -f "$_q_file" ] && cmp -s "$_q_file" <("$_q_fn"); then
    ok "(audio-quantum) ${_q_file##*/} present with the provisioned content"
  else
    bad "(audio-quantum) ${_q_file} missing or drifted from ${_q_fn} -- re-run setup-strih.sh step 12 (issue 1345)"
  fi
done
PW_SETTINGS=""
if command -v pw-metadata >/dev/null 2>&1; then
  if [ "$(id -u)" = 0 ]; then
    PW_SETTINGS="$(sudo -u "${STRIH_LX_USER:-newlevel}" XDG_RUNTIME_DIR="/run/user/$(id -u "${STRIH_LX_USER:-newlevel}")" timeout 5 pw-metadata -n settings 2>/dev/null || true)"
  else
    PW_SETTINGS="$(timeout 5 pw-metadata -n settings 2>/dev/null || true)"
  fi
fi
if Q_DETAIL="$(strih_lx_graph_quantum_ok "$PW_SETTINGS")"; then
  ok "(audio-quantum) ${Q_DETAIL}"
else
  note "(audio-quantum) ${Q_DETAIL} -- report-only; restart the operator PipeWire session (or reboot) so the min-quantum drop-in applies"
fi
fi

strih_home_ownership_grade "$USER_HOME"   # issue 1412: a root-owned ~/.config level crash-loops the desktop apps
# 10) NVENC encoder available.
if WHY="$(obs_box_step_applies 3-nvenc)"; then   # issue 1412: the stream role grades its own encoder
{ ffmpeg -hide_banner -encoders 2>/dev/null; cat "$LOG" 2>/dev/null; } | strih_lx_nvenc_available_ok && ok "NVENC encoder available" || bad "NVENC encoder not available"; obs_box_strih_profile_grade "${USER_HOME}/.config/obs-studio/basic/profiles/$(strih_lx_obs_profile)"; obs_box_stream_audio_sync_grade "$HERE"
else obs_box_stream_encoder_grade "${USER_HOME}/.config/obs-studio/basic/profiles/$(strih_lx_obs_profile)"; obs_box_stream_dev_grade "$HERE"; obs_box_stream_audio_sync_grade "$HERE"; obs_box_stream_restreamer_host_grade; fi
obs_box_dleg_grade_report "${STRIH_LX_USER:-newlevel}" "$(strih_box_role)"   # issue 1640: the Dante programs run in dleg.slice; its weight: issue 1710
obs_box_dmdns_grade_report "${HERE}/.."   # issue 1670: one Dante name service for the box
obs_box_lease_host_grade   # issue 1474: dev1 (the rig-lease host) resolves on the box and answers 200

# 12) single timesync authority (dantesync only).
UNITS="$(systemctl list-units --type=service --state=active --no-legend 2>/dev/null | awk '{print $1}')"
printf '%s\n' "$UNITS" | strih_lx_single_timesync_authority_ok && ok "single timesync authority (dantesync only)" || bad "timesync authority not single (dantesync missing or a competitor active)"

# 13) browser bundle (issue 1317): when the installed STRIH_BUILD_FLAGS.txt declares BROWSER-ON, the
#     bundle MUST carry obs-browser.so AND the CEF runtime (libcef.so) -- fail loud by name. A
#     BROWSER-OFF (or absent) marker means browser was not built, so this item NOTE-skips.
FLAGS_FILE="${GENLOCK_DIR}/STRIH_BUILD_FLAGS.txt"
if [ -f "$FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$FLAGS_FILE")"; then
  if find "$GENLOCK_DIR" -type f \( -name 'obs-browser.so' -o -name 'libcef.so' \) 2>/dev/null \
       | strih_lx_browser_bundle_ok; then
    ok "BROWSER-ON: obs-browser.so + CEF runtime (libcef.so) present in ${GENLOCK_DIR}"
  else
    bad "BROWSER-ON declared but obs-browser.so and/or CEF runtime (libcef.so) missing under ${GENLOCK_DIR}"
  fi
else
  note "browser bundle not required (STRIH_BUILD_FLAGS.txt absent or BROWSER-OFF at ${GENLOCK_DIR})"
fi

# 14) chrome-sandbox setuid (issue 1317 F6): when BROWSER-ON, the CEF SUID sandbox helper must be
#     owned root:root mode 4755 (setuid root) or the browser sources cannot launch (Chromium aborts
#     unless the sandbox is disabled at launch). Same GENLOCK_DIR find-path as item 13.
#     BROWSER-OFF/absent -> NOTE-skip.
if [ -f "$FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$FLAGS_FILE")"; then
  CS="$(find "$GENLOCK_DIR" -type f -name chrome-sandbox 2>/dev/null | head -1 || true)"
  if [ -n "$CS" ]; then
    CS_OWNER="$(stat -c '%U:%G' "$CS" 2>/dev/null || echo '?')"
    CS_MODE="$(stat -c '%a' "$CS" 2>/dev/null || echo '?')"
    CS_VERDICT="$(strih_lx_chrome_sandbox_verdict "$CS_OWNER" "$CS_MODE" 1 || true)"
    [ "$CS_VERDICT" = ok ] && ok "chrome-sandbox setuid-root (root:root 4755) -- CEF sandbox launchable" || bad "chrome-sandbox not setuid-root (${CS_VERDICT}: owner=${CS_OWNER} mode=${CS_MODE}); expected root:root 4755"
  else
    bad "chrome-sandbox absent under ${GENLOCK_DIR} (BROWSER-ON but the CEF sandbox helper is missing)"
  fi
else
  note "chrome-sandbox setuid check skipped (STRIH_BUILD_FLAGS.txt absent or BROWSER-OFF at ${GENLOCK_DIR})"
fi

# 14b) CEF keyring prompt (issue 1359) -- REPORT-ONLY. GNOME auto-login leaves the login keyring
#      locked, so an OBS CEF without Chromium's --password-store=basic raises a keyring unlock
#      dialog on the operator screen after every reboot. PASS when a running obs-browser-page
#      command line carries the switch, else when the LOADED obs-browser.so has it compiled in (the
#      CEF browser process is OBS itself; the switch is applied in-process, so a child argv need not
#      show it). A plugin without it = a pre-fix bundle -> NOTE. Never FAILs. BROWSER-OFF -> skip.
if [ -f "$FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$FLAGS_FILE")"; then
  CEF_SO_V="${STRIH_LIBDIR}/obs-plugins/obs-browser.so"
  CEF_SO_STATE_V="$(strih_cef_so_password_store_state "$CEF_SO_V")"
  CEF_PAGES_V="$(pgrep -af obs-browser-page 2>/dev/null || true)"
  CEF_VERDICT_V="$(strih_cef_password_store_verdict "$CEF_SO_STATE_V" <<<"$CEF_PAGES_V" || true)"
  case "$CEF_VERDICT_V" in
    ok-live)
      ok "(cef-keyring) a running obs-browser-page argv carries --password-store=basic (behaviour proof = the two-reboot acceptance: no keyring dialog after an auto-login reboot)" ;;
    ok-built)
      ok "(cef-keyring) ${CEF_SO_V} carries the compiled-in password-store switch (applied in-process; no running obs-browser-page argv shows it; behaviour proof = the two-reboot acceptance)" ;;
    missing)
      note "(cef-keyring) ${CEF_SO_V} lacks the password-store=basic switch -- the deployed bundle predates issue 1359; the OBS CEF can raise the GNOME keyring unlock dialog after a reboot (deploy the current strih bundle)" ;;
    *)
      note "(cef-keyring) ${CEF_SO_V} not found -- cannot grade the OBS CEF password-store switch" ;;
  esac
else
  note "(cef-keyring) skipped (STRIH_BUILD_FLAGS.txt absent or BROWSER-OFF at ${GENLOCK_DIR})"
fi

# 15) bundle-vs-box release parity (issue 1317): the installed bundle's TARGET-RELEASE marker must
#     match the box's /etc/os-release VERSION_ID, or a 24.04-built bundle would silently run on a
#     26.04 box (ffmpeg/Qt soname mismatch -> OBS crashes at load). Fail-closed: an absent marker or
#     any mismatch FAILS (a strih bundle always carries TARGET-RELEASE since issue 1317).
BOX_VERSION_ID="$( . /etc/os-release 2>/dev/null; printf '%s' "${VERSION_ID:-}" )"
if [ -f "$FLAGS_FILE" ] && strih_lx_release_parity_ok "$(cat "$FLAGS_FILE")" "$BOX_VERSION_ID"; then
  ok "bundle release parity: TARGET-RELEASE matches box (ubuntu-${BOX_VERSION_ID})"
else
  bad "bundle release parity FAILED: ${FLAGS_FILE} must carry 'TARGET-RELEASE: ubuntu-${BOX_VERSION_ID}' (box VERSION_ID=${BOX_VERSION_ID}); a bundle built for another release must never run here"
fi

# 16) intercom hub unit (issue 1345): inactive/disabled FAILs on the strih role (issue 1418), a crash loop on every role (issue 1412).
if ! WHY="$(obs_box_step_applies 13)"; then strih_intercom_hub_absent_grade "$WHY"   # issue 1439: the stream role = no hub
elif [ -f /etc/systemd/system/intercom-hub.service ]; then
  IH_EN="$(systemctl is-enabled intercom-hub 2>/dev/null || true)"
  IH_ACT="$(systemctl is-active intercom-hub 2>/dev/null || true)"
  if IH_LOOP="$(strih_intercom_hub_crash_loop)"; then bad "intercom-hub.service ${IH_LOOP} -- journalctl -u intercom-hub names the cause (issue 1412)"
  elif [ "${IH_EN}/${IH_ACT}" = enabled/active ]; then ok "intercom-hub.service enabled + active"
  elif WHY="$(obs_box_step_applies 13-hub-live)"; then bad "intercom-hub.service enabled=${IH_EN:-unknown} active=${IH_ACT:-unknown} -- the interkom is down (issue 1418): systemctl enable --now intercom-hub; journalctl -u intercom-hub"
  else note "intercom-hub.service installed (enabled=${IH_EN:-unknown}, active=${IH_ACT:-unknown}) -- ${WHY}"; fi
  strih_intercom_hub_memlock_grade "http://${WS_HOST}:8790/api/state"; strih_intercom_hub_dante_rx_grade "http://${WS_HOST}:8790/api/state"; STRIH_INTERCOM_PIN_FILE="$(strih_intercom_vswitcher_pin_env "$CUTTER" "${HERE}/..")" strih_intercom_hub_version_grade "http://${WS_HOST}:8790" "$(strih_box_loaded_name)"; strih_intercom_hub_media_clock_grade; strih_intercom_hub_site_grade "$(strih_companion_satellite_host)"   # issue 1579 site.toml; issue 1401 memory lock; issue 1467 hub version; issue 1485 media clock
  [ "$IH_ACT" != active ] || strih_intercom_hub_headset_grade "http://127.0.0.1:8791/api/levels"   # issue 1539: what each camera's headset really plays
elif WHY="$(obs_box_step_applies 13-hub-live)"; then bad "intercom-hub.service not installed -- run setup-strih.sh step 13 (issue 1418: the interkom runs on it)"
else note "intercom-hub.service not installed -- ${WHY}"; fi

# 17) Janus ABSENT (issue 1487): intercom v1.9.43 removed the hub's Janus leg (the phones join its WebRTC
#     leg). The package, the unit, the jcfgs, the room secret or the hub's 20-no-janus drop-in left = FAIL.
strih_janus_absent_grade

# 19) Bitfocus Companion Satellite installed + desktop udev rule + kiosk start + controller
#     host seeded (issue 1317 rework -- the (companion) item, DESKTOP tarball model). /opt binary +
#     /etc/udev/rules.d/50-satellite-desktop.rules + the openbox autostart line that starts
#     companion-satellite.service (issue 1399; the unit itself is graded by item 39) + the seeded app
#     config.json's remoteIp == the controller (strih_companion_verdict, fail-closed). FAIL loud on
#     any missing part.
if WHY="$(obs_box_step_applies 16)"; then   # issue 1412
CS_INSTALLED=0; [ -x "$(strih_companion_satellite_bin)" ] && CS_INSTALLED=1
CS_UDEV_OK=0; [ -f "$(strih_companion_satellite_udev_rule)" ] && CS_UDEV_OK=1
CS_AUTOSTART="${USER_HOME}/.config/openbox/autostart"
CS_AUTOSTART_OK=0; grep -qxF "$(strih_session_app_autostart_line "$STRIH_COMPANION_SATELLITE_UNIT")" "$CS_AUTOSTART" 2>/dev/null && CS_AUTOSTART_OK=1
CS_HOST_OK=0
CS_APPCFG="${COMPANION_SATELLITE_CONF:-${USER_HOME}/.config/Companion Satellite/config.json}"
# Exact JSON read-back (never a regex whose dots would wildcard the IP); fail-closed on unreadable.
if [ -f "$CS_APPCFG" ] && python3 -c 'import json,sys
try:
    d=json.load(open(sys.argv[1]))
    sys.exit(0 if isinstance(d,dict) and d.get("remoteIp")==sys.argv[2] else 1)
except Exception:
    sys.exit(1)' "$CS_APPCFG" "$(strih_companion_satellite_host)"; then CS_HOST_OK=1; fi
CS_FILE_VERDICT="$(strih_companion_verdict "$CS_INSTALLED" "$CS_UDEV_OK" "$CS_AUTOSTART_OK" "$CS_HOST_OK" || true)"
# issue 1317: when the Satellite is RUNNING, its local REST (:9999/api/status) reports the LIVE
# controller link -- require .connected == true (the electron-store file seed alone left the effective
# host 127.0.0.1 until the step-16 POST). When it is NOT running (a fresh box that seeds but never
# starts it), this stays a FILE-ONLY check (the file verdict).
CS_REST_URL="$(strih_companion_satellite_rest_url)"
CS_RUNNING=0; CS_CONNECTED=0
CS_STATUS_JSON="$(curl -fsS --max-time 2 "${CS_REST_URL}/api/status" 2>/dev/null || true)"
if [ -n "$CS_STATUS_JSON" ]; then
  CS_RUNNING=1
  printf '%s' "$CS_STATUS_JSON" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin); sys.exit(0 if (isinstance(d,dict) and d.get("connected") is True) else 1)
except Exception:
    sys.exit(1)' && CS_CONNECTED=1
fi
CS_VERDICT="$(strih_companion_status_verdict "$CS_FILE_VERDICT" "$CS_RUNNING" "$CS_CONNECTED" || true)"
if strih_companion_status_verdict "$CS_FILE_VERDICT" "$CS_RUNNING" "$CS_CONNECTED" >/dev/null 2>&1; then
  ok "(companion) Companion Satellite ${CS_VERDICT} -- /opt + desktop udev rule + openbox autostart start + controller $(strih_companion_satellite_host) (REST running=${CS_RUNNING} connected=${CS_CONNECTED})"
else
  bad "(companion) Companion Satellite gate: ${CS_VERDICT} (bin=${CS_INSTALLED} udev=${CS_UDEV_OK} autostart=${CS_AUTOSTART_OK} host=${CS_HOST_OK} running=${CS_RUNNING} connected=${CS_CONNECTED}) -- re-run setup-strih.sh step 16"
fi

else note "(companion) not graded: ${WHY}"; fi
# 20) OBS helper binaries beside /usr/bin/obs (issue 1317, live 20.9.2026): OBS resolves its helper
#     processes -- obs-ffmpeg-mux (the recording muxer) + obs-nvenc-test (the NVENC probe) -- NEXT TO
#     ITS OWN EXECUTABLE, so the prefix install must place them in /usr/bin. Missing = a broken record
#     muxer + `NVENC not supported`. FAIL loud (recording-critical). Additionally, when OBS is running,
#     grade its newest log's NVENC state (report-only NOTE -- needs a running OBS).
CS_MUX_OK=0; [ -x /usr/bin/obs-ffmpeg-mux ] && CS_MUX_OK=1
CS_NVT_OK=0; [ -x /usr/bin/obs-nvenc-test ] && CS_NVT_OK=1
OBSH_VERDICT="$(strih_obs_helpers_verdict "$CS_MUX_OK" "$CS_NVT_OK" || true)"
if [ "$OBSH_VERDICT" = ok ]; then
  ok "(obs-helpers) obs-ffmpeg-mux + obs-nvenc-test present beside /usr/bin/obs (record muxer + NVENC probe)"
else
  bad "(obs-helpers) ${OBSH_VERDICT} beside /usr/bin/obs (mux=${CS_MUX_OK} nvenc-test=${CS_NVT_OK}) -- the prefix install must copy the WHOLE bundle bin/ (re-run setup-strih.sh step 4)"
fi
strih_bundle_exec_grade "$STRIH_LIBDIR" "$({ [ -f "$FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$FLAGS_FILE")"; } && echo 1 || echo 0)"   # issue 1412
OBS_LOG_DIR="${USER_HOME}/.config/obs-studio/logs"
NEWEST_OBS_LOG="$(ls -1t "${OBS_LOG_DIR}"/*.txt 2>/dev/null | head -1 || true)"
if [ -n "$NEWEST_OBS_LOG" ] && [ -r "$NEWEST_OBS_LOG" ]; then
  NVENC_VERDICT="$(strih_nvenc_log_verdict < "$NEWEST_OBS_LOG" || true)"
  NVENC_DGPU=0; if lspci -nn 2>/dev/null | obs_box_has_discrete_nvidia; then NVENC_DGPU=1; fi
  NVENC_GRADE="$(strih_nvenc_grade "$NVENC_VERDICT" "$NVENC_DGPU")"
  case "${NVENC_GRADE%%|*}" in
    bad) bad  "(obs-helpers) ${NVENC_GRADE#*|}" ;;
    *)   note "(obs-helpers) ${NVENC_GRADE#*|}" ;;
  esac
else
  note "(obs-helpers) no OBS log to read the live NVENC state (OBS not running -- report-only)"
fi

# 21) OBS UI provisioning fixes (issue 1317 slice): the Qt6 SVG icon-engine plugin MUST be present
#     (OBS 32's SVG Yami theme renders its toolbar/dock/settings icons via it -- Ubuntu 26.04 ships it
#     in the SEPARATE qt6-svg-plugins package), AND -- when BROWSER-ON -- chrome-sandbox MUST be setuid
#     root:root 4755 at the /usr-prefix path the running OBS actually loads (item 14 only grades the
#     /opt bundle copy; the /usr copy was 0755 and broke CEF live). Placed before the final summary.
UI_LIBDIR="${STRIH_USR_LIBDIR:-/usr/lib/x86_64-linux-gnu}"
UI_SVG_PATH="$(strih_lx_qt6_svg_iconengine_path "$UI_LIBDIR")"
UI_SVG_PRESENT=0; [ -e "$UI_SVG_PATH" ] && UI_SVG_PRESENT=1
if [ -f "$FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$FLAGS_FILE")"; then
  UI_CS_PATH="$(strih_lx_chrome_sandbox_usr_path "$UI_LIBDIR")"
  UI_CS_OWNER="$(stat -c '%U:%G' "$UI_CS_PATH" 2>/dev/null || echo '?')"
  UI_CS_MODE="$(stat -c '%a' "$UI_CS_PATH" 2>/dev/null || echo '?')"
  UI_VERDICT="$(strih_lx_obs_ui_fix_verdict "$UI_SVG_PRESENT" "$UI_CS_OWNER" "$UI_CS_MODE" || true)"
  if [ "$UI_VERDICT" = ok ]; then
    ok "(obs-ui) qt6-svg iconengine present + chrome-sandbox setuid root:root 4755 at ${UI_CS_PATH}"
  else
    if [ "$UI_SVG_PRESENT" = 1 ]; then _svg_state=present; else _svg_state=MISSING; fi
    bad "(obs-ui) ${UI_VERDICT}: qt6-svg iconengine ${_svg_state} at ${UI_SVG_PATH} / chrome-sandbox owner=${UI_CS_OWNER} mode=${UI_CS_MODE} at ${UI_CS_PATH}; expected the SVG plugin present + root:root 4755 -- re-run setup-strih.sh (qt6-svg-plugins install + F6 setuid)"
  fi
else
  # BROWSER-OFF/absent: no CEF sandbox to grade -- only the SVG theme icons matter.
  if [ "$UI_SVG_PRESENT" = 1 ]; then
    ok "(obs-ui) qt6-svg iconengine present at ${UI_SVG_PATH} (BROWSER-OFF -- chrome-sandbox not graded)"
  else
    bad "(obs-ui) qt6-svg iconengine MISSING at ${UI_SVG_PATH} -- OBS 32's SVG theme icons render blank; install qt6-svg-plugins (re-run setup-strih.sh)"
  fi
fi

# 22) retired strih-mv-host helper absent (issue 1357): the issue-1352 projector re-hosting helper
#     worked around an XWayland + PRIME-offload present stall that the plain Xorg kiosk does not have;
#     it was retired together with the vendored child-host projector (the stock toplevel projector
#     runs on every box). A leftover unit, WantedBy link or helper is drift from the one baseline --
#     FAIL loud and point at setup-strih.sh step 8b, which removes it. Read from the files, so no
#     --user session bus is needed at verify time.
MVH_UNIT="${USER_HOME}/.config/systemd/user/strih-mv-host.service"
MVH_WANTS="${USER_HOME}/.config/systemd/user/default.target.wants/strih-mv-host.service"
MVH_HELPER="/usr/local/bin/strih-mv-host.py"
if [ ! -e "$MVH_UNIT" ] && [ ! -L "$MVH_WANTS" ] && [ ! -e "$MVH_HELPER" ]; then
  ok "(mv-host) retired strih-mv-host helper absent (stock toplevel OBS projector, no re-hosting)"
else
  bad "(mv-host) retired strih-mv-host helper still installed: unit=$( [ -e "$MVH_UNIT" ] && echo present || echo absent ) enabled=$( [ -L "$MVH_WANTS" ] && echo yes || echo no ) helper=$( [ -e "$MVH_HELPER" ] && echo present || echo absent ) -- re-run setup-strih.sh step 8b"
fi

# 24) avahi-browse present (issue 1352): the NDI/mDNS discovery CLI (avahi-utils) -- Ubuntu 26.04 omits
#     it with the avahi daemon, and the rig discovery gates read blind without it. FAIL loud.
command -v avahi-browse >/dev/null 2>&1 \
  && ok "(avahi) avahi-browse present (NDI/mDNS discovery)" \
  || bad "(avahi) avahi-browse MISSING -- install avahi-utils (re-run setup-strih.sh step 4b)"

# 25) DistroAV [NDIPlugin] output identity in user.ini (issue 1352): the BARE names
#     MainOutputName=2ME PGM / PreviewOutputName=2ME PVW + both Enabled=true (DistroAV prepends the
#     hostname -> announced STRIH-SNV (2ME PGM)/(2ME PVW); a namespaced name here would double it).
#     FAIL loud.
NDI_USER_INI="${USER_HOME}/.config/obs-studio/user.ini"
NDI_INI_MISSING=""
mapfile -t NDI_KVS < <(obs_box_ndi_output_kvs)   # issue 1412: the role's set (strih: MainOutputName=2ME PGM / PreviewOutputName=2ME PVW)
[ "${#NDI_KVS[@]}" -gt 0 ] || NDI_INI_MISSING=" [obs_box_ndi_output_kvs printed nothing]"
for _kv in "${NDI_KVS[@]}"; do
  grep -qF "$_kv" "$NDI_USER_INI" 2>/dev/null || NDI_INI_MISSING="${NDI_INI_MISSING} [${_kv}]"
done
if [ -z "$NDI_INI_MISSING" ]; then
  ok "(ndi-outputs) user.ini [NDIPlugin] ${NDI_KVS[*]}"
else
  bad "(ndi-outputs) ${NDI_USER_INI} missing DistroAV output identity:${NDI_INI_MISSING} -- re-run setup-strih.sh step 7"
fi

# 26) BrowserHWAccel=false in global.ini (issue 1317): the ONLY guard against the CEF int3 crash-loop
#     (exit 133 every ~60 s) of the browser sources on this RTX/GNOME-Wayland stack. FAIL loud.
GLOBAL_INI="${USER_HOME}/.config/obs-studio/global.ini"
if grep -qE '^BrowserHWAccel=false' "$GLOBAL_INI" 2>/dev/null; then
  ok "(browser-hwaccel) global.ini [General] BrowserHWAccel=false (CEF crash-loop guard)"
else
  bad "(browser-hwaccel) ${GLOBAL_INI} missing BrowserHWAccel=false -- CEF browser sources int3 crash-loop; re-run setup-strih.sh step 7"
fi
# issue 1616: the log of an event outlives 10 OBS starts
if grep -q '^MaxLogs=40$' "$GLOBAL_INI" 2>/dev/null; then
  ok "(obs-logs) global.ini [General] MaxLogs=40"
else
  bad "(obs-logs) ${GLOBAL_INI} has no MaxLogs=40 -- an event's OBS log is deleted after 10 OBS starts; re-run setup-strih.sh step 7 with OBS stopped"
fi

# 27) unused obs-plugins pruned (issue 1317): decklink*.so / obs-qsv11.so / obs-vst.so must be ABSENT
#     in BOTH the /opt bundle copy AND the /usr-prefix copy the running OBS loads. The prune LIST +
#     the two DIRS are the SAME source of truth setup-strih.sh step 4 prunes with. FAIL loud.
PLUGIN_PRESENT=""
while IFS= read -r _pdir; do
  [ -d "$_pdir" ] || continue
  while IFS= read -r _pat; do
    [ -n "$_pat" ] || continue
    # $_pat may be a glob (decklink*.so) -- UNQUOTED so it expands against the plugin dir.
    for _pf in "$_pdir"/$_pat; do
      [ -e "$_pf" ] && PLUGIN_PRESENT="${PLUGIN_PRESENT} ${_pf}"
    done
  done < <(strih_lx_obs_plugin_prune_list)
done < <(strih_lx_obs_plugin_dirs "$GENLOCK_DIR" /usr/lib/x86_64-linux-gnu)
if [ -z "$PLUGIN_PRESENT" ]; then
  ok "(plugin-prune) unused obs-plugins absent ($(strih_lx_obs_plugin_prune_list | tr '\n' ' '))"
else
  bad "(plugin-prune) dead obs-plugins still present:${PLUGIN_PRESENT} -- re-run setup-strih.sh step 4"
fi

# 28) scene-collection hygiene (issue 1317, REPORT-ONLY): count shader_filter filters + scripts-tool
#     entries in the ACTIVE collection JSON via the pure strih_collection_hygiene_verdict; NOTE only --
#     provisioning NEVER rewrites the owner's collection, it only reports (a re-import re-introduces the
#     boot popups this bake-in warns about).
COLL_JSON="$(strih_active_collection_json "${USER_HOME}/.config/obs-studio")"
if [ -n "$COLL_JSON" ] && command -v python3 >/dev/null 2>&1; then
  HYG_COUNTS="$(strih_collection_hygiene_counts "$COLL_JSON")"
  if [ -n "$HYG_COUNTS" ]; then
    # HYG_COUNTS is "SHADER LUA" -- word-split into the two args on purpose.
    # shellcheck disable=SC2086
    HYG_VERDICT="$(strih_collection_hygiene_verdict $HYG_COUNTS || true)"
    if [ "$HYG_VERDICT" = ok ]; then
      note "(collection-hygiene) active collection clean (0 shader_filter, 0 scripts-tool) -- report-only"
    else
      note "(collection-hygiene) active collection carries ${HYG_VERDICT} (a re-import re-introduces the boot popups; owner-reversible in the UI) -- report-only, provisioning never rewrites the collection"
    fi
  else
    note "(collection-hygiene) could not parse ${COLL_JSON} -- report-only"
  fi
else
  note "(collection-hygiene) active collection JSON / python3 absent -- report-only"
fi

# 29) RustDesk remote desktop (issue 1317; issue 1462: not installed / not active / no connect ID / no
#     permanent password all FAIL -- stream-snv was handed over without it). The (rustdesk) row: strih_rustdesk_grade_row, reads rustdesk --get-id.
RD_ROW="$(strih_rustdesk_grade_row "$(hostname -s)")"
case "$RD_ROW" in OK\|*) ok "${RD_ROW#OK|}" ;; *) bad "${RD_ROW#FAIL|}" ;; esac

# 6b) dantesync ROLE live check (issue 1317): :8898/status reachable AND mode LOCK/NANO AND -- for the
#     server role (the post-M4 default: the notebook IS the fleet NTP master) -- an ntp UDP :123
#     listener. Complements item 6 (unit active + fresh offset) with the role/serving-state proof via
#     the pure strih_lx_dantesync_status_role_verdict.
DS_ROLE_V="$(strih_lx_dantesync_role)"
DS_STATUS="$(curl -s --max-time 4 http://127.0.0.1:8898/status 2>/dev/null || true)"
[ -n "$DS_STATUS" ] && DS_REACH=1 || DS_REACH=0
DS_MODE="$(printf '%s' "$DS_STATUS" | grep -oE '"mode":"[A-Za-z]+"' | head -1 | sed 's/.*:"//; s/"//' || true)"
[ -n "$DS_MODE" ] || DS_MODE=absent
# Match the PORT column only (field 4 = Local-Address:Port), not the whole line -- an IPv6 address
# containing the hextet `123` (e.g. fe80::123:abcd) would false-match a whole-line grep. Capture then
# grep a here-string (no upstream pipe to SIGPIPE the `ss|awk` under pipefail); `|| true` is drain-safe.
DS_UDP_PORTS="$(ss -uln 2>/dev/null | awk 'NR>1{print $4}' || true)"
if grep -qE ':123$' <<<"$DS_UDP_PORTS"; then DS_UDP123=1; else DS_UDP123=0; fi
DS_ROLE_VERDICT="$(strih_lx_dantesync_status_role_verdict "$DS_ROLE_V" "$DS_REACH" "$DS_MODE" "$DS_UDP123" || true)"
case "$DS_ROLE_VERDICT" in
  ok)
    if [ "$DS_ROLE_V" = server ]; then
      ok "(dantesync-role) server: :8898/status mode=${DS_MODE} + NTP :123 listener (fleet NTP master)"
    else
      ok "(dantesync-role) client: :8898/status mode=${DS_MODE}"
    fi ;;
  unreachable)     bad "(dantesync-role) :8898/status not answering -- dantesync down / no HTTP status" ;;
  no-ntp-listener) bad "(dantesync-role) server role but NO UDP :123 listener -- the fleet's NTP master is not serving NTP; re-run setup-strih.sh step 2" ;;
  mode:*)          bad "(dantesync-role) :8898/status ${DS_ROLE_VERDICT} (not LOCK/NANO) -- clock not disciplined" ;;
  *)               bad "(dantesync-role) unknown verdict '${DS_ROLE_VERDICT}'" ;;
esac

# 6d) dsync PTP NIC (issue 1439): /status names the configured AND the joined NIC, both the rig NIC.
DS_NIC_V="$(strih_dantesync_iface_grade "$(strih_dantesync_rig_nic 2>/dev/null || true)")"; case "$DS_NIC_V" in ok:*) ok "(dantesync-nic) PTP bound to + joined on the rig NIC ${DS_NIC_V#ok:}" ;; *) bad "(dantesync-nic) ${DS_NIC_V} (ok = --interface <rig NIC> and joined there; re-run setup-strih.sh step 2, it restarts dsync once)" ;; esac
# 6c) dantesync UNIT content (issue 1372), read-only: the installed unit is byte-identical to the one
#     setup-strih step 2 emits for the role, no drop-in overrides it, and the running process runs its
#     ExecStart (strih_dantesync_unit_verdict). Step 2 restarts only on a change (a date-master restart
#     steps the whole fleet date), so drift is caught HERE, never by a blind restart on a deploy.
DS_UNIT_PATH_V="/etc/systemd/system/dsync.service"
DS_ARGS_V="$(strih_lx_dantesync_args 2>/dev/null)" || DS_ARGS_V=""
DS_UNIT_ARGV_V="$(strih_dantesync_running_argv 2>/dev/null || true)"
if DS_UNIT_WANT="$(strih_dantesync_unit_text "$DS_ROLE_V" "$DS_ARGS_V" "$(strih_dantesync_rig_nic 2>/dev/null)" 2>/dev/null)"; then
  DS_UNIT_V="$(strih_dantesync_unit_verdict "$DS_UNIT_WANT" "$DS_UNIT_PATH_V" "${DS_UNIT_PATH_V}.d" "$DS_UNIT_ARGV_V" || true)"
else
  DS_UNIT_V=no-unit
fi
DS_UNIT_FIX="re-run setup-strih.sh in the nightly window (step 2 then restarts dantesync; a date-master restart steps the fleet date)"
case "$DS_UNIT_V" in
  ok)          ok "(dantesync-unit) unit matches the provisioned ${DS_ROLE_V} unit, no drop-in, the process runs it" ;;
  masked)      bad "(dantesync-unit) ${DS_UNIT_PATH_V} is masked by an operator (-> /dev/null) -- setup-strih leaves a mask alone; unmask it deliberately" ;;
  differs)     bad "(dantesync-unit) ${DS_UNIT_PATH_V} is missing or differs from the provisioned ${DS_ROLE_V} unit -- ${DS_UNIT_FIX}" ;;
  dropin)      bad "(dantesync-unit) a ${DS_UNIT_PATH_V}.d/*.conf drop-in overrides the provisioned unit -- ${DS_UNIT_FIX}" ;;
  not-applied) bad "(dantesync-unit) the running dantesync (${DS_UNIT_ARGV_V}) is not the unit's ExecStart -- restart it in the nightly window (a date-master restart steps the fleet date)" ;;
  no-unit)     bad "(dantesync-unit) the box facts give no valid dantesync unit (role '${DS_ROLE_V}') -- fix scripts/strih-boxes/$(strih_lx_hostname).env" ;;
  *)           bad "(dantesync-unit) cannot read ${DS_UNIT_PATH_V} (verdict '${DS_UNIT_V}')" ;;
esac

# 30) ffmpeg/ffprobe present (issue 1317): the on-box recording-verdict E2E spawns ffprobe to demux
#     the strih recording; without ffmpeg the [8/8] on-box verdict fails. FAIL loud (release gate).
FFMPEG_MISSING=""
for _t in ffprobe ffmpeg; do
  command -v "$_t" >/dev/null 2>&1 || FFMPEG_MISSING="${FFMPEG_MISSING} ${_t}"
done
if [ -z "$FFMPEG_MISSING" ]; then
  ok "(ffmpeg) ffprobe + ffmpeg present (on-box recording-verdict E2E)"
else
  bad "(ffmpeg) missing:${FFMPEG_MISSING} -- the on-box recording-verdict E2E cannot demux the recording; re-run setup-strih.sh step 4b (apt install ffmpeg)"
fi

# 31) bkshading shading-control service (issue 1353): the panel backend, provisioned ENABLE-ONLY by
#     setup-strih.sh step 16c (the SUPERVISOR deploys the running service; the Windows service is the
#     fallback until the owner accepts). Grade like intercom-hub: an installed + enabled but
#     INACTIVE unit is the CORRECT enable-only state (report-only); an ACTIVE unit is asserted HARD --
#     the :8770 listener OWNER must be the bkshading binary (the rule's "confirm the listener's owner"
#     check via ss -tlnp) AND /api/version must answer (the SERVICE's route -- /api/state is the
#     relay's / intercom hub's endpoint, :8770/api/state is 404), else the service is broken (FAIL loud).
if WHY="$(obs_box_step_applies 16c)"; then   # issue 1412
BKSH_PORT="${BKSHADING_SERVICE_PORT:-8770}"
if [ -f /etc/systemd/system/bkshading-service.service ]; then
  BKSH_EN="$(systemctl is-enabled bkshading-service 2>/dev/null || echo unknown)"
  BKSH_ACT="$(systemctl is-active bkshading-service 2>/dev/null || echo inactive)"
  if [ "$BKSH_ACT" = active ]; then
    # Capture ss output first, then grep a here-string (no upstream pipe to SIGPIPE under pipefail).
    BKSH_SS="$(ss -tlnp 2>/dev/null | grep -E ":${BKSH_PORT} " || true)"
    BKSH_OWNER="$(printf '%s\n' "$BKSH_SS" | strih_bkshading_listener_owner || true)"
    BKSH_API="$(curl -fsS --max-time 3 "http://127.0.0.1:${BKSH_PORT}/api/version" 2>/dev/null || true)"
    if [ "$BKSH_OWNER" = bkshading ] && [ -n "$BKSH_API" ]; then
      ok "(bkshading-service) active: :${BKSH_PORT} listener owned by bkshading + /api/version answers"
    else
      bad "(bkshading-service) active but unhealthy (:${BKSH_PORT} owner='${BKSH_OWNER:-none}', /api/version=$([ -n "$BKSH_API" ] && echo answered || echo silent)) -- the running service is broken; check journalctl -u bkshading-service"
    fi
  else
    note "(bkshading-service) installed (enabled=${BKSH_EN}, active=${BKSH_ACT}); enable-only until the supervisor deploys the running service (issue 1353) -- report-only, an inactive unit is correct"
  fi
else
  bad "(bkshading-service) unit /etc/systemd/system/bkshading-service.service not installed -- re-run setup-strih.sh step 16c (issue 1353)"
fi

strih_bkshading_version_grade "http://127.0.0.1:${BKSH_PORT}"   # issue 1487: against the shading pin
else note "(bkshading-service) not graded: ${WHY}"; fi
# 37)-40) issue 1399 session apps (scripts/lib/strih-session-apps.sh, sourced by strih-provision.sh): the
#     browser-source keeper (unit + its last pass), the shading panel window (unit + "Shading" on :0),
#     Companion Satellite (unit + the /opt binary as its main process) and its watch (timer + last pass).
strih_session_apps_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(session-apps) the grader did not print all of its rows"

# 41) issue 1404 stream program-audio sampler (scripts/lib/strih-program-audio.sh, its header: the rows).
if WHY="$(obs_box_step_applies 16e)"; then   # issue 1412: only a box that runs the sampler grades it
  strih_program_audio_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(program-audio) the grader did not print all of its rows"
else note "(program-audio) not graded: ${WHY}"; fi
# 42) issue 1417 camera tally (scripts/lib/strih-tally.sh): units, :9240 /state, atemrpi.local, OBS program, the :9247 contract (issue 1606).
if WHY="$(obs_box_step_applies 16f)"; then strih_tally_grade_report "${HERE}/.." "${STRIH_LX_USER:-newlevel}" || bad "(tally) the grader did not print all of its rows"
else note "(tally) not graded: ${WHY}"; fi
# 43) issue 1418 operator surface (scripts/lib/strih-operator.sh, its header: the 14 rows) + 44) issue 1420 kiosk panel (scripts/lib/obs-box-panel.sh).
strih_operator_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(operator) the grader did not print all of its rows"; obs_box_panel_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(panel) the grader did not print all of its rows"; obs_box_session_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(session) the grader did not print all of its rows"   # 48) issue 1466 the session start + the XFCE session (scripts/lib/obs-box-xfce.sh)
# 45) issue 1399 HTTPS front end (scripts/lib/strih-https.sh: nginx + each name's cert + the upstreams + renewal) + issue 1453 tunnel + TURN (strih-interkom-public.sh).
if WHY="$(obs_box_step_applies 16i)"; then strih_https_grade_report || bad "(https) the grader did not print all of its rows"; strih_interkom_public_grade_report || bad "(https-public) the grader did not print both rows"; else note "(https) not graded: ${WHY}"; fi
if WHY="$(obs_box_step_applies 16k)"; then strih_cambox_log_sink_grade_report || bad "(log-sink) the grader did not print all of its rows"; else note "(log-sink) not graded: ${WHY}"; fi   # 46) issue 1394 cambox log sink (scripts/lib/strih-cambox-log-sink.sh: files, units, listeners)
obs_box_avsync_dock_grade_report "${STRIH_LIBDIR:-/usr/lib/x86_64-linux-gnu}" "${STRIH_SHAREDIR:-/usr/share}" "${LOG:-}" "${USER_HOME}/.config/obs-studio/user.ini" || bad "(avsync-dock) the grader did not print all of its rows"; obs_box_loudness_dock_grade_report "${STRIH_LIBDIR:-/usr/lib/x86_64-linux-gnu}" "${STRIH_SHAREDIR:-/usr/share}" "${LOG:-}" "${USER_HOME}/.config/obs-studio/user.ini" || bad "(loudness-dock) the grader did not print all of its rows"   # 47) issue 1470 A/V-sync dock + issue 1436 LUFS meter (scripts/lib/obs-box-{avsync,loudness}-dock.sh: installed + loaded on every role, the saved layout on the stream role)
strih_vswitcher_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(vswitcher) the grader did not print all of its rows"   # 51) issue 1656: vswitcher as pinned, its files as the facts say (scripts/lib/strih-vswitcher.sh)
stream_streamer_grade_report "${HERE}/.." "$USER_HOME" "${STRIH_LX_USER:-newlevel}"   # 52) issue 1744: streamer beside OBS on a stream box (scripts/lib/stream-streamer.sh)

# 16) NIC IRQs off the OBS cores. issue 1425: with STRIH_HOUSEKEEPING_CPUS the housekeeping rows (scripts/lib/strih-housekeeping.sh).
#     Else (issue 1317 item H) the USB NIC's xhci IRQ on a SINGLE E-core, its counter ADVANCING over a live 2-s window (never a static read).
if WHY="$(obs_box_step_applies 11b)"; then   # issue 1412: a PCIe rig NIC has no xhci IRQ to grade
  if [ "$(strih_lx_housekeeping_cpus)" != none ]; then strih_housekeeping_grade_report "$USER_HOME" "${STRIH_LX_USER:-newlevel}" || bad "(housekeeping) the grader did not print all of its rows"; else
  IRQ_TARGET_IP="${STRIH_LX_TARGET_IP:-$(strih_lx_ip)}"
  IRQ_IFACE="${STRIH_NIC_IFACE:-}"
  if [ -z "$IRQ_IFACE" ]; then
    # driver-first (the box's STRIH_NIC_DRIVER fact -- a USB rig NIC, e.g. r8152), then fall back to
    # the address match, also for MULTI (issue 1425: the strih_lx_rig_nic rule, a multi-port card).
    IRQ_DRV="$(strih_nic_iface_by_driver /sys "$(strih_lx_nic_driver)" 2>/dev/null || true)"
    case "$IRQ_DRV" in
      MULTI:*|"") IRQ_IFACE="$(ip -o -4 addr show 2>/dev/null | awk -v ip="$IRQ_TARGET_IP" 'BEGIN { gsub(/\./, "\\.", ip) } $4 ~ ("^" ip "/") { print $2; exit }' || true)" ;;
      *)       IRQ_IFACE="$IRQ_DRV" ;;
    esac
  fi
  IRQ_PCIFN=""; [ -n "$IRQ_IFACE" ] && IRQ_PCIFN="$(strih_nic_xhci_pci_function /sys "$IRQ_IFACE" 2>/dev/null || true)"
  IRQ_NUMS="";  [ -n "$IRQ_PCIFN" ] && IRQ_NUMS="$(strih_nic_xhci_irqs /proc/interrupts "$IRQ_PCIFN" 2>/dev/null || true)"
  if [ -z "$IRQ_IFACE" ] || [ -z "$IRQ_PCIFN" ] || [ -z "$IRQ_NUMS" ]; then
    bad "NIC xhci IRQ affinity: could not resolve the xhci IRQ (iface='${IRQ_IFACE}' pcifn='${IRQ_PCIFN}' irqs='${IRQ_NUMS}')"
  else
    ATOM_FIRST="$(strih_cpulist_min "$(cat /sys/devices/cpu_atom/cpus 2>/dev/null || true)" 2>/dev/null || true)"
    # On this hybrid box cpu_atom is a stable kernel file; if it is unreadable the verdict skips the
    # E-core floor (>= first cpu_atom) and enforces only single-cpu placement -- surface that so a
    # low-P-core pin can't read "ok" silently on a transient cpu_atom read failure.
    [ -n "$ATOM_FIRST" ] || note "  cpu_atom unreadable -- E-core floor check skipped (single-cpu placement still enforced)"
    irq_all_ok=1
    for irqn in $IRQ_NUMS; do
      AFF="$(cat "/proc/irq/${irqn}/smp_affinity_list" 2>/dev/null || true)"
      VERD="$(strih_nic_irq_affinity_verdict "$AFF" "$ATOM_FIRST" 2>/dev/null || true)"
      C1="$(strih_irq_total_count /proc/interrupts "$irqn" 2>/dev/null || true)"
      sleep 2
      C2="$(strih_irq_total_count /proc/interrupts "$irqn" 2>/dev/null || true)"
      ADV=no; strih_counter_advanced "$C1" "$C2" && ADV=yes || true
      if [ "$VERD" = ok ] && [ "$ADV" = yes ]; then
        : # this IRQ passes both the single-E-core placement and the advancing-counter liveness
      else
        irq_all_ok=0
        note "  IRQ ${irqn}: affinity='${AFF}' verdict=${VERD} advancing=${ADV} (want a single cpu >= ${ATOM_FIRST}, advancing)"
      fi
    done
    if [ "$irq_all_ok" = 1 ]; then
      ok "NIC xhci IRQ(s) [${IRQ_NUMS}] pinned to a single E-core (>= cpu ${ATOM_FIRST}) and advancing (iface ${IRQ_IFACE})"
    else
      bad "NIC xhci IRQ affinity FAILED (iface ${IRQ_IFACE}, irqs ${IRQ_NUMS}): each must be a single cpu >= first cpu_atom (${ATOM_FIRST}) AND advancing over 2 s"
    fi
  fi
  fi
else
  note "NIC xhci IRQ affinity not graded: ${WHY}"
fi

# 36) rig NIC driver version, USB Gen 2 link, 5G link, NM pinning vs the box facts (issue 1391, strih-nic-driver.sh).
strih_nic_grade_report /sys "$(ip -o -4 addr show 2>/dev/null || true)" || bad "(nic) the rig-NIC grader printed no row"; strih_egress_pacing_grade_report || bad "(egress-pacing) the grader did not print its rows"   # issue 1553: the sender egress pacing (scripts/lib/strih-egress-pacing.sh)
obs_audio_buffering_verify_row "$(strih_lx_audio_buffering_ms)" "$USER_HOME" "$LOG"   # 48) the FIXED OBS audio buffering == the box fact (issue 1425)
strih_jxs_verify_row "$LOG" "$(strih_box_fact STRIH_JXS_CAMERAS 2>/dev/null || true)"; strih_jxs_hold_verify_row "$LOG" "$(strih_jxs_program_resend_hold 2>/dev/null || true)"; strih_jxs_camera_hold_verify_row "$LOG"   # 49) + (jxs-hold) the program input's and (strih) every camera input's derived resend hold (issue 1553); every running JPEG XS source: lost_slices=0 over its last minute (issue 1387, scripts/lib/strih-jxs-verify.sh)
strih_jxs_config_verify_row "$USER_HOME"; strih_jxs_output_start_row "$USER_HOME" "$LOG"; strih_obs_dropin_verify_row "$USER_HOME"; strih_obs_rig_verify_row "$USER_HOME"; obs_box_nstack_verify_row "$USER_HOME" "$(pgrep -x -u "${USER_HOME##*/}" obs | head -n 1 || true)"; strih_jxs_sender_verify_row "$LOG"; strih_obs_nice_rows "$USER_HOME"   # 49) + the OBS thread nice grant + the running OBS RLIMIT_NICE, every role (issue 1637); the JPEG XS config vs the box facts (manifest, inputs, program output), the output's start, the OBS network wait (issue 1387, strih-jxs-provision.sh); each input's LIVE sender binding + foreign_sender=0 (issue 1561, strih-jxs-sender.sh)

# 35) Downstream Keyer OBS plugin (issue 1361): setup-strih.sh step 4c installs the pinned upstream
#     plugin into the /usr prefix OBS loads; FAIL unless the installed .so has the pinned sha256 (the
#     exact file strih-snv ran by hand before) and its locale is present. Placed BEFORE item 34: the
#     item-34 behaviour test runs the text from "# 34)" up to "# 32)" with only ndi-discovery.sh
#     sourced; the baseline item 32 (which also grades rtprio-off, the retired item 33) closes the list.
_dsk_so="$(obs_dsk_so_path "${STRIH_LIBDIR:-/usr/lib/x86_64-linux-gnu}")"
_dsk_sha="$(sha256sum "$_dsk_so" 2>/dev/null | awk '{print $1}' || true)"
_dsk_loc=0
[ -f "$(obs_dsk_data_dir "${STRIH_SHAREDIR:-/usr/share}")/locale/en-US.ini" ] && _dsk_loc=1
_dsk_verdict="$(obs_dsk_verdict "$_dsk_sha" "$(obs_dsk_so_sha256)" "$_dsk_loc")" || true
if [ "$_dsk_verdict" = ok ]; then
  ok "(downstream-keyer) $(obs_dsk_version) installed at ${_dsk_so} (pinned sha256)"
else
  bad "(downstream-keyer) ${_dsk_verdict#FAIL: } at ${_dsk_so} -- re-run setup-strih.sh step 4c (issue 1361)"
fi
obs_audio_monitor_grade_report   # issue 1436: the stream operator's Audio Monitor plugin (stream role)

# 34) NDI discovery receiver config (issue 1342): networks.ips lists every PINNED managed NDI sender
#     (the SAME scripts/lib/ndi-discovery.sh generator setup-strih.sh step 4b writes with --
#     strih-snv/stream; songs-snv best-effort), lists NO cambox IP (issue 1389) and no networks.discovery,
#     in BOTH readers' config (~/.ndi: OBS + bkshading; /etc/ndi: intercom-hub, whose ProtectHome hides
#     ~/.ndi) + the hub's NDI_CONFIG_DIR drop-in (none without a hub, issue 1439). Read-only; FAIL on any
#     miss (a renumbered sender FAILs until re-provisioned). Placed BEFORE item 32, which closes the list.
_ndi_required="$(ndi_discovery_sender_ips pinned)" || _ndi_required=""
_ndi_dropin_dir="$(ndi_discovery_dropin_config_dir "$(cat "$NDI_DISCOVERY_INTERCOM_DROPIN" 2>/dev/null || true)")"
if [ -z "$_ndi_required" ]; then
  bad "(ndi-discovery) could not generate the managed NDI sender list (camera-set.sh + obs-fleet.sh ndi-sender facet) -- both configs ungraded"
else
  for _ndi_dir in "${USER_HOME}/.ndi" "$NDI_DISCOVERY_SYSTEM_DIR"; do
    _ndi_text="$(cat "${_ndi_dir}/${NDI_DISCOVERY_CONFIG_NAME}" 2>/dev/null || true)"
    _ndi_verdict="$(ndi_discovery_config_verdict "$_ndi_text" "$_ndi_required")"
    if [ "$_ndi_verdict" = ok ]; then
      ok "(ndi-discovery) ${_ndi_dir}/${NDI_DISCOVERY_CONFIG_NAME}: networks.ips lists every managed sender and no cambox"
    else
      bad "(ndi-discovery) ${_ndi_dir}/${NDI_DISCOVERY_CONFIG_NAME}: $(ndi_discovery_verdict_oneline "$_ndi_verdict") -- re-run setup-strih.sh step 4b (issue 1342)"
    fi
  done
  # A traveling sender (songs-snv.lan) is never REQUIRED, but when it resolves NOW to an address
  # the OBS config does not list (it was away at the last setup-strih run, or its lease moved), say so:
  # a NOTE, never a FAIL -- re-running setup-strih.sh picks it up.
  # Only the TRAVELING part (resolved minus pinned) is diffed -- a missing PINNED sender is already a
  # FAIL above, never re-reported here as "traveling".
  _ndi_resolved="$(ndi_discovery_sender_ips resolve 2>/dev/null)" || _ndi_resolved=""
  _ndi_traveling="$(ndi_discovery_list_minus "$_ndi_resolved" "$_ndi_required")"
  _ndi_drift="$(ndi_discovery_missing_ips "$(cat "${USER_HOME}/.ndi/${NDI_DISCOVERY_CONFIG_NAME}" 2>/dev/null || true)" "$_ndi_traveling")"
  if [ -n "$_ndi_drift" ]; then
    note "(ndi-discovery) a traveling NDI sender resolves now to ${_ndi_drift}, which ${USER_HOME}/.ndi/${NDI_DISCOVERY_CONFIG_NAME} does not list -- re-run setup-strih.sh step 4b to add it (issue 1342)"
  fi
fi
if ! WHY="$(obs_box_step_applies 13)"; then note "(ndi-discovery) no intercom hub on this box, so no hub NDI_CONFIG_DIR drop-in to grade -- ${WHY}"
elif [ "$_ndi_dropin_dir" = "$NDI_DISCOVERY_SYSTEM_DIR" ]; then
  ok "(ndi-discovery) intercom-hub NDI_CONFIG_DIR=${NDI_DISCOVERY_SYSTEM_DIR} drop-in present"
else
  bad "(ndi-discovery) ${NDI_DISCOVERY_INTERCOM_DROPIN} missing or NDI_CONFIG_DIR='${_ndi_dropin_dir:-<none>}' (want ${NDI_DISCOVERY_SYSTEM_DIR}) -- re-run setup-strih.sh step 13, which writes the hub's drop-ins (issue 1342)"
fi

# 32) the shared OBS-box appliance baseline (issue 1357) -- the ONE grader verify-imag.sh runs too
#     (scripts/lib/obs-box-baseline-verify.sh): network tuning, governor + strih-maxperf persistence,
#     the retired PM QoS idle bound gone (`cpu-latency-off`, issue 1614), never-sleep, boot safety net,
#     preempt=full low-latency kernel, AFFINITY-ONLY core reservation, rtprio off (no genlock grant, no
#     realtime limit on the running OBS -- the retired item 33), PRIME nvidia-primary, de-jitter, no operator crash popups, the lightdm -> openbox Xorg kiosk with
#     GNOME purged, the openbox autostart contract, the power envelope, the touchpad InputClass. One
#     PASS/FAIL line per item; a box missing ANY item FAILS (it supersedes the old never-sleep,
#     governor and crash-popup items).
HK_SLICE_EXCL="$(strih_housekeeping_slice_exclude)" || { bad "(housekeeping) the rig NIC IRQ CPU (STRIH_HOUSEKEEPING_CPUS) cannot be read"; HK_SLICE_EXCL=none; }; BASELINE_FACTS="$(bash -c "$(obs_box_baseline_gather_snippet strih "${STRIH_LX_USER:-newlevel}" strih-obs.service "$(strih_box_desktop)" "$HK_SLICE_EXCL")" 2>/dev/null || true)"
while IFS='|' read -r _bl_item _bl_state _bl_detail; do
  [ -n "$_bl_item" ] || continue
  if [ "$_bl_state" = OK ]; then
    ok "(baseline:${_bl_item}) ${_bl_detail}"
  else
    bad "(baseline:${_bl_item}) ${_bl_detail} -- re-run setup-strih.sh step $([ "$_bl_item" = timezone ] && echo 1 || echo 11) (the shared OBS-box baseline) and reboot"
  fi
done < <(obs_box_baseline_verdict <<<"$BASELINE_FACTS" || true)
strih_lx_power_limit_grade_here   # issue 1753: the power limit in the unit is the one of the box file
CRASH_DIR_V="${STRIH_CRASH_DIR:-/var/crash}"
CRASH_REPORTS_V="$(obs_box_crash_reports_count "$CRASH_DIR_V")"
if [ "$CRASH_REPORTS_V" != 0 ]; then
  note "(crash-popup) ${CRASH_REPORTS_V} stale crash report(s) in ${CRASH_DIR_V} -- update-notifier re-raises the popup for them at login; inspect (coredumpctl list) and clear them (supervisor data action)"
fi

obs_box_gpu_perf_grade_report "${STRIH_LX_USER:-newlevel}"   # 32b) always rc 0, every row via ok/bad/note; issue 1569: GPU at P0 under load (scripts/lib/obs-box-gpu-perf.sh)
mediabox_status_grade_here "${HERE}/.." "$STRIH_FACT_BOX"   # 46) issue 1602: the machine service (:8893), its facts, and every declared service installed (scripts/lib/mediabox-status.sh)
# (item 33, the strih-only rtprio-off check, is the baseline `rtprio` row of item 32 now -- issue 1357.)
echo ""
if [ "$WARNS" -gt 0 ]; then echo -e "${YELLOW}=== verify-strih.sh: ${WARNS} WARN(s) above: legal states that need a look ===${NC}"; fi
if [ "$FAILS" -eq 0 ]; then
  echo -e "${GREEN}=== verify-strih.sh: ALL CLEAR ===${NC}"; exit 0
else
  echo -e "${RED}=== verify-strih.sh: ${FAILS} gate item(s) FAILED ===${NC}"; exit 1
fi
