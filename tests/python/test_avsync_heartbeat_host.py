"""#1331 -- unit tests for the heartbeat SOURCE selection added to scripts/lib/avsync-heartbeat.sh.

The lipsync measurement moved OFF the stream box onto dev2 (GPU); the heartbeat CONTRACT is
unchanged, only where it is read from differs. `AVSYNC_HEARTBEAT_HOST` selects "dev2" (default: its status
page over HTTP, issue 1599) or "stream" (the retired Windows box, sshpass + cmd.exe `type`).
"""

import pathlib
import subprocess
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_HOME = str(pathlib.Path.home())
_LIB = _ROOT / "scripts" / "lib" / "avsync-heartbeat.sh"
_SEP = "---AVSYNC-HB-SEP---"


def _run(body: str, env_extra: dict | None = None) -> str:
    """Source avsync-heartbeat.sh (its functions only -- it is a pure lib) and run `body`."""
    env = {"PATH": "/usr/bin:/bin", "HOME": _HOME, "SCRIPT": str(_LIB)}
    if env_extra:
        env.update(env_extra)
    harness = 'set -uo pipefail\n. "$SCRIPT"\n' + body
    proc = subprocess.run(
        ["bash", "-c", harness], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, (
        f"harness exited {proc.returncode}\nstdout={proc.stdout!r}\nstderr={proc.stderr!r}"
    )
    return proc.stdout


# ── host selection default + override ────────────────────────────────────────


def test_default_host_is_dev2():
    assert _run("avsync_heartbeat_host").strip() == "dev2"


def test_host_override_stream():
    assert _run("avsync_heartbeat_host", {"AVSYNC_HEARTBEAT_HOST": "stream"}).strip() == "stream"


def test_host_override_dev2_explicit():
    assert _run("avsync_heartbeat_host", {"AVSYNC_HEARTBEAT_HOST": "dev2"}).strip() == "dev2"


# ── what is read: dev2's page without a login, the retired Windows box over sshpass ──────────────


def _status(venue, page):
    return _run("avsync_heartbeat_from_status %s <<<\"$PAGE\"" % venue, {"PAGE": page})


def test_a_venue_of_the_page_reads_as_its_line_and_the_separator():
    page = '{"venues":{"snv":{"epoch":17,"last":"measured: x"},"pp":{"epoch":null,"last":null}}}'
    assert _status("snv", page) == "17\tmeasured: x\n" + _SEP + "\n"
    assert _status("pp", page) == _SEP + "\n"          # never measured: stale, not unread


def test_an_answer_without_the_venue_or_its_epoch_is_no_data():
    for page in ("<html>", "{}", '{"venues":{"pp":{"epoch":1,"last":"x"}}}', '{"venues":{"snv":{"age_s":3,"last":"x"}}}'):
        assert _status("snv", page) == "", page


def test_an_unknown_host_is_refused():
    assert _run("avsync_heartbeat_probe snv none || echo RC=$?") == "RC=1\n"


def test_dev2_is_read_without_any_login():
    text = _LIB.read_text()
    assert "newlevel@dev2" not in text


def test_the_windows_probe_types_both_files():
    out = _run("avsync_heartbeat_probe_cmd")
    assert "type " in out and "C:\\avsync\\avsync-watchdog-heartbeat.txt" in out and _SEP in out and "2>nul" in out


def test_stream_ssh_prefix_uses_sshpass():
    lines = _run("avsync_heartbeat_ssh_prefix_argv").splitlines()
    assert lines[0] == "sshpass" and "-p" in lines
    assert any(f"@{STREAM_SNV}" in l for l in lines)


def test_stream_ssh_prefix_honors_env_overrides():
    out = _run("avsync_heartbeat_ssh_prefix_argv", {"STREAM_PW": "secretpw", "STREAM_USER": "svc", "STREAM_IP": "10.0.0.9"})
    assert "secretpw" in out.splitlines() and "svc@10.0.0.9" in out.splitlines()


# ── vlc-leg presence (skip on dev2, present on stream) ───────────────────────


def test_has_vlc_leg_false_on_dev2_true_on_stream():
    assert _run("avsync_heartbeat_has_vlc_leg dev2 && echo YES || echo NO").strip() == "NO"
    assert _run("avsync_heartbeat_has_vlc_leg stream && echo YES || echo NO").strip() == "YES"


def test_has_vlc_leg_default_is_dev2_no():
    assert _run("avsync_heartbeat_has_vlc_leg && echo YES || echo NO").strip() == "NO"


# ── the dev2 probe output still parses through the SHARED extractor/parsers ───


def test_dev2_probe_output_parses_watchdog_segment_and_epoch():
    # Simulate dev2's `cat` output: one heartbeat line, then the separator, then an EMPTY vlc half.
    body = (
        'OUT="$(printf \'%s\\n%s\\n\' "1700000000\tmeasured: db=-5.4 [x] AV offset +0 fr (+0 ms) conf 8.0 :: A/V sync OK (offset 0 ms)" "'
        + _SEP
        + '")"\n'
        'seg="$(avsync_heartbeat_extract_segment "$OUT" watchdog)"\n'
        'echo "EPOCH=$(avsync_heartbeat_last_epoch "$seg")"\n'
        'echo "VLC=[$(avsync_heartbeat_extract_segment "$OUT" vlc)]"\n'
    )
    out = _run(body)
    assert "EPOCH=1700000000" in out
    assert "VLC=[]" in out   # dev2 has no vlc heartbeat -> empty, never a spurious value
