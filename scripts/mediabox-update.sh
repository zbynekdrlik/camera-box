#!/usr/bin/env bash
# mediabox-update -- issue 1791: this computer fetches the list of the versions it should run (wanted.json of the newest
# mediabox release) to /run/mediabox-update, where the machine service compares it with what runs (:8893, `update`).
# It only looks: nothing is installed from here. Run by mediabox-update.timer as the user mediabox-status.
# A list that cannot be fetched or is none leaves the one before in its place and ends with rc 1 in the journal.
# Seams (tests): MEDIABOX_UPDATE_DIR, curl and python3 on PATH.
set -euo pipefail
dir="${MEDIABOX_UPDATE_DIR:-/run/mediabox-update}"
url="https://github.com/zbynekdrlik/mediabox/releases/latest/download/wanted.json"
new="$dir/.wanted.new"
trap 'rm -f -- "$new"' EXIT
curl -fsSL --connect-timeout 10 --max-time 60 --max-filesize 1048576 -o "$new" "$url" \
  || { echo "mediabox-update: the list could not be fetched from $url" >&2; exit 1; }
release="$(python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
if d["schema"] != 1 or not d["boxes"]:
    sys.exit("another schema, or no boxes")
print(d["release"])' "$new")" || { echo "mediabox-update: what came is no list of versions" >&2; exit 1; }
chmod 0644 "$new"
mv -f -- "$new" "$dir/wanted.json"
echo "mediabox-update: the list of release $release is here"
