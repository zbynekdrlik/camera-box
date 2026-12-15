"""issue 1553 (E2E 48292428220, 9.12.2026): a fleet deploy restarts camera-box on every cambox, and the strih
camera inputs repeat frames meanwhile (strih-snv 10:02:34-10:03:09: about 50 underruns per JPEG XS camera
input). That is deliberate camera handling, exactly like the E2E's own burn-unit restarts (issue 1534's
run touch), but scripts/deploy-fleet.sh recorded no touch range, so the next release E2E's whole-session
video gate counted the deploy as a production loss and failed the run.

scripts/lib/deploy-session-touch.sh wraps genlock_session_touch for the deploy: `begin` right before the
first cambox is touched, `end` after the last camera-box/painter restart (and from cleanup() when the
deploy is interrupted), on the home rig's strih box (obs-fleet `strih-snv`). The box read is faked by
GENLOCK_SESSION_CONTINUITY_READ_CMD, which prints what the box's `ident` op would (`<log>\\t<bytes>`).
"""
import pathlib
import subprocess
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STRIH_SNV as STRIH  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib/deploy-session-touch.sh"
DEPLOY = REPO / "scripts/deploy-fleet.sh"
LOG = "2026-12-09 08-12-14.txt"


def _fake_box(tmp_path, size):
    cmd = tmp_path / "read.sh"
    cmd.write_text("#!/usr/bin/env bash\n"
                   f'echo "$1" >> "{tmp_path}/hosts"\n'
                   f"printf '%s\\t%s\\n' '{LOG}' \"$(cat {tmp_path}/size)\"\n")
    cmd.chmod(0o755)
    (tmp_path / "size").write_text(str(size))
    return cmd


def _run(tmp_path, body, **env):
    full = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
            "GENLOCK_SESSION_TOUCH_FILE": str(tmp_path / "touch.tsv"), **env}
    script = f'set -euo pipefail\n. "{LIB}"\n{body}'
    return subprocess.run(["bash", "-c", script], env=full, capture_output=True, text=True, timeout=60)


def test_a_deploy_records_a_closed_touch_range_on_the_home_strih(tmp_path):
    cmd = _fake_box(tmp_path, 1000)
    body = (f'deploy_session_touch begin deploy-7\necho 5000 > "{tmp_path}/size"\n'
            "deploy_session_touch end deploy-7\n")
    r = _run(tmp_path, body, GENLOCK_SESSION_CONTINUITY_READ_CMD=str(cmd))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "touch.tsv").read_text() == f"{LOG}\t1000\t5000\tdeploy-7\n"
    # the home rig's strih box, from the ONE fleet list
    assert set((tmp_path / "hosts").read_text().split()) == {STRIH}


def test_the_recorded_range_reaches_the_gate_as_a_touch(tmp_path):
    cmd = _fake_box(tmp_path, 1000)
    body = (f'deploy_session_touch begin deploy-7\necho 5000 > "{tmp_path}/size"\n'
            f'deploy_session_touch end deploy-7\n_gsc_touch_args "{LOG}" 99\n')
    r = _run(tmp_path, body, GENLOCK_SESSION_CONTINUITY_READ_CMD=str(cmd))
    assert "--touch\n1000-5000\n" in r.stdout, r.stdout


def test_an_unreadable_strih_never_fails_the_deploy(tmp_path):
    cmd = tmp_path / "read.sh"
    cmd.write_text("#!/usr/bin/env bash\nexit 255\n")
    cmd.chmod(0o755)
    r = _run(tmp_path, "deploy_session_touch begin deploy-7\ndeploy_session_touch end deploy-7\necho OK\n",
             GENLOCK_SESSION_CONTINUITY_READ_CMD=str(cmd))
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), (r.stdout, r.stderr)
    assert "WARNING" in r.stderr
    assert not (tmp_path / "touch.tsv").exists() or (tmp_path / "touch.tsv").read_text().strip() == ""


def test_deploy_fleet_opens_the_touch_before_the_first_cambox_and_closes_it_after_the_last_restart():
    s = DEPLOY.read_text()
    assert '. "$HERE/lib/deploy-session-touch.sh"' in s
    begin = s.find("deploy_session_touch begin")
    loop = s.find("for cam in $SET; do")
    probe = s.find("# --- #1138: ALSO deploy the cam2-painter")
    end = s.find("deploy_session_touch end", probe)
    relay = s.find("\nrelay_phase\n")
    assert 0 < begin < loop, "the touch must open before the first cambox is stopped"
    assert probe < end < relay, "the touch closes after the camera-box and painter restarts"
    # only the home rig: its strih runs the whole-session gate; --venue deploys touch another venue
    assert 'if [ -z "$VENUE" ]' in s[s.rfind("\n", 0, begin - 40):begin]


def test_an_interrupted_deploy_closes_its_touch_from_cleanup():
    s = DEPLOY.read_text()
    start = s.find("cleanup() {")
    stop = s.find("\ntrap cleanup EXIT")
    assert "deploy_session_touch_close_open" in s[start:stop]
