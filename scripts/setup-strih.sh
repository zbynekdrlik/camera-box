#!/bin/bash
# shellcheck extended-analysis=false # issue 1395: dataflow over this file's sourced closure passed 1 GB RSS, see scripts/lib/shellcheck-pin.sh
# strih-snv One-Shot Setup (issue 1317): provisions a Linux notebook as the strih cutter/mix box;
set -euo pipefail
# Pin a 022 umask: a caller running this under 077 (the 24.9.2026 deploy) made every directory it
# created root-only, and the intercom-hub (User=newlevel) could not read its own config.
umask 022
#
# The box:
#   * emits its NDI outputs under its own NAMESPACED `<STRIH_NDI_PREFIX> (...)` names (never a
#     `STRIH-SNV (...)` sender on the wire -- the stream box + receivers must never see two), and
#   * runs dantesync in the ROLE its fact file declares (strih-snv: `server`, the fleet NTP master since
#     the M4 cut-over 20.9.2026; a `client` box syncs from its STRIH_DANTESYNC_UPSTREAM).
#
# issue 1357 (owner rulings): the box itself is the SAME OBS-only appliance imag was -- every box-level
# item (lightdm autologin -> openbox on plain Xorg with GNOME purged, low-latency kernel, boot safety
# net, AFFINITY-ONLY core reservation, NVIDIA PRIME nvidia-primary, de-jitter + no crash popups,
# network tuning, max-performance persistence, power envelope, touchpad) comes from the shared
# scripts/lib/obs-box-baseline.sh that setup-imag.sh runs too (step 11 below), graded by the shared
# scripts/lib/obs-box-baseline-verify.sh. This script keeps only the strih ROLE steps.
#
# The strih role FACTS + pure decisions live in scripts/lib/strih-provision.sh (sourced below +
# unit-tested from tests/strih_provision_pure_functions.rs). This orchestrator is the enable-only,
# fail-loud flow around them; it reuses the shared genlock-markers.sh helper and the canonical
# remoteos-mcp / bundle-state tooling rather than re-implementing any of it.
#
# issue 1361: every box/venue FACT (hostname, IP, NDI prefix, dantesync role + upstream, intercom
# config, NIC rule, OBS profile/collection, NDI-runtime peer, Companion controller, CG sender, cameras)
# comes from the selected box's fact file scripts/strih-boxes/<box>.env, loaded + validated by
# scripts/lib/strih-box-facts.sh. One script for every strih box -- strih PP is a new fact file, never
# a copy of this script. A fact file with any TODO_OWNER value (a template) REFUSES, naming each fact.
#
# Usage (on the box):
#   sudo GH_TOKEN=<gh-pat-repo-read> ./setup-strih.sh [--box <name>] [--yes]    (default box: strih-snv)
# Env: MEDIABOX_STATUS_BINARY / MEDIABOX_STATUS_RUN = the machine service from a local file / that ci.yml run (issue 1602).

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_USER="${STRIH_LX_USER:-newlevel}"
USER_HOME="/home/${DESKTOP_USER}"
OBS_CFG="${USER_HOME}/.config/obs-studio"
GENLOCK_REPO="${GENLOCK_REPO:-zbynekdrlik/mediabox}"
GENLOCK_DIR="/opt/obs-genlock"
REC_DIR="/srv/_REC"
TOTAL_STEPS=17

step() { echo -e "${GREEN}[$1/${TOTAL_STEPS}] $2${NC}"; }
warn() { echo -e "${YELLOW}$1${NC}"; }
fail() { echo -e "${RED}FAIL: $1${NC}" >&2; exit 1; }

# shellcheck source=scripts/lib/strih-box-facts.sh
. "${HERE}/lib/strih-box-facts.sh"   # issue 1361: the ONE per-box fact loader (--box <name>)
# shellcheck source=scripts/lib/strih-provision.sh
. "${HERE}/lib/strih-provision.sh"
# shellcheck source=scripts/lib/strih-drm-output.sh
. "${HERE}/lib/strih-drm-output.sh"   # issue 1346: the DRM-lease HDMI output config + verdict helpers
# shellcheck source=scripts/lib/genlock-markers.sh
. "${HERE}/lib/genlock-markers.sh"
# shellcheck source=scripts/lib/genlock-stats-abi.sh
. "${HERE}/lib/genlock-stats-abi.sh"   # issue 1302: reads the staged GENLOCK_STATS_ABI.txt back (step 4)
# shellcheck source=scripts/lib/ndi-discovery.sh
. "${HERE}/lib/ndi-discovery.sh"   # issue 1342: the receiver-side NDI config, networks.ips (with setup-device.sh)
# shellcheck source=scripts/lib/ndi-runtime.sh
. "${HERE}/lib/ndi-runtime.sh"   # issue 1317: shared NDI 6.3.2 runtime install recipe (with setup-imag.sh)
# shellcheck source=scripts/lib/obs-box-baseline.sh
. "${HERE}/lib/obs-box-baseline.sh"   # issue 1357: the ONE OBS-box appliance baseline (the SAME lib setup-imag.sh runs)
# shellcheck source=scripts/lib/remoteos-mcp.sh
. "${HERE}/lib/remoteos-mcp.sh"   # issue 1479: step 10 READS the agent remoteos-mcp owns (remoteos_mcp_owned_verdict)
# shellcheck source=scripts/lib/obs-downstream-keyer.sh
. "${HERE}/lib/obs-downstream-keyer.sh"   # issue 1361: the pinned Downstream Keyer OBS plugin (step 4c)
# shellcheck source=scripts/lib/bundle-state-files.sh
. "${HERE}/lib/bundle-state-files.sh"   # issue 1386: the ONE declared :8899 server file set (step 9; with setup-imag.sh)
# shellcheck source=scripts/lib/strih-dantesync.sh
. "${HERE}/lib/strih-dantesync.sh"   # issue 1372: step 2 restarts dantesync only on a real change
# shellcheck source=scripts/lib/strih-nic-driver.sh
. "${HERE}/lib/strih-nic-driver.sh"   # issue 1391: step 1b, the rig NIC's out-of-tree driver via DKMS

# shellcheck source=scripts/lib/mediabox-status.sh
. "${HERE}/lib/strih-obs-rig.sh"   # issue 1561: step 8, the on/off of OBS (obs-rig)
. "${HERE}/lib/obs-box-nstack.sh"   # issue 1667: step 8, our own NDI library on the stream computer
. "${HERE}/lib/mediabox-status.sh"   # issue 1602: step 16n, the machine service (:8893)
. "${HERE}/lib/nstack-release.sh"   # issue 1791: step 8, the library itself
. "${HERE}/lib/mediabox-install.sh"   # issue 1791: step 16q, it installs the pinned versions itself

# --- issue 1361: select + load the box facts BEFORE the source-guard, so a sourced setup (the unit
# tests) sees exactly the facts the real run uses. Any invalid / TODO_OWNER fact refuses here.
STRIH_FACT_BOX="$(strih_box_cli_box "$@")" || fail "usage: setup-strih.sh [--box <name>] [--yes]"
strih_box_load "$STRIH_FACT_BOX" \
  || fail "box '${STRIH_FACT_BOX}': scripts/strih-boxes/${STRIH_FACT_BOX}.env is missing, invalid or still has TODO_OWNER facts (listed above) -- refusing to provision"
STRIH_FACT_BOX="$(strih_box_loaded_name)"   # issue 1414: an old box name loaded its renamed box
obs_box_role_apply || fail "box '${STRIH_FACT_BOX}': its role / venue facts could not be applied (issue 1412, above)"

# --- source-guard: when sourced (the unit tests), stop here -- never run the destructive flow ----
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0 2>/dev/null || true
fi

[ "${EUID:-$(id -u)}" -eq 0 ] || fail "run as root (sudo)"
mediabox_status_setup_precheck || fail "issue 1602: no usable mediabox-status binary for this box (above); nothing was installed"

# issue 1357: the FIRST action, before any apt-get -- apt-get waits up to 10 min for a background apt
# run's dpkg lock instead of failing at once (the shared baseline drop-in; setup-imag.sh runs it too).
obs_box_apt_lock_timeout

STATIC_IP="$(strih_lx_ip)"
STRIH_HOST="$(strih_lx_host)"
BOX_NAME="$(strih_lx_hostname)"

echo -e "${GREEN}=== ${BOX_NAME} setup (issue 1317 / 1361): Linux strih cutter, facts scripts/strih-boxes/${STRIH_FACT_BOX}.env, host ${STRIH_HOST} ===${NC}"
# issue 1425: the audio-buffering marker FIRST -- libobs reads it once, at OBS start (28.10 strih-pp: 11 s too late); never restarts OBS.
obs_audio_buffering_install "$USER_HOME" "$DESKTOP_USER" "$(strih_lx_audio_buffering_ms)" || fail "issue 1425: the fixed OBS audio buffering marker could not be written (above)"
obs_audio_buffering_running_note "$USER_HOME" "$DESKTOP_USER" "$(strih_lx_audio_buffering_ms)"

# ---------------------------------------------------------------------------------------------
step 1 "Static IP (NetworkManager) + hostname $(strih_lx_hostname)"
command -v nmcli >/dev/null 2>&1 || fail "nmcli required (desktop Ubuntu NetworkManager)"
echo "  (operator: assign ${STATIC_IP}/23 to the rig NIC via nmcli, pin the profile with connection.interface-name <rig NIC>$(strih_nic_ring_note "$(strih_lx_nic_driver)") -- recorded here as the target; step 16g sets connection.autoconnect no on every other wired profile on the rig subnet and brings it down; verify-strih item 36 grades the pinning)"
strih_hostname_apply "$(strih_lx_hostname)" /etc/hosts
obs_box_timezone

# ---------------------------------------------------------------------------------------------
# issue 1391: the rig NIC's out-of-tree driver (the 5 GbE RTL8157 has no in-tree driver on the 7.0 kernels)
# from the pinned vendor/ source through DKMS, so every kernel gets it (scripts/lib/strih-nic-driver.sh).
# Idempotent (a NOOP plan changes nothing); it never reloads the module live -- that would drop the rig
# NIC, this ssh session and dantesync's PTP -- the DKMS module loads at the next boot.
# A lettered sub-step so TOTAL_STEPS stays 17 (test-pinned).
NIC_OOT="$(strih_lx_nic_oot_driver)"
step "1b" "Rig NIC out-of-tree driver (${NIC_OOT}) via DKMS -- no live reload"
if [ "$NIC_OOT" = none ]; then
  echo "  the box declares no out-of-tree NIC driver (STRIH_NIC_OOT_DRIVER=none)"
else
  strih_nic_driver_apply "${HERE}/.." "$NIC_OOT" "$(strih_lx_nic_driver)" \
    || fail "rig NIC driver ${NIC_OOT}: the DKMS provisioning failed (above) -- the loaded module is untouched"
fi
step "1c" "Rig NIC stable name (issue 1502: a systemd .link from STRIH_NIC_RENAME, never a live rename)"
strih_nic_rename_apply "$(strih_lx_nic_rename)" "$(strih_lx_nic_driver)" || fail "rig NIC rename: the .link file could not be written (above)"
strih_nic_ring_apply /sys "$(ip -o -4 addr show 2>/dev/null || true)" || fail "rig NIC RX ring (issue 1534): not set (above)"
strih_nic_copybreak_apply /sys "$(ip -o -4 addr show 2>/dev/null || true)" || fail "rig NIC rx-copybreak (issue 1790): not set (above)"
strih_nic_lpm_apply /sys "$(ip -o -4 addr show 2>/dev/null || true)" || fail "rig NIC USB3 LPM (issue 1534): not set (above)"

# ---------------------------------------------------------------------------------------------
# issue 1317 (post-M4, 20.9.2026): the strih notebook IS the fleet's ONE NTP master (`strih.lan` ->
# strih-snv; the cam boxes take NTP from it), so strih-snv's dantesync ROLE is `server` (a bare
# `dantesync` daemon = NTP-master mode, ntp_server_mode in /etc/dsync/config.json). issue 1361: the
# role + its upstream are box FACTS (STRIH_DANTESYNC_ROLE / STRIH_DANTESYNC_UPSTREAM), so a venue whose
# strih is a CLIENT declares it in its fact file. The live box had a hand
# `dsync.service.d/10-ntp-master.conf` drop-in overriding the provisioned CLIENT ExecStart -- now
# the role is folded INTO the unit and the stale drop-in is removed.
DS_ROLE="$(strih_lx_dantesync_role)"
step 2 "DanteSync ${DS_ROLE} (single timesync authority; post-M4 the notebook is the fleet NTP master)"
# Purge any competing timesync daemon (ops hard rule: dantesync OWNS the clock -- never
# timesyncd/chrony/ptp4l alongside it).
for svc in systemd-timesyncd chrony chronyd ntp ntpsec; do
  systemctl disable --now "$svc" 2>/dev/null || true
done
# issue 1412 (G5): a FRESH box gets the pinned binary + the role config (strih-snv keeps its own; never rewritten).
dantesync_install "$DS_ROLE" "$(strih_lx_dante_gm)" || fail "dantesync binary/config install failed (above)"
# role -> args: server = bare (NTP master), client = --ntp-server <upstream fact>.
DS_ARGS="$(strih_lx_dantesync_args)" || fail "dantesync role '${DS_ROLE}' needs STRIH_DANTESYNC_UPSTREAM in the box facts"
# Fail-closed self-check (the guard BEFORE install): the role+args must be a COHERENT invocation --
# server with no args, or client with a genuine --ntp-server. An ambiguous shape refuses.
strih_lx_dantesync_role_ok "$DS_ROLE" "$DS_ARGS" \
  || fail "dantesync role '$DS_ROLE' args '$DS_ARGS' are an ambiguous invocation -- refuse to write an undefined dantesync unit"
echo "  dantesync role: ${DS_ROLE}  (args: '${DS_ARGS:-<bare NTP master>}')"
# issue 1317: install dantesync as a systemd SERVICE, role folded INTO the unit (the EXACT cambox
# shape: Type=simple, Restart=always). strih_dantesync_unit_text fail-closes on an ambiguous shape.
# The live box had a hand dsync.service.d/10-ntp-master.conf resetting ExecStart; the role is now
# IN the unit, so strih_dantesync_install removes any stale drop-in (two files describing one role).
# issue 1372: the unit is rewritten, reloaded and the daemon (re)started ONLY on a real change
# (strih_dantesync_install, scripts/lib/strih-dantesync.sh) -- restarting the fleet date master steps
# the whole rig's date, so a redeploy on an unchanged unit keeps it running.
DS_UNIT_TEXT="$(strih_dantesync_unit_text "$DS_ROLE" "$DS_ARGS" "$(strih_dantesync_rig_nic)")" \
  || fail "no dsync unit for role '$DS_ROLE' args '$DS_ARGS' (issue 1439: is the rig NIC resolvable? STRIH_NIC_IFACE overrides)"
strih_dantesync_install "$DS_UNIT_TEXT" "$DS_ROLE" \
  || fail "dsync.service install failed (role '${DS_ROLE}') -- see the line above"

# ---------------------------------------------------------------------------------------------
REC_ENC="$(strih_lx_profile_facts | grep '^rec_encoder=' | cut -d= -f2)"
step 3 "Encoder: NVIDIA driver / NVENC pre-check (record encoder ${REC_ENC}; the driver + PRIME install is baseline step 11) -- the stream role picks its encoder by GPU"
if WHY="$(obs_box_step_applies 3-nvenc)"; then   # issue 1412: the stream role encodes by GPU
# issue 1357: the NVIDIA driver + PRIME nvidia-primary are a BASELINE item now (obs_box_nvidia_prime,
# step 11, run in imag's order AFTER the boot safety net so the DKMS/grub change is guarded). On a box
# that already has the driver this reports NVENC; on a fresh box it only warns -- step 11 installs the
# driver, and verify-strih item 10 is the hard NVENC gate after the reboot.
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  echo "  nvidia-smi OK -- NVENC HEVC available for ${REC_ENC}"
else
  warn "  nvidia-smi missing/failing -- step 11 (baseline) installs nvidia-driver-595-open + PRIME; NVENC for ${REC_ENC} after the next boot (verify-strih item 10 gates it)"
fi
obs_box_strih_profile_provision "$OBS_CFG" "$DESKTOP_USER" "$(strih_lx_obs_profile)" || fail "issue 1361: the strih OBS profile could not be written (above)"

else
  echo "  ${WHY}"; obs_box_stream_encoder_provision "$OBS_CFG" "$DESKTOP_USER" "$(strih_lx_obs_profile)" || fail "issue 1412: the stream encoder/profile could not be provisioned (above)"
fi

# ---------------------------------------------------------------------------------------------
ART="$(obs_release_tarball_name "$(obs_pin_tag "${HERE}/..")")" || fail "issue 1487: scripts/obs-release.pin is unreadable"
step 4 "Genlock bundle -> ${GENLOCK_DIR} (the pinned obs release: ${ART})"
mkdir -p "$GENLOCK_DIR"
[ "${STRIH_LX_BUNDLE_SRC:-}" != pin ] || { STRIH_LX_BUNDLE_SRC="${HERE}/../obs-release/bundle-$$"; obs_release_bundle "${HERE}/.." "$STRIH_LX_BUNDLE_SRC" || fail "issue 1487: the pinned obs release did not fetch + verify (above) -- never another build"; }
if [ -d "${STRIH_LX_BUNDLE_SRC:-}" ]; then
  # issue 1317: NEVER install a bundle built for a different Ubuntu release than the box runs -- a
  # 24.04-built bundle (noble ffmpeg/Qt sonames) would crash OBS at load on the 26.04 strih-snv box.
  # Gate the STAGED bundle's TARGET-RELEASE marker vs the box's /etc/os-release VERSION_ID BEFORE the
  # cp -a (fail-closed on an absent marker -- a pre-marker bundle must be rebuilt, never trusted).
  SETUP_BOX_VERSION_ID="$( . /etc/os-release 2>/dev/null; printf '%s' "${VERSION_ID:-}" )"
  SRC_FLAGS="${STRIH_LX_BUNDLE_SRC%/}/STRIH_BUILD_FLAGS.txt"
  strih_lx_release_parity_ok "$(cat "$SRC_FLAGS" 2>/dev/null || true)" "$SETUP_BOX_VERSION_ID" \
    || fail "bundle release parity: ${SRC_FLAGS} must carry 'TARGET-RELEASE: ubuntu-${SETUP_BOX_VERSION_ID}' (box VERSION_ID=${SETUP_BOX_VERSION_ID}) -- refusing to install a bundle built for another release"
  # issue 1317: install the runtime packages the CI runner recorded the bundle links against (Qt6 /
  # ffmpeg 8 / libOpenGL / ...) BEFORE installing the bundle. A fresh 26.04 box has none of them, so
  # without them the loader fails with the 13-soname `libavcodec.so.62: cannot open shared object`
  # error. Fail-closed on an absent RUNTIME_PACKAGES.txt (same contract as TARGET-RELEASE: a pre-1317
  # bundle whose runtime deps are unknown must be rebuilt, never trusted).
  SRC_RUNTIME_PKGS="${STRIH_LX_BUNDLE_SRC%/}/RUNTIME_PACKAGES.txt"
  [ -f "$SRC_RUNTIME_PKGS" ] || fail "bundle runtime packages: RUNTIME_PACKAGES.txt missing (${SRC_RUNTIME_PKGS}) -- a strih bundle records the apt packages it links against since issue 1317; rebuild + re-stage (refusing to install a bundle whose runtime deps are unknown)"
  RUNTIME_PKGS="$(strih_runtime_packages_from_file "$SRC_RUNTIME_PKGS" | tr '\n' ' ')"
  if [ -n "${RUNTIME_PKGS// /}" ]; then
    echo "  installing bundle runtime packages: ${RUNTIME_PKGS}"
    # shellcheck disable=SC2086
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $RUNTIME_PKGS \
      || fail "runtime package install failed (apt-get install ${RUNTIME_PKGS}) -- fix the box's apt sources / package names and re-run"
  else
    warn "  RUNTIME_PACKAGES.txt is empty -- no runtime packages to install (unexpected for a strih bundle)"
  fi
  # issue 1317 slice: the Qt6 SVG icon-engine + image-format plugins live in the SEPARATE
  # qt6-svg-plugins package -- Ubuntu 26.04 split them out of libqt6svg6 (which carries only the
  # library). OBS 32's default Yami theme is SVG-based, so WITHOUT these plugins half the
  # toolbar/dock/settings icons render BLANK (live-verified on strih-snv, 21.9.). Install
  # it alongside the recorded OBS-runtime deps. Idempotent (apt-get is a no-op if already present);
  # fail-loud so a re-flash reproduces a working operator UI instead of silently blank icons.
  echo "  installing qt6-svg-plugins (OBS 32 SVG theme icon-engine + image-format plugins)"
  DEBIAN_FRONTEND=noninteractive apt-get install -y qt6-svg-plugins \
    || fail "qt6-svg-plugins install failed -- OBS 32's SVG theme icons would render blank; fix the box's apt sources and re-run"
  # A pre-staged bundle dir (deploy-genlock-fleet.sh scp'd it, or an operator did) -- install it.
  # issue 1561: --remove-destination, because obs-rig runs from this directory (a plain copy: "Text file busy")
  cp -a --remove-destination "${STRIH_LX_BUNDLE_SRC%/}/." "$GENLOCK_DIR/" || fail "genlock bundle copy failed"
  GSHA="$(cat "$GENLOCK_DIR/GENLOCK_BUILD_SHA.txt" 2>/dev/null || echo unknown)"
  DSHA="$(cat "$GENLOCK_DIR/DISTROAV_BUILD_SHA.txt" 2>/dev/null || echo unknown)"
  # issue 1302: the stats ABI pair the planner staged into the bundle (read from the STAGE, never from
  # the install dir, which still holds the previous deploy's marker); absent or not a complete two-line
  # marker = unknown = the marker is removed.
  SABI="$(genlock_stats_abi_pair_from_marker 2>/dev/null < "${STRIH_LX_BUNDLE_SRC%/}/GENLOCK_STATS_ABI.txt" || true)"
  genlock_write_markers "$GENLOCK_DIR" "$GSHA" "$DSHA" "" "$SABI" || fail "genlock_write_markers failed"
  echo "  installed genlock bundle to ${GENLOCK_DIR} (obs $(sed -n 's/^tag=//p' "$GENLOCK_DIR/OBS_RELEASE.txt" 2>/dev/null || true), commit ${GSHA}, distroav ${DSHA})"
  # issue 1317: install the bundle into its /usr prefix so the dynamic loader finds it -- the /opt
  # staged copy above is the marker home, but OBS is BUILT for /usr (libs -> /usr/lib/x86_64-linux-gnu,
  # the frontend -> /usr/bin/obs, data -> /usr/share/obs). Without this the loader has libobs.so.30 /
  # distroav.so on no path and the Qt6/ffmpeg runtime is unreachable -- the exact 13-soname load
  # failure. Mirrors the imag on-box program in scripts/deploy-genlock-fleet.sh (issue 1236
  # perms-normalize + ldconfig).
  strih_install_bundle_prefix "$GENLOCK_DIR" /usr/lib/x86_64-linux-gnu /usr/bin /usr/share \
    || fail "strih_install_bundle_prefix: installing the bundle into the /usr prefix failed -- OBS would not load"
  echo "  installed bundle into the /usr prefix (/usr/bin/obs + /usr/lib/x86_64-linux-gnu + ldconfig)"
else
  warn "  STRIH_LX_BUNDLE_SRC unset -- OBS not installed; STRIH_LX_BUNDLE_SRC=pin fetches + installs the pinned ${ART}"
  warn "  (deploy-genlock-fleet.sh --boxes ${BOX_NAME} does this over ssh once the box is reachable)"
fi
# chrome-sandbox setuid-root (issue 1317 F6): the CEF SUID sandbox helper must be owned root:root
# mode 4755 or the browser sources cannot launch (Chromium aborts unless the sandbox is disabled at
# launch, which we reject -- disabling it weakens every browser source's isolation session-wide, so
# the setuid helper is the upstream-sanctioned shape). Runs against the installed bundle ONLY when
# STRIH_BUILD_FLAGS.txt declares BROWSER-ON; a BROWSER-OFF/absent marker is a loud SKIP. setup-strih
# already runs as root, so the chown/chmod take effect.
CS_FLAGS_FILE="${GENLOCK_DIR}/STRIH_BUILD_FLAGS.txt"
CS_USR_LIBDIR="/usr/lib/x86_64-linux-gnu"   # the /usr-prefix strih_install_bundle_prefix installs into
if [ -f "$CS_FLAGS_FILE" ] && strih_lx_browser_bundle_required "$(cat "$CS_FLAGS_FILE")"; then
  CS_PATH="$(find "$GENLOCK_DIR" -type f -name chrome-sandbox 2>/dev/null | head -n1 || true)"
  [ -n "$CS_PATH" ] || fail "BROWSER-ON bundle but chrome-sandbox is absent under ${GENLOCK_DIR} -- the CEF sandbox helper is missing; the browser sources cannot launch"
  # issue 1317 slice: setuid EVERY chrome-sandbox the running OBS could load -- the /opt bundle home
  # AND the /usr-prefix obs-plugins copy the /usr-install OBS actually loads (that copy was 0755 and
  # broke CEF browser sources live, 21.9.). The setuid target roots come from ONE source of truth
  # (strih_lx_chrome_sandbox_setuid_roots) shared with verify-strih.sh's /usr-path assertion.
  mapfile -t CS_ROOTS < <(strih_lx_chrome_sandbox_setuid_roots "$GENLOCK_DIR" "$CS_USR_LIBDIR")
  eval "$(strih_lx_chrome_sandbox_fix_cmd "${CS_ROOTS[@]}")" \
    || fail "chrome-sandbox chown root:root / chmod 4755 failed (roots: ${CS_ROOTS[*]})"
  # Re-verify BOTH the bundle copy AND the /usr-prefix copy the running OBS loads took the setuid.
  CS_USR_PATH="$(strih_lx_chrome_sandbox_usr_path "$CS_USR_LIBDIR")"
  for __csp in "$CS_PATH" "$CS_USR_PATH"; do
    [ -e "$__csp" ] || continue
    __cso="$(stat -c '%U:%G' "$__csp" 2>/dev/null || echo '?')"
    __csm="$(stat -c '%a' "$__csp" 2>/dev/null || echo '?')"
    __csv="$(strih_lx_chrome_sandbox_verdict "$__cso" "$__csm" 1)" \
      || fail "chrome-sandbox setuid fix did not take (${__csv}: owner=${__cso} mode=${__csm}) at ${__csp}; expected root:root 4755"
  done
  echo "  chrome-sandbox setuid-root (root:root 4755) applied at ${CS_ROOTS[*]} -- CEF sandbox launchable"
else
  warn "  chrome-sandbox setuid fix SKIPPED (STRIH_BUILD_FLAGS.txt absent or BROWSER-OFF at ${GENLOCK_DIR}) -- browser sources not built"
fi

# issue 1317 (owner request 22.9.2026): PRUNE the obs-plugins the genlock bundle ships that are
# unusable on strih-snv and log errors at every boot -- decklink*.so (no DeckLink hardware),
# obs-qsv11.so (Intel QSV, the box is NVIDIA -> nvenc), obs-vst.so (unused). KEEP everything else,
# especially distroav.so (NDI) + obs-browser.so/libcef.so. Runs as a step-4 tail AFTER the /opt +
# /usr installs, so it removes the freshly-copied dead plugins from BOTH the staged copy AND the
# /usr-prefix copy the running OBS loads. Idempotent (rm -f); MUST re-run every provisioning because
# the bundle install re-copies the whole tree. The prune LIST + the two obs-plugins DIRS are the ONE
# source of truth (strih_lx_obs_plugin_prune_list / strih_lx_obs_plugin_dirs) shared with verify-strih.
PRUNE_USR_LIBDIR="/usr/lib/x86_64-linux-gnu"
PRUNED_PLUGINS=""
while IFS= read -r _pdir; do
  [ -d "$_pdir" ] || continue
  while IFS= read -r _pat; do
    [ -n "$_pat" ] || continue
    # $_pat may be a glob (decklink*.so) -- leave it UNQUOTED so it expands against the plugin dir.
    for _pf in "$_pdir"/$_pat; do
      [ -e "$_pf" ] || continue
      rm -f "$_pf" && PRUNED_PLUGINS="${PRUNED_PLUGINS} $(basename "$_pf")"
    done
  done < <(strih_lx_obs_plugin_prune_list)
done < <(strih_lx_obs_plugin_dirs "$GENLOCK_DIR" "$PRUNE_USR_LIBDIR")
if [ -n "$PRUNED_PLUGINS" ]; then
  echo "  pruned unused obs-plugins:${PRUNED_PLUGINS}"
else
  echo "  obs-plugin prune: none of $(strih_lx_obs_plugin_prune_list | tr '\n' ' ')present (already clean)"
fi

# ---------------------------------------------------------------------------------------------
step 4b "NDI 6.3.2 runtime (fleet-identical from a cambox) -> DistroAV loads WITH NDI, not UI-only"
# issue 1317: without this DistroAV logs `ERR-404 NDI library not found` / `plugin loaded (UI-only)`
# and the box has NO NDI inputs/outputs. Reuse the shared recipe (scripts/lib/ndi-runtime.sh) so
# strih + imag install the SAME runtime. Runs BEFORE the OBS launch (step 8) -- DistroAV needs libndi
# on the loader path at OBS start. Copies from the box's STRIH_NDI_RUNTIME_PEER fact (a cam box); set
# STRIH_NDI_PEER=<ip> if that box is down, and CAM_PW=<cam ssh pw> (only used when the runtime is not
# already present).
NDI_PEER="${STRIH_NDI_PEER:-$(strih_lx_ndi_runtime_peer)}"
NDI_RUNTIME_DIR_STRIH="${STRIH_NDI_DIR:-/usr/lib/ndi}"
if [ -e "${NDI_RUNTIME_DIR_STRIH}/libndi.so.6" ] || [ -n "${CAM_PW:-}" ]; then
  ( eval "$(ndi_runtime_install_cmds "$NDI_PEER" "${CAM_PW:-}" "${STRIH_NDI_USER:-newlevel}" "$NDI_RUNTIME_DIR_STRIH")" ) \
    || fail "NDI runtime install failed (see above) -- set STRIH_NDI_PEER / CAM_PW and re-run"
  echo "  NDI 6.3.2 runtime installed (${NDI_RUNTIME_DIR_STRIH} + /usr/local/lib/libndi.so.6 symlink + avahi)"
else
  fail "NDI runtime absent and CAM_PW unset -- DistroAV would load UI-only (ERR-404). Re-run with CAM_PW=<cam ssh pw> (peer ${NDI_PEER}; override with STRIH_NDI_PEER=<ip>)."
fi
# issue 1352: avahi-utils provides `avahi-browse` -- the NDI/mDNS discovery CLI the rig gates use to
# enumerate senders. Ubuntu 26.04 does NOT install it with the avahi daemon, so without it those
# gates read blind. Idempotent (apt no-op if present); warn not fail -- OBS runs without it, only the
# discovery tooling is affected.
if DEBIAN_FRONTEND=noninteractive apt-get install -y avahi-utils alsa-utils; then
  echo "  avahi-utils + alsa-utils installed (avahi-browse; aplay/amixer for the hub's HDMI leg, issue 1424)"
else
  warn "  avahi-utils/alsa-utils install failed -- avahi-browse (NDI discovery) and aplay (the hub's HDMI leg) may be absent; fix apt and re-run"
fi
# issue 1317 item H (ffprobe): the on-box recording-verdict E2E ([8/8a], recording-verdict-on-strih-snv.sh)
# spawns `ffprobe`, which Ubuntu 26.04 ships in the `ffmpeg` package -- a TOOL dependency of the E2E
# verdict, NOT a bundle soname (never in RUNTIME_PACKAGES.txt). Same idempotent apt family as
# avahi-utils above; warn not fail (OBS runs without it, only the on-box verdict would be missing it).
if DEBIAN_FRONTEND=noninteractive apt-get install -y ffmpeg; then
  echo "  ffmpeg installed (ffprobe for the on-box recording-verdict E2E)"
else
  warn "  ffmpeg install failed -- ffprobe (on-box E2E verdict) will be absent; fix the box's apt sources and re-run"
fi
# issue 1342: the RECEIVER-side NDI config (scripts/lib/ndi-discovery.sh, the SAME generator
# setup-device.sh writes the camboxes with): networks.ips = the obs-fleet ndi-sender boxes (the
# traveling resolume hostname resolved now, skipped when away), NEVER a cambox -- issue 1389: a finder's
# discovery connection into a cambox aborts camera-box when this OBS exits or restarts, so the camboxes
# are found by mDNS alone. libndi queries those IPs directly IN ADDITION to mDNS; senders never read the
# list, so strih-snv's own STRIH-SNV outputs keep announcing over mDNS -- no gate. OBS and bkshading-service
# (User=${DESKTOP_USER}) read ~/.ndi; intercom-hub (ProtectHome) reads /etc/ndi through the NDI_CONFIG_DIR
# drop-in the hub's own step (13) writes. Written before the units start; every deploy re-runs it.
NDI_IPS="$(ndi_discovery_sender_ips)" \
  || fail "could not generate the managed NDI sender list (camera-set.sh + obs-fleet.sh ndi-sender facet, issue 1342)"
ndi_discovery_write_config "${USER_HOME}/.ndi" "$NDI_IPS" "$DESKTOP_USER" \
  || fail "NDI receiver config write to ${USER_HOME}/.ndi failed (issue 1342)"
ndi_discovery_write_config "$NDI_DISCOVERY_SYSTEM_DIR" "$NDI_IPS" \
  || fail "NDI receiver config write to ${NDI_DISCOVERY_SYSTEM_DIR} failed (issue 1342)"
echo "  NDI receiver config: ${USER_HOME}/.ndi + ${NDI_DISCOVERY_SYSTEM_DIR} (networks.ips=${NDI_IPS}) (issue 1342; the hub's drop-in: step 13)"

# ---------------------------------------------------------------------------------------------
# A lettered sub-step so TOTAL_STEPS stays 17 (test-pinned).
step "4c" "Downstream Keyer OBS plugin $(obs_dsk_version) (pinned upstream .deb, sha256-checked) -> the /usr prefix"
# issue 1361: the operator collection uses exeldro's Downstream Keyer; on strih-snv it was a hand
# extraction of the upstream .deb. This installs the SAME file from the SAME pinned release asset: the
# .deb and the extracted plugin are both sha256-checked (the plugin hash == the live strih-snv file),
# then only the plugin + its locale go into the /usr prefix OBS loads. Extracted, never dpkg-installed:
# the .deb depends on the distro obs-studio package, which the genlock bundle OBS does not provide.
# Idempotent: a plugin that already has the pinned hash downloads nothing. verify-strih item 35 grades it.
( eval "$(obs_dsk_install_cmds "$(obs_dsk_version)" "$(obs_dsk_deb_url)" "$(obs_dsk_deb_sha256)" "$(obs_dsk_so_sha256)" /usr/lib/x86_64-linux-gnu /usr/share)" ) \
  || fail "Downstream Keyer install failed (see above) -- check the pinned .deb URL / sha256 in scripts/lib/obs-downstream-keyer.sh and re-run"
obs_audio_monitor_install /usr/lib/x86_64-linux-gnu /usr/share || fail "issue 1436: the Audio Monitor plugin install failed (above)"

# ---------------------------------------------------------------------------------------------
step 5 "OBS profile facts (${BOX_NAME}: seeded from the Windows 'light' profile)"
# issue 1317: ~/.config/obs-studio owned by the DESKTOP user (under sudo a bare `mkdir` roots it: `Permission denied`).
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "$OBS_CFG" || fail "cannot create ${OBS_CFG} as ${DESKTOP_USER} (above)"
strih_lx_profile_facts | tee "$GENLOCK_DIR/strih-profile-facts.txt" | sed 's/^/  /'
rm -f "$GENLOCK_DIR/strih-lx-profile-facts.txt"   # issue 1414: the pre-rename name of the role file
mkdir -p "$REC_DIR" && chown "$DESKTOP_USER":"$DESKTOP_USER" "$REC_DIR" 2>/dev/null || true

# ---------------------------------------------------------------------------------------------
step 6 "NDI input/output seed manifest + seeding tooling (obs_phase2.py + strih_scenes.py seeder)"
install -d -m 755 /opt/camera-box
# issue 1317: the OPERATOR collection, so the manifest carries the canonical strih input names as EXPLICIT-name
# objects {sender,input,scene} + "mode":"update-only" (heal the certified genlock class onto EXISTING inputs,
# never CreateScene/CreateInput -> no duplicate `NDI CAMn (usb)` receivers); the DATA map: strih_lx_seed_manifest_json.
obs_box_seed_manifest_json > /opt/camera-box/strih-seed.json   # issue 1412: the stream role's manifest on a stream box
strih_jxs_provision "$OBS_CFG" "$DESKTOP_USER" "$USER_HOME" "${HERE}/.." || fail "issue 1387: the JPEG XS inputs / program output could not be provisioned from the box facts (above)"
echo "  wrote /opt/camera-box/strih-seed.json (operator collection: update-only, explicit strih input names NDI camN / NDI 2ME PVW / NDI 2ME PGM (mv) / cg / CG-obs, floor-3 pins)"
# issue 1346: the fixed HDMI output's config ~/.camera-box/drm-output.json (Program / built-in Multiview,
# the box's backend fact) -- the whole step lives in scripts/lib/strih-drm-output.sh.
if WHY="$(obs_box_step_applies 6-hdmi)"; then
  strih_drm_output_provision "$USER_HOME" "$DESKTOP_USER" "$HERE" "$(strih_lx_hdmi_output_backend)"
else echo "  SKIP: ${WHY}"; fi
if [ -n "${GH_TOKEN:-}" ]; then
  printf 'Authorization: token %s\n' "$GH_TOKEN" | curl -fsSL -H @- -H 'Accept: application/vnd.github.raw' \
    "https://api.github.com/repos/${GENLOCK_REPO}/contents/scripts/obs_phase2.py?ref=dev" \
    -o /usr/local/bin/obs_phase2.py 2>/dev/null && chmod 0755 /usr/local/bin/obs_phase2.py \
    && echo "  installed obs_phase2.py (shared seeding primitives)" \
    || warn "  could not fetch obs_phase2.py (GH_TOKEN scope?) -- install it before seeding"
else
  warn "  GH_TOKEN unset -- install obs_phase2.py before seeding the scene collection"
fi
# issue 1317: install the strih_scenes.py seeder (sibling of imag_scenes.py). strih-obs-start.sh
# preflights `import strih_scenes` then runs `strih_scenes.py --bootstrap` on every launch to seed
# the 10 inputs (certified genlock: genlock_fifo/ndi_sync=2/floor 3) + per-input scenes + Studio Mode
# from strih-seed.json. It is in the rsynced tree next to this script (like the launcher pair, step
# 8), so install it locally -- no GH_TOKEN dependency. The 5 STRIH-SNV NDI OUTPUTS are a SEPARATE
# ticket; the seeder never touches outputs.
[ -f "${HERE}/strih_scenes.py" ] && [ -f "${HERE}/drm_output_config.py" ] || fail "scripts/strih_scenes.py or drm_output_config.py not found next to this script (the strih-obs-start.sh --bootstrap seed target)"
install -m 0755 "${HERE}/strih_scenes.py" /usr/local/bin/strih_scenes.py && install -m 0644 "${HERE}/drm_output_config.py" /usr/local/bin/drm_output_config.py && install -m 0644 "${HERE}/obs_rig_seed.py" /usr/local/bin/obs_rig_seed.py   # issue 1424: strih_scenes imports the HDMI-output grammar
install -m 0755 "${HERE}/stream_dev_safe.py" /usr/local/bin/stream_dev_safe.py && install -m 0644 "${HERE}/program_audio_vban.py" /usr/local/bin/program_audio_vban.py || fail "stream_dev_safe.py / program_audio_vban.py (issue 1380 / 1439: strih_scenes imports the latter) not installed"
rm -f /opt/camera-box/strih-lx-seed.json   # issue 1414: the pre-rename seed, now the new seeder is in
echo "  installed strih_scenes.py + drm_output_config.py -> /usr/local/bin (input/scene/Studio-Mode seeder; strih-obs-start.sh runs --bootstrap on launch)"
if WHY="$(obs_box_step_applies 6-devclip)"; then obs_box_stream_dev_clip_provision "$HERE" || fail "issue 1380: the measurement clip for the safe Development scene could not be provisioned (above)"
else echo "  SKIP: ${WHY}"; fi
# issue 1242 (28.9.2026, owner order): the strih bandwidth-roles module is retired -- strih_scenes.py
# no longer imports it; remove a leftover install.
if [ -e /usr/local/bin/strih_bandwidth_roles.py ]; then
  rm -f /usr/local/bin/strih_bandwidth_roles.py
  echo "  removed the retired /usr/local/bin/strih_bandwidth_roles.py (issue 1242)"
fi

# ---------------------------------------------------------------------------------------------
step 7 "OBS pre-seed: WebSocket :4455 no-auth + Studio Mode"
# issue 1317: ensure ~/.config/obs-studio itself is owned by the DESKTOP user (an earlier root-seeded
# run would otherwise leave it root-owned and block the obs user from creating .sentinel).
chown "$DESKTOP_USER":"$DESKTOP_USER" "$OBS_CFG" 2>/dev/null || true
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "$OBS_CFG/plugin_config/obs-websocket" || fail "cannot create the obs-websocket config dir (above)"
cat > "$OBS_CFG/plugin_config/obs-websocket/config.json" <<'WS'
{"server_enabled":true,"server_port":4455,"auth_required":false}
WS
chown -R "$DESKTOP_USER":"$DESKTOP_USER" "$OBS_CFG/plugin_config" 2>/dev/null || true
echo "  obs-websocket :4455 no-auth pre-seeded; Studio Mode is enforced by the scene seeder (step 6)"
# The [BasicWindow] projector + Multiview-click keys are seeded by step 16g (scripts/lib/strih-operator.sh).
USER_INI="${OBS_CFG}/user.ini"

# issue 1352: seed DistroAV's [NDIPlugin] program/preview OUTPUT identity -- the BARE names
# MainOutputName=2ME PGM / PreviewOutputName=2ME PVW + both Enabled=true. DistroAV PREPENDS the box
# hostname -> announced STRIH-SNV (2ME PGM) / (2ME PVW); a name that already carried STRIH-SNV here
# doubles it (the STRIH-SNV (STRIH-SNV (2ME PGM)) bug). Runs with OBS STOPPED (this is enable-only,
# before any launch; OBS rewrites user.ini on exit). Idempotent RawConfigParser upsert via the ONE
# source of truth strih_lx_ndi_output_ini_cmds (scripts/lib/strih-provision.sh).
if command -v python3 >/dev/null 2>&1; then
  if eval "$(strih_lx_ndi_output_ini_cmds "$USER_INI" "$(strih_box_role)")"; then
    chown "$DESKTOP_USER":"$DESKTOP_USER" "$USER_INI" 2>/dev/null || true
    echo "  seeded [NDIPlugin] $(obs_box_ndi_output_kvs | tr '\n' ' ')in ${USER_INI}"
  else
    warn "  could not seed [NDIPlugin] output names in ${USER_INI} (non-fatal; set them in OBS Tools > DistroAV Settings, or re-run)"
  fi
else
  warn "  python3 absent -- cannot seed [NDIPlugin] output names in ${USER_INI} (set them in OBS Tools > DistroAV Settings, or install python3 and re-run)"
fi

# issue 1317 (owner "stále crashuje" 22.9.2026): seed [General] BrowserHWAccel=false into OBS's
# global.ini. The GPU-accelerated CEF path (libcef.so) int3-traps -> exit 133 every ~60 s on this RTX
# 5050 / GNOME-Wayland stack (the whole interkom scene black); BrowserHWAccel=false makes CEF
# software-render via libvk_swiftshader (0 crashes, verified live). This is a global.ini setting (OBS's
# cross-collection settings), NOT user.ini. Runs with OBS STOPPED (enable-only, before any launch; OBS
# rewrites global.ini on exit). Idempotent RawConfigParser upsert via the ONE source of truth
# strih_lx_obs_global_ini_cmds (scripts/lib/strih-provision.sh).
if command -v python3 >/dev/null 2>&1; then
  if eval "$(strih_lx_obs_global_ini_cmds "$OBS_CFG")"; then
    chown "$DESKTOP_USER":"$DESKTOP_USER" "${OBS_CFG}/global.ini" 2>/dev/null || true
    echo "  seeded [General] BrowserHWAccel=false (CEF crash-loop guard) and MaxLogs=40 in ${OBS_CFG}/global.ini"
  else
    warn "  could not seed [General] BrowserHWAccel=false in ${OBS_CFG}/global.ini (non-fatal; set it in OBS Settings > Advanced > Browser Source Hardware Acceleration OFF, or re-run)"
  fi
else
  warn "  python3 absent -- cannot seed [General] BrowserHWAccel=false in ${OBS_CFG}/global.ini (turn OFF Browser Source Hardware Acceleration in OBS, or install python3 and re-run)"
fi

# ---------------------------------------------------------------------------------------------
step 8 "OBS supervision unit (strih-obs.service, Restart=on-failure) -- enable-only"
[ -f "${HERE}/../systemd/strih-obs.service" ] || fail "systemd/strih-obs.service not found next to this script"
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "${USER_HOME}/.config/systemd/user" || fail "cannot create ~/.config/systemd/user (above)"
install -m 0644 "${HERE}/../systemd/strih-obs.service" "${USER_HOME}/.config/systemd/user/strih-obs.service"
chown -R "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/systemd/user" 2>/dev/null || true
# issue 1317: install the launcher pair the unit's ExecStart/ExecStop reference
# (/usr/local/bin/strih-obs-start.sh + strih-obs-stop.sh) BEFORE enabling -- an enabled unit whose
# ExecStart target does not exist flaps 203/EXEC under Restart=on-failure. mode 0755 so systemd can
# exec them. Fail loud if either launcher is missing next to this script.
for _launcher in strih-obs-start.sh strih-obs-stop.sh; do
  [ -f "${HERE}/${_launcher}" ] || fail "launcher scripts/${_launcher} not found next to this script (it is the strih-obs.service ExecStart/ExecStop target)"
done
# issue 1357: both launchers install VERBATIM. The issue-1352 XWayland-PRIME GPU-env substitution is
# gone: OBS runs in the plain Xorg openbox kiosk (baseline step 11) on the PRIME nvidia-PRIMARY X server,
# so it renders on the RTX with no offload env -- exactly like imag.
install -m 0755 "${HERE}/strih-obs-start.sh" /usr/local/bin/strih-obs-start.sh
install -m 0755 "${HERE}/strih-obs-stop.sh"  /usr/local/bin/strih-obs-stop.sh
echo "  installed launcher pair -> /usr/local/bin/strih-obs-start.sh + strih-obs-stop.sh (mode 0755)"
# issue 1361: the box's OBS profile/collection facts reach the launcher through a --user drop-in (the
# launcher reads STRIH_OBS_PROFILE / STRIH_OBS_COLLECTION from its environment and installs verbatim).
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "${USER_HOME}/.config/systemd/user/strih-obs.service.d" || fail "cannot create the strih-obs drop-in dir (above)"
strih_obs_box_facts_dropin_text > "${USER_HOME}/.config/systemd/user/strih-obs.service.d/10-box-facts.conf" \
  || fail "could not write the strih-obs.service box-facts drop-in"
chown -R "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/systemd/user/strih-obs.service.d" 2>/dev/null || true
echo "  strih-obs.service.d/10-box-facts.conf: OBS profile '$(strih_lx_obs_profile)', collection '$(strih_lx_obs_collection)'"
strih_obs_rig_install "$USER_HOME" "$DESKTOP_USER" || fail "obs-rig (the on/off of OBS) not installed (above)"
nstack_setup "${HERE}/.." "$STRIH_FACT_BOX" || fail "issue 1791: nstack could not be installed (above)"
obs_box_nstack_install "$USER_HOME" "$DESKTOP_USER" || fail "issue 1667: nstack for OBS and the sampler not set (above)"
sudo -u "$DESKTOP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$DESKTOP_USER")" systemctl --user enable strih-obs.service 2>/dev/null \
  || warn "  enable strih-obs.service by hand once the user session bus is up"
echo "  strih-obs.service installed + enabled (the kiosk openbox autostart, step 15, starts it at every boot)"

# ---------------------------------------------------------------------------------------------
step "8b" "retired strih-mv-host projector-host helper (issue 1357) -- remove a leftover install"
# issue 1357: the issue-1352 strih-mv-host.py helper re-hosted every OBS projector into a child X
# window to work around an XWayland + NVIDIA-PRIME-offload present stall (~0.5 s per present). The
# plain Xorg openbox kiosk (NVIDIA-primary, baseline step 11) has no XWayland and no PRIME offload,
# so the stall's premise is gone on every box; the vendored child-host projector was removed with it
# (the stock upstream toplevel projector, identical on every OS). The helper is retired: this step
# only REMOVES a leftover install from an earlier provisioning -- stop + disable the --user unit,
# delete the WantedBy link, the unit file and the helper -- and never installs or enables anything.
# Idempotent: a box that never had the helper is a no-op. A lettered sub-step so TOTAL_STEPS is
# unchanged.
MVH_UNIT="${USER_HOME}/.config/systemd/user/strih-mv-host.service"
MVH_WANTS="${USER_HOME}/.config/systemd/user/default.target.wants/strih-mv-host.service"
MVH_HELPER="/usr/local/bin/strih-mv-host.py"
if [ -e "$MVH_UNIT" ] || [ -L "$MVH_WANTS" ] || [ -e "$MVH_HELPER" ]; then
  sudo -u "$DESKTOP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$DESKTOP_USER")" systemctl --user disable --now strih-mv-host.service 2>/dev/null || true
  rm -f "${MVH_WANTS}" "${MVH_UNIT}" "${MVH_HELPER}"
  sudo -u "$DESKTOP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$DESKTOP_USER")" systemctl --user daemon-reload 2>/dev/null || true
  echo "  removed the retired strih-mv-host helper (unit, WantedBy link, /usr/local/bin/strih-mv-host.py)"
else
  echo "  strih-mv-host helper not installed -- nothing to remove"
fi

# ---------------------------------------------------------------------------------------------
step 9 ":8899 bundle-state server (strih-bundle-state-server.service) -- enable, try-restart a running one"
[ -f "${HERE}/../systemd/strih-bundle-state-server.service" ] || fail "systemd/strih-bundle-state-server.service not found next to this script"
install -m 0644 "${HERE}/../systemd/strih-bundle-state-server.service" "${USER_HOME}/.config/systemd/user/strih-bundle-state-server.service"
chown -R "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/systemd/user" 2>/dev/null || true
echo "  strih-bundle-state-server.service installed (serves /bundle-state.json for the dev1 genlock-lock watchdog)"
# issue 1317: install the server tree the unit's ExecStart references BEFORE enabling (the
# setup-imag.sh step-28 pattern) -- bundle-state-server.py + every sibling module it imports
# install together under /opt/camera-box so the server's imports resolve. Issue 1386: the file set
# is the ONE declared list in scripts/lib/bundle-state-files.sh, never a literal typed here.
install -d -m 755 /opt/camera-box
if [ -n "${GH_TOKEN:-}" ]; then
  for _bss in "${BUNDLE_STATE_SERVER_FILES[@]}"; do
    printf 'Authorization: token %s\n' "$GH_TOKEN" | curl -fsSL -H @- -H 'Accept: application/vnd.github.raw' \
      "https://api.github.com/repos/${GENLOCK_REPO}/contents/scripts/${_bss}?ref=dev" \
      -o "/opt/camera-box/${_bss}" 2>/dev/null \
      || fail "issue 1317: could not fetch scripts/${_bss} (GH_TOKEN scope?) -- required for the :8899 bundle-state server"
  done
  chmod 0644 /opt/camera-box/*.py
  # issue 1386: the files come from origin dev, the list from this checkout -- prove the installed
  # tree is complete (the gather facade imports every facet module, bundle_state_windows the
  # server-side modules) before enabling the unit.
  python3 -I -B -c 'import sys; sys.path.insert(0, "/opt/camera-box"); import bundle_state_gather, bundle_state_windows, bundle_state_video, bundle_state_loss, bundle_state_output, bundle_state_snapshot' \
    || fail "issue 1386: /opt/camera-box holds a partial bundle-state server tree -- re-run from a current checkout"
  echo "  installed bundle-state server tree -> /opt/camera-box (${BUNDLE_STATE_SERVER_FILES[*]})"
  sudo -u "$DESKTOP_USER" XDG_RUNTIME_DIR="/run/user/$(id -u "$DESKTOP_USER")" sh -c 'systemctl --user enable strih-bundle-state-server.service && systemctl --user try-restart strih-bundle-state-server.service' 2>/dev/null \
    || warn "  enable (+ issue 1540 try-restart onto the new tree) strih-bundle-state-server.service by hand once the user session bus is up"
else
  warn "  GH_TOKEN unset -- install ${BUNDLE_STATE_SERVER_FILES[*]} (scripts/lib/bundle-state-files.txt) under /opt/camera-box, then enable strih-bundle-state-server.service"
fi

# ---------------------------------------------------------------------------------------------
step 10 "RemoteOS MCP control-channel agent (read-only: remoteos-mcp installs + upgrades it, never this script)"
# issue 1479 (owner 14.12.2026, zbynekdrlik/remoteos-mcp#174): the agent on the OBS boxes is remoteos-mcp's -- its own
# enroll installs, keys and upgrades it with its own updater -- so this step only READS it through the same owned
# verdict verify-strih item 8 grades (active, /health ok + its version, an unauthenticated /mcp refused). A box
# remoteos-mcp has not enrolled yet (a fresh setup) is a loud WARNING, never a failed run. The cams keep the install.
_rm_verdict="$(remoteos_mcp_owned_verdict "$(systemctl is-active remoteos-mcp 2>/dev/null || true)" "$(remoteos_mcp_health_body)" "$(remoteos_mcp_unauth_code)")" || true
case "$_rm_verdict" in
  ok*) echo "  ok remoteos-mcp agent ${_rm_verdict#ok } (remoteos-mcp owns + upgrades it)" ;;
  *) warn "  WARNING: remoteos-mcp agent: ${_rm_verdict#FAIL: } -- the agent is remoteos-mcp's: ask remoteos-mcp to enroll this box (their enroll, zbynekdrlik/remoteos-mcp#174); never install it here" ;;
esac

# ---------------------------------------------------------------------------------------------
step 11 "OBS-box appliance baseline (issue 1357: the SAME lib as imag -- Xorg openbox kiosk, low-latency kernel, de-jitter, max-performance, power envelope)"
# issue 1357 (owner rulings on the ticket): imag's provisioning is the reference starting position and
# strih-snv must be the same OBS-only appliance -- a lightweight openbox kiosk on plain Xorg, NOT a GNOME
# Wayland desktop. Every box-level item is the SHARED scripts/lib/obs-box-baseline.sh (moved verbatim
# out of setup-imag.sh), run here in imag's order with strih-snv's own FACTS as the arguments. This
# supersedes the old strih never-sleep (logind drop-in), the de-jitter-less GNOME session, the step-15
# governor oneshot and the 11c crash-popup sub-step. Kernel, PRIME and session changes take effect at
# the next boot (the supervisor reboots strih-snv once after this run).
STRIH_KERNEL_SERIES="$(obs_box_kernel_series)" \
  || fail "cannot derive the Ubuntu release series from /etc/os-release -- refusing to hold/install kernel packages by a guessed name"
STRIH_NIC="$(strih_lx_rig_nic /sys "$(ip -o -4 addr show 2>/dev/null || true)" "$STATIC_IP")" \
  || fail "cannot resolve the rig NDI NIC for the network tuning -- set STRIH_NIC_IFACE=<iface> and re-run"
# PL1: never below what the firmware already runs (the review read 80 W live on strih-snv) -- read the
# package-0 long_term constraint through the SAME identity-based gather the envelope verify uses.
# shellcheck source=scripts/lib/imag-power-envelope.sh
. "${HERE}/lib/imag-power-envelope.sh"
STRIH_FW_PL1_UW="$(imag_power_zone_select "$(bash -c "$(imag_power_envelope_gather_remote_snippet)" 2>/dev/null || true)" || true)"
# A re-run reads OUR pin back -- or the guard's thermal step-down while the box is hot -- so a stepped-down
# read is never taken as the firmware's, and the PL1 a previous run baked into the unit is a floor too.
if [ "$(imag_power_guard_stepped_from_state "$(cat "$IMAG_POWER_GUARD_STATE_FILE" 2>/dev/null || true)")" = stepped ]; then
  STRIH_FW_PL1_UW=""
fi
STRIH_BAKED_PL1_W="$(strih_lx_baked_pl1_watts "$(systemctl show -p Environment --value imag-power-envelope.service 2>/dev/null || true)")"
STRIH_PL1_W="$(strih_lx_pl1_watts "$STRIH_FW_PL1_UW" "$STRIH_BAKED_PL1_W")"
STRIH_PL1_STEPDOWN_W="$(strih_lx_pl1_stepdown_watts)"
echo "  box facts: series=${STRIH_KERNEL_SERIES} nic=${STRIH_NIC} user=${DESKTOP_USER} pl1=${STRIH_PL1_W}W (firmware ${STRIH_FW_PL1_UW:-unread} uW, baked ${STRIH_BAKED_PL1_W:-none} W) stepdown=${STRIH_PL1_STEPDOWN_W}W"
# the power envelope's on-box tools come from THIS checkout (setup-strih runs from the repo; imag fetches
# the same files over gh api).
strih_fetch_repo_file() {  # strih_fetch_repo_file REPO_RELPATH DEST
  cp -f "${HERE}/../$1" "$2"
}
obs_box_network_tuning "$STRIH_NIC" strih
obs_box_max_performance "$STRIH_NIC" strih
obs_box_never_sleep "$DESKTOP_USER" strih
obs_box_boot_safety_net "$STRIH_KERNEL_SERIES" strih
obs_box_lowlatency_kernel "$STRIH_KERNEL_SERIES"
obs_box_cpu_affinity strih "$(strih_lx_housekeeping_cpus)"   # -> /etc/strih-isolated-cpus.conf = online minus the fact (issue 1425)
obs_box_nvidia_prime strih        # nvidia-driver-595-open + PRIME nvidia-PRIMARY (the RTX 5050)
obs_box_dejitter "$DESKTOP_USER" strih "$OBS_CFG"
obs_box_kiosk "$DESKTOP_USER" strih keep-bluetooth "$(strih_box_desktop)"   # issue 1466: the lightdm session = STRIH_DESKTOP
obs_box_power_envelope "$STRIH_PL1_W" strih_fetch_repo_file "$STRIH_PL1_STEPDOWN_W"
obs_box_touchpad strih
obs_box_maxperf_persistence strih
obs_box_cpu_latency_off   # issue 1614: the retired PM QoS idle bound; rig-awake switches the idle states off
# Self-heal: the retired strih never-sleep logind drop-in -- obs_box_never_sleep's 99-strih-no-sleep.conf
# + 99-production-no-powerkey.conf now own the lid/suspend/power-key policy, one source of truth.
if [ -e /etc/systemd/logind.conf.d/90-strih-lx.conf ]; then
  rm -f /etc/systemd/logind.conf.d/90-strih-lx.conf || fail "could not remove the retired logind drop-in 90-strih-lx.conf"
  echo "  removed the retired logind drop-in 90-strih-lx.conf (superseded by the baseline never-sleep item)"
fi
HK_SLICE_EXCL="$(strih_housekeeping_slice_exclude)" || fail "issue 1425: the rig NIC IRQ CPU (STRIH_HOUSEKEEPING_CPUS) cannot be read"
# rtprio stays OFF (issue 1357): the retired 11c grant pinned the render tick SCHED_FIFO on cores strih-snv
# never reserved and the FIFO + affinity leaked to 28 NDI threads (issue comment 5793075833). The shared
# item removes a leftover grant; the grader's `rtprio` row (verify item 32) FAILs while one exists.
obs_box_rtprio_off ; obs_box_swap || fail "issue 1428: the RAM-sized swapfile could not be provisioned (above)" ; obs_box_background_slice strih "$DESKTOP_USER" "$HK_SLICE_EXCL" ; obs_box_coredump_bound || fail "issue 1441: the coredump bound could not be installed (above)" ; obs_box_updater_gate || fail "issue 1553: the updater gate could not be installed (above)" ; obs_box_memory_guard || fail "issue 1704: the memory guard could not be installed (above)"   # issue 1357 rtprio off; issue 1428 swap; issue 1387 background slice (issue 1425: off the rig NIC IRQ CPU); issue 1441 coredump bound

# ---------------------------------------------------------------------------------------------
# Lettered sub-step (TOTAL_STEPS unchanged -- the issue 1352/1353 precedent): the NIC-IRQ placement
# is the biggest de-jitter win, so it rides alongside the never-sleep/de-jitter masks above.
step "11b" "rig NIC IRQs off the OBS cores (issue 1317 item H: NET_RX softirq must not share an OBS core) + housekeeping on its own CPUs (issue 1425)"
strih_housekeeping_install "$DESKTOP_USER" "$USER_HOME" || fail "issue 1425: housekeeping off the OBS CPUs (above)"   # scripts/lib/strih-housekeeping.sh: the sysctl, the rustdesk + display-watch drop-ins, the launcher's file
strih_egress_pacing_install || fail "issue 1553: the rig NIC sender egress pacing (above)"   # scripts/lib/strih-egress-pacing.sh: an fq per tx queue, the boot unit + NM hook
# The USB 2.5GbE NIC's xhci interrupt lands on ONE core (irqbalance is not installed, so the kernel
# parks it) where ~1.1 Gb/s of NDI NET_RX softirq collides with OBS's ndir:video/libobs threads
# (issue 1354, 22.9.2026: measured on strih-snv -- moving the IRQ to an idle E-core cut the genlock
# "slow output_video" rate from ~35/min to 5-10/min). This installs a boot oneshot that RESOLVES the
# placement FROM FACTS (iface -> xhci -> IRQ -> last cpu_atom E-core) and writes smp_affinity_list --
# never a hard-coded IRQ number, so it survives a different IRQ after a kernel/firmware/USB-port
# change. ENABLE-ONLY: the supervisor applies it live; the unit re-applies it at every boot.
# issue 1412 (G7): only a USB rig NIC has an xhci IRQ to place; issue 1425: with housekeeping CPUs every rig-NIC IRQ + RSS.
if WHY="$(obs_box_step_applies 11b)"; then
  install -d -m 755 /usr/local/bin
  strih_nic_irq_affinity_script_install /usr/local/bin/strih-nic-irq-affinity.sh \
    || fail "could not write /usr/local/bin/strih-nic-irq-affinity.sh (atomic install, issue 1425)"
  [ -f "${HERE}/../systemd/strih-nic-irq-affinity.service" ] || fail "systemd/strih-nic-irq-affinity.service not found next to this script"
  install -m 0644 "${HERE}/../systemd/strih-nic-irq-affinity.service" /etc/systemd/system/strih-nic-irq-affinity.service
  systemctl daemon-reload 2>/dev/null || true
  systemctl enable strih-nic-irq-affinity.service 2>/dev/null \
    || warn "  enable strih-nic-irq-affinity.service by hand (systemctl enable)"
  echo "  strih-nic-irq-affinity.service installed + enabled (applies at next boot / supervisor runs it live)"
else
  echo "  SKIP: ${WHY}"; systemctl disable strih-nic-irq-affinity.service 2>/dev/null || true
fi
step "11d" "NVIDIA GPU at P0 under OBS load (issue 1569)"; obs_box_gpu_perf_install || fail "issue 1569: the GPU full-performance policy (above)"   # scripts/lib/obs-box-gpu-perf.sh: boot unit, powerd mask, driver hold; PowerMizer at every OBS start

# ---------------------------------------------------------------------------------------------
AUDIO_NAME="$(strih_lx_audio_input_name)"
# issue 1487: the pinned intercom release, verified, before step 12's purge decision reads its routing file.
if WHY="$(obs_box_step_applies 13)"; then IH_BUNDLE="$(strih_intercom_release_ensure "${HERE}/..")" || fail "the pinned intercom release (above)"; IH_BEFORE="$(strih_intercom_hub_install_fingerprint)"; fi   # issue 1485: a running hub restarts on a change
step 12 "Program audio: intercom hub -> PipeWire strih-program sink -> OBS (VB-Matrix replacement, issue 1344); stream role: the locked operator PipeWire (issue 1465); a strih box that needs none: PipeWire purged (issue 1440)"
# Root cause (design 20.9., live diagnosis issuecomment-5751113173): the OBS program (${AUDIO_NAME}) is a NETWORK
# stream (fohabl-strih VBAN), NOT the MiniFuse (the operator TALKBACK mic, the hub reads it). The hub writes the
# program to a strih-program null sink; OBS captures its LOOPBACK republish strih-program-source (proven live).
DESKTOP_UID="$(id -u "$DESKTOP_USER" 2>/dev/null || echo 1000)"
if ! WHY="$(obs_box_step_applies 12-strih-audio)"; then   # issue 1465 item 3: scripts/lib/stream-operator-audio.sh
  echo "  ${WHY}"; stream_operator_audio_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1465: the locked operator PipeWire (above)"
elif PW_WHY="$(strih_pipewire_purge_applies)" || { [ "$?" != 2 ] || fail "issue 1440: cannot decide whether PipeWire belongs on this strih box -- ${PW_WHY}"; false; }; then   # issue 1440 (scripts/lib/strih-pipewire-purge.sh)
  echo "  ${PW_WHY}"; STRIH_PW_PURGED=1; strih_pipewire_purge_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1440: PipeWire could not be purged from this strih box (above)"
else
  if arecord -l 2>/dev/null | grep -qi 'MiniFuse'; then echo "  detected the MiniFuse 4 USB interface (arecord -l) -- the operator talkback capture"; else warn "  MiniFuse 4 not detected (arecord -l) -- plug it in before go-live (it is the operator talkback mic)"; fi
  strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "${USER_HOME}/.config/pipewire/pipewire.conf.d" || fail "cannot create ~/.config/pipewire/pipewire.conf.d (above)"
  strih_pipewire_program_sink_conf > "${USER_HOME}/.config/pipewire/pipewire.conf.d/strih-program.conf"
  chown "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/pipewire/pipewire.conf.d/strih-program.conf"
  # (c2, issue 1344) the loopback republishing strih-program's monitor as a pulse-visible Audio/Source.
  strih_pipewire_program_loopback_conf > "${USER_HOME}/.config/pipewire/pipewire.conf.d/strih-program-loopback.conf"
  chown "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/pipewire/pipewire.conf.d/strih-program-loopback.conf"
  # the WirePlumber rule pinning the MiniFuse to its pro-audio profile @48 kHz.
  strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "${USER_HOME}/.config/wireplumber/wireplumber.conf.d" || fail "cannot create ~/.config/wireplumber/wireplumber.conf.d (above)"
  strih_wireplumber_minifuse_rule > "${USER_HOME}/.config/wireplumber/wireplumber.conf.d/51-strih-minifuse.conf"
  chown "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/wireplumber/wireplumber.conf.d/51-strih-minifuse.conf"
  # issue 1345 (owner accepted 25.9.2026): the MiniFuse PLAYBACK period (1024 x 3, headroom 256 -- the
  # buzz fix) and the graph's min-quantum floor 1024 (the robotic-cameraman fix). Compared, rewritten only
  # on a difference, logged; both apply at the next WirePlumber/PipeWire start (the reboot after setup).
  obs_box_write_if_changed_rendered "${USER_HOME}/.config/wireplumber/wireplumber.conf.d/51-minifuse-output-period.conf" 0664 "$DESKTOP_USER:$DESKTOP_USER" "MiniFuse output period" strih_wireplumber_minifuse_output_period_conf || fail "MiniFuse output period: not installed (above)"
  obs_box_write_if_changed_rendered "${USER_HOME}/.config/pipewire/pipewire.conf.d/51-strih-quantum-1024.conf" 0664 "$DESKTOP_USER:$DESKTOP_USER" "graph quantum 1024" strih_pipewire_quantum_conf || fail "graph quantum 1024: not installed (above)"
  echo "  installed strih-program null sink + loopback source (strih-program-source) + WirePlumber MiniFuse rule (operator session)"
fi
# Linger the operator so its user@.service + PipeWire come up at boot before any login: a headless start
# finds no /run/user/<uid>/pipewire-0 otherwise (the hub's pw-cat backoff self-heals; linger removes the gap).
loginctl enable-linger "$DESKTOP_USER" 2>/dev/null || warn "  could not enable-linger $DESKTOP_USER (the operator PipeWire session must be up before the hub's audio starts)"
systemctl daemon-reload 2>/dev/null || true
if strih_program_dante_declared; then echo "  the OBS program-audio input = the dante_input source of the Dante device $(strih_dante_input_device) (issue 1485/1495), seeded by scripts/strih_scenes.py --bootstrap"; elif strih_program_vban_declared; then echo "  the OBS program-audio input = the obs-vban source on the console's VBAN (the box facts, issue 1439), seeded by scripts/strih_scenes.py --bootstrap"; else echo "  the OBS '${AUDIO_NAME}' input (pulse_input_capture on strih-program-source) is seeded by scripts/strih_scenes.py --bootstrap"; fi
[ -n "${STRIH_PW_PURGED:-}" ] || echo "  NOTE: restart OBS after the operator PipeWire/WirePlumber comes up (or re-login) -- OBS enumerates audio devices only at startup, so it must start AFTER strih-program-source exists"

# ---------------------------------------------------------------------------------------------
step 13 "Intercom hub unit + matrix (issue 1345; issue 1418: started on the strih role when stopped; issue 1485: restarted when its install changed)"
# The strih intercom hub IS the interkom (the N-1 mix for the VBAN camboxes + the phones) since 20.9.2026:
# unit + routing TOML + drop-ins, enabled; STARTED (stopped) or RESTARTED (its install changed) on the strih role after step 14
# (issue 1487: v1.9.43 has no Janus leg; the old order only waited for the Janus room credential).
obs_box_dmdns_install "${HERE}/.." "$(strih_box_loaded_name)" || fail "issue 1670: the box's shared Dante name service dmdns (above)"   # before the hub: a device asks for it once, at its start
if WHY="$(obs_box_step_applies 13)"; then   # issue 1439: the stream role runs no hub (lib: strih_intercom_hub_remove)
  # issue 1487: binary, unit and routing file come from the ONE bundle of the pinned intercom release.
  strih_intercom_hub_binary_install /usr/local/bin/intercom-hub "$IH_BUNDLE" "${HERE}/.." || fail "intercom-hub install from ${IH_BUNDLE} failed (above)"
  install -Dm644 "${IH_BUNDLE}/intercom-hub.service" /etc/systemd/system/intercom-hub.service
  # its drop-ins: NDI_CONFIG_DIR = /etc/ndi (step 4b, issue 1342) + run AS THE OPERATOR (step 12's PipeWire)
  mkdir -p "$(dirname "$NDI_DISCOVERY_INTERCOM_DROPIN")" /etc/systemd/system/intercom-hub.service.d
  install -d -m 755 /etc/intercom-hub   # every run: the hub (User=operator) reads its TOML there (24.9.2026 outage)
  ndi_discovery_dropin_content > "$NDI_DISCOVERY_INTERCOM_DROPIN"
  obs_box_dleg_hub_dropin_install /etc/systemd/system/intercom-hub.service.d || fail "issue 1640: the hub's dleg.slice drop-in could not be written"
  obs_box_dleg_weight_install "$(strih_box_role)" || fail "issue 1710: the CPU weight of dleg.slice could not be written"
  strih_intercom_audio_dropin "$DESKTOP_USER" "$DESKTOP_UID" "$(strih_pipewire_purge_dropin_mode)" > /etc/systemd/system/intercom-hub.service.d/10-local-audio.conf   # issue 1440: no pipewire group on a purged box
  [ -f "${IH_BUNDLE}/$(strih_lx_intercom_config)" ] || fail "no routing file $(strih_lx_intercom_config) (fact STRIH_INTERCOM_CONFIG) in the release ${IH_BUNDLE}"
  strih_intercom_hub_config_install "${IH_BUNDLE}/$(strih_lx_intercom_config)" /etc/intercom-hub/intercom.toml /usr/local/bin/intercom-hub || fail "intercom routing file install failed (above)"
  strih_intercom_hub_site_install "$(strih_companion_satellite_host)" || fail "issue 1579: the hub site.toml (dcontroller may write the config) failed (above)"
  systemctl daemon-reload
  systemctl enable intercom-hub 2>/dev/null || warn "  could not enable intercom-hub.service"
  echo "  intercom-hub.service installed + enabled; /etc/intercom-hub/intercom.toml + its NDI_CONFIG_DIR and local-audio (User=${DESKTOP_USER}) drop-ins in place"
else
  echo "  SKIP: ${WHY}"
  strih_intercom_hub_remove || fail "issue 1439: the intercom hub left on this box could not be moved aside (above)"
fi
strih_vban_leg_install || { strih_vban_leg_after_change "$DESKTOP_USER" || true; fail "issue 1439: the VBAN-only leg (a second NIC or a VLAN on the rig NIC, ROZHODNUTE 6360417876) failed (above)"; }
strih_vban_leg_after_change "$DESKTOP_USER" || fail "issue 1495: the running intercom hub did not come back from its restart after the leg changed (above) -- journalctl -u intercom-hub"
strih_dante_input_install "$DESKTOP_USER" "$USER_HOME" || fail "issue 1485: the program Dante device's ~/.camera-box/dante-input.toml (above; the site file $(strih_dante_input_site_file) must exist)"

# ---------------------------------------------------------------------------------------------
step 14 "Janus removed (issue 1487: intercom v1.9.43 dropped the hub's Janus leg; every role)"
# The phones join the hub's own WebRTC leg at both venues. Take off what the old step 14 put on the box:
# the janus unit + package, its jcfgs, the room secret and the hub's 20-no-janus-credential.conf drop-in
# (scripts/lib/strih-janus-remove.sh). A box without them prints one "nothing to do" line.
strih_janus_remove || fail "issue 1487: removing Janus failed (above)"

# issue 1418: start a stopped hub on the strih role. `systemctl start` returns before the unit's exec-time
# credential load (the TURN key, issue 1453), so the crash-loop probe
# (verify item 16's) confirms it. A running hub is restarted only when its install changed (issue 1485).
if WHY="$(obs_box_step_applies 13-hub-live)"; then
  if ! systemctl is-active --quiet intercom-hub; then
    systemctl start intercom-hub || fail "intercom-hub.service would not start -- journalctl -u intercom-hub (issue 1418: the interkom runs on it)"
    if IH_LOOP="$(strih_intercom_hub_crash_loop)"; then fail "intercom-hub.service ${IH_LOOP} after the start -- journalctl -u intercom-hub"; fi
    echo "  intercom-hub.service started (it was not running)"; strih_intercom_hub_record_loaded   # issue 1485
  fi
else
  echo "  intercom-hub.service not started here: ${WHY}"
fi

# ---------------------------------------------------------------------------------------------
step 15 "Kiosk openbox autostart + root menu (issue 1357: OBS + Companion Satellite start in the Xorg openbox session)"
# issue 1357: the lightdm autologin -> openbox kiosk (baseline step 11) runs ~/.config/openbox/autostart
# at every boot -- the imag step-16 pattern. openbox never reaches graphical-session.target, so the
# --user units' WantedBy alone would never fire: the autostart STARTS strih-obs.service + the bundle-
# state server itself, and the issue-1399 session apps, companion-satellite.service among them (openbox
# does not run XDG ~/.config/autostart, which is why the GNOME-era .desktop entries are removed below --
# an XDG autostart that DID fire via systemd --user would double-launch). It carries the shared kiosk preamble (never-blank + OBS crash-
# sentinel clear) the baseline verify grades. The root menu is the SAME printer imag uses.
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "${USER_HOME}/.config/openbox" || fail "cannot create ~/.config/openbox (above)"
strih_openbox_autostart_text > "${USER_HOME}/.config/openbox/autostart" \
  || fail "could not write ${USER_HOME}/.config/openbox/autostart"
chmod +x "${USER_HOME}/.config/openbox/autostart"
chown "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/openbox/autostart"
obs_box_openbox_menu_xml "$(strih_lx_hostname)" "systemctl --user start strih-obs.service" "/usr/local/bin/strih-obs-stop.sh" \
  > "${USER_HOME}/.config/openbox/menu.xml" \
  || fail "could not write ${USER_HOME}/.config/openbox/menu.xml"
chown "$DESKTOP_USER":"$DESKTOP_USER" "${USER_HOME}/.config/openbox/menu.xml"
rm -f "${USER_HOME}/.config/autostart/companion-satellite.desktop" "${USER_HOME}/.config/autostart/obs.desktop"
rmdir "${USER_HOME}/.config/autostart" 2>/dev/null || true
echo "  ~/.config/openbox/autostart (display layout + kiosk preamble + strih-obs/bundle-state/session-app starts, Companion Satellite included) + menu.xml written for ${DESKTOP_USER}; GNOME-era XDG autostarts removed"
# issue 1466: the ONE session start /usr/local/bin/obs-box-session-start on every box; an xfce box (STRIH_DESKTOP) runs it from XDG autostart.
obs_box_session_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1466: the operator session could not be provisioned (above)"

# ---------------------------------------------------------------------------------------------
step 16 "Bitfocus Companion Satellite (Stream Deck surface agent) -- desktop build, run by companion-satellite.service"
if WHY="$(obs_box_step_applies 16)"; then   # issue 1412: scripts/lib/obs-box-role.sh
# issue 1317: the owner caught this missing live -- the notebook's locally-attached Stream Deck was
# dead because Companion Satellite was never installed. Install the SATELLITE (NOT full Companion --
# the venue runs the Companion CONTROLLER (STRIH_COMPANION_HOST), this box only exposes its local surface to
# it) the DESKTOP way: a PINNED (never "latest") x64 tar.gz from the Bitfocus CDN, sha256-verified,
# via its own idempotent `install.sh --system --force` (-> /opt + the desktop uaccess udev rule).
# Then SEED the controller into the operator's app config.json (electron-store remoteIp/remotePort,
# confirmed from the v3.4.0 source) + write the operator-login AUTOSTART entry (owner rule: a needed
# feature is always-ON, never a forgettable manual launch) -- never a mid-provision start.
CS_HOST="$(strih_companion_satellite_host)"
CS_PORT="$(strih_companion_satellite_port)"
CS_VER="$(strih_companion_satellite_version)"
CS_APPCFG_DIR="${USER_HOME}/.config/Companion Satellite"
# Run the emitted install in a SUBSHELL (the step-4b NDI-runtime pattern): the emitter `exit 1`s on a
# fetch/sha/install failure, so a bare `eval "$(...)" || fail` would terminate setup-strih.sh directly
# and never reach `fail` (the repin hint). The subshell contains the exit, returns non-zero, and
# `|| fail` fires with the actionable message.
( eval "$(strih_companion_satellite_install)" ) \
  || fail "Companion Satellite install failed (v${CS_VER}) -- confirm the pinned tarball/sha256 (COMPANION_SATELLITE_TARBALL_URL / COMPANION_SATELLITE_SHA256) and re-run"
# Durable /etc record of the intended controller (the (companion) gate's human-readable paper trail).
install -d -m 755 /etc/companion-satellite
strih_companion_satellite_config_text "$CS_HOST" > /etc/companion-satellite/host.conf \
  || fail "could not write /etc/companion-satellite/host.conf"
# Pre-seed the operator's app config (electron-store; before first launch ensureFieldsPopulated fills
# the rest -- this is the FUNCTIONAL controller pin the (companion) gate reads). MERGE-in-place rather
# than clobber: overlay ONLY the controller keys onto any existing config.json (this provisioning run
# ENFORCES the intended controller, but must NOT drop the device id / app state the running Satellite
# writes into the same file, nor another key an operator added). A missing/corrupt file starts from {}.
strih_user_home_dir "$USER_HOME" "$DESKTOP_USER" "$CS_APPCFG_DIR" || fail "cannot create ${CS_APPCFG_DIR} (above)"
strih_companion_satellite_appconfig_json "$CS_HOST" "$CS_PORT" | python3 -c '
import json, sys
overlay = json.load(sys.stdin)
path = sys.argv[1]
try:
    with open(path) as f:
        cur = json.load(f)
    if not isinstance(cur, dict):
        cur = {}
except Exception:
    cur = {}
cur.update(overlay)
with open(path, "w") as f:
    json.dump(cur, f, indent=2)
    f.write("\n")
' "${CS_APPCFG_DIR}/config.json" \
  || fail "could not seed ${CS_APPCFG_DIR}/config.json"
chown "$DESKTOP_USER":"$DESKTOP_USER" "${CS_APPCFG_DIR}/config.json"
# issue 1317 (live 20.9.2026): the electron-store file seed alone left a RUNNING Satellite's effective
# controller host at 127.0.0.1 -- POST the controller to its local REST (:9999/api/config) so a
# running instance adopts it live (connected:true afterwards). Best-effort: a no-op when the Satellite
# is not up (a fresh box that seeds but never starts it), so it never aborts the provisioning run.
eval "$(strih_companion_satellite_rest_apply_cmd "$CS_HOST" "$CS_PORT")" || true
# issue 1399: it runs as the --user unit companion-satellite.service (step 16d), which the kiosk openbox
# autostart (step 15) starts -- never started mid-provision, and no XDG ~/.config/autostart entry.
echo "  Companion Satellite v${CS_VER} installed to /opt (run by companion-satellite.service for ${DESKTOP_USER}, NOT started now); controller ${CS_HOST}:${CS_PORT} seeded (config.json + host.conf)"

else echo "  SKIP: ${WHY}"; fi

# ---------------------------------------------------------------------------------------------
step "16b" "RustDesk remote desktop (owner request 22.9.2026) -- pinned .deb, the permanent password REQUIRED"
# issue 1317: RustDesk from the PINNED .deb (sha256-verified, fail-loud on mismatch), enabled --now. Issue 1462:
# remote access is required on every box -- a box with RustDesk active and its permanent password set is left
# as it is; a 0600 file at RD_PW_FILE (a provisioning input, never in git) installs + applies it; otherwise the
# package is installed and setup FAILS naming the dev1 command that applies the password from the credential
# channel (never a WARN that lets a box be handed over without remote access). Subshells: the emitters exit 1.
RD_VER="$(strih_rustdesk_version)"; RD_URL="$(strih_rustdesk_deb_url)"; RD_SHA="$(strih_rustdesk_deb_sha256)"
RD_PW_FILE="${STRIH_LX_RUSTDESK_PW_FILE:-/etc/rustdesk/permanent-password.secret}"
RD_STATE="$(strih_rustdesk_state)"
if [ "$RD_STATE" = stopped ]; then  # issue 1544: "Stop service" in the RustDesk window
  ( eval "$(strih_rustdesk_clear_stop_cmds /root/.config/rustdesk/RustDesk2.toml "${USER_HOME}/.config/rustdesk/RustDesk2.toml")" ) \
    || fail "RustDesk: clearing stop-service = 'Y' failed"; RD_STATE="$(strih_rustdesk_state)"; fi
if [ "$RD_STATE" = ready ]; then
  echo "  RustDesk active with its permanent password set; connect ID: $(timeout 10 rustdesk --get-id 2>/dev/null | head -1 || true)"
elif [ -s "$RD_PW_FILE" ]; then
  ( eval "$(strih_rustdesk_install_cmds "$RD_VER" "$RD_URL" "$RD_SHA" "$RD_PW_FILE")" ) \
    || fail "RustDesk install failed (v${RD_VER}) -- confirm the pinned .deb URL/sha256 and the 0600 password file ${RD_PW_FILE}, then re-run"
  echo "  RustDesk v${RD_VER} installed + the permanent password applied from ${RD_PW_FILE} (was: ${RD_STATE})"
else
  if [ "$RD_STATE" != nopw ]; then
    ( eval "$(strih_rustdesk_package_cmds "$RD_VER" "$RD_URL" "$RD_SHA")" ) \
      || fail "RustDesk install failed (v${RD_VER}) -- confirm the pinned .deb URL/sha256, then re-run"
  fi
  fail "issue 1462: RustDesk v${RD_VER} has no permanent password -- $(strih_rustdesk_apply_hint "$(hostname -s)"), then re-run"
fi

# ---------------------------------------------------------------------------------------------
step "16c" "bkshading shading-control service (issue 1353) -- the pinned shading release -> /opt/bkshading, seed config + unit, enable-only"
if WHY="$(obs_box_step_applies 16c)"; then   # issue 1412: scripts/lib/obs-box-role.sh
# issue 1353: the shading panel BACKEND is a systemd unit here. Issue 1487: binary + web/ come from the
# pinned shading release (scripts/shading-release.pin), the strih deploy stages it in its tree, a run
# from a checkout fetches it; no fallback. Enable-only, but a RUNNING service on another binary restarts
# after the unit is written, so a deploy never leaves the panel on the old version.
BKSH_OLD="$(sha256sum /opt/bkshading/bkshading 2>/dev/null || true)"
BKSH_PIN="$(shading_pin_file_for_box "${HERE}/.." "$STRIH_FACT_BOX")" && BKSH_DIR="$(SHADING_RELEASE_PIN_FILE="$BKSH_PIN" shading_release_service "${HERE}/..")" || fail "the pinned shading release (above)"
if ! strih_bkshading_service_keep /opt/bkshading/bkshading "$(shading_pin_version_for_box "${HERE}/.." "$STRIH_FACT_BOX")"; then
  strih_bkshading_service_install "$BKSH_DIR" /opt/bkshading/bkshading || fail "bkshading service install from ${BKSH_DIR} failed (above)"
  echo "  installed bkshading service $(SHADING_RELEASE_PIN_FILE="$BKSH_PIN" shading_pin_tag "${HERE}/..") -> /opt/bkshading/bkshading (web/ beside it)"
fi
# Seed the operator config ONLY IF absent (the projector.json / bkshading.example.toml precedent).
install -d -m 0755 /etc/bkshading
if [ ! -f /etc/bkshading/bkshading.toml ]; then
  strih_bkshading_config_text > /etc/bkshading/bkshading.toml \
    || fail "could not seed /etc/bkshading/bkshading.toml"
  echo "  seeded /etc/bkshading/bkshading.toml (the box's STRIH_CAMERAS + its STRIH_BKSHADING_RELAYS; edit for the live camera set)"
else
  echo "  /etc/bkshading/bkshading.toml already present -- leaving the operator's config"; strih_bkshading_tally_ensure /etc/bkshading/bkshading.toml || fail "bkshading [tally] key (above)"
  strih_bkshading_autofocus_ensure /etc/bkshading/bkshading.toml || fail "bkshading autofocus lines (above)"
fi
# Install the SYSTEM unit from the printer (source of truth) + ENABLE (NEVER start -- the supervisor
# deploys the running service).
strih_bkshading_unit_text > /etc/systemd/system/bkshading-service.service \
  || fail "could not write /etc/systemd/system/bkshading-service.service"
systemctl daemon-reload
systemctl enable bkshading-service.service 2>/dev/null || warn "  could not enable bkshading-service.service"
if [ "$BKSH_OLD" != "$(sha256sum /opt/bkshading/bkshading)" ]; then
  systemctl try-restart bkshading-service.service || fail "bkshading-service did not restart on the pinned release"
fi
echo "  bkshading-service.service installed + enabled (a stopped one stays stopped)"

else echo "  SKIP: ${WHY}"; fi

# ---------------------------------------------------------------------------------------------
step "16d" "Session apps (issue 1399): browser-source keeper, shading panel window, Companion Satellite + its watch, the dantesync tray (issue 1429) -- --user units, enable-only"
# issue 1399 (owner 4.10.2026): the OBS browser sources reload themselves once their page server answers
# (strih-browser-keeper.service), the shading panel runs as an app window titled "Shading"
# (bkshading-panel-app.service) and, issue 1590, the dcontroller window (dcontroller-panel-app.service), Companion Satellite (step 16)
# runs as companion-satellite.service with a 30 s liveness watch (strih-satellite-watch.timer). All are
# started by the kiosk openbox autostart (step 15), never here.
# The whole step lives in scripts/lib/strih-session-apps.sh (sourced by strih-provision.sh).
strih_session_apps_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" \
  || fail "issue 1399: the session apps (keeper, panel window, Companion Satellite + its watch) could not be provisioned (above)"

# ---------------------------------------------------------------------------------------------
step "16e" "Stream program-audio sampler (issue 1404): numpy, the sampler files + decoder shim, the E-core --user unit -- enable-only"
if WHY="$(obs_box_step_applies 16e)"; then   # issue 1412 (G11): a box fact, never the box name
  strih_program_audio_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" \
    || fail "issue 1404: the program-audio sampler (numpy, its files, the decoder shim, its unit) could not be provisioned (above)"
else echo "  SKIP: ${WHY}"; strih_program_audio_retire "$USER_HOME" "$DESKTOP_USER" || fail "issue 1637: the old program-audio sampler could not be removed"; fi

# ---------------------------------------------------------------------------------------------
step "16f" "Camera tally (issue 1417): strih-tally relay + OBS client, atemrpi.local -- system units"
if WHY="$(obs_box_step_applies 16f)"; then strih_tally_install "${HERE}/.." "$DESKTOP_USER" || fail "issue 1417: strih-tally could not be provisioned (above)"
else echo "  SKIP: ${WHY}"; fi

# ---------------------------------------------------------------------------------------------
step "16g" "Operator surface (issue 1418): Multiview click + projector keys in user.ini, the second NIC off the rig subnet; issue 1470/1436: the A/V-sync dock + the LUFS meter in the saved OBS layout (stream role)"
strih_operator_install "${OBS_CFG}/user.ini" "$DESKTOP_USER" "${OBS_CFG}/basic/scenes/$(strih_lx_obs_collection).json" || fail "issue 1418: the operator surface could not be provisioned (above)"; obs_box_avsync_dock_seed "${OBS_CFG}/user.ini" "$DESKTOP_USER"; obs_box_loudness_dock_seed "${OBS_CFG}/user.ini" "$DESKTOP_USER"

step "16h" "Kiosk panel (issue 1420): tint2 taskbar + tray + clock -- --user unit, enable-only"
if WHY="$(obs_box_step_applies 16h-panel)"; then obs_box_panel_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1420: the kiosk panel could not be provisioned (above)"
else echo "  SKIP: ${WHY}"; fi

# ---------------------------------------------------------------------------------------------
step "16i" "HTTPS front end (issue 1399): nginx + the intercom/shading sites, certs issued + renewed ON this box (never dev1); issue 1453: the outbound interkom tunnel + TURN"
if WHY="$(obs_box_step_applies 16i)"; then strih_https_install || fail "issue 1399: the HTTPS front end could not be provisioned (above)"; strih_interkom_public_install || fail "issue 1453: the intercom tunnel / TURN could not be provisioned (above)"
else echo "  SKIP: ${WHY}"; fi
# issue 1485: a RUNNING hub whose binary / unit / drop-in / routing files changed (step 13, 16i's TURN drop-in,
# or a failed earlier run: the record of what it was started on) is try-restarted; an unchanged one never.
if obs_box_step_applies 13-hub-live >/dev/null; then strih_intercom_hub_restart_if_changed "${IH_BEFORE:-}" || fail "intercom-hub.service did not come back from its restart on the new install (above) -- journalctl -u intercom-hub"; fi

step "16j" "Restreamer control-room host (restreamer issue 388): Google Chrome from its signed repo + xvfb -- stream role"
if WHY="$(obs_box_step_applies 16j-restreamer)"; then obs_box_stream_restreamer_host_provision || fail "the restreamer host packages could not be provisioned (above)"; else echo "  SKIP: ${WHY}"; fi

step "16k" "Cambox log sink (issue 1394): journal-remote + the netconsole rsyslog instance, idle priority, enabled + running"
if WHY="$(obs_box_step_applies 16k)"; then strih_cambox_log_sink_install || fail "issue 1394: the cambox log sink could not be provisioned (above)"; else echo "  SKIP: ${WHY}"; fi
step "16l" "Rig-lease host (issue 1474): the dev1 line in /etc/hosts kept from dev1.local by a root timer -- stream role, snv"
obs_box_lease_host_install || fail "issue 1474: the dev1 lease host line could not be provisioned (above)"

step "16n" "Machine service (issue 1602): mediabox-status on :8893, machine.json + services.json from the box facts -- restarted only on a change"
mediabox_status_setup "${HERE}/.." "$STRIH_FACT_BOX" live || fail "issue 1602: mediabox-status could not be provisioned (above)"
step "16o" "vswitcher (issue 1656): the pinned release, its user units and its .env from the box facts; its page runs, which program cuts is not changed"
strih_vswitcher_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1656: vswitcher could not be installed (above)"
strih_intercom_vswitcher_install "${HERE}/.." || fail "issue 1658: the intercom hub for vswitcher could not be installed (above)"
strih_bkshading_picture_install "${HERE}/.." "$DESKTOP_USER" || fail "issue 1660: shading's picture program could not be installed (above)"
step "16p" "streamer (issue 1744): the pinned release beside OBS, switched off -- stream role"
stream_streamer_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER" || fail "issue 1744: streamer could not be installed (above)"
step "16q" "Installing the pinned versions by itself (issue 1791): mediabox-install and its timer, on the computers of mediabox-install-boxes.txt"
mediabox_install_setup "${HERE}/.." "$STRIH_FACT_BOX" || fail "issue 1791: mediabox-install could not be set up (above)"

step 17 "Final verification (verify-strih.sh acceptance gate)"
if [ -x "${HERE}/verify-strih.sh" ]; then
  if strih_lx_reboot_pending "$(cat /proc/cmdline 2>/dev/null || true)"; then
    # issue 1357: the baseline's kernel / PRIME / Xorg-kiosk changes only run after the next boot, so
    # the gate's baseline items are EXPECTED to report them pending on this run -- report, never fail
    # provisioning here; the post-reboot verify-strih.sh run is the acceptance gate.
    warn "  the shared OBS-box baseline takes effect at the NEXT boot -- reboot ${BOX_NAME}, then run verify-strih.sh --box ${STRIH_FACT_BOX} (the run below only reports what is still pending)"
    "${HERE}/verify-strih.sh" --box "$STRIH_FACT_BOX" || warn "  verify-strih.sh reports pending items -- expected before the reboot"
  else
    "${HERE}/verify-strih.sh" --box "$STRIH_FACT_BOX" || fail "verify-strih.sh acceptance gate did not pass"
  fi
else
  warn "  verify-strih.sh not found/executable next to this script -- run it manually"
fi

echo -e "${GREEN}=== ${BOX_NAME} setup complete ===${NC}"
