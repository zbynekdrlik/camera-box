---
paths:
  - "scripts/strih-recordings-keep.sh"
  - "scripts/strih-recordings-status.sh"
  - "scripts/strih_recordings_guard.py"
  - "scripts/lib/strih-recordings-keep.sh"
  - "scripts/lib/strih-box-recordings-facts.sh"
  - "systemd/strih-recordings-keep.*"
  - "tests/python/test_strih_recordings_keep_*_1565.py"
---

# A strih box keeps its recordings while there is room (issues 1565 and 1726)

**Owner, 28.12.2026** ("chcel by som z toho strihať čo najdlhšie"; the same at PP): the oldest recording goes only
when the next service would not fit, and the last two services always stay. This replaces the owner's word of
29.11.2026 (only the last two stay).

**What goes (`srk_spare`, after the plan below):** of the recordings that may go, the oldest ones, one after the
other, until free space covers what the next service needs. The free space is read again before each delete.

**What the next service needs (`srk_room`):** the hours of `next` in dcontroller's plan of events, rounded up, x the
pictures vswitcher records on this box (the program + `recordWithProgram`) x 10.4 GB (20 Mbit/s, measured 27.12.2026,
vswitcher#92) + 20 GB, at least 45 GB. Both are asked once in a run (6 s limit). When one does not answer, the largest
service day on the disk counts. When the bit rate changes, change `SRK_BYTES_PER_HOUR`.

**Owner, 29.11.2026** (strih-pp's 250 GB disk was 98 % full with 9 service recordings): the first rule. Nothing is deleted while anything records, and a
person reads a dry run before the first real delete. **This replaces the issue-1276 rule** (never
delete a file of 1 GiB or more) **for operator recordings on the strih role only.** The stream boxes,
every other disk and the E2E files keep their old rules.

**ROZHODNUTE (main session, 29.11.2026, after the independent review):** count service days, never
files; delete automatically only from 05:00 to 07:00, with no catch-up and no second try. After the
second review: a service day needs one unbroken recording chain, `--any-time` never runs in a service
window, and setup turns the rule on only after its final verify has passed.

## Two tools, two jobs

| | `strih-recordings-keep.sh` (this one) | `strih-recordings-retention.sh` (`recordings-retention.md`) |
|---|---|---|
| deletes | operator recordings, 1 GiB or MORE | E2E files, BELOW 1 GiB |
| runs | a timer on the strih box, as the operator | by hand from dev1 |
| keeps | everything since the Nth newest service day, by the date in the NAME, and older ones while there is room | the newest N and the young ones, by mtime |

Never merge them: each one protects the files the other deletes. They share the profile resolver and
the 1 GiB constant as copies, because the E2E script is sent to a box as one `bash -s` stream. A test
compares the copies, so change both sides together.

## The decision (`srk_plan`)

- **An operator recording:** a regular file directly in the active OBS profile's record directory,
  named `YYYY-MM-DD HH-MM-SS.mkv|mp4|mov`, of at least 1 GiB. Anything else (an OBS `(2)` suffix, a
  symlink, a smaller file) is IGNORE: it never counts and is never deleted.
- **A camera's own file**, `YYYY-MM-DD HH-MM-SS camN.mkv` (N = 1..99, made by vswitcher, vswitcher#6), of at
  least 1 GiB: it never makes a service day and joins no chain, but it needs its room (`largest_day`). It
  goes when its date is before the cutoff and before the oldest kept program, and it ended before that
  program started. The E2E sweep never matches such a name, so a short camera clip is never deleted.
- **A chain:** one recording, or several parts. A recording starts at its name and ends at its mtime. The
  next one joins when its start is at most 30 s before (`SRK_CHAIN_OVERLAP_S`) and at most 120 s after
  (`SRK_CHAIN_GAP_S`) the end of the one before. Both limits are included, and the mtime's fraction
  counts. Files below 1 GiB join nothing.
- **A service day:** a date with a chain that (1) starts in that day's service window (its FIRST part's
  name), (2) lasts at least 75 min (`SRK_CHAIN_MIN_S`), from its first start to its last end, so an
  overlap isn't counted twice, and (3) has at least 10 GB (decimal). The windows are Sunday 07:00-14:00
  and Wednesday or Thursday 15:00-21:00; the end isn't included (`SRK_SERVICE_WINDOWS`, `SRK_SERVICE_DAY_BYTES`).
- **The cutoff** is the date of the Nth newest service day. DELETE (= may go, `srk_spare` decides) = chains whose LAST part started on
  an earlier date. Nothing from the cutoff date or later is ever deleted, so every part of a kept
  service stays. With fewer than N service days nothing is deleted.
- **What each odd case does:**

| Case | Result |
|---|---|
| a chain that starts just before a window, with later parts inside it | doesn't count. Another chain that day still can |
| a chain that starts inside a window and ends after it | counts |
| a service split by a gap of more than 120 s | each piece must qualify alone, or the day doesn't count: more is kept |
| a chain over midnight | counts for the date of its first part. It's never cut in two: its last part's date decides when all of it goes |
| two dates joined by a small overlap at midnight | one chain, as above |
| a partly deleted day (see the delete limit) | older than the cutoff, so it can't move it |

- **The 30 s overlap is for OBS's automatic split.** Upstream OBS 32.2.0 (the version in
  `obs-release.pin`; our fork wasn't read) makes the new file's name (whole seconds, rounded down) in
  `prepare_split_file`, and only then does its mux process close the old file (`read_change_file`). The old
  part's mtime can therefore be later than the next name. **This hasn't been measured on a real split
  recording:** see enabling step 3. Splitting stays the operator's choice (`RecSplitFile` isn't forced).
- **Names are whole seconds:** a recording can start up to 1 s after its name. The 75 min, 120 s and 30 s
  are measured from the name.
- **The keep count** comes only from the box fact, through `/etc/camera-box/strih-recordings-keep.conf`.

### Accepted risk: what else can count as a service (ROZHODNUTE)

**A recording of at least 75 min and 10 GB that starts in a window on a day without a service COUNTS, and
an older real service may then be deleted.** A rehearsal and a forgotten recording are such recordings.
So are:
- **Test recordings that follow each other within 120 s** (or overlap by up to 30 s), once together they
  reach 75 min and 10 GB: for example 8 parts of 1.6 GB and 8 min with 120 s gaps, or three 30 min E2E
  recordings of 5 GB. With gaps of more than 120 s they never form a chain. E2E files below 1 GiB never
  count. Marking the recordings that our tools start would close this. That's a separate step, not built.
- **A file whose mtime was changed within a day and without touching a later recording:** for example, a
  remux whose original is gone looks as long as the time until the remux. Its real length isn't read.

Nothing here can tell these from a service. **So a person compares the counted days with the real
services:** in the first dry run on each box, and before every manual run. The N newest counted days and
everything after the cutoff are always kept.

**The whole run refuses (exit 1, nothing deleted)** on any of these. Verify reports it.

| Refused | Why, and what to do |
|---|---|
| two recordings with the same start | A remux pair (`.mkv` + `.mp4`) would count its bytes twice. Move the copy to another directory (or delete it). Don't rename it: a new time in the name is a new recording |
| two recordings that overlap by more than 30 s, on any dates | One OBS records one file at a time: a changed clock, or a copied, restored or edited file. Move it out |
| a recording that doesn't end after the one before it (equal ends too) | The same |
| an end (mtime) that is in the future, isn't after its own start, or is over 24 h after it | The same |
| a name that isn't a real time, or is in the future | Move it out |
| a missing zone file, or an offset that isn't +0100 or +0200 | `date` silently prints UTC for a missing zone |
| any value that can't be read | |

**Time zone:** names and the clock are read in `Europe/Bratislava` by the zone's file path, so the
caller's `TZ` and `TZDIR` don't matter. `srk_date` is the only place that converts. **Daylight saving:**
the date comes from the name, and lengths, gaps and margins are in real seconds. A name in the skipped hour (29.3.2026, 02:xx)
is refused. The repeated hour (25.10.2026, 02:xx) can't say which pass it was, and is read as the second
one. A recording from the FIRST pass that ended within that hour then seems to end before it starts, so
the run refuses until somebody moves it out.

**Accepted risk (ROZHODNUTE), not covered:** a service recorded while the box's clock is wrong by days.
Its name and mtime agree, so nothing here can notice. dsync health is graded separately, and a person
reads the first real plan on each box.

**bash ignores `set -e` in `f || ...`.** Every command in the plan and the gates that can fail is
checked by hand (`recordings-retention.md` has the lesson). The listing is NUL-separated,
and `find`'s exit status is its last record (`rc=0`): a failed or cut-off listing is refused. **Never
use `wait "$!"` for a process substitution:** bash 5.2 returned -1 for it in 3 of 107,600 fresh shells
on a loaded dev1, although `find` had exited 0.

## Before EACH delete, everything is read again

One file per turn, oldest first, **at most 3 per run** (`SRK_MAX_DELETES`). The output says how many
wait for the next run, and `--status` counts every pending one. Single recordings make two deletes a
week. Services of 1.5 to 2.5 h in 15 min parts make about 16 to 20 a week, and the limit allows 21 in 7 nights.
With shorter parts the deletes fall behind. Whole undeleted days then add up, so `(rec-keep-overdue)`
still FAILs. At most one day, the partly deleted one, is missing from its count.

The turn's fresh plan must still say DELETE, and the first printed
plan must have named exactly that file (device, inode, size, mtime to the nanosecond). One clock
reading decides the turn's plan and its checks. In order:

1. **Never in a service window,** and never in the 600 s before one: neither now nor 600 s from now may be
   in a window. No option skips this. It's the first check of the run, before even the keep count is
   read, and the first check of each turn.
2. **The time:** 05:00-07:00 local, every day. No delete starts in the last 600 s
   (`SRK_WINDOW_MARGIN_S`). A turn makes four guard calls of at most 65 s each (260 s), so the margin is
   more than twice that. It equals the service's `TimeoutStartSec`; a test compares them.
3. The box has been up for 60 min.
4. No regular file in the directory changed in the last 60 min.
5. Exactly one `obs` process runs, and its websocket says `outputActive` false for recording and
   streaming, with no active `replay_buffer` in `GetOutputList`. A missing field, a password or a
   timeout is never idle. (`GetReplayBufferStatus` can't be used: it fails the same way for "not set
   up" and for a real error.) The client is the house one (`obs_phase2._conn` / `_rpc`) on the no-auth
   `127.0.0.1:4455` server of setup step 7, so there is no password anywhere.
6. The running OBS records into this directory (`GetRecordDirectory`).
   With no OBS process the running vswitcher answers for 5 and 6 (issue 1656): `/api/v1/state` says `active` false
   for the program and every camera, and its one `vswitcher-media` was started with this directory. Neither runs:
   held, as with OBS off.
7. No process has any file in the directory open.

The guard then deletes that one file while it holds the file's lease. One run at a time holds a lock on
the directory. Any-time runs (below) skip only check 2.

**A paused or suspended run deletes nothing:** a turn may take 30 s (`SRK_MAX_TURN_S`, the guard's
`MAX_TURN_S`) from before its listing to its unlink. Both sides read `CLOCK_BOOTTIME` (`/proc/uptime` in
bash), which also runs while the box is suspended. The guard checks the deadline before it takes any lease, and
again after the last proof, right before the unlink. It also refuses a deadline further ahead than 30 s.
Too late is exit 3 (held). 30 s is below the kernel's default lease-break time of 45 s
(`/proc/sys/fs/lease-break-time`). After that time, a program whose open waits for our lease gets the
file. **Not covered:** a pause between that last check and the unlink, two calls in a row. If it lasts
longer than the lease-break time, a program that opened the file meanwhile keeps reading or writing it
without a name. A box restored from a memory snapshot isn't covered either.

**Signals:** INT, TERM and HUP end the run before the next delete. `timeout` puts itself and the guard
into their own process group, so a Ctrl-C reaches only the script. The running guard call finishes,
then the trap ends the run (exit 3) and says whether that file was deleted. The trap exits by itself:
there is no flag that could be read too early. A `systemctl stop` also ends the guard, before or after
its one unlink call.

**Exit codes:** 0 done, 1 refused or not proven (a failed unit), 2 usage, 3 held by a normal state
(outside the window, in or near a service window, booted recently, recording, streaming, OBS off, an
open or fresh file, a turn that took too long, another run, a signal).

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
functions in their own shell. **No test may start the repo's or an installed script with `--execute`:** on
a strih box with the rule installed it could delete recordings. One old test did. Tests use the harness
or a copy with its own config, home, clock and guard, and a guard test refuses anything else. Keep it that way: a test seam in the environment would be a way to skip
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
- **The order in `setup-strih.sh`:**
  1. `strih_recordings_keep_off` right after the root check, before anything else is changed. It disables
     the timer, removes the wants link and the keep-count file, then stops the timer and the service.
     Each part is done even when another one fails. Wrong arguments, an invalid fact file or a run
     without root stop before this, and change nothing.
  2. Step 16m installs: off again, the directories, the files, a daemon-reload, the import check,
     **the keep count last**. It enables nothing.
  3. The final `verify-strih.sh`. Setup gives it `STRIH_REC_KEEP_SETUP=ready`, which changes ONE row: a
     timer declared `enabled` must then be exactly off (a NOTE), and one that is already on FAILs. Every
     other row, and every other verify, is graded as always. Never set it by hand.
  4. `strih_recordings_keep_turn_on`, setup's last action, only after that verify has passed. It's the
     ONE function that enables and starts the timer. It then checks it with the timer verdict that verify's own row prints, and
     on any failure turns the rule off and fails setup.
- **What a failed or killed setup leaves:** before step 16m has finished, both switches are off (the
  timer, and the keep-count file that the script needs). After it, also when the final verify fails,
  the timer is off and nothing has enabled it, and the keep count stays. Verify and the status command
  need that file, and a genlock deploy runs setup with OBS stopped, where the final verify can fail. A
  failure in step 4 removes it again. A crash between `enable` and `start` leaves the complete, enabled
  install, because everything had passed by then.
- **With the fact `enabled`, a genlock deploy or a reboot-pending setup run leaves the rule OFF.** Nothing
  is deleted, and verify FAILs `(rec-keep-timer)`. That lasts until a setup run passes its final verify
  with OBS running. `deploy-genlock-fleet.sh` runs setup with OBS stopped, accepts a failed final verify,
  starts OBS and runs verify itself, which then fails (deploy exit 5). This was read in the code; no
  deploy was run. Running setup again by hand after each deploy is not the procedure: see the
  precondition in the enabling steps.
- **A failed last run or overdue deletes also fail the final verify,** so setup doesn't enable the timer
  over them. Read the journal, and do a person's run (below).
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
| `(rec-keep-timer)` | not exactly the declared state (in setup's own verify: exactly off when `enabled` is declared); with `disabled`, also a service that runs |
| `(rec-keep-run)` | a failed, refused (exit 1) or unreadable last run. Held (exit 3), running and not run since boot are NOTEs: systemd keeps this per boot, so an older failure is only in the journal |
| `(rec-keep-space)` | less room than the next service needs, also after the pending deletes (a NOTE when the next run makes the room), a plan that refuses, or anything unreadable |
| `(rec-keep-overdue)` | deletes that still wait 2 days after the newest service, whatever the timer says, a plan that refuses, or anything unreadable. Pending deletes before that are a NOTE with their count |
| `(rec-keep)` | a stream box with any of it, or facts that can't be read |

- The installed script works out the space needed and whether deletes are overdue (`need=` and
  `overdue=` in `--status`), so verify and the status command can't disagree.
- The last two status rows share ONE `--status` read: one directory listing (names and stat only) and
  one `statfs`. Never add a scan, `du`, a hash or the open-file check here: a check must never cost
  packets.

## The status before an event (dev1, read-only)

```bash
LINUX_BOX_PW=... scripts/strih-recordings-status.sh --box strih-pp     # or strih-snv
```

**Part of the event prep for each strih box that is in use.** The full verify isn't meant for this:
never run it on a box that is ready for a service. The repo has no event-prep document, so this section
is its place. The command runs the installed script's `--report` (one directory listing and one free
space read; no lease, no lock, no question to OBS, so it's safe on a box that is ready). It shows each
counted day with its size, the pending deletes, whether they are overdue, and the free and needed space.
**Compare the days with the real services.**

| Exit | Last line | Meaning |
|---|---|---|
| 0 | `STATUS OK` | the right box answered everything, and nothing is wrong |
| 1 | `STATUS PROBLEM: ...` | overdue deletes, too little space, or a plan that refuses |
| 3 | `STATUS UNKNOWN: ...` | unreachable, timed out, another machine, not installed, unreadable or cut off. Never read it as OK |
| 2 | | wrong arguments, or `LINUX_BOX_PW` isn't set |

Pending deletes alone are no problem. The ssh call is bounded (40 s, killed 5 s later). The password comes
only from `LINUX_BOX_PW` and is passed on with `sshpass -e`, never in argv. The box's own hostname must
match. The status doesn't show whether the timer is on. Verify does.

## Enabling it on a box (a person; never while a test or a service uses the box)

**The rule goes on only after a passed verification with OBS running.** `setup-strih.sh` does that as its
last action. Two runs cannot: the genlock deploy (setup runs with OBS stopped) and a setup that needs a reboot.
Both leave it off, and `sudo scripts/strih-accept.sh --box <box>` finishes them (verify-strih, then
`strih_recordings_keep_turn_on`; on an accepted box it only grades). The deploy runs it itself as its step 9;
after a reboot a person does, and until then `(rec-keep-timer)` FAILs on a box whose fact says `enabled`.

`K=/usr/local/lib/camera-box/recordings-keep` below. Never use a real recording as test data.

1. **Set it up** with the fact still `disabled`: `sudo ./scripts/setup-strih.sh --box <box>`, then
   verify item 50.
2. **Dry run as the operator** (no sudo): `$K/strih-recordings-keep.sh; echo $?`. Every `CHECK` line must
   say `ok` (time-window may say `outside`), and it must exit 0.
3. **Read every line of the plan, and compare the counted service days with the real services**
   (`$K/strih-recordings-keep.sh --report` lists them with their sizes). A counted day that was no service
   (a rehearsal, a forgotten recording, a test) = stop, and ask the owner before anything is deleted.
   The cutoff and the KEEP rows must match the last two services.
   Every DELETE row must be one the owner's rule covers. strih-pp has two recordings left, so its plan
   must have nothing to delete. strih-snv's recordings have never been read: show its DELETE rows to the
   owner first. `find /srv/_REC -maxdepth 1 -type f ! -user "$USER"` must print nothing.
   **If OBS splits recordings on this box** (`RecSplitFile` in the profile), compare the parts of a real
   split recording, names and mtimes only: `find /srv/_REC -maxdepth 1 -name '20*' -printf '%f  %t  %s\n' | sort`.
   Each part must start between 30 s before and 120 s after the end of the one before. If one doesn't,
   the rule stays off. If there's no split recording yet, write "not measured" on the ticket, and check
   the first one before the next run.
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
   time /usr/bin/python3 -I -B "$K/strih_recordings_guard.py" delete "$D" big "$id" "$size" "$mtime" \
     "$(( $(cut -d. -f1 /proc/uptime) + 30 ))"      # the deadline: 30 s from now, on the boot clock
   rmdir "$D"
   ```
   Lagged frames or loss during the delete (not during the `dd`) = don't enable the rule; report it.
   strih-snv, 22.12.2026: the delete took 0.41 s with 0 lagged frames and 0 loss. The `dd` itself dropped
   frames and JPEG XS slices for its whole 5 minutes, so never run it on air or before a measurement
   without an OBS restart after it.
6. **Enable** (only with the precondition above): set `STRIH_RECORDINGS_KEEP_TIMER` to `enabled` in `scripts/strih-boxes/<box>.env`. With
   only one strih box ready, add the `venue-parity-exceptions.txt` line, and remove it when the other
   one follows. Commit, release, re-run setup **with OBS running** (it enables the timer only after
   its final verify has passed), then run verify.
   `systemctl list-timers strih-recordings-keep.timer` must show 05:30 as the next run. **Only for a box
   that is on at 05:30.**
7. **Check the first real delete:** `journalctl -u strih-recordings-keep` shows its plan and the
   `deleted` lines. List the directory, and read the free space and `program-render-audit lagged` for
   that minute.

## A manual run (a box that is off at night, probably strih-snv)

Such a box keeps the timer fact `disabled`. After steps 1 to 5, a person runs it in an agreed off-air
slot. Before EVERY manual run:

1. The rig lease is free, the peers have been asked, nobody uses the box, and nothing records or streams.
   OBS is running and idle. A box can feed a show without recording, and the script can't see that.
2. `$K/strih-recordings-keep.sh --report`: compare every counted day with the real services (step 3).
3. The dry run: every `CHECK` line says `ok` (time-window may say `outside`), and it exits 0. Read every
   DELETE row.
4. The open-file check against another user still works on this kernel (step 4 of the checklist). Repeat
   it after every kernel update.
5. `$K/strih-recordings-keep.sh --execute --any-time`. It deletes at most 3 recordings. If more wait,
   start again at 1.

`--any-time` skips ONLY the 05:00-07:00 window. **It is refused (exit 3) on Sundays 07:00-14:00 and
Wednesdays and Thursdays 15:00-21:00, and in the 10 min before both, and nothing overrides that.** It's checked before
anything else is read, and again before each delete. It knows only these two windows: for any other event the
agreed slot in point 1 is the only protection. It needs `--execute`, and belongs in no unit, script or
alias. `(rec-keep-overdue)` and the status command report a forgotten run above N + 2 service days.

## Turning it off

Set the fact to `disabled` and re-run setup. **At once, on the box:**
```bash
sudo rm -f /etc/camera-box/strih-recordings-keep.conf    # the script refuses to start without it
sudo systemctl disable --now strih-recordings-keep.timer
sudo systemctl stop strih-recordings-keep.service        # stops a run that has already started
```
Verify FAILs until setup has run again. A setup run that fails before step 16m has finished ends like
this too: read its error, fix it, and re-run setup.

**Not read on a box yet:** whether the strih kernels count readers (step 4), the owner and filesystem
of the record directory on strih-snv, whether either box splits recordings, the real gaps and overlaps of
split parts (step 3), how long the past services were (the tests use the ticket's sizes with plausible
lengths), and what a 25 GB unlink does to OBS (step 5).

Tests: `tests/python/test_strih_recordings_keep_{plan,guard,run,setup,verify}_1565.py`.

## Router entry

- A strih box keeps only its last two services (owner 29.11.2026): service days from unbroken
  recording chains and what else can count as one, the 05:00-07:00 window, manual runs (`--any-time`), the
  checks before each delete (the kernel write lease), the status before an event, setup's order and verify
  item 50, the enabling checklist and its precondition, turning it off → `.claude/rules/strih-recordings-keep.md`
