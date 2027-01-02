#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/mediabox-install.sh -- issue 1791: the program with which a computer installs the pinned versions itself
# (scripts/mediabox_install.py), its timer and its settings. setup-strih step 16q and setup-device install it on the
# computers of scripts/mediabox-install-boxes.txt and take it off any other; verify-strih grades it with the rows of
# streamer, verify-device over ssh as (bk). On a camera that runs: `mediabox-install-rows.sh self BOX` of a bundle there.
# Seams (tests): MEDIABOX_INSTALL_ROOT, a prefix of /etc and /usr/local; systemctl, mount and findmnt on PATH.
# Tests: tests/python/test_mediabox_install_1791.py.

if ! declare -F ro_window_lazy_defs >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "$(dirname "${BASH_SOURCE[0]}")/ro-window.sh"
fi

MEDIABOX_MAY_CHANGE_URL="https://dcontroller.newlevel.media/api/may-change"   # dcontroller issue 478

# mediabox_install_from ROOT BOX -> the address BOX takes its bundles from, empty when it does not install by itself.
mediabox_install_from() {
  awk -F' [|] ' -v box="$2" '$1 == box { print $2 }' "${1%/}/scripts/mediabox-install-boxes.txt"
}

mediabox_install_config() {
  printf '{"bundle": "%s", "may_change": "%s"}\n' "$1" "$MEDIABOX_MAY_CHANGE_URL"
}

# mediabox_install_setup ROOT BOX [enable] -> installs it and starts the timer, or takes it off; `enable` = the timer comes
# with the next start of the computer. A read-only root is written in one window. rc 1 + a line on a failure.
mediabox_install_setup() (
  root="${1:?tree required}" box="${2:?box required}" fs="${MEDIABOX_INSTALL_ROOT:-}"
  from="$(mediabox_install_from "$root" "$box")" || exit 1
  if [ -z "$from" ] && [ ! -e "$fs/etc/mediabox/install.json" ]; then
    echo "  ${box} does not install by itself (scripts/mediabox-install-boxes.txt)"
    exit 0
  fi
  eval "$(ro_window_lazy_defs "issue 1791" "$box" "mediabox-install was not started." "find the writer above, stop it and remount / read-only")"
  # shellcheck disable=SC2034  # read by rw_open of the evaluated text
  RW_ROOT="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")"
  trap rw_end EXIT
  rw_open
  if [ -z "$from" ]; then
    systemctl disable --now mediabox-install.timer && rm -f -- "$fs/etc/mediabox/install.json" || exit 1
    rw_close
    echo "  ${box} does not install by itself any more"
    exit 0
  fi
  install -d "$fs/etc/mediabox" "$fs/etc/systemd/system" "$fs/usr/local/sbin" \
    && install -m 0755 "${root%/}/scripts/mediabox_install.py" "$fs/usr/local/sbin/mediabox-install" \
    && install -m 0644 "${root%/}/systemd/mediabox-install.service" "${root%/}/systemd/mediabox-install.timer" "$fs/etc/systemd/system/" \
    && mediabox_install_config "$from" > "$fs/etc/mediabox/install.json" \
    && systemctl daemon-reload && systemctl enable mediabox-install.timer \
    || { echo "mediabox-install: it could not be installed" >&2; exit 1; }
  rw_close
  if [ "${3:-}" != enable ]; then
    systemctl restart mediabox-install.timer || { echo "mediabox-install: its timer does not run" >&2; exit 1; }
  fi
  echo "  ${box} installs the pinned versions itself, from ${from}"
)

# mediabox_install_gather_snippet -> the read-only program that prints what a computer has; every statement ends with `;`.
mediabox_install_gather_snippet() {
  cat <<'EOF'
_mi_r="${MEDIABOX_INSTALL_ROOT:-}";
for _mi_f in usr/local/sbin/mediabox-install etc/systemd/system/mediabox-install.service etc/systemd/system/mediabox-install.timer; do
  echo "${_mi_f##*/} $(cat "$_mi_r/$_mi_f" 2>/dev/null | sha256sum | cut -d' ' -f1)";
done;
echo "settings $(cat "$_mi_r/etc/mediabox/install.json" 2>/dev/null || true)";
echo "enabled $(systemctl is-enabled --quiet mediabox-install.timer 2>/dev/null && echo yes || echo no)";
echo "running $(systemctl is-active --quiet mediabox-install.timer 2>/dev/null && echo yes || echo no)";
EOF
}

# mediabox_install_grade_row ROOT BOX [BLOCK] -> one `OK|FAIL|NOTE|text`; BLOCK = what the snippet printed on BOX, read here
# when it is not given. Always rc 0.
mediabox_install_grade_row() {
  local root="${1%/}" from block want bad="" key sha line
  from="$(mediabox_install_from "$root" "$2" 2>/dev/null)" || { echo "FAIL|(self-install) scripts/mediabox-install-boxes.txt is unreadable"; return 0; }
  if [ "$#" -ge 3 ]; then block="$3"; else block="$(bash -c "$(mediabox_install_gather_snippet)")"; fi
  if [ -z "$from" ]; then
    if grep -q '^settings .' <<<"$block"; then echo "FAIL|(self-install) it installs by itself and is not in the list -- run the setup again"
    else echo "NOTE|(self-install) this computer is installed by hand"; fi
    return 0
  fi
  want="$(
    while read -r key file; do
      sha="$(sha256sum < "$root/$file")" && echo "$key ${sha%% *}"
    done <<'EOF'
mediabox-install scripts/mediabox_install.py
mediabox-install.service systemd/mediabox-install.service
mediabox-install.timer systemd/mediabox-install.timer
EOF
    echo "settings $(mediabox_install_config "$from")"
    printf '%s\n' "enabled yes" "running yes"
  )"
  while IFS= read -r line; do
    grep -qxF -- "$line" <<<"$block" || bad="$bad ${line%% *},"
  done <<<"$want"
  if [ -z "$bad" ]; then echo "OK|(self-install) it installs the pinned versions itself, from ${from}"
  else echo "FAIL|(self-install) not as this tree says:${bad%,} -- run the setup again"; fi
}
