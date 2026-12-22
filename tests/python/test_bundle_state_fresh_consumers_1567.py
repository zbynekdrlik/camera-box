"""issue 1567 -- who reads /bundle-state.json how, now that a Linux box serves a snapshot.

  * every read that follows a change (an OBS restart, a deploy, a setting write, a server restart) asks
    for `?fresh=1`, so it can never grade the state from before its own change;
  * every dev1 watchdog reads the plain snapshot through the one fetch (watchdog-common.sh
    fetch_bundle_json), which refuses a body whose `snapshot_age_s` is past the limit: UNKNOWN, named on
    stderr, never an old OK. A body without the key (a Windows box, /video.json) passes unchanged.
"""
import pathlib
import re
import subprocess

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
_COMMON = _SCRIPTS / "lib" / "watchdog-common.sh"

# path -> how many /bundle-state.json requests it makes; every one follows a change
FRESH_READERS = {
    "recording-e2e.sh": 1,
    "lib/bundle-state-selfheal.sh": 1,
    "lib/av-sync-apply-guard.sh": 2,
    "lib/strih-snv-deploy.sh": 1,
    "verify-imag.sh": 1,
}


def test_every_read_after_a_change_asks_for_a_fresh_gather():
    for name, want in FRESH_READERS.items():
        code = "\n".join(ln for ln in (_SCRIPTS / name).read_text(encoding="utf-8").splitlines()
                         if not ln.lstrip().startswith("#"))
        urls = re.findall(r"http://[^\s\"']*/bundle-state\.json[^\s\"'\\]*", code)
        assert len(urls) == want, (name, urls)
        assert all(u.endswith("/bundle-state.json?fresh=1") for u in urls), (name, urls)


def _fetch(tmp_path, body):
    f = tmp_path / "body.json"
    f.write_text(body)
    script = (f'set -uo pipefail\n. "{_COMMON}"\nX_FETCH_CMD="cat {f} --"\n'
              'fetch_bundle_json /dev/null X_FETCH_CMD; echo " rc=$?"\n')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)


def test_a_stale_snapshot_reads_unreachable_and_is_named(tmp_path):
    r = _fetch(tmp_path, '{\n  "x": "1",\n  "snapshot_age_s": "181",\n  "snapshot_epoch": "1.000"\n}')
    assert r.stdout == " rc=1\n"
    assert "181 s old" in r.stderr and "UNKNOWN" in r.stderr


def test_an_unreadable_snapshot_age_is_not_trusted(tmp_path):
    assert _fetch(tmp_path, '{"snapshot_age_s": "soon"}').stdout == " rc=1\n"


def test_a_current_snapshot_and_a_body_without_one_pass(tmp_path):
    for body in ('{"x": "1", "snapshot_age_s": "180"}', '{"x": "1"}',
                 r'{"genlock_audit_lines": ["a \"snapshot_age_s\": \"500\" b"], "snapshot_age_s": "3"}'):
        r = _fetch(tmp_path, body)
        assert r.stdout == body + " rc=0\n", r.stderr
