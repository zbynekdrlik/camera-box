#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/cambox-autofocus.sh -- issue 1634 (owner 20.12.2026): the autofocus service on the cameras
# scripts/autofocus-release.pin names. The project zbynekdrlik/autofocus owns the code and the unit;
# camera-box installs the pinned RELEASE of it, proved by sha256, never another build. Used by
# setup-device.sh ([autofocus], enable-only), verify-device.sh (bh) and scripts/cambox-autofocus-deploy.sh.
# The unit runs under DynamicUser= with StateDirectory=autofocus, so its on/off lives on the persistent
# partition (scripts/lib/cambox-state.sh). A first install starts switched OFF; no function here touches
# the switch, so a deploy keeps what the operator set.
# A running binary cannot be replaced inside the rw window: the deleted file stays open and / refuses to go
# back to ro (cam5 20.12.2026, ~2 min rw). So the live program stops the service BEFORE the window.
# Seams (tests): AUTOFOCUS_RELEASE_URL (the download base), AUTOFOCUS_PIN_FILE, AUTOFOCUS_ROOT (a file
# prefix on the box). Tests: tests/python/test_cambox_autofocus_1634.py.

if ! declare -F cambox_state_write >/dev/null; then
    # shellcheck source=scripts/lib/cambox-state.sh
    . "$(dirname "${BASH_SOURCE[0]}")/cambox-state.sh"
fi
if ! declare -F ro_window_close_cmds >/dev/null; then
    # shellcheck source=scripts/lib/ro-window.sh
    . "$(dirname "${BASH_SOURCE[0]}")/ro-window.sh"
fi

AUTOFOCUS_RELEASE_REPO_URL="https://github.com/zbynekdrlik/autofocus/releases/download"
AUTOFOCUS_BIN_PATH="/usr/local/bin/autofocus"
AUTOFOCUS_UNIT_PATH="/etc/systemd/system/autofocus.service"
AUTOFOCUS_RELAY_DROPIN="/etc/systemd/system/autofocus.service.d/relay.conf"
AUTOFOCUS_MIC_DROPIN="/etc/systemd/system/autofocus.service.d/fohmixer.conf"
AUTOFOCUS_MIC_KEY="/etc/autofocus/fohmixer-key"
AUTOFOCUS_PORT=8797

# _autofocus_pin ROOT KEY REGEX -> the value of KEY in the pin (quotes stripped); rc 1 + a line when it does
# not match.
_autofocus_pin() {
    local file="${AUTOFOCUS_PIN_FILE:-${1%/}/scripts/autofocus-release.pin}" v
    v="$(sed -n "s/^${2}=//p" "$file" 2>/dev/null | head -n 1 | tr -d '"')"
    [[ "$v" =~ $3 ]] || { echo "autofocus: no valid $2 in $file (issue 1634)" >&2; return 1; }
    printf '%s\n' "$v"
}
autofocus_pin_tag() { _autofocus_pin "$1" AUTOFOCUS_RELEASE_TAG '^v[0123456789]+\.[0123456789]+\.[0123456789]+$'; }
# autofocus_want_sha ROOT -> `<binary sha256> <unit sha256>` of the pin.
autofocus_want_sha() {
    local b u
    b="$(_autofocus_pin "$1" AUTOFOCUS_LINUX_AMD64_SHA256 '^[0123456789abcdef]{64}$')" || return 1
    u="$(_autofocus_pin "$1" AUTOFOCUS_UNIT_SHA256 '^[0123456789abcdef]{64}$')" || return 1
    printf '%s %s\n' "$b" "$u"
}

# autofocus_wanted ROOT CAMERA -> rc 0 = CAMERA carries autofocus, rc 1 = it does not, rc 2 = the pin is
# unreadable (a line on stderr).
autofocus_wanted() {
    local list
    list="$(_autofocus_pin "$1" AUTOFOCUS_CAMERAS '^cam[0123456789]+( cam[0123456789]+)*$')" || return 2
    case " $list " in *" ${2:-} "*) return 0 ;; esac
    return 1
}

# autofocus_relay_text ROOT CAMERA -> the drop-in that names CAMERA's shading relay when that runs on another
# machine (AUTOFOCUS_RELAYS of the pin, issue 1657); nothing when it runs on the camera's own box. rc 1 + a
# line on a malformed line of the pin.
autofocus_relay_text() {
    local file="${AUTOFOCUS_PIN_FILE:-${1%/}/scripts/autofocus-release.pin}" list e url=""
    list="$(sed -n 's/^AUTOFOCUS_RELAYS=//p' "$file" 2>/dev/null | head -n 1 | tr -d '"')"
    for e in $list; do
        if ! [[ "$e" =~ ^cam[0123456789]+=http://[abcdefghijklmnopqrstuvwxyz0123456789.-]+:[0123456789]+$ ]]; then
            echo "autofocus: '$e' in AUTOFOCUS_RELAYS of $file is not camN=http://HOST:PORT (issue 1657)" >&2
            return 1
        fi
        [ "${e%%=*}" != "$2" ] || url="${e#*=}"
    done
    [ -n "$url" ] || return 0
    printf '%s\n' "# camera-box issue 1657: this camera's shading relay runs on another machine" \
        "[Service]" "ExecStart=" "ExecStart=$AUTOFOCUS_BIN_PATH --relay $url"
}
# autofocus_stage_relay ROOT CAMERA DIR -> DIR/relay.conf, only for a camera that needs one.
autofocus_stage_relay() {
    local text
    text="$(autofocus_relay_text "$1" "$2")" || return 1
    [ -z "$text" ] || printf '%s\n' "$text" > "$3/relay.conf"
}

# autofocus_mic_wanted ROOT CAMERA -> rc 0 = this camera hears from fohmixer's hub which microphones are open
# (AUTOFOCUS_MICROPHONES of the pin, issue 1725).
autofocus_mic_wanted() {
    local file="${AUTOFOCUS_PIN_FILE:-${1%/}/scripts/autofocus-release.pin}" list
    list="$(sed -n 's/^AUTOFOCUS_MICROPHONES=//p' "$file" 2>/dev/null | head -n 1 | tr -d '"')"
    case " $list " in *" ${2:-} "*) return 0 ;; esac
    return 1
}
# autofocus_stage_mic ROOT CAMERA DIR -> DIR/fohmixer-key + DIR/fohmixer.conf from the environment
# AUTOFOCUS_FOHMIXER_KEY (secret) + AUTOFOCUS_FOHMIXER (http://HOST:PORT, not in this public repository). Neither
# given = nothing staged, the camera keeps what it has. rc 1 + a line that never holds the key.
autofocus_stage_mic() {
    autofocus_mic_wanted "$1" "$2" || return 0
    local key="${AUTOFOCUS_FOHMIXER_KEY:-}" url="${AUTOFOCUS_FOHMIXER:-}"
    [ -n "$key$url" ] || return 0
    if ! [[ "$url" =~ ^http://[abcdefghijklmnopqrstuvwxyz0123456789.-]+:[0123456789]+$ ]] || ! [[ "$key" =~ ^[[:graph:]]+$ ]]; then
        echo "autofocus: AUTOFOCUS_FOHMIXER must be http://HOST:PORT and AUTOFOCUS_FOHMIXER_KEY one word (issue 1725)" >&2
        return 1
    fi
    (umask 077 && printf '%s' "$key" > "$3/fohmixer-key") || return 1
    # shellcheck disable=SC2016  # %d is systemd's
    printf '%s\n' "# camera-box issue 1725: which microphones are open, from fohmixer's hub" "[Service]" \
        "LoadCredential=fohmixer-key:$AUTOFOCUS_MIC_KEY" "Environment=AUTOFOCUS_FOHMIXER=$url" \
        "Environment=AUTOFOCUS_FOHMIXER_KEY=%d/fohmixer-key" > "$3/fohmixer.conf"
}

# autofocus_fetch ROOT DIR -> DIR/autofocus + DIR/autofocus.service, the pinned release's, sha256-checked.
# rc 1 + a line on any failure; an unproved file never stays in DIR.
autofocus_fetch() {
    local root="${1:?tree required}" dir="${2:?directory required}" tag want got base
    tag="$(autofocus_pin_tag "$root")" && want="$(autofocus_want_sha "$root")" || return 1
    base="${AUTOFOCUS_RELEASE_URL:-$AUTOFOCUS_RELEASE_REPO_URL}/$tag"
    mkdir -p "$dir" || return 1
    if ! curl -fsSL --retry 3 --connect-timeout 15 -o "$dir/autofocus" "$base/autofocus-linux-amd64" \
        || ! curl -fsSL --retry 3 --connect-timeout 15 -o "$dir/autofocus.service" "$base/autofocus.service"; then
        rm -f "$dir/autofocus" "$dir/autofocus.service"
        echo "autofocus: the release $tag could not be downloaded from $base (issue 1634)" >&2
        return 1
    fi
    got="$(sha256sum "$dir/autofocus" | cut -d' ' -f1) $(sha256sum "$dir/autofocus.service" | cut -d' ' -f1)"
    if [ "$got" != "$want" ]; then
        rm -f "$dir/autofocus" "$dir/autofocus.service"
        echo "autofocus: the assets of $tag are not the pinned ones (sha256 $got, the pin $want, issue 1634)" >&2
        return 1
    fi
}

# autofocus_install_files STAGE FSROOT -> with the root WRITABLE: the persistent place of the on/off, the
# unit, the relay's drop-in (removed when STAGE has none), the binary (a new file renamed over the old one).
autofocus_install_files() {
    local stage="$1" fs="${2-}"
    cambox_state_write "$fs" autofocus || return 1
    install -D -m 0644 "$stage/autofocus.service" "$fs$AUTOFOCUS_UNIT_PATH" || return 1
    if [ -e "$stage/relay.conf" ]; then
        install -D -m 0644 "$stage/relay.conf" "$fs$AUTOFOCUS_RELAY_DROPIN" || return 1
    else
        rm -f "$fs$AUTOFOCUS_RELAY_DROPIN" || return 1
    fi
    # the key before the drop-in: a unit whose LoadCredential file is missing does not start
    if [ -e "$stage/fohmixer.conf" ]; then
        install -D -m 0600 "$stage/fohmixer-key" "$fs$AUTOFOCUS_MIC_KEY" || return 1
        install -D -m 0600 "$stage/fohmixer.conf" "$fs$AUTOFOCUS_MIC_DROPIN" || return 1
    fi
    install -D -m 0755 "$stage/autofocus" "$fs$AUTOFOCUS_BIN_PATH.new" || return 1
    mv -f "$fs$AUTOFOCUS_BIN_PATH.new" "$fs$AUTOFOCUS_BIN_PATH"
}

# autofocus_setup ROOT CAMERA -- setup-device.sh [autofocus]: installed + ENABLED on a listed camera, never
# started (the reboot starts it). A camera not on the list: one line, rc 0. Checks every step's rc
# (setup-device calls it after `||`).
autofocus_setup() {
    local root="${1:?tree required}" camera="${2:?camera required}" tmp rc=0 state
    autofocus_wanted "$root" "$camera" || rc=$?
    [ "$rc" != 1 ] || { echo "  $camera carries no autofocus (scripts/autofocus-release.pin)"; return 0; }
    [ "$rc" = 0 ] || return 1
    tmp="$(mktemp -d)" || { echo "autofocus: mktemp failed" >&2; return 1; }
    if ! autofocus_fetch "$root" "$tmp" || ! autofocus_stage_relay "$root" "$camera" "$tmp" || ! autofocus_stage_mic "$root" "$camera" "$tmp" || ! autofocus_install_files "$tmp" "${AUTOFOCUS_ROOT:-}"; then
        rm -rf "$tmp"
        return 1
    fi
    rm -rf "$tmp"
    systemctl daemon-reload || { echo "autofocus: systemctl daemon-reload failed" >&2; return 1; }
    systemctl enable autofocus >/dev/null || { echo "autofocus: systemctl enable failed" >&2; return 1; }
    state="$(systemctl is-enabled autofocus 2>/dev/null || true)"
    [ "$state" = enabled ] || { echo "autofocus: is-enabled='${state:-<none>}' after install (issue 1634)" >&2; return 1; }
    echo "  Installed: $AUTOFOCUS_BIN_PATH + autofocus.service $(autofocus_pin_tag "$root") (enabled, switched off; starts at next boot)"
}

# autofocus_gather_snippet [WAIT_S] -> remote read-only text: SHA / UNITSHA / RELAY / MIC / ENABLED / ACTIVE, STATUS <the
# /api/status body on one line>, STATE <the persistent place>. WAIT_S: wait that long for the API after a start.
autofocus_gather_snippet() {
    local wait="${1:-0}" retry=""
    [[ "$wait" =~ ^[0123456789]+$ ]] || wait=0
    [ "$wait" -gt 0 ] && retry="--retry ${wait} --retry-delay 1 --retry-connrefused --retry-max-time ${wait} "
    printf '%s' "s=\$(sha256sum $AUTOFOCUS_BIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"SHA \${s:-none}\"; u=\$(sha256sum $AUTOFOCUS_UNIT_PATH 2>/dev/null | cut -d' ' -f1); echo \"UNITSHA \${u:-none}\"; r=\$(sha256sum $AUTOFOCUS_RELAY_DROPIN 2>/dev/null | cut -d' ' -f1); echo \"RELAY \${r:-none}\"; k=\$(stat -c %a:%u $AUTOFOCUS_MIC_KEY 2>/dev/null); [ -e $AUTOFOCUS_MIC_DROPIN ] || k=; echo \"MIC \${k:-none}\"; echo \"ENABLED \$(systemctl is-enabled autofocus 2>/dev/null || echo none)\"; echo \"ACTIVE \$(systemctl is-active autofocus 2>/dev/null || echo none)\"; j=\$(curl -fsS ${retry}--max-time 3 http://127.0.0.1:${AUTOFOCUS_PORT}/api/status 2>/dev/null | head -c 65536 | tr -d '\n'); echo \"STATUS \${j}\"; "
    cambox_state_gather_snippet autofocus
}

# autofocus_verdict BLOCK ROOT CAMERA -> ONE line: `ok <version> <state>` or `fail <reason>`. Always rc 0.
autofocus_verdict() {
    local block="$1" root="${2:?tree required}" camera="${3:?camera required}" want tag b u relay text sha unit enabled active json version state place
    if ! want="$(autofocus_want_sha "$root" 2>/dev/null)" || ! tag="$(autofocus_pin_tag "$root" 2>/dev/null)"; then
        echo "fail scripts/autofocus-release.pin is unreadable: nothing to grade against"
        return 0
    fi
    if ! text="$(autofocus_relay_text "$root" "$camera" 2>/dev/null)"; then
        echo "fail AUTOFOCUS_RELAYS of scripts/autofocus-release.pin is malformed"
        return 0
    fi
    relay=none
    [ -z "$text" ] || relay="$(printf '%s\n' "$text" | sha256sum | cut -d' ' -f1)"
    read -r b u <<<"$want"
    _af_line() { printf '%s\n' "$block" | sed -n "s/^$1 //p" | head -n 1; }
    sha="$(_af_line SHA)" unit="$(_af_line UNITSHA)" enabled="$(_af_line ENABLED)" active="$(_af_line ACTIVE)"
    json="$(_af_line STATUS)"
    unset -f _af_line
    version="$(printf '%s' "$json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' 2>/dev/null)" || version=""
    state="$(printf '%s' "$json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["state"])' 2>/dev/null)" || state=""
    place="$(cambox_state_verdict "$block" autofocus)"
    if [ "$sha" != "$b" ]; then
        echo "fail $AUTOFOCUS_BIN_PATH is not the pinned $tag (sha ${sha:0:12} != ${b:0:12})"
    elif [ "$unit" != "$u" ]; then
        echo "fail $AUTOFOCUS_UNIT_PATH is not the pinned $tag's (sha ${unit:0:12} != ${u:0:12})"
    elif [ "$(printf '%s\n' "$block" | sed -n 's/^RELAY //p' | head -n 1)" != "$relay" ]; then
        echo "fail $AUTOFOCUS_RELAY_DROPIN is not what the pin says for $camera (its relay, issue 1657)"
    elif autofocus_mic_wanted "$root" "$camera" && [ "$(printf '%s\n' "$block" | sed -n 's/^MIC //p' | head -n 1)" != 600:0 ]; then
        echo "fail $AUTOFOCUS_MIC_KEY (root, 0600) or $AUTOFOCUS_MIC_DROPIN is missing: run the deploy with the key and the address (issue 1725)"
    elif [ "$place" != ok ]; then
        echo "fail $place"
    elif [ "$enabled" != enabled ] || [ "$active" != active ]; then
        echo "fail autofocus.service is-enabled='${enabled:-<none>}' is-active='${active:-<none>}'"
    elif [ "$version" != "${tag#v}" ]; then
        echo "fail :$AUTOFOCUS_PORT/api/status names version '${version:-<no answer>}', the pin is ${tag#v}"
    else
        echo "ok $version ${state:-<no state>}"
    fi
}

# autofocus_live_program STAGE -- the remote program (`bash -s` stdin) of scripts/cambox-autofocus-deploy.sh
# on a LIVE read-only camera. STAGE there holds autofocus + autofocus.service. The service is stopped first
# (a first install has none to stop), then ONE rw window with file writes and `systemctl enable` only, the
# verified close, and only then daemon-reload + start -- also after a failed write, on what is installed.
# Exit 0 = installed and started; 1 = failed by name.
autofocus_live_program() {
    local stage="${1:?stage required}"
    # shellcheck disable=SC2016  # remote text: expands on the camera
    printf 'set -euo pipefail\n_af_root="${AUTOFOCUS_ROOT:-}"\n_af_stage=%q\n' "$stage"
    printf 'AUTOFOCUS_BIN_PATH=%q\nAUTOFOCUS_UNIT_PATH=%q\nAUTOFOCUS_RELAY_DROPIN=%q\nAUTOFOCUS_MIC_DROPIN=%q\nAUTOFOCUS_MIC_KEY=%q\n' \
        "$AUTOFOCUS_BIN_PATH" "$AUTOFOCUS_UNIT_PATH" "$AUTOFOCUS_RELAY_DROPIN" "$AUTOFOCUS_MIC_DROPIN" "$AUTOFOCUS_MIC_KEY"
    cambox_state_defs
    declare -f autofocus_install_files ro_root_mount_mode
    # One function, so a program cut off in transfer runs nothing; no lost ssh ends it inside the window.
    cat <<'PROG'
_af_main() {
trap '' HUP INT TERM PIPE
mkdir -p "$_af_root/run"
_af_log="$_af_root/run/cambox-autofocus-deploy.$$.log"
exec > >(tee -p -a "$_af_log") 2> >(tee -p -a "$_af_log" >&2)
_af_load="$(systemctl show -p LoadState --value autofocus 2>/dev/null || true)"
if [ "$_af_load" = loaded ]; then
    systemctl stop autofocus || { echo "FAIL: [issue 1634] systemctl stop autofocus failed; nothing was changed" >&2; exit 1; }
fi
if [ "$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")" = ro ]; then
    if ! mount -o remount,rw /; then
        echo "FAIL: [issue 1634] the rw remount was refused; nothing was changed" >&2
        if [ "$_af_load" = loaded ]; then systemctl start autofocus; fi
        exit 1
    fi
fi
_af_rc=0
{ autofocus_install_files "$_af_stage" "$_af_root" && systemctl enable autofocus; } </dev/null || _af_rc=$?
PROG
    ro_window_close_cmds "issue 1634" "\$(hostname)" "autofocus was NOT started." \
        "find the writer above, stop it, remount ro until findmnt reads ro, then re-run scripts/cambox-autofocus-deploy.sh"
    cat <<'PROG'
systemctl daemon-reload || { echo "FAIL: [issue 1634] systemctl daemon-reload failed after the ro close; autofocus was NOT started" >&2; exit 1; }
if [ "$_af_rc" != 0 ] && [ "$_af_load" != loaded ]; then
    echo "FAIL: [issue 1634] the first install failed (rc=$_af_rc, the line above); the root is read-only again" >&2
    exit 1
fi
systemctl start autofocus || { echo "FAIL: [issue 1634] systemctl start autofocus failed (journalctl -u autofocus)" >&2; exit 1; }
if [ "$_af_rc" != 0 ]; then
    echo "FAIL: [issue 1634] the install failed (rc=$_af_rc, the line above); the root is read-only again and autofocus was started on what is installed" >&2
    exit 1
fi
echo "OK: [issue 1634] autofocus installed, the root read-only ($_row_opts), the service started"
}
_af_main </dev/null
PROG
}
