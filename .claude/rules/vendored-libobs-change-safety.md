---
paths:
  - "vendor/obs-studio/libobs/obs-source.c"
  - "vendor/obs-studio/libobs/obs-video.c"
  - "vendor/obs-studio/libobs/obs-genlock-render-tick-pin.h"
  - "vendor/obs-studio/libobs/obs-internal.h"
  - "vendor/obs-studio/libobs/obs-display.c"
  - "vendor/obs-studio/libobs/graphics/graphics.c"
  - "vendor/obs-studio/libobs/graphics/graphics-internal.h"
  - "vendor/obs-studio/libobs/graphics/graphics-imports.c"
  - "vendor/obs-studio/libobs-opengl/gl-x11-egl.c"
  - "vendor/obs-studio/libobs-opengl/gl-wayland-egl.c"
  - "vendor/obs-studio/libobs-opengl/gl-subsystem.h"
  - "vendor/obs-studio/libobs-opengl/gl-subsystem.c"
  - "vendor/obs-studio/frontend/widgets/OBSProjector.cpp"
  - "tests/genlock_release_cadence.rs"
  - "tests/genlock_relock_selection_parity.rs"
  - "vendor/obs-studio/libobs/obs.c"
  - "vendor/obs-studio/libobs/obs.h"
  - "vendor/obs-studio/libobs/obs-canvas.c"
  - "vendor/obs-studio/libobs/obs-output.c"
  - "vendor/obs-studio/libobs/media-io/video-io.c"
  - "vendor/obs-studio/libobs/obs-display-budget.h"
  - "vendor/distroav/src/ndi-filter.cpp"
  - "tests/aux_sender_budget_879.rs"
  - "tests/drm_output_view_mv_budget_1346.rs"
  - "vendor/obs-studio/libobs/obs-drm-output-view.c"
  - "tests/aux_sender_teardown_ordering_877.rs"
  - "vendor/obs-studio/libobs/obs-audio.c"
  - "vendor/obs-studio/libobs/obs-genlock-mix-guard.h"
---

# Changing the genlock C in `libobs` — CI is its first compile, so buy verification back (#1003)

**Since issue 1505 (14.11.2026) camera-box has no Windows OBS build:** `windows-genlock.yml` /
`windows-genlock-fast.yml` and their pwsh anchor steps are retired (the Windows boxes deploy the
pinned obs release's Windows zip). Every "mirror it into both windows-genlock*.yml" / "both pwsh
gates" instruction below is history; only the Rust anchors in this repo remain.

The vendored C compiles only on CI, so CI is the first place a mistake surfaces. That is true of
the *whole* file. It is NOT true of the pieces you actually add, and
treating it as if it were is how a type error or a `printf` mismatch burns a CI cycle.

The full text of this rule is in `.claude/rules-reference/vendored-libobs-change-safety.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 14: Lift the new helpers into a standalone harness and really compile them
  - 34: Do the same for a `blog()` call you add or edit
  - 46: Lifting code that makes SYSCALLS (issue 1357, `tests/genlock_render_tick_pin_1357.rs`).
  - 54: Lifting a statement block from INSIDE a big function (issue 1367, audio-buffering floor).
- 69: Promote the harness to a committed gate when it checks a MIRROR
  - 79: Two properties to preserve if you touch it: the helpers it lifts must stay **contiguous** in `obs-source.c`, and the lift is by function…
  - 82: When the lifted helper has NO Rust consumer — make the gate STD-ONLY so it runs offline (issue 767)
- 106: A parity or mutation gate is a LIE until you watch it go red
  - 113: So: after writing any such gate, **mutate the thing under test and confirm the gate fails.** For nearest-neighbour selection specifically…
  - 119: A mutation that targets a bare expression can hit the DOC COMMENT, not the code, and read as a false "gate blind" (#1355).
  - 139: Adding an audit-line-ONLY observability field (no API consumer) is the minimal choice — do NOT grow `obs_genlock_stats` for it (#1355).
- 149: A release change that holds frames LONGER than the pin must re-budget the FIFO drop-cap (issue 1367 D1)
- 167: Adding REMEMBERED STATE: enumerate the invalidation seams before writing the tests
  - 174: The seam list for this file, learned the hard way:
  - 176: **all three** `free_async_cache(source);` call sites (the explicit flush, the overrun force-drain, AND the `async_texture_changed()`…
  - 178: `genlock_backward_regime_end()` — the wall clock moved, so every `wall - ts` age sampled before the correction is wrong by exactly the step;
  - 180: `obs_source_set_genlock_latency_ms()` when the value actually changes — the remembered state describes a hold that no longer exists.
  - 183: That last one was the critical review finding on #1003: a latency **decrease** left a stale anchor, so the relock selection shed nothing…
  - 190: Adding a NEW remembered-state field that clears at the SAME seams — put its clear AFTER `free_async_cache(source);`, never between it and…
- 207: Static anchors slice on expressions you are about to change
  - 215: Two habits that keep the anchors honest:
  - 217: Scope to the enclosing function, never a fixed byte window.
  - 220: Keep each anchor SHORT and wrap-independent.
  - 224: Until issue 1505, whatever you anchored in `tests/genlock_release_cadence.rs` was mirrored into **both** `windows-genlock.yml` and…
  - 231: Adding a SIBLING shed to the N==1 STEADY converge path: a SEPARATE `if (converge_eligible)` block, never an OR into the existing condition…
- 253: The source-rate multiple is measured from the STAMP GRID — and that can lie about arrival rate (#1042)
  - 271: Diagnosing a source's TRUE buffer-arrival rate when its stamps look coarse (the #1042 method):
- 285: Extracting a large inline block into its own static function (#1038)
- 318: Bringing an AUX ndi_filter path under a libobs decision, and lift-compiling a NEW EXPORT (#879)
  - 332: Budget-model render-order caveat — RESOLVED by issue 1063.
  - 346: Issue 1346 split the seam in two:
  - 355: Mutation proof for these lift tests:
  - 358: Audio is a separate filter callback:
  - 361: Lift-and-compile a NEW libobs EXPORT seam, not just a `static inline` helper.
  - 375: **Deploy coupling:** adding a NEW libobs EXPORT means the DistroAV plugin DLL now imports a symbol that only the rebuilt `obs64.dll`…
  - 380: Additive header helpers keep existing anchors safe.
- 387: Observing RED→GREEN on a source-anchor test (#1026)
- 409: The obs-websocket enum crash class: a borrowed `output->video`/state pointer outliving its owner (#793, #1026)
- 422: Aux ndi_filter TEARDOWN ordering + why "disable" never destroys a sender (#877)
- 450: Adding a per-display / per-present GL behavior WITHOUT touching the D3D11 (Windows) path (#1107)
  - 458: Store the property on the GL `struct gs_device` (gl-subsystem.h), defaulting the SAFE/old value: `device_create` uses `bzalloc`, so a…
  - 461: Expose a setter as a NEW backend export `device_present_set_vsync` in gl-subsystem.c (default visibility, like `device_create`).
  - 469: libobs side: a `bool` on `struct obs_display` + `obs_display_set_vsync()` (obs-display.c/obs.h); `render_display()` arms it each tick…
  - 475: Identifying "the program projector" — `render_divisor` is NOT the discriminator.
  - 487: Two live pre-deploy checks for any imag EGL vsync change:
  - 496: **Testing + deploy:** a `tests/*.rs` text-anchor guard (pure std, the #756 gl-x11-egl precedent) goes RED if the patch regresses — the…
- 502: The WHOLE `obs-source.c` type-checks locally, and every std-only test reading it runs locally (issue 1367)
- 526: Driving a lifted `audio_callback` path through scenarios (issue 1381, the mix buffering guard)
  - 531: Every scenario must be reachable in real libobs.
  - 536: Split a lifted function at a banner to inject a concurrent event between its steps.
  - 540: File-scope statics in the lifted code persist across scenarios in one harness process.
  - 544: A literal you add can blind another test's single-occurrence anchor.
  - 549: Compare a deliberate copy of an upstream function against the original on every probe.
  - 552: Behavioural RED against the committed C:
  - 555: **clang-format:** the local clang-format-17 cannot read `vendor/obs-studio/.clang-format` (`SkipMacroDefinitionBody` is clang-18) or…
- 560: Issue 1381 — one needle list for the Rust gate and both pwsh gates, and run the pwsh lines
  - 562: **Keep ONE needle list.** Put it in a std-only Rust wiring test (`tests/genlock_audio_step_hold_wiring_1381.rs` `STEP_HOLD_WIRING` /…
  - 573: Keep C comments out of needles.
  - 575: Run the generated lines for real.
  - 581: **Equivalent mutants.** A mutant that only removes a write the code path already guarantees survives every test.
  - 585: Patch scripts vs `cargo fmt`.
  - 588: A log line that the live acceptance reads needs its own value test (the relabel slice, review round 1).
  - 600: A decision that runs OUTSIDE the lifted branch can be lifted as a second slice (receiver slice 2, design 5901213031).
  - 624: A harness scenario must carry the ARRIVAL shape of the event it models.
  - 630: Design a bound on NDI stamps in the STAMP domain: 100 ns, not ns (slice 3, design question 5902976714).
  - 643: A lane stops and asks when the design's arithmetic is wrong.
- 648: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 8c94b78e efe9387f 473869da 32622d9f 9f0791f1 81bbb2a8 a442ee9a 967e1388 a0f3ba44 73b74472 2afa9760 11c0ccb9 3e9df536 a49bfe66 be597fa1 75d10c9b 35fb9cea ce34c28b ff89afac 57422f7d 94ad369c 23c558eb 171a7412 ff9b7026 37597e82 -->

## Newest sections, in full

## Driving a lifted `audio_callback` path through scenarios (issue 1381, the mix buffering guard)

`obs:tests/vendored/tests/genlock_audio_mix_guard_1381.rs` lifts most of `audio_callback` verbatim (the blocks between
its `/* ---- */` banners, each anchor asserted unique) into `obs:tests/c/genlock_audio_mix_guard_1381_harness.c`
and drives it tick by tick. Lessons from its two review rounds:
- **Every scenario must be reachable in real libobs.** Check list membership and registration
  before you model a source. Composites (scenes, transitions) are never in `first_audio_source`:
  `is_audio_source` is `OBS_SOURCE_AUDIO` only, and obs-module.c refuses a composite audio source.
  The first draft modelled an off-program scene in that list. It was the ONLY scenario that killed
  two mutants, so the gate looked strong while the real code paths were untested.
- **Split a lifted function at a banner to inject a concurrent event between its steps.** The
  ingest thread holds only the source's `audio_buf_mutex`. A packet placed between the render loop
  and `calc_min_ts` is the real job of the `find_min_ts` member filter. Lift those two steps as
  separate blocks, with a harness hook between them.
- **File-scope statics in the lifted code persist across scenarios in one harness process.** A
  per-scenario `memset` of the stub core does not reset them. Write scenario comments and expected
  numbers that hold under the carried-over value (the guard's mix tick is such a static on purpose:
  an audio reset zeroes `struct obs_core_audio`).
- **A literal you add can blind another test's single-occurrence anchor.**
  `obs:tests/vendored/tests/audio_telemetry_800.rs` proves the #800 rate limit with
  `src.contains("60000000000ULL")`. A second 60 s literal anywhere in obs-audio.c makes that check
  pass even with the limit deleted. Grep the other gates' `contains(` literals for any constant you
  add, and spell a new one differently (`(60ULL * 1000000000ULL)`).
- **Compare a deliberate copy of an upstream function against the original on every probe.** The
  guard's re-anchor copies `ignore_audio`, which stays byte-identical for rebases. The harness runs
  both on the same probe source and must print `ignore_audio=same`.
- **Behavioural RED against the committed C:** keep the stub struct a superset of the old and new
  field sets for the RED commit, so the new test compiles against the old code and fails on
  behaviour. Drop the retired stub fields in a later refactor commit.
- **clang-format:** the local clang-format-17 cannot read `vendor/obs-studio/.clang-format`
  (`SkipMacroDefinitionBody` is clang-18) or `libobs/.clang-format`. Copy the top-level file
  without that key, run `clang-format-17 --style=file:<copy>` on a copy of the source, and apply
  only the diff on your own lines. Upstream code is not brace-formatted to that style anyway.

## Issue 1381 — one needle list for the Rust gate and both pwsh gates, and run the pwsh lines

- **Keep ONE needle list.** Put it in a std-only Rust wiring test (`tests/genlock_audio_step_hold_wiring_1381.rs`
  `STEP_HOLD_WIRING` / `STEP_HOLD_ABSENT`). Generate the pwsh condition in both `windows-genlock*.yml`
  from it with a small script: parse the const array, wrap each needle as
  `$src -notmatch [regex]::Escape('<needle>')` with `'` doubled, `-match` for an absent shape, and
  join with `-or`. The Rust test asserts that each yml contains exactly those strings, so the three
  copies cannot drift.
  - **The fast yml writes many gates on ONE line** (`if (...) { Write-Error "..."; exit 1 }`), the
    full yml over three. A generator that replaces the whole `if` line with `if (<cond>) {` drops the
    fast gate's body and its closing brace, and the Rust needle check still passes (issue 1425
    round 2). Keep the tail from `) { Write-Error` on, then RUN both ymls' gate lines with the
    portable pwsh against the new tree (must pass) and the old one (must fail).
- **Keep C comments out of needles.** A needle that spans a comment breaks on a reword. Put the
  explanation above the `if`, not inside the block.
- **Run the generated lines for real.** Extract each `if ($src -notmatch ...)` line (or its
  three-line block) from both ymls. Define a `Write-Error` function that counts, drop `; exit 1`, and
  run it with `~/.local/pwsh74/pwsh -File` against the real `obs-source.c` and against mutated scratch
  copies. Run pwsh from a `bash /abs/script.sh`; the worktree guard refuses a direct call. A wiring
  mutant counts as killed only when BOTH the Rust gate and the pwsh lines go RED. In the first
  round, 4 of 18 mutants were caught by Rust alone, until their needles joined the list.
- **Equivalent mutants.** A mutant that only removes a write the code path already guarantees
  survives every test. Examples: the seeded flag at a placement (the capture already seeded it), and
  the out-of-band timer inside the warm-up (the seed already cleared it). Delete the redundant write
  on both sides rather than writing a test that cannot exist.
- **Patch scripts vs `cargo fmt`.** rustfmt re-wraps long calls into one argument per line. A python
  patch whose needle was written against the pre-format text then matches nothing (`count 0`).
  Copy needles from the file as it is now, after formatting.
- **A log line that the live acceptance reads needs its own value test (the relabel slice, review
  round 1).** Wiring needles pin the format string. Parity gates pin the decision. Neither pins
  the numbers the line prints, and three log mutants survived both (a flipped step sign,
  stamp − offset, a zero residual).
  - The fix: lift the log helper verbatim into the tests/c harness.
  - Give the harness a `blog` stub carrying `__attribute__((format(printf, 2, 3)))` that
    `vsnprintf`s the LOG_INFO line into a buffer. The attribute keeps `-Wformat=2` quiet about the
    non-literal format.
  - Count LOG_DEBUG lines separately. A count of the stock debug lines (the "exceeded
    TS_SMOOTHING_THRESHOLD" / "jumped" lines) also proves that no packet reached the stock path.
  - Put the exact expected line in the truth table.
  - Worked example: `obs:tests/vendored/tests/genlock_audio_relabel_ingest_1381.rs`.
- **A decision that runs OUTSIDE the lifted branch can be lifted as a second slice (receiver slice 2,
  design 5901213031).** The relabel remainder booking runs after the skew hold, far below the
  place-vs-append branch. Lift it verbatim between two count-1 comment anchors and substitute it into
  the harness tail (`@BOOK_SLICE@`). The tail declares the locals the slice reads
  (`genlock_step_release`, `genlock_asrc_tc`) and prints the slew it added as its own column.
  - Without this, only a wiring needle pinned the booking. A wrong sign or a dropped condition
    passed every value test.
  - Mutation run: 29/29 C and wiring mutants killed, and all 12 wiring mutants were also rejected by
    the real pwsh lines of both workflows.
  - Review round 1 (the pending's fold rule, its flag kept after a release for `pending=`): 32/32,
    the same 12 wiring mutants rejected by pwsh. The first round-1 run left two survivors. One was a
    fold that never moves the held offset: no script had a relabel-shaped jump INSIDE a pending.
    The other printed `pending=` off the kept flag on a non-release line: no scenario logged a line
    after a pending's release. A flag that outlives its event needs a test where it is still set
    but must not be read (here a joint relabel after a resolved pending, which must print
    `pending=0`).
  - Review round 2 (a move under one packet inside a pending folds like the skew hold's): 34/34,
    the two new mutants (the sub-packet arm dropped; `>` for `>=`) killed by the pending parity
    script's late step packet and its duplicated slot inside a pending. The Rust authority's own
    19 mutants are all killed by its unit tests and benches.
  - Keeping that flag also silently weakened older tests. Every assertion that read the flag as
    "still pending" passed after a release too, and a Rust mutant that resolves a pending without
    an offset step survived behind it. When a flag starts to outlive its event, grep every test
    that reads it and make "running" read `active && flag`.
- **A harness scenario must carry the ARRIVAL shape of the event it models.** After slice 2, a stamp
  jump of more than one packet with continuous arrival IS a pending relabel (since slice 3, forward
  from one packet − 100 ns). The slice-1 harness modelled the 1367 stamp leap and a sender restart
  as stamp jumps with continuous arrival, which now read as sender-first steps. Model a pause,
  restart or skipped slot with its real arrival gap (advance the slot counter, not only the stamp
  shift).
- **Design a bound on NDI stamps in the STAMP domain: 100 ns, not ns (slice 3, design question
  5902976714).**
  - Every audio/video stamp a receiver reads is a multiple of 100 ns (DistroAV `timecode * 100`).
    So the sender's 30 fps slots are 33 333 300 / 300 / 400 ns, not the receiver grid's
    33 333 333 / 334.
  - A one-slot stamp jump against the 33 333 333 ns packet is therefore packet + 34 ns or
    packet − 66 ns, never packet ± 1.
  - The design's `>= packet − 1 ns` bound was derived on the ns grid and would have decided exactly
    like the old bound. Check any "± a few ns" tolerance against the 100 ns quantization first.
  - Corollary for benches: a scenario at ONE fixed step time lands on ONE grid position and can
    pass vacuously (the bench's 300 s step sat on a + 34 ns position slice 2 already handled). Sweep
    the grid positions (`StepCase.step_offset_ns = slot_ns(p)`, p = 0..3), and pin the premise
    itself with a test that computes the jump from the sender's own packets.
- **A lane stops and asks when the design's arithmetic is wrong.** A scratch-copy probe of three
  variants (the old code, the design as written, a candidate fix), over the same bench cases,
  settled the question on the ticket in one round: 20/30, 20/30 and 30/30 caught. The main then
  decided the bound (ROZHODNUTÉ 5902983227) instead of the lane picking it.

## Router entry (moved from CLAUDE.md, issue 1552)

- Changing the genlock C in libobs (CI is its first compile: the lift-and-compile-standalone recipe, the committed C-vs-Rust parity gate + why it was initially blind to a tie-break mutation, the remembered-state seam list, wrap-independent anchors, #1003) → `.claude/rules/vendored-libobs-change-safety.md` (auto-loads on its `paths:`)
