"""issue 1474 item 5 -- the `[8/8e]` #652 cleanup plan line for the stream recording names the Linux
stream box's exact-path `rm` over plain ssh, never a `win-stream-snv Shell: Remove-Item` (the
stream box is the Linux stream-snv since 22.10.2026, issue 1462). The strih twin is issue 1317 part
4's `strih_lx_recording_cleanup_note`; both now print through ONE quoting helper
(`shell_ssh_rm_plan_line`, scripts/lib/shell-quote.sh). A Windows stream box (an OBS_FLEET override)
keeps the Windows line byte for byte.

The three plan sites are cut out of recording-e2e.sh and RUN under `set -euo pipefail`; the printed
line is parsed by bash twice (the local paste + ssh's remote shell), as the strih test does. Tier-0.
"""
import os
import pathlib
import subprocess
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib"


def _bash(body, env=None):
    full = {k: v for k, v in os.environ.items()
            if k not in ("OBS_FLEET", "OBS_FLEET_ALIASES", "STRIH_PLATFORM", "STRIH_LX_HOST", "STREAM_USER", "STRIH_USER")}
    full.update(env or {})
    return subprocess.run(["bash", "-c", body], capture_output=True, text=True, env=full, timeout=60)


def test_the_strih_note_is_unchanged_by_the_shared_helper():
    r = _bash('. "%s/strih-platform.sh"\nstrih_lx_recording_cleanup_note "  " 10.77.9.202 "/srv/_REC/a b.mkv"' % LIB)
    assert r.stdout == '  strih-snv ssh:         ssh newlevel@10.77.9.202 "rm -f -- \'/srv/_REC/a b.mkv\'"\n', r.stdout


# --- the three recording-e2e.sh plan sites ---------------------------------------------------------


