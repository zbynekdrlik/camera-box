"""#1331 -- scripts/avsync-report-post.sh posts the owner's lip-sync report of a session: the rows it fetches go
through the decider, the messages go to Discord, and the state is committed only after they were delivered.
The fetch is stubbed (`AVSYNC_REPORT_FETCH_CMD`), so no test reads dev2.
"""

import pathlib
import subprocess

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_HOME = str(pathlib.Path.home())
_WATCHDOG = _ROOT / "scripts" / "avsync-report-post.sh"


# issue 1441: three confident clips ending now = one live session with a verdict.
_START_FETCH = (
    "n=$(date +%s); for d in 180 90 0; do printf '%s\\t%s\\n' \"$((n - d))\" "
    "\"measured: db=-5.0 [2026-09-17 19:00:59] AV offset +3 fr (+120 ms) conf 5.4 "
    ":: audio predbieha video o ~120 ms -> ZNIZ '2ME PGM' latency o 120\"; done"
)


def _run_dry_run(env_extra, tmp_path):
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": _HOME,
        # issue 1441: the watchdog loops every venue; these are SNV-session tests (one venue).
        "AVSYNC_VENUES": "snv",
        "AVSYNC_REPORT_STATE_FILE": str(tmp_path / "report-state.json"),
        # issue 1441: never read the live rig mode from a test.
        "AVSYNC_PRODUCTION": "yes",
    }
    env.update(env_extra)
    proc = subprocess.run(
        ["bash", str(_WATCHDOG), "--dry-run"],
        env=env,
        capture_output=True,
        text=True,
    )
    return proc


def test_report_pass_would_post_a_verified_session_message(tmp_path):
    # Three CONFIDENT clips up to "now" => a live session with a verdict => the FIRST VERDICT
    # ("📐 A/V overené ... (vysielanie)") message. --dry-run must LOG a "WOULD post", never POST.
    proc = _run_dry_run({"AVSYNC_REPORT_FETCH_CMD": _START_FETCH}, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "WOULD post" in proc.stderr, proc.stderr
    assert "📐 A/V overené" in proc.stderr, proc.stderr
    # the OLD raw one-clip forward is GONE
    assert "📐 A/V-sync meranie:" not in proc.stderr


def test_report_pass_no_rows_is_a_quiet_noop(tmp_path):
    # An empty fetch (no rows) must post nothing and never crash the pass.
    proc = _run_dry_run({"AVSYNC_REPORT_FETCH_CMD": "true"}, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "WOULD post" not in proc.stderr


# ── #1331 F1/F2: transactional delivery -- commit report state ONLY after Discord delivery ───────

import json as _json
import stat as _stat


def _run_live(tmp_path, curl_http_code, fetch):
    """Run the watchdog NON-dry-run with a fake `curl` (returns curl_http_code) + a fixture Discord
    env carrying a token, so post_discord_verdict actually attempts a POST. Returns (proc, state_path,
    curl_marker)."""
    binp = tmp_path / "bin"
    binp.mkdir()
    curl = binp / "curl"
    marker = tmp_path / "curl-calls.log"
    # Mimic real `curl -sS -w '\n%{http_code}'`: print body + newline + the forced http code.
    curl.write_text(
        "#!/bin/sh\n"
        'echo "CURL $*" >> "%s"\n' % marker
        + "printf '%%s\\n%%s' '{\"id\":\"1\"}' '%s'\n" % curl_http_code
        + "exit 0\n"
    )
    curl.chmod(curl.stat().st_mode | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH)

    disc_env = tmp_path / "discord.env"
    disc_env.write_text("DISCORD_BOT_TOKEN=faketoken\n")

    # issue 1441: the report state is per venue, derived from AVSYNC_REPORT_STATE_FILE.
    state_path = tmp_path / "report-state-snv.json"
    env = {
        "PATH": f"{binp}:/usr/bin:/bin",
        "HOME": _HOME,
        "AVSYNC_VENUES": "snv",
        "AVSYNC_REPORT_STATE_FILE": str(tmp_path / "report-state.json"),
        "AVSYNC_DISCORD_ENV": str(disc_env),
        "AVSYNC_REPORT_FETCH_CMD": fetch,
        "AVSYNC_PRODUCTION": "yes",
    }
    proc = subprocess.run(
        ["bash", str(_WATCHDOG)], env=env, capture_output=True, text=True
    )
    return proc, state_path, marker


def test_state_is_committed_only_after_a_successful_discord_post(tmp_path):
    proc, state_path, marker = _run_live(tmp_path, "200", _START_FETCH)
    assert proc.returncode == 0, proc.stderr
    assert marker.exists() and "CURL" in marker.read_text(), "a POST must have been attempted"
    assert state_path.exists(), "on a successful post the advanced report state must be committed"
    st = _json.loads(state_path.read_text())
    assert st["last_verdict"] == "NESEDI"


def test_state_is_NOT_committed_when_the_discord_post_fails(tmp_path):
    # A transient POST failure (HTTP 500) must NOT advance the dedup state -- else the message is
    # permanently lost (the exact "missing verified-A/V messages" failure this ticket fixes).
    proc, state_path, marker = _run_live(tmp_path, "500", _START_FETCH)
    assert proc.returncode == 0, proc.stderr  # non-fatal: the pass survives
    assert marker.exists() and "CURL" in marker.read_text(), "a POST must have been attempted"
    if state_path.exists():
        st = _json.loads(state_path.read_text())
        assert st.get("last_verdict") is None, (
            "a failed post must NOT commit the verdict -- the next pass must re-emit the message"
        )


def test_dry_run_never_mutates_the_production_report_state(tmp_path):
    # A manual --dry-run during a live must not consume the real dedup state.
    proc = _run_dry_run({"AVSYNC_REPORT_FETCH_CMD": _START_FETCH}, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "WOULD post" in proc.stderr
    state_path = tmp_path / "report-state-snv.json"
    assert not state_path.exists(), "--dry-run must never create/mutate the production report state"
    assert not (tmp_path / "report-state.json").exists()
