---
paths:
  - "scripts/release_test_gate.py"
  - "tests/python/test_release_test_gate_1642.py"
  - ".github/workflows/ci.yml"
---
# A release waits for dcontroller's release test (issue 1642)

The job `release-test` in ci.yml (push to `main` only) starts dcontroller's test after `deploy-fleet` and
`release-tag` waits for its pass. How the test works: dcontroller's `rig/README.md`, "The release test".

- **It measures what runs on the rig, never a candidate.** The gate compares the report's versions with the
  pins of the commit. `deploy-fleet` installs only the cameras' capture program; every other pin (vswitcher,
  OBS, intercom, shading, tally) has to run at SNV **before** the merge, also one that is switched off (OBS on
  strih-snv).
  `python3 scripts/release_test_gate.py ready` on dev1 names what is missing; run it before the merge.
  `deploy-fleet` runs it again and ends red before the test is asked for (issue 1754).
  vswitcher, the intercom's hub for vswitcher and the tally on strih-snv, streamer on stream-snv, and vcapture, the intercom, the tally light and the relay on the cameras of
  `scripts/mediabox-install-boxes.txt` install themselves from the bundle of the merge (issue 1791): their new pin need
  not run before it, and that step waits for them up to 100 min. One that is switched off waits and ends that step red. A hold or booking of the computer
  by anybody, ours too, makes them wait: book the test's hour so that 45 min before it are free.
- **An event at SNV** (running, or beginning within 125 min) or a rig held for two hours ends it without a
  measurement. Start the job again afterwards (`gh run rerun <id> --failed`); the tag follows on its pass.
- **A push to `dev` while it waits cancels the main run** (airuleset's clean-up after a push takes the runs of
  ancestor commits). Push nothing until the release is out.
- **Token:** `START_DCONTROLLER_TOKEN` in the environment `start-runs` lets only `main` in and lives for an
  hour, so nothing on `dev` can prove it, and only the first step uses it. A refused start (401) = rerun.
- **Not measured there:** the colours and the imag screens.
