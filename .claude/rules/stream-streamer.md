---
paths:
  - "scripts/lib/stream-streamer.sh"
  - "scripts/lib/released-app.sh"
  - "scripts/stream-program.sh"
  - "scripts/streamer-release.pin"
  - "scripts/streamer_rig_facts.py"
  - "scripts/lib/rig-mode-streamer.sh"
  - "tests/python/test_stream_streamer_1744.py"
  - "tests/python/test_stream_program_1744.py"
---

# streamer beside OBS on a stream box (issue 1744)

streamer (its own repository) takes over the broadcast from OBS (owner 28.12.2026). On stream-snv it makes it since
1.1.2027 and OBS is the reserve (owner, streamer issue 8); on stream-pp it lies there switched off. setup-strih step 16p installs, verify-strih item 52 grades. Every box of the role `stream` has it.

- **The change is one command on the box, `stream-program obs|streamer|status`**, kept over a reboot. Never a bare
  `systemctl start streamer.target`: it goes back to OBS when streamer does not come up. It interrupts the broadcast.
- **It tells Restreamer too** (`broadcast.app`, issue 1779), else the end of a broadcast counts there as an outage and
  Facebook gets the outage clip. A program started past `stream-program` leaves Restreamer on the wrong one.
- **They refuse each other, and OBS wins a doubt.** No part of streamer starts while OBS runs or obs-rig does not say
  plainly `off`; a target has no condition of its own, so `streamer.target` requires `streamer-gate.service`. OBS refuses
  only while `streamer-engine.service` is active.
- **The way back for people is the on/off of OBS in dcontroller** (`PUT :8899/api/state` "on", issue 1759): the page runs
  `stream-program obs` first, outside of streamer, so it works when streamer hangs. OBS goes on with the broadcast that
  streamer had, and broadcasts too when streamer cannot say it (it goes to the box's own Restreamer; out of there only
  while an event runs). The scene stays as OBS comes up with it. The answer is a 202 at once; `/api/status` says while it
  goes on, and is `bad` for 10 minutes when it failed.
- **A new version runs after `systemctl --user try-restart streamer.target`**, which does nothing while it is off. The setup
  does it by itself when something changed, so an install under a streamer that makes the broadcast interrupts it.
- **The options come from the facts OBS uses** (delays, port, key, network card); the next setup run overwrites
  `~/.config/streamer/*.env`. Its Dante device `<box>-streamer`
  hears RX1 and RX2 of OBS (`--hears`); a subscription made in Dante Controller is kept and counts more.
- **What people change on its page (Nastavenia) counts more than `engine.env`** and stays over new versions, so a
  value read back there may differ from the facts and is no fault.
- **Its engine runs at real-time priority 10** (issue 1777): the session allows it softly as 0, so OBS gets none (issue 1357),
  and only the engine's unit asks. Without the grant it goes on with a warning in its log.
- **Back to 0.12 or older:** its engine ends at an option it does not know, `--keep-free-gb` belongs into `out.env`
  there, and `~/.local/state/streamer/settings.json` is copied away first (issue 1747; its docs/INSTALL.md).
- **Back to a version with fewer services** (before 1.1.0 no `streamer-final`, before 0.10.0 no `streamer-ndi`): `systemctl --user disable --now` that service
  first, else systemd starts it for ever.
- Its page is a window on the screen, `window-streamer.service` (issue 1762): never a name with `streamer-` in front,
  `stream-program` waits for the end of all of those.
- `scripts/lib/released-app.sh` is shared with vswitcher: a change there needs both test files.
- **TEST, EVENT and the event contract ask the stream computer who makes the broadcast** (issue 1759,
  `scripts/lib/rig-mode-streamer.sh`): with streamer, the steps of the OBS there fall away and `scripts/streamer_rig_facts.py`
  reads streamer's API. A code left in the picture is looked for in its live view, PRO included while it is only a small
  source. EVENT ends a broadcast or recording that a test left; what people began streamer refuses to a tool, and EVENT fails by name.
- **smixer makes the sound of the broadcast on stream-snv itself** (issue 1793, from 3.1.2027; its own session installs it). A
  restart of that computer, of dsync or of the network card silences the stream: one line on dcontroller#375 before.
- **The rate of its picture is nobody's fact** (issue 1794): people change it on streamer's page while it runs, 19 Mbit/s until
  then, and since 1.2.0 the engine ends at once with `--picture-bits`. Verify asks for no number. The install removes
  `90-rate-trial.conf`, which has that option in it.
