---
paths:
  - "Cargo.toml"
  - ".github/workflows/ci.yml"
  - ".github/workflows/release.yml"
  - "scripts/lib/release-version.sh"
  - "scripts/camera-box-version-gate.sh"
  - "tests/release_versions_1476.rs"
---

# Real release versions: the tag + GitHub Release flow (issue 1476)

The scheme lives in the project CLAUDE.md, "Versions and releases": a clean X.Y.Z, dev above
main, a tag + Release per merge. This file holds the mechanics and the traps.

## The flow on a dev->main merge (ci.yml, main push only)

- `release-tag` needs lint/test/build/security/shellcheck, NOT deploy-fleet, so a rig that is away
  does not withhold the release.
  - It reads Cargo.toml and refuses an artifact that is not the pinned capture release (ubuntu-22.04 +
    `libasound2`: the binary links libasound only; `capture-pinned-release.md`).
  - It looks the tag up with `git ls-remote` (`^{}` for an annotated tag, else the plain ref).
  - `release_tag_decision` returns CREATE (push a lightweight `vX.Y.Z` on `GITHUB_SHA`), EXISTS (a
    re-run, publish again), or FAIL. FAIL covers a pre-release on main and a tag that names another
    commit, which means dev was not bumped. A release is never moved.
- `release` calls `./.github/workflows/release.yml` with `workflow_call`. **A tag pushed with the
  default GITHUB_TOKEN starts NO other workflow** (GitHub's anti-recursion rule), so release.yml's
  `push: tags` trigger never fires for it. The calling job must grant `permissions: contents: write`:
  a called workflow cannot exceed its caller's permissions.
- release.yml fetches the camera-box binary the tag's `scripts/capture-release.pin` names (issue 1599), the
  bytes the same main run deployed, and adds the systemd unit. `make_latest` is true only on the call
  path, so a re-issued older tag never takes Latest.
- **The binary names its build (issue 1593):** `camera-box --version` prints `X.Y.Z+g<10 hex>`, vstack's
  version and commit. Any check that reads `--version` compares the release part or the whole pinned
  build, never the string against this repo's version.
- softprops v2 on an existing release updates its assets. A failed publish is finished by
  re-running the same main run (EXISTS).

## Concurrency: a main run is never cancelled, and never dropped

- A cancelled job does not trip `failure()`, so `notify-on-failure` stays silent. A main run
  cancelled after its tag push leaves a tag with no release, and nobody hears about it.
- `cancel-in-progress: false` is not enough. **GitHub keeps only ONE pending run per concurrency
  group**, so a third quick merge still cancels the waiting second run. Each main run therefore has
  its own group (`format('-{0}', github.run_id)` appended for `refs/heads/main`). The fleet deploy
  keeps its own hardware-queue group (`loopback-e2e-hardware`).

## dev > main before the merge

`version-check` (dev pushes) runs `release_version_dev_check`. It fails unless dev carries a clean
X.Y.Z strictly above main's version, read with `git fetch --depth=1 origin main` + `git show
FETCH_HEAD:Cargo.toml`, and it names the bump to make. A push made right after a release merge,
before the bump, is meant to be red: bump first.

## The order rule

`scripts/lib/release-version.sh` `release_version_cmp` is semver with pre-release. A historical
`1.7.0-dev.N` sorts below `1.7.0`, so below every `1.8.x`. Every character set is spelled out
(`local LC_ALL=C`; a bracket range widens under en_US.UTF-8, and a lint test refuses one). The hub's
verify grade has a python twin of this rule (`strih-intercom-hub-unit.sh` `key()`): change both
together. The [0/8] gate's PIN-DRIFT row names the direction (OLDER/NEWER than main). The auto-align
still decides by equality.

## Versions and releases (issue 1476)

- **Every version is a clean semver `X.Y.Z`**, never a `-dev.N` suffix. The ONE version file is
  `[workspace.package] version` in the root `Cargo.toml` (every member is `version.workspace = true`).
- **The numbers say something since 2.0.0** (owner 24.12.2026, issue 1665): a fix raises the last number, a new
  function the middle one and sets the last to 0, a big rebuild the first. The first commit after each dev->main
  merge is the next patch (`2.0.0` -> `2.0.1`), so the gate stays green; the first new function of the round turns
  it into the next middle number (`2.1.0`). Several lanes in one round share the bump.
- **Every merge to main is a release:** ci.yml's `release-tag` job checks the
  artifact against the capture pin and pushes `vX.Y.Z` on the merge commit (re-run = OK, a tag on
  another commit = loud FAIL: dev was not bumped), then its `release` job calls
  `.github/workflows/release.yml` as a reusable workflow (a GITHUB_TOKEN tag push starts no
  workflow), which publishes the GitHub Release (tarball + sha256).
- **Order rule:** `scripts/lib/release-version.sh` (`release_version_cmp`, semver with
  pre-release): a historical `1.7.0-dev.N` on a box orders OLDER than every `1.8.x`, and the gate's
  PIN-DRIFT row says OLDER/NEWER than main. The [0/8] auto-align decides by equality: a uniform
  fleet on anything other than the candidate (a historical build included) is aligned.
- **dev > main is checked before the merge:** ci.yml's `version-check` (dev pushes) fails a dev
  version that is not a clean X.Y.Z strictly above main's and names the bump to make.
- Mechanics + traps (GITHUB_TOKEN tag pushes start no workflow, one pending run per concurrency
  group) → `.claude/rules/release-versions.md` (auto-loads on its `paths:`).
