"""issue 1462 -- the stream box is a Linux OBS box since 22.10.2026 (stream-snv, fleet class
linux-genlock). The ONE place that knows how to reach it is scripts/lib/stream-box.sh:

  * stream_box_platform HOST     -> linux | windows, from the obs-fleet class (never a literal IP);
  * stream_box_exec ...          -> the bash text over plain ssh on Linux, the UNCHANGED PowerShell
                                    text through win_ssh_run on Windows;
  * stream_box_download ...      -> scp from the box (Linux path / Windows path);
  * stream_mbc_vban_expect HOST  -> `<stream> <port> <input>` from the Linux box's facts (the mbc
                                    VBAN input the TEST check grades), nothing on Windows.

plus the bash command builders next to the PowerShell ones (audio-presence + marker-decodability
libs). Every remote text here is RUN on a fake box (tests/python/stream_box_fakes_1462.py), so the
tests see what it does to a path with a space or a quote in it, not only how it reads.
Tier-0: no rig, no network, no cargo.
"""
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stream_box_fakes_1462 import calls, ffmpeg_calls, make_rig  # noqa: E402
import vban_leg_fakes_1439 as fk  # noqa: E402
import pytest  # noqa: E402
# issue 1584: strih-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STRIH_SNV, STREAM_SNV  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib"
STREAM_BOX = LIB / "stream-box.sh"
WIN_STREAM_FLEET = f"stream-snv|{STREAM_SNV}|windows-genlock|always"


# --- the platform ---------------------------------------------------------------------------------


# --- the mbc VBAN expectation from the box facts --------------------------------------------------


# --- issue 1495: the stream box's program from its own Dante device --------------------------------------


# --- the bash builders, run as text on the fake box -----------------------------------------------

NASTY = "/home/newlevel/it's a $HOME `id` test.mkv"


# --- the transport --------------------------------------------------------------------------------


def test_a_windows_box_without_win_ssh_run_refuses_by_name(tmp_path):
    rig = make_rig(tmp_path)
    e = dict(rig["env"], OBS_FLEET=WIN_STREAM_FLEET)
    driver = tmp_path / "solo.sh"
    driver.write_text(f'set -euo pipefail\n. "%s"\nstream_box_exec u p {STREAM_SNV} "Write-Output x" "echo x" || echo "RC=$?"\n' % STREAM_BOX)
    p = subprocess.run(["bash", str(driver)], capture_output=True, text=True, env=e, timeout=60)
    assert p.returncode == 0, p.stderr
    assert "RC=127" in p.stdout and "win-ssh-exec.sh" in p.stderr
    assert calls(rig) == []


def test_the_lib_is_source_only_and_strict_mode_free():
    text = STREAM_BOX.read_text()
    code = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert not any(ln.startswith("set -") for ln in code), "a sourced lib must not change the caller's shell options"


# --- the shared quoting helper (scripts/lib/shell-quote.sh) ------------------------------------------

QUOTE = LIB / "shell-quote.sh"


def test_shell_single_quote_is_one_word_the_shell_takes_byte_for_byte(tmp_path):
    values = [NASTY, "", "'", "''", "a'b'c", "trailing newline\n", "tab\there", "$(touch INJECTED)", "*"]
    for i, v in enumerate(values):
        driver = tmp_path / ("q%d.sh" % i)
        driver.write_text('set -euo pipefail\n. "%s"\neval "printf \'%%s\' $(shell_single_quote "$1")"\n' % QUOTE)
        p = subprocess.run(["bash", str(driver), v], capture_output=True, text=True, cwd=str(tmp_path), timeout=30)
        assert p.returncode == 0, p.stderr
        assert p.stdout == v, (v, p.stdout)
    assert not (tmp_path / "INJECTED").exists()


def test_the_quote_lib_is_source_only():
    code = [ln for ln in QUOTE.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert not any(ln.startswith("set -") for ln in code)
