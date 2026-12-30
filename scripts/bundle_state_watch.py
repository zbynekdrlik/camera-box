"""Issue 1642 -- what the dev1 watchdogs know about a running OBS, as sentences for `GET :8899/api/status`.

`Watch` is owned by bundle_state_status.ObsStatus: `feed` gets every new log line of the collector's 10 s pass,
`problems` runs at the end of that pass and its answer is published with the other facts. The parsers are the
:8899 ones and the limits are the watchdogs' own (their pure *_decision.py), so the status and a watchdog that is
still running can never disagree. No log read, no gather and no OBS-WebSocket; the one read is the count of OBS's open
files, every HANDLES_EVERY_S.
"""
from __future__ import annotations

import collections
import json
import re
import statistics

import audio_lag_decision
import audio_mixer_decision
import av_step_decision
import measurement_audio_decision
import obs_handles_decision
import stream_output_verdict as sov
from bundle_state_audio import _AUDIO_MIX_LATE_RE, _AUDIO_STALL_RE, _AUDIO_TS_LAG_RE
from bundle_state_av_offset import (
    AV_OFFSET_BASELINE_WINDOW_S,
    av_offset_quality_age_from_log,
    av_offset_quality_from_log,
    av_offset_series_from_log,
)
from bundle_state_genlock import genlock_lock_facet_from_log, relock_bursts_from_log
from bundle_state_host import linux_obs_handles

LOCK_LOST_S = 60.0        # two status lines (one per 30 s): a camera switched on is locked again by then
LOCK_LINE_MAX_AGE_S = 180.0
RELOCK_KEEP_S = 600.0     # a relock storm older than this is over
MV_WINDOW_S = 60.0        # a `multiview-audit` line per 5 s
MV_MIN_LINES = 6
MIX_HOLE_KEEP_S = 300.0   # a hole is over when it is counted, so it is said this long
BURN_AGE_S = 25.0         # a rendered burn logs a line per 10 s
SILENT_S = 60.0
SAMPLER_MAX_AGE_S = 60.0  # the sampler writes every 2 s
HANDLES_EVERY_S = 300.0   # the watchdog's timer
NETWORK_KEEP_S = 600.0    # a card that dropped for a second is said this long (issue 1553)
_MV = re.compile(r"multiview-audit: monitor=(\d+) .*?rendered_fps=([\d.]+) target=([\d.]+) floor=([\d.]+)")
_MIX = re.compile(r" mix_peak_dbfs=(-?[\d.]+|none)")  # obs v0.4.100 (obs#177), a line per 10 s
_NETWORK_SAID = {
    "back": ("warn", "Sieťová karta {} sa odpojila od počítača a vrátila sa"),
    "link": ("warn", "Sieťová karta {} stratila spojenie"),
    "gone": ("bad", "Sieťová karta {} chýba"),
}
_LOCK_REASONS = {
    "clock": "hodiny počítača nie sú zosynchronizované",
    "output": "výstup neposiela časové značky",
    "no_genlock": "žiadny vstup nemá zapnutú synchronizáciu",
    "no_input_locked": "nedrží sa žiadny vstup",
    "input_unlocked": "nedržia sa vstupy",
    "ntp_failed": "počítač nevie prečítať presný čas",
    "qpc_drift": "hodiny počítača skočili",
    "audio_pairing": "zvuk vstupu nejde spolu s jeho obrazom",
    "audio_unexpected": "hrá vstup, ktorý má byť ticho",
    "media_clock": "hodiny zvuku sa rozchádzajú s hodinami obrazu",
}


class Watch:
    """The newest OBS run. Every method runs in the collector's pass only."""

    def __init__(self, role, handles_reader=linux_obs_handles):
        self.role, self.handles_reader = role, handles_reader
        self.network, self.network_drops = [], []  # the card's, not the OBS run's
        self.new_run()

    def new_run(self):
        self.lock = None              # (t, state, reason, [unlocked inputs])
        self.unlocked_since = None
        self.lags, self.stalls = {}, collections.deque(maxlen=2)
        self.mixed_late, self.holes = None, collections.deque()  # the last count, (t, how many new)
        self.relocks, self.dock = collections.deque(), collections.deque()
        self.monitors = {}
        self.burn_at = None
        self.mix = None               # (t, peak dBFS or None = unknown) of OBS's own mix, before the encoder
        self.on_air, self.sound, self.silent_since, self.unmeasured_since = False, None, None, None
        self.handles_ref, self.handles_at, self.handles_growing = (None, None, None), None, 0
        self.handles_problem = None

    def feed_program(self, now, on_air, sound):
        """The stream box only: ON_AIR = OBS publishes to restreamer, SOUND = (epoch, dBFS) of the program that
        leaves OBS (the sampler's file), None on a box without a sampler or with one that EVENT mode switched off: then
        OBS's own level in the Dante status line speaks."""
        sound = self.mix if sound is None else sound
        self.on_air, self.sound = on_air, sound
        unmeasured = on_air and sound is not None and sound[1] is None
        self.unmeasured_since = (self.unmeasured_since or now) if unmeasured else None
        silent = (on_air and sound is not None and sound[1] is not None and now - sound[0] <= SAMPLER_MAX_AGE_S
                  and sound[1] <= measurement_audio_decision.PROGRAM_DIGITAL_SILENCE_DB)
        self.silent_since = (self.silent_since or now) if silent else None

    def feed_network(self, now, row):
        """The network card of this box (the collector's read of this pass)."""
        found = sov.network_drops(self.network + [row])
        self.network_drops = [d for d in self.network_drops if d[2] != "gone" and d[0] >= now - NETWORK_KEEP_S] + found
        if row.get("ok"):
            self.network = [row]
        elif self.network:
            self.network = [self.network[0], row if len(self.network) == 1 else self.network[1]]

    def feed(self, line, epoch_of):
        """One log line. EPOCH_OF(line) dates it (called only for a line that is kept)."""
        if "genlock-lock-json:" in line:
            self._feed_lock(line, epoch_of(line))
        elif "audio-telemetry #800 '" in line:
            m, t = _AUDIO_TS_LAG_RE.search(line), epoch_of(line)
            if m and t is not None:
                self.lags[m.group(1)] = (t, int(m.group(2)))
        elif "dante-input status:" in line and self.role == "stream":
            m = _MIX.search(line)
            # issue 1765: OBS measures the level in its Dante sender (obs#223); a box without one is not measured here.
            unmeasured = m and m.group(1) == "none" and " tx_track=0 " in line
            t = epoch_of(line) if m and not unmeasured else None
            if t is not None:
                self.mix = (t, None if m.group(1) == "none" else float(m.group(1)))
        elif "audio-telemetry #800 mix:" in line:
            m, t = _AUDIO_MIX_LATE_RE.search(line), epoch_of(line)
            if m and t is not None:
                self._feed_mix_late(t, int(m.group(2)))
        elif "audio-stall #1367" in line:
            m, t = _AUDIO_STALL_RE.search(line), epoch_of(line)
            if m and t is not None:
                self.stalls.append((t, int(m.group(1)), int(m.group(2)), m.group(3)))
        elif "genlock-relock '" in line:
            self._keep(self.relocks, line, epoch_of)
        elif "av-sync-dock: " in line and self.role == "stream":
            self._keep(self.dock, line, epoch_of)
        elif "[burn] burned QR" in line:
            self.burn_at = epoch_of(line)
        elif "genlock: measurement burn OFF" in line:
            self.burn_at = None
        elif "multiview-audit:" in line:
            m, t = _MV.search(line), epoch_of(line)
            if m and t is not None:
                rows = self.monitors.setdefault(m.group(1), collections.deque())
                rows.append((t, float(m.group(2)), float(m.group(3)), float(m.group(4))))

    def _feed_mix_late(self, t, count):
        """COUNT grows for one audio session; a lower one is a new session, whose own holes count from zero."""
        before, self.mixed_late = self.mixed_late, count
        new = 0 if before is None else count - before if count >= before else count
        if new:
            self.holes.append((t, new))

    @staticmethod
    def _keep(dq, line, epoch_of):
        t = epoch_of(line)
        if t is not None:
            dq.append((t, line))

    def _feed_lock(self, line, t):
        facet = genlock_lock_facet_from_log(line)
        if facet is None or t is None or not facet["state"]:
            return
        # a recent event is a repeated or lost frame of one input: the input's own line says that
        good = facet["state"] == "LOCKED" or facet["reason"] == "recent_event"
        off = [n for n, i in (facet["inputs"] or {}).items()
               if i.get("connected") and not i.get("idle") and not i.get("locked")]
        self.lock = (t, facet["state"], facet["reason"], off)
        self.unlocked_since = None if good else (self.unlocked_since or t)

    def problems(self, now, settled, newest):
        """[(health, sentence)] at NOW. SETTLED = when the start of this OBS run stops being excused, NEWEST = the
        last line of the pass (the parsers measure ages against it)."""
        self._prune(now)
        if now < settled:
            return []
        found = [self._lock(now), *self._lag(now), self._mixer(now, settled), self._mix_holes(settled),
                 self._relock(settled, newest), self._av_step(newest), self._handles(now),
                 *self._multiview(now, settled), self._silent(now), self._burn(now), *self._network()]
        return [p for p in found if p]

    def _prune(self, now):
        for dq, keep in ((self.relocks, RELOCK_KEEP_S), (self.holes, MIX_HOLE_KEEP_S),
                         (self.dock, AV_OFFSET_BASELINE_WINDOW_S), *((rows, MV_WINDOW_S) for rows in self.monitors.values())):
            while dq and dq[0][0] < now - keep:
                dq.popleft()

    def _lock(self, now):
        if self.unlocked_since is None or now - self.unlocked_since < LOCK_LOST_S:
            return None
        t, state, reason, off = self.lock
        if now - t > LOCK_LINE_MAX_AGE_S:
            return None  # no newer line: old news; a silent log has its own sentence
        why = _LOCK_REASONS.get(reason, reason or "dôvod OBS neuvádza")
        names = f" ({', '.join(off)})" if off and reason in ("input_unlocked", "no_input_locked") else ""
        return "bad" if state == "UNLOCKED" else "warn", f"OBS stratilo synchronizáciu obrazu: {why}{names}"

    def _lag(self, now):
        for src, (t, lag) in sorted(self.lags.items()):
            if audio_lag_decision.classify(lag, 1, age_s=now - t) == "LAGGING":
                yield "bad", f"Zvuk {src} v OBS mešká {lag / 1000:.0f} s"

    def _mixer(self, now, settled):
        if len(self.stalls) < 2 or self.stalls[-1][0] < settled + 60:
            return None  # the first dump after a start covers a part of a minute
        t, ticks, over, tick_ms = self.stalls[-1]
        got = audio_mixer_decision.classify_mixer(ticks, over, None, tick_ms, now - t, 1, log_head_age_s=0)
        if got["verdict"] == "STALLED":
            return "bad", f"Zvuk v OBS stojí už {now - t:.0f} s"
        if got["verdict"] == "BEHIND":
            return "bad", f"Zvuk v OBS nejde správnou rýchlosťou: {ticks} blokov za minútu, má byť {got['expected_per_min']:.0f}"
        if got["verdict"] == "OVERLOADED":
            return "warn", f"OBS nestíha zvuk: {over} oneskorených blokov za poslednú minútu"
        return None

    def _mix_holes(self, settled):
        n = sum(new for t, new in self.holes if t >= settled)
        return ("warn", f"Zvuk programu mal výpadok, počet: {n}") if n else None

    def _relock(self, settled, newest):
        lines = [line for t, line in self.relocks if t >= settled]
        bursts, _ = relock_bursts_from_log("\n".join(lines))
        if not bursts or int(bursts) < 1:
            return None
        return "warn", f"Obraz v OBS sa po zaseknutí opakovane zosynchronizoval, za posledných 10 minút {bursts}-krát"

    def _av_step(self, newest):
        if not self.dock:
            return None
        text = "\n".join([line for _, line in self.dock] + [newest])
        med, base, pin, stable, age, n_recent, n_base = av_offset_series_from_log(text)
        mad, matched = av_offset_quality_from_log(text)
        facts = {"av_offset_recent_med_ms": med, "av_offset_base_med_ms": base, "av_offset_pin": pin,
                 "av_offset_pin_stable": stable, "av_offset_age_s": age, "av_offset_n_recent": n_recent,
                 "av_offset_n_base": n_base, "av_offset_recent_mad_ms": mad,
                 "av_offset_recent_matched_min": matched, "av_offset_quality_age_s": av_offset_quality_age_from_log(text)}
        got = av_step_decision.analyze(json.dumps({k: v for k, v in facts.items() if v != ""}), 1)
        if got["verdict"] != "STEP":
            return None
        return "warn", f"Zvuk a obraz sa voči sebe posunuli o {abs(got['step_ms']):.0f} ms"

    def _silent(self, now):
        if not self.on_air or self.sound is None:
            return None
        if now - self.sound[0] > SAMPLER_MAX_AGE_S:
            return "warn", "Nevie sa, či má vysielaný program zvuk: jeho meranie nebeží"
        if self.unmeasured_since is not None and now - self.unmeasured_since >= SILENT_S:
            return "warn", "Nevie sa, či má vysielaný program zvuk: jeho meranie nič neprijíma"
        if self.silent_since is None or now - self.silent_since < SILENT_S:
            return None
        return "bad", f"Vysielaný program nemá zvuk už {now - self.silent_since:.0f} s"

    def _burn(self, now):
        if not self.on_air or self.burn_at is None or now - self.burn_at > BURN_AGE_S:
            return None
        return "warn", "Vo vysielanom obraze je testovací kód"

    def _network(self):
        for what, card in sorted({(what, card) for _, card, what in self.network_drops}):
            health, text = _NETWORK_SAID[what]
            yield health, text.format(card)

    def _handles(self, now):
        if self.handles_at is not None and now - self.handles_at < HANDLES_EVERY_S:
            return self.handles_problem
        self.handles_at = now
        got = obs_handles_decision.classify(obs_handles_decision.reading(self.handles_reader() or {}), 1, now,
                                            self.handles_ref)
        self.handles_ref = got["next_ref"]
        verdict = got["verdict"]
        self.handles_growing = self.handles_growing + 1 if verdict == "GROWING" else 0
        self.handles_problem = None
        if verdict == "CEILING":
            self.handles_problem = ("bad", f"OBS má otvorených priveľa súborov ({self.handles_ref[1]}), treba ho reštartovať")
        elif self.handles_growing >= obs_handles_decision.DEFAULT_GROWTH_CONFIRM:
            hours = got["hours_to_cap"]
            self.handles_problem = ("warn", "OBS otvára stále viac súborov"
                                    + (f", limit dosiahne asi o {hours:.0f} h" if hours is not None else ""))
        return self.handles_problem

    def _multiview(self, now, settled):
        for monitor, rows in sorted(self.monitors.items()):
            kept = [r for r in rows if r[0] >= settled]
            if len(kept) < MV_MIN_LINES:
                continue
            fps = statistics.median(r[1] for r in kept)
            if fps < kept[-1][3]:
                yield "warn", f"Multiview na monitore {monitor} je pomalý: {fps:g} z {kept[-1][2]:g} snímok za sekundu"
