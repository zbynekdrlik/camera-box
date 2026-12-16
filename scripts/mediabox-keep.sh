#!/bin/sh
# /usr/local/sbin/mediabox-keep (issue 1615): what a service of a media box writes stays over a reboot although the
# root is read-only. Each directory of /etc/mediabox/keep-dirs is bound to a copy on the journal partition; the copy
# is made from the read-only original once. Without that partition the copy is in memory: the service still runs and
# what it writes is forgotten at the next boot. Run by mediabox-keep.service before those services start.
set -eu
R="${MEDIABOX_KEEP_ROOT:-}"
LIST="$R/etc/mediabox/keep-dirs"
STORE="$R/var/log/journal/.service-state"
# an ext4 the kernel made read-only after an error still reads ext4: only a write proves the place
if [ "$(findmnt -no FSTYPE "$R/var/log/journal" 2>/dev/null)" != ext4 ] || ! mkdir -p "$STORE" 2>/dev/null \
  || ! touch "$STORE/.write" 2>/dev/null; then
  echo "no writable persistent partition: what the services write is forgotten at the next boot" >&2
  STORE="$R/run/mediabox-keep"
  mkdir -p "$STORE"
fi
chown 0:0 "$STORE"
chmod 00700 "$STORE"
keep() {
  if mountpoint -q "$R$1"; then return 0; fi
  copy="$STORE/$(printf '%s' "${1#/}" | tr / -)"
  if [ ! -d "$copy" ]; then
    # a power cut in the middle leaves only the .new, and the next boot copies again
    rm -rf -- "$copy.new" && cp -a "$R$1" "$copy.new" && sync -f "$STORE" && mv "$copy.new" "$copy" || return 1
  fi
  mount --bind "$copy" "$R$1"
}
rc=0
while IFS= read -r dir; do
  case "$dir" in '' | '#'*) continue ;; esac
  keep "$dir" || { echo "FAIL: $dir has no writable place" >&2; rc=1; }
done <"$LIST"
exit "$rc"
