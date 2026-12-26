#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; each caller sets its own strict mode, like its siblings)
#
# scripts/lib/ndi-adapters.sh -- the one network NDI may use on a box that is on the network of Dante too.
# Callers: strih-vswitcher.sh (issue 1669), obs-box-nstack.sh (issue 1667).

# ndi_adapters check|write FILE IP -> ndi.adapters.allowed is [IP], so that NDI leaves the network of
# Dante alone (issue 1669). write keeps every other key, the owner and the mode, and a right file is not touched.
ndi_adapters() {
  python3 -I - "$@" <<'PY'
import json, os, shutil, sys
mode, path, ip = sys.argv[1:]
try:
    with open(path, encoding="utf-8-sig") as f:
        doc = json.load(f)
    adapters = doc["ndi"].setdefault("adapters", {})
    if adapters.get("allowed") == [ip]:
        sys.exit(0)
    if mode == "check":
        sys.exit(1)
    adapters["allowed"] = [ip]
    new = path + ".new"
    with open(new, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, indent=2) + "\n")
    shutil.copymode(path, new)
    st = os.stat(path)
    os.chown(new, st.st_uid, st.st_gid)
    os.replace(new, path)
    print("  %s: NDI uses only %s" % (path, ip))
except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
    sys.exit("ndi_adapters: %s: %r (issue 1669)" % (path, e))
PY
}
