#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/mediabox-install.sh -- issue 1791: the program with which a strih or stream computer installs the pinned
# versions itself (scripts/mediabox_install.py), its timer and its settings. setup-strih step 16q installs it on the
# computers of scripts/mediabox-install-boxes.txt and takes it off any other; verify-strih grades it with the rows of streamer.
# Seams (tests): MEDIABOX_INSTALL_ROOT, a prefix of /etc and /usr/local; systemctl on PATH.
# Tests: tests/python/test_mediabox_install_1791.py.

MEDIABOX_MAY_CHANGE_URL="https://dcontroller.newlevel.media/api/may-change"   # dcontroller issue 478

# mediabox_install_from ROOT BOX -> the address BOX takes its bundles from, empty when it does not install by itself.
mediabox_install_from() {
  awk -F' [|] ' -v box="$2" '$1 == box { print $2 }' "${1%/}/scripts/mediabox-install-boxes.txt"
}

mediabox_install_config() {
  printf '{"bundle": "%s", "may_change": "%s"}\n' "$1" "$MEDIABOX_MAY_CHANGE_URL"
}

# mediabox_install_setup ROOT BOX -> installs it and starts the timer, or takes it off. rc 1 + a line on a failure.
mediabox_install_setup() {
  local root="${1:?tree required}" box="${2:?box required}" fs="${MEDIABOX_INSTALL_ROOT:-}" from u
  from="$(mediabox_install_from "$root" "$box")" || return 1
  if [ -z "$from" ]; then
    if [ -e "$fs/etc/mediabox/install.json" ]; then
      systemctl disable --now mediabox-install.timer || return 1
      rm -f -- "$fs/etc/mediabox/install.json" || return 1
    fi
    echo "  ${box} does not install by itself (scripts/mediabox-install-boxes.txt)"
    return 0
  fi
  install -d "$fs/etc/mediabox" "$fs/etc/systemd/system" "$fs/usr/local/sbin" || return 1
  install -m 0755 "${root%/}/scripts/mediabox_install.py" "$fs/usr/local/sbin/mediabox-install" || return 1
  for u in service timer; do
    install -m 0644 "${root%/}/systemd/mediabox-install.$u" "$fs/etc/systemd/system/mediabox-install.$u" || return 1
  done
  mediabox_install_config "$from" > "$fs/etc/mediabox/install.json" || return 1
  systemctl daemon-reload && systemctl enable --now mediabox-install.timer \
    || { echo "mediabox-install: its timer does not run" >&2; return 1; }
  echo "  ${box} installs the pinned versions itself, from ${from}"
}

# mediabox_install_grade_row ROOT BOX -> one `OK|FAIL|NOTE|text`. Always rc 0.
mediabox_install_grade_row() {
  local root="${1%/}" fs="${MEDIABOX_INSTALL_ROOT:-}" from bad="" u
  from="$(mediabox_install_from "$root" "$2" 2>/dev/null)" || { echo "FAIL|(self-install) scripts/mediabox-install-boxes.txt is unreadable"; return 0; }
  if [ -z "$from" ]; then
    if [ -e "$fs/etc/mediabox/install.json" ]; then echo "FAIL|(self-install) it installs by itself and is not in the list -- re-run setup-strih.sh step 16q"
    else echo "NOTE|(self-install) this computer is installed by hand"; fi
    return 0
  fi
  cmp -s "$root/scripts/mediabox_install.py" "$fs/usr/local/sbin/mediabox-install" || bad="$bad the program;"
  for u in service timer; do
    cmp -s "$root/systemd/mediabox-install.$u" "$fs/etc/systemd/system/mediabox-install.$u" || bad="$bad its $u;"
  done
  [ "$(cat "$fs/etc/mediabox/install.json" 2>/dev/null)" = "$(mediabox_install_config "$from")" ] || bad="$bad its settings;"
  systemctl is-enabled --quiet mediabox-install.timer 2>/dev/null || bad="$bad the timer is not enabled;"
  systemctl is-active --quiet mediabox-install.timer 2>/dev/null || bad="$bad the timer does not run;"
  if [ -z "$bad" ]; then echo "OK|(self-install) it installs the pinned versions itself, from ${from}"
  else echo "FAIL|(self-install) not as this tree says:${bad} re-run setup-strih.sh step 16q"; fi
}
