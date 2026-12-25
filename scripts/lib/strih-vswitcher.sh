#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/strih-vswitcher.sh -- issue 1656: vswitcher (zbynekdrlik/vswitcher) on a strih, the program that
# takes over from OBS (owner 22.12.2026). FIRST PART: it is there and does not run. setup-strih step 16o puts
# the pinned release (scripts/vswitcher-release.pin) into the desktop user's ~/.local/lib with its user units,
# and writes what is true of this box only; NOTHING here enables, starts or restarts a unit, because OBS and
# vswitcher take the same camera ports and the same connector.
#
# Which box: the fact STRIH_VSWITCHER_HOST = the name of its page (also its site in strih-https.sh), `none` =
# no vswitcher here. The rest is derived from facts OBS already uses, so the two cannot drift apart:
#   engine.env   the cameras + ports of STRIH_JXS_CAMERAS, the program to the venue's stream box
#                (strih_jxs_program_target), the connectors + views of OBS's own drm-output.json
#   media.env    /srv/_REC and the `*-vswitcher` device of STRIH_DANTE_DEVICES (its slot from the ARC port)
#   tray.env     the page's name
#   /etc/tmpfiles.d/vswitcher-share.conf  /run/vstack/share for the group `video` (the desktop user is in it;
#                a service that reads the pictures gets SupplementaryGroups=video)
#   /usr/local/bin/strih-cutter  the change between OBS and vswitcher (scripts/strih-cutter.sh)
#   <unit>.d/10-camera-box.conf  the cores OBS has (every online CPU without STRIH_HOUSEKEEPING_CPUS); the engine
#                and the outputs also refuse to start while OBS runs or is switched on (obs-rig, issue 1561). An
#                `off` of OBS is kept over a reboot, and strih-obs.service refuses to start then: never both.
# The version before the current one stays on the disk for the way back; older ones are removed.
#
# Seams (tests): VSWITCHER_RELEASE_URL, VSWITCHER_PIN_FILE, VSWITCHER_RELEASE_CACHE, STRIH_VSWITCHER_ROOT (a
# prefix of /etc, /usr/local and /run), OBS_BOX_ONLINE_CPUS, STRIH_DANTE_INPUT_IFACE; systemd-tmpfiles on PATH.
# Tests: tests/python/test_strih_vswitcher_1656.py.

VSWITCHER_RELEASE_REPO_URL="https://github.com/zbynekdrlik/vswitcher/releases/download"
VSWITCHER_SHARE_GROUP=video
VSWITCHER_RECORDINGS=/srv/_REC
VSWITCHER_OBS_RIG=/opt/obs-genlock/bin/obs-rig
VSWITCHER_UNITS=(vswitcher-engine.service vswitcher-media.service vswitcher-output@.service
  vswitcher-pages.service vswitcher-server.service vswitcher-tray.service vswitcher-view.service vswitcher.target)
# they run always, whichever program cuts
VSWITCHER_NSTACK_LIB=/usr/lib/nstack/libnstack.so   # issue 1669: private, never in this public repository
VSWITCHER_ALWAYS=(vswitcher-server.service vswitcher-tray.service)

# strih_vswitcher_host -> the fact: the page's name, or none.
strih_vswitcher_host() { strih_box_fact STRIH_VSWITCHER_HOST; }

_vswitcher_pin() {
  local file="${VSWITCHER_PIN_FILE:-${1%/}/scripts/vswitcher-release.pin}" v
  v="$(sed -n "s/^${2}=//p" "$file" 2>/dev/null | head -n 1)"
  [[ "$v" =~ $3 ]] || { echo "vswitcher: no valid $2 in $file (issue 1656)" >&2; return 1; }
  printf '%s\n' "$v"
}
vswitcher_pin_tag() { _vswitcher_pin "$1" VSWITCHER_RELEASE_TAG '^v[0123456789]+\.[0123456789]+\.[0123456789]+$'; }
vswitcher_pin_sha() { _vswitcher_pin "$1" VSWITCHER_LINUX_AMD64_SHA256 '^[0123456789abcdef]{64}$'; }

# vswitcher_release_fetch ROOT -> the path of the pinned archive, proved by the pin's sha256. An archive already
# in the cache needs no network. No fallback: rc 1 + a line, and nothing unproved stays.
vswitcher_release_fetch() {
  local root="${1:?tree required}" tag want dir file
  tag="$(vswitcher_pin_tag "$root")" && want="$(vswitcher_pin_sha "$root")" || return 1
  dir="${VSWITCHER_RELEASE_CACHE:-${root%/}/vswitcher-release}/$tag"
  file="$dir/vswitcher-$tag-linux-amd64.tar.zst"
  if [ "$(sha256sum "$file" 2>/dev/null | cut -d' ' -f1)" != "$want" ]; then
    mkdir -p "$dir" || return 1
    curl -fsSL --retry 3 --connect-timeout 15 -o "$file.part" \
      "${VSWITCHER_RELEASE_URL:-$VSWITCHER_RELEASE_REPO_URL}/$tag/${file##*/}" \
      || { rm -f "$file.part"; echo "vswitcher: the release $tag could not be downloaded (issue 1656)" >&2; return 1; }
    if [ "$(sha256sum "$file.part" | cut -d' ' -f1)" != "$want" ]; then
      rm -f "$file.part"; echo "vswitcher: the archive of $tag is not the pinned one (issue 1656)" >&2; return 1
    fi
    mv -f "$file.part" "$file" || return 1
  fi
  printf '%s\n' "$file"
}

# strih_vswitcher_outputs HOME -> `CONNECTOR=VIEW` per line, what OBS's HDMI output shows today; nothing without
# a config. rc 1 on a config that is there and does not parse.
strih_vswitcher_outputs() {
  local file="${1:?home required}/.camera-box/drm-output.json"
  [ -f "$file" ] || return 0
  python3 -c '
import json, sys
c = json.load(open(sys.argv[1]))
for o in c.get("outputs") or [c]:
    if not isinstance(o.get("connector"), str) or o.get("view", "program") not in ("program", "multiview"):
        sys.exit(1)
    print("%s=%s" % (o["connector"], o.get("view", "program")))' "$file" 2>/dev/null \
    || { echo "vswitcher: ${file} names no connector with the view program or multiview (issue 1656)" >&2; return 1; }
}

# strih_vswitcher_engine_env HOME -> engine.env.
strih_vswitcher_engine_env() {
  local cams box target outs c o opts
  cams="$(strih_box_fact STRIH_JXS_CAMERAS)" && box="$(strih_lx_hostname)" \
    && target="$(strih_jxs_program_target)" && outs="$(strih_vswitcher_outputs "$1")" || return 1
  if [ "$cams" = none ] || [ "$target" = none ]; then
    echo "vswitcher: this box has no JPEG XS cameras (${cams}) or no program target (${target}) (issue 1656)" >&2; return 1
  fi
  opts="--box ${box}"
  for c in $cams; do opts="${opts} --camera cam${c%%:*}=0.0.0.0:${c#*:}"; done
  for o in $outs; do opts="${opts} --output ${o}"; done
  printf '%s\n' "# camera-box issue 1656, written by setup-strih step 16o from the facts of this box" \
    "OPTIONS=${opts} --program ${target} --share-group ${VSWITCHER_SHARE_GROUP}" \
    "# pictures the program waits, so that it leaves as late as from OBS (0.12.3 was ~86 ms early in the full test)." \
    "# A line of its own: a version before 0.12.5 overlooks it and does not start with an option it does not know." \
    "VSWITCHER_PROGRAM_WAITS=2" \
    "# NDI is received with our own library (issue 1669); after a start it did not survive, vswitcher takes libndi." \
    "VSWITCHER_NDI=nstack"
}

# strih_vswitcher_ndi_files HOME -> the two NDI configs of a strih (setup-strih step 4b writes the sender list there).
strih_vswitcher_ndi_files() { printf '%s\n' "${1:?home required}/.ndi/ndi-config.v1.json" "${STRIH_VSWITCHER_ROOT:-}/etc/ndi/ndi-config.v1.json"; }

# _strih_vswitcher_ndi_adapters check|write FILE IP -> ndi.adapters.allowed is [IP], so that NDI leaves the network of
# Dante alone (issue 1669). write keeps every other key, the owner and the mode, and a right file is not touched.
_strih_vswitcher_ndi_adapters() {
  python3 -I - "$@" <<'PY'
import json, os, shutil, sys
mode, path, ip = sys.argv[1:]
try:
    with open(path, encoding="utf-8-sig") as f:
        doc = json.load(f)
    adapters = doc["ndi"].setdefault("adapters", {})
    if adapters.get("allowed") == [ip]:
        sys.exit(0)
    if mode == "check":
        sys.exit(1)
    adapters["allowed"] = [ip]
    new = path + ".new"
    with open(new, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, indent=2) + "\n")
    shutil.copymode(path, new)
    st = os.stat(path)
    os.chown(new, st.st_uid, st.st_gid)
    os.replace(new, path)
    print("  %s: NDI uses only %s" % (path, ip))
except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
    sys.exit("vswitcher: %s: %r (issue 1669)" % (path, e))
PY
}

# strih_vswitcher_dante -> `NAME SLOT` of the box's one `*-vswitcher` Dante device. vswitcher takes only the
# slot, so the other two ports of the fact must be that slot's (8800 + n, 4455 + n; dstack issue 629).
strih_vswitcher_dante() {
  local devs d name="" arc cmc flows
  devs="$(strih_lx_dante_devices)" || return 1
  for d in $devs; do case "$d" in *-vswitcher=*) name="${d%%=*}"; IFS=: read -r arc cmc flows <<<"${d#*=}" ;; esac; done
  if [ -z "$name" ]; then echo "vswitcher: STRIH_DANTE_DEVICES names no '*-vswitcher' device (issue 1656)" >&2; return 1; fi
  if [ "$((cmc - 8800))" != "$((arc - 4440))" ] || [ "$((flows - 4455))" != "$((arc - 4440))" ]; then
    echo "vswitcher: the ports of ${name} (${arc}:${cmc}:${flows}) are not one Dante slot (issue 1656)" >&2; return 1
  fi
  printf '%s %s\n' "$name" "$((arc - 4440))"
}

# strih_vswitcher_media_env HOME -> media.env.
strih_vswitcher_media_env() {
  local dev iface label
  dev="$(strih_vswitcher_dante)" && iface="$(_strih_dante_input_iface)" \
    && label="$(strih_box_fact STRIH_VSWITCHER_DANTE_LABELS)" || return 1
  if [[ ! "$label" =~ ^[A-Za-z0-9\ _-]+$ ]] || [ "$label" = none ]; then
    echo "vswitcher: STRIH_VSWITCHER_DANTE_LABELS='${label}' does not name the receivers (issue 1656)" >&2; return 1
  fi
  printf '%s\n' "# camera-box issue 1656, written by setup-strih step 16o from the facts of this box" \
    "FOLDER=${VSWITCHER_RECORDINGS}" \
    "OPTIONS=--dante ${dev% *} --dante-interface ${iface} --dante-slot ${dev#* } --dante-left \"${label} L\" --dante-right \"${label} R\" --dante-state $1/.local/state/vswitcher/dante.json"
}

strih_vswitcher_tray_env() {
  local host
  host="$(strih_vswitcher_host)" || return 1
  printf '%s\n' "# camera-box issue 1656, written by setup-strih step 16o" "OPTIONS=--url https://${host}"
}

# strih_vswitcher_dropin_text UNIT -> the drop-in: the cores OBS has (every online CPU but the housekeeping ones),
# and for the parts that take the cameras' ports or the connector the refusal while OBS has them. A refused
# start is no failure to systemd, so Restart= does not try again. Only obs-rig's plain "off" (exit 1) lets them
# start: with a broken obs-rig OBS starts (strih-obs-rig.sh), so vswitcher must not.
strih_vswitcher_dropin_text() {
  local hk online mask
  hk="$(strih_box_fact STRIH_HOUSEKEEPING_CPUS)" || return 1
  online="${OBS_BOX_ONLINE_CPUS:-$(cat /sys/devices/system/cpu/online 2>/dev/null)}"
  if [ "$hk" = none ]; then
    mask="$(cat "${STRIH_JXS_OBS_MASK_FILE:-/etc/strih-isolated-cpus.conf}" 2>/dev/null)"
  else
    mask="$(obs_box_obs_mask_from_housekeeping "" "$online" "$hk")" || return 1
  fi
  [ -n "$mask" ] || { echo "vswitcher: the cores of OBS on this box are unreadable (issue 1656)" >&2; return 1; }
  printf '%s\n' "# camera-box issue 1656: the cores OBS has on this box" "[Service]" "CPUAffinity=${mask}"
  case "$1" in vswitcher-engine.service | vswitcher-output@.service)
    printf '%s\n' "# never together with OBS: it has the same ports and the same connector" \
      "ExecCondition=/bin/sh -c 'systemctl --user is-active --quiet strih-obs.service && exit 1; ${VSWITCHER_OBS_RIG} allowed --state-file %S/obs-rig/state.json; [ \$\$? -eq 1 ]'" ;;
  esac
}

strih_vswitcher_tmpfiles_text() {
  printf '%s\n' "# camera-box issue 1656: where vswitcher passes its pictures to other programs on this box" \
    "d /run/vstack 0755 root root -" "d /run/vstack/share 0750 ${1:?user required} ${VSWITCHER_SHARE_GROUP} -"
}

# _strih_vswitcher_unpack ARCHIVE TAG LIB USER -> LIB/vswitcher-TAG, whole or not at all, checked against its own
# SHA256SUMS; one that is there and proves itself stays.
_strih_vswitcher_unpack() {
  local archive="$1" tag="$2" lib="$3" user="$4" dir tmp group
  dir="$lib/vswitcher-$tag"
  if (cd "$dir" 2>/dev/null && sha256sum -c --quiet --strict SHA256SUMS) >/dev/null 2>&1; then
    echo "  vswitcher ${tag} is unpacked in ${dir}"; return 0
  fi
  tmp="$(mktemp -d "$lib/.vswitcher-unpack.XXXXXX")" || return 1
  group="$(id -gn "$user")" || { rm -rf "$tmp"; return 1; }
  if ! tar --zstd --no-same-owner -xf "$archive" -C "$tmp" \
      || ! (cd "$tmp/vswitcher-$tag" && sha256sum -c --quiet --strict SHA256SUMS) \
      || ! chown -R "$user:$group" "$tmp/vswitcher-$tag"; then
    rm -rf "$tmp"; echo "vswitcher: the archive of ${tag} could not be unpacked into ${lib} (issue 1656)" >&2; return 1
  fi
  [ ! -e "$dir" ] || mv "$dir" "$tmp/old" || { rm -rf "$tmp"; return 1; }
  mv "$tmp/vswitcher-$tag" "$dir" || { rm -rf "$tmp"; return 1; }
  rm -rf "$tmp"
  echo "  vswitcher ${tag} unpacked into ${dir}"
}

# _strih_vswitcher_prune LIB KEEP... -> remove every other vswitcher-vX.Y.Z of LIB (450 MB each).
_strih_vswitcher_prune() {
  local lib="$1" d k
  shift
  for d in "$lib"/vswitcher-v[0123456789]*; do
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    for k in "$@"; do [ "${d##*/}" != "$k" ] || continue 2; done
    rm -rf "$d" && echo "  removed the older ${d##*/}"
  done
  return 0
}

# strih_vswitcher_install ROOT HOME USER -> setup-strih step 16o. rc 1 + a stderr line on the first failure; the
# running parts keep what they started with until somebody restarts them.
strih_vswitcher_install() {
  local root="${1:?tree required}" home="${2:?home required}" user="${3:?user required}"
  local host tag archive group lib before units conf u t ip fs="${STRIH_VSWITCHER_ROOT:-}"
  host="$(strih_vswitcher_host)" || return 1
  [ "$host" != none ] || { echo "  no vswitcher on this box (STRIH_VSWITCHER_HOST none)"; return 0; }
  # every text is rendered once before anything is written
  for t in engine_env media_env; do "strih_vswitcher_$t" "$home" >/dev/null || return 1; done
  strih_vswitcher_tray_env >/dev/null && strih_vswitcher_dropin_text "" >/dev/null && ip="$(strih_box_fact STRIH_IP)" || return 1
  tag="$(vswitcher_pin_tag "$root")" && archive="$(vswitcher_release_fetch "$root")" && group="$(id -gn "$user")" || return 1
  lib="$home/.local/lib" units="$home/.config/systemd/user" conf="$home/.config/vswitcher"
  install -d -o "$user" -g "$group" "$home/.local" "$lib" "$home/.local/state" "$home/.local/state/vswitcher" \
    "$home/.config" "$home/.config/systemd" "$units" "$conf" || return 1
  _strih_vswitcher_unpack "$archive" "$tag" "$lib" "$user" || return 1
  before="$(readlink "$lib/vswitcher" 2>/dev/null || true)"
  if [ "$before" != "vswitcher-$tag" ]; then
    ln -sfn "vswitcher-$tag" "$lib/vswitcher" && chown -h "$user:$group" "$lib/vswitcher" || return 1
    echo "  ${lib}/vswitcher: ${before:-none} -> vswitcher-${tag}; what runs changes with its next restart"
    [ -z "$before" ] || _strih_vswitcher_prune "$lib" "vswitcher-$tag" "$before"
  fi
  for u in "${VSWITCHER_UNITS[@]}"; do
    obs_box_write_if_changed "$units/$u" 0644 "$user:$group" vswitcher < "$lib/vswitcher/systemd/$u" || return 1
    [ "$u" != vswitcher.target ] || continue
    install -d -o "$user" -g "$group" "$units/$u.d" || return 1
    obs_box_write_if_changed_rendered "$units/$u.d/10-camera-box.conf" 0644 "$user:$group" vswitcher strih_vswitcher_dropin_text "$u" || return 1
  done
  obs_box_write_if_changed_rendered "$conf/engine.env" 0644 "$user:$group" vswitcher strih_vswitcher_engine_env "$home" || return 1
  obs_box_write_if_changed_rendered "$conf/media.env" 0644 "$user:$group" vswitcher strih_vswitcher_media_env "$home" || return 1
  obs_box_write_if_changed_rendered "$conf/tray.env" 0644 "$user:$group" vswitcher strih_vswitcher_tray_env || return 1
  while IFS= read -r t; do _strih_vswitcher_ndi_adapters write "$t" "$ip" || return 1; done < <(strih_vswitcher_ndi_files "$home")
  [ -f "$fs$VSWITCHER_NSTACK_LIB" ] \
    || echo "  WARN: ${VSWITCHER_NSTACK_LIB} is not here, vswitcher receives NDI with libndi -- it is private, put it there by hand (issue 1669)"
  install -d "$fs/etc/tmpfiles.d" || return 1
  obs_box_write_if_changed_rendered "$fs/etc/tmpfiles.d/vswitcher-share.conf" 0644 "$(id -un):$(id -gn)" vswitcher \
    strih_vswitcher_tmpfiles_text "$user" || return 1
  systemd-tmpfiles --create "$fs/etc/tmpfiles.d/vswitcher-share.conf" \
    || { echo "vswitcher: /run/vstack/share could not be made (issue 1656)" >&2; return 1; }
  install -d "$fs/usr/local/bin" && obs_box_write_if_changed "$fs/usr/local/bin/strih-cutter" 0755 "$(id -un):$(id -gn)" vswitcher \
    < "${root%/}/scripts/strih-cutter.sh" || return 1
  _strih_vswitcher_always "$user"
  echo "  vswitcher ${tag} is installed; which program cuts was not changed"
}

# _strih_vswitcher_always USER -> the page and its icon run also while OBS cuts (vswitcher 0.12.0): they take no port
# of a camera. Restarted onto the installed release, but not under a vswitcher that cuts. Always rc 0; the grade fails.
_strih_vswitcher_always() {
  local verb=restart
  ! strih_session_apps_user_systemctl "$1" is-active --quiet vswitcher-engine.service || verb=start
  strih_session_apps_user_systemctl "$1" daemon-reload \
    && strih_session_apps_user_systemctl "$1" enable --quiet "${VSWITCHER_ALWAYS[@]}" \
    && strih_session_apps_user_systemctl "$1" "$verb" "${VSWITCHER_ALWAYS[@]}" \
    || echo "  WARN: ${VSWITCHER_ALWAYS[*]} not started -- once ${1} is logged in: systemctl --user enable --now ${VSWITCHER_ALWAYS[*]}"
}

# strih_vswitcher_grade_rows ROOT HOME USER -> `OK|FAIL|NOTE|text` per line. Always rc 0.
strih_vswitcher_grade_rows() {
  local root="$1" home="$2" user="$3" host tag lib u bad="" t f got fs="${STRIH_VSWITCHER_ROOT:-}"
  host="$(strih_vswitcher_host 2>/dev/null)" || { echo "FAIL|(vswitcher) the box facts are unreadable"; return 0; }
  [ "$host" != none ] || { echo "NOTE|(vswitcher) not on this box (STRIH_VSWITCHER_HOST none)"; return 0; }
  tag="$(vswitcher_pin_tag "$root" 2>/dev/null)" || { echo "FAIL|(vswitcher) the pin is unreadable"; return 0; }
  lib="$home/.local/lib"
  got="$(readlink "$lib/vswitcher" 2>/dev/null || true)"
  if [ "$got" != "vswitcher-$tag" ]; then
    echo "FAIL|(vswitcher-release) ~/.local/lib/vswitcher is '${got:-none}', the pin is ${tag} -- re-run setup-strih.sh step 16o"
  elif ! (cd "$lib/vswitcher" && sha256sum -c --quiet --strict SHA256SUMS) >/dev/null 2>&1; then
    echo "FAIL|(vswitcher-release) the files of ${tag} are not the release's (SHA256SUMS) -- re-run setup-strih.sh step 16o"
  else
    echo "OK|(vswitcher-release) ${tag}, every file as released"
  fi
  for u in "${VSWITCHER_UNITS[@]}"; do
    t="$(strih_vswitcher_dropin_text "$u" 2>/dev/null)" || t=""
    cmp -s "$home/.config/systemd/user/$u" "$lib/vswitcher/systemd/$u" || bad="$bad $u"
    [ "$u" = vswitcher.target ] || [ "$(cat "$home/.config/systemd/user/$u.d/10-camera-box.conf" 2>/dev/null)" = "${t:-unreadable}" ] || bad="$bad $u.d"
  done
  for f in engine media tray; do
    t="$("strih_vswitcher_${f}_env" "$home" 2>/dev/null)" || t=""
    [ -n "$t" ] && [ "$(cat "$home/.config/vswitcher/$f.env" 2>/dev/null)" = "$t" ] || bad="$bad $f.env"
  done
  cmp -s "$fs/usr/local/bin/strih-cutter" "${root%/}/scripts/strih-cutter.sh" || bad="$bad strih-cutter"
  if [ -z "$bad" ]; then echo "OK|(vswitcher-config) the units, their drop-ins, strih-cutter and the three .env files are as the facts say"
  else echo "FAIL|(vswitcher-config) not as the facts say:${bad} -- re-run setup-strih.sh step 16o"; fi
  bad=""; t="$(strih_box_fact STRIH_IP 2>/dev/null)" || t=unreadable
  while IFS= read -r f; do
    _strih_vswitcher_ndi_adapters check "$f" "$t" 2>/dev/null || bad="$bad $f does not name ${t} as its only network;"
  done < <(strih_vswitcher_ndi_files "$home")
  [ -f "$fs$VSWITCHER_NSTACK_LIB" ] || bad="$bad ${VSWITCHER_NSTACK_LIB} is not here (private, by hand);"
  if [ -z "$bad" ]; then echo "OK|(vswitcher-ndi) our own library is here and NDI uses only ${t}"
  else echo "FAIL|(vswitcher-ndi)${bad} issue 1669"; fi
  got="$(stat -c '%U:%G %a' "$fs/run/vstack/share" 2>/dev/null || true)"
  if [ "$got" = "${user}:${VSWITCHER_SHARE_GROUP} 750" ]; then echo "OK|(vswitcher-share) /run/vstack/share is ${got}"
  else echo "FAIL|(vswitcher-share) /run/vstack/share is '${got:-absent}', wanted ${user}:${VSWITCHER_SHARE_GROUP} 750 -- systemd-tmpfiles --create"; fi
  bad=""
  for u in "${VSWITCHER_ALWAYS[@]}"; do
    [ -L "$home/.config/systemd/user/default.target.wants/$u" ] || bad="$bad $u is not enabled;"
    strih_session_apps_user_systemctl "$user" is-active --quiet "$u" 2>/dev/null || bad="$bad $u does not run;"
  done
  if [ -z "$bad" ]; then echo "OK|(vswitcher-page) the page and its icon run"
  else echo "FAIL|(vswitcher-page)${bad} systemctl --user enable --now ${VSWITCHER_ALWAYS[*]}"; fi
  if strih_vswitcher_cuts "$home"; then echo "NOTE|(vswitcher-state) vswitcher is chosen on this box"
  else echo "NOTE|(vswitcher-state) OBS is chosen on this box"; fi
  strih_intercom_vswitcher_grade_row "$root"   # issue 1658
  strih_bkshading_picture_grade_row "$root" "$user"   # issue 1660
}

# strih_vswitcher_cuts HOME -> rc 0 when vswitcher is the program that is chosen (strih-cutter enables its target)
strih_vswitcher_cuts() { [ -L "${1:?home}/.config/systemd/user/default.target.wants/vswitcher.target" ]; }

# strih_vswitcher_live_grade STATUS_JSON PIN_TAG -> one row about the vswitcher that cuts. Only "ok" passes.
strih_vswitcher_live_grade() {
  local got state ver health why
  got="$(printf '%s' "${1-}" | python3 -c 'import json, sys
d = json.load(sys.stdin)
print(d["state"], d["version"], d["health"], " ".join("; ".join(d["problems"]).split()))' 2>/dev/null)" || got=""
  read -r state ver health why <<< "$got" || true
  if [ -z "$health" ]; then bad "(vswitcher-live) no status on http://127.0.0.1:8780/api/status -- strih-cutter status"
  elif [ "v$ver" != "${2-}" ]; then bad "(vswitcher-live) runs v${ver}, the pin is ${2:-unreadable}"
  elif [ "$state" != on ]; then bad "(vswitcher-live) it is chosen and switched ${state}: nothing cuts"
  elif [ "$health" != ok ]; then bad "(vswitcher-live) v${ver} says ${health}: ${why:-no reason given}"
  else ok "(vswitcher-live) v${ver} cuts, no problem told"; fi
}

# strih_vswitcher_cameras_grade CAMERAS_JSON CAMERAS -> one row about what comes from each camera of the box
# (CAMERAS = the fact STRIH_CAMERAS, "2 3 5"), from vswitcher's /api/v1/cameras. A camera of that list without a
# picture fails; its counts since vswitcher's start are told, not judged (a camera switched off for a while loses some).
strih_vswitcher_cameras_grade() {
  local got
  got="$(printf '%s' "${1-}" | python3 -c 'import json, sys
have = {c["camera"]: c for c in json.load(sys.stdin)}
want = ["cam" + n for n in sys.argv[1].split()]
bad = [f"{n} is " + (have[n]["signal"] if n in have else "unknown to it") for n in want if have.get(n, {}).get("signal") != "ok"]
told = [n + " {way} lost={lost} damaged={damaged} repeated={repeated}".format(**{"lost": "-", "damaged": "-", **have[n]}) for n in want if n in have]
if not want: bad = ["the fact STRIH_CAMERAS names no camera"]
print("BAD " + ", ".join(bad) if bad else "OK " + "; ".join(told))' "${2-}" 2>/dev/null)" || got=""
  case "$got" in
    "OK "*) ok "(vswitcher-cameras) every camera of the box gives a picture: ${got#OK }" ;;
    "BAD "*) bad "(vswitcher-cameras) no picture from every camera of the box: ${got#BAD }" ;;
    *) bad "(vswitcher-cameras) no answer on http://127.0.0.1:8780/api/v1/cameras -- strih-cutter status" ;;
  esac
}

# strih_intercom_picture_live_grade HUB_STATE_JSON -> one row: the phones' picture, from vswitcher through
# intercom-picture to the hub (issue 1658; hub >= v1.9.78, so only where vswitcher cuts).
strih_intercom_picture_live_grade() {
  local got connected live why hint="-- systemctl status intercom-picture"
  got="$(printf '%s' "${1-}" | python3 -c 'import json, sys
v = json.load(sys.stdin)["video"]
print(v["connected"], v["source_live"], " ".join(str(v.get("last_error") or "no reason given").split()))' 2>/dev/null)" || got=""
  read -r connected live why <<< "$got" || true
  if [ -z "$connected" ]; then bad "(intercom-picture-live) no picture state on http://127.0.0.1:8790/api/state -- systemctl status intercom-hub"
  elif [ "$connected" != True ]; then bad "(intercom-picture-live) the hub has no picture program: ${why} ${hint}"
  elif [ "$live" != True ]; then bad "(intercom-picture-live) the picture program gets nothing from vswitcher: ${why} ${hint}"
  else ok "(intercom-picture-live) the phones have vswitcher's picture"; fi
}

# strih_vswitcher_grade_report ROOT HOME USER -> the rows through verify-strih's ok / bad / note.
strih_vswitcher_grade_report() {
  local s d
  while IFS='|' read -r s d; do
    case "$s" in OK) ok "$d" ;; NOTE) note "$d" ;; *) bad "$d" ;; esac
  done < <(strih_vswitcher_grade_rows "$@")
}
