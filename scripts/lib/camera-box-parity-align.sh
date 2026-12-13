#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; sourced into a caller that owns its own
# shell options) -- mirrors the scripts/lib/cbox-burn-log-persist.sh / cambox-offline-ack.sh
# convention (no top-level `set -euo pipefail`: a sourced lib must never mutate the caller's opts).
#
# scripts/lib/camera-box-parity-align.sh -- pre-gate auto-align of the active cam fleet to THIS
# run's candidate camera-box build, so the [0/8] camera-box version-parity gate's existing
# --candidate-pin accept passes WITHOUT a manual deploy-fleet on the version-parity treadmill
# (issue 1202).
#
# WHY (root cause). camera-box-version-gate.sh (#875/#1136) reads each active box's
# /usr/local/bin/camera-box --version and PINS it to origin/main, with a --candidate-pin ACCEPT
# that passes only when the whole active fleet is uniformly on THIS run's candidate build. During
# active dev, origin/main lags dev by dozens of builds (live killed run 32883434208: pin dev.481,
# fleet cam3 dev.550, candidate dev.551), so the candidate-pin accept is the only passing path --
# but each dev commit bumps the candidate, leaving the fleet one build behind (candidate-1).
# recording-e2e.sh [2/8]/[2b/8] DO scp the candidate binary to each box, but only to a transient
# /tmp/camera-box-burn-* path run via systemd-run -- they never write /usr/local/bin/camera-box
# (what the gate reads) and run AFTER the [0/8] gate. So the gate refuses every run until a manual
# deploy-fleet. This lib closes the ORDER gap: BEFORE the gate, when the fleet is uniformly on ONE
# stale build != candidate, it deploys the candidate to /usr/local/bin/camera-box fleet-wide (via
# the existing deploy-fleet.sh), so the gate's own candidate-pin accept then passes.
#
# MIXED-FLEET PROTECTION IS PRESERVED. Only the ALIGN verdict (every active box read AND uniform on
# ONE version != candidate) authorises a deploy. Versions differing BETWEEN boxes (MIXED) or any
# unread box (UNKNOWN) -> NO deploy -> the UNTOUCHED gate refuses exactly as before. So the align is
# a best-effort pre-step; the version-parity gate stays the single authority.
_CBPA_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/cambox-offline-ack.sh
. "$_CBPA_HERE/cambox-offline-ack.sh"
# shellcheck source=scripts/lib/build-id.sh
. "$_CBPA_HERE/build-id.sh"
# shellcheck source=scripts/lib/ci-build-job-run.sh
. "$_CBPA_HERE/ci-build-job-run.sh"

# --- PURE decision (no network, no SSH -- unit-tested by sourcing this file) -------------------

# cambox_align_action CANDIDATE ENTRY... -> prints ONE verdict word and returns 0. ENTRY is
# "name=version" (version may be empty -- an unread box). Consults CAMBOX_OFFLINE_ACK
# (cambox_offline_ack_is_acked) exactly as the gate does: an acked-offline box is EXCLUDED from the
# decision. Verdicts:
#   NOCANDIDATE  candidate empty                     -> no align; the gate decides
#   UNKNOWN      >=1 active box unread (empty version)-> no align, fail closed (a deploy would
#                                                        target an unreachable box); the gate=11
#   NOACTIVE     no active (non-acked) box remained   -> nothing to align; the gate vacuous-passes
#   MIXED        active boxes DISAGREE                 -> no align (mixed protection); the gate=20
#   OK           every active box already == candidate -> no align; the gate passes via candidate-pin
#   ALIGN        every active box read AND uniform on ONE version != candidate -> deploy the candidate
# UNKNOWN takes precedence over MIXED (an unread box is never safely aligned regardless).
cambox_align_action() {
  local candidate="$1"
  shift
  if [ -z "$candidate" ]; then
    printf 'NOCANDIDATE\n'
    return 0
  fi
  local entry name version first="" have_first=0 uniform=1 any=0 unknown=0
  for entry in "$@"; do
    name="${entry%%=*}"
    version="${entry#*=}"
    if cambox_offline_ack_is_acked "$name"; then
      continue
    fi
    if [ -z "$version" ]; then
      unknown=1
      continue
    fi
    any=1
    if [ "$have_first" -eq 0 ]; then
      first="$version"
      have_first=1
    elif [ "$version" != "$first" ]; then
      uniform=0
    fi
  done
  if [ "$unknown" -eq 1 ]; then
    printf 'UNKNOWN\n'
    return 0
  fi
  if [ "$any" -eq 0 ]; then
    printf 'NOACTIVE\n'
    return 0
  fi
  if [ "$uniform" -eq 0 ]; then
    printf 'MIXED\n'
    return 0
  fi
  if [ "$first" = "$candidate" ]; then
    printf 'OK\n'
    return 0
  fi
  printf 'ALIGN\n'
  return 0
}

# cambox_align_version_from_output TEXT -> the camera-box version in TEXT (raw `camera-box
# --version` stdout). LAST match wins (defensive against a leading SSH banner), "" if none.
# DELIBERATE byte-for-byte copy of camera-box-version-gate.sh's camera_box_version_from_version_output
# (and cambox_align_candidate_version mirrors its camera_box_version_from_cargo_toml): the align +
# the gate MUST parse identically, but this lib must NOT `source` the gate -- the gate has a top-level
# `set -euo pipefail` that would leak into recording-e2e.sh (violating the source-only-lib convention).
# The copy is the intentional trade-off; a shared set-e-free parser lib both could source would avoid
# the drift risk if these ever diverge.
cambox_align_version_from_output() {
  local text="$1"
  printf '%s\n' "$text" \
    | grep -oE 'camera-box [0-9]+\.[0-9]+\.[0-9]+(-[.A-Za-z0-9]+)?' \
    | tail -1 \
    | sed 's/^camera-box //' || true
}

# cambox_align_candidate_version -> THIS run's candidate camera-box version = the [workspace.package]
# version in Cargo.toml (the SAME value recording-e2e.sh passes to the gate as --candidate-pin).
# Override for tests via CAMBOX_ALIGN_CANDIDATE / CAMBOX_ALIGN_CARGO_TOML. "" if unresolvable
# (the orchestrator then no-ops with NOCANDIDATE; never a silent wrong align).
cambox_align_candidate_version() {
  if [ -n "${CAMBOX_ALIGN_CANDIDATE:-}" ]; then
    printf '%s' "$CAMBOX_ALIGN_CANDIDATE"
    return 0
  fi
  local cargo="${CAMBOX_ALIGN_CARGO_TOML:-$_CBPA_HERE/../../Cargo.toml}"
  [ -f "$cargo" ] || {
    printf ''
    return 0
  }
  grep -m1 -oE '^version = "[^"]+"' "$cargo" 2>/dev/null \
    | sed -E 's/^version = "([^"]+)"$/\1/' || true
}

# cambox_align_candidate_sha -> THIS run's candidate commit SHA -- used to scope the ci.yml
# artifact resolution to the CANDIDATE'S OWN commit (issue 1244). WHY: "newest successful ci.yml
# run on branch dev" (the resolution this replaces) was PROVEN non-deterministic *inside the E2E
# job's own runner environment* (self-hosted runner, GITHUB_TOKEN) -- live runs 33400360170 and
# 33425283884 both resolved a PREHISTORIC build (dev.428/dev.439) while the real newest build
# (dev.591/dev.594) was already published; the identical query from an interactive shell (a
# different token) resolved correctly, so the anomaly is runner-environment/token-scoped, not a
# logic bug in the query shape. Resolving BY COMMIT sidesteps it entirely: every successful ci.yml
# run for a given commit builds the SAME source (a `gh run rerun` of an already-successful run can
# produce more than one successful run sharing that commit's headSha, but they are byte-identical
# builds), so "which run is newest" stops being a question whose answer can differ in substance.
#
# Override for tests via CAMBOX_ALIGN_CANDIDATE_SHA. Falls back to $GITHUB_SHA -- but on a
# `pull_request`-triggered workflow, $GITHUB_SHA is the SYNTHETIC merge commit
# (refs/pull/N/merge), NOT the PR's head commit, and ci.yml (push:[dev,main] only) never builds a
# run for that merge sha -- so a `pull_request` CALLER MUST set CAMBOX_ALIGN_CANDIDATE_SHA
# EXPLICITLY (see full-path-e2e.yml's recording step, which wires
# `github.event.pull_request.head.sha` -- the SAME value the sibling #703 fetch step already
# uses). The bare $GITHUB_SHA fallback below is only correct for a `push`/`workflow_dispatch`
# checkout, where $GITHUB_SHA already IS the real candidate commit. Final fallback: `git rev-parse
# HEAD` in this lib's own checkout (the harness always runs from a real clone). "" if unresolvable
# (the caller then refuses cleanly; never a silent wrong sha).
cambox_align_candidate_sha() {
  if [ -n "${CAMBOX_ALIGN_CANDIDATE_SHA:-}" ]; then
    printf '%s' "$CAMBOX_ALIGN_CANDIDATE_SHA"
    return 0
  fi
  if [ -n "${GITHUB_SHA:-}" ]; then
    printf '%s' "$GITHUB_SHA"
    return 0
  fi
  git -C "$_CBPA_HERE" rev-parse HEAD 2>/dev/null || printf ''
}

# --- impure read + deploy (not unit-tested for their SSH/deploy side; the orchestrator IS exercised
# end-to-end via the CAMERA_BOX_VERSION_GATE_VERSION_<NAME> read seam + CAMBOX_ALIGN_DEPLOY_CMD) ---

# cambox_align_read_version NAME TARGET -> the box's /usr/local/bin/camera-box version, over SSH via
# the ABSOLUTE binary path. "" if unreachable/absent (UNKNOWN downstream, never guessed). Overridable
# per-node for tests/offline via the SAME seam the gate uses -- CAMERA_BOX_VERSION_GATE_VERSION_<NAME>
# (NAME uppercased, "-" -> "_") pointing at a file holding raw `camera-box --version` output -- so a
# test drives the align and the gate identically.
cambox_align_read_version() {
  local name="$1" target="${2:-}" var
  var="CAMERA_BOX_VERSION_GATE_VERSION_$(printf '%s' "$name" | tr '[:lower:]-' '[:upper:]_')"
  if [ -n "${!var:-}" ]; then
    cambox_align_version_from_output "$(cat "${!var}" 2>/dev/null || true)"
    return 0
  fi
  [ -n "$target" ] || {
    printf ''
    return 0
  }
  cambox_align_version_from_output "$(sshpass -p "${CAM_PW:-${CAMERA_BOX_VERSION_GATE_SSH_PASS:-newlevel}}" ssh \
    -o StrictHostKeyChecking=no -o BatchMode=no \
    -o "ConnectTimeout=${CAMERA_BOX_VERSION_GATE_SSH_TIMEOUT:-8}" \
    "$target" '/usr/local/bin/camera-box --version' 2>/dev/null || true)"
}

# cambox_align_binary_version BIN -> the camera-box version a binary reports (`BIN --version` last
# field), mirroring deploy-fleet.sh's own NEW_VER read, "" if unreadable. Pure over the given file.
cambox_align_binary_version() {
  local bin="$1"
  "$bin" --version 2>/dev/null | awk '{print $NF}' | head -1 || true
}

# cambox_align_deploy CANDIDATE NAMES -> deploy the CANDIDATE camera-box build to /usr/local/bin/
# camera-box across the space-separated cam NAMES, via the existing deploy-fleet.sh (its full
# stop->rw->scp->byte-verify->start->version-verify->genlock-emit cycle; it REFUSES on any mismatch).
# Returns deploy-fleet's exit (0 = deployed + verified).
#
# BINARY SOURCE (issue 1202 review fix, resolution made commit-scoped by issue 1244): the CLEAN
# `camera-box-linux-amd64` CI artifact for the candidate, downloaded from the ONE successful ci.yml
# run for the candidate's OWN commit sha (cambox_align_candidate_sha) -- never "newest on branch",
# which resolved a PREHISTORIC run inside the E2E job's own runner environment (see
# cambox_align_candidate_sha's header for the full incident). This binary EXISTS at [0/8] (ci.yml
# built it on the dev push that produced the candidate), whereas the harness's own
# $PROBE_BIN_DIR/camera-box is not built until [1/8] -- AFTER this align -- so sourcing it here
# would deploy a STALE (previous-candidate) build or none (the original review 🔴). Deploying the
# CLEAN artifact is also the architecturally-correct production binary (not the probe-featured
# one). A hard version GUARD stays: if the resolved build != the candidate, NOT deployed -- never
# ship a stale build to "align" (the gate then refuses; it self-heals once ci.yml publishes the
# candidate). Best-effort: any resolve/download/gh failure -> return non-zero, the gate below
# decides. NO fallback to a branch-based query when --commit finds nothing (issue 1244 is
# explicit: that would silently reopen the exact non-determinism this fix removes) -- "no run for
# this commit" means "candidate's own ci.yml not published yet", the existing refuse/self-heal
# path, unchanged.
#
# Test seams: CAMBOX_ALIGN_DEPLOY_CMD (full override; run instead of the real deploy, with CAMERA_SET
# / CAMBOX_ALIGN_CANDIDATE exported); CAMBOX_ALIGN_CANDIDATE_BIN (a pre-fetched binary path, skips the
# gh download); CAMBOX_ALIGN_DEPLOY_FLEET (deploy-fleet.sh path; default the real sibling script);
# CAMBOX_ALIGN_REPO (artifact source repo, default zbynekdrlik/camera-box); CAMBOX_ALIGN_CANDIDATE_SHA
# (candidate commit sha override -- see cambox_align_candidate_sha).
cambox_align_deploy() {
  local candidate="$1" names="$2"
  if [ -n "${CAMBOX_ALIGN_DEPLOY_CMD:-}" ]; then
    CAMERA_SET="$names" CAMBOX_ALIGN_CANDIDATE="$candidate" bash -c "$CAMBOX_ALIGN_DEPLOY_CMD"
    return $?
  fi
  local deploy_fleet="${CAMBOX_ALIGN_DEPLOY_FLEET:-$_CBPA_HERE/../deploy-fleet.sh}"
  local bin="${CAMBOX_ALIGN_CANDIDATE_BIN:-}" dist=""
  if [ -z "$bin" ]; then
    command -v gh >/dev/null 2>&1 || {
      echo "[0/8] camera-box parity auto-align (#1202): gh CLI unavailable -- cannot source the candidate camera-box artifact; the gate below decides." >&2
      return 1
    }
    local repo="${CAMBOX_ALIGN_REPO:-${REPO:-zbynekdrlik/camera-box}}"
    local sha
    sha="$(cambox_align_candidate_sha)"
    if [ -z "$sha" ]; then
      echo "[0/8] camera-box parity auto-align (#1244): candidate commit sha unresolvable (no CAMBOX_ALIGN_CANDIDATE_SHA/GITHUB_SHA, and 'git rev-parse HEAD' failed) -- cannot source the candidate camera-box-linux-amd64 by commit; the gate below decides." >&2
      return 1
    fi
    local run_id
    run_id="$(ci_build_job_run_id "$repo" "$sha")"
    if [ -z "$run_id" ]; then
      echo "[0/8] camera-box parity auto-align (#1244): the candidate's own ci.yml build for commit ${sha} is not published yet (the Build job of the ci.yml run for that commit has not succeeded, issue 1387) -- the gate below decides." >&2
      return 1
    fi
    dist="$(mktemp -d)"
    if ! gh run download "$run_id" --repo "$repo" -n camera-box-linux-amd64 --dir "$dist" >/dev/null 2>&1; then
      echo "[0/8] camera-box parity auto-align (#1202): could not download camera-box-linux-amd64 from ci.yml run $run_id; the gate below decides." >&2
      rm -rf "$dist"
      return 1
    fi
    bin="$dist/camera-box"
  fi
  if [ ! -f "$bin" ]; then
    echo "[0/8] camera-box parity auto-align (#1202): candidate camera-box artifact missing ('$bin'); the gate below decides." >&2
    [ -n "$dist" ] && rm -rf "$dist"
    return 1
  fi
  chmod +x "$bin" 2>/dev/null || true
  local ver
  ver="$(cambox_align_binary_version "$bin")"
  # issue 1593: the build reads `X.Y.Z+g<commit>`: the release part must be the candidate AND the build
  # the candidate commit (build_id_matches_candidate, scripts/lib/build-id.sh).
  if ! build_id_matches_candidate "$ver" "$candidate" "$(cambox_align_candidate_sha)"; then
    echo "[0/8] camera-box parity auto-align (#1244): the commit-resolved ci.yml build reports version ${ver:-<unreadable>}, not the candidate ${candidate} -- NOT deploying a stale/mismatched build (belt-and-braces guard; the gate refuses and self-heals once the candidate's own ci.yml build is confirmed)." >&2
    [ -n "$dist" ] && rm -rf "$dist"
    return 1
  fi
  local rc=0
  # issue 1452: camera-box ONLY (--no-relay). This align runs inside an E2E that holds the rig lease
  # and is about to pause the relay on the measurement boxes; its one job is the camera-box parity the
  # gate below grades. The relay rides the post-merge fleet deploy (deploy-fleet.sh's default).
  CAMERA_SET="$names" SSH_PASS="${CAM_PW:-newlevel}" \
    "$deploy_fleet" --binary "$bin" --no-relay || rc=$?
  [ -n "$dist" ] && rm -rf "$dist"
  return "$rc"
}

# cambox_parity_align_before_gate NODE_LIST -> the orchestrator recording-e2e.sh calls right before
# the [0/8] camera-box version-parity gate. NODE_LIST is the SAME space-separated "name=user@target"
# string it passes to the gate as --linux. Reads each box's version, decides via cambox_align_action
# against the Cargo.toml candidate, and on ALIGN deploys the candidate + logs. ALWAYS returns 0 --
# the version-parity gate that runs immediately after is the authority (a failed/partial align just
# leaves the gate to REFUSE loudly, unchanged). SKIPPED under the --no-main-pin operator soak (the
# gate is in relative-parity mode; never auto-realign over a build an operator deliberately deployed).
cambox_parity_align_before_gate() {
  local node_list="${1:-}"
  if [ "${CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN:-0}" = "1" ]; then
    echo "[0/8] camera-box parity auto-align (#1202): SKIPPED -- --no-main-pin operator soak (gate in relative-parity mode; never auto-realign over a deliberately-deployed build)."
    return 0
  fi
  local candidate
  candidate="$(cambox_align_candidate_version)"
  local -a entries=() names=()
  local pair name target version
  # NODE_LIST is intentionally word-split into "name=target" pairs (same shape + the same set -f
  # glob-guard idiom the gate uses on the identical split, camera-box-version-gate.sh).
  set -f
  # shellcheck disable=SC2086
  for pair in $node_list; do
    name="${pair%%=*}"
    target="${pair#*=}"
    version="$(cambox_align_read_version "$name" "$target")"
    # entries feed the DECISION (cambox_align_action skips acked boxes itself).
    entries+=("${name}=${version}")
    # names feed the DEPLOY scope -> exclude acked-offline boxes here too (issue 1202 review 🟡:
    # deploy-fleet.sh does NOT consult CAMBOX_OFFLINE_ACK, so an acked box must never enter the
    # deploy CAMERA_SET -- mirror the decision + the gate, cambox-offline-ack.sh).
    cambox_offline_ack_is_acked "$name" && continue
    names+=("$name")
  done
  set +f
  if [ "${#entries[@]}" -eq 0 ]; then
    echo "[0/8] camera-box parity auto-align (#1202): no cam nodes in the list -- nothing to align; the gate below decides."
    return 0
  fi
  local action
  action="$(cambox_align_action "$candidate" "${entries[@]}")"
  case "$action" in
    ALIGN)
      echo "[0/8] camera-box parity auto-align (#1202): active fleet uniformly on a stale build, candidate ${candidate} -- deploying the candidate to /usr/local/bin/camera-box before the gate (${names[*]})."
      if cambox_align_deploy "$candidate" "${names[*]}"; then
        echo "[0/8] camera-box parity auto-align (#1202): deploy complete -- the version-parity gate below now sees the fleet on ${candidate}."
      else
        echo "[0/8] camera-box parity auto-align (#1202): WARNING -- deploy did NOT complete cleanly; the version-parity gate below is the authority and will REFUSE if the fleet is not on ${candidate}." >&2
      fi
      ;;
    OK)
      echo "[0/8] camera-box parity auto-align (#1202): active fleet already on the candidate ${candidate} -- no deploy."
      ;;
    MIXED | NOACTIVE)
      echo "[0/8] camera-box parity auto-align (#1202): no auto-align (${action}) -- versions differ BETWEEN boxes or no active box remained; the version-parity gate below decides (mixed fleets stay REFUSED)."
      ;;
    UNKNOWN)
      echo "[0/8] camera-box parity auto-align (#1202): no auto-align -- a box's camera-box version is unread; the version-parity gate below fails CLOSED."
      ;;
    NOCANDIDATE)
      echo "[0/8] camera-box parity auto-align (#1202): no candidate version resolvable from Cargo.toml -- skipping align; the gate below decides." >&2
      ;;
  esac
  return 0
}
