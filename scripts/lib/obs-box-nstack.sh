#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; each caller sets its own strict mode, like its siblings)
#
# scripts/lib/obs-box-nstack.sh -- issue 1667: on the stream computer OBS and the program-audio sampler take NDI
# from our own library. The file is private, never in this public repository: nstack_setup (nstack-release.sh) fetches it, and its
# presence is the choice. Without it both programs take the closed library of /usr/lib/ndi.
# Callers: setup-strih.sh step 8 (obs_box_nstack_install), verify-strih.sh item 49 (obs_box_nstack_verify_row).

if ! declare -F ndi_adapters >/dev/null; then
  # shellcheck source=scripts/lib/ndi-adapters.sh
  . "$(dirname "${BASH_SOURCE[0]}")/ndi-adapters.sh"
fi

OBS_BOX_NSTACK_LIB=/usr/lib/nstack/libnstack.so
OBS_BOX_NSTACK_DIR=/usr/lib/nstack/ndi   # DistroAV looks for libndi.so.6 in the folder of NDI_RUNTIME_DIR_V6

# obs_box_nstack_dropin_text obs|sampler -> the drop-in 20-nstack.conf of that unit.
obs_box_nstack_dropin_text() {
  printf '# issue 1667: NDI comes from our own library (nstack). Without this file the closed one is taken.\n[Service]\n'
  case "${1:?obs or sampler}" in
    obs) echo "Environment=NDI_RUNTIME_DIR_V6=${OBS_BOX_NSTACK_DIR}" ;;
    sampler) echo "Environment=NDI_LIB_PATH=${OBS_BOX_NSTACK_LIB}" ;;
    *) echo "obs_box_nstack_dropin_text: unknown program '$1'" >&2; return 1 ;;
  esac
}

# _obs_box_nstack_dropins USER_HOME -> `program<TAB>file` of both drop-ins.
_obs_box_nstack_dropins() {
  printf 'obs\t%s\nsampler\t%s\n' "$1/.config/systemd/user/strih-obs.service.d/20-nstack.conf" \
    "$1/.config/systemd/user/program-audio-sampler.service.d/20-nstack.conf"
}

# obs_box_nstack_install USER_HOME USER -> the link, both drop-ins and the one network of NDI on a stream box that holds the library. It
# restarts nothing: the next start of each program takes it. rc 1 + a reason when a file cannot be written.
obs_box_nstack_install() {
  local home="${1:?user home}" user="${2:?user}" pre="${OBS_BOX_NSTACK_ROOT:-}" prog file
  [ "$(strih_box_fact STRIH_ROLE)" = stream ] || return 0
  if [ ! -f "${pre}${OBS_BOX_NSTACK_LIB}" ]; then
    warn "  ${OBS_BOX_NSTACK_LIB} is not here: OBS and the sampler take the closed NDI library -- nstack_setup says why (above, issue 1791)"
    return 0
  fi
  install -d "${pre}${OBS_BOX_NSTACK_DIR}" && ln -sfn ../libnstack.so "${pre}${OBS_BOX_NSTACK_DIR}/libndi.so.6" \
    || { echo "obs_box_nstack_install: cannot write ${OBS_BOX_NSTACK_DIR}" >&2; return 1; }
  while IFS=$'\t' read -r prog file; do
    install -d -o "$user" "$(dirname "$file")" && obs_box_nstack_dropin_text "$prog" > "$file" && chown "$user" "$file" \
      || { echo "obs_box_nstack_install: cannot write ${file}" >&2; return 1; }
  done < <(_obs_box_nstack_dropins "$home")
  # OBS may send on the network of Dante (dleg.slice), so our library is told the one it may use
  ndi_adapters write "$home/.ndi/ndi-config.v1.json" "$(strih_box_fact STRIH_IP)" || return 1
  sudo -u "$user" XDG_RUNTIME_DIR="/run/user/$(id -u "$user")" systemctl --user daemon-reload \
    || warn "  systemctl --user daemon-reload by hand once the user session bus is up"
  echo "  OBS and the sampler take NDI from ${OBS_BOX_NSTACK_LIB} from their next start on (issue 1667)"
}

# obs_box_nstack_verify_row USER_HOME OBS_PID -> one row: link, drop-ins, the network, and the library the running OBS has loaded.
obs_box_nstack_verify_row() {
  local home="${1:?user home}" pid="${2-}" pre="${OBS_BOX_NSTACK_ROOT:-}" prog file why=""
  [ "$(strih_box_fact STRIH_ROLE)" = stream ] || return 0
  if [ ! -f "${pre}${OBS_BOX_NSTACK_LIB}" ]; then
    echo "NOTE (nstack) ${OBS_BOX_NSTACK_LIB} is not here: OBS and the sampler take the closed NDI library (issue 1667)"
    return 0
  fi
  [ -f "${pre}${OBS_BOX_NSTACK_DIR}/libndi.so.6" ] || why="${OBS_BOX_NSTACK_DIR}/libndi.so.6 is missing; "
  while IFS=$'\t' read -r prog file; do
    [ "$(cat "$file" 2>/dev/null)" = "$(obs_box_nstack_dropin_text "$prog")" ] || why+="${file} is missing or differs; "
  done < <(_obs_box_nstack_dropins "$home")
  ndi_adapters check "$home/.ndi/ndi-config.v1.json" "$(strih_box_fact STRIH_IP)" 2>/dev/null \
    || why+="${home}/.ndi/ndi-config.v1.json does not name the box's own address as the only network; "
  # issue 1777: an OBS that is off because streamer makes the broadcast has loaded nothing
  [ "${CUTTER:-obs}" != obs ] || grep -qF "$OBS_BOX_NSTACK_LIB" "${OBS_BOX_NSTACK_MAPS:-/proc/${pid:-none}/maps}" 2>/dev/null \
    || why+="the running OBS (pid ${pid:-none}) has not loaded it; "
  if [ -z "$why" ]; then ok "(nstack) OBS runs on our own NDI library, the sampler is set to it"
  else bad "(nstack) ${why}re-run setup-strih.sh step 8, then restart OBS (issue 1667)"; fi
  return 0
}
