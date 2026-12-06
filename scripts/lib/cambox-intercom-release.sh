# shellcheck shell=bash
#
# scripts/lib/cambox-intercom-release.sh -- issue 1566: the pinned intercom-cambox package (the
# shading-release.sh pattern). SOURCE-ONLY (no shebang, no strict mode of its own).
#
# The intercom project (zbynekdrlik/intercom) builds and releases it; camera-box only pins and fetches
# it. NEITHER file below exists yet, and without one everything here refuses. There is no default,
# no "latest" and no other build. Both files are strict: each key exactly once, no other line except
# comments.
#
#   scripts/cambox-intercom-release.pin     the fleet's release:
#       INTERCOM_CAMBOX_RELEASE_TAG      vX.Y.Z
#       INTERCOM_CAMBOX_RELEASE_SHA256   of the package
#   scripts/cambox-intercom-test-build.pin  a pre-release TEST build for ONE named camera (owner
#                                           30.11.2026). It is a file of its own, it can't hold a second
#                                           camera, and no other camera ever gets it:
#       INTERCOM_CAMBOX_TEST_CAMERA      one known camera
#       INTERCOM_CAMBOX_TEST_RUN_ID      the GitHub Actions run of the intercom repo
#       INTERCOM_CAMBOX_TEST_COMMIT      that run's exact 40-character source commit
#       INTERCOM_CAMBOX_TEST_SHA256      of the package
#
# Stage 1 proves the PACKAGE. Unpacking it, and checking the program's --version (which carries the
# commit) against the pin, need the final package and are stage 2.
# Seams: CAMBOX_INTERCOM_RELEASE_URL = the download base (tests: file://), CAMBOX_INTERCOM_CACHE.

CAMBOX_INTERCOM_REPO="zbynekdrlik/intercom"
CAMBOX_INTERCOM_ASSET="intercom-cambox-linux-amd64.tar.gz"
CAMBOX_INTERCOM_RELEASE_PIN="scripts/cambox-intercom-release.pin"
CAMBOX_INTERCOM_TEST_PIN="scripts/cambox-intercom-test-build.pin"

if ! declare -F _cambox_intercom_known >/dev/null; then
  # shellcheck source=scripts/lib/cambox-intercom.sh
  . "${BASH_SOURCE[0]%/*}/cambox-intercom.sh"
fi

_cambox_intercom_pin_err() { echo "cambox-intercom-release: $* (issue 1566)" >&2; }

# _cambox_intercom_pin_read FILE KEY... -> the values in the order of the KEYs, one per line; rc 1 +
# the reason when the file is unreadable, or any key is missing, doubled, empty or unknown.
_cambox_intercom_pin_read() {
  local file="$1" text line key known k
  shift
  local -A got=()
  text="$(cat -- "$file" 2>/dev/null)" || { _cambox_intercom_pin_err "${file} is unreadable"; return 1; }
  while IFS= read -r line; do
    case "$line" in "" | "#"*) continue ;; esac
    key="${line%%=*}" known=0
    for k in "$@"; do if [ "$k" = "$key" ]; then known=1; fi; done
    if [ "$known" = 0 ] || [ "$key" = "$line" ]; then _cambox_intercom_pin_err "${file} has an unknown line: ${line}"; return 1; fi
    if [ -n "${got[$key]+set}" ]; then _cambox_intercom_pin_err "${file} has ${key} twice"; return 1; fi
    got[$key]="${line#*=}"
  done <<<"$text"
  for key in "$@"; do
    if [ -z "${got[$key]:-}" ]; then _cambox_intercom_pin_err "${file} has no ${key}"; return 1; fi
  done
  for key in "$@"; do printf '%s\n' "${got[$key]}"; done
}

# cambox_intercom_release_pin ROOT -> `<tag> <sha256>`; rc 1 + the reason when there is no valid pin.
cambox_intercom_release_pin() {
  local file="${1:?tree required}/${CAMBOX_INTERCOM_RELEASE_PIN}" out v=()
  if [ ! -e "$file" ]; then
    _cambox_intercom_pin_err "no intercom-cambox release is pinned: ${CAMBOX_INTERCOM_RELEASE_PIN} does not exist. Nothing else may be installed"
    return 1
  fi
  out="$(_cambox_intercom_pin_read "$file" INTERCOM_CAMBOX_RELEASE_TAG INTERCOM_CAMBOX_RELEASE_SHA256)" || return 1
  mapfile -t v <<<"$out"
  if ! [[ "${v[0]}" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; then _cambox_intercom_pin_err "'${v[0]}' is no exact release tag (vX.Y.Z)"; return 1; fi
  if ! [[ "${v[1]}" =~ ^[0123456789abcdef]{64}$ ]]; then _cambox_intercom_pin_err "'${v[1]}' is no sha256"; return 1; fi
  printf '%s %s\n' "${v[0]}" "${v[1]}"
}

# cambox_intercom_test_build ROOT -> `<camera> <run id> <commit> <sha256>` of the declared test build.
# Nothing and rc 0 when none is declared; rc 1 + the reason when the declaration is not complete and exact.
cambox_intercom_test_build() {
  local file="${1:?tree required}/${CAMBOX_INTERCOM_TEST_PIN}" out known v=()
  [ -e "$file" ] || return 0
  out="$(_cambox_intercom_pin_read "$file" INTERCOM_CAMBOX_TEST_CAMERA INTERCOM_CAMBOX_TEST_RUN_ID \
    INTERCOM_CAMBOX_TEST_COMMIT INTERCOM_CAMBOX_TEST_SHA256)" || return 1
  mapfile -t v <<<"$out"
  known="$(_cambox_intercom_known)" || return 1
  if ! [[ "${v[0]}" =~ ^cam[0123456789]+$ ]]; then _cambox_intercom_pin_err "a test build is for exactly one camera, not '${v[0]}'"; return 1; fi
  case " $known " in *" ${v[0]} "*) ;; *) _cambox_intercom_pin_err "'${v[0]}' is no known camera"; return 1 ;; esac
  if ! [[ "${v[1]}" =~ ^[123456789][0123456789]*$ ]]; then _cambox_intercom_pin_err "'${v[1]}' is no GitHub run id"; return 1; fi
  if ! [[ "${v[2]}" =~ ^[0123456789abcdef]{40}$ ]]; then _cambox_intercom_pin_err "'${v[2]}' is no full source commit"; return 1; fi
  if ! [[ "${v[3]}" =~ ^[0123456789abcdef]{64}$ ]]; then _cambox_intercom_pin_err "'${v[3]}' is no sha256"; return 1; fi
  printf '%s %s %s %s\n' "${v[@]}"
}

# cambox_intercom_build_for ROOT CAMERA -> the ONE build CAMERA may get: `test <run id> <commit>
# <sha256>` for the test build's own camera, else `release <tag> <sha256>`. rc 1 + the reason otherwise,
# and for EVERY camera while both files exist.
cambox_intercom_build_for() {
  local root="${1:?tree required}" camera="${2:?camera required}" test pin known
  known="$(_cambox_intercom_known)" || return 1
  case " $known " in *" $camera "*) ;; *) _cambox_intercom_pin_err "'${camera}' is no known camera"; return 1 ;; esac
  test="$(cambox_intercom_test_build "$root")" || return 1
  if [ -n "$test" ] && [ -e "${root%/}/${CAMBOX_INTERCOM_RELEASE_PIN}" ]; then
    _cambox_intercom_pin_err "both a release pin and a TEST build declaration exist (${CAMBOX_INTERCOM_RELEASE_PIN}, ${CAMBOX_INTERCOM_TEST_PIN}): a TEST build never wins silently, remove one of them"
    return 1
  fi
  if [ -n "$test" ] && [ "${test%% *}" = "$camera" ]; then
    printf 'test %s\n' "${test#* }"
    return 0
  fi
  if ! pin="$(cambox_intercom_release_pin "$root")"; then
    if [ -n "$test" ]; then _cambox_intercom_pin_err "the declared TEST build is only for ${test%% *}, never for ${camera}"; fi
    return 1
  fi
  printf 'release %s\n' "$pin"
}

# cambox_intercom_test_note ROOT CAMERA -> one line when a TEST build is declared for CAMERA, for
# verify-device and the plan; nothing otherwise. rc 1 = a bad declaration.
cambox_intercom_test_note() {
  local test camera run commit sha
  test="$(cambox_intercom_test_build "${1:?tree required}")" || return 1
  read -r camera run commit sha <<<"$test" || true
  if [ -n "$test" ] && [ "$camera" = "${2-}" ]; then
    printf 'TEST BUILD declared for %s only, not a release: intercom run %s, commit %s, sha256 %s\n' "$camera" "$run" "$commit" "$sha"
  fi
}

_cambox_intercom_file_sha() {
  local s
  s="$(sha256sum "$1" 2>/dev/null)" || return 0
  printf '%s\n' "${s%% *}"
}

# cambox_intercom_fetch ROOT CAMERA -> the path of CAMERA's proved package (rc 0); rc 1 + the reason,
# and nothing unproved is kept. A release must match the pin AND its own .sha256. A test build must
# match its sha256, and its run must be a successful run of exactly the declared commit; the cache
# directory carries the run and the commit, so another declaration never reuses it.
cambox_intercom_fetch() {
  local root="${1:?tree required}" build kind a b c dir file url want tmp said got found=()
  build="$(cambox_intercom_build_for "$root" "${2:?camera required}")" || return 1
  read -r kind a b c <<<"$build"
  dir="${CAMBOX_INTERCOM_CACHE:-${root%/}/intercom-cambox-release}"
  if [ "$kind" = test ]; then dir="${dir}/test-${a}-${b}" want="$c"; else dir="${dir}/${a}" want="$b"; fi
  file="${dir}/${CAMBOX_INTERCOM_ASSET}"
  if [ "$(_cambox_intercom_file_sha "$file")" = "$want" ]; then printf '%s\n' "$file"; return 0; fi
  mkdir -p "$dir" && tmp="$(mktemp -d "${dir}/.fetch.XXXXXX")" || { _cambox_intercom_pin_err "cannot use ${dir}"; return 1; }
  if [ "$kind" = test ]; then
    said="$(gh run view "$a" -R "$CAMBOX_INTERCOM_REPO" --json headSha,status,conclusion \
      --jq '.headSha + " " + .status + " " + .conclusion' 2>/dev/null)" || said=""
    if [ "$said" != "${b} completed success" ]; then
      rm -rf "$tmp"
      _cambox_intercom_pin_err "run ${a} reads '${said:-nothing}', not a successful run of the declared commit ${b}"
      return 1
    fi
    if ! gh run download "$a" -R "$CAMBOX_INTERCOM_REPO" -D "$tmp/run" >/dev/null 2>&1; then
      rm -rf "$tmp"; _cambox_intercom_pin_err "cannot download run ${a}: never another build"; return 1
    fi
    mapfile -t found < <(find "$tmp/run" -type f -name "$CAMBOX_INTERCOM_ASSET")
    if [ "${#found[@]}" != 1 ]; then
      rm -rf "$tmp"; _cambox_intercom_pin_err "run ${a} holds ${#found[@]} files named ${CAMBOX_INTERCOM_ASSET}, not one"; return 1
    fi
    said="$want"
  else
    url="${CAMBOX_INTERCOM_RELEASE_URL:-https://github.com/${CAMBOX_INTERCOM_REPO}/releases/download}/${a}/${CAMBOX_INTERCOM_ASSET}"
    found=("$tmp/package")
    if ! curl -fsSL --max-time 180 -o "${found[0]}" "$url" || ! said="$(curl -fsSL --max-time 30 "${url}.sha256")"; then
      rm -rf "$tmp"; _cambox_intercom_pin_err "cannot fetch ${url} (+ .sha256): never another build"; return 1
    fi
    said="${said%% *}"
  fi
  got="$(_cambox_intercom_file_sha "${found[0]}")"
  if [ "$got" != "$want" ] || [ "$said" != "$want" ]; then
    rm -rf "$tmp"
    _cambox_intercom_pin_err "the ${kind} package (${a}) has sha256 ${got:-unreadable}, its own .sha256 says ${said:-nothing}, the declaration says ${want}"
    return 1
  fi
  if ! mv -f "${found[0]}" "$file"; then rm -rf "$tmp"; _cambox_intercom_pin_err "cannot keep ${file}"; return 1; fi
  rm -rf "$tmp"
  printf '%s\n' "$file"
}
