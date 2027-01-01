# Deployment Targets

## Windows Targets (DanteSync)

**PTP grandmaster = `video-clock.lan` (DNS name, never a literal IP — #1307, owner directive 2026-09-13).**
Today it resolves to `10.77.9.230` = the Yamaha console's **AIC128-D Dante card** (primary port MAC
`00:1D:C1:08:02:15`, mDNS `foh-card-snv`, `foh-abl-yamaha-accelerator` until 22.12.2026), pinned by a MikroTik static DHCP lease +
static DNS entry. The retired literal `10.77.9.184` was only where that card's DHCP lease used to sit;
when it moved (2026-09-13) every `gm_allowlist: ["10.77.9.184"]` node silently fell to NTP-only for
hours. Every consumer resolves the name through `scripts/lib/rig-grandmaster.sh`; the fleet's
dantesync `system.gm_allowlist` carries the resolved IPv4 until zbynekdrlik/dantesync#113 lets it
carry the hostname (rollout tracked in #1307). Verify live: `getent hosts video-clock.lan` +
`tcpdump -i enp2s0 udp port 319` must show PTP from that address only.

| Host | IP Address | Status | Notes |
|------|------------|--------|-------|
| stagebox1 | 10.77.9.237 | Active | SSH: newlevel/newlevel |
| strih (Windows STRIH-SNV PC) | (was 10.77.9.202) | RETIRED 20.9.2026 (M4) | The Windows strih cutter PC, retired at the M4 cut-over (issue 1317): its role AND its address 10.77.9.202 now belong to **strih-snv** (the Linux notebook, table below). Its row is REMOVED from `scripts/lib/obs-fleet.sh` (not flipped to `retired` -- the role already lives on strih-snv), so no dev1 watchdog dials a Windows strih any more. |
| ableton-foh | 10.77.7.30 (`fohabl.lan`, audio VLAN) | Active | SSH: master/master — the FOH Ableton PC that HOSTS the AIC128-D card (dantesync client of strih, never a master: it is on another VLAN, owner ruling 15.9.2026 on issue 1297). 10.77.9.230 is NOT this PC — it is the card's own video-VLAN port (see the grandmaster note above); the card's audio-VLAN port is 10.77.7.104 (MAC 00:1D:C1:08:02:14, one card, two ports, one clock) |
| mbc | 10.77.7.32 (static since 10.12.2026; 10.77.7.232 before) | Active | SSH: newlevel/newlevel — Master Broadcast Console: Ableton DAW doing the FINAL stream audio mastering; plugin latency deliberately aligned to EXACTLY 1s (the reason stream PGM's genlock hold ≈ 1000 − camera-path ≈ 925ms); the A/V-sync mic feeds INTO an Ableton channel here (was found muted 2026-07-12 — check this channel first when the measurement audio is silent). IP MOVED 2026-07-13: was 10.77.9.232 (a ping to the OLD IP falsely reads as "box off" — it is normally ON); `mbc.lan` resolves correctly, verify with `getent hosts mbc.lan` before declaring it down |
| stream-snv (Windows hostname `STREAM`) | 10.77.9.24 | Active | SSH: newlevel/newlevel. Fleet row name `stream-snv` since issue 1414 (`<role>-<venue>`; was `stream`). |
| bridge | 10.77.9.201 | Active | SSH: newlevel/newlevel |
| resolume-snv | (was 10.77.9.21) | SOLD 31.12.2026 | The Windows graphics PC, erased and sold (issue 1599). SongPlayer and Resolume Arena run on songs-snv, the wall's three monitors hang on cam3 (vdisplay). |
| iem | 10.77.9.231 | Active | SSH: iem/iem |
| songs-snv | 10.77.9.26 (`songs-snv.lan`) | Active | The Windows graphics PC since 31.12.2026: SongPlayer, WallSong and Resolume Arena. songplayer's session looks after it, nothing from here logs in. Clock: its own dsync. |
| piano | 10.77.9.236 | Offline | SSH: newlevel/newlevel |

### strih-snv — Linux notebook replacing the Windows strih PC (issue 1317)

| Host | IP Address | Status | Notes |
|------|------------|--------|-------|
| strih-snv | `10.77.9.22` (issue 1584 SNV renumber 14.12.2026, static in the OS; Dante leg `10.77.7.22` static; `10.77.9.202` from the M4 cut-over 20.9.2026 until then; was `.203` during the parallel run; hostname `strih-snv` (issue 1414 named every box `<role>-<venue>`; the box ran as `strih-lx` until the live rename on that ticket); **Ubuntu 26.04 LTS resolute** — owner ROZHODNUTÉ 18.9.2026; the rig DNS answers `strih-snv.lan` and the old `strih.lan` with the fact address, yet scripts dial the IP; override with `STRIH_LX_IP`) | Active (production strih since M4, 20.9.2026) | SSH: newlevel/newlevel. **Since M4 (20.9.2026) strih-snv IS the production cutter and the ONE dantesync NTP master (`server` role); the parallel-run sentence after next is HISTORY.** The Linux (Ubuntu 26.04) notebook that took over the strih cutter/mix role from the Windows STRIH-SNV PC (formerly 10.77.9.202). HISTORY -- owner ruling 16.9.2026: it ran **IN PARALLEL** with the Windows PC until tuned — the Windows PC stayed the production cutter, the ONE dantesync NTP master, and kept emitting its own `STRIH-SNV (...)` names; the notebook was a dantesync CLIENT and emitted namespaced NDI outputs under its then-hostname so the wire never carried two senders of one name. Since issue 1414 the notebook itself emits `STRIH-SNV (...)`. Provisioned from a 26.04 live stick by `scripts/install-imag-nb.sh` (release-derived HWE kernel) → `scripts/setup-strih.sh` → `scripts/verify-strih.sh` (`.claude/rules/strih-linux-provisioning.md`). Fleet: `scripts/lib/obs-fleet.sh` row `strih-snv|10.77.9.22|linux-genlock|always` (issue 1317 M4 cut-over; the earlier `.lan|...|traveling` row read the production strih as away), in the network-reach / bundle-state / obs-liveness / genlock-lock / render-freeze / audio-lag / ndi-portmap facets, NOT vb-matrix (Windows-only) or av-step (stream only) — `.claude/rules/obs-fleet-list.md`. Genlock build = the `obs-genlock-linux-x86_64-strih` CI artifact **built on the `ubuntu-26.04` runner** (issue 1317: the box runs 26.04, whose ffmpeg/Qt sonames differ from noble — a 24.04-built bundle would crash OBS at load, so `setup-strih.sh`/`verify-strih.sh` gate the bundle's `TARGET-RELEASE` marker vs the box `/etc/os-release` VERSION_ID and fail closed on a mismatch), ENABLE_BROWSER=ON (obs-browser + CEF, chrome-sandbox setuid). Program audio = MiniFuse 4 USB → PipeWire (NO Dante on the strih PC; PipeWire replaces VB-Matrix). Arena stays on the Windows PC (Spout has no Linux); its cg feed reaches strih-snv over NDI. |

## Camera Targets (camera-box)

| Device | IP Address | Status | Notes |
|--------|------------|--------|-------|
| CAM1 | 10.77.9.61 | Active | SSH: root/newlevel (ro-root appliance like the whole fleet — deploy normally; the old "READ-ONLY reference" note meant the ro filesystem, NOT "skip deploys") |
| CAM2 | 10.77.9.62 | Active | SSH: root/newlevel |
| CAM3 | 10.77.9.63 | Active | SSH: root/newlevel |
| CAM4 | 10.77.9.64 | Active | SSH: root/newlevel |
| CAM5 | 10.77.9.65 | Active | SSH: root/newlevel; fleet grew 4->6 (#451), fully provisioned |
| CAM6 | 10.77.9.66 | Active | SSH: root/newlevel; fleet grew 4->6 (#451), fully provisioned |
| CAM7 | 10.77.9.67 | Active | SSH: root/newlevel; BUILT 2026-07-14 (M.2 internal disk, setup-device.sh CAM7, verify-device ALL CLEAR 21/21); NOT yet wired into strih OBS (no 'NDI cam7' input/scene) nor CAMERA_SET/sweep — integration is the follow-up |

### Grabber cards — LIVE fleet assignment (verified 2026-07-12 via V4L2 `card` string, #728)

**A physical card can move between boxes without the hostname changing — this table can drift.**
`grabber_model_for_hostname` in `vstack:av/capture/src/capture_rate_health.rs` is the OPERATIONAL/historical
convention only; the code no longer trusts it blindly — `capture_rate_health::resolve_grabber_model`
resolves the ACTUAL runtime card via `capture::query_card_name` (VIDIOC_QUERYCAP) at every boot and
prefers that over this table whenever it's available. Re-verify with
`v4l2-ctl -d /dev/videoN --info | grep 'Card type'` (or read `/sys/class/video4linux/videoN/name`)
before trusting this table for anything operational.

| Device | Grabber model | Capture node | Notes |
|--------|---------------|--------------|-------|
| CAM1 | Elgato 4K S | /dev/video0 | Swapped in 2026-07-12 (was ShadowCast 2, #728); capture node RENUMBERED from /dev/video1 -> /dev/video0 by 2026-07-13 (#744) — exactly the "can drift" case above; `scripts/recording-e2e.sh` no longer hardcodes a node, see `scripts/lib/v4l2-neutral.sh` |
| CAM2 | Elgato Cam Link 4K (owner swap 2026-09-03; was ShadowCast 2 — the hostname→model table is stale, runtime detection is authoritative, #728/#729) | /dev/video0 | Swapped |
| CAM3 | ShadowCast 2 | /dev/video0 | Unchanged |
| CAM4 | NZXT Signal HD60 | /dev/video0 | Unchanged, no V4L2 picture controls exposed |
| CAM5 | ShadowCast 2 | /dev/video0 | Swapped in 2026-07-12 (was Elgato 4K S, #728) — this is the SAME physical unit that used to sit in CAM1 |
| CAM6 | Elgato 4K S | /dev/video0 | Renumbered from /dev/video1 (#744, verified live 2026-07-13, same class of drift as CAM1) |
| CAM7 | Elgato 4K S | /dev/video0 | New box built 2026-07-14 |

## Linux OBS Targets (camera-box, #458)

| Host | IP Address | Status | Notes |
|------|------------|--------|-------|
| imag-nb | 10.77.9.182 | RETIRED 16.9.2026 | RETURNED to the owner 16.9.2026 (10.77.9.182 dark), issue 1316. The IMAG role returns on a NEW notebook next year — re-provision via `setup-imag.sh` + the imag-nb-20260915 backup, then flip `scripts/lib/obs-fleet.sh`'s imag row `retired`→`always` + remove the `imag:`/`imag-nb:` acks from `rig-fleet.txt`. Role address ownership: `scripts/imag-host.sh`. (Was: 60fps IMAG OBS box, genlock hot-swap over PPA base #460; dev1 key-based SSH for drift-guard --check-imag #541.) |

## Important Notes

- **Always use IP addresses**, not `.lan` hostnames (DNS may not resolve)
- Camera devices use `mount -o remount,rw /` (not `rw-mode` command)
- Windows targets use `newlevel` user (not `root`)
- imag-nb (Linux OBS) also uses `newlevel` user (live-verified SSH login), same as most Windows targets
