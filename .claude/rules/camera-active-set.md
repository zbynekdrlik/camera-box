---
paths:
  - "scripts/camera-set.sh"
  - "scripts/camera_active_default.py"
  - "scripts/rig-mode.sh"
  - "scripts/set-ndi-mapping.py"
  - "rig-fleet.txt"
---

# CAMERA_ACTIVE_SET — every fleet-enumeration consumer MUST derive from it, never a literal range

**CURRENT (issue 1413, owner 12.10.2026): the SNV rig SHRANK to `cam2 cam3 cam5`** — cam1/cam4/cam6/cam7
moved to Poprad (`scripts/strih-boxes/strih-pp.env` `STRIH_CAMERAS=1 4 6 7`). The default is the SNV
venue's `STRIH_CAMERAS` as cam names, READ from strih-snv.env since issue 1569 (`2 3 5` in the `separate`
layout, all seven in `joint`); the source box is
cam5, the SNV box whose USB-C carries the test camera (`CAMERA_TEST_CAMERA_BOX`, set only for the
default set, 14.10.2026 -- the release E2E aborted at the issue-1371 step with the camera on cam5
and the derived source on cam3; an explicit set keeps the first-routable derivation); `CAMERA_ALIGN_SET` is cam3 + every strih-routable active camera (`camera_align_default`,
SNV `cam3 cam5`, the unconditional cam4 is gone); the five python mirrors read the same fact file (issue 1569,
below). The PP cameras keep every fact and are
maintained through the dantesync fleet's PP `reach` rows (`.claude/rules/dantesync-fleet.md`), never
through this SNV measurement set: dantesync, and the camera-box binary through
`deploy-fleet.sh --venue <name>` + the ci.yml away-venue step + the version gate's report-only
`--other-venues` rows. **The default sweep (`camera_active_sweep_pairs`) OPENS on the source box**
(14.10.2026): the E2E shows the source camera on strih program before StartRecord, so a sweep that
opened elsewhere cut at the switch schedule's start, where the frames before the cut sit outside
every window, and the strih burn counter jump of that cut was charged as one real drop in every
run (`tests/python/test_sweep_starts_at_source_1413.py`). Everything below is the history before it.

**cam3 gets no test picture (owner 1.1.2027, issue 1599).** It stands under the stage, where no HDMI from cam2's splitter
reaches it. It stays in the set (an event camera, and the wall's computer), but in TEST nobody may expect the QR on
it: a check of the test picture iterates `camera_test_set` (`CAMERA_NO_TEST_PICTURE` in camera-set.sh), never
`CAMERA_ACTIVE_SET`. Its capture then reads `health: bad` while no camera is on, which is no fault.

**Rig layouts (issue 1569, rig-layout.md):** the default is READ from strih-snv.env (`_camera_set_home_cameras`;
the five python mirrors through `scripts/camera_active_default.py`), so there is no literal to keep in step any
more: `separate` = `cam2 cam3 cam5`, `joint` = `cam1 ... cam7`. A test that pins the `separate` default carries
`@pytest.mark.separate_layout`, or in Rust passes `rig_layout::separate_boxes()` as `STRIH_BOXES_DIR`.

`CAMERA_ACTIVE_SET` (`scripts/camera-set.sh`, #827) is the ONE declared list of cameras physically
installed and MEASURED TODAY (default `cam1 cam2 cam3 cam4 cam5 cam6 cam7` — the FULL seven-camera
fleet, for the first time simultaneously — cam1+cam2 restored issue 1198 2026-08-27 — the owner
ruled the two prior "hardware-defective" diagnoses behind cam1's retirement (#1134/#1110) and
cam2's CAMERA-UNDER-TEST retirement (issue 1170 2026-08-24, its ShadowCast grabber's cure-decay
collapsed to ~7 min, issue 1193) were both built from EPISODES, not a permanent card state, and
refused the physical card swap outright ("tie dve karty su vpohode nebudem ich menit za ine lebo
su uplne funkcne") — a live read-only journal check on all four cam boxes confirmed both cards
healthy today; cam5+cam6+cam7 restored issue 1216 2026-08-28 — a bigger splitter fitted,
physically wired back in, boxes updated + verified healthy; cam5 OUT AGAIN the SAME day (issue
1217) — its leg on the new splitter was a DEAD_PORT (flat static frame, proven-good cam6/cam7
siblings on the same splitter read colour), failing the [1/8] frozen-camera-gate for the whole
fleet, temporary + membership-only exactly like every prior retirement; cam4 stayed
retired-from-measured for its own unrelated reason (issue 947, capture-leg wedge) but fully
resolvable — see the header comment in `camera-set.sh`; cam4+cam5 RESTORED 2026-08-30 (issue 1216
completion, owner directive "kamery od 1-7 bezia" — cameras 1 through 7 are running — after a
physical cable reseat): a live check confirmed cam4's capture chroma reads colour
(`rough=2.9 -> colour`) and cam5's clears the ~7 healthy-baseline bar (`rough=7.8 -> colour`,
vs the DEAD_PORT `rough=0.1` that retired it), so both re-entry conditions are met and both
`rig-fleet.txt` acks are removed). The parallel `CAMERA_ALIGN_SET` (the on-air alignment
superset) is FULLY DERIVED for cam1, cam5, cam6, AND cam7 (issue 1170 built this derivation for
cam2 alone; issue 1198 generalized it to cam1; issue 1216 extended the same pattern to
cam5/cam6/cam7; issue 1217 REMOVED cam5 from that trailing loop the same day cam5 itself dropped
out of CAMERA_ACTIVE_SET; issue 1216 completion 2026-08-30 puts cam5 BACK into the trailing loop
now that its leg reads colour again): its default resolves `cam1 cam3 cam4 cam5 cam6 cam7`
(cam3+cam4 the explicit always-on-air base — cam4 UNCONDITIONALLY, regardless of its own
CAMERA_ACTIVE_SET membership; cam1/cam5/cam6/cam7 each included via their own inline word-exact
`case`/loop against `CAMERA_ACTIVE_SET`), so dropping any of cam1/cam5/cam6/cam7 from the active
set drops it from the align set too, automatically, one line. cam2 is the ONE camera that never
derives into the align set at all (the projection-probe exclusion below, issue 1216/1152) — every
other on-air camera's align membership now tracks CAMERA_ACTIVE_SET directly. **Every place that
needs "the list of cameras to check/sample/sweep right now" must derive it from
`CAMERA_ACTIVE_SET`, not from a literal range or its own hardcoded list.** A retired camera's
facts (IP, NDI source name, genlock fps, strih scene/route) stay fully resolvable forever
(`camera_resolve`/`camera_strih_route` never gate on the active set) — only membership in
`CAMERA_ACTIVE_SET` decides whether a camera is currently swept/checked.

## The bug shape, twice now

1. **#827 initial pass** fixed the STATIC-table consumers (`camera-set.sh`'s own `CAMERA_SET`
   default, `recording-e2e.sh`'s `[0/8]` fleet-preflight target list via
   `camera_active_secondary_set()`, the `CAMBOX_SWEEP` default via `camera_active_sweep_pairs()`,
   `set-ndi-mapping.py`'s `--active` flag).
2. **#827 follow-up** (2026-07-28) found THREE more call sites that still enumerated the fleet via
   a **literal `for _n in 1 2 3 4 5 6 7` range**, only subtracting `PREFLIGHT_EXCLUDED_CAMS` (the
   *temporary* acked-offline list from `CAMBOX_OFFLINE_ACK` — a completely different mechanism
   from the *permanent* `CAMERA_ACTIVE_SET` retirement): the `[0/8]` genlock_burn-OFF pre-check,
   the `[1/8]` frozen-camera-gate MV-liveness preflight, and the `[5/8 pre]` live-freeze-watch
   arming. A retired camera is never a member of `PREFLIGHT_EXCLUDED_CAMS` (it was never evaluated
   for exclusion — it's not even in the preflight target list), so it silently stayed in these
   three derived source lists and got sampled anyway. Live hardware gate run 30310110884 proved it:
   the `[1/8]` preflight sampled `NDI cam5`/`NDI cam6`/`NDI cam7` (retired, unplugged, never emit)
   and failed FROZEN on all three.

**The tell:** any `for _n in 1 2 3 4 5 6 7` (or similar hand-rolled numeric range over the camera
fleet) anywhere in `recording-e2e.sh`/`rig-mode.sh` is the bug pattern, regardless of what
exclusion logic sits next to it — an exclusion list built from a DIFFERENT mechanism (acked-offline)
can never substitute for intersecting with `CAMERA_ACTIVE_SET`.

## The PRIMARY/source role is ALSO derived now (#1134), not hardcoded to cam1

The E2E chain's SOURCE node (the "cam1 role": films cam2's monitor, carries the #174 capture burn,
routed onto strih PROGRAM) used to be hard-pinned to the literal `cam1` in `recording-e2e.sh`.
Since #1134 it is DERIVED via `camera_source_box()` (`camera-set.sh`) = the FIRST strih-routable
member of `CAMERA_ACTIVE_SET` (cam2 the painter is skipped — `camera_strih_route` rejects it), or
the explicit `CAMERA_SOURCE_BOX` env override (same trust model as `CAM=`). So a cam1-first legacy
set still resolves source=cam1 (byte-identical back-compat), while the `cam2 cam3` default resolves
source=cam3. `camera_source_box` probes `camera_strih_route` in a **subshell** so it never leaks
`CAMERA_STRIH_SCENE`/`CAMERA_STRIH_SOURCE`, and reuses that function as the single source-eligibility
authority (never a second cam list). `recording-e2e.sh` reads the role at exactly three sites
(`E2E_SOURCE_BOX="$(camera_source_box)"` → the `camera_resolve "${CAM:-$E2E_SOURCE_BOX}"` default,
the ALL_CAMBOX guard `[ "$CAMERA_NAME" != "$E2E_SOURCE_BOX" ]`, and the `[0/8]` fleet-preflight
label `PREFLIGHT_TARGETS=("$CAMERA_NAME=$CAM1_IP" ...)`), and `camera_active_secondary_set` now
excludes the DERIVED source + cam2 (not the literal `cam1|cam2`). The VERDICT side needs NO change
for a non-cam1 source: the ALL_CAMBOX MERGE path passes every `--burn-camN-run-id` and the
`--extract-partial` decode uses the binary DEFAULT `BURN_RUN_ID_CAM<N>` (== the shell
`BURN_CAM<N>_RUN_ID`), so a cam3 source (deployed with `SRC_BURN_RUN_ID=$BURN_CAM3_RUN_ID`) is
mapped generically.

**Retiring a source-eligible camera = membership + an ack, nothing else.** Drop it from
`CAMERA_ACTIVE_SET` (the source role moves to the next strih-routable member automatically) AND add
a `<box>:<reason>` line to `rig-fleet.txt`. A box OUTSIDE the active set is never a preflight target,
so its ack never trips the stale-ack guard (the cam4 precedent — `cam4:on-air-but-outside-measured-set`).
RE-ENABLE = add the name back to `CAMERA_ACTIVE_SET` + delete its `rig-fleet.txt` ack line.

**`rig-mode.sh` (the TEST/EVENT switch) derives the source role too since #1135.** It resolves ONE
`RIG_SOURCE_BOX="$(camera_source_box)"` in its pinned-constants block (above the source-guard, so
`tests/rig_mode.rs` sees the derived facts on source), then `camera_resolve` → `RIG_SOURCE_IP`,
`camera_strih_route` → `RIG_SOURCE_STRIH_SOURCE`, and `imag_scene_for_camera`/`imag_source_for_camera`
(`scripts/lib/imag-scene-route.sh`) → the imag scene/input. The five former cam1 hardcodes now read
the role: `CAM1_IP` is gone (override is `CAMERA_SOURCE_BOX`), `STRIH_PROG_SOURCE`/`IMAG_PROG_SOURCE`/
`IMAG_PROG_SCENE` default to the derived values, `EVENT_ASSERT_TARGETS=("${RIG_SOURCE_BOX}=$RIG_SOURCE_IP" "cam2=$PAINTER_IP")`
sweeps the resolved source (so a cam1-retired rig sweeps cam3, not the broken cam1), and the
TEST-mode prints name the resolved box. NOTE the imag pair `imag_scene_for_camera`/`imag_source_for_camera`
must stay lock-step (same cam1-cam6 `case` set) so a source resolves BOTH or fails loud on BOTH.
`recording-e2e.sh`'s own `IMAG_PROG_SOURCE` was previously a `NDI CAM1` residual left to the
E2E-gate/#1134 side — CLOSED by #1204: it now derives `$(imag_source_for_camera "$CAMERA_NAME")` (the
SAME lock-step resolver the SCENE line uses), plus a fail-closed `[4a/8]` read-back cross-check
(`scripts/lib/imag-burn-verify.sh` vs `obs_phase2.py program-rendered-input`) that fails the run loud
if the burn target ever diverges from the input imag actually renders. So the imag burn target now
follows the camera-under-test on BOTH scripts (rig-mode.sh via #1135, recording-e2e.sh via #1204).

## The fix pattern — two small pure helpers, not three separate inline loops

`scripts/camera-set.sh` now has two derivation helpers built for exactly this:

- `camera_active_excluding <excluded_space_list>` → cam names in `CAMERA_ACTIVE_SET` minus any
  word in `excluded` (for callers that need to iterate individual cam names, e.g. per-camera SSH
  or OBS checks).
- `camera_active_ndi_sources_excluding_csv <excluded_space_list>` → `"NDI cam1,NDI cam2,..."` CSV
  built from the same filtered list (for callers passing a comma-joined source list to
  `frozen-camera-gate.py --sources` or `live_freeze_watch_start`).

Both take the SAME `PREFLIGHT_EXCLUDED_CAMS`-shaped argument the existing call sites already had —
swapping a literal-range loop for one of these two calls preserves the acked-offline exclusion
behavior byte-for-byte, only fixing which candidates are considered in the first place. **When
adding a NEW fleet-wide consumer, reuse one of these two helpers — never re-invent a third
"active minus excluded" loop.**

## Testing without a rig

Every helper in `camera-set.sh` is a pure bash function over `CAMERA_ACTIVE_SET` + an argument —
test it by sourcing the script with an env override and calling the function directly (see
`tests/harness_camera_set.rs`'s `active_excluding`/`active_ndi_sources_excluding_csv` helpers). The
property that matters: (a) the default active set never includes a retired camera in the derived
list, even with an empty exclusion, and (b) overriding `CAMERA_ACTIVE_SET` to re-add a retired
camera makes it flow through to every derived consumer, proving the reversal actually works (not
just a comment claiming it does).

## A camera can be HARDCODED into a fleet consumer off `$PAINTER_IP`, NOT the set — plain set-removal misses it (issue 1170)

Removing a camera from `CAMERA_ACTIVE_SET` only excludes it from consumers that DERIVE from the set.
cam2 (the fixed painter, IP `$PAINTER_IP`) has a SECOND identity — a "camera under test" whose grabber
captures imag-nb's HDMI (issue 781) — and that identity was wired at TWO sites HARDCODED off
`$PAINTER_IP`, invisible to the set:

1. `recording-e2e.sh` `[2b/8]` deploy seed — `CAMBOX_SECONDARY_DEPLOY=("cam2=$PAINTER_IP=...")` (the
   secondary-set loop that follows already EXCLUDES cam2, so the seed was the only cam2 entry, and it
   was unconditional).
2. `recording-e2e.sh` `[0/8]` — `PREFLIGHT_TARGETS=(... "cam2=$PAINTER_IP")` (a painter REACHABILITY
   entry, correctly unconditional) flows into `PREFLIGHT_DANTESYNC_LINUX` → the `[0/8]` leg-health
   preflight, so cam2's (sick) CAPTURE leg was checked and could abort the run.

issue 1170 gated BOTH on `camera_is_active cam2` (the existing word-exact membership fn) so the
capture-under-test role follows the set, while the PAINTER-role sites keyed off `$PAINTER_IP` (main
DanteSync clock gate, reachability, `[3/8]` painter launch + QPSK marker, cleanup restore, transport
sampler, the verdict `--cam2-run-id`/`--burn-cam2-run-id` pins) stay UNCONDITIONAL. **The tell: before
retiring a camera that ALSO has a fixed non-source role (a painter), `grep -n "$PAINTER_IP"` +
`grep -n "cam2="` recording-e2e.sh and split each hit into PAINTER-role (keep unconditional) vs
CAMERA-UNDER-TEST (gate on membership) — a set-only edit silently leaves the hardcoded ones live.**
The verdict needs NO change either way: per-node analysis is scoped to each node's own switch-schedule
window, so a camera dropped from the sweep is never analysed/gated (identical to retired cam5/6/7).

## Retiring a camera — the default LITERAL is independently duplicated in FIVE standalone Python scripts, grep the whole repo before trusting one file's change is enough

**History since issue 1569:** there is no literal any more. camera-set.sh and the five scripts read the
home strih's `STRIH_CAMERAS` (`_camera_set_home_cameras`, `scripts/camera_active_default.py`), and the two
lock tests below pin that ONE reader. A retirement is `CAMERA_MEASURE_EXCLUDE` or a fact edit. The
resolved-shape tests named below still matter: they now run against the `separate` fact directory.

Changing which cameras are in the default `CAMERA_ACTIVE_SET` is NOT a one-file edit, even though
`camera-set.sh` is the "ONE declared list" for every SOURCED bash consumer. FIVE standalone Python
subprocesses (`set-ndi-mapping.py`'s `DEFAULT_ACTIVE_SET`, `latency_pins_snapshot.py`'s
`active_camera_numbers()`, `phase_sync_active_floor_check.py`'s `active_camera_names()`,
`phase_sync_calibrate.py`'s `active_ndi_sources()`, and `phase_sync_reanchor.py` — the 5th, which
the pre-#1134 version of this rule MISSED) each carry their OWN fallback literal matching
camera-set.sh's default — by design (they read the same `$CAMERA_ACTIVE_SET` env var but are never
`source`d, so each needs its own Python-side default for when the caller invokes them directly
without exporting the var). This is the exact same class of gotcha `ci-testing-gotchas.md`
documents for a shared numeric constant duplicated across languages (#707) — it applies just as
much to a shared STRING default. **Before changing `CAMERA_ACTIVE_SET`'s default membership, `grep
-rn "cam1 cam2 cam4"` (or whatever the current literal is) across `scripts/*.sh` AND `scripts/*.py`
AND `tests/**/*.rs` AND `tests/python/*.py`** — missing any one of the four Python fallbacks (or
their own default-set unit tests) leaves a script that silently disagrees with camera-set.sh the
moment it runs without the env var exported (e.g. invoked directly by hand, or by a caller that
forgot to pass `--active-set`/export the var).

**A grep for the old set LITERAL (`cam1 cam2 cam3`) does NOT find every default-reliant test — some resolve the default INDIRECTLY and assert the RESOLVED shape, not the raw set string (#1110, cost a review round-trip).** Besides the obvious `delenv/pop/None`-on-`CAMERA_ACTIVE_SET` default assertions, there is a SECOND class that reads the default through a derivation helper called with NO argument and then asserts the resolved `Cam N:CAMN` / `["CAMn", …]` / `{"NDI camN"}` shape — which contains NO `camN cam...` set-literal substring at all, so a literal grep sails right past it. Known members (grep these BY THEIR CALL, per retirement): `resolve_cambox_sweep_default(None)` (`tests/harness_recording_e2e_paths.rs` — asserts `resolved.contains("Cam 1:CAM1")` + a retired `["Cam 4:CAM4", …]` loop), `m.active_map()` no-arg (`tests/harness_rig_ndi_mapping.rs` `active_map_defaults_to_exactly_the_*` — asserts `senders == ["CAM1","CAM2","CAM3"]`), and `_scene_to_camera_from_active_map()` no-arg (`tests/python/test_cambox_sweep_mapping.py` `test_default_active_set_is_exactly_*` — asserts `set(canonical.values()) == {"CAM…"}`). When changing the default membership, ALSO `grep -rn 'resolve_cambox_sweep_default(None)\|active_map()\|_scene_to_camera_from_active_map()\|Cam 1:CAM1'` and invert each resolved-shape assertion + move the retired cam into its `retired`/`for retired in [...]` loop — the two lock-tests do NOT cover these (they lock the mirror LITERALS, not the resolved output). Verify the resolved shape cheaply without cargo: `camera_active_sweep_pairs` (bash, prints `Cam N:CAMN`) and `python3 -c "…; m.active_map()"` both derive the same default the tests do.

## A "default active set proves parallelism" test can lose its power when the default shrinks

`tests/harness_cambox_parallel_restore_712.rs`'s `all_cambox_restore_loop_runs_in_parallel_not_sequentially`
measured wall-clock time against the DEFAULT active set specifically to prove 2+ boxes are
contacted CONCURRENTLY, not sequentially. Retiring cam3 shrank the default secondary set
(`camera_active_secondary_set()`, i.e. active minus cam1/cam2) to a SINGLE camera (cam4 alone) —
with only one box, sequential and parallel execution are indistinguishable by wall-clock, so the
test would have kept passing while silently losing its ability to catch a real sequential-loop
regression. **When a retirement shrinks a "must run in parallel" test's DEFAULT-derived box count
below 2, widen that specific test via an explicit `CAMERA_ACTIVE_SET` override** (this ticket used
`"cam1 cam2 cam4 cam5"` — the real default plus a temporarily-reactivated retired camera, reusing
the same reversibility mechanism the adjacent reactivation test already proves) rather than leaving
the timing assertion trivially true. The SIBLING test in `_713.rs` (the whole device-restore phase:
cam1 + painter + the secondary set) didn't need this treatment because it still had 3 boxes
(cam1/painter/cam4) after the retirement — check the ACTUAL box count each parallelism test's
default resolves to, not just whether "some test still covers it".

## The mirror-drift risk is now LOCK-TESTED (#1134), and how to verify recording-e2e.sh edits

Two lock-tests now enforce every Python default-mirror matches `camera-set.sh`:
`tests/harness_rig_ndi_mapping.rs`'s `default_active_set_env_var_matches_camera_set_sh_exactly`
(set-ndi-mapping.py) and `tests/harness_source_box_1134.rs`'s
`every_python_camera_active_set_default_mirror_matches_camera_set_sh_1134` (the other four). If you
change the default, these two tests go RED until every mirror is updated — so you can no longer
silently miss one. Still `grep -rn "<old literal>"` the whole repo first; the lock-tests are the net.

**Editing `recording-e2e.sh` (the static-anchor minefield, see the top-level CLAUDE.md):** a fast
check that no OTHER test's `.find()`/`.split()`/`.contains()` anchor broke is a python
occurrence-count sweep — `git show HEAD:scripts/recording-e2e.sh` (OLD) vs the
edited file (NEW), extract every string literal from every `tests/*.rs` that references
`recording-e2e.sh`, and flag any literal whose occurrence count went **1→0** (an anchor you
removed/renamed that another test needs) or **1→2** (an anchor you duplicated, making a `.find()`
ambiguous). A count change on a SHORT common fragment (`"strih"`, `"cam1"`) is a false positive
(it's inside an assertion-MESSAGE string, not an anchor); only a full-literal 1→0 / 1→2 matters.
Also confirm your edit site is OUTSIDE any region a test slices between two anchors (e.g. the
`AV_RESTART_GATE:-0`..`[5/8] StartRecord` block, the `# #947` dantesync-secondary region) — an
inserted line only breaks adjacency if it lands BETWEEN two anchored-adjacent lines.

**A WHOLE-FILE occurrence-count sweep is BLIND to a WITHIN-FUNCTION-BODY-SLICE 1→2 (#1171, cost a
review round-trip).** Several `rig-mode.sh` tests `.find()` a literal SCOPED to a function body they
first slice out — e.g. `harness_event_artifact_purge_721.rs` does `body.find("event_mode_assert")`
on the `do_event()`..`main()` slice and asserts `purge_pos < assert_pos`. A NEW COMMENT you add near
the TOP of `do_event`/`do_test` that merely NAMES a function (`event_mode_assert`, `do_event`, …)
inserts that literal BEFORE the real call INSIDE the slice — so the scoped `.find` grabs the comment
and the ordering assertion flips — EVEN THOUGH the whole-file count of that name is high (8→11, not
1→2) and the sweep never flags it. Guard: when your edit adds
a comment inside (or just above) a function whose BODY a test slices, grep that test set for
`body.find("<any function name your comment mentions>")` / `.split("<name>")` and confirm your
comment does not add the bare name earlier in the sliced region than the real call. Fix is a reword
(drop the bare function-name literal from the comment — `EVENT-assert` instead of `event_mode_assert`),
never a logic change. Same class as the top-level CLAUDE.md "comment duplicates a `.find` anchor"
GOTCHA, but specifically for the SCOPED-slice case the count sweep cannot see.

## A camera with no picture: `CAMERA_MEASURE_EXCLUDE`, never a silent drop (issue 1547, owner 21.11.2026)

Owner: "musi to ostat ako otazka, nie ze zistim za mesiac ze vlastne sa to netestuje lebo si to vyradil".
A camera that has no picture leaves the DEFAULT measured set through `CAMERA_MEASURE_EXCLUDE` (space-separated
names), set in ONE place, the Full-path E2E workflow env, next to its open `needs-owner-action` ticket. Every
source of `scripts/camera-set.sh` prints a NOTE naming it; an explicit `CAMERA_ACTIVE_SET` is never filtered;
the venue's STRIH_CAMERAS and the default literal stay unchanged. The ticket closes only when the camera is
measured again, together with removing the workflow line.

## Router entry (moved from CLAUDE.md, issue 1552)

- `CAMERA_ACTIVE_SET` fleet-enumeration discipline (never a literal cam-number range) → `.claude/rules/camera-active-set.md` (auto-loads on its `paths:`)
