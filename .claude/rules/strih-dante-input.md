---
paths:
  - "scripts/lib/strih-dante-input.sh"
  - "scripts/dante_input_continuity.py"
  - "scripts/lib/program-audio-continuity.sh"
  - "tests/python/test_strih_dante_input_1485.py"
  - "scripts/lib/strih-dante-cpu-leftovers.sh"
  - "tests/python/test_strih_dante_cpu_leftovers_1485.py"
  - "scripts/lib/strih-dante-ptp.sh"
  - "tests/python/test_strih_dante_ptp_1485.py"
  - "tests/python/test_stream_snv_dante_1495.py"
  - "scripts/strih-boxes/stream-snv.env"
  - "tests/python/test_strih_dante_terms_1513.py"
  - "tests/python/test_strih_dante_legless_1536.py"
  - "scripts/lib/strih-box-dante-facts.sh"
  - "scripts/strih-boxes/strih-pp.env"
  - "scripts/strih-boxes/stream-pp.env"
  - "scripts/dante_device_rename.py"
  - "scripts/lib/dante-device-rename.sh"
  - "tests/python/test_dante_device_names_1570.py"
  - "tests/python/test_dante_device_rename_1570.py"
---

# strih-snv's program audio over Dante: the obs release's `dante_input` source (issue 1485)

Owner 2.11.2026: each application is its own Dante device; strih-snv only, PP and the stream role keep
obs-vban. The FOH program (TX `foh-card-snv`, `PA 0DB L` / `R`) reaches the strih OBS through the
Dante device `strih-snv-obs` (`strih-obs` until the SNV line of issue 1570) that the obs release's
`dante-input.so` runs (dstack's dlink).

- **The name is a box fact (issue 1570, owner 30.11.2026; dcontroller#169 relayed the owner's "premenovat
  teraz").** The program device is the ONE `*-obs` entry of `STRIH_DANTE_DEVICES` (`strih_box_obs_devices`, the
  one rule); every reader takes the name from `strih_dante_input_device`, never a literal or the role. The loader
  (`_strih_box_program_device`) allows exactly `<STRIH_ROLE>-obs` or `<box name>-obs` (the box name = the fact
  file's name, which `STRIH_HOSTNAME` must equal) and refuses any other `*-obs` device (another box's, the other
  role's) or a second one. `_strih_box_dante_names_unique` refuses a Dante device name (the intercom's too) that
  another box's fact file also declares, or an unreadable fact file. Names: strih-snv `strih-snv-obs`, stream-snv
  `stream-snv-obs`, strih-pp `strih-pp-obs`, stream-pp `stream-pp-obs`; no duplicate, every name carries its
  venue (test-pinned). The SNV line of issue 1570 (owner rule via dcontroller#169, ROZHODNUTE 7558830879,
  9.12.2026) renamed `strih-obs` / `stream-obs`; the loader still takes the role form (a fact rollback; no box
  declares it). Unreadable facts give no name: no TOML, no manifest, the install fails instead of removing the TOML,
  verify names it, the E2E reads UNKNOWN. The SNV goldens (`tests/fixtures/dante_names_1570`) are the pre-1570
  render with only the device name renamed (the SNV line replaced "SNV byte-identical").
  Names are dcontroller's (`dante-naming`): a new one comes from a dcontroller ticket, never a local choice.
- **The stream role too (issue 1495, owner 9.11.2026: "prechod stream na dlink v obs"):** the program device
  is the box's one `*-obs` device (`strih_dante_input_device`): `stream-snv-obs` on stream-snv (`stream-obs`
  until issue 1570; dstack: distinct from mbc's own device `mbc-snv`). The loader takes it on either role.
  stream-snv keeps its input NAME `mbc` (the measurement watchdog's meter, the av-sync dock, rig-mode's
  `MBC_INPUT_NAME` key on it); the stream manifest carries `program_audio_dante` instead of
  `program_audio_vban` and the role-free seeder switches the kind. Its own consumers:
  - rig-mode TEST #901 item 2: `stream_program_dante_input HOST` (`stream-box.sh`, facts in a subshell,
    `<device> <input>`) -> `obs_phase2.py mbc-input-check --dante-device stream-snv-obs`: kind `dante_input` +
    unmuted (pure `program_audio_vban.mbc_dante_transport_problem`);
  - the E2E continuity gate: the stream log graded `--no-vban` (guard + ASRC + mixed_late on `mbc`) and the
    SAME slice folded through `dante_input_continuity.py --box stream --device stream-snv-obs` (`stream_dante`,
    `stream Dante:`; the strih defaults byte-identical);
  - the site file names the stream mix's transmitter and channels (never in the repo); verify item 9 and
    the TOML follow the device name. Tests: `tests/python/test_stream_snv_dante_1495.py`.
  - verify item 9's per-channel meter row (`strih_program_vban_channels_row`, OBS's own meter of the
    input) runs in the Dante grade too, tagged `(program-dante)` (strih-snv gets it as well). Its verdict
    assumes a stereo input: both site files subscribe 2 channels today; a site file with more RX channels
    needs the row re-checked on the box first (an unused subscription would read as an empty channel).
  - The per-point E2E report names the source `dante_input (stream-snv-obs)` when the block carries
    `stream_dante` (`e2e_report_youtube.py`).
  - Before the first deploy, read `ss -lntup` on stream-snv: the box-wide `ip_unprivileged_port_start =
    319` lets every unprivileged process bind 319-1023 there too (strih-snv's read was 6629102078).
- **Which box:** the fact `STRIH_DANTE_DEVICES` names `strih-snv-obs=arc:cmc:flows`
  (`strih_program_dante_declared`; issue 1519 dropped the RX range: dstack's fixed slot blocks, the ARC port
  in 4440-4471). The loader then requires the VBAN program facts `none` and keeps
  `STRIH_PROGRAM_AUDIO_INPUT` (`ASIO zvuk`) as the input's name; a box with both is refused. A Dante box has
  no leg VBAN sender (issue 1519: dstack's generic leg filter, `obs-vban-receive.md`).
- **The file:** `~/.camera-box/dante-input.toml` of the OBS user, read ONCE at OBS start (no file = no
  device and no source kind). setup-strih step 13 writes it after the leg (`strih_dante_input_install`):
  name `strih-snv-obs` (the facts' device), iface = the leg's (`enp7s0.70`), or on a box with no leg (issue 1536, PP's flat network)
  the rig NIC from `strih_lx_rig_nic` (no leg filter there, `obs-vban-receive.md`), `network_rate = 96000`, no `sample_rate`,
  never `latency_ms` (obs v0.4.27 refuses it), the named latency terms + the program TX from the box facts
  (the bullet below), the fact's arc / cmc / flows ports, never `rx_port_base` or `tx_port_base` (issue 1519,
  obs v0.4.28: unset = the slot's fixed block from the ARC port; a kept base warns), one `[[subscribe]]` per RX
  channel. Another box removes a file
  carrying our header and leaves an operator's own.
- **The named latency terms + the program TX (issues 1510 + 1513, obs v0.4.27 / dstack 244).** Four
  required facts, the last of the key list: `STRIH_DANTE_NETWORK_LATENCY_MS` (a, one of Dante Controller's
  0.25 / 0.5 / 1 / 2 / 5) -> `network_latency_ms`, `STRIH_DANTE_RECEIVE_BUFFER_MS` (b, 0 < ms <= 50, up to 6
  decimals, no leading zero: TOML refuses `05.0`) -> `receive_buffer_ms` (both written as TOML floats), `STRIH_DANTE_TX` (`none` or two DIFFERENT labels
  `L,R`, 1..31 characters each, no quote or backslash) + `STRIH_DANTE_TX_TRACK` (1..6) -> `tx = ["L", "R"]` + `tx_track`
  (`strih_dante_input_terms_toml`, before the `[[subscribe]]` tables). The loader
  (`_strih_box_dante_terms_ok`): a program device needs (a) and (b) explicit; a TX needs both labels, a
  track and an explicit (b) (without it dlink lowers P to 8.365 ms); a box without a program device sets all
  four `none` (so a VBAN rollback of stream-snv is the three VBAN facts + `STRIH_DANTE_DEVICES=none` + these
  four `none`). strih-snv (stream-snv until issue 1553 added its +10 ms resend reserve, P 23.041666 ms): (a) 1 + (b) 12.041666 = P 13.041666 ms, exactly the earlier default
  (no latency change, owner rule); only stream-snv sends `PGM L,PGM R` track 1 (mbc Live RX
  5/6, owner yes on issue 1513). A change of (a) or (b) is an owner decision. Clocks + latencies:
  `.claude/rules/audio-clock-map.md` ("The named Dante latency terms"). Tests:
  `tests/python/test_strih_dante_terms_1513.py`.
- **Resend on request (issue 1553, dstack#524, owner 8.12.2026 08:15 CET, dstack issuecomment-7509292167).** dstack
  v0.6.264 (obs v0.4.82) asks a source device again for a lost packet when the device's STATE file
  `~/.camera-box/dante-input.state.toml` (beside the TOML; `deny_unknown_fields`, `name` / `rx` / `tx` required, rewritten
  whole by dlink on a controller change) names it in `resend_from`; an older dstack REFUSES a state file holding the key.
  - The fact `STRIH_DANTE_RESEND_FROM` (right after `STRIH_DANTE_RX_STAMP_MARGIN_MS`; `none` or Dante device names,
    `none` without a program device): stream-snv `smixer-snv` (the stream's sender since 26.12.2026), stream-pp `soundgrid-pp`, every other box `none`.
    The link costs stream-snv +10 ms of (b) (P 23.041666 ms); its A/V compensation is the mbc sync offset (123 -> 113),
    never the program pin (whole frames, issue 1482).
  - Step 13 (`strih_dante_input_state_install`, after the TOML, through `scripts/dante_state_resend.py`): no file + a link =
    the file dlink derives with no file (`name`, `config_name`, `rx`, `tx`) + `resend_from`, our header first (dlink's
    save drops comments, so a header-first file is ours and is re-rendered from the config; with `none` it is removed);
    a dlink-owned file gets ONLY the key upserted / removed, re-parsed and refused unless nothing else changed; a symlink,
    a non-regular or unparseable file is refused; an already-matching file is never touched (mode / owner kept). The
    fact on while the obs pin's `OBS_RELEASE_DSTACK_VERSION` is below v0.6.264 refuses (rc 1): the pin must move first.
  - Verify item 9: `(program-dante) resend state` (the file against the fact) and `resend links` (dlink's start line
    `resend: links on, ... links=[...]` must name every declared device; none = no such line; the low_latency
    `every link off` WARN FAILs), plus a report-only `resend counters` NOTE from the newest `resend: a link's last minute`
    line (state, asked, lost, recovered, duplicated, too_late, nacks, nack_errors, dropped, granted, refused).
  - **From dstack v0.6.313 (obs v0.4.103, issue 1650)** dlink asks every dstack source by itself: no `links on` line, no
    need for the key. `resend links` then needs a granted lease of each declared device; `resend state` passes.
  - Seam `STRIH_DANTE_INPUT_STATE`; tests `tests/python/test_dante_resend_1553.py`.
- **The RX hand-off margin (issue 1425, design 7107436350, obs#96, obs v0.4.61):** the fact
  `STRIH_DANTE_RX_STAMP_MARGIN_MS` (right after `STRIH_DANTE_TX_TRACK` in the key list; `none` or ms 0..50,
  up to 6 decimals, no leading zero; `none` on a box without a program device) -> `rx_stamp_margin_ms`
  (a TOML float, before `[[subscribe]]`). strih-snv `10`, every other box `none`. Verify item 9: the
  `latency terms` row needs the line the fact declares and FAILs one it does not, and `rx stamp margin`
  (`strih_dante_input_margin_grade`) reads obs's start line `every RX chunk is stamped X.XXX ms ...`
  (printed only for a non-zero margin) against the fact: missing or another value = FAIL (restart OBS),
  a line on a `none` box = FAIL; a fact of `0` expects no line too (obs prints none for a zero margin). Term (d) in `audio-clock-map.md`. Tests:
  `tests/python/test_strih_dante_rx_margin_1425.py`.
- **The work margin (issue 1708, obs#210, obs v1.1.0):** `STRIH_DANTE_RX_WORK_MARGIN_MS` -> `rx_work_margin_ms`, how late
  OBS may still take a received block: `none` (obs's 15 ms) or 15..42.6. `40` on both stream boxes, `none` on both strihs.
  An older OBS refuses the key, so on the way back the site file goes first, then the package.
- **PP (issue 1536, 18.11.2026; the names since issue 1570):** strih-pp `strih-pp-obs` + stream-pp `stream-pp-obs` on their VLAN 70 legs (the
  transmitter is `soundgrid-pp` (named `dsg` until 27.12.2026), the SoundGrid<->Dante bridge), plus strih-pp's hub device `strih-pp-intercom` (slot 2); each box's site file is placed by the supervisor like SNV's.
- **Site data is never in git (the repo is public):** the per-box untracked
  `/etc/camera-box/dante-input.site.conf` (`STRIH_DANTE_INPUT_SITE_FILE`), placed by the supervisor:
  `RX<n>=<rx label>|<tx device>|<tx channel>`, 1-6 or 8 channels, contiguous. Missing or malformed on a
  Dante box = setup fails by name.
- **The seed:** the strih manifest carries `"program_audio_dante": {"device": "<the device>"}` (a label: the seeder reads only the key);
  `strih_scenes.py` switches `ASIO zvuk` to `dante_input` (no settings) keeping the operator's mixer
  state; an OBS without the kind registered keeps the input.
- **verify item 9** (`strih_program_audio_grade` dispatches): `(program-dante)` rows = the TOML, the OBS
  input kind, the `dante-input start: config=` line (`device_rate=96000` and `converts=true` from obs v0.4.1 on, dstack #90's `Rated` sinc
  converter; `halved=true` on v0.4.0 and older, graded by whichever key the line carries: `converts=`
  PRESENT decides, also with an empty value), any
  `dante-input error:` line, and two `dante-input status:` lines 12 s apart (clock=media, holdover 0, a
  grandmaster, delivered_frames advancing; any of the gate's loss counters GROWING between the two lines
  FAILs, a total since the start that holds still is only named). Since obs v0.4.27 (issues 1510 +
  1513, `strih_dante_input_terms_toml_grade` + `strih_dante_input_tx_grade`): `latency terms` (the TOML
  carries every term + tx line the facts declare, and no tx they do not), `dante latency` (the last `dante-input start: latency split
  dante_latency_ns=` within 1 us of (a) + (b); a missing line FAILs), dlink's own `dlink latency: Dante latency P ... = network
  latency (a) ... + receive buffer (b) ...` line as a NOTE (a `(default)` term while the facts declare it =
  OBS started before the TOML carried it: restart OBS; the live 13.11.2026 stream-snv read was all `(default)`), on a TX device the `dante-input start:
  TX of OBS track N` line and the status TX tokens over the same window (`tx_track` = the fact's,
  `tx_priming=0`, `tx_played` advancing, `tx_underruns` / `tx_recentres` / `tx_overflows` not growing; a
  rate off 48000/s +-10 % is a NOTE), on an RX-only device `tx_track=0` (absent on an older line = NOTE),
  and a report-only NOTE with the newest `network_latency_min_us` / `_p99_us` / `_max_us` found on any
  OBS log line (UNVERIFIED where they appear: dstack names them per-flow status fields, and whether dlink's
  log lines forwarded into the OBS log carry them is read on the box after the deploy; absent = a NOTE). The
  `(vban-leg) vban` arrival row is a NOTE on a Dante box. PipeWire stays purged (`dante:strih-snv-obs` counts as a direct program).
- **The E2E gate:** `program-audio-continuity.sh` also marks the strih OBS log (through `strih-log-read.sh`)
  when `$STRIH` is a Dante box, and folds `scripts/dante_input_continuity.py`'s window result into the
  `program_audio_continuity` block (`strih_dante`, the worse verdict, `strih Dante:` reasons, so the
  report needs no second key): any rx_loss / rx_holes / underruns (skipped blocks) / rx_gaps / socket_drops /
  rebootstraps / rx_written_late / re_anchors / obs_dropped (v0.4.0) increase (the obs project's meanings, 3.11.2026: audio other
  than FOH sent; rx_late, overruns, late_blocks are timing only and reported; a line before obs v0.3.0 has
  no rx_holes and reads UNKNOWN; in v0.2.0 `underruns` mixed late blocks with skips, so it proves nothing), clock=free or holdover=1, or a `dante-input error:` in the window = FAIL; no
  opening line, a restart, a counter backwards, no delivered frames = UNKNOWN = FAIL. The closing line is
  the second status line after the stop.
- **Session check from the end of the OBS start settle (owner 1.12.2026, issue 1569):** an OBS START is not
  counted, only the stabilised working state. The `session` check (owner 18.11.2026: a gated counter that
  grew before the window FAILs) takes its baseline from the first status line at or after the device start
  (the first `dante-input start:` line of the last start run at or before the window) + `SETTLE_S`,
  imported from `genlock_session_continuity.py` (the ONE 60 s settle, pinned equal by a test). The start is
  at the log's head, far before the 2000-line lookback, so both gates (strih + `stream_dante`) read it once
  more (`dantehead`: `grep -a -n -m 60` of the start / status lines, `strih_log_dante_head`) and pass it as
  `--head-log`. The settle burst is `start_settle.counters`, report-only ("in the OBS start settle (not
  graded, owner 1.12.2026)"); no start line, no settle line in the reads, or a settle counter above the
  opening line (an unseen restart) = the strict device-start baseline, named in `start_settle.strict`
  (never a silent pass); a window opening inside the settle = UNKNOWN.
- **Timing signals, report-only (issue 1485, 12.11.2026):** the window grade counts `dante-input timing:`
  lines and dlink's `engine pump lost or overran blocks` WARN inside the same window as the counters (it
  opens at the last status line BEFORE the start mark, so a line between that and the mark is inside):
  `report_only: {timing_lines, pump_warn_lines}` + one `timing (report-only):` summary line; verify item 9
  adds one NOTE with both counts over the OBS log. Never a gate: a WARN that lost blocks also raises the
  gated `rebootstraps`; a missed=0 WARN loses nothing. Tests: `tests/python/test_dante_timing_report_only_1485.py`.
- **No CPU pinning for the Dante threads (dstack v0.6.28; owner ruling relayed by dstack issue 1,
  4.11.2026: nobody can guard cores on every PC).** On 3.-4.11.2026 camera-box reserved CPU 15 for OBS's
  `dstack-engine` + `dstack-rx` and CPU 14 for the hub's (a root helper behind a sudoers line, OBS
  launched on the reduced mask, systemd + user-manager CPUAffinity drop-ins, a hub ExecStartPost drop-in,
  the JPEG XS encoder's cores derived from it) after pump WARNs at a 5 ms margin. dstack v0.6.28 raised
  dlink's default budget to 15 ms with a 6 ms pump margin instead and removed `pump_cpu` / `io_cpu` /
  `rx_cpu`. That machinery is GONE; never bring a reservation back, and never write `latency_ms`
  for the OBS device (the latency is the named terms of the box facts since obs v0.4.27). The hub's TOML is the intercom project's.
  - **The leftovers (`scripts/lib/strih-dante-cpu-leftovers.sh`, `strih_dante_cpu_leftover_paths`):**
    `/etc/strih-dante-rx-cpu.conf`, `/usr/local/sbin/strih-dante-rx-pin`, `/etc/sudoers.d/strih-dante-rx-pin`
    (always ours by name), `/etc/systemd/{system,user}.conf.d/50-strih-dante-reserved-cpu.conf` and
    `/etc/systemd/system/intercom-hub.service.d/60-strih-dante-rx-pin.conf` (ours only with the camera-box
    header line; a file of that name without it is left and named).
  - **setup-strih step 13** (`strih_dante_input_install`, EVERY box, first thing) runs
    `strih_dante_cpu_leftovers_remove USER`: removes ours, then `daemon-reexec` of PID 1 + the operator's
    user manager ONLY when a manager drop-in went (each `timeout 30`, a failure a WARNING naming that
    manager), and `daemon-reload` ONLY when the hub drop-in went (a failure fails the step; the removed
    drop-in changes the hub's install fingerprint, so the running hub restarts after step 16i). A clean
    box prints nothing and calls no systemctl. **Only a REBOOT clears the old mask** (0-13 / 0-14):
    systemd sets its own affinity only when `CPUAffinity=` is set, and the mask survives the
    daemon-reexec, so PID 1 and the user manager keep it and every unit or OBS restarted later inherits
    it. After the deploy reboot strih-snv, then read `grep Cpus_allowed_list /proc/1/status` = every
    online CPU. The remove WARNs while an online CPU is missing from PID 1's mask (a wider mask, every POSSIBLE CPU at boot, is healthy)
    (`strih_dante_cpu_pid1_narrowed`, review round 1).
  - **verify item 9 `(dante-cpu)`** (`strih_dante_cpu_leftovers_grade`, called by
    `strih_program_audio_grade` before the Dante / obs-vban dispatch): one FAIL row per leftover (a
    foreign file at the name too), else one OK row; a NOTE while PID 1 still runs on the narrowed mask
    (reboot pending), and a NOTE when a non-root verify cannot list `/etc/sudoers.d` (root 0750: the
    sudoers leftover is graded only as root). Limit: a hub-fed strih (verify item 9's third branch, no
    program declared) runs no `(dante-cpu)` rows; only strih-snv ever had the reservation, and setup
    removes it on every box anyway.
  - **The JPEG XS program encoder** is back to the pre-1485 rule: `jxs_cores` is the operator's value,
    empty = every online CPU. setup-strih step 6 resets a value that still equals its
    `jxs_cores_derived` record to `""` and always drops the record (an operator's value is kept);
    verify item 49's `(jxs-cores)` FAILs a record left in the file. The running output takes it at its
    next Stop/StartOutput.
  - **The program-audio sampler** keeps its own set, `strih_program_audio_cpus`: on a box with
    housekeeping CPUs the OBS mask at nice 10 (strih-snv 2-15, issue 1425 design 7119179275; read the Dante
    receive after that deploy), else the E-cores, else the background set (online minus the OBS mask).
  - Tests: `tests/python/test_strih_dante_cpu_leftovers_1485.py` (the remove against a temp root with a
    logging `systemctl` / `timeout`, every branch; step 13 on a Dante and a non-Dante box; the grade; the
    removed machinery; the TOML; the JPEG XS render and row).
- **PTP in process (ROZHODNUTÉ 6628785864, owner 4.11.2026; design 6629112890; `scripts/lib/strih-dante-ptp.sh`).**
  Every dstack device here (the hub's `strih-snv-intercom`, OBS's `strih-snv-obs`) follows Dante PTP itself: dstack
  v0.6.23's `ClockSource::Linked` starts dsync's follower (UDP 319 + 320 on INADDR_ANY, joined to 224.0.1.129 on
  the leg, receive only) and falls back to the dsync service's clock. The dsync service stays the ONLY writer
  of the system clock and the clock of the rest of the box; "dsync is the only PTP owner" is superseded for
  these devices.
  - **The leg:** dstack's generic filter admits 319/320 (issue 1519, `obs-vban-receive.md`, the Dante variant).
  - **OBS's right to bind 319 = the box-wide sysctl** `net.ipv4.ip_unprivileged_port_start = 319` in
    `/etc/sysctl.d/60-strih-dante-ptp-port.conf`, step 13 on a Dante-program box (`strih_dante_ptp_port_install`
    from `strih_dante_input_install`, header-checked file, the running value written to
    `/proc/sys/net/ipv4/ip_unprivileged_port_start`, no restart: the follower binds at OBS's next start);
    another box removes OUR file and puts a running 319 back to 1024 (a running 319 with no file of ours is
    left: nothing records who set it). **Only once BOTH pins are READY** (`strih_dante_ptp_all_ready`):
    until then step 13 takes the path of another box, since an older dlink that could bind 319 would start
    its follower beside dsync (the dantesync#109 collision; review round 1), and the right is box-wide, so
    the hub (an operator process, `DynamicUser=no`) gets it too (review round 2). Cost: every unprivileged process may bind 319-1023 (live
    `ss -lntup` read on strih-snv 4.11.2026, validation comment 6629102078: only dsync 319/320, rsyslog 514,
    nginx 443 there; one operator account). Rejected: `setcap` on /usr/bin/obs (a secure exec: libdbus /
    GLib refuse the session bus, no core dumps, the `/proc/<obs>` files root-owned, re-applied after every
    bundle install) and an ambient capability through the user manager (pam_systemd v259's
    `apply_user_record_settings` -> `capability_ambient_set_apply` REPLACES the manager's ambient set with
    CAP_WAKE_ALARM, read in systemd's source and matched by the live manager's CapPrm; a PAM / userdb
    change + a restart of the whole user session). Considered, not done: narrowing it with a cgroup bind
    filter (`SocketBindAllow=udp:319 udp:320` + `SocketBindDeny=` below 1024 on `user-.slice`), an option
    if the 320-1023 exposure ever matters. Verify item 9 `(program-dante) ptp-port` (graded before the
    log check, it reads no log): the file as rendered + the running value 319; below the threshold a NOTE
    when absent, a FAIL when our file is still there.
  - **The hub's right** comes from its released unit (item 16, `intercom-pinned-release.md`).
  - **The pin threshold** `STRIH_DANTE_PTP_FIRST_DSTACK=v0.6.23`: a component is READY when its pin's
    `*_RELEASE_DSTACK_VERSION` is at or above it (`strih_dante_ptp_pin_ready intercom|obs`, the repo's one
    version rule `release_version_cmp`, which `dtray_version_ge` uses too). Below it nothing may bind 319: the
    box-wide sysctl needs both (`strih_dante_ptp_all_ready`: the bind right is what starts an old follower);
    the leg itself admits 319/320 since issue 1519 (dstack's generic filter); the capability
    and media clock rows are NOTEs. The threshold follows the pins, never a date.
  - **The hub's journal** is read for the current invocation only, filtered to the clock lines as it
    streams (a weeks-long invocation is never held whole), bounded 20 s; a hub that is not running is a
    NOTE (item 16's active row already names it), a journalctl that fails, or a read as non-root (journalctl
    then exits 0 with only a hint), is its own row, never "no line".
  - **The `media clock` rows** (`strih_dante_media_clock_grade LABEL COMPONENT < log`): the LAST dstack
    `media clock source source=<X>` line (target `dstack::clock::linked`); the OBS log carries it as
    `HH:MM:SS.mmm: dante-input dlink:  INFO dstack::clock::linked: media clock source source=Internal
    from=Service` (two spaces before the level, no ANSI); the hub's journal of its CURRENT invocation
    (`_SYSTEMD_INVOCATION_ID`) has ANSI codes on, stripped before the parse. `Internal` = OK; `Service`,
    `None` (`media clock: no source ready`), no line or another value = FAIL once READY, a NOTE below;
    the last `in-process follower did not start ... reason="..."` warning is named. Item 9 `(program-dante)
    media clock` (OBS log), item 16 `(intercom-dante) media clock` (only on a box whose facts declare a
    `*-intercom=` device). Seams: `STRIH_DANTE_PTP_INTERCOM_PIN` / `_OBS_PIN`, `STRIH_HUB_JOURNAL_FILE`,
    `STRIH_HUB_AMBIENT_CAPS` / `STRIH_HUB_BOUNDING_CAPS`, and the Dante libs' `STRIH_DANTE_RX_PIN_ROOT` prefix
    for `/etc` + `/proc`.
  - **Deploy (supervisor):** with the intercom + obs pins on dstack v0.6.23: setup-strih (the leg filter
    unit is restarted by step 13, the sysctl set live), restart the hub and OBS, then read both `media clock`
    rows `source=Internal` and measure the Dante path (rx_loss, holes, re_anchors) before and after.
- Clocks + latency: `.claude/rules/audio-clock-map.md` (Dante on strih-snv).

## "never reached our socket" losses: prove them with a capture before blaming a NIC (issue 1508, 13.11.2026)

A dlink `RX packets missing from a flow ... never reached our socket ... socket_drops=0` line (and the
`rx_loss` / `rx_gaps` it raised before dstack v0.6.125) was a REORDERED packet, not a lost one. The
proof took one 10-min capture, and nothing else would have shown it:
- `sudo timeout 600 tcpdump -i <leg> -n -B 16384 -s 96 -w /tmp/x.pcap "udp and src host <tx ip> and src port <tx port>"`
  on the receiving box (one flow, ~3000 pkt/s, light).
- The Dante audio payload carries its position: bytes 1-4 = seconds, bytes 5-8 = frame in the second
  (step 32 per packet at 96 kHz, modulus 96000). Unwrap `sec * 96000 + frame` and look for positions
  that are MISSING (a loss) vs ones that arrive behind a later one (a reorder). Count per-second packets
  alone proves nothing (boundary jitter makes 2998-3002).
- Result then: 0 positions missing over 1.8 M packets, 2928 reorders 1-5 deep, each <= 44 us late, and
  every logged "loss" sat on a reorder. dlink wrote the packet to the ring (the audio was complete);
  only its counter was wrong (dstack #278). Since obs v0.4.29 the status line carries `rx_reordered`
  and `rx_loss` counts only holes still open at playout; since v0.4.30 `start_holes` holds the OBS-start
  burst. `scripts/dante_input_continuity.py` reports both and gates neither (OPTIONAL tuple).

## What an OBS restart does to the stream A/V (issue 1527, 15.11.2026)

- Before obs v0.4.39 the dante-input program audio re-latched at each OBS start on whichever OBS
  audio tick its first chunk met, so one stream OBS restart could move the stream A/V by a whole tick
  (21.8 ms measured on v0.4.32).
- Since obs v0.4.39 every chunk carries dlink's play time (`chunks carry dlink's play time` at start,
  0 re-anchors, 0 play_at_steps). Four starts on stream-snv read -48.0 / -45.7 / -43.2 / -44.5 ms on the
  stream av-sync dock: a spread of 4.8 ms, inside its ~±2 ms sample noise per run. An OBS restart is
  no longer an A/V step; a move of a tick after a restart is a regression to report to obs.
- Never pin an obs whose dlink failed obs's soak gate (v0.6.140 did); the stream TX underruns wait
  for a soak-passed dlink >= v0.6.143.

## Router entry (moved from CLAUDE.md, issue 1552)

- The Linux OBS boxes' program audio over Dante (issues 1485 / 1495 / 1536 / 1570: the obs release's `dante_input` source; the device is the one `*-obs` entry of STRIH_DANTE_DEVICES, `<role>-obs` or `<box>-obs` (strih-snv `strih-snv-obs`, stream-snv `stream-snv-obs`, strih-pp `strih-pp-obs`, stream-pp `stream-pp-obs`; stream-snv keeps the input name `mbc`), `~/.camera-box/dante-input.toml` from the facts + the untracked site file `/etc/camera-box/dante-input.site.conf`, the seed switch, verify item 9 `(program-dante)`, the E2E continuity fold, the one-box live rename) -> `.claude/rules/strih-dante-input.md` (auto-loads on its `paths:`)

## Renaming a live box's device (issue 1570): `scripts/dante_device_rename.py`

**Never run setup-strih on the four Linux OBS boxes until their fixed Dante-VLAN addresses are fixed (issue 1569):
strih-snv / strih-pp and stream-snv / stream-pp share one address each. Never start OBS on strih-pp while it is on
the SNV network** (its old name was the SNV device's name; even renamed, the shared address stays).

The rename on a box is this program only, one box at a time (strih-pp first; the SNV boxes, strih-snv `strih-obs` ->
`strih-snv-obs` and stream-snv `stream-obs` -> `stream-snv-obs`, in the issue-1553 OBS-restart window, comment
7558830879, dcontroller re-subscribing mbc-snv RX 5/6 in that step), its command lines from the facts:
`. scripts/lib/dante-device-rename.sh; dante_device_rename_cmd strih-pp home [apply|back|back-apply]`, then `... system`
(sudo). Copy the program to the box as `DANTE_DEVICE_RENAME_BIN` (default `./dante_device_rename.py`). The default
prints the plan and changes nothing. Tell dcontroller before any OBS restart after it.

- **Home part (as the OBS user, never root):** `~/.camera-box/dante-input.toml`, its `name` line only. It checks the
  hostname; no `obs` process and the user unit `inactive`/`failed` (anything else or unreadable = running); the obs
  release from `/opt/obs-genlock/OBS_RELEASE.txt`, ONE `tag=` line in `ALLOWED_OBS_TAGS` (v0.4.64, v0.4.68, v0.4.82:
  the three dstack read; v0.4.82 = the pin, dstack comment 7558904105 on obs commit 91fbaaf / dlink v0.6.264); that the HOME OBS gets is the runner's passwd home (the program's HOME, the user manager's HOME
  only, each unit property read on its own: Environment names, EnvironmentFiles, UnsetEnvironment, User, Group,
  RootDirectory, WorkingDirectory, ExecStart = the wrapper alone, the wrapper's non-comment lines for HOME= /
  `sudo -u` / runuser / `su -` / setpriv / pkexec / machinectl / `env -i` / chroot / systemd-run); the TOML = the
  generated header, exactly one `name = "<old>"`, no `state_file`, known keys only, the facts' ports,
  `network_rate` and terms (passed as `--expect`), the old name once; no other file under `~/.camera-box`,
  `~/.config/obs-studio/basic`, `~/.config/dtray`, `~/.config/dlink` with the old name as a whole word. Values are
  never printed, only names. tx / tx_track lines are kept and listed.
- **dlink's saved state (dstack, from obs v0.4.64 plugin.c + config.rs, dlink v0.6.218; same config.rs in v0.4.68;
  obs v0.4.82 + dlink v0.6.264 read again in comment 7558904105: `follow_config_name` at every device start, the
  config's name wins over a state whose `config_name` is the old one, an empty or missing `config_name` keeps the
  state's name, which this program refuses):**
  OBS reads `$HOME/.camera-box/dante-input.toml` (the OBS process's HOME, no other lookup); without `state_file` the
  state is `dante-input.state.toml` beside it (a set `state_file` is refused, a relative one depends on the cwd). No
  state file: the config decides the name at the next start and nothing is written then (dlink writes it on a
  controller change that must be saved, and may update an existing one at start); absent does not prove no
  controller change was ever made. A present file: read only, allowed only with `config_name` exactly the old
  name (the new name wins at the first start); missing, empty, other, duplicated or unreadable = refused. Read
  again just before the write; a new or changed file refuses. Never edited, deleted, copied or created (it keeps
  the subscriptions).
- **System part (sudo, after the home part):** `/opt/camera-box/strih-seed.json`'s label, dtray's
  `/etc/dstack/devices/<old>.device` -> `<new>.device` and its record `/usr/local/share/dtray/devices` (refused
  when they are not ours or not exactly that shape).
- One run at a time: a lock in the journal dir for the whole run, the plan included (the system part also
  takes the home part's); a plan creates nothing on the box. Everything above is checked again right before the
  write. A SIGINT / SIGTERM / SIGHUP is only recorded and stops the run at its next step boundary, never inside
  a step or a restore (a dropped ssh session's EIO never stops a restore): during the checks it ends STOPPED with
  rc 2 (nothing changed), during the writes the run's files are restored (rc 1). A step that hangs cannot be cut
  short by them (SIGKILL can; the way back handles what it leaves). Every command it runs (hostname, pgrep,
  systemctl) has a 30 s timeout; one that does not answer counts as unreadable and refuses. The system part
  creates `/var/lib/camera-box` (0755, root's) itself when a box lacks it (stream-pp has no hub), only to change;
  any other missing journal parent is refused. Backups, the journal and its two parent dirs are
  fsynced before the first write; a killed run's own temp files are removed by the next apply or the way back.
- Each file: backed up into a journal dir (`~/.camera-box/dante-device-rename/`, `/var/lib/camera-box/dante-device-rename/`),
  replaced atomically with its owner and mode, read back; a failed step restores this run's files (rc 1; a
  failed restore rc 3, loud, the backups kept); a SIGINT / SIGTERM / SIGHUP during the writes restores too (rc 1);
  after a SIGKILL or a power loss `--back` restores the files that run changed, accepts the ones it never
  reached and refuses anything else; rc 4 = bad arguments or an unexpected error. The way back (`--back`, system first) refuses while OBS runs, when
  a file changed since, or when dlink's state is not as it was. It never starts or stops anything.
- **Proof after the next OBS start** (dstack): the `dante-input start: config=... name=<new>` line in the OBS log,
  plus the device's ARC and mDNS names read in dcontroller and dtray. With no state file there is no
  `the config renamed the device (saved)` line (it appears only when an existing state file is updated).
  stream-snv HAS one (issue 1553's `resend_from`, setup-strih step 13's header-first file, `config_name` =
  `stream-obs`): there the INFO `the config renamed the device (saved)` with `old=stream-obs name=stream-snv-obs`
  IS expected (dstack comment 7558904105): dlink moves to the new name only the subscriptions whose `tx_device`
  is the old name, keeps the others (its RX from mbc-snv), and saves the state without our header (a dlink-owned
  file from then on: step 13 upserts only `resend_from`). mbc-snv's own RX 5/6 is dcontroller's re-subscribe.
  Tests: `tests/python/test_dante_device_rename_1570.py`.
