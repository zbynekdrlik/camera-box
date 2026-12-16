---
paths:
  - "scripts/power-cut.sh"
  - "systemd/power-cut.service"
  - "tests/python/test_power_cut_1615.py"
  - "scripts/create-usb-linux.sh"
  - "scripts/install-imag-nb.sh"
  - scripts/mediabox-ro-root.sh
  - scripts/lib/mediabox-ro-root.sh
  - scripts/mediabox-keep.sh
  - tests/python/test_mediabox_ro_root_1615.py
---
# A box comes back by itself after a hard power cut (issue 1615)

Owner, 16.12.2026: the boxes lose power without a shutdown; every one has to come back with no repair on site.

- **Two kinds of boxes (owner, 16.12.2026).** Cameras and media boxes are pulled from the mains: full protection. The strih and
  stream PCs are work desktops, shut down normally: protection may never make their basic function worse. A box whose
  `services.json` holds `obs` (or that has none) is a work PC and gets only `nofail` and `fsck.repair=yes`: no watchdog, no
  read-only boot partition, no changed boot menu, and no read-only system disk later either.
- `scripts/power-cut.sh` + `power-cut.service`, installed on EVERY box type with the machine service
  (`scripts/lib/mediabox-status.sh`, like `rig-awake`). `install` runs inside the rw window (`boot` in `RESULT-BOX:
  changed=`), `apply` at every boot, `check` in the read-back; :8893 watches the unit.
- What a camera or media box gets: `/boot/efi` `ro,nofail` (FAT has no journal; damaged, it used to stop the boot in emergency mode),
  `fsck.repair=yes panic=10` and no 30 s recordfail menu through `/etc/default/grub.d/95-power-cut.cfg`, an apt hook that
  opens the boot partition for a package run, the chipset's watchdog fed by systemd (60 s).
- Ubuntu blacklists every watchdog driver, so none loads by itself; `modprobe` by name works. Read live 16.12.2026:
  cameras `iTCO_wdt`, besiedka `wdat_wdt` (the firmware's own table).
- The four OBS PCs have had kdump all along: a crash dumps and restarts there. Cameras and besiedka have none.
- `grub.cfg` is mode 0600 on some boxes: an ordinary user's check says so and passes; the boot run reads it as root.
- A writer of the boot partition (grub-install, a new EFI file) outside apt: `mount -o remount,rw /boot/efi` first, `ro` after.
- Still open on the ticket: besiedka's switch to its read-only system disk (tool below), and the proof by real cuts.

## Router entry

- A box comes back by itself after a hard power cut, a crash or a freeze (issue 1615) → power-cut.md

## The read-only system disk of a plain media box (besiedka)

- `scripts/mediabox-ro-root.sh --plan|--apply|--verify --box NAME`. A camera has it from setup-device STEP 18, a work PC
  never gets it (owner 16.12.2026); both are refused by name.
- `--apply` writes the files and restarts nothing: it counts from the next boot. The fstab is written last.
- **What a service must keep** is a line of `mediabox_keep_dirs` (by declared service). `mediabox-keep.service` binds each
  directory to its copy on the journal partition before the services start, so units and installers keep their own paths.
  Without the partition the copy is in memory. A service the list does not know stops the program: read first what it writes.
- Before a switch every installer that writes there needs its own window (`ro-window.md`): vdisplay and dsync have it.
  `mediabox-net.sh` refuses a read-only root by name: a person opens the root, changes the network and restarts the box.
  Open before besiedka is switched: the remoteos agent's updater (remoteos-mcp's issue 174). dlisten writes only its own
  directory, dstack opens the root for its updates.
