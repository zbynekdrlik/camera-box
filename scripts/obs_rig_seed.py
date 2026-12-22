"""issue 1644 -- the launch seed with the values saved through obs-rig's /api/config (dcontroller's rig profile)
over it. Installed beside strih_scenes.py, which imports it (setup-strih step 6).

Run as `obs_rig_seed.py MANIFEST` it prints the program audio offset (ms) the seeding would set, or `none`:
verify-strih's (audio-sync) row. Read-only, no OBS needed."""
import json
import os
import subprocess
import sys


def read_manifest(path):
    with open(path) as fh:
        return fh.read()


def seeded_text(path, config_file=None):
    """The seed at PATH with the values saved through obs-rig's /api/config over it (issue 1644: `obs-rig
    seeded`), else the plain seed: OBS must come up on something. Asked right before the seeding connects, so a
    change made meanwhile is in it. A box without obs-rig has nothing saved; an obs-rig that fails is a WARN."""
    plain = read_manifest(path)
    exe = os.environ.get("OBS_RIG_BIN", "/opt/obs-genlock/bin/obs-rig")
    if not os.access(exe, os.X_OK):
        return plain
    config_file = config_file or os.environ.get("OBS_RIG_CONFIG_FILE") or os.path.expanduser(
        "~/.local/state/obs-rig/config.json")
    try:
        r = subprocess.run([exe, "seeded", "--config-file", config_file, path], capture_output=True, text=True,
                           timeout=10)
        if r.stderr.strip():
            print("WARN " + r.stderr.strip(), file=sys.stderr)
        if r.returncode != 0:
            raise ValueError("exit %d" % r.returncode)
        json.loads(r.stdout)
        return r.stdout
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print("WARN issue 1644: `obs-rig seeded` failed for %s (%s) -- the box's own seed is used, values saved "
              "through /api/config are not" % (path, e), file=sys.stderr)
        return plain


if __name__ == "__main__":
    from strih_scenes import parse_program_audio_sync_ms  # it imports this module, so only here
    _value = parse_program_audio_sync_ms(seeded_text(sys.argv[1]))
    print("none" if _value is None else _value)
