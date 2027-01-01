#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; each caller sets its own strict mode, like its siblings)
#
# scripts/lib/strih-obs-rig.sh -- issue 1561 / dcontroller#260: the on/off of the OBS on a Linux OBS box.
# obs-rig ships in the pinned obs release (/opt/obs-genlock/bin/obs-rig, v0.4.85+). It runs as the operator's user
# unit obs-rig.service on the loopback; the :8899 server is its one public address (scripts/bundle_state_switch.py).
# Callers: setup-strih.sh step 8 (strih_obs_rig_install), verify-strih.sh item 49 (strih_obs_rig_verify_row).

STRIH_OBS_RIG_URL=http://127.0.0.1:8897/api/status
_STRIH_OBS_RIG_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# strih_obs_rig_dropin_text -> the strih-obs.service drop-in: every start (login, restart, by hand) asks obs-rig
# first. Only its "off" (exit 1) holds OBS back. A missing, broken or killed obs-rig lets OBS start: a show never
# goes dark over the switch.
strih_obs_rig_dropin_text() {
  cat <<'DROPIN'
[Service]
ExecCondition=/bin/sh -c 'r=0; [ ! -x /opt/obs-genlock/bin/obs-rig ] || /opt/obs-genlock/bin/obs-rig allowed --state-file %S/obs-rig/state.json || r=$$?; [ "$$r" -ne 1 ]'
DROPIN
}

# strih_obs_rig_install USER_HOME USER -> the unit + drop-in, enabled, restarted onto the installed release. rc 1 +
# a reason when a file cannot be written. Never starts or stops OBS on an "on" box.
strih_obs_rig_install() {
  local units="${1:?user home}/.config/systemd/user" user="${2:?user}" uid
  strih_user_home_dir "$1" "$user" "${units}/strih-obs.service.d" || return 1
  install -m 0644 "${_STRIH_OBS_RIG_REPO}/systemd/obs-rig.service" "${units}/obs-rig.service" \
    && strih_obs_rig_dropin_text > "${units}/strih-obs.service.d/20-obs-rig.conf" \
    || { echo "strih_obs_rig_install: cannot write the obs-rig unit / drop-in under ${units}" >&2; return 1; }
  chown "$user":"$user" "${units}/obs-rig.service" "${units}/strih-obs.service.d/20-obs-rig.conf" 2>/dev/null || true
  uid="$(id -u "$user")" || return 1
  sudo -u "$user" XDG_RUNTIME_DIR="/run/user/${uid}" systemctl --user daemon-reload \
    && sudo -u "$user" XDG_RUNTIME_DIR="/run/user/${uid}" systemctl --user enable obs-rig.service \
    && sudo -u "$user" XDG_RUNTIME_DIR="/run/user/${uid}" systemctl --user restart obs-rig.service \
    || warn "  enable + start obs-rig.service by hand once the user session bus is up"
  echo "  obs-rig.service installed (the on/off of OBS; its public address is :8899/api/status)"
}

# strih_obs_rig_grade DOC TAG -> one verify row from obs-rig's status DOC against the pinned release TAG. Always rc 0.
strih_obs_rig_grade() {
  local got state ver
  got="$(printf '%s' "${1-}" | python3 -c 'import json,sys
d = json.load(sys.stdin)
print(d["state"], d["version"])' 2>/dev/null)" || got=""
  read -r state ver <<< "$got" || true
  if [ -z "$state" ] || [ -z "$ver" ]; then
    bad "(obs-rig) the switch of OBS does not answer on ${STRIH_OBS_RIG_URL} -- systemctl --user status obs-rig.service"
  elif [ "v${ver}" != "${2-}" ]; then
    bad "(obs-rig) runs v${ver}, the pinned obs release is ${2-} -- re-run setup-strih.sh step 8"
  elif [ "$state" != on ] && [ "${CUTTER:-obs}" != obs ]; then
    ok "(obs-rig) v${ver} answers, OBS is switched off because ${CUTTER} makes the picture"
  elif [ "$state" != on ]; then
    bad "(obs-rig) OBS is switched OFF (PUT /api/state on :8899, dcontroller): it will not start until it is switched on"
  else
    ok "(obs-rig) v${ver} answers, OBS is switched on"
  fi
  return 0
}

# strih_obs_rig_verify_row USER_HOME -> the unit + drop-in as this tree writes them, then the live answer.
strih_obs_rig_verify_row() {
  local units="${1-}/.config/systemd/user"
  if cmp -s "${_STRIH_OBS_RIG_REPO}/systemd/obs-rig.service" "${units}/obs-rig.service" \
      && [ "$(cat "${units}/strih-obs.service.d/20-obs-rig.conf" 2>/dev/null)" = "$(strih_obs_rig_dropin_text)" ]; then
    ok "(obs-rig) unit + strih-obs drop-in installed"
  else
    bad "(obs-rig) the obs-rig unit or the strih-obs drop-in 20-obs-rig.conf is missing or differs -- re-run setup-strih.sh step 8"
  fi
  strih_obs_rig_grade "$(curl -fsS --max-time 5 "$STRIH_OBS_RIG_URL" 2>/dev/null || true)" \
    "$(obs_pin_tag "$_STRIH_OBS_RIG_REPO" 2>/dev/null || true)"   # scripts/lib/obs-release.sh, sourced by strih-provision.sh
}
