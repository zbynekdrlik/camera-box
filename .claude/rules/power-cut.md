---
paths:
  - "scripts/power-cut.sh"
  - "systemd/power-cut.service"
  - "tests/python/test_power_cut_1615.py"
  - "scripts/create-usb-linux.sh"
  - "scripts/install-imag-nb.sh"
---
# A box comes back by itself after a hard power cut (issue 1615)

Owner, 16.12.2026: the boxes lose power without a shutdown; every one has to come back with no repair on site.

- `scripts/power-cut.sh` + `power-cut.service`, installed on EVERY box type with the machine service
  (`scripts/lib/mediabox-status.sh`, like `rig-awake`). `install` runs inside the rw window (`boot` in `RESULT-BOX:
  changed=`), `apply` at every boot, `check` in the read-back; :8893 watches the unit.
- What it sets: `/boot/efi` `ro,nofail` (FAT has no journal; damaged, it used to stop the boot in emergency mode),
  `fsck.repair=yes panic=10` and no 30 s recordfail menu through `/etc/default/grub.d/95-power-cut.cfg`, an apt hook that
  opens the boot partition for a package run, the chipset's watchdog fed by systemd (60 s).
- Ubuntu blacklists every watchdog driver, so none loads by itself; `modprobe` by name works. Read live 16.12.2026:
  cameras `iTCO_wdt`, besiedka `wdat_wdt` (the firmware's own table).
- The four OBS PCs have kdump: a crash dumps and restarts there, and `panic` stays 0 in /proc. Cameras and besiedka have none.
- `grub.cfg` is mode 0600 on some boxes: an ordinary user's check says so and passes; the boot run reads it as root.
- A writer of the boot partition (grub-install, a new EFI file) outside apt: `mount -o remount,rw /boot/efi` first, `ro` after.
- Still open on the ticket: a read-only system disk for besiedka and the PCs, and the proof by real cuts.

## Router entry

- A box comes back by itself after a hard power cut, a crash or a freeze (issue 1615) → power-cut.md
