# rig-marker-mirror — install note (issue 1404)

Mirrors cam2's QPSK marker log (`/run/rig-qpsk-markers.csv`, written by the cam2 painter) into the
rig-lease server's serve dir, so `http://dev1:8890/rig-qpsk-markers.csv` serves it to restreamer's
YouTube A/V gate (restreamer issue 357). Restreamer has no fleet ssh; the fleet credentials stay
with camera-box.

- `scripts/rig-marker-mirror.sh` resolves cam2 (`camera_resolve`) and the fleet credential (the
  `deploy-fleet.sh` default and the `SSH_PASS` override), then runs `scripts/rig_marker_mirror.py`.
- `rig_marker_mirror.py` holds ONE ssh connection streaming
  `tail -c +1 -F --pid=$PPID /run/rig-qpsk-markers.csv`. One cam2 login writes 11 lines into
  cam2's persistent stick journal, so it never logs in every pass.
  - The remote announces the file size first; nothing is written until that many bytes have
    arrived (the replay), so a consumer never gets a prefix.
  - Complete rows go into `$RIG_LEASE_SERVE_DIR/rig-qpsk-markers.csv` (the unit:
    `/run/rig-lease/serve`, tmpfs, shared by ACL with the dcontroller lease server since issue 1603;
    it used to be `$XDG_RUNTIME_DIR/rig-lease-serve`) by temp + rename, mode 0644, at most every 10 s,
    and only when there are new rows. A symlink or another non-regular entry at that name is never
    read; the first write replaces it.
  - A dropped connection is retried with a 10 → 300 s backoff, and the previous file is kept.
  - While cam2's ping RTT is over 20 ms (the rig at a venue, behind tailscale over metered mobile
    data) it does not connect at all: no marker log is pulled over that link.
- `rig-marker-mirror.service`: `--user`, long-running, `Restart=always`, shipped DISABLED. There is
  no timer.
- The lease server serves it as `text/csv` with `X-Mirror-Age-S` = seconds since new rows last
  arrived. A stopped painter, an EVENT-mode purge or a dead connection all read as a growing age.
  A consumer judges freshness from that header.

## Supervisor install + live check (dev1)

The lease server is dcontroller's; it reads the serve dir the unit's `Environment=` names (`/run/rig-lease/serve`).
The installed unit is a COPY: install it again after a change here.

```bash
# 1. a 20 s foreground run, then the service
~/devel/camera-box/scripts/rig-marker-mirror.sh --max-runtime 20
curl -sI http://dev1:8890/rig-qpsk-markers.csv     # 200, text/csv, X-Mirror-Age-S small
cp ~/devel/camera-box/systemd/rig-marker-mirror.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now rig-marker-mirror.service

# 2. verify
sleep 25; curl -sI http://dev1:8890/rig-qpsk-markers.csv | grep -i -E 'x-mirror-age|content-length'   # age <= ~11
journalctl --user -u rig-marker-mirror -n 20       # "following ...", "replay complete ...", no ERROR lines
journalctl --user -u rig-marker-mirror | grep -c 'RTT gate cannot measure'   # -> 0 (the gate works under the unit)
```

A rotated fleet password goes into `~/.config/camera-box/rig-marker-mirror.env` (`SSH_PASS=…`,
mode 0600). Never `~/.config/environment.d/`: that is the user manager's global environment, so
every `--user` unit would get the password.
