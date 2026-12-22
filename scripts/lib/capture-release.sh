# shellcheck shell=bash
# airuleset:script-ok source-only lib (no top-level set -euo pipefail: it is sourced into callers that
# run under their own errexit, e.g. recording-e2e.sh through the two [0/8] align libs).
#
# scripts/lib/capture-release.sh -- issue 1599: the pinned vstack release of the capture program
# (`vcapture`) and its measuring tools. vstack develops and builds them (vstack issue 72); this repo
# only pins (scripts/capture-release.pin), fetches and installs them. CI's `build` and `windows-probe`
# jobs fetch here and publish the bytes as this run's artifacts, so every consumer keeps its artifact
# names. No "latest", no other build: a missing or malformed pin, a failed download, a wrong sha256 or
# a binary that names another version or commit is rc 1 + a named line on stderr, and no file is left.
#
# Seams: CAPTURE_RELEASE_PIN_FILE = another pin file; CAPTURE_RELEASE_URL = the download base (file://).

CAPTURE_RELEASE_BASE="https://github.com/zbynekdrlik/vstack/releases/download"
CAPTURE_RELEASE_PIN="scripts/capture-release.pin"
# every measuring tool the E2E and the rig scripts run: a release without one of them is refused
CAPTURE_PROBE_TOOLS="av-restart-sync-gate vcapture-probe frame-probe frozen-camera-gate
genlock-jitter-report jxs-recv-probe mv-fps-gate ndi-recv-probe obs-watchdog-gate
phase-sync-active-floor-gate phase-sync-gate recording-verdict render-budget-gate zero-loss-restart-gate"

_capture_err() { echo "capture-release: $* (issue 1599)" >&2; }

# capture_release_version_of_text PIN_TEXT -> the version (X.Y.Z) a pin file's TEXT names, or nothing.
capture_release_version_of_text() {
  local line v="" n=0
  while IFS= read -r line; do
    case "$line" in CAPTURE_RELEASE_TAG=*) v="${line#*=}" n=$((n + 1)) ;; esac
  done <<<"${1-}"
  [ "$n" = 1 ] && [[ "$v" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] || return 0
  printf '%s\n' "${v#v}"
}

# capture_release_expected_of_text PIN_TEXT -> the build (X.Y.Z+g<10 hex>) a pin file's TEXT names, or nothing.
capture_release_expected_of_text() {
  local v c
  v="$(capture_release_version_of_text "${1-}")"
  c="$(sed -n 's/^CAPTURE_RELEASE_COMMIT=//p' <<<"${1-}")"
  [ -n "$v" ] && [ "${#c}" = 40 ] && [[ "$c" =~ ^[0123456789abcdef]+$ ]] || return 0
  printf '%s+g%s\n' "$v" "${c:0:10}"
}

# _capture_field ROOT KEY HEXLEN -> KEY's value; rc 1 unless it is there exactly once and is HEXLEN hex.
_capture_field() {
  local file="${CAPTURE_RELEASE_PIN_FILE:-${1%/}/${CAPTURE_RELEASE_PIN}}" v
  v="$(sed -n "s/^${2}=//p" "$file" 2>/dev/null)" || v=""
  if [ "${#v}" != "$3" ] || [[ ! "$v" =~ ^[0123456789abcdef]+$ ]]; then
    _capture_err "no single ${2} (${3} hex) in ${file}"; return 1
  fi
  printf '%s\n' "$v"
}

# capture_release_version ROOT -> X.Y.Z; capture_release_commit ROOT -> the full commit. rc 1 = no pin.
capture_release_version() {
  local file="${CAPTURE_RELEASE_PIN_FILE:-${1%/}/${CAPTURE_RELEASE_PIN}}" v
  v="$(capture_release_version_of_text "$(cat -- "$file" 2>/dev/null || true)")"
  [ -n "$v" ] || { _capture_err "no single vX.Y.Z CAPTURE_RELEASE_TAG in ${file}"; return 1; }
  printf '%s\n' "$v"
}
capture_release_commit() { _capture_field "$1" CAPTURE_RELEASE_COMMIT 40; }

# capture_release_expected ROOT -> what the pinned binary's --version prints: X.Y.Z+g<10 hex>.
capture_release_expected() {
  local v c
  v="$(capture_release_version "$1")" && c="$(capture_release_commit "$1")" || return 1
  printf '%s+g%s\n' "$v" "${c:0:10}"
}

# capture_release_check_binary ROOT BINARY -> rc 0 when BINARY's --version is exactly the pinned build.
capture_release_check_binary() {
  local want got
  want="$(capture_release_expected "$1")" || return 1
  got="$("$2" --version 2>/dev/null | awk '{print $NF}' | head -n 1 || true)"
  if [ "$got" != "$want" ]; then
    _capture_err "${2##*/} reports ${got:-<unreadable>}, the pin is ${want}"; return 1
  fi
  printf '%s\n' "$got"
}

# _capture_get ROOT ASSET KEY FILE -> download ASSET to FILE and prove it against the pin's KEY.
_capture_get() {
  local ver want got url
  ver="$(capture_release_version "$1")" && want="$(_capture_field "$1" "$3" 64)" || return 1
  url="${CAPTURE_RELEASE_URL:-$CAPTURE_RELEASE_BASE}/v${ver}/${2}"
  if ! curl -fsSL --retry 3 --max-time 600 -o "$4" "$url"; then
    rm -f -- "$4"; _capture_err "cannot fetch ${url}: never another build"; return 1
  fi
  got="$(sha256sum "$4" 2>/dev/null | awk '{print $1}')" || got=""
  if [ "$got" != "$want" ]; then
    rm -f -- "$4"; _capture_err "${2} has sha256 ${got:-<none>}, the pin says ${want}"; return 1
  fi
}

# _capture_drop DIR TOOLS -> a refused release leaves none of its programs behind.
_capture_drop() { local t; for t in $2; do rm -f -- "${1}/${t}"; done; }

# capture_release_fetch ROOT linux|probe|windows DIR -> the proven programs in DIR:
#   linux    vcapture
#   probe    the measuring tools (frame-probe, recording-verdict, vcapture-probe, the gates)
#   windows  recording-verdict.exe, obs-watchdog-gate.exe, obs-self-heal-gate.exe
capture_release_fetch() {
  local root="$1" kind="$2" dir="$3" asset key tmp tool tools=vcapture exe
  mkdir -p "$dir" || return 1
  case "$kind" in
    linux) asset=vcapture-linux-amd64.tar.gz key=CAPTURE_LINUX_SHA256 ;;
    probe) asset=vcapture-probe-tools-linux-amd64.tar.gz key=CAPTURE_PROBE_SHA256 tools="$CAPTURE_PROBE_TOOLS" ;;
    windows)
      _capture_get "$root" recording-verdict.exe CAPTURE_VERDICT_EXE_SHA256 "$dir/recording-verdict.exe" &&
        _capture_get "$root" obs-watchdog-gate.exe CAPTURE_WATCHDOG_EXE_SHA256 "$dir/obs-watchdog-gate.exe" &&
        _capture_get "$root" obs-self-heal-gate.exe CAPTURE_SELF_HEAL_EXE_SHA256 "$dir/obs-self-heal-gate.exe" && return 0
      for exe in recording-verdict obs-watchdog-gate obs-self-heal-gate; do rm -f -- "$dir/$exe.exe"; done
      return 1
      ;;
    *) _capture_err "unknown set '${kind}' (linux | probe | windows)"; return 1 ;;
  esac
  tmp="$(mktemp -d)" || return 1
  if ! _capture_get "$root" "$asset" "$key" "$tmp/$asset" || ! tar -xzf "$tmp/$asset" -C "$dir"; then
    rm -rf -- "$tmp"; return 1
  fi
  rm -rf -- "$tmp"
  for tool in $tools; do
    [ -x "$dir/$tool" ] || { _capture_err "${asset} has no program ${tool}"; _capture_drop "$dir" "$tools"; return 1; }
    # a camera program built without the codec runs, but its JPEG XS link stays off (issue 1387)
    case "$tool" in
      vcapture*)
        grep -qa svt_jpeg_xs_encoder "$dir/$tool" ||
          { _capture_err "${tool} has no JPEG XS encoder"; _capture_drop "$dir" "$tools"; return 1; }
        ;;
    esac
  done
}
