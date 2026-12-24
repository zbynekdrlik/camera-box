---
paths:
  - "scripts/program_audio_tones.py"
  - "scripts/dante_loss_figures.py"
  - "scripts/lib/program-audio-tones.sh"
---

# Every sample of the program sound, cam2 -> FOH -> mbc -> the stream's recording (issue 1659)

Two checks, both fail the run, and anything but PASS is a failure:

- **Tones** (`program_audio_tones.py`): cam2 plays 17527 + 18428 Hz only while the E2E records (owner, 23.12.2026; never
  in standing TEST mode). The recording needs AAC at 320 kb/s: at 160 the codec cuts above ~17 kHz. The strih's
  recording can never have them: its sound is `PA 0DB`, FOH's mix for the hall, without cam2 (measured 24.12.2026). The speed wanders by
  up to ~150 ppm before OBS (cam2's USB sound card is the suspect, not proven), and a limiter ducks the tones ~10 dB at
  each marker. A detector that compares with one fixed rate reports both as faults.
- **Counters** (`dante_loss_figures.py`): mbc and band Live on FOH, dstack v0.6.332+. The ids come from dasio (address
  in hex + the number of the device); a PC with several devices answers with any of them when the id is missing. Master
  Ableton on FOH plays on the Yamaha card and counts nothing: a loss there shows in the tones only.

Before any sound from cam2 outside the E2E look at restreamer's pending jobs, not only at the lease: on 24.12.2026 a trial
of 75 s went into the last seconds of its Facebook test.
