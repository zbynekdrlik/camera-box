#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + constants only, no top-level statements) --
# the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/strih-janus-remove.sh -- issue 1487: intercom v1.9.43 removed Janus from the hub. Its unit
# no longer loads the Janus room credential, a routing TOML with a [janus] section or a janus adapter
# refuses to load, and the hub answers /janus, /janus.js and /api/turn-rest 404. The phones join the
# hub's own WebRTC leg at both venues. So nothing on a box may keep Janus: setup-strih step 14 (every
# role) takes it off a box that still has it, and verify-strih item 17 FAILs anything left.
#
# What step 14 removes (each only when present, so a second run changes nothing):
#   - the janus unit: `systemctl disable --now janus`;
#   - the janus package: `apt-get purge -y janus` (an installed one, or one whose config files remain);
#   - the files setup-strih wrote: the audiobridge / websockets / http jcfgs, janus.jcfg (the issue-1499
#     ICE block and the issue-1453 TURN REST block lived there), the room secret, and /etc/janus once
#     empty;
#   - the hub's role drop-in 20-no-janus-credential.conf (issue 1412: it reset the base unit's Janus
#     credential on a box without the room secret; v1.9.43's unit has no such credential).
# Test seams: STRIH_JANUS_REMOVE_ROOT (a fake root prefixed to every path); systemctl / apt-get /
# dpkg-query come from PATH.

STRIH_JANUS_REMOVE_HUB_DROPIN="20-no-janus-credential.conf"

# _strih_janus_root -> the path prefix (empty on a box).
_strih_janus_root() { printf '%s' "${STRIH_JANUS_REMOVE_ROOT:-}"; }

# strih_janus_remove_files -> one path per line: every file the Janus provisioning left on a box.
strih_janus_remove_files() {
  local r
  r="$(_strih_janus_root)"
  printf '%s\n' \
    "${r}/etc/janus/janus.plugin.audiobridge.jcfg" \
    "${r}/etc/janus/janus.transport.websockets.jcfg" \
    "${r}/etc/janus/janus.transport.http.jcfg" \
    "${r}/etc/janus/janus.jcfg" \
    "${r}/etc/intercom-hub/janus-room.secret" \
    "${r}/etc/systemd/system/intercom-hub.service.d/${STRIH_JANUS_REMOVE_HUB_DROPIN}"
}

# strih_janus_package_state -> `installed` | `config-files` | `absent` (dpkg's view of the janus package).
# Read by the STATUS letter (the 2nd of db:Status-Abbrev), never the desired action: a package marked
# for remove/purge (`ri`, `pH`, ...) is still on disk. `n` = not installed, `c` = config files only,
# every other status (half-installed, unpacked, triggers, installed) = installed.
strih_janus_package_state() {
  local st
  st="$(dpkg-query -W -f='${db:Status-Abbrev}' janus 2>/dev/null || true)"
  case "$st" in
    "") printf 'absent' ;;
    ?n*) printf 'absent' ;;
    ?c*) printf 'config-files' ;;
    *) printf 'installed' ;;
  esac
}

# strih_janus_unit_load -> systemd's LoadState of janus.service (`not-found` when systemd knows none).
strih_janus_unit_load() {
  local load
  load="$(systemctl show -p LoadState --value janus.service 2>/dev/null || true)"
  printf '%s' "${load:-not-found}"
}

# strih_janus_remove -> take Janus off this box. Prints one line per action (nothing to do = one line).
# rc 1 + a stderr line when a step fails; the steps before it stay done, a re-run continues.
strih_janus_remove() {
  local f r did=0 reload=0 pkg load left
  r="$(_strih_janus_root)"
  load="$(strih_janus_unit_load)"
  if [ "$load" = masked ]; then
    systemctl unmask janus.service >/dev/null 2>&1 \
      || { echo "strih-janus-remove: systemctl unmask janus failed -- ls -l /etc/systemd/system/janus.service" >&2; return 1; }
    echo "  janus.service unmasked (a masked unit would stay behind as a /dev/null link)"
    did=1
    load="$(strih_janus_unit_load)"
  fi
  if [ "$load" != not-found ]; then
    systemctl disable --now janus.service >/dev/null 2>&1 \
      || { echo "strih-janus-remove: systemctl disable --now janus failed -- systemctl status janus" >&2; return 1; }
    echo "  janus.service stopped + disabled (issue 1487: the hub has no Janus leg since intercom v1.9.43)"
    did=1
  fi
  pkg="$(strih_janus_package_state)"
  if [ "$pkg" != absent ]; then
    DEBIAN_FRONTEND=noninteractive apt-get purge -y janus >/dev/null \
      || { echo "strih-janus-remove: apt-get purge janus failed (package ${pkg})" >&2; return 1; }
    echo "  janus package purged (was ${pkg})"
    did=1 reload=1
  fi
  while IFS= read -r f; do
    if [ -e "$f" ] || [ -L "$f" ]; then
      rm -f -- "$f" || { echo "strih-janus-remove: cannot remove ${f}" >&2; return 1; }
      echo "  removed ${f}"
      did=1
      case "$f" in *.service.d/*) reload=1 ;; esac
    fi
  done < <(strih_janus_remove_files)
  if [ -d "${r}/etc/janus" ]; then
    left="$(ls -A "${r}/etc/janus" 2>/dev/null || true)"
    if [ -z "$left" ]; then
      rmdir -- "${r}/etc/janus" || { echo "strih-janus-remove: cannot remove the empty ${r}/etc/janus" >&2; return 1; }
      echo "  removed the empty ${r}/etc/janus"
      did=1
    else
      # not Janus's own files (the purge took its conffiles): never deleted blind, verify item 17 names them
      echo "  ${r}/etc/janus still holds files setup never wrote, left for a look: $(printf '%s' "$left" | tr '\n' ' ')"
    fi
  fi
  if [ "$reload" = 1 ]; then
    systemctl daemon-reload || { echo "strih-janus-remove: systemctl daemon-reload failed" >&2; return 1; }
  fi
  [ "$did" = 1 ] || echo "  Janus absent: no package, no unit, no jcfg, no room secret, no hub drop-in -- nothing to do"
  return 0
}

# strih_janus_absent_grade -> verify item 17 through the caller's ok / bad: one row. Read-only, rc 0.
strih_janus_absent_grade() {
  local left="" f act en pkg load
  pkg="$(strih_janus_package_state)"
  [ "$pkg" = absent ] || left="${left} package=${pkg}"
  load="$(strih_janus_unit_load)"
  [ "$load" = not-found ] || left="${left} janus.service=${load}"
  act="$(systemctl is-active janus.service 2>/dev/null || true)"
  [ "$act" = active ] && left="${left} janus.service=active"
  en="$(systemctl is-enabled janus.service 2>/dev/null || true)"
  [ "$en" = enabled ] && left="${left} janus.service=enabled"
  while IFS= read -r f; do
    if [ -e "$f" ] || [ -L "$f" ]; then left="${left} ${f}"; fi
  done < <(strih_janus_remove_files)
  [ -d "$(_strih_janus_root)/etc/janus" ] && left="${left} $(_strih_janus_root)/etc/janus"
  if [ -z "$left" ]; then
    ok "(janus) absent: no package, no unit, no jcfg, no room secret, no hub drop-in (intercom v1.9.43 removed Janus, issue 1487)"
  else
    bad "(janus) left on the box:${left} -- run setup-strih.sh step 14 (issue 1487: the hub has no Janus leg since intercom v1.9.43)"
  fi
  return 0
}
