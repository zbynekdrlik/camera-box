# The operator's stick

A USB stick that starts Linux and opens presenter's operator page in Chrome, full screen, without touching the
computer it is in. Made for the operator's iMac in Poprad (issue 1780, the trial is zbynekdrlik/dcontroller#467).

## Make one

1. CI makes it: `gh workflow run operator-stick.yml --ref dev`, then `gh run download <run> -n operator-stick`. The
   artifact `operator-stick-try` has the pictures and the log of the trial in a virtual computer.
2. Write it onto a stick of 8 GB or more. Everything on that stick is lost, so look at the name twice (`lsblk`):
   `zstd -dc operator-stick.img.zst | sudo dd of=/dev/sdX bs=4M oflag=direct status=progress conv=fsync`

## Start it

- **Mac:** hold Option (Alt) while it starts, choose "EFI Boot". Without the key the Mac starts macOS as always.
- **PC:** choose the USB stick in the boot menu. Secure Boot may stay on.

It takes the cable network by DHCP. Wi-Fi is not set up. Pulling the stick out does no harm to the computer.

## Change it

`operator/settings.txt` on the stick's first partition opens on any computer: `URL`, `KEYBOARD` (the first one is used,
left Alt and Shift go to the next), `SCALE` (`auto` is 2 from 1800 lines up, else 1).

## Reach it

`ssh newlevel@operator-pp` (the rig's usual password, sudo without one). `DISPLAY=:0 scrot` takes a picture of the
screen. Chrome's own tools listen on port 9222 of the stick itself: `ssh -L 9222:127.0.0.1:9222 …`.

## How it stays off the computer's disks and spares the stick

- `scripts/stick` mounts the stick's first partition by its GUID and nothing else, read-only. The system is one
  squashfs file, and what it writes goes to memory and is lost at the end.
- udev closes every disk that is not on USB for writing. Swap, GPT automount and udisks are off.
- `operator-keep` packs the browser's data and the ssh key into one file on the second partition: at the end, and every
  10 minutes when something changed. That partition is mounted only for that moment.
- `try.py` checks all of this in CI, with a disk that has a file system and a swap to tempt it.
