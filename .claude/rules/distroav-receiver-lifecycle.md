---
paths:
  - "scripts/ndi-portmap-audit.sh"
  - "scripts/ndi-portmap-alert-watchdog.sh"
---

# DistroAV NDI receiver-thread lifecycle — a `break` is a PERMANENT, reattach-proof death (#1080)

**Since issue 1505 (14.11.2026)** camera-box's `windows-genlock*.yml` workflows and their pwsh mirrors
are retired (the Windows OBS boxes deploy the pinned obs release's Windows zip). Every "pwsh-mirrored
in both `windows-genlock*.yml`" below describes how a fix was guarded at the time; no new pwsh mirror
is added in this repo.

The one fact that governs every error path in `ndi_source_thread`
(`vendor/distroav/src/ndi-source.cpp`):

**A `break` out of the `while (s->running)` receiver loop NEVER sets `s->running = false`** — only
`ndi_source_thread_stop()` does that. So after a `break` the thread runs its cleanup (recv_destroy,
framesync_destroy, free names) and RETURNS, but `s->running` stays `true`. `ndi_source_update()`
(the reattach / SetInputSettings entry point) then hits `if (s->running) { …only set the reset
flag… } else { ndi_source_thread_start(s); }` — it sees `running == true`, so it just sets a reset
flag the DEAD thread will never read, and NEVER restarts the thread. The source is **permanently,
reattach-proof black** until a human recreates it (or a hide→show that routes through
`ndi_source_thread_stop`, which needs a non-`PROP_BEHAVIOR_KEEP_ACTIVE` behavior).

Consequences for any change here:

- **NEVER `break` on a RECOVERABLE error in the receiver loop.** Retry in place instead: blank the
  source (`process_empty_frame(s)`), back off, re-arm `reset_ndi_receiver = true` under
  `config_mutex`, set `was_disconnected = true`, and `continue` (which re-runs the whole reset
  block — the flag is cleared at the top and re-armed by you). #1080 fixed the `recv_create_v3`
  NULL break this way (pure `ndi_recv_create_retry_backoff_ns` helper, 250 ms→3 s bounded backoff,
  retry COUNT never capped, chunked 100 ms sleep so OBS shutdown is never blocked). The sibling
  `framesync_create` NULL break is the SAME class, tracked as #1097 (currently UNREACHABLE — the
  genlock forcer sets `PROP_FRAMESYNC` false, so `snap_framesync_enabled` is always false here).
- **The #767 stale watchdog makes the reset block reachable UNATTENDED** (it sets
  `reset_ndi_receiver` autonomously on a genlocked+connected+silent source), so ANY `break` in the
  reset block is now an unattended permanent death, not just a human-triggered one.

The full text of this rule is in `.claude/rules-reference/distroav-receiver-lifecycle.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 36: The std-only gate pattern for a DistroAV-receiver-loop-only decision helper
- 50: Do NOT conflate the `break` silent-death with the #1096 wedge — and the #1096 fix (LANDED)
  - 57: The #1096 fix is now IMPLEMENTED in the reset block
  - 68: CRITICAL — the recovery has TWO triggers, split by `recv_get_no_connections()`, and BOTH are needed
- 87: #1114 — re-applying the SAME `ndi_source_name` over WS is a receiver NO-OP; force a fresh receiver with CLEAR-then-SET
- 100: #1180 — a sender restart can hand your cached NDI port to a SIBLING sender; a BY-URL connect is name-blind, so verify identity AFTER frames…
  - 102: The port-reshuffle hazard (stock receivers included).
  - 118: Why #1096's BY-URL connect NEEDS a post-connect identity check (and #1114's reattach does not).
  - 126: The #1180 fix (LANDED, `ndi_source_thread`, `obs:tests/vendored/tests/distroav_by_url_identity_verify_1180.rs`).
  - 155: Why BY-NAME (not re-BY-URL to the freshly-resolved URL) on the recovery.
  - 173: The C++ verify above is the IDENTITY (wrong-source) half ONLY — the LIVENESS half lives in the python receiver-policy layer.
  - 184: #1181 — SENDER-side port-map stability: operator doctrine + a dev1 baseline watchdog (stock-receiver protection)
    - 186: Operator doctrine — adding/removing a dedicated NDI output mid-session reshuffles the NEXT restart's port map, so it needs a controlled…
    - 199: dev1 baseline watchdog (the sender-side prevention layer, ships DISABLED).
    - 226: Investigation (pinning `2ME PGM` to the first port) — a filed follow-up, not done here.
- 235: #1224 — the PROPERTIES path is the ONLY route to `obs.dll!new_prop`, and its async finder callback is a detached-thread lifetime hazard
  - 245: Two facts that kill the naive NULL-guard theory (verify before claiming a props-NULL fix "closes" a `new_prop` crash):
  - 247: `obs_properties_create()` NEVER returns NULL on stock libobs
  - 250: Even a hypothetical NULL `props` can't reach `new_prop`
  - 256: The real reachable NULL sub-class (and the guard-at-consumer that closes it): `ndi_source_getproperties`'s finder callback runs on a…
- 273: A FRAME-LESS BY-URL bind is its own wedge class — #1180's verify never fires without frames (2026-09-03, .617 PR E2E attempt 1)
  - 287: Why nothing self-heals: #1180's `force_by_name_next_reset_1180` is armed ONLY from the post-connect identity verify, gated on…
  - 296: The fix LANDED (#1287, `ndi_source_thread`, `obs:tests/vendored/tests/distroav_frameless_by_url_escape_1287.rs`).
- 315: issue 1367 — a sender port move leaves a STALE DUPLICATE finder record; decide on evidence (contested records), never on finder order
  - 317: The mechanism (live, cg OBS 6.10.2026 04:04:50–04:05:46).
  - 337: Why Approach 1 (trust the verify finder's pick) was replaced (review of the first lane).
  - 349: The fix (decision 6009040469, Approach 1b; `ndi_source_thread` + the helpers before it…
    - 354: **Picker, both pick sites.** `ndi_find_url_for_source_name(name, sources, n, exclude_a, exclude_b)` skips an excluded URL and a contested…
    - 360: **Duplicate-aware verify** (`ndi_identity_verdict_1367`, run by `ndi_identity_verify_1367` on the first verify-finder snapshot that lists…
    - 367: Only a STALE bind is excluded and retargeted
    - 373: **Two exclusion slots** (`NDI_URL_SLOTS_1367`), each `NDI_URL_EXCLUDE_TTL_NS` = 120 s, so a second port move inside one episode never…
    - 377: No exclusion on a frame-less bind.
    - 379: **The retarget** is consumed by exactly one reset (`ndi_stale_reset_1367`: expiries logged, the one `#1367 retarget BY-URL '<url>'…
    - 383: **Size.** The state is one fixed-buffer `struct ndi_stale_state_1367` (nothing to free) with pure helpers between the `stale-duplicate…
    - 387: **Known limits** (raised to the main as Design-question 6009544928 refinements, none a regression against the pre-1367 code): - the verify…
  - 399: **The gate.**
- 423: A FINDER-BLIND sender needs a fallback ladder — by-name/BY-URL both die when discovery itself is blind (#1096 reopen)
  - 425: Distinct from every wedge above: this one is not the receiver's fault.
  - 434: The fix LANDED (#1096 reopen, `ndi_source_thread`, `obs:tests/vendored/tests/distroav_by_url_fleet_fallback_1096.rs`), vendored receiver…
  - 447: Key invariant — both fallbacks route through the SAME `connected_by_url_1180 = url_resolved_1096` arming
- 461: #1320 — `ndi_source_update` runs on the GRAPHICS thread, so a blocking teardown in its stop-path freezes the PROGRAM render
  - 470: The live incident (issue 1320, strih 15.9.2026 — 7 severe freezes in one afternoon, read-only logs): a CLEAR-then-SET reattach (a…
  - 483: The fix (`ndi_reap_receiver_detached` + the pure `ndi_reap_should_defer` gate):
  - 493: Scoped to the EXIT path only.
- 504: #1096 (reopen 16.9.2026) — a CONNECTED bind that never delivers a frame has no aging clock; age it from bind time
  - 511: `genlock_reconnect_decision` (the issue-767 stale watchdog, `no_connections > 0`) did not cure it.
  - 512: the last-known/fleet-map ladder is gated inside `if (no_conn == 0)` — it cannot re-arm once the receiver reports `no_connections > 0`.
  - 514: the issue-1287 BY-URL↔BY-NAME alternation runs only *inside* a reset-forcing arm, which never fires here.
  - 517: So the receiver had no clock that ages a connected bind which never delivered a frame SINCE ITS BIND — cured only by an external re-create…
  - 524: DO NOT key this on `last_frame_ns == 0` — that is DEAD CODE (fresh-context review catch).
  - 535: The fix (LANDED, `ndi_source_thread`, `obs:tests/vendored/tests/distroav_frameless_connected_1096.rs`):
  - 548: Why it doesn't disturb the healthy path:
- 565: issue 1242 — no receiver ever parks (the connect-on-show park was REMOVED, 28.9.2026)
  - 576: One-time live migration (SUPERVISOR).
- 605: Syntax check of `ndi-source.cpp` (no CMake) — issue 1242
- 617: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 79b9ad69 8244453f 71cfb878 711d8763 a03750ff 899bef52 c6016962 09a34f72 9ce6bc9e 13f5cc16 0e91562e 03361cf7 cc6afc66 caa01788 6c6fe7f4 c48ae4e9 f39dea67 46758898 6de9399e 133ca46e ef2f9a23 4ff9aa9c e500a941 dfa947c9 70fbbfb1 0fe441fb ae8ad697 d7099528 09b567cf 1e7892df 7e107688 97d043d7 ff9b7026 5c0582a0 -->

## Newest sections, in full

## #1320 — `ndi_source_update` runs on the GRAPHICS thread, so a blocking teardown in its stop-path freezes the PROGRAM render

[… the earlier parts of this section are in the reference file]

**Scoped to the EXIT path only.** The in-loop `reset_ndi_receiver` block's `recv_destroy` (a warm-
receiver recreate) is the SAME defect class but runs on the av-thread and only contributes to the join
latency in the rare case the stop lands mid-reset (the 17:04 partial, `lagged=61`); it sits in the
issue-1080/1096 minefield with its own test anchors, so async-reaping it is a bounded FOLLOW-UP, not
folded here. Accepted shutdown-race (review F1): a detached reaper can outlive `ndiLib->destroy()` on
OBS process shutdown (a rare crash-on-exit) — accepted vs the live freeze; a clean outstanding-reaper
drain before `ndiLib->destroy()` is the follow-up. Detection: the report-only `program_render_lagged`
bundle-state facet (see `program-render-audit.md`); a dev1 watchdog paging on it + `relock_bursts>=1`
is the supervisor's follow-up. The live cure (20 scene switches, no `lagged>0`, dock ±15 ms ≥2 h) is
UNVERIFIED until the supervisor's full-bundle deploy + rig soak.

## #1096 (reopen 16.9.2026) — a CONNECTED bind that never delivers a frame has no aging clock; age it from bind time

A DIFFERENT shape of the wedge, seen right after the 12:10 fleet deploy of 1.7.0-dev.631: strih
reset `NDI cam5`/`cam2`/`cam6` BY-NAME into the poisoned finder, the bind CONNECTED
(`no_connections > 0`) but delivered ZERO frames — `genlock-fifo audit received=` frozen for over an
hour, cam1/3/4/7 fine. None of the existing recovery paths covered it:

- `genlock_reconnect_decision` (the issue-767 stale watchdog, `no_connections > 0`) did not cure it.
- the last-known/fleet-map ladder is gated inside `if (no_conn == 0)` — it cannot re-arm once the
  receiver reports `no_connections > 0`.
- the issue-1287 BY-URL↔BY-NAME alternation runs only *inside* a reset-forcing arm, which never
  fires here.

So the receiver had no clock that ages a connected bind which never delivered a frame SINCE ITS BIND
— cured only by an external re-create (the 13:15 evidence: a same-value `set-ndi-mapping.py --heal`
reported `7 already-correct` yet drove `obs_source_update → ndi_source_update → the issue-1320
deferred re-init`, which recreated the receiver silently and the three inputs resumed in ~30 s with
NO `reset_ndi_receiver` line — proving the cure is a receiver re-create the receiver just never
applies to itself).

**DO NOT key this on `last_frame_ns == 0` — that is DEAD CODE (fresh-context review catch).** The
issue-767 reconnect-epoch refresh (`if (was_disconnected) { s->last_frame_timestamp = os_gettime_ns();
… }`) runs one branch EARLIER in the same loop iteration and makes `s->last_frame_timestamp` non-zero
the instant a bind connects, so any arm here guarded by `last_frame_ns == 0` never holds. The honest
signal is `frames_seen_since_reset_1180` — set true ONLY by a delivered frame (never by the refresh),
re-armed false on every reset — which is both reachable AND immune to whatever keeps `last_frame`
fresh without real frames (the exact class that can silently defeat the `last_frame`-keyed #767
watchdog; note the static code says #767 *should* also fire here via the refresh, yet it empirically
did not for an hour — so the root cause of #767's own silence is not fully explained by static
analysis, and the acceptance below must confirm live WHICH marker fires).

**The fix (LANDED, `ndi_source_thread`, `obs:tests/vendored/tests/distroav_frameless_connected_1096.rs`):** record
`recv_bind_ns_1096 = os_gettime_ns()` at every successful `recv_create_v3`, and add the pure sibling
`genlock_frameless_bind_reconnect_decision(genlock_active, no_connections, now_ns,
frames_seen_since_reset, bind_ns, frameless_stale_ns)` — a STRICT COMPLEMENT of
`genlock_reconnect_decision`: it fires ONLY when `frames_seen_since_reset` is false (no frame on THIS
bind), `no_connections > 0`, genlock-active, and `now - bind_ns >= FRAMELESS_BIND_STALE_NS` (5 s —
far above a healthy sub-second first-frame warm-up, well inside the 60 s acceptance bound; shorter
than the 10 s #767 window, which covers "was delivering, now silent"). A third watchdog arm sits
immediately AFTER `genlock_reconnect_decision` (so the healthy stale path always wins) and, on a
fire, forces the SAME reset ladder (fresh finder → last-known → fleet map) + the issue-1287
alternation (`frames_seen` is false), logging `genlock: NDI receiver connected but FRAMELESS for N s
since bind -- forcing rebind '<input>'` (mutually non-substring vs every existing `genlock:` marker).

**Why it doesn't disturb the healthy path:** a bind that has delivered at least one frame has
`frames_seen_since_reset` true, so this new arm returns false and `genlock_reconnect_decision` owns
any later silence — byte-identical behaviour. The arm engages ONLY on a connected bind that has never
delivered a frame since it was created, which is always a real wedge. `recv_bind_ns_1096` is a plain
thread-local `uint64_t`, no teardown.

The force-by-name gate-and-set adjacency now appears at THREE reset-forcing arms (the
`no_connections==0` arm, the #767 stale-while-connected arm, and this connected-but-frameless arm);
both `windows-genlock*.yml` bumped that Count anchor `-lt 2` → `-lt 3` and added the helper/call-site/
bind-record anchors. The dev1 `frozen-strih-input-alert-watchdog` cure hint now says: WS settings
touch (`set-ndi-mapping.py --host <ip> --heal`) FIRST, OBS relaunch second.

The pure helper is the std-only lift-compile/truth-table gate (a `>= → >` scratch mutation goes RED
on the 5 s boundary vector); the live receive-path cure reproduces only live — the acceptance is a
fleet deploy (7 senders restarting within 45 s) after which every strih camera input's `received=`
advances within 60 s with no WS heal and no OBS relaunch (the supervisor's post-deploy repro).

## issue 1242 — no receiver ever parks (the connect-on-show park was REMOVED, 28.9.2026)

The strih low-bandwidth mechanism (the `genlock_connect_on_show` program-path role that PARKED a
hidden genlocked input in-thread, the `genlock-park` log line, the always-connected `MV` monitor
twins and the frontend multiview cell target) was removed on owner order 28.9.2026 ("cize vycistis
strih obs aby tam neboli tie low bandwith sceny"): the strih-snv uplink cause is fixed in hardware
(5 GbE, then 10 GbE). Every genlocked source keeps the issue-764 KEEP_ACTIVE keep-alive, always
connected. Do not reintroduce a per-source connect-on-show or park path as a bandwidth workaround;
if it is ever needed again, the removed in-thread design is in git history (never the stock
STOP_RESUME hide path, which joins the receiver thread on the graphics thread).

**One-time live migration (SUPERVISOR).** Steps 1-3 (at least clearing connect-on-show) run BEFORE
this code lands in dev1's `~/devel/camera-box` checkout -- the enabled dev1 watchdog timers
(frozen-strih-input / frozen-input, and rig-status-update if enabled: its
rig-health-audit no longer skips a parked camera's cadence / arrivals-low) run from that checkout and
no longer SKIP a parked input, so a still-parking main would page -- or stop those timers across the
gap. All of it before the first E2E / soak / restart-matrix run on this code (the E2E no longer
holds connect-on-show):
1. Read first (read-only WS on strih-snv): each `NDI camN` main's `genlock_connect_on_show`; every
   scene whose name starts `MV ` and its private `show_in_multiview` / `camera_box_multiview_target`
   (a retired twin keeps the key EMPTY), any leftover `__camera-box multiview refresh (issue 1242)`
   scratch scene; the `MV NDI camN` inputs; and EVERY scene's items that reference a twin scene or a
   twin input (the custom `MULTIVIEW` grid is the known one). Back up
   `~/.config/obs-studio/basic/scenes/*.json`.
2. Retire the launch path FIRST, so no OBS relaunch re-applies the roles: install this code's
   `strih_scenes.py` (setup-strih step 6) and `strih-obs-start.sh` (step 8) -- step 6 also removes a
   leftover `/usr/local/bin/strih_bandwidth_roles.py` -- then `rm -f
   ~/.camera-box/connect-on-show-e2e-hold` on strih-snv and `rm -f
   ~/.camera-box/connect-on-show-hold.json` on dev1.
3. Over WS: set `genlock_connect_on_show: false` on every `NDI camN` (the old DistroAV still parks
   until runbook step 6, the FULL-bundle deploy); in every scene that references a twin, add each original (`NDI camN` / `<scene>`)
   at the twin item's transform and enabled state, THEN remove the twin item; set
   `show_in_multiview: true` on every original scene a shown twin stood for.
4. Remove the twin scenes (`MV Cam 1..7`, `MV Moderatori`, every other `MV <scene>` carrying the
   `camera_box_multiview_target` key, empty or not, and a leftover refresh scratch scene), then the
   `MV NDI cam1..7` inputs.
5. Operator-view screenshot of the multiview (labels = program scenes, a cut lights the right cell,
   a click selects the program scene).
6. FULL-bundle deploy (vendored DistroAV + frontend), then the `foh1_video ether2` tx-drop delta.

## Syntax check of `ndi-source.cpp` (no CMake) — issue 1242

CI is the first real compile, but a `g++ -fsyntax-only -std=c++17 -fPIC -Wall -Wextra` of
`vendor/distroav/src/ndi-source.cpp` passes locally (clean, zero warnings, ~seconds) with ONE stub
`obsconfig.h` (the libobs recipe of `obs-drm-output.md`) and these include dirs: the stub dir,
`vendor/distroav/src`, `vendor/distroav/lib/ndi` (the vendored NDI SDK header), `vendor/obs-studio/libobs`,
`vendor/obs-studio/frontend/api`, and `/usr/include/x86_64-linux-gnu/qt6` plus its `QtCore`, `QtGui`,
`QtWidgets`, `QtNetwork` subdirs. Put the command in a scratch script FILE (the worktree guard refuses
an inline include-array). A patch that is removed wholesale (no later commit touched the file) is
cleanest as `git checkout <last pre-patch rev> -- <file>`, proven by an empty `git diff <rev>`,
then this syntax check, then the pwsh mirrors in both windows-genlock*.yml and the Rust/python pins.

## Router entry (moved from CLAUDE.md, issue 1552)

- DistroAV NDI receiver-thread lifecycle (a `break` never clears `s->running`, so `ndi_source_update` can't revive a dead thread → permanent reattach-proof black; retry-in-place not break; the #767 watchdog makes the reset path reachable unattended; the std-only decision-helper gate pattern; do not conflate with the #1096 finder-poison wedge; #1080/#1097); issue 1242: no receiver parks any more + the one-time strih-snv migration runbook of the low-bandwidth removal → `.claude/rules/distroav-receiver-lifecycle.md` (auto-loads on its `paths:`)
