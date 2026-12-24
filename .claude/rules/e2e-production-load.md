---
paths:
  - "scripts/lib/e2e-production-load.sh"
  - "scripts/e2e-load/**"
  - "tests/python/test_e2e_production_load_1569.py"
  - "scripts/recording-e2e.sh"
---

# The full-path E2E runs under the event's load (issue 1569, owner 1.12.2026)

Owner: the E2E sent a black-and-white QR through the cameras while nobody watched the intercom and
nobody read the shading previews, so it never loaded the rig like a service. Every cameraman watches
the intercom preview EITHER on a monitor plugged into his cambox OR on his phone, never both ("zbytocne
10 nahladov"): about two monitors, every other cameraman a phone. Štefan keeps the shading panel open
(every camera's preview) and shades actively.

## What runs, and where

`scripts/lib/e2e-production-load.sh`, called by recording-e2e.sh right before StartRecord
(`e2e_production_load_start ... || exit 1`), stopped right after the window marks
(`e2e_production_load_stop "$OUTDIR"`) and again in cleanup():

| Load | Generator | Runs on |
|---|---|---|
| cambox monitor (HDMI preview) | `ndi-recv-probe '<STRIH_NDI_PREFIX> (interkom)'` (the same NDI receive as the cambox preview, HIGHEST bandwidth) | each monitor cambox, from `/dev/shm` |
| phones | `scripts/e2e-load/phones.sh N`: MJPEG viewers of `http://<strih>:8790/interkom.mjpeg` (640x360 10 fps, ~2.1 Mbit/s each) | the stream box |
| Štefan | `scripts/e2e-load/shading.sh`: the panel preview loop (`POST /api/preview/viewer` + every camera's `preview.jpg`, ~3/s) + one kelvin re-write of the CURRENT value every ~2 s through `PUT /api/cameras/<id>/params` (a camera on program tally is skipped). The kelvin is read from `state.params.kelvin` of `GET /api/cameras`, where bkshading publishes the relay's last read (no top-level `params`: a fake panel serving one kept every real step skipped, steps=0, until dcontroller#259); every camera that got no step is printed as `shading: no step on CAM: <why>` | the stream box |

- From shading v0.2.58 a repeated kelvin is answered without a write to the camera while its automatic grader runs:
  a step counted then loads the panel, not the camera.
- `E2E_LOAD_PHONE_BIN` (scripts/vswitcher-e2e.sh): `intercom-phone` runs in the place of phones.sh, because the hub for
  vswitcher has no MJPEG.
- **A camera whose own monitor shows the intercom gets no `ndi-recv-probe`** (issue 1651): NDI receivers of
  two processes on one box share UDP 5960 and only one gets the picture. The start reads `display.state` of
  vcapture's `:8896/video.json` on the box; `receiving` = it is a monitor of the load as it is (state row
  `own`), its presented pictures must grow, and the report gives their rate. An unreadable page = a NOTE and
  the probe.
- The cameras = `camera_active_excluding "cam2 $PREFLIGHT_EXCLUDED_CAMS"`; the monitors default to the
  first two (`E2E_LOAD_DISPLAY_CAMS` names others), the phones = cameras minus monitors
  (`E2E_LOAD_PHONES` overrides). 5 cameras = 2 + 3, 6 cameras = 2 + 4.
- The phone and shading loops run on the stream box, a LAN client: dev1 reaches the venue through
  routers (the RB4011 VBAN finding), so its MJPEG pulls would measure the WAN.
- One login per box to start, one to prove it runs after `E2E_LOAD_SETTLE_S` (15): a monitor receiver
  must have printed `connected to`, the stream loops' session leaders must live. Anything else = the
  run aborts before StartRecord (`the event load is NOT running`). `E2E_PRODUCTION_LOAD=0` is a loud
  opt-out line, for an ad-hoc run only.
- Each generator is a `setsid` session under `nice -n 10 timeout <secs+60>`, its leader in a pidfile;
  the stop kills the group. phones.sh and shading.sh print their totals on TERM. The stop writes
  `$OUTDIR/e2e-load.txt` (the monitors' last rate line, each phone's connections + bytes, the shading
  previews / steps / errors) and prints it. Fail-open and idempotent.
- `ndi-recv-probe` comes with the pinned probe tools (`CAPTURE_PROBE_TOOLS`, capture-pinned-release.md).
- `camera_resolve` sets `CAMERA_NAME` / `CAMERA_IP`, which recording-e2e.sh uses for the SOURCE
  camera, so the lib resolves the monitor cameras in a subshell (`_e2e_load_cam_ip`). Pinned by the test.

## Measured 1.12.2026 (the manual run of this load, E2E 46715972235, obs v0.4.71)

5 interkom receivers on the camboxes: 17.8 fps each (the intercom is a lower-priority branch; only
the program path into the stream must be lossless, owner 1.12.2026). Under it: burn ids contiguous on
every node, copies/gaps 0/10 windows, A/V PASS, YouTube PASS.

## Tests

`tests/python/test_e2e_production_load_1569.py`: the plan; phones.sh and shading.sh against a fake
panel/hub HTTP server; start + stop under `set -euo pipefail` through a fake `sshpass` that RUNS the
box-side text locally (`E2E_LOAD_CAM_DIR` / `E2E_LOAD_STREAM_DIR` point at temp dirs), incl. a receiver
that never connects and a missing binary; the recording-e2e.sh wiring and the ci.yml artifact.
