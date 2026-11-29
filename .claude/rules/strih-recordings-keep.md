---
paths:
  - "scripts/strih-recordings-keep.sh"
  - "scripts/strih_recordings_guard.py"
  - "scripts/lib/strih-recordings-keep.sh"
  - "scripts/lib/strih-box-recordings-facts.sh"
  - "systemd/strih-recordings-keep.*"
  - "tests/python/test_strih_recordings_keep_*_1565.py"
---

# A strih box keeps only its last two services (issue 1565)

**Owner, 29.11.2026** (strih-pp's 250 GB disk was 98 % full with 9 service recordings): both strih
boxes, strih-pp and strih-snv, keep only the last two. Nothing is deleted while anything records, and a
person reads a dry run before the first real delete. **This replaces the issue-1276 rule** (never
delete a file of 1 GiB or more) **for operator recordings on the strih role only.** The stream boxes,
every other disk and the E2E files keep their old rules.

**ROZHODNUTE (main session, 29.11.2026, after the independent review):** count service days, never
files; delete automatically only from 05:00 to 07:00, with no catch-up and no second try.

## Two tools, two jobs

| | `strih-recordings-keep.sh` (this one) | `strih-recordings-retention.sh` (`recordings-retention.md`) |
|---|---|---|
| deletes | operator recordings, 1 GiB or MORE | E2E files, BELOW 1 GiB |
| runs | a timer on the strih box, as the operator | by hand from dev1 |
| keeps | everything since the Nth newest service day, by the date in the NAME | the newest N and the young ones, by mtime |

Never merge them: each one protects the files the other deletes. They share the profile resolver and
the 1 GiB constant as copies, because the E2E script is sent to a box as one `bash -s` stream. A test
compares the copies, so change both sides together.

## The decision (`srk_plan`)

- **An operator recording:** a regular file directly in the active OBS profile's record directory,
  named `YYYY-MM-DD HH-MM-SS.mkv|mp4|mov`, of at least 1 GiB. Anything else (an OBS `(2)` suffix, a
  symlink, a smaller file) is IGNORE: it never counts and is never deleted.
- **A service day:** a date whose operator recordings that STARTED in that day's service window total
  at least 10 GB (decimal). The windows are Sunday 07:00-14:00 and Wednesday 15:00-21:00; the end isn't
  included. They are `SRK_SERVICE_WINDOWS` and `SRK_SERVICE_DAY_BYTES`, in that one place.
- **The cutoff** is the date of the Nth newest service day. DELETE = operator recordings from EARLIER
  dates. Nothing from the cutoff date or later is ever deleted, whatever its time, size or weekday, so
  every part of a kept service stays. With fewer than N service days nothing is deleted.
- **A day that doesn't count can only keep more.** A test (the VBAN bench makes 4 x 1.6 GB), an event
  on another day or a short service never pushes out a service. They are deleted once they are older
  than the cutoff.
- **A recording over midnight** belongs to the date in its name, the date it started.
- **Splitting recordings is the operator's choice** (`RecSplitFile` isn't forced): all parts of a day
  share its fate.
- **The keep count** comes only from the box fact, through `/etc/camera-box/strih-recordings-keep.conf`.

**The whole run refuses (exit 1, nothing deleted)** on any of these. Verify reports it.

| Refused | Why, and what to do |
|---|---|
| two recordings with the same start | A remux pair (`.mkv` + `.mp4`) would count its day twice, and a test could then look like a service. Move the copy to another directory (or delete it). Don't rename it: a new time in the name is a new recording |
| dates in a different order by name and by mtime (equal mtimes too) | A changed clock or file. Inside ONE date the order isn't compared: a date shares one fate, so it decides nothing |
| an mtime in the future, over 60 s before the start, or over 24 h after it | A copied, renamed or edited file. Move it out |
| a name that isn't a real time, or is in the future | Move it out |
| a missing zone file, or an offset that isn't +0100 or +0200 | `date` silently prints UTC for a missing zone |
| any value that can't be read | |

**Time zone:** names and the clock are read in `Europe/Bratislava` by the zone's file path, so the
caller's `TZ` and `TZDIR` don't matter. `srk_date` is the only place that converts. **Daylight saving:**
the date comes from the name, so grouping can't shift. A name in the skipped hour (29.3.2026, 02:xx)
is refused. The repeated hour (25.10.2026, 02:xx) can't say which pass it was, and is read as the second
one. A recording from the FIRST pass that ended within that hour then looks older than its name, so the
run refuses until somebody moves it out.

**Accepted risk (ROZHODNUTE), not covered:** a service recorded while the box's clock is wrong by days.
Its name and mtime agree, so nothing here can notice. dsync health is graded separately, and a person
reads the first real plan on each box.

**bash ignores `set -e` in `f || ...`.** Every command in the plan and the gates that can fail is
checked by hand (`recordings-retention.md` has the lesson). The listing is NUL-separated,
and `find`'s exit status is its last record (`rc=0`): a failed or cut-off listing is refused. **Never
use `wait "$!"` for a process substitution:** bash 5.2 returned -1 for it in 3 of 107,600 fresh shells
on a loaded dev1, although `find` had exited 0.

## Before EACH delete, everything is read again

One file per turn, oldest first. The turn's fresh plan must still say DELETE, and the first printed
plan must have named exactly that file (device, inode, size, mtime to the nanosecond). One clock
reading decides the turn's plan and its checks. In order:

1. **The time:** 05:00-07:00 local, every day. No delete starts in the last 600 s
   (`SRK_WINDOW_MARGIN_S`). A turn makes four guard calls of at most 65 s each (260 s), so the margin is
   more than twice that. It equals the service's `TimeoutStartSec`; a test compares them.
2. The box has been up for 60 min.
3. No regular file in the directory changed in the last 60 min.
4. Exactly one `obs` process runs, and its websocket says `outputActive` false for recording and
   streaming, with no active `replay_buffer` in `GetOutputList`. A missing field, a password or a
   timeout is never idle. (`GetReplayBufferStatus` can't be used: it fails the same way for "not set
   up" and for a real error.) The client is the house one (`obs_phase2._conn` / `_rpc`) on the no-auth
   `127.0.0.1:4455` server of setup step 7, so there is no password anywhere.
5. The running OBS records into this directory (`GetRecordDirectory`).
6. No process has any file in the directory open.

The guard then deletes that one file while it holds the file's lease. One run at a time holds a lock on
the directory. Any-time runs (below) skip only check 1.

**Signals:** INT, TERM and HUP end the run before the next delete. `timeout` puts itself and the guard
into their own process group, so a Ctrl-C reaches only the script. The running guard call finishes,
then the trap ends the run (exit 3) and says whether that file was deleted. The trap exits by itself:
there is no flag that could be read too early. A `systemctl stop` also ends the guard, before or after
its one unlink call.

**Exit codes:** 0 done, 1 refused or not proven (a failed unit), 2 usage, 3 held by a normal state
(outside the window, booted recently, recording, streaming, OBS off, an open or fresh file, another
run, a signal).

**The dry run** (no argument) goes through EVERY check and prints each one as `CHECK <name>: ...`, also
after a failed one and with nothing to delete. It exits 1 when a check failed or couldn't run, 3 when
one is held, and 0 otherwise. Being outside the time window is only shown (`outside`), because people
read the dry run in the daytime. A real run with nothing to delete doesn't ask OBS anything.

## "Nobody has it open" = a kernel write lease, never /proc

The script runs as the recordings' owner. It can't read another user's `/proc/<pid>/fd`, so `lsof` or
`fuser` would report a backup agent's open file as free. `strih_recordings_guard.py` asks for a write
lease (`fcntl F_SETLEASE F_WRLCK`) instead. The kernel refuses it while any other open of the file
exists: read, write or mmap, any user, any container. It needs no root, only ownership of the file.

- **Only `EAGAIN` means "in use".** `EACCES` (a file the operator doesn't own) and every other error is
  "not proven": exit 1. Move such a file out of the record directory.
- **Counting READERS is a kernel build option:** `CONFIG_IMA` or `CONFIG_FILE_LOCKING` (the
  `i_readcount` field in `include/linux/fs.h`, read in the sources of Linux 6.8 and 6.17; older ones
  weren't checked). So for each file the guard first opens it a second time itself and requires a
  refusal. A kernel that grants the lease can't prove anything: exit 1.
- **Before a delete the whole proof runs TWICE, each time from scratch:** the self-test, the lease, the
  identity of the leased file, the identity of the name, and `F_GETLEASE` (an open that is waiting
  shows there). The second one ends in the unlink, with its lease held. Once isn't enough: a writer
  that is there only during the self-test would cause the refusal the self-test takes as proof.
- **While the lease is held, anybody who opens the file waits** (milliseconds). Nothing can open it
  between the last check and the unlink.
- The test for "another user" uses a non-dumpable process: its `/proc/<pid>/fd` is just as unreadable.
  The real thing is step 4 of the checklist below.

**OBS starts recording between the check and the delete:** OBS writes a NEW file with the current
time. The run only deletes files its first plan named, and that file isn't one of them. The worst case
is one unlink (an old, closed file) in the first moments of a recording; the next turn stops.

**A remaining theoretical case:** a program looks up an old name before the unlink and opens it after
the last `F_GETLEASE`. It then gets the deleted file. OBS itself would have to reuse an old recording's
name to the second, so only after the clock went back to that second, with overwriting turned on.

## No test mode

The script and the guard read no environment variable. `bash -p` ignores `BASH_ENV` and exported
functions, `PATH` and the zone are fixed, and the guard runs as `env -i ... python3 -I -B` (no proxy
variable can send the OBS question elsewhere). The tests source the script and replace its probe
functions in their own shell. Keep it that way: a test seam in the environment would be a way to skip
a check on a real box. Only the install and verify lib has seams, and it deletes no recording.

## The units

- **A system service with `User=` the operator.** `rig-background.slice` belongs to the system manager,
  and a `--user` unit can't join it. A plain oneshot, nice 19, idle I/O, no capabilities, 600 s limit.
- **The timer: 05:30 local, every day, `Persistent=false`.** The dsync date step is at 02:00 UTC (03:00
  or 04:00 local), and `apt-daily-upgrade` at 04:00. The fleet backup's time isn't in this repo; if it
  still reads a recording, the open-file check holds the run. A box that is off at 05:30 deletes
  nothing that day, and nothing runs later instead. Never add a catch-up, a second try or `--any-time`
  to a unit: the box may be feeding a show without recording, and then it looks idle (review finding).

## Facts, setup and verify

- `STRIH_RECORDINGS_KEEP` (2 to 99 service days) and `STRIH_RECORDINGS_KEEP_TIMER` (`disabled` |
  `enabled`) on both strih boxes. Both are `none` on the stream boxes, because the loader requires
  every key on every box. The validator is `scripts/lib/strih-box-recordings-facts.sh`, which
  `avsync-dev2-install.sh` ships to dev2 with the loader. Different values at SNV and PP need a line in
  `venue-parity-exceptions.txt`.
- **Setup step 16m turns the rule OFF first, on every run,** before it reads a fact or renders a file:
  `disable`, remove the wants link, remove the keep-count file, then stop the timer and the service.
  Each part is done even when another one fails. The order after that: the directories, the files, a
  daemon-reload, the import check, **the keep count last**, then `enable`, then `start`. A failed or
  killed run, also with a reboot after it, ends off. There are two switches because systemctl may be
  what fails: without the keep-count file the script refuses to run. A crash between `enable` and
  `start` leaves the complete, enabled install, because by then everything had succeeded.
- **The directories:** `/usr/local/lib/camera-box/recordings-keep` (the script, the guard and this
  checkout's `obs_phase2.py`), `/etc/camera-box` and all of their parents must be root's, real
  directories, and not writable by group or others. Setup repairs our own. A wrong system directory
  fails the step and is never changed: fix it by hand.
- **The OBS client:** the service runs `python3 -I`, which doesn't see a user's packages.
  `python3-websocket` is the system package from setup step 11. Setup and verify run the INSTALLED
  guard's `import-check`, which connects to nothing.
- **Verify item 50:**

| Row | FAIL |
|---|---|
| `(rec-keep-install)` | a file that is missing, a symlink or different (content, mode, owner), a drop-in, or an unsafe directory |
| `(rec-keep-client)` | the installed guard can't import its OBS client |
| `(rec-keep-timer)` | not exactly the declared state; with `disabled`, also a service that runs |
| `(rec-keep-run)` | a failed, refused (exit 1) or unreadable last run. Held (exit 3), running and not run since boot are NOTEs: systemd keeps this per boot, so an older failure is only in the journal |
| `(rec-keep-space)` | free space below the larger of 45 GB and the largest service day (all its parts) + 20 GB, a plan that refuses, or anything unreadable |
| `(rec-keep-overdue)` | more than N + 2 service days on the disk, whatever the timer says, a plan that refuses, or anything unreadable. Fewer pending deletes are a NOTE with their count |
| `(rec-keep)` | a stream box with any of it, or facts that can't be read |

- The last two status rows share ONE `--status` read: one directory listing (names and stat only) and
  one `statfs`. Never add a scan, `du`, a hash or the open-file check here: a check must never cost
  packets.

## Enabling it on a box (a person; never while a test or a service uses the box)

`K=/usr/local/lib/camera-box/recordings-keep` below. Never use a real recording as test data.

1. **Set it up** with the fact still `disabled`: `sudo ./scripts/setup-strih.sh --box <box>`, then
   verify item 50.
2. **Dry run as the operator** (no sudo): `$K/strih-recordings-keep.sh; echo $?`. Every `CHECK` line must
   say `ok` (time-window may say `outside`), and it must exit 0.
3. **Read every line of the plan.** The cutoff and the KEEP rows must match the last two services.
   Every DELETE row must be one the owner's rule covers. strih-pp has two recordings left, so its plan
   must have nothing to delete. strih-snv's recordings have never been read: show its DELETE rows to the
   owner first. `find /srv/_REC -maxdepth 1 -type f ! -user "$USER"` must print nothing.
4. **Prove the open-file check with a scratch file, against another user:**
   ```bash
   D=/srv/_REC/keep-proof; mkdir "$D" && head -c 1M /dev/zero > "$D/scratch"
   /usr/bin/python3 -I -B "$K/strih_recordings_guard.py" open-check "$D"; echo $?   # free, 0
   sudo sh -c "exec 3<'$D/scratch'; sleep 60" &                                    # root has it open
   sleep 2; /usr/bin/python3 -I -B "$K/strih_recordings_guard.py" open-check "$D"; echo $?   # IN USE, 3
   wait; /usr/bin/python3 -I -B "$K/strih_recordings_guard.py" open-check "$D"; echo $?      # free, 0
   rm "$D/scratch"
   ```
   A subdirectory never counts. `NOT PROVEN ... does not count the readers` = this kernel can't prove
   it, so don't enable the rule.
5. **Measure a 25 GB delete, in an agreed off-air slot,** while somebody watches
   `program-render-audit lagged` and the packet loss on that box. The file must be fully written, and
   there must be more than 70 GB free:
   ```bash
   dd if=/dev/zero of="$D/big" bs=64M count=400 conv=fsync && sync
   read -r id size mtime < <(find "$D/big" -printf '%D:%i %s %T@\n')
   time /usr/bin/python3 -I -B "$K/strih_recordings_guard.py" delete "$D" big "$id" "$size" "$mtime"
   rmdir "$D"
   ```
   Lagged frames or loss during the delete (not during the `dd`) = don't enable the rule; report it.
6. **Enable:** set `STRIH_RECORDINGS_KEEP_TIMER` to `enabled` in `scripts/strih-boxes/<box>.env`. With
   only one strih box ready, add the `venue-parity-exceptions.txt` line, and remove it when the other
   one follows. Commit, release, re-run setup and verify item 50.
   `systemctl list-timers strih-recordings-keep.timer` must show 05:30 as the next run. **Only for a box
   that is on at 05:30.**
7. **Check the first real delete:** `journalctl -u strih-recordings-keep` shows its plan and the
   `deleted` lines. List the directory, and read the free space and `program-render-audit lagged` for
   that minute.

**A box that is off at night** (probably strih-snv) keeps the timer fact `disabled`. After steps 1 to 5,
a person runs it in an agreed off-air slot: first the dry run, then
`$K/strih-recordings-keep.sh --execute --any-time`. `--any-time` skips ONLY the time window, needs
`--execute`, and belongs in no unit, script or alias. Verify's `(rec-keep-overdue)` FAILs above N + 2
service days, so a forgotten run shows up.

## Turning it off

Set the fact to `disabled` and re-run setup. **At once, on the box:**
```bash
sudo rm -f /etc/camera-box/strih-recordings-keep.conf    # the script refuses to start without it
sudo systemctl disable --now strih-recordings-keep.timer
sudo systemctl stop strih-recordings-keep.service        # stops a run that has already started
```
Verify FAILs until setup has run again. A failed setup run also ends like this: read its error, fix
it, and re-run setup.

**Not read on a box yet:** whether the strih kernels count readers (step 4), the owner and filesystem
of the record directory on strih-snv, and what a 25 GB unlink does to OBS (step 5).

Tests: `tests/python/test_strih_recordings_keep_{plan,guard,run,setup,verify}_1565.py`.

## Router entry

- A strih box keeps only its last two services (owner 29.11.2026): service days instead of files, the
  05:00-07:00 window and `--any-time`, the checks before each delete (the kernel write lease), verify
  item 50, the enabling checklist, turning it off → `.claude/rules/strih-recordings-keep.md`
