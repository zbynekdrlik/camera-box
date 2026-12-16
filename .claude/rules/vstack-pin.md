---
paths:
  - "scripts/vstack-release.pin"
  - "scripts/capture-release.pin"
  - "tests/vstack_pin_1487.rs"
  - "tests/support/vstack.rs"
  - "tests/support/capture_tools.rs"
  - "tests/python/vstack_src.py"
  - "Cargo.toml"
  - ".github/workflows/linux-genlock.yml"
---

# The two vstack pins and the tests that read them (issues 1487 + 1599)

`zbynekdrlik/vstack` owns the capture program with its measuring tools (`cambox/`), the JPEG XS link,
the rig primitives, the QPSK marker protocol, the burn geometry and the capture / NDI crates. A
`vstack:<path>` in this repo's prose is that path in vstack.

- **Two pins, two jobs:**
  - `scripts/capture-release.pin` = the RELEASE the rig runs (`capture-pinned-release.md`). The root
    `Cargo.toml` repeats its tag on the dev-dependency `camera-box`, so every parity test compares our
    files with the deployed program.
  - `scripts/vstack-release.pin` = the checkout linux-genlock builds `libjxs_recv_ffi.a` from for the
    strih OBS. The dev-dependency `rig-core` repeats its tag only to have that checkout on disk
    (the FFI headers our vendored plugin includes).
  - `tests/vstack_pin_1487.rs` fails until each pin, its tag in `Cargo.toml` and the lock agree.
- **To bump:** edit the pin file and its tag in `Cargo.toml`, `cargo update -p <that crate>`, run the
  suite. A new `vstack-release.pin` triggers linux-genlock; a new capture pin needs a full-path E2E.
- **The root package is test-only** (`camera-box-rig-tests`): no library, no program, no feature. A
  test says `camera_box::` for the pinned crate.
- **Reading pinned source from a test:** `vstack::cambox("src/…")` / `vstack::read("av/…")`
  (`tests/support/vstack.rs`), `vstack_src.cambox(…)` / `.read(…)` (pytest): the capture pin. The FFI
  headers: `vstack::ffi_read(…)`. Both find cargo's git checkout by the commit. The python-tests job
  compiles nothing, so it runs `cargo fetch` first; a missing checkout fails, it never skips.
- **Running a measuring tool from a test:** `tests/support/capture_tools.rs` `tool("recording-verdict")`
  fetches and proves the pinned probe tools once into `target/capture-tools/`. Never a locally built one.
- **A script never reads the pinned source.** The rig host and the E2E job have no checkout. A number a
  script shares with the program is checked in here and held by a test: `scripts/av-gate-bounds.env`
  (the soak's bounds), `GENLOCK_N2_AGE_BASE_NS` in the vendored C (`scripts/genlock_n2_grid.py`).
- **Parity tests stay here:** vendored C, the dock and the script mirrors against the pinned crate.
  vstack's CI runs the same tests on a FROZEN copy of our files, so it cannot see a change made here. A
  vendored change and its Rust twin are a vstack release plus a pin bump here, in one change.
- **The program's own tests run in vstack's CI** (unit tests, benches, fixtures, coverage, mutation).
  Cargo refuses `-p` on a dependency.
- **linux-genlock builds `libjxs_recv_ffi.a` in a clone of the tag** and refuses a commit that differs
  from the pin. vstack's root carries the release profile (LTO, one codegen unit, strip) since v0.1.4.
- vdisplay has its OWN pin (`scripts/vdisplay-release.pin`, issue 1598, `.claude/rules/vdisplay-install.md`).
- **Vendored comments keep old paths** on purpose (`vendor/obs-studio`, `vendor/distroav`,
  `vendor/av-sync-dock`): editing them starts an OBS rebuild. So do the comments of the files installed
  on a box (a changed byte there is a drift until the next deploy). A bare `src/<x>.rs` there is
  `vstack:cambox/src/<x>.rs`. They go with the next real change of the file.

## Router entry (moved from CLAUDE.md, issue 1552)

- Pinned vstack tags (`scripts/capture-release.pin` = the deployed program and the parity tests, `scripts/vstack-release.pin` = the strih OBS's JPEG XS archive; `vstack:<path>` in prose; reading pinned source and running pinned tools from tests) -> `.claude/rules/vstack-pin.md` (auto-loads on its `paths:`)
