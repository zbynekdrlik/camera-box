---
paths:
  - "scripts/frozen-input-alert-watchdog.sh"
  - "scripts/lib/frozen-input-health.sh"
  - "systemd/frozen-input-alert-watchdog.*"
  - "systemd/frozen-strih-input-alert-watchdog.*"
---

# stream FROZEN-INPUT alert watchdog (#1052 — network-reach watchdog PHASE 2)

Phase-2 of `.claude/rules/network-reach-watchdog.md` (#1001). Reachability alone classifies a box
REACHABLE/UNREACHABLE — it is blind to a box that is fully REACHABLE while its NDI input is silently
frozen on the last frame (the #767 receiver-rebind class: the cambox is fine but stream's DistroAV
receiver froze). Emit-freeze (#944) is CAMBOX-side and never fires for a receiver-side freeze. This
watchdog watches per-source ADVANCEMENT on the receiver (stream) and pages when an expected-live
input stops advancing while both boxes are reachable.

## The tap: genlock-fifo `received=` per-source counter (NOT screenshot-hash, NOT burn-decode)

Every genlocked source prints `genlock-fifo audit '<src>': received=N …` to the stream OBS log
~every 5 s (`GENLOCK_AUDIT_LOG_INTERVAL_NS`, `vendor/obs-studio/libobs/obs-source.c`). `received=` is
the cumulative count of frames the FIFO RECEIVED from the source, so a frozen input STOPS advancing
it. Chosen over the two alternatives on purpose:

- **NOT `GetSourceScreenshot` hash-delta** (what `frozen-camera-gate.py` #365 does for strih cameras):
  a live-but-STATIC source (a held program slide / a genuinely still shot) repeats identical PNG
  bytes and reads as FROZEN — a false page during a real event. `received=` counts network arrivals,
  not pixels, so it is immune to that. Screenshot-hash also needs an OBS-WS connection + per-source
  scene activation each pass (heavier; perturbs a live box).
- **NOT QR/burn-decode advancement** (the ticket's own sketch): heaviest, and TEST-mode only — an
  event run has burns OFF, blind exactly when coverage matters. The `received=` tap works in BOTH
  test and event mode (inherent genlock telemetry — no burns, no warm-up).

Per-pass state model (avoids the audit's ~5 s intra-log cadence trap entirely): sample the newest
`received=` per watched source ONCE per pass, PERSIST it (`recv_<key>`), compare to the prior pass.
`curr==prev` = FROZEN; `curr>prev` = ADVANCING; `curr<prev` = counter reset (OBS restarted) → UNKNOWN
(reseed, never page); no prior / unreadable current → UNKNOWN. The pure classifier is
`frozen_input_classify <prev> <curr> <expected_live> <sender_reachable>` in
`scripts/lib/frozen-input-health.sh` (tested exhaustively in
`tests/harness_frozen_input_health_1052.rs`).

## Scope + the NO-DOUBLE-PAGE guard — reuse #1001's on-disk state, never re-probe

- **Expected-live scope = the watched-source LIST** (`FROZEN_INPUT_SOURCES`, default `NDI 2ME PGM`).
  Only list inputs you expect continuously live; an idle input that may legitimately stop is simply
  not listed (the seam returns SKIP for `expected_live != 1`).
- **No double page:** before deciding, read issue-1001's OWN state file (`alerted_<box>`) — never
  re-probe. If the SENDER (`strih`, which produces `NDI 2ME PGM`) OR the RECEIVER (`stream`) box is
  CONFIRMED unreachable there, #1001 already owns the page and a frozen input is a downstream
  symptom → SKIP. Only "both boxes reachable BUT the input frozen" pages — exactly this class.

## Reuse the shared dev1-side alert framework — never invent a second mechanism

Same shape as `network-reach-alert-watchdog.sh` and the imag-obs/imag-power/optical-chain siblings: a
`set -uo pipefail` (NOT `-e`) systemd timer, a PURE decision lib, `airuleset.py notify` from dev1.
Reuse `scripts/lib/obs-watchdog-decision.sh` `obs_watchdog_confirm` (2-pass confirm) +
`obs_watchdog_alert_throttle` (~1 h re-alert). Per-source state
(`recv_/confirm_/alert_sig_/alert_passes_/alerted_<key>`, key = source name sanitized to `[A-Za-z0-9_]`)
so multiple sources page independently; an ADVANCING pass clears that source's confirm+throttle and
fires a one-shot recovery ("advancing again") ping.

## The best-effort probe — one FLAT ssh OBS-log tail, NEVER nested PowerShell

The counter is read with one flat `sshpass -p … ssh newlevel@stream 'powershell -NoProfile -Command
"gc (gci $env:APPDATA\obs-studio\logs\*.txt | sort LastWriteTime | select -last 1).FullName -Tail
N"'` — a session-agnostic FILE read, allowed for a headless dev1 watchdog per
`.claude/rules/win-ssh-vs-mcp.md`. `$env:APPDATA` has no spaces so NO inner double-quotes are needed
→ no nested-PowerShell trap (`.claude/rules/rig-state-inspection.md`). A failed read → empty sample →
the seam returns UNKNOWN → NEVER a false page (this is why the probe stays out of the pure lib and is
unit-tested only via the seam, exactly like #1001's `probe_ping`/`probe_tcp`). Override the whole read
with `FROZEN_INPUT_PROBE_CMD` (run with `<receiver_ip> <source>`, stdout = raw log text) for a
`--dry-run` smoke test or a future alternate tap.

- **Blind-tap visibility (never a silent UNKNOWN):** fail-safe-to-UNKNOWN alone would let a source
  whose audit label never matches (a rename / re-create / drop-from-scene, or a `FROZEN_INPUT_SOURCES`
  drift) stay UNKNOWN forever and never page while the watchdog looks green — the "silent unknown" the
  standing rig-degradation-alert rule forbids. So the watchdog counts CONSECUTIVE BLIND probes (keyed
  on the PROBE returning no usable value, NOT on the verdict — a first-sample / counter-reset UNKNOWN
  with a real reading proves the tap works and resets it) and fires ONE "tap broken" WARN past
  `TAP_BROKEN_THRESHOLD` (~2 h). A SKIP pass (a box down per #1001, no probe) leaves the counter
  untouched.

- **A Linux OBS box is read over HTTP (issue 1567):** its `:8899` snapshot serves `genlock_audit_lines`, the
  newest audit line per input of the log's last 800 lines. Server down, snapshot stale or facet absent =
  no data (UNKNOWN, the blind counters count it), never an ssh fallback. Two passes that saw the same
  `snapshot_epoch` hold one sample: the second is UNKNOWN, never FROZEN. Seam: `FROZEN_INPUT_FETCH_CMD`.

## Byte-safety of the received= extraction (#1258 layer 2)

`probe_received`'s extraction (grep the newest `genlock-fifo audit '<source>':` line, then sed out
the `received=` digits) runs `LC_ALL=C grep -aF ... | LC_ALL=C sed -n ...` — NOT plain grep/sed.
PowerShell 5.1's `gc` (no `-Encoding`) re-encodes a non-ASCII glyph anywhere in the fetched tail
(e.g. the approx-sign in `(approx F frames @ ...)`) as invalid UTF-8; in this fleet's UTF-8 locale,
plain grep then flags stdin BINARY (empty extraction) and plain sed's trailing `.*` leaves line-tail
garbage after the digits -- either way the value reads as "none" downstream. Full root cause + the
fix pattern: `.claude/rules/mv-reverify-escalate.md` “Layer 2” section. Never re-add a plain
(non-`LC_ALL=C`) grep/sed on this extraction.

## Install

Install on dev1 like the siblings: `systemctl --user enable --now frozen-input-alert-watchdog.timer`
(units in `systemd/`). Runs entirely dev1-side (one ssh log read to the reachable stream box);
nothing new is deployed to strih/stream. Smoke-test with
`FROZEN_INPUT_PROBE_CMD=<stub> scripts/frozen-input-alert-watchdog.sh --dry-run`.

## #1069 — the STRIH cambox-INPUT instance (SAME script, ENUMERATE mode)

The #1052 watchdog above watches the STREAM box + only `NDI 2ME PGM`. A wedged strih DistroAV
receiver (issue-1096: `genlock-fifo audit 'NDI camN': received=` FROZEN — the line KEEPS printing
with a stuck value — while strih keeps compositing the frozen frame into program) is a DIFFERENT
hop that #1052 / #1001 / #391 are all blind to. #1069 closes it with a SECOND INSTANCE of the SAME
`frozen-input-alert-watchdog.sh` (`systemd/frozen-strih-input-alert-watchdog.{service,timer}`),
NOT a duplicate script — set via env:

- `FROZEN_INPUT_RECEIVER=strih|10.77.9.202` + `FROZEN_INPUT_SENDER=strih` — read strih's OBS log;
  the no-double-page guard keys on strih (#1001 does not track the cambox senders).
- `FROZEN_INPUT_ENUMERATE=1` — derive the watched cambox set from the live OBS log EACH PASS (never
  a static cam-number list; the set moves with `CAMERA_ACTIVE_SET` / provisioning). The rig-verified
  cambox labels are `NDI cam1`..`NDI camN`; `NDI 2ME PGM (mv)` / `NDI 2ME PVW` are the program /
  preview feeds and are excluded. Enumeration self-filters to the EXPECTED-LIVE set: a source only
  prints an audit line while OBS receives it, and a WEDGED receiver KEEPS printing the line with a
  stuck `received=` (#1096) so a frozen input stays enumerated → the classify flags it FROZEN, while
  a legitimately-removed source simply drops out (no false page).
- `FROZEN_INPUT_ALERT_TAG=#1069` + a strih-OBS-restart `FROZEN_INPUT_CURE_HINT` — ALERT-ONLY (the
  ticket asks for an alarm, not auto-restart): the cure is EMBEDDED in the alert text (obs-liveness
  #391 convention). A wedged strih receiver only recovers via an OBS restart — reattach / recv-rebuild
  are ineffective (#1096).
- A distinct `FROZEN_INPUT_ALERT_STATE_FILE` (so the two instances' per-source + enum-blind state
  never collide), while the #1001 no-double-page state file stays the SHARED default.

### Reuse, never re-implement (the round-24 building blocks)

- The received=-DELTA verdict = the SAME `frozen_input_classify` the #1052 stream instance uses (the
  4-way FROZEN/ADVANCING/UNKNOWN/SKIP with the expected_live + sender_reachable gates). NOT a second
  delta impl — `mv_reverify_wedge_verdict` (#1093, WEDGE/NO_WEDGE binary) is the E2E-harness sibling
  of the SAME concept; the watchdog reuses the gated classify because the alert framework consumes it.
- The strih OBS-log RAW read (for enumeration) reuses `mv_reverify_probe_raw`
  (`scripts/lib/mv-reverify-escalate.sh`, #1093) — the flat session-agnostic `sshpass … powershell …
  -Tail` tail — NOT a third ssh-tail. Per-source `received=` reads keep the #1052 `probe_received`
  (already reads the RECEIVER box's log = strih here). Both overridable (`FROZEN_INPUT_ENUMERATE_CMD`
  / `FROZEN_INPUT_PROBE_CMD`) for the stubbed end-to-end test.

### The enumeration filter + the fail-loud blind guard

- Pure `frozen_input_cambox_sources [include_regex] [exclude_regex]` in
  `scripts/lib/frozen-input-health.sh` (defaults `cam` / `2me|pgm|pvw|multiview|preview|program`,
  case-insensitive; `|| true` makes "no match" a normal exit-0, not a pipefail failure — callers key
  on the empty OUTPUT). Tested in `tests/harness_frozen_input_enum_1069.rs` (the pure filter +
  the whole watchdog ENUMERATE pass end-to-end with stubbed I/O).
- A failed/empty enumeration is NEVER a silent green (burn-target FAIL-CLOSED + rig-degradation
  rule): `enumerate_and_guard` counts consecutive-ZERO-source passes (only when the receiver is
  reachable) and fires ONE fail-loud "enumeration blind" WARN past `FROZEN_INPUT_ENUM_BLIND_THRESHOLD`
  (~2h), latched, reset the moment a real enumeration returns. The per-source tap-broken WARN (#1052)
  still covers a single source whose audit line vanishes while others enumerate.

### Install

`systemctl --user enable --now frozen-strih-input-alert-watchdog.timer` (units in `systemd/`; 5-min
cadence, offset from the #1052 stream instance). Dev1-side only; nothing deployed to strih. Smoke-test:
`FROZEN_INPUT_ENUMERATE=1 FROZEN_INPUT_RECEIVER='strih|10.77.9.202' FROZEN_INPUT_SENDER=strih FROZEN_INPUT_ALERT_TAG='#1069' FROZEN_INPUT_ENUMERATE_CMD=<stub-prints-raw-log> FROZEN_INPUT_PROBE_CMD=<stub> scripts/frozen-input-alert-watchdog.sh --dry-run`.

## The JPEG XS path follows the resolver (issue 1387 slice 3)

On a JPEG XS venue the on-air inputs are `JXS PGM src` (stream) and `JXS camN src` (strih); the JPEG XS
source writes the same `genlock-fifo audit '<input>'` lines, so the tap, the classify, the confirm, the
SKIP gate and the `frozen-input-$RECEIVER_NAME-$source` dedup key are unchanged -- only WHICH inputs.

- `resolved_required_sources` (the watchdog) runs the E2E's ONE resolver,
  `scripts/lib/program-inputs.sh` `program_inputs_resolve` + `camera-set.sh` `camera_strih_input`, in its
  command substitution's subshell (sourced at CALL time, so sourcing the watchdog in a test stays
  side-effect-free). Local fact-file reads only. The venue's two hosts: the receiver's own address for its
  role, the fleet default for the other (`FROZEN_INPUT_STRIH_HOST` / `FROZEN_INPUT_STREAM_HOST` override).
- stream instance (static mode): the default source becomes the resolved stream program input; an
  explicit `FROZEN_INPUT_SOURCES` still wins.
- strih instance (enumerate mode): `frozen_input_watch_list` (frozen-input-health.sh, pure) puts every
  declared `JXS camN src` FIRST, then the enumerated names. A declared input whose audit line is absent
  is still watched, so it reaches the tap-broken WARN instead of silently never being watched. A box-down
  pass (issue 1001) still watches nothing.
- An NDI venue resolves nothing (both instances as before); a resolve the facts refuse is ONE WARNING
  line and the NDI defaults stay.
- Tests: `tests/python/test_frozen_input_jxs_1387.py` (the real watchdog, stubbed probe / enumeration /
  notify, the committed fact files; an NDI venue = TEST-NET hosts).
- **ONE read per pass, at nice 19** (issue 1387, owner 1.11.2026: no watchdog may risk a frame).
  `main` calls `pass_log_fill` once, outside any command substitution, when a real read is needed
  (no `FROZEN_INPUT_PROBE_CMD`, or enumerate mode without `FROZEN_INPUT_ENUMERATE_CMD`); the
  enumeration and every `probe_received` extract from `PASS_LOG`. It is a bounded tail
  (`read_receiver_log`: one HTTP read of a Linux box's snapshot since issue 1567, whose server runs at
  nice 19; the Windows PowerShell read unchanged). One read per pass, was 1 + one per watched input (6 on the
  JPEG XS strih). A failed read is EMPTY: every input UNKNOWN, the blind counters count it, no retry
  per input. A box-down pass reads nothing. A direct `probe_received` call outside a pass (the issue
  1258 / 1259 / 1360 harnesses) still reads by itself. Tests:
  `tests/python/test_frozen_input_one_read_1387.py` (a PATH-stubbed curl that serves the real
  facet over a fixture log; any ssh login fails the test).

### bash quoting traps hit while building this (both cost a live debug loop)

- An apostrophe inside a `"${VAR:-default}"` default OPENS a single-quote context even within double
  quotes (`"${X:-a source's b}"` → `unexpected EOF looking for matching '`) — the parser then drifts
  and reports the syntax error at a much later `(`/line. Phrase env-default strings WITHOUT an
  apostrophe (`"the OBS receiver for the frozen source"`, not `"the frozen source's OBS receiver"`).
- A grep-filter pipeline exits 1 on "no match"; under `set -o pipefail` that fails the whole pipeline.
  A pure text FILTER whose empty result is a NORMAL outcome must end `|| true` so callers under
  pipefail (and the pure-fn test) do not read "nothing matched" as an error.

## Router entry (moved from CLAUDE.md, issue 1552)

- dev1-side reachability + frozen-input alert watchdogs (probe-FROM-dev1, shared confirm/throttle, per-box/per-source state) → `.claude/rules/network-reach-watchdog.md` (reachability, #1001) + `.claude/rules/frozen-input-watchdog.md` (phase-2 frozen-input via the genlock-fifo `received=` tap + the no-double-page guard, #1052) (both auto-load on their `paths:`)
