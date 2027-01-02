#!/usr/bin/env python3
"""issue 808 -- the two bkshading RELAY code gaps found live on 25.9.2026.

Gap 1 (setup-device.sh never provisions the relay): the M.2 re-provisioning of cam1-4 left NO relay
on them -- no unit, no binary, no gphoto2 -- because the relay was installed only by the separate
bkshading-provision-relay.sh + bkshading-deploy-relay.sh, and verify-device.sh graded a missing relay
`na`. The fix: the relay install functions live in ONE sourced lib
(scripts/lib/bkshading-relay-provision.sh) that BOTH bkshading-provision-relay.sh and setup-device.sh
source; setup-device.sh provisions the relay ENABLE-only with the enable-state following the rig mode
(TEST: the relay roster -- the source box + cam2 -- is installed DISABLED, the issue-1311 passive
rule); verify-device.sh gains the (ao) relay check before (q).

Gap 2 (bkshading-deploy-relay.sh): it swapped the binary under a RUNNING relay, so the final
`remount,ro` failed "busy" on the deleted-but-open binary -- and the script swallowed that failure,
reported OK and left the root read-WRITE (cam6/cam7). It also resolved a stale main run. The fix:
STOP the relay before the swap and restore its previous active state after; FAIL LOUD (non-zero,
naming the holder via `fuser -vm /` / `lsof +L1`) when the ro remount fails; resolve the newest
SUCCESSFUL run that carries the artifact through the ONE shared resolver deploy-fleet.sh also uses
(scripts/lib/ci-run-resolve.sh).

Tier-0: stdlib-only, fakes for ssh/scp/gh/systemctl, a temp root -- no rig, no root, no network.
"""
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_bkshading_deploy_relay_808 import _fake_deploy_env, _relay, _write_fake  # noqa: E402
from shading_release_fake_1487 import fake_release_env, pin_for_args  # noqa: E402

# issue 1452 (owner 10.11.2026): a box on the REST relay pin runs its relay in every rig mode. The
# rig-mode lifecycle cases below are about the gphoto2 relay, so they run against a pin map that
# lists no box (every box takes the gphoto2 fleet pin); the REST case is pinned in
# tests/python/test_bkshading_relay_always_on_1452.py.
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _gphoto2_only_pin_map(tmp_path, monkeypatch):
    m = tmp_path / "shading-release-boxes.txt"
    m.write_text("# no box listed: every box takes scripts/shading-release.pin\n")
    monkeypatch.setenv("SHADING_RELEASE_BOXES_FILE", str(m))

DEPLOY = os.path.join(REPO, "scripts", "bkshading-deploy-relay.sh")
DEPLOY_FLEET = os.path.join(REPO, "scripts", "deploy-fleet.sh")
PROVISION = os.path.join(REPO, "scripts", "bkshading-provision-relay.sh")
SETUP = os.path.join(REPO, "scripts", "setup-device.sh")
VERIFY = os.path.join(REPO, "scripts", "verify-device.sh")
PROV_LIB = os.path.join(REPO, "scripts", "lib", "bkshading-relay-provision.sh")
RESOLVE_LIB = os.path.join(REPO, "scripts", "lib", "ci-run-resolve.sh")
UNIT = os.path.join(REPO, "systemd", "bkshading-relay.service")
RELAY_BIN_PATH = "/usr/local/bin/bkshading-relay"
ARTIFACT = "bkshading-linux-amd64"


def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def _write_exec(path, body):
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _src(lib, snippet, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(
        ["bash", "-c", '. "%s"\n%s' % (lib, snippet)], capture_output=True, text=True, env=e
    )


def _noncomment(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


# =============================================================================================
# Shared CI run resolver (scripts/lib/ci-run-resolve.sh) -- ONE resolver, deploy-fleet + relay
# =============================================================================================
RUNS = [
    # deliberately OUT of createdAt order, with a failure newer than every success; full 40-hex
    # shas, because the resolver reads a real commit sha off the branch head (#1394)
    {"databaseId": 100, "createdAt": "2026-09-04T09:17:04Z", "conclusion": "success", "headSha": "a" * 40},
    {"databaseId": 300, "createdAt": "2026-09-25T17:34:20Z", "conclusion": "success", "headSha": "c" * 40},
    {"databaseId": 400, "createdAt": "2026-09-25T19:00:00Z", "conclusion": "failure", "headSha": "d" * 40},
    {"databaseId": 200, "createdAt": "2026-09-25T07:08:01Z", "conclusion": "success", "headSha": "b" * 40},
]


def test_resolve_lib_parses():
    assert os.path.isfile(RESOLVE_LIB), "missing the shared resolver lib %s" % RESOLVE_LIB
    r = subprocess.run(["bash", "-n", RESOLVE_LIB], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_newest_success_filter_orders_by_created_at_and_drops_failures():
    # The ONE jq program the resolver hands to gh's built-in --jq (no standalone jq on a cambox).
    r = _src(RESOLVE_LIB, 'printf "%s" "$J" | jq -r "$(ci_run_newest_success_filter)"',
             env={"J": json.dumps(RUNS)})
    assert r.returncode == 0, r.stderr
    rows = [ln.split() for ln in r.stdout.splitlines()]
    assert [x[0] for x in rows] == ["300", "200", "100"], r.stdout
    assert rows[0] == ["300", "2026-09-25T17:34:20Z", "c" * 40], rows


def test_resolver_uses_only_gh_builtin_jq():
    body = _noncomment(_read(RESOLVE_LIB))
    assert not re.search(r"(^|[|;&]\s*)jq\b", body, re.M), "no standalone jq: a cambox has gh but no jq"
    assert "--jq" in body


def _fake_gh(tmp, runs, artifacts_by_run, log, head=None):
    """A fake gh: `run list` prints RUNS through its --jq program (like gh's built-in jq), filtered
    by `--commit <sha>` when given; `api .../branches/<b>` answers the branch HEAD (#1394: the
    resolver anchors on it -- by default the headSha of the newest run by createdAt, here the failed
    run 400, so these issue-808 cases keep resolving through the older-success walk);
    `api .../runs/<id>/artifacts` lists that run's artifacts; `run view <id>` prints a headSha;
    `run download <id> -n <a> --dir <d>` writes <d>/bkshading-relay."""
    runs_json = os.path.join(tmp, "runs.json")
    with open(runs_json, "w", encoding="utf-8") as f:
        json.dump(runs, f)
    if head is None:
        head = max(runs, key=lambda x: x["createdAt"])["headSha"] if runs else "0" * 40
    branch_json = os.path.join(tmp, "branch.json")
    with open(branch_json, "w", encoding="utf-8") as f:
        json.dump({"commit": {"sha": head}}, f)
    arts = os.path.join(tmp, "arts")
    os.makedirs(arts, exist_ok=True)
    for rid, names in artifacts_by_run.items():
        with open(os.path.join(arts, str(rid)), "w", encoding="utf-8") as f:
            f.write("\n".join(names) + ("\n" if names else ""))
    gh = os.path.join(tmp, "fake-gh")
    body = (
        "#!/usr/bin/env bash\n"
        'printf "GH %s\\n" "$*" >> "__LOG__"\n'
        'if [ "$1 $2" = "run list" ]; then\n'
        '  q=""; c=""; for a in "$@"; do [ "${prev:-}" = "--jq" ] && q="$a"; [ "${prev:-}" = "--commit" ] && c="$a"; prev="$a"; done\n'
        '  src="__RUNS__"\n'
        '  if [ -n "$c" ]; then src="__RUNS__.commit"; jq --arg c "$c" "[.[] | select(.headSha == \\$c)]" "__RUNS__" > "$src"; fi\n'
        '  if [ -n "$q" ]; then jq -r "$q" "$src"; else cat "$src"; fi; exit 0\n'
        "fi\n"
        'if [ "$1" = "api" ]; then\n'
        '  case "$2" in */branches/*) q=""; for a in "$@"; do [ "${prev:-}" = "--jq" ] && q="$a"; prev="$a"; done; jq -r "$q" "__BRANCH__"; exit 0 ;; esac\n'
        '  id="$(printf "%s" "$2" | sed -n "s#.*/runs/\\([0-9]*\\)/artifacts.*#\\1#p")"\n'
        '  [ -f "__ARTS__/$id" ] && cat "__ARTS__/$id"; exit 0\n'
        "fi\n"
        'if [ "$1 $2" = "run view" ]; then echo "sha-of-$3"; exit 0; fi\n'
        'if [ "$1 $2" = "run download" ]; then\n'
        '  d=""; while [ $# -gt 0 ]; do [ "$1" = "--dir" ] && d="$2"; shift; done\n'
        '  mkdir -p "$d"; printf "RELAYBIN" > "$d/bkshading-relay"; printf "CAMBOX" > "$d/vcapture"; exit 0\n'
        "fi\n"
        "exit 0\n"
    ).replace("__LOG__", log).replace("__RUNS__", runs_json).replace("__ARTS__", arts)
    body = body.replace("__BRANCH__", branch_json)
    _write_exec(gh, body)
    return gh


def test_latest_success_skips_a_run_missing_the_artifact():
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "gh.log")
        # the newest SUCCESS (300) has no bkshading artifact -> the resolver falls to 200.
        gh = _fake_gh(tmp, RUNS, {300: ["camera-box-linux-amd64"], 200: [ARTIFACT], 100: [ARTIFACT]}, log)
        r = _src(RESOLVE_LIB, "ci_run_latest_success zbynekdrlik/mediabox main ci.yml %s" % ARTIFACT,
                 env={"CI_RUN_RESOLVE_GH": gh})
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == "200", (r.stdout, r.stderr)
        # the run list is NOT filtered server-side by status (the stale-pick path) -- client-side only
        calls = _read(log)
        assert "--status" not in calls, calls


def test_latest_success_picks_newest_success_by_created_at():
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "gh.log")
        gh = _fake_gh(tmp, RUNS, {300: [ARTIFACT], 200: [ARTIFACT], 100: [ARTIFACT]}, log)
        r = _src(RESOLVE_LIB, "ci_run_latest_success zbynekdrlik/mediabox main ci.yml %s" % ARTIFACT,
                 env={"CI_RUN_RESOLVE_GH": gh})
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == "300", r.stdout


def test_latest_success_fails_when_no_run_carries_the_artifact():
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "gh.log")
        gh = _fake_gh(tmp, RUNS, {}, log)
        r = _src(RESOLVE_LIB, "ci_run_latest_success zbynekdrlik/mediabox main ci.yml %s" % ARTIFACT,
                 env={"CI_RUN_RESOLVE_GH": gh})
        assert r.returncode != 0, "no run carrying the artifact must be a non-zero resolve"
        assert r.stdout.strip() == "", r.stdout


def test_deploy_fleet_uses_the_one_resolver_and_the_relay_deploy_none():
    s = _read(DEPLOY_FLEET)
    assert "lib/ci-run-resolve.sh" in s, "deploy-fleet.sh must source the shared resolver"
    assert "ci_run_latest_success" in _noncomment(s), "deploy-fleet.sh must call ci_run_latest_success"
    # the old server-side-filtered one-shot query is gone
    assert not re.search(r"--status success --limit 1", _noncomment(s))
    # issue 1487: the relay deploy resolves no CI run at all
    assert "ci-run-resolve" not in _read(DEPLOY) and "gh run" not in _noncomment(_read(DEPLOY))


# =============================================================================================
# bkshading-deploy-relay.sh: stop before swap, restore after, FAIL LOUD on a busy ro remount
# =============================================================================================
def _deploy_env(tmp, remote_sha, was_active="active", ro_fails=False):
    """The fake box of test_bkshading_deploy_relay_808.py (ssh runs the remote program there) with a relay in state
    WAS_ACTIVE; RO_FAILS = somebody holds the root when the window closes. Returns (env, log)."""
    env, log = _fake_deploy_env(tmp, remote_sha, was=was_active)
    if ro_fails:
        env["FAKE_RO_FAIL"] = "1"
    return env, log


def _bin(tmp):
    p = os.path.join(tmp, "bkshading-relay")
    with open(p, "wb") as f:
        f.write(b"RELAYBINARYCONTENT")
    with open(p, "rb") as f:
        return p, hashlib.sha256(f.read()).hexdigest()


def _run_deploy(args, env):
    e = dict(os.environ)
    e.update(env)
    e.update(pin_for_args(args))
    return subprocess.run(["bash", DEPLOY] + args, capture_output=True, text=True, env=e)


def test_active_relay_is_stopped_before_the_swap_and_started_after_the_ro_remount():
    with tempfile.TemporaryDirectory() as tmp:
        b, sha = _bin(tmp)
        env, log = _deploy_env(tmp, sha, was_active="active")
        r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
        assert r.returncode == 0, r.stdout + r.stderr
        calls = _read(log)
        i_stop = calls.find("systemctl stop bkshading-relay")
        i_rw = calls.find("remount,rw /")
        i_mv = calls.find("mv -f ")
        i_ro = calls.find("remount,ro /")
        i_start = calls.find("systemctl start bkshading-relay")
        assert i_stop >= 0, "an ACTIVE relay must be stopped before the swap:\n" + calls
        assert i_start >= 0, "an ACTIVE relay must be restored (started) after the swap:\n" + calls
        assert i_stop < i_rw < i_mv < i_ro < i_start, "order must be stop -> rw -> mv -> ro -> start:\n" + calls
        assert _relay(tmp).read_bytes() == b"RELAYBINARYCONTENT"


def test_inactive_relay_is_neither_stopped_nor_started():
    with tempfile.TemporaryDirectory() as tmp:
        b, sha = _bin(tmp)
        env, log = _deploy_env(tmp, sha, was_active="inactive")
        r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
        assert r.returncode == 0, r.stdout + r.stderr
        calls = _read(log)
        assert "is-active" in calls, "the deploy must READ the relay's active state first:\n" + calls
        assert "systemctl stop bkshading-relay" not in calls
        assert "systemctl start bkshading-relay" not in calls, "an inactive relay must stay stopped"


def test_failed_ro_remount_fails_loud_and_names_the_holder():
    with tempfile.TemporaryDirectory() as tmp:
        b, sha = _bin(tmp)
        env, log = _deploy_env(tmp, sha, was_active="active", ro_fails=True)
        r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
        out = r.stdout + r.stderr
        assert r.returncode != 0, "a failed remount,ro must FAIL the deploy (the cam6/cam7 rw root):\n" + out
        assert "OK: relay deployed" not in out, "must never report OK while the root stays read-write"
        assert re.search(r"read-?WRITE|read-write", out, re.I), out
        calls = _read(log)
        assert "processes with a file open for WRITING" in out and "holders of deleted-but-open files" in out, \
            "the box's own holder listing must reach the operator:\n" + out
        assert "holder(s): systemd-journal[76355]; relay[4242]" in out, out
        assert "4242" in out, "the error must NAME the holder (command + pid):\n" + out
        assert "systemd-journal" in out, "the WRITER is named too (issue 1407):\n" + out
        # issue 1407: a root left writable starts NOTHING -- the relay stays stopped, named.
        assert "systemctl start bkshading-relay" not in calls, calls
        assert "STOPPED" in out, out


def test_ro_holder_summary_is_pure():
    r = _src(
        os.path.join(REPO, "scripts", "lib", "ro-window.sh"),
        'ro_window_deleted_holders "$T"',
        env={"T": "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NLINK NODE NAME\n"
                  "bkshading 4242 root txt REG 8,2 9000 0 1234 /usr/local/bin/bkshading-relay (deleted)\n"
                  "journald 99 root 5w REG 8,2 1 0 55 /var/x (deleted)\n"},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "bkshading[4242] /usr/local/bin/bkshading-relay; journald[99] /var/x", r.stdout
    empty = _src(os.path.join(REPO, "scripts", "lib", "ro-window.sh"),
                 'ro_window_deleted_holders ""')
    assert empty.returncode == 0 and empty.stdout.strip() == ""


def test_restore_action_is_pure_and_never_starts_an_inactive_relay():
    lib = os.path.join(REPO, "scripts", "lib", "bkshading-deploy-runtime.sh")
    for was, want in (("active", "start"), ("activating", "start"), ("reloading", "start"),
                      ("inactive", "none"), ("failed", "none"), ("deactivating", "none"),
                      ("unknown", "none"), ("", "unreadable")):
        r = _src(lib, 'bkshading_deploy_restore_action "$W"', env={"W": was})
        assert r.returncode == 0 and r.stdout.strip() == want, (was, r.stdout)


# =============================================================================================
# The ONE relay provisioning lib + its enable-state decision
# =============================================================================================
def test_provision_lib_parses_and_both_callers_source_it():
    assert os.path.isfile(PROV_LIB), "missing %s" % PROV_LIB
    r = subprocess.run(["bash", "-n", PROV_LIB], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for p in (PROVISION, SETUP):
        assert "lib/bkshading-relay-provision.sh" in _read(p), "%s must source the ONE provisioning lib" % p
    # never a copy: the install body lives only in the lib
    assert "apt-get install -y -qq" not in _noncomment(_read(PROVISION)), "the install body moved to the lib"


def test_expected_enable_state_follows_the_rig_mode():
    cases = [
        ("cam1", "test", "disabled"),
        ("CAM1", "test", "disabled"),
        ("cam2", "test", "disabled"),
        ("cam3", "test", "enabled"),
        ("cam1", "event", "enabled"),
        ("cam2", "event", "enabled"),
        ("cam1", "unknown", "unknown"),
        ("cam3", "unknown", "enabled"),
    ]
    for dev, mode, want in cases:
        r = _src(PROV_LIB, 'bkshading_relay_expected_enable_state "$D" "$M" cam1 cam2',
                 env={"D": dev, "M": mode})
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == want, (dev, mode, r.stdout)
    # an unresolvable source box: the roster itself is unknown -> every box unknown, except EVENT
    for dev, mode, want in (("cam3", "test", "unknown"), ("cam2", "test", "unknown"),
                            ("cam3", "unknown", "unknown"), ("cam3", "event", "enabled")):
        r = _src(PROV_LIB, 'bkshading_relay_expected_enable_state "$D" "$M" "" cam2',
                 env={"D": dev, "M": mode})
        assert r.stdout.strip() == want, ("empty source", dev, mode, r.stdout)
    assert _src(PROV_LIB, "bkshading_relay_roster_painter_box").stdout.strip() == "cam2"


def _fake_systemctl(tmp, calls):
    p = os.path.join(tmp, "systemctl")
    _write_exec(p, '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "' + calls + '"\n'
                   'if [ "$1" = "is-enabled" ]; then cat "' + tmp + '/state" 2>/dev/null; fi\n'
                   'if [ "$1" = enable ]; then echo enabled > "' + tmp + '/state"; fi\n'
                   'if [ "$1" = disable ]; then echo disabled > "' + tmp + '/state"; fi\n')
    return p


def _prov_env(tmp):
    calls = os.path.join(tmp, "sc.log")
    return {
        "BKSHADING_RELAY_UNIT_DEST": os.path.join(tmp, "sysd", "bkshading-relay.service"),
        "BKSHADING_RELAY_ENV_FILE": os.path.join(tmp, "etc", "relay.env"),
        "BKSHADING_RELAY_BIN": os.path.join(tmp, "bin", "bkshading-relay"),
        "BKSHADING_RELAY_DROPIN_DIR": os.path.join(tmp, "sysd", "vcapture.service.d"),
        "BKSHADING_RELAY_GPHOTO2": "true",
        "BKSHADING_RELAY_SYSTEMCTL": _fake_systemctl(tmp, calls),
    }, calls


def test_install_disabled_writes_everything_and_never_enables_or_starts():
    with tempfile.TemporaryDirectory() as tmp:
        env, calls = _prov_env(tmp)
        src_bin = os.path.join(tmp, "dl-relay")
        with open(src_bin, "w") as f:
            f.write("RELAY")
        r = _src(PROV_LIB, 'bkshading_relay_provision_install disabled "$SRC" cam3', env=dict(env, SRC=src_bin))
        assert r.returncode == 0, r.stdout + r.stderr
        assert os.path.isfile(env["BKSHADING_RELAY_UNIT_DEST"])
        assert os.path.isfile(env["BKSHADING_RELAY_ENV_FILE"])
        assert os.access(env["BKSHADING_RELAY_BIN"], os.X_OK), "the relay binary must be installed executable"
        log = _read(calls)
        assert "daemon-reload" in log and "disable" in log, log
        assert not re.search(r"^enable\b", log, re.M), "a TEST-roster box must not be enabled:\n" + log
        assert "start" not in log, "provisioning never starts the relay:\n" + log


def test_install_enabled_enables_and_reads_back():
    with tempfile.TemporaryDirectory() as tmp:
        env, calls = _prov_env(tmp)
        r = _src(PROV_LIB, "bkshading_relay_provision_install enabled '' cam3", env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        log = _read(calls)
        assert re.search(r"^enable bkshading-relay.service$", log, re.M), log
        assert "start" not in log, log


def _unit_sha():
    with open(UNIT, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def test_provision_verdict_grades_every_facet():
    good = ("BIN_X=yes\nUNIT_SHA=%s\nENV_FPS=60\nENV_REGISTER_URL=%s\nENV_RELAY_ID=cam3\nGPHOTO2=yes\n"
            "ENABLED=disabled\n" % (_unit_sha(), REGISTER_URL_1431))
    ok = _src(PROV_LIB, 'bkshading_relay_provision_verdict "$B" disabled cam3', env={"B": good})
    assert ok.stdout.strip() == "ok", ok.stdout
    wrong_mode = _src(PROV_LIB, 'bkshading_relay_provision_verdict "$B" enabled cam3', env={"B": good})
    assert wrong_mode.stdout.startswith("FAIL"), wrong_mode.stdout
    unknown = _src(PROV_LIB, 'bkshading_relay_provision_verdict "$B" unknown cam3', env={"B": good})
    assert unknown.stdout.startswith("FAIL") and "mode" in unknown.stdout, unknown.stdout
    bad = "BIN_X=no\nUNIT_SHA=deadbeef\nENV_FPS=\nGPHOTO2=no\nENABLED=\n"
    out = _src(PROV_LIB, 'bkshading_relay_provision_verdict "$B" enabled cam3', env={"B": bad}).stdout
    for word in ("binary", "unit", "env", "gphoto2", "enabled"):
        assert word in out.lower(), (word, out)
    assert _src(PROV_LIB, 'bkshading_relay_provision_verdict "" enabled').stdout.startswith("FAIL")


def test_gather_snippet_emits_every_verdict_key():
    s = _src(PROV_LIB, "bkshading_relay_provision_gather_remote_snippet").stdout
    for key in ("BIN_X=", "UNIT_SHA=", "ENV_FPS=", "ENV_REGISTER_URL=", "ENV_RELAY_ID=", "GPHOTO2=",
                "ENABLED="):
        assert key in s, (key, s)
    assert "systemctl start" not in s and "systemctl restart" not in s


# =============================================================================================
# setup-device.sh + verify-device.sh wiring
# =============================================================================================
def test_setup_device_provisions_the_relay_enable_only_before_the_ro_flip():
    s = _read(SETUP)
    body = _noncomment(s)
    i_relay = body.find("bkshading_relay_provision_install")
    i_step18 = s.find("# STEP 18: Configure read-only")
    assert i_relay >= 0, "setup-device.sh must call bkshading_relay_provision_install"
    assert s.find("bkshading_relay_provision_install", s.find("STEP 17c")) < i_step18, \
        "the relay step must sit in the rw window, before STEP 18"
    assert "bkshading_relay_expected_enable_state" in body, "the enable-state must follow the rig mode"
    assert "--rig-mode" in s and "--relay-binary" in s
    assert "bkshading_relay_provision_fetch_binary" in body, "the relay binary is the pinned shading release"
    assert not re.search(r"systemctl (start|restart) bkshading-relay", body), "enable-only"
    assert "RELAY_PROBLEM" in body and re.search(r"MISSING=.*RELAY_PROBLEM", body), \
        "a relay failure is RECORDED and STEP 19 refuses Setup Complete"


def test_setup_device_default_rig_mode_is_test():
    s = _read(SETUP)
    assert re.search(r'RIG_MODE_ARG="\$\{CAMERA_BOX_RIG_MODE:-test\}"', s), \
        "the default rig mode must be test (development steady state, the passive issue-1311 direction)"


def test_verify_device_has_the_ao_relay_check_before_q():
    s = _read(VERIFY)
    header = s[: s.find("set -euo pipefail")]
    assert "(ao)" in header, "document (ao) in the header Checks list"
    usage = s[s.find("usage()"):]
    assert "(ao)" in usage[: usage.find("\nEOF")], "document (ao) in usage()"
    i_ao = s.find("\n# (ao) ")
    i_q = s.find("\n# (q) .bak cruft drift")
    assert 0 <= i_ao < i_q, "(ao) must sit before (q), which stays last"
    block = s[i_ao:i_q]
    assert "bkshading_relay_provision_verdict" in block
    assert "bkshading_relay_expected_enable_state" in block
    assert "rig_mode_from_painter_snapshot" in block, "auto mode reads cam2's painter state"
    assert 'warn "' not in block, "(ao) is a hard gate"


# =============================================================================================
# Review round 1 (issue 808): unreadable/activating state, every restore path, a signal mid-deploy,
# the holder probe without lsof, and the relay binary fetch.
# =============================================================================================
def test_unreadable_relay_state_refuses_before_touching_the_box():
    with tempfile.TemporaryDirectory() as tmp:
        b, sha = _bin(tmp)
        env, log = _deploy_env(tmp, sha, was_active="")
        r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
        assert r.returncode != 0, "an unreadable relay state must refuse:\n" + r.stdout + r.stderr
        assert re.search(r"could not read .*state.*nothing was changed", r.stdout), r.stdout
        calls = _read(log)
        assert "remount,rw" not in calls and "systemctl stop" not in calls, calls


def test_activating_relay_is_stopped_and_started_again():
    with tempfile.TemporaryDirectory() as tmp:
        b, sha = _bin(tmp)
        env, log = _deploy_env(tmp, sha, was_active="activating")
        r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
        assert r.returncode == 0, r.stdout + r.stderr
        calls = _read(log)
        assert -1 < calls.find("systemctl stop bkshading-relay") < calls.find("mv -f ") < calls.find("systemctl start bkshading-relay"), calls


def _tool(tmp, name, text):
    """Another NAME on the box; what was there is $REAL."""
    place = os.path.join(tmp, "bin", name)
    os.rename(place, place + ".real")
    _write_fake(place, '#!/bin/bash\nREAL="%s.real"\n%s\n' % (place, text))


# what fails on the box, the relay it leaves, whether it runs again, what is said
@pytest.mark.parametrize("fails, text, old, runs, said", [
    ("scp", "", True, True, "sha256 mismatch.*nothing was changed"),
    ("mount", 'case "$*" in *remount,rw*) exit 32 ;; esac; exec "$REAL" "$@"', True, True, "rw remount was refused; nothing was changed"),
    ("cp", 'echo half > "${*: -1}"; exit 1', True, True, "the former one is still there"),
    ("mv", '"$REAL" "$@"; echo other > "${*: -1}"', False, False, "sha256 mismatch.*left STOPPED"),
    ("systemctl", '[ "$1" != stop ] || exit 1; exec "$REAL" "$@"', True, True, "could not stop .*nothing was changed"),
])
def test_what_fails_on_the_box_leaves_it_read_only_and_never_starts_other_bytes(tmp_path, fails, text, old, runs, said):
    b, sha = _bin(tmp_path)
    env, log = _deploy_env(str(tmp_path), "0" * 64 if fails == "scp" else sha)
    if text:
        _tool(str(tmp_path), fails, text)
    r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
    assert r.returncode == 1 and re.search(said, r.stdout), r.stdout + r.stderr
    assert "OK: relay deployed" not in r.stdout and "to 10.77.9.66 FAILED" in r.stderr
    assert (_relay(tmp_path).read_text() == "OLD RELAY") is old and not list(_relay(tmp_path).parent.glob("*.deploy.*"))
    assert _read(os.path.join(tmp_path, "state", "root")) == "ro\n"
    assert os.path.exists(os.path.join(tmp_path, "state", "active-bkshading-relay.service")) is runs
    assert not re.search("systemctl start .*root=rw", _read(log)), _read(log)


@pytest.mark.parametrize("rc", [5, 255])
def test_an_ssh_that_failed_is_reported_as_ssh(tmp_path, rc):
    b, sha = _bin(tmp_path)
    env, _log = _deploy_env(str(tmp_path), sha)
    ssh = _read(env["BKSHADING_DEPLOY_SSH"])
    _write_fake(env["BKSHADING_DEPLOY_SSH"], ssh.replace('case "$cmd" in\n', 'case "$cmd" in\n  *_bkr_main*) exit %d ;;\n' % rc))
    r = _run_deploy(["--host", "10.77.9.66", "--binary", b], env)
    assert r.returncode == 1 and "ssh to 10.77.9.66 FAILED during the swap (rc %d)" % rc in r.stderr, r.stderr


@pytest.mark.parametrize("sig", ["SIGHUP", "SIGINT", "SIGTERM"])
def test_the_box_finishes_by_itself_when_the_deploy_dies_in_the_window(tmp_path, sig):
    """Ctrl-C, a closed terminal, a lost ssh: dev1's side is gone with its pipes, the program on the box goes on."""
    b, sha = _bin(tmp_path)
    env, log = _deploy_env(str(tmp_path), sha)
    _tool(str(tmp_path), "mv", 'sleep 1; exec "$REAL" "$@"')
    args = ["--host", "10.77.9.66", "--binary", b]
    p = subprocess.Popen(["bash", DEPLOY, *args], env={**os.environ, **env, **pin_for_args(args)}, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _wait_for(log, "remount,rw")
    os.killpg(p.pid, getattr(signal, sig))
    assert p.wait(timeout=30) != 0 or sig == "SIGINT"
    _wait_for(log, "systemctl start bkshading-relay")
    assert _relay(tmp_path).read_bytes() == b"RELAYBINARYCONTENT"
    assert _read(os.path.join(tmp_path, "state", "root")) == "ro\n"


def test_a_program_cut_off_in_transfer_runs_nothing(tmp_path):
    _env, log = _deploy_env(str(tmp_path), "")
    whole = _src(os.path.join(REPO, "scripts", "lib", "bkshading-deploy-runtime.sh"), "bkshading_relay_live_program /x abc rest").stdout
    at = whole.index("_bkr_main() {")
    for cut in (at, at + 200, whole.index("remount,rw /"), whole.index("could not start"), len(whole) - len("_bkr_main </dev/null\n")):
        subprocess.run(["/bin/bash", "-c", whole[:cut]], env={"PATH": str(tmp_path / "bin"), "FAKE_STATE": str(tmp_path / "state")},
                       capture_output=True, check=False)
    assert _read(log) == ""


def test_holder_probe_names_the_holder_without_lsof():
    lib = os.path.join(REPO, "scripts", "lib", "ro-window.sh")
    probe = _src(lib, "ro_window_holder_probe_cmd").stdout
    assert "lsof +L1" in probe and "/proc/" in probe and "(deleted)" in probe
    with tempfile.TemporaryDirectory() as tmp:
        for tool in ("readlink", "cat", "sort", "head", "tr", "grep", "awk"):
            os.symlink(subprocess.run(["bash", "-c", "command -v " + tool], capture_output=True,
                                      text=True, check=True).stdout.strip(), os.path.join(tmp, tool))
        r = subprocess.run(["/bin/bash", "-c", probe], capture_output=True, text=True,
                           env={"PATH": tmp})
        assert r.returncode == 0, r.stderr
        assert r.stdout.startswith("COMMAND PID"), "the /proc fallback emits lsof columns:\n" + r.stdout
        # whatever it finds parses with the pure holder summary (no crash, one line)
        s = _src(lib, 'ro_window_deleted_holders "$T"', env={"T": r.stdout})
        assert s.returncode == 0 and "\n" not in s.stdout.strip()


# =============================================================================================
# Review round 2 (issue 808): a dead terminal, a signal inside the restore, the exe-held holder,
# an unreadable artifact list, and the standalone install CLI following the rig mode.
# =============================================================================================
def _wait_for(log, needle, tries=200):
    import time
    for _ in range(tries):
        if os.path.exists(log) and needle in _read(log):
            return
        time.sleep(0.05)
    raise AssertionError("never saw %r in %s" % (needle, log))


def test_holder_probe_names_an_exe_held_binary_from_a_fake_proc_tree():
    lib = os.path.join(REPO, "scripts", "lib", "ro-window.sh")
    with tempfile.TemporaryDirectory() as tmp:
        proc = os.path.join(tmp, "proc")
        pid = os.path.join(proc, "4242")
        os.makedirs(os.path.join(pid, "fd"))
        with open(os.path.join(pid, "comm"), "w") as f:
            f.write("bkshading-relay\n")
        # noise that always reads (deleted) but never holds / -- must not crowd the holder out
        other = os.path.join(proc, "77")
        os.makedirs(os.path.join(other, "fd"))
        with open(os.path.join(other, "comm"), "w") as f:
            f.write("npm exec x\n")
        os.symlink("/memfd:doublemapper (deleted)", os.path.join(other, "fd", "9"))
        os.symlink("/opt/old tool (deleted)", os.path.join(other, "exe"))
        os.symlink("/usr/local/bin/bkshading-relay (deleted)", os.path.join(pid, "exe"))
        with open(os.path.join(pid, "maps"), "w") as f:
            f.write("7f00-7f01 r-xp 00000000 08:02 1234 /usr/lib/libold.so (deleted)\n"
                    "7f02-7f03 r--p 00000000 08:02 99 /usr/lib/libfine.so\n")
        os.symlink("/var/log/x (deleted)", os.path.join(pid, "fd", "3"))
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        for tool in ("readlink", "cat", "sort", "head", "awk", "tr", "grep"):
            os.symlink(subprocess.run(["bash", "-c", "command -v " + tool], capture_output=True,
                                      text=True, check=True).stdout.strip(), os.path.join(bindir, tool))
        probe = _src(lib, 'ro_window_holder_probe_cmd "$R"', env={"R": proc}).stdout
        r = subprocess.run(["/bin/bash", "-c", probe], capture_output=True, text=True, env={"PATH": bindir})
        assert r.returncode == 0, r.stderr
        s = _src(lib, 'ro_window_deleted_holders "$T"', env={"T": r.stdout}).stdout.strip()
        assert "bkshading-relay[4242] /usr/local/bin/bkshading-relay" in s, (s, r.stdout)
        assert "/usr/lib/libold.so" in s and "/var/log/x" in s, s
        assert "libfine" not in s and "memfd" not in s, s
        assert "npm_exec_x[77] /opt/old tool" in s, "a spaced process name must keep the columns: %s" % s


def test_an_unreadable_artifact_list_stops_the_resolver():
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "gh.log")
        gh = _fake_gh(tmp, RUNS, {300: [ARTIFACT], 200: [ARTIFACT], 100: [ARTIFACT]}, log)
        body = _read(gh).replace('if [ "$1" = "api" ]; then\n',
                                 'if [ "$1" = "api" ]; then\n  case "$2" in *runs/300/*) echo "HTTP 502: Bad Gateway" >&2; exit 1 ;; esac\n', 1)
        _write_exec(gh, body)
        r = _src(RESOLVE_LIB, "ci_run_latest_success zbynekdrlik/mediabox main ci.yml %s" % ARTIFACT,
                 env={"CI_RUN_RESOLVE_GH": gh})
        assert r.returncode != 0 and r.stdout.strip() == "", \
            "one failed artifact lookup must never fall back to an older run: %r" % r.stdout
        assert "UNREADABLE" in r.stderr and "HTTP 502: Bad Gateway" in r.stderr, r.stderr


def _provision_cli(tmp, args, device):
    env, calls = _prov_env(tmp)
    env["BKSHADING_RELAY_DEVICE_NAME"] = device
    e = dict(os.environ)
    e.pop("CAMERA_BOX_RIG_MODE", None)
    e.update(env)
    r = subprocess.run(["bash", PROVISION] + args, capture_output=True, text=True, env=e)
    return r, calls


def test_install_cli_follows_the_rig_mode():
    src = _source_box()
    with tempfile.TemporaryDirectory() as tmp:
        # a roster box with no mode given: refuse -- guessing would re-arm or kill its relay
        r, calls = _provision_cli(tmp, ["--install"], src)
        assert r.returncode == 2 and "--rig-mode" in r.stderr, r.stdout + r.stderr
        assert not os.path.exists(calls), "nothing may be installed without a mode"
    with tempfile.TemporaryDirectory() as tmp:
        r, calls = _provision_cli(tmp, ["--install", "--rig-mode", "test"], src)
        assert r.returncode == 0, r.stdout + r.stderr
        log = _read(calls)
        assert re.search(r"^disable bkshading-relay.service$", log, re.M), "TEST source box: disabled\n" + log
        assert not re.search(r"^enable ", log, re.M), log
    with tempfile.TemporaryDirectory() as tmp:
        r, calls = _provision_cli(tmp, ["--install", "--rig-mode", "event"], src)
        assert r.returncode == 0 and re.search(r"^enable bkshading-relay.service$", _read(calls), re.M), r.stderr
    with tempfile.TemporaryDirectory() as tmp:
        r, calls = _provision_cli(tmp, ["--install"], _non_roster_box())
        assert r.returncode == 0 and re.search(r"^enable bkshading-relay.service$", _read(calls), re.M), r.stderr
    with tempfile.TemporaryDirectory() as tmp:
        r, _calls = _provision_cli(tmp, ["--install", "--rig-mode", "live"], src)
        assert r.returncode == 2, r.returncode


def test_check_cli_fails_an_enabled_source_box_in_test_mode():
    src = _source_box()
    with tempfile.TemporaryDirectory() as tmp:
        r, _calls = _provision_cli(tmp, ["--install", "--rig-mode", "event"], src)
        assert r.returncode == 0, r.stderr
        os.makedirs(os.path.join(tmp, "bin"), exist_ok=True)
        with open(os.path.join(tmp, "bin", "bkshading-relay"), "w") as f:
            f.write("R")
        os.chmod(os.path.join(tmp, "bin", "bkshading-relay"), 0o755)
        ok, _ = _provision_cli(tmp, ["--check", "--rig-mode", "event"], src)
        assert ok.returncode == 0, ok.stdout + ok.stderr
        bad, _ = _provision_cli(tmp, ["--check", "--rig-mode", "test"], src)
        assert bad.returncode != 0 and "wants it disabled" in bad.stderr, bad.stderr


def _run_ao(block_out, env_extra):
    """Execute the REAL (ao) block sliced from verify-device.sh with ssh stubbed to print BLOCK_OUT."""
    s = _read(VERIFY)
    block = s[s.find("\n# (ao) "):s.find("\n# (an) ")]
    prelude = (
        'ok() { echo "OK $1"; }\nfail() { echo "FAIL $1"; }\n'
        'ssh_box() { printf "%s\\n" "$AO_BLOCK"; }\n'
        'ssh_ip() { printf "%s\\n" "$AO_PAINTER"; }\n'
    )
    src = 'set -euo pipefail\n. "%s"\n. "%s"\n. "%s"\n%s%s' % (
        os.path.join(REPO, "scripts", "camera-set.sh"), PROV_LIB,
        os.path.join(REPO, "scripts", "lib", "rig-mode-state.sh"), prelude, block)
    e = dict(os.environ, AO_PAINTER="")
    e.pop("CAMERA_BOX_RIG_MODE", None)
    e.update(env_extra)
    e["AO_BLOCK"] = block_out.replace("@RELAY_ID@", e.get("CAMERA_NAME", "").lower())
    return subprocess.run(["bash", "-c", src], capture_output=True, text=True, env=e)


REGISTER_URL_1431 = "http://strih.lan:8770/api/relays/register"


def _good_block(enabled, relay_id=None):
    """A healthy (ao) gather; the relay id follows the box under test (issue 1431), set by _run_ao."""
    pin = re.search(r"^SHADING_RELEASE_TAG=v(.+)$", _read(os.path.join(REPO, "scripts", "shading-release.pin")), re.M)
    return ("BIN_X=yes\nBIN_VER=%s\nUNIT_SHA=%s\nENV_FPS=60\nENV_REGISTER_URL=%s\nENV_RELAY_ID=%s\nGPHOTO2=yes\n"
            "ENABLED=%s\n" % (pin.group(1), _unit_sha(), REGISTER_URL_1431, relay_id or "@RELAY_ID@", enabled))


def test_ao_block_passes_a_non_roster_box_enabled_in_any_mode():
    r = _run_ao(_good_block("enabled"), {"CAMERA_NAME": _non_roster_box(), "CAMERA_BOX_RIG_MODE": "test"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OK ") and "FAIL" not in r.stdout, r.stdout + r.stderr


def _source_box():
    r = subprocess.run(["bash", "-c", '. "%s"\ncamera_source_box' % os.path.join(REPO, "scripts", "camera-set.sh")],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _non_roster_box():
    # any resolvable cambox that is neither the source box nor cam2
    src = _source_box()
    # issue 1452: boxes on the fleet-default pin first (cam3/cam5 take the REST pin, _good_block reads the default)
    for cam in ("cam4", "cam6", "cam7", "cam1", "cam3", "cam5"):
        if cam not in (src, "cam2"):
            return cam
    raise AssertionError("no non-roster cambox")


def test_ao_block_fails_the_source_box_enabled_in_test_mode():
    src = _source_box()
    assert src and src != "cam2", src
    r = _run_ao(_good_block("enabled"), {"CAMERA_NAME": src, "CAMERA_BOX_RIG_MODE": "test"})
    assert r.returncode == 0, r.stderr
    assert "FAIL bkshading relay:" in r.stdout and "disabled" in r.stdout, r.stdout


def test_ao_block_fails_the_painter_box_enabled_in_test_mode():
    r = _run_ao(_good_block("enabled"), {"CAMERA_NAME": "cam2", "CAMERA_BOX_RIG_MODE": "test"})
    assert "FAIL bkshading relay:" in r.stdout and "disabled" in r.stdout, r.stdout


def test_ao_block_reads_event_mode_off_the_cam2_painter():
    snap = "RIG_MODE_PROBE_OK\nPID_PRESENT|0\nPID_ALIVE|0\nSVC_ENABLED|0\nSVC_ACTIVE|0\n"
    ok = _run_ao(_good_block("enabled"), {"CAMERA_NAME": "cam2", "AO_PAINTER": snap})
    assert ok.stdout.startswith("OK ") and "'event'" in ok.stdout, ok.stdout + ok.stderr
    bad = _run_ao(_good_block("disabled"), {"CAMERA_NAME": "cam2", "AO_PAINTER": snap})
    assert "FAIL bkshading relay:" in bad.stdout and "enabled" in bad.stdout, bad.stdout


def test_ao_block_fails_a_roster_box_when_the_mode_is_unreadable():
    # no RIG_MODE and the cam2 painter probe answers nothing -> UNKNOWN -> FAIL for cam2
    r = _run_ao(_good_block("disabled"), {"CAMERA_NAME": "cam2"})
    assert r.returncode == 0, r.stderr
    assert "FAIL bkshading relay:" in r.stdout and "rig mode unreadable" in r.stdout, r.stdout


def test_ao_block_reads_test_mode_off_the_cam2_painter():
    snap = "RIG_MODE_PROBE_OK\nPID_PRESENT|0\nPID_ALIVE|0\nSVC_ENABLED|1\nSVC_ACTIVE|1\n"
    r = _run_ao(_good_block("disabled"), {"CAMERA_NAME": "cam2", "AO_PAINTER": snap})
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OK ") and "'test'" in r.stdout, r.stdout + r.stderr


if __name__ == "__main__":
    import sys

    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("ok   %s" % fn.__name__)
        except Exception as e:  # noqa: BLE001 - surfaced, never swallowed
            failed += 1
            print("FAIL %s: %s" % (fn.__name__, e))
    print("\n%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)


# =============================================================================================
# issue 1487: the relay a box provisions is the pinned shading release
# =============================================================================================
def test_binary_plan_is_pure():
    for arg, want in (("/tmp/x-not-there", "none"), ("https://h/relay", "url:https://h/relay"), ("", "release")):
        r = _src(PROV_LIB, 'bkshading_relay_provision_binary_plan "$A"', env={"A": arg})
        assert r.returncode == 0 and r.stdout.strip() == want, (arg, r.stdout, r.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "relay")
        open(p, "w").close()
        r = _src(PROV_LIB, 'bkshading_relay_provision_binary_plan "$A"', env={"A": p})
        assert r.stdout.strip() == "local:" + p


def _fetch(plan, tmp, extra_env=None):
    e = dict(extra_env or {})
    return _src(PROV_LIB, 'bkshading_relay_provision_fetch_binary "$P" "$D"',
                env=dict(e, P=plan, D=os.path.join(tmp, "dl")))


def _relay_src(tmp):
    p = os.path.join(tmp, "relay-src")
    with open(p, "w") as f:
        f.write("#!/bin/sh\necho 'bkshading-relay 9.9.9-test'\n")
    os.chmod(p, 0o755)
    return p


def test_fetch_binary_takes_the_release_and_passes_only_the_pinned_bytes():
    with tempfile.TemporaryDirectory() as tmp:
        src = _relay_src(tmp)
        env = fake_release_env(tmp, {"bkshading-relay-linux-amd64": src})
        r = _fetch("release", tmp, env)
        assert r.returncode == 0 and r.stdout.strip().endswith("/bkshading-relay-linux-amd64"), r.stdout + r.stderr
        r = _fetch("local:" + src, tmp, env)
        assert r.returncode == 0 and r.stdout.strip() == src, r.stdout + r.stderr
        other = os.path.join(tmp, "other")
        with open(other, "w") as f:
            f.write("another build")
        r = _fetch("local:" + other, tmp, env)
        assert r.returncode != 0 and "only the pinned release deploys" in r.stdout, r.stdout
        curl = os.path.join(tmp, "fake-curl")
        _write_exec(curl, '#!/usr/bin/env bash\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && cp %s "$2"; shift; done\n' % src)
        r = _fetch("url:https://h/relay", tmp, dict(env, BKSHADING_RELAY_CURL=curl))
        assert r.returncode == 0 and r.stdout.strip().endswith("/dl/bkshading-relay"), r.stdout + r.stderr
        _write_exec(curl, "#!/usr/bin/env bash\nexit 22\n")
        r = _fetch("url:https://h/relay", tmp, dict(env, BKSHADING_RELAY_CURL=curl))
        assert r.returncode != 0 and "failed" in r.stdout, r.stdout
        r = _fetch("none", tmp, env)
        assert r.returncode != 0 and "--relay-binary" in r.stdout, r.stdout


def test_fetch_binary_names_a_box_that_cannot_reach_the_release():
    with tempfile.TemporaryDirectory() as tmp:
        env = fake_release_env(tmp, {"bkshading-relay-linux-amd64": _relay_src(tmp)})
        env["SHADING_RELEASE_URL"] = "file:///nonexistent"
        r = _fetch("release", tmp, env)
        assert r.returncode != 0 and "--relay-binary" in r.stdout and "\n" not in r.stdout.strip(), r.stdout


def test_the_ao_verdict_grades_the_relay_against_the_pin():
    block = ("BIN_X=yes\nBIN_VER=%s\nUNIT_SHA=%s\nENV_FPS=60\nENV_REGISTER_URL=http://strih.lan:8770/api/relays/register\n"
             "ENV_RELAY_ID=cam3\nGPHOTO2=yes\nENABLED=enabled\n")
    for ver, want in (("0.1.0", "ok"), ("1.8.6", "FAIL: relay binary reads version '1.8.6'"),
                      ("", "FAIL: relay binary reads version 'unreadable'")):
        r = _src(PROV_LIB, 'bkshading_relay_provision_verdict "$B" enabled cam3 0.1.0',
                 env={"B": block % (ver, _unit_sha())})
        assert r.returncode == 0 and r.stdout.startswith(want), r.stdout + r.stderr
