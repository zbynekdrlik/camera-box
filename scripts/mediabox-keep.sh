#!/bin/sh
# /usr/local/sbin/mediabox-keep (issue 1615): what a service of a media box writes stays over a reboot although the
# root is read-only. Each directory of /etc/mediabox/keep-dirs is bound to a copy on the journal partition; the copy
# is made from the read-only original once. Without that partition the copy is in memory: the service still runs and
# what it writes is forgotten at the next boot. Run by mediabox-keep.service before those services start.
set -eu
R="${MEDIABOX_KEEP_ROOT:-}"
LIST="$R/etc/mediabox/keep-dirs"
STORE="$R/var/log/journal/.service-state"
if [ "$(findmnt -no FSTYPE "$R/var/log/journal" 2>/dev/null)" != ext4 ]; then
  echo "no persistent partition: what the services write is forgotten at the next boot" >&2
  STORE="$R/run/mediabox-keep"
fi
[ -d "$STORE" ] || mkdir -m 0700 "$STORE"
chown 0:0 "$STORE"
chmod 00700 "$STORE"
while IFS= read -r dir; do
  case "$dir" in '' | '#'*) continue ;; esac
  if mountpoint -q "$R$dir"; then continue; fi
  copy="$STORE/$(printf '%s' "${dir#/}" | tr / -)"
  if [ ! -d "$copy" ]; then
    # a power cut in the middle leaves only the .new, and the next boot copies again
    rm -rf -- "$copy.new"
    cp -a "$R$dir" "$copy.new"
    sync -f "$STORE"
    mv "$copy.new" "$copy"
  fi
  mount --bind "$copy" "$R$dir"
done <"$LIST"
