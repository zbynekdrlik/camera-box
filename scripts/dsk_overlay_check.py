#!/usr/bin/env python3
"""Issue 1553 (11.12.2026): the [0/8] CG-overlay preflight of the strih program.

E2E 48719607288 recorded 40 minutes with presenter's welcome slide keyed over the strih program by the
Downstream Keyer (exeldro 0.4.4, scripts/lib/obs-downstream-keyer.sh): the recording was undecodable and
the run was lost. The keyer renders on its own output channel, so a GetSourceScreenshot of the program
SCENE never shows it (every other pixel check here is blind to it). This check asks the plugin what it
keys and looks at THAT scene:

  * `CallVendorRequest downstream-keyer get_downstream_keyers {view_name: ""}` lists every keyer of the
    main view with its current `scene` ("" = nothing keyed);
  * each keyed scene is screenshot as PNG (obs-websocket clears the texture to transparent, so the alpha
    channel is what the keyer lays over the program) and its visible share is the fraction of pixels
    with alpha > VISIBLE_ALPHA;
  * a keyed scene at or above VISIBLE_SHARE_MAX of the frame is an overlay on air: the run is refused
    at once, naming the keyer, the scene and the share.

Fail-closed: an unreadable keyer list (plugin or vendor API absent, an OBS error) or an unreadable
screenshot refuses the run too, never a pass on "could not tell".

CLI: `dsk_overlay_check.py --host <ip>` (password from $OBS_PASSWORD) prints one line per keyer and exits
0 = clean, 1 = an overlay is on air, 2 = could not read. Reuses obs_phase2's `_conn` / `_rpc` (never
a second OBS-WS client) and cv2 for the PNG decode (already a dev1 dependency).
"""

import argparse
import base64
import os
import sys

VENDOR = "downstream-keyer"
VISIBLE_ALPHA = 8
VISIBLE_SHARE_MAX = 0.005
DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 360


def keyed_scenes(response):
    """[(keyer, scene)] for every keyer of a get_downstream_keyers response that keys a scene, in the
    plugin's order. Raises TypeError when the response carries no keyer list (the plugin or its
    vendor API absent, or an unexpected shape): the caller cannot tell what is on air."""
    keyers = (response or {}).get("downstream_keyers")
    if not isinstance(keyers, list):
        raise TypeError(f"no downstream_keyers list in the {VENDOR} response: {response!r}")
    out = []
    for k in keyers:
        if not isinstance(k, dict):
            raise TypeError(f"a downstream keyer entry is not an object: {k!r}")
        scene = k.get("scene") or ""
        if scene:
            out.append((str(k.get("name") or "?"), str(scene)))
    return out


def png_bytes(image_data):
    """The raw PNG bytes of a GetSourceScreenshot `imageData` (a bare base64 string or a data URL)."""
    if not image_data:
        raise ValueError("empty screenshot data")
    b64 = image_data.split(",", 1)[1] if image_data.startswith("data:") else image_data
    return base64.b64decode(b64)


def visible_share(png):
    """The fraction of pixels with alpha > VISIBLE_ALPHA in a PNG. Raises ValueError for bytes that do
    not decode or an image without an alpha channel (it cannot tell transparent from opaque)."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError("the screenshot does not decode as an image")
    if img.ndim != 3 or img.shape[2] != 4:
        raise ValueError(f"the screenshot has no alpha channel (shape {img.shape})")
    alpha = img[:, :, 3]
    return float((alpha > VISIBLE_ALPHA).sum()) / float(alpha.size)


def verdict(keyed, shares):
    """(rc, lines) from the keyed (keyer, scene) pairs and {scene: share | Exception}: rc 0 clean,
    1 an overlay on air (any keyed scene at or above VISIBLE_SHARE_MAX), 2 a scene that could not be
    read and no overlay seen."""
    lines, overlay, unreadable = [], False, False
    if not keyed:
        lines.append("cg-overlay: no downstream keyer keys a scene -- nothing over the program")
    for keyer, scene in keyed:
        share = shares.get(scene)
        if not isinstance(share, float):
            unreadable = True
            lines.append(f"cg-overlay: keyer '{keyer}' keys scene '{scene}' but its pixels could not be read: {share}")
        elif share >= VISIBLE_SHARE_MAX:
            overlay = True
            lines.append(f"cg-overlay: keyer '{keyer}' keys scene '{scene}' with {share * 100:.1f} % of the frame "
                         f"visible -- a CG is on air over the strih program; clear it (presenter's CG) before the run")
        else:
            lines.append(f"cg-overlay: keyer '{keyer}' keys scene '{scene}', {share * 100:.2f} % visible -- clear")
    return (1 if overlay else 2 if unreadable else 0), lines


def check(fetch_keyers, fetch_screenshot):
    """(rc, lines): read the keyers through fetch_keyers() -> the vendor responseData, then each keyed
    scene through fetch_screenshot(scene) -> imageData. An unreadable keyer list is rc 2."""
    try:
        keyed = keyed_scenes(fetch_keyers())
    except Exception as e:  # noqa: BLE001 -- any failure to read the keyers is "could not tell"
        return 2, [f"cg-overlay: cannot read the downstream keyers: {e}"]
    shares = {}
    for _keyer, scene in keyed:
        if scene in shares:
            continue
        try:
            shares[scene] = visible_share(png_bytes(fetch_screenshot(scene)))
        except Exception as e:  # noqa: BLE001 -- recorded per scene, graded fail-closed by verdict()
            shares[scene] = e
    return verdict(keyed, shares)


def main(argv=None):
    ap = argparse.ArgumentParser(description="issue 1553: refuse a run while a CG is keyed over the strih program")
    ap.add_argument("--host", required=True)
    ap.add_argument("--password", default=os.environ.get("OBS_PASSWORD", ""),
                    help="default: $OBS_PASSWORD (keep a password out of argv)")
    ap.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    ap.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    a = ap.parse_args(argv)

    import obs_phase2  # local import: the pure functions above stay importable without OBS

    try:
        ws = obs_phase2._conn(a.host, a.password)
    except Exception as e:  # noqa: BLE001 -- an unreachable OBS is "could not tell", rc 2
        print(f"cg-overlay: cannot reach OBS on {a.host}: {e}")
        return 2
    try:
        def fetch_keyers():
            res = obs_phase2._rpc(ws, "CallVendorRequest", {
                "vendorName": VENDOR, "requestType": "get_downstream_keyers",
                "requestData": {"view_name": ""}})
            return res.get("responseData")

        def fetch_screenshot(scene):
            res = obs_phase2._rpc(ws, "GetSourceScreenshot", {
                "sourceName": scene, "imageFormat": "png",
                "imageWidth": a.width, "imageHeight": a.height})
            return res.get("imageData")

        rc, lines = check(fetch_keyers, fetch_screenshot)
    finally:
        ws.close()
    for line in lines:
        print(line)
    return rc


def _safe_main(argv=None):
    """main(), with any uncaught exception reported as rc 2 ("could not read"): rc 1 is reserved for an
    overlay on air, and a crash must never send the operator to clear a graphic (review 11.12.2026)."""
    try:
        return main(argv)
    except Exception as e:  # noqa: BLE001 -- every failure to check is "could not tell", rc 2
        print(f"cg-overlay: the check itself failed: {type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(_safe_main())
