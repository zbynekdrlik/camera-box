"""The sources of the OBS the rig runs: the pinned obs release, read from cargo's git checkout of its tag.

The same lookup as tests/support/obs_src.rs. Issue 1599: this repository has no copy of OBS. A cargo build or
`cargo fetch` puts the checkout on disk (ci.yml's python-tests job runs `cargo fetch`); a missing one fails
loudly, it never skips.
"""
import os
from pathlib import Path

_PIN = Path(__file__).resolve().parents[2] / "scripts" / "obs-release.pin"


def root():
    """`<cargo home>/git/checkouts/obs-<hash>/<short commit>/` of the pinned commit."""
    commit = next(line.split("=", 1)[1] for line in _PIN.read_text(encoding="utf-8").splitlines()
                  if line.startswith("OBS_RELEASE_COMMIT="))
    checkouts = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo") / "git" / "checkouts"
    for db in checkouts.glob("obs-*"):
        for co in db.iterdir():
            if commit.startswith(co.name) and (co / "vendor/obs-studio/libobs/obs.h").exists():
                return co
    raise AssertionError(f"no checkout of obs {commit} under {checkouts}: run `cargo fetch`")


def path(rel):
    """REL (`vendor/obs-studio/...`, `vendor/distroav/...`) in the pinned obs release."""
    return root() / rel
