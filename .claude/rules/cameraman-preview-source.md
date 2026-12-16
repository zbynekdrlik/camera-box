---
paths:
  - "scripts/lib/display-owner.sh"
---

# Cameraman HDMI preview source — resolved from the LAN, never one baked box name (#1362)

## The rule

Every cambox shows the strih box's `interkom` NDI output on its HDMI monitor. This is the
fleet-wide unconditional preview from the #528 ruling: no per-box config, no env knob. The source
is RESOLVED on every (re)connect by the pure `vstack:av/ndi/src/preview_source.rs`:

0. **The strih behind `strih.lan` (issue 1431, joint events).** The `STRIH-<box> (interkom)`
   output whose NDI address (the finder's `p_url_address`, `ip:port`) is the IP `strih.lan`
   resolves to wins **on sight**, ahead of the preferred name. `strih.lan` is re-resolved on every
   (re)connect (`resolve_strih_lan` in `vstack:cambox/src/ndi_display.rs`, first IPv4), so one router record
   moves the preview with the intercom, the shading registration and the clock. Only a strih
   interkom output counts (never the PGM or a camera at that IP); two at the same IP = the first by
   name. A `strih.lan` that does not resolve, or an IP no strih interkom output is published from,
   leaves rules 1-4 unchanged. Journal: `NDI display: strih.lan resolves to <ip> ...` once per
   change, then `preview source resolved to '<name>', the strih behind strih.lan (<ip>) (#1431)`.
   **Only the default preview follows strih.lan** (issue 1569, `follows_strih_lan` in
   `vstack:cambox/src/ndi_display.rs`). An explicit other `--display` source skips rule 0 and is taken by its exact name.
   Example: cam2's EVENT program monitor, `STRIH-SNV (2ME PGM)`. Rule 0 would replace it with the interkom.
1. The **preferred** name (`DEFAULT_PREVIEW_SOURCE` = `STRIH-SNV (interkom)`, or an explicit
   `--display` / `[display]` source) wins **the moment it is announced**, matched by exact name.
2. Otherwise the **ONE** discovered `STRIH-<box> (interkom)` output is used. The match is exact
   and case-sensitive: the `STRIH-` host prefix plus the ` (interkom)` output suffix, with a
   non-empty host that has no parentheses. It is used **only on the final pass of the find window**
   (`window_elapsed`), so a slow mDNS announce of the preferred box is never pre-empted by a
   sibling strih.
3. **Two or more** such outputs and no preferred one: pick NOTHING. Keep waiting for the preferred
   name and log the candidates once. Never alternate between two strih boxes.
4. Nothing matching: retry on the existing 5 s cadence, exactly as before.

WHY: the preview used to be one exact name (the Windows strih's). When the Windows strih was
replaced by the Linux notebook (M4 cut-over, 20.9.2026), every cameraman monitor went black until a new
binary shipped. The Poprad strih (`STRIH-PP`) will be the next swap, and it now needs no code
change.

**The issue-1414 rename rides this rule.** The Linux strih took the venue name (`strih-snv`, NDI
prefix `STRIH-SNV`) and the preferred name followed. During the roll the two sides may run different
names: a NEW cambox binary on a strih that still runs its pre-1414 hostname finds the ONE old-named
interkom output after the window, and an OLD binary (preferring the pre-1414 name) finds the renamed
`STRIH-SNV (interkom)` after the window. No monitor goes dark in either order, only the first connect
waits the 30 s window (`the_old_named_strih_is_still_picked_after_the_window_1414`,
`an_old_binary_finds_the_renamed_strih_after_the_window_1414`).

## Wiring (where the pieces live)

- `NdiReceiver::connect_with(timeout, label, pick)` (`vstack:av/ndi/src/ndi.rs`) runs the ONE finder loop. On
  every ~1 s pass it hands the discovered sources (`DiscoveredSource`: name + `p_url_address`,
  issue 1431) to `pick(sources, window_elapsed)` and connects to
  the EXACT name returned. A final pass with `window_elapsed == true` is guaranteed before it
  gives up. `NdiReceiver::connect(name)` is a thin wrapper that keeps the old SUBSTRING semantics
  for the probe callers (`probe::reader`, `probe::multi_reader`, `ndi-recv-probe`). Never build a
  second finder just to "list sources": the source struct's name pointers are finder-owned and
  must be used before the next `find_get_current_sources` / `find_destroy`.
- `run_display_loop` (`vstack:cambox/src/ndi_display.rs`) logs a resolution only when it is FINAL (a pick, or
  the end of the window) and differs from the last one logged (`last_resolution` persists across
  reconnects). The decision is the pure `preview_log_level`, so it is unit-tested. Keep any
  new log decision in the pure module, never inline in the closure.
- The preferred name is matched EXACTLY, a change from the old receiver's substring match. A
  partial `--display "STRIH-SNV"` value no longer matches directly: it reaches the strih fallback
  only after the 30 s window, and a partial non-strih value never matches. Journal lines: `NDI display: preview source resolved to '<name>' (#1362)` (INFO),
  the ambiguity / not-found line (WARN), then `NDI display: connected to '<name>' -> framebuffer`.
- `DEFAULT_DISPLAY_SOURCE` in `vstack:cambox/src/main.rs` is sourced from the pure constant. Change the
  preferred strih ONLY there, in `preview_source::DEFAULT_PREVIEW_SOURCE`.

## Verify

- `cargo test --lib preview_source` + `cargo clippy --all-targets -- -D warnings`.
- Live acceptance (supervisor, after the fleet deploy): read the journal on a cambox with a
  monitor (`journalctl -u camera-box | grep 'NDI display'`) for `preview source resolved to
  'STRIH-SNV (interkom)'` + `connected to 'STRIH-SNV (interkom)'`. The deploy's own service
  restart is the test. Never remote-reboot a cambox for it, and after a strih rename the next
  reconnect re-resolves on its own.

## Router entry (moved from CLAUDE.md, issue 1552)

- Cameraman HDMI preview SOURCE resolution (issue 1362: the pure `vstack:av/ndi/src/preview_source.rs` resolver — preferred `STRIH-SNV (interkom)` on sight, else the ONE `STRIH-<box> (interkom)` only after the full find window, 2+ = pick nothing, never a per-box config/env knob; `NdiReceiver::connect_with` finder-loop `pick` seam, `connect` keeps substring semantics for the probes; once-per-change resolution log) → `.claude/rules/cameraman-preview-source.md` (auto-loads on its `paths:`)
