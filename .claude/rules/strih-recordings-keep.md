---
paths:
  - "scripts/strih-recordings-keep.sh"
  - "scripts/strih_recordings_guard.py"
  - "scripts/lib/strih-recordings-keep.sh"
  - "systemd/strih-recordings-keep.*"
  - "tests/python/test_strih_recordings_keep_*_1565.py"
---

# A strih box keeps only its newest operator recordings (issue 1565)

**Owner, 29.11.2026** (strih-pp's 250 GB disk was 98 % full with 9 service recordings): both strih
boxes, strih-pp and strih-snv, keep only the last two operator recordings. Nothing is deleted while
anything records, and a human reads a dry run before the first real delete. **This replaces the
issue-1276 rule** (never delete a file of 1 GiB or more) **for operator recordings on the strih role
only.** The stream boxes, every other disk and the E2E files keep their old rules.

## Two tools, two jobs

| | `strih-recordings-keep.sh` (this one) | `strih-recordings-retention.sh` (`recordings-retention.md`) |
|---|---|---|
| deletes | operator recordings, 1 GiB or MORE | E2E files, BELOW 1 GiB |
| runs | a timer on the strih box, as the operator | by hand from dev1 |
| keeps | the newest N by the time in the NAME | the newest N and the young ones, by mtime |

Never merge them: each one protects the files the other deletes. They share the profile resolver and
the 1 GiB constant as copies, because the E2E script is sent to a box as one `bash -s` stream. A test
compares the copies, so change both sides together.

## The decision (`srk_plan`)

- **An operator recording:** a regular file directly in the active OBS profile's record directory,
  named `YYYY-MM-DD HH-MM-SS.mkv|mp4|mov`, of at least 1 GiB. Anything else (an OBS `(2)` suffix, a
  symlink, a smaller file) is IGNORE: never deleted, and never one of the kept ones.
- **The keep count** comes only from the box fact, through `/etc/camera-box/strih-recordings-keep.conf`.
- **The whole run refuses, and deletes nothing,** when the order can't be trusted:
  - a name that isn't a real calendar time, or is in the future;
  - two recordings with the same start, for example an OBS remux (`.mkv` + `.mp4`);
  - an mtime in the future, more than 60 s before the start, or more than 24 h after it (a copied,
    renamed or edited file);
  - any value that can't be read.

  Verify reports it. Move or rename the odd file by hand.
- **bash ignores `set -e` in `f || ...`.** Every command in the plan and the gates that can fail is
  checked by hand (`recordings-retention.md` has the lesson). The listing is NUL-separated, and
  `wait "$!"` reads `find`'s own exit status.

## Before EACH delete, everything is read again

One file per turn, oldest first. The turn's fresh plan must still say DELETE, and the first printed
plan must have named exactly that file (device, inode, size, mtime to the nanosecond). Then, in order:

1. The box has been up for 60 min.
2. No regular file in the directory changed in the last 60 min.
3. Exactly one `obs` process runs, and its websocket answers `outputActive` false for recording AND
   streaming. A missing field, a password or a timeout is never idle. The client is the house one
   (`obs_phase2._conn` / `_rpc`) on the no-auth `127.0.0.1:4455` server of setup step 7, so there is
   no password anywhere.
4. No process has any file in the directory open.

The guard then deletes that one file while it holds the file's lease, after one more identity check.
One run at a time holds a lock on the directory.

**Exit codes:** 0 done, 1 refused or not proven (a failed unit), 3 held by a normal state (booted
recently, recording, streaming, OBS off, an open or fresh file, another run).

## "Nobody has it open" = a kernel write lease, never /proc

The script runs as the recordings' owner. It can't read another user's `/proc/<pid>/fd`, so `lsof` or
`fuser` would report a backup agent's open file as free. `strih_recordings_guard.py` asks for a write
lease (`fcntl F_SETLEASE F_WRLCK`) instead. The kernel refuses it while any other open of the file
exists: read, write or mmap, any user, any container. It needs no root, only ownership of the file.

- Counting READERS needs `CONFIG_IMA` in the kernel. So for each file the guard first opens it a second
  time itself and requires a refusal. A kernel that grants the lease can't prove anything: exit 1.
- A file the operator doesn't own can't be leased, so it stops every run: exit 1 names it. Move it
  out of the record directory.
- While the lease is held, anybody who opens the file waits until it is released. So nothing can open
  the file between the check and the unlink. The lease lasts milliseconds.
- The test for "another user" uses a non-dumpable process: its `/proc/<pid>/fd` is just as unreadable.

**OBS starts recording between the check and the delete:** OBS writes a NEW file with the current
time. The run only deletes files its first plan named, and that file isn't one of them. The worst
case is one unlink (an old, closed file) in the first moments of a recording; the next turn stops.

**A remaining theoretical case:** a program looks up an old name before the unlink and opens it after
the lease check. It then gets the deleted file. OBS itself would have to reuse an old recording's name
to the second, so only after the clock went back to that second, with overwriting turned on.

**A kill or a power cut** leaves whole files: unlink is one call. The lock and the lease end with the
process.

## No test mode

The script and the guard read no environment variable. `bash -p` ignores `BASH_ENV` and exported
functions, `PATH` is fixed, and the guard runs with `python3 -I`. The tests source the script and replace
its probe functions in their own shell. Keep it that way: a test seam in the environment would be a way
to skip a check on a real box. Only the install and verify lib has seams, and it deletes no recording.

## The units

- **A system service with `User=` the operator.** `rig-background.slice` belongs to the system manager,
  and a `--user` unit can't join it. Nice 19, idle I/O, no capabilities, a 10 min limit.
- **The timer: 05:30 local, every day.** The dsync date step is at 02:00 UTC (03:00 or 04:00 local),
  and `apt-daily-upgrade` at 04:00. The fleet backup's time isn't in this repo. If it still reads a
  recording, the open-file check holds the run.
- **`Persistent=true` runs a missed night at the next boot.** The script then holds itself before it
  reads any recording. `RestartForceExitStatus=3` with `RestartSec=30min` tries a held run again until
  it has run. Without the retry, a box that is off every night would use up its one catch-up at boot
  and never delete. A run can therefore happen in the daytime, always behind every check above.
  systemd refuses this setting on a oneshot, so the service is `Type=exec`. Exit 1 isn't tried again
  before the next night.
- **Setup never fires it.** A Persistent timer that starts with an old stamp runs its service at once
  (checked on dev1: an old stamp ran it, a fresh one didn't). Any change stops the timer and the
  service first, including a run that waits for its retry. The stamp is set to now before every start.
  If it can't be set, the timer isn't started. An unchanged run calls nothing.

## Facts, setup and verify

- `STRIH_RECORDINGS_KEEP` (2 to 99) and `STRIH_RECORDINGS_KEEP_TIMER` (`disabled` | `enabled`) on both
  strih boxes. Both are `none` on the stream boxes, because the loader requires every key on every box.
  It refuses any other combination. Different values at SNV and PP need a line in
  `venue-parity-exceptions.txt`.
- **Setup step 16m** installs `/usr/local/lib/camera-box/recordings-keep/` (the script, the guard and
  this checkout's `obs_phase2.py`), the conf file and the two units. On a stream box it removes them.
- **Verify item 50:**

| Row | FAIL |
|---|---|
| `(rec-keep-install)` | a file that is missing or differs (content, mode or owner), or a drop-in |
| `(rec-keep-timer)` | not exactly the declared state; with `disabled`, also a service that runs or waits |
| `(rec-keep-run)` | a failed or unreadable last run. Held, running and not run since boot are NOTEs: systemd keeps this per boot, so an older failure is only in the journal |
| `(rec-keep-space)` | free space below the largest operator recording + 20 GB (45 GB with no recording), a plan that refuses, or anything unreadable |
| `(rec-keep)` | a stream box with any of it, or facts that can't be read |

- It reads one directory listing and one `statfs`. Never add a scan, `du`, a hash or the open-file
  check here: a check must never cost packets.

## Enabling it on a box (supervisor; never while a test or a service uses the box)

1. Run `sudo ./scripts/setup-strih.sh --box <box>` with the fact still `disabled`, then verify item 50.
2. **Dry run, as the operator on the box:**
   `/usr/local/lib/camera-box/recordings-keep/strih-recordings-keep.sh`
3. **Read every line.** The KEEP rows must be the two newest services. Every DELETE row must be one
   the owner's rule covers. strih-pp has two recordings left, so it must say `nothing to delete`.
   strih-snv's recordings have never been read: show its DELETE rows to the owner first.
4. Set `STRIH_RECORDINGS_KEEP_TIMER` to `enabled` in `scripts/strih-boxes/<box>.env`. If only one
   strih box is ready, add the `venue-parity-exceptions.txt` line, and remove it when the other one
   follows. Commit, release, then re-run setup and verify item 50.
   `systemctl list-timers strih-recordings-keep.timer` must show 05:30 as the next run.
5. **Check the first real delete,** which needs a third recording: `journalctl -u strih-recordings-keep`
   shows its plan and the `deleted` lines. Then list the directory (two recordings left), and check
   the free space and `program-render-audit lagged` for that minute.

**To turn it off:** set the fact back to `disabled` and re-run setup. At once, on the box:
`sudo systemctl disable --now strih-recordings-keep.timer` and
`sudo systemctl stop strih-recordings-keep.service`. Verify FAILs until the fact says the same.

**Not read on a box yet:** `CONFIG_IMA` in the strih kernels (without it the rule refuses and the dry
run says so), the record directory's filesystem and owner on strih-snv, and how long unlinking a 25 GB
file takes.

Tests: `tests/python/test_strih_recordings_keep_{plan,guard,run,setup,verify}_1565.py`.

## Router entry

- A strih box keeps only its newest operator recordings (owner 29.11.2026): the nightly timer, the
  checks before each delete (the kernel write lease), verify item 50, the steps for enabling it →
  `.claude/rules/strih-recordings-keep.md`
