#!/usr/bin/env python3
"""Issue 1761 -- is the silence of a measured clip meant? PRE and POST, the opening and the closing picture, have no sound.

    avsync_program_scene.py HOST DB    prints the reason and exits 0 when it is meant, else exits 1

Asks the stream computer HOST once and only when the clip is silent: streamer's state, else the program scene of OBS.
Read-only. Any other scene, or nobody who answers, is a fault as before.
"""
import json
import os
import sys
import urllib.request

import avsync_lineup as lineup

WITHOUT_SOUND = ("PRE", "POST")
STREAMER_PORT = int(os.environ.get("AVSYNC_SCENE_STREAMER_PORT", "8785"))
OBS_PORT = int(os.environ.get("AVSYNC_SCENE_OBS_PORT", "4455"))


def program(host):
    """The name of what HOST broadcasts, None when neither streamer nor OBS says it."""
    try:
        with urllib.request.urlopen(f"http://{host}:{STREAMER_PORT}/api/v1/state", timeout=5) as r:
            return json.load(r)["program"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"program scene: streamer on {host}: {e!r}", file=sys.stderr)
    try:
        import obs_phase2 as obs
        ws = obs._conn(host, port=OBS_PORT)
        try:
            return obs._rpc(ws, "GetCurrentProgramScene", timeout_s=5)["currentProgramSceneName"]
        finally:
            ws.close()
    except Exception as e:  # noqa: BLE001 -- whatever fails here, the silence then stays a fault
        print(f"program scene: OBS on {host}: {e!r}", file=sys.stderr)
    return None


def silence_meant(db, shows):
    """The reason to judge nothing, None when the clip has sound, cannot be read, or its silence is a fault."""
    name = shows.upper() if isinstance(shows, str) else None
    if db is None or db >= lineup.AUDIO_PRESENT_DB or name not in WITHOUT_SOUND:
        return None
    return f"{name} is on the air, it has no sound"


def main(argv):
    host, text = argv
    try:
        db = float(text)
    except ValueError:
        return 1
    reason = silence_meant(db, program(host)) if db < lineup.AUDIO_PRESENT_DB else None
    if reason:
        print(reason)
    return 0 if reason else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
