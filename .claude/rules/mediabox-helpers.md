---
paths:
  - "scripts/mediabox_helpers.py"
  - "scripts/mediabox_helper_refs.py"
  - "scripts/mediabox-helpers.txt"
  - "scripts/mediabox-helpers-boundary.txt"
  - "tests/python/test_mediabox_helpers_1599.py"
  - ".github/workflows/release.yml"
---

# The helper bundle for dcontroller (issue 1599, dcontroller issue 259 point 5)

Every tagged release carries `mediabox-helpers.tar.gz`, its `.sha256` and
`mediabox-helpers.manifest.json`. dcontroller's rig tree pins a tag + sha256 and unpacks it; nothing
there reads this checkout. The repo's relative paths are kept, the manifest is also inside the bundle
as `MEDIABOX-HELPERS.json`.

## When the closure test fails

1. `python3 scripts/mediabox_helpers.py check` names each problem.
2. A missing, extra or new file: write `python3 scripts/mediabox_helpers.py derive` into
   `scripts/mediabox-helpers.txt`. Never edit that list by hand; read the diff, a helper that suddenly
   drags in a provisioning tree usually wants a smaller source line instead.
3. Everything else is a row of `scripts/mediabox-helpers-boundary.txt` (its header explains the six
   kinds): a file name built at run time, a function that reads the repo through git, a default login.

- Box side = what the `box` globs reach. A new setup / install entry point needs a glob, else it counts
  as the rig's. Any other script at the top of `scripts/` is the rig's without a row.
- The scan reads text and errs towards more files. A file name in a comment, a message or a
  here-document is no reference; a name under a `$dir/` always is.
- A credential never gets a row: the build refuses it.

## Couplings the consumer must handle

- `scripts/lib/rig-lease.sh` is dcontroller's. `lib/rig-heartbeat.sh` sources it only when
  `rig_lease_refresh_if_mine` is not declared yet: source the client first.
  `bkshading-deploy-relay.sh` runs as a program and sources it by path: a client must lie there.
- `scripts/lib/strih-snv-deploy.sh` archives this repo with git, so it runs from a mediabox checkout.
- The manifest's `needs_a_checkout` helpers have one function each that reads this repo through git.

- A moved fleet pin (`capture-release.pin` and the others in the list) reaches dcontroller only with a
  tagged release: cut one when a pin moves on the fleet, else its gate compares with the old version.

## Build

`mediabox_helpers.py build --commit REV --out DIR [--tag vX.Y.Z]` reads the commit, never the working
tree: same commit, same bytes (gzip bytes can differ between zlib builds, so pin the published sha256,
never one built at home). release.yml runs it on ubuntu-22.04, Python 3.10: no newer syntax, stdlib only.
