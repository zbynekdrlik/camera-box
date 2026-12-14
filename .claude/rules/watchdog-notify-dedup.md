---
paths:
  - "scripts/*-watchdog.sh"
  - "scripts/*-alert-watchdog.sh"
  - "scripts/cam-disk-guard.sh"
  - "scripts/rig-status.py"
  - "scripts/av_sync_measure.py"
  - "tests/python/test_notify_dedup_key_sweep_1206.py"
---

# Alert-watchdog Discord notify: stable --dedup-key + machine-channel recovery (#1206)

Every `python3 "$NOTIFY" notify --body ...` call in an alert-watchdog is a phone ping to the owner.
Keyless notify is the #1 fleet phone-flood (airuleset #704/#705: this repo was 76% of delivered
pings — one stuck state re-pinged ~288×/day, because airuleset's own auto-dedup can only collapse a
KEYLESS body into a ~5-min window). The doctrine (analyze-not-ping, airuleset #704/#693):

## The two rules — apply to EVERY new watchdog notify call-site

1. **ALERT class → a STABLE per-incident `--dedup-key`.** A genuine actionable incident (🚨 / ⚠️
   degraded/tap-blind / 🛟🧹 one-shot auto-action on prod) pings ONCE; a repeated IDENTICAL state
   then EDITS the existing airuleset card instead of re-pinging (its 14-day marker TTL). The key
   MUST be:
   - **Stable across repeats of the SAME incident** — no per-pass component (no timestamp, no
     fps/count that flips across a rounding boundary), so the watchdog's own ~20-min throttle
     re-fire becomes a silent card edit, not a new ping.
   - **Distinct per genuinely-different incident** — include the box/source/verdict/leg where the
     watchdog is per-box/per-source (`obs-liveness-$box`, `asio-starve-$source`,
     `frozen-input-$RECEIVER_NAME-$source`, `optical-chain-$verdict`, `avsync-heartbeat-$leg`), and
     use a distinct slug per distinct alert TYPE in a multi-alert script
     (`imag-power-{journal,throttle,render-churn}`, `avsync-lineup-{liveness,preflight-nogo}`).
   - Built from a variable actually IN SCOPE at that call-site. For a shared emit helper
     (`fire_notify`, `alert`, `throttled_notify`, `process_leg`), pass/derive the key there — never
     re-inline the notify.

2. **RECOVERY / STATUS class → NEVER a phone ping.** The ✅ "back to normal / serving again / OK
   again / reachable again" latch pings, "still down" repeats, and periodic OK/health lines go to
   the MACHINE channel only: keep (or add) a `log "RECOVERY: ... machine-channel only (#1206)"`
   journal line and DROP the `notify --body` call. The dry-run `[dry-run] WOULD send recovery ...`
   decision log stays (tests pin it). Do NOT change the recovery DECISION logic (`recovery_latch_fires` in
   `scripts/lib/watchdog-common.sh`, or a watchdog's own `*_recovery_decision` lib function).

The emoji is the discriminator in practice: **🚨/⚠️/🛟/🧹 = ALERT (keyed ping); ✅ = RECOVERY
(machine-channel, no ping)**.

## Production-critical class: time-bucketed re-ping (owner ruling 2026-09-13, #1307)

Rule 1 above ("a STABLE per-incident `--dedup-key`, no per-pass component") is the DEFAULT and holds
for every watchdog EXCEPT one deliberately-carved class. Owner ruling (ROZHODNUTÉ on #1307, verbatim:
*„aj ntp aj ostatne veci bez ktorych nevie produkcia bezat spravne musi notifikovat … nech kazdu
minutu chodia notifikacie ze nemaju dante clock … byt o tom dokolecka notifikovany"*): a
**production-critical** condition — one the fleet cannot run production without, whose loss is
INVISIBLE without a page (a lost dante clock, a foreign/missing grandmaster, an NTP step-storm) — must
be **RE-pinged repeatedly while it PERSISTS**, not paged once and then silently card-edited forever.

Mechanism (no new notify channel, no raw webhook): keep `airuleset.py notify --dedup-key`, but make
the key **time-bucketed** — `<incident-key>-<floor(now/REPING_INTERVAL_S)>` (`REPING_INTERVAL_S`
default 600 s, floored at 60 s). Within one bucket an identical state still EDITS the card (no flood);
every new bucket is a FRESH ping. Recovery stays exactly rule 2 — ONE machine-channel log line, never
a phone ping.

**The bucket key is built by ONE shared helper — the ONLY sanctioned way to time-bucket (#1308).**
Never hand-roll the `-<floor(now/interval)>` suffix or a second bucketing implementation:
- **bash:** `scripts/lib/obs-watchdog-decision.sh :: watchdog_notify_key <incident-key> <now_epoch>
  [interval_s]` — every alert-watchdog already sources that lib. Wrap the existing stable key:
  `--dedup-key "$(watchdog_notify_key "network-reach-$box" "$(date +%s)")"` (the interval comes from
  `$REPING_INTERVAL_S`, the ONE shared env name, default 600, floored 60). (`dantesync-clock-alert-
  watchdog.sh` buckets via its `bucketed_key` helper, which also calls `watchdog_notify_key`.)
- **python:** `scripts/watchdog_reping.py :: notify_key(base, now, interval)` — the byte-for-byte twin
  (a parity pytest diffs the two); `dantesync_clock_decision.dedup_key` delegates to it.

**The production-critical class (#1308) is these 10 dev1 watchdogs** — the faults the fleet cannot run
production without, invisible without a page:

| watchdog | ticket | fault |
|---|---|---|
| `dantesync-clock-alert-watchdog.sh` | #1307 | PTP clock loss / GM move / DNS / NTP storm / dantesync-dead -- since issue 1545 a confirmed clock loss in a venue that is in a production ALSO goes out as ONE airuleset `page:dante-clock-<venue>` per venue (the class the owner policy lets through) |
| `genlock-lock-alert-watchdog.sh` | #1299 | fleet genlock UNLOCKED/DEGRADED |
| `network-reach-alert-watchdog.sh` | #1001 | strih/stream unreachable |
| `bundle-state-alert-watchdog.sh` | #732 | :8899 bundle-state server down |
| `obs-liveness-watchdog.sh` | #391 | broadcast-OBS render wedge |
| `audio-lag-alert-watchdog.sh` | #1226 | OBS audio-timeline lag / band drift |
| `ndi-portmap-alert-watchdog.sh` | #1181 | NDI sender port-map moved |
| `imag-obs-alert-watchdog.sh` | #882 | imag OBS down / latency-drift / restart-storm |
| `measurement-audio-alert-watchdog.sh` | #1310 | mbc measurement-audio chain digital-silent (TEST-gated) |
| `audio-mixer-alert-watchdog.sh` | issue 1381 | an OBS audio mixer off real time (BEHIND / OVERLOADED), an obs-vban sender losing audio (VBAN_LOSS) or the mix buffering ratcheted above its start (RAISED) -- audible on air |
| `obs-handles-alert-watchdog.sh` | issue 1406 | an OBS process leaking handles (GROWING over 3 passes / over the CEILING) -- it freezes at the per-process cap mid-production |
| `stream-output-stuck-alert-watchdog.sh` | issue 1460 | the stream OBS output stuck (render / stream frames / bytes still, or reconnecting) while the program is `PRO` and streaming -- delivered through the airuleset `page:` class (`page:<box>-output-stuck`), the one class the owner policy lets through, ships DISABLED |
| `capture-loss-alert-watchdog.sh` | issue 1592 | camera frames lost at a cambox INPUT (capture lost / dropped / corrupted grew), one page per camera per 10-min window with a loss -- `page:capture-loss-<cam>:<watchdog_notify_key bucket>` |
| `obs-loss-alert-watchdog.py` | issue 1553 | JPEG XS / Dante / genlock packet loss on an OBS input of either venue, re-paged every 10 min while it lasts -- `page:obs-loss-<box>` (stable key, airuleset buckets it per 10 min) |

(`measurement-audio-alert-watchdog.sh` is EVENT-gated on `rig-mode-state.sh` like splitter-port #1290
— the QPSK marker only sounds in TEST — but its FAULT is production-critical: a silent measurement
instrument means the next production's A/V-sync can't be verified. The rig-mode gate and the
fault-criticality axis are ORTHOGONAL — this one is TEST-gated AND time-bucketed.)

**`avsync-heartbeat-alert-watchdog.sh` (#812) LEFT the class (issue 1441, owner 28.10.2026: "len
podstatne hlasky"):** a dead A/V measurement pages only during a production (SNV rig EVENT mode, PP
streaming, `scripts/lib/avsync-production.sh`) and once per incident, with the STABLE key
`avsync-<venue>-heartbeat-<leg>`. The lineup file's liveness + offset arms are production-gated the
same way; its offset arm keeps its bucket.

The DIAGNOSTIC / TEST-mode watchdogs stay one-ping-per-incident (a stable key, NO bucket): cadence
(#794), frozen-input (#1052), splitter-port (#739), grabber-stuck (#1128), imag-power (#1040),
ndi-halving (#1203), optical-chain (#860), obs-burn-reconcile (#1060), mv-fps (#771),
netcfg-audit (#797), rig-status (#787), **asio-starve (#1023)** and **vb-matrix (#1227)**. Do NOT
time-bucket any of these — the exception is NARROW.

**Split file — `av-step-alert-watchdog.sh` (#1319):** the #1267 STEP arm stays DIAGNOSTIC (a stable
`av-step-$box` key, one ping per incident), but the SAME file now also carries the production-critical
absolute A/V-offset BAND arm, whose OUT_OF_BAND page (`av-band-$box`) TIME-BUCKETS via
`watchdog_notify_key` — A/V-sync measurement is production-critical (issue 1308), so it re-pings
"dokolečka" while the stream offset stays outside the E2E-aligned band. The file is therefore
allowlisted in the #1206 sweep; allowlisting the FILE permits the bucketed band line without requiring
the step line to bucket (the sweep is file-scoped, not key-scoped).

**Split file — `avsync-lineup-alert-watchdog.sh` (#1331):** the #813 GO/NO-GO + liveness arms keep
STABLE keys (`avsync-lineup-liveness`, `avsync-lineup-preflight-nogo`), but the SAME file now also
carries the production-critical OFFSET ALARM arm, whose on-air rozladenie page (`avsync-offset-stream`)
TIME-BUCKETS via `watchdog_notify_key` (`fire_offset_notify`) — the SyncNet-measured stream A/V offset
being out of band during a LIVE stream is the same production-critical A/V-sync-measurement class as
av-step's band arm above, so it re-pings "dokolečka" while it persists. The re-ping doctrine's
quality-gated-input rule (the 16.9 storm caveat) is met by the arm's confidence floor
(`OFFSET_CONF_FLOOR`, cross-ref `av_sync_measure.py` `CONF_MIN=4.0`): a low-confidence verdict is
SUPPRESSED (log-only), never a page. The file is allowlisted in the #1206 sweep exactly like av-step
— only the offset line buckets, the liveness/preflight lines stay stable.

**asio-starve (#1023) and vb-matrix (#1227) were RE-classified OUT of production-critical (#1308 step-3,
owner ruling 14.9.2026 „5 A"):** VB-Matrix on the stream box is NOT production audio — its
`ASIO Input Capture` input is muted and lives only in scene `party`, and the `StartVBMatrix` task has
been disabled since 3.9. So the two watchdogs that observe that chain guard a diagnostic signal, not a
production one; their ALERT `--dedup-key` is back to the stable per-incident form (`vb-matrix-$box`,
`asio-starve-$source`, `asio-starve-tap-$source`) and both stay DISABLED on dev1 (strih-only enable is
a supervisor call).

The sweep below allowlists the 10 EXPLICITLY (CLASS-based) and **rejects a bucketed key in any
NON-allowlisted script**, so the exception is intentional and visible, never a silently-weakened
invariant.

**Delivery-layer caveat (#1308):** wrapping the key does NOT change a watchdog's own confirm/throttle
detection — the 9 wrapped bash watchdogs still gate their notify CALL through `obs_watchdog_alert_
throttle`, so their effective re-ping cadence is `max(throttle interval, bucket interval)` (the
bucketed key just turns each throttled re-fire into a fresh ping instead of a silent card edit). Only
`dantesync-clock-alert-watchdog.sh` fires every confirmed pass (no throttle), so the bucket alone sets
its cadence. Tightening a specific watchdog to the exact 600 s cadence is a per-watchdog throttle tune,
out of #1308's delivery-layer scope.

## Enforcement

`tests/python/test_notify_dedup_key_sweep_1206.py` is a static sweep that auto-discovers
every `scripts/**` file emitting `notify --body` (and rig-status.py's `subprocess.run` list form)
and asserts (A) every surviving emit carries `--dedup-key`, (B) no emit body contains ✅. A new
watchdog that adds a keyless notify, or phone-pings a ✅ recovery, fails this test in CI. It joins
bash `\` line-continuations, so the `--dedup-key` may sit on its own continuation line.

## Scope

Delivery layer ONLY. Detection/confirm/throttle lives in `scripts/lib/obs-watchdog-decision.sh`
(shared) + the recovery decision (`recovery_latch_fires` in `scripts/lib/watchdog-common.sh`, or a
watchdog's own `*_recovery_decision` lib function) — do not touch it for a notify change. NEVER edit
airuleset itself; `--dedup-key` is an existing airuleset `notify` flag ("same key sends once").

## A RAW-webhook emitter is INVISIBLE to this sweep — route the default through airuleset notify (#1207)

The sweep above discovers ONLY `notify --body` (bash) / `subprocess.run([... "notify" ... "--body"
...])` (py) call-sites. An alert emitted through a RAW Discord webhook — a bare
`urllib.request.urlopen()` / `requests.post()` to a `--webhook` URL, with no airuleset in the path —
is completely invisible to it, so it gets NO `--dedup-key` enforcement and no analyze-not-ping
doctrine, and it re-POSTs a repeated identical state with nothing collapsing it. `av_sync_measure.py`
was the last such emitter (#1207); the 22 systemd watchdogs never had this shape.

The fix pattern (delivery layer only — never touch the detection/threshold logic):

1. **Route the DEFAULT through airuleset notify with a stable per-kind `--dedup-key`** (the two rules
   above apply unchanged: ALERT → stable key like `av-sync-measure-verdict`; a ✅ recovery would go to
   the machine channel). Add ONE `deliver_alert(args, kind, text)` seam and route every call-site
   through it, so the key is derived in one place.
2. **Write the airuleset call as a LITERAL `subprocess.run([...])` with `(` immediately followed by
   `[`** — that exact shape is what makes THIS sweep's `.py` discovery regex
   (`subprocess\.run\(\[(.*?)\]`) auto-find and enforce it. A variable-list form
   (`cmd = [...]; subprocess.run(cmd)`) is NOT discovered — the sweep would silently skip it, exactly
   the invisibility this section is about. (`test_sweep_covers_the_known_alert_watchdogs`'s `len >= 20`
   + expected-subset stay green; adding one more emitter only grows the set. av_sync_measure is now the
   24th.)
3. **If the tool keeps a raw `--webhook` as an EXPLICIT opt-in override** (a manual/hand-run tool),
   that raw branch still can't carry `--dedup-key`, so give it its OWN simple in-process per-kind
   throttle (`_WEBHOOK_LAST_SENT` + `WEBHOOK_THROTTLE_S`, ~20 min mirroring the watchdogs' re-fire
   cadence) so a sustained state in a `--loop` doesn't re-POST every round.

Test the seam behaviorally (monkeypatch `subprocess.run` + `notify_discord`), not just via the static
sweep — the sweep proves the key is PRESENT, the behavioral test proves the DEFAULT actually routes
to airuleset and the webhook branch actually throttles (see
`tests/python/test_av_sync_measure_notify_dedup_1207.py`). Beware a NEW default-path delivery that
fires on a path an existing test already exercised with `webhook=None` (av_sync_measure's
`one_measurement` now delivers on the default path when `|offset| >= threshold`, so the #805
calibration-log tests had to stub `deliver_alert` to avoid firing a real notify).

## Production-critical re-ping needs a QUALITY-GATED input — the 16.9.2026 night storm (135 pages)

The 10-min re-ping class did exactly what the ruling asks, on THREE inputs that were false or stale: a CUMULATIVE widget term (`qpc_drift_ms`, unbounded on a disciplined clock → 38 pages), an estimator with MAD as wide as the band (the av-sync dock, ±40 ms → 78 pages), and a stale checked-in baseline (port map → 14 pages). Rule for every production-critical watchdog: (1) never feed the verdict a cumulative/since-start quantity — windowed rates + steps only; (2) an estimator-fed verdict carries its own quality gate (MAD/sample-count) and reads LOW_QUALITY (log-only) when it fails; (3) a baseline-fed verdict is re-captured in the same sitting as any deploy that legitimately moves the baseline. A storm of true-by-construction pages is a defect of the INPUT, not a reason to relax the re-ping.

## Router entry (moved from CLAUDE.md, issue 1552)

- Alert-watchdog Discord notify discipline (EVERY `notify --body` = a phone ping: ALERT class gets a STABLE per-incident `--dedup-key` — box/source/verdict/leg-scoped, no per-pass component — so a repeated identical state EDITS the airuleset card instead of re-pinging; RECOVERY/status ✅ pings go to the machine channel (`log` line) NOT the phone; 🚨/⚠️/🛟/🧹=keyed-ping, ✅=log-only; delivery-layer only, detection untouched; enforced by `tests/python/test_notify_dedup_key_sweep_1206.py`; airuleset #704/#705, #1206. **PRODUCTION-CRITICAL class (#1308):** the 11 watchdogs whose fault production cannot run without TIME-BUCKET their key via the ONE shared helper `watchdog_notify_key` (bash, in obs-watchdog-decision.sh) / `scripts/watchdog_reping.py` (python twin) → re-ping „dokolecka" while it persists; the sweep allowlist is CLASS-based + rejects a bucketed key in any diagnostic/TEST-mode watchdog) → `.claude/rules/watchdog-notify-dedup.md` (auto-loads on its `paths:`)
