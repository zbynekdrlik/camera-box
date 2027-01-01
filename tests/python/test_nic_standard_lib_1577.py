"""Issue 1577: scripts/lib/nic-standard.sh -- fetch by the pinned tag + sha256, install, the per-role
launcher of dstack's setter, gather, verdict.

Every bash run sources the lib under the CALLER's `set -euo pipefail` (setup-strih / verify-strih),
values go in as positional arguments, never inside the script text.
"""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nic_standard_fakes_1577 as F  # noqa: E402

LEG = F.REPO / "scripts" / "lib" / "strih-dante-leg-filter.sh"


def _bash(body, *args, env=None, lib=F.LIB):
    script = f'set -euo pipefail\nfail() {{ echo "FAIL: $*" >&2; return 1; }}\n. "{lib}"\n{body}'
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", script, "harness", *args], capture_output=True, text=True, env=e)


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _install_env(tmp_path, base):
    owner = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip() + ":" + \
        subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "udevadm").write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path}/udevadm.log"\n')
    (stub / "udevadm").chmod(0o755)
    return {
        "NIC_STANDARD_URL": f"file://{base}",
        "NIC_STANDARD_CACHE": str(tmp_path / "cache"),
        "NIC_STANDARD_DIR": str(tmp_path / "inst" / "lib"),
        "NIC_STANDARD_APPLIER": str(tmp_path / "inst" / "sbin" / "nic-standard-apply"),
        "NIC_STANDARD_UDEV_RULE": str(tmp_path / "inst" / "udev" / "70-nic-standard.rules"),
        "NIC_STANDARD_LEGACY_UDEV_RULE": str(tmp_path / "inst" / "udev" / "70-obs-box-eee-off.rules"),
        "NIC_STANDARD_OWNER": owner,
        "PATH": f"{stub}:{os.environ['PATH']}",
    }


def _install(env, role="obs-box"):
    return _bash('nic_standard_install "$1" "$2"', str(F.REPO), role, env=env)


# ---- ensure: the exact tag, the pinned bytes, never another file -------------------------------

def _ensure_env(tmp_path, base):
    return {"NIC_STANDARD_URL": f"file://{base}", "NIC_STANDARD_CACHE": str(tmp_path / "cache")}


def test_ensure_fetches_all_three_files_by_the_pinned_tag_and_proves_them(tmp_path):
    base, tag = F.mirror(tmp_path)
    r = _bash('nic_standard_ensure "$1"', str(F.REPO), env=_ensure_env(tmp_path, base))
    assert r.returncode == 0, r.stderr
    d = Path(r.stdout.strip())
    assert d == tmp_path / "cache" / tag
    assert _sha(d / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(d / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")
    assert _sha(d / "nic-standard-apply.py") == F.pin_value("DSTACK_NIC_STANDARD_APPLY_SHA256")


def test_ensure_refuses_bytes_that_are_not_the_pin_and_leaves_none(tmp_path):
    base, tag = F.mirror(tmp_path)
    (base / tag / "docs" / "nic-standard.json").write_text('{"schema": "tampered"}\n')
    r = _bash('nic_standard_ensure "$1"', str(F.REPO), env=_ensure_env(tmp_path, base))
    assert r.returncode == 1
    assert "the pin says" in r.stderr
    assert not (tmp_path / "cache" / tag / "nic-standard.json").exists()
    assert not list((tmp_path / "cache" / tag).glob("*.part"))


def test_ensure_refuses_a_setter_that_is_not_the_pin(tmp_path):
    base, tag = F.mirror(tmp_path)
    (base / tag / "tools" / "linux" / "nic-standard-apply.py").write_text("print('other setter')\n")
    r = _bash('nic_standard_ensure "$1"', str(F.REPO), env=_ensure_env(tmp_path, base))
    assert r.returncode == 1
    assert "tools/linux/nic-standard-apply.py" in r.stderr and "the pin says" in r.stderr
    assert not (tmp_path / "cache" / tag / "nic-standard-apply.py").exists()


def test_ensure_refuses_a_missing_tag(tmp_path):
    base, tag = F.mirror(tmp_path)
    pin = tmp_path / "pin"
    pin.write_text(F.PIN.read_text().replace(tag, "v0.0.1"))
    env = dict(_ensure_env(tmp_path, base), NIC_STANDARD_PIN_FILE=str(pin))
    r = _bash('nic_standard_ensure "$1"', str(F.REPO), env=env)
    assert r.returncode == 1 and "cannot fetch" in r.stderr and "never another file" in r.stderr


def test_ensure_keeps_a_cached_file_and_never_refetches(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _ensure_env(tmp_path, base)
    assert _bash('nic_standard_ensure "$1"', str(F.REPO), env=env).returncode == 0
    (base / tag / "docs" / "nic-standard.json").unlink()   # the mirror is gone: the cache serves
    assert _bash('nic_standard_ensure "$1"', str(F.REPO), env=env).returncode == 0


def test_the_leg_filter_still_fetches_through_the_shared_helper(tmp_path):
    """The leg filter's fetch moved onto dstack_pinned_fetch: same pin, same messages."""
    pin = dict(ln.split("=", 1) for ln in (F.REPO / "scripts" / "dstack-leg-filter.pin").read_text().split())
    tag = pin["DSTACK_LEG_FILTER_TAG"]
    r = _bash('strih_dante_leg_filter_ensure "$1"', str(F.REPO), lib=LEG,
              env={"STRIH_DANTE_LEG_URL": f"file://{tmp_path}/none", "STRIH_DANTE_LEG_CACHE": str(tmp_path / "c")})
    assert r.returncode == 1
    assert f"dstack-leg-filter: cannot fetch file://{tmp_path}/none/{tag}/tools/linux/dante-leg.nft" in r.stderr


# ---- install + the launcher ---------------------------------------------------------------------

def test_install_writes_dstacks_three_files_the_launcher_and_the_rule_then_is_idempotent(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    legacy = Path(env["NIC_STANDARD_LEGACY_UDEV_RULE"])
    legacy.parent.mkdir(parents=True)
    legacy.write_text("old EEE-only rule\n")
    r = _install(env)
    assert r.returncode == 0, r.stderr + r.stdout
    d = Path(env["NIC_STANDARD_DIR"])
    assert _sha(d / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(d / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")
    # dstack's setter sits in the checker's folder: it loads the checker from its own directory
    assert _sha(d / "nic-standard-apply.py") == F.pin_value("DSTACK_NIC_STANDARD_APPLY_SHA256")
    app = Path(env["NIC_STANDARD_APPLIER"])
    assert os.access(app, os.X_OK)
    text = app.read_text()
    assert 'exec python3 -I "$d/nic-standard-apply.py" --standard "$d/nic-standard.json"' in text
    assert f"d={d}\n" in text
    rule = Path(env["NIC_STANDARD_UDEV_RULE"]).read_text()
    assert rule.rstrip().endswith('RUN+="/usr/local/sbin/nic-standard-apply"'), rule
    assert 'TEST!="wireless"' in rule and 'ACTION=="add"' in rule
    assert not legacy.exists() and "removed the retired EEE-only rule" in r.stdout
    assert (tmp_path / "udevadm.log").read_text() == "control --reload-rules\n"
    again = _install(env)
    assert again.returncode == 0 and "written" not in again.stdout
    assert (tmp_path / "udevadm.log").read_text() == "control --reload-rules\n"   # no second reload


def test_install_refuses_when_the_pin_cannot_be_met(tmp_path):
    base, tag = F.mirror(tmp_path)
    (base / tag / "tools" / "linux" / "nic-standard-check.py").write_text("print('other')\n")
    env = _install_env(tmp_path, base)
    assert _install(env).returncode == 1
    assert not Path(env["NIC_STANDARD_APPLIER"]).exists()


def test_install_refuses_an_unknown_role_before_touching_anything(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    for role in ("", "strih"):
        r = _install(env, role)
        assert r.returncode == 1 and "unknown role" in r.stderr, role
    assert not (tmp_path / "inst").exists()


def _run_launcher(tmp_path, role, kinds, *args):
    """Install ROLE's launcher, then run it on a fake sysfs with a python3 stub that logs its argv."""
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env, role).returncode == 0
    sysfs = F.make_sysfs(tmp_path / "sys", kinds)
    stub = tmp_path / "py"
    stub.mkdir()
    log = tmp_path / "python3.argv"
    (stub / "python3").write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{log}"\nexit 7\n')
    (stub / "python3").chmod(0o755)
    e = dict(os.environ, PATH=f"{stub}:{os.environ['PATH']}", NIC_STANDARD_SYS=str(sysfs.parent.parent))
    r = subprocess.run([env["NIC_STANDARD_APPLIER"], *args], capture_output=True, text=True, env=e)
    return r, log.read_text().splitlines(), Path(env["NIC_STANDARD_DIR"])


def test_the_cambox_launcher_names_every_onboard_port_no_dante(tmp_path):
    """A cambox's onboard ports carry no Dante leg (dstack 7.12.2026): every `enp*` port with a device,
    cabled or not, goes to dstack's setter as --no-dante; the USB camera link and a VLAN do not."""
    kinds = {"enp1s0": "wired", "enp2s0": "wired-down", "enx001122": "wired", "enp1s0.70": "virtual"}
    r, argv, d = _run_launcher(tmp_path, "cambox", kinds, "--dry-run")
    assert r.returncode == 7, r.stderr   # the launcher execs the setter: its exit code is the setter's
    assert argv == ["-I", str(d / "nic-standard-apply.py"), "--standard", str(d / "nic-standard.json"),
                    "--no-dante", "enp1s0", "--no-dante", "enp2s0", "--dry-run"], argv


def test_the_cambox_launcher_with_no_onboard_port_passes_no_list(tmp_path):
    r, argv, d = _run_launcher(tmp_path, "cambox", {"enx001122": "wired"})
    assert r.returncode == 7, r.stderr
    assert "--no-dante" not in argv, argv
    # the lost QNAP backpressure is never silent: one line to the journal (stderr) names it
    assert "no onboard enp* port found: no --no-dante, every pause is set off" in r.stderr, r.stderr


def test_the_cambox_launcher_with_an_onboard_port_says_nothing(tmp_path):
    r, argv, d = _run_launcher(tmp_path, "cambox", {"enp1s0": "wired"})
    assert r.stderr == "", r.stderr


def test_the_obs_box_launcher_passes_no_no_dante(tmp_path):
    """dstack ruled pause off on the OBS boxes (atlantic, ixgbe, r8152): no NIC is --no-dante there. And --all, issue
    1441: udev runs the launcher while the card is still down, where the setter without --all skips it. strih-snv's
    ring then stayed 2048 until the first installation, which reset the running link for 8 s."""
    r, argv, d = _run_launcher(tmp_path, "obs-box", {"enp7s0": "wired", "enp56s0": "wired"})
    assert argv == ["-I", str(d / "nic-standard-apply.py"), "--standard", str(d / "nic-standard.json"), "--all"], argv


def test_hook_cmd_runs_the_launcher_for_the_whole_box_and_never_fails_its_caller():
    r = _bash('nic_standard_hook_cmd')
    assert r.stdout.splitlines() == ["/usr/local/sbin/nic-standard-apply || true"]


# ---- gather + verdict --------------------------------------------------------------------------

def _fake_checker_timeout(tmp_path, rc, out):
    stub = tmp_path / "chk"
    stub.mkdir()
    (stub / "checker.out").write_text(out + "\n")
    (stub / "timeout").write_text(f'#!/bin/bash\ncat "{stub}/checker.out"\nexit {rc}\n')
    (stub / "timeout").chmod(0o755)
    return stub


def _gather(tmp_path, env, rc, out, role="obs-box"):
    stub = _fake_checker_timeout(tmp_path, rc, out)
    e = dict(env, PATH=f"{stub}:{env['PATH']}")
    snippet = _bash('nic_standard_gather_snippet "$1" "$2"', str(F.REPO), role, env=e)
    assert snippet.returncode == 0, snippet.stderr
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + snippet.stdout], capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    return dict(ln.split("=", 1) for ln in r.stdout.splitlines())


def test_gather_reads_ok_on_an_installed_box_whose_checker_passes(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env).returncode == 0
    facts = _gather(tmp_path, env, 0, "PASS  enp7s0  pause:rx")
    assert facts == {"nicstd_files": "1", "nicstd_apply": "1", "nicstd_udev": "1",
                     "nicstd_check_rc": "0", "nicstd_fail": ""}
    v = _bash('nic_standard_verdict "$@"', "1", "1", "1", "0", "")
    assert v.returncode == 0, v.stdout
    assert "standard+checker+setter=1 launcher=1 udev-add-rule=1 checker exit=0" in v.stdout


def test_gather_carries_the_checkers_fail_lines_and_rc(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env).returncode == 0
    out = "FAIL  enp7s0  pause:rx  expected=off|not supported  actual=on\nPASS  enp7s0  eee:status"
    facts = _gather(tmp_path, env, 1, out)
    assert facts["nicstd_check_rc"] == "1"
    # no `|` in the fact: the grader's rows are `item|OK|detail`
    assert facts["nicstd_fail"] == "FAIL enp7s0 pause:rx expected=off/not supported actual=on"
    v = _bash('nic_standard_verdict "$@"', facts["nicstd_files"], facts["nicstd_apply"], facts["nicstd_udev"],
              facts["nicstd_check_rc"], facts["nicstd_fail"])
    assert v.returncode == 1 and "pause:rx" in v.stdout


def test_gather_reads_a_box_without_the_install_as_not_ok(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    facts = _gather(tmp_path, env, 2, "FAIL  cannot read the standard")
    assert facts["nicstd_files"] == "0" and facts["nicstd_apply"] == "0" and facts["nicstd_udev"] == "0"


def test_gather_reads_a_changed_launcher_as_not_ok(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env).returncode == 0
    Path(env["NIC_STANDARD_APPLIER"]).write_text("#!/bin/sh\nexit 0\n")
    assert _gather(tmp_path, env, 0, "")["nicstd_apply"] == "0"


def test_gather_reads_a_changed_dstack_setter_as_not_ok(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env).returncode == 0
    (Path(env["NIC_STANDARD_DIR"]) / "nic-standard-apply.py").write_text("print('edited')\n")
    assert _gather(tmp_path, env, 0, "")["nicstd_files"] == "0"


def test_gather_reads_the_other_roles_launcher_as_not_ok(tmp_path):
    """A cambox carrying the OBS-box launcher would turn its negotiated pause off: not the role's."""
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env, "obs-box").returncode == 0
    assert _gather(tmp_path, env, 0, "", role="cambox")["nicstd_apply"] == "0"


def test_gather_runs_dstacks_checker_with_the_roles_no_dante_list(tmp_path):
    """The checker gets the SAME --no-dante list as the setter (derived on the box from its ports)."""
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _install(env, "cambox").returncode == 0
    sysfs = F.make_sysfs(tmp_path / "sys", {"enp1s0": "wired", "enp2s0": "wired-down", "enx0a": "wired"})
    stub = tmp_path / "chk"
    stub.mkdir()
    log = tmp_path / "checker.argv"
    (stub / "timeout").write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{log}"\nexit 0\n')
    (stub / "timeout").chmod(0o755)
    e = dict(env, PATH=f"{stub}:{env['PATH']}", NIC_STANDARD_SYS=str(sysfs.parent.parent))
    snippet = _bash('nic_standard_gather_snippet "$1" cambox', str(F.REPO), env=e)
    assert snippet.returncode == 0, snippet.stderr
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + snippet.stdout], capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    facts = dict(ln.split("=", 1) for ln in r.stdout.splitlines())
    assert facts["nicstd_apply"] == "1" and facts["nicstd_files"] == "1", facts
    d = Path(env["NIC_STANDARD_DIR"])
    assert log.read_text().splitlines() == [
        "120", "python3", "-I", str(d / "nic-standard-check.py"), "--standard", str(d / "nic-standard.json"),
        "--no-dante", "enp1s0", "--no-dante", "enp2s0"]


def test_gather_snippet_refuses_an_unknown_role():
    r = _bash('nic_standard_gather_snippet "$1" ""', str(F.REPO))
    assert r.returncode == 1 and "unknown role" in r.stderr


def test_verdict_needs_every_fact():
    for args in (["0", "1", "1", "0", ""], ["1", "0", "1", "0", ""], ["1", "1", "0", "0", ""],
                 ["1", "1", "1", "1", "x"], ["1", "1", "1", "", ""]):
        assert _bash('nic_standard_verdict "$@"', *args).returncode == 1, args


def test_expected_shas_read_under_set_e_even_without_a_file(tmp_path):
    """nic_standard_expected runs in verify on dev1 under set -euo pipefail: an unreadable file is an
    empty sha (graded FAIL later), never an abort of the whole verify."""
    r = _bash('dstack_pinned_sha "$1"; echo "rc=$?"; v="$(dstack_pinned_sha "$1")"; echo "v=[$v]"',
              str(tmp_path / "absent"))
    assert r.returncode == 0 and r.stdout.splitlines() == ["rc=0", "v=[]"], r.stderr


def test_expected_names_the_three_pinned_shas():
    r = _bash('nic_standard_expected "$1"', str(F.REPO))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        f"NICSTD_JSON_SHA={F.pin_value('DSTACK_NIC_STANDARD_JSON_SHA256')}",
        f"NICSTD_CHECK_SHA={F.pin_value('DSTACK_NIC_STANDARD_CHECK_SHA256')}",
        f"NICSTD_APPLY_SHA={F.pin_value('DSTACK_NIC_STANDARD_APPLY_SHA256')}",
    ]


# ---- apply_now: the dry run first, then the apply; only an unusable standard fails setup ----------

def _apply_now(tmp_path, dry_rc, dry_out, apply_rc, apply_out):
    """Run the real nic_standard_apply_now against a fake launcher that logs its argv and answers the
    dry run and the apply with the given output + exit code."""
    app = tmp_path / "sbin" / "nic-standard-apply"
    app.parent.mkdir(parents=True)
    log = tmp_path / "setter.log"
    (tmp_path / "dry.out").write_text(dry_out + "\n")
    (tmp_path / "apply.out").write_text(apply_out + "\n")
    app.write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{log}"\n'
        'case " $* " in\n'
        f'  *" --dry-run "*) cat "{tmp_path}/dry.out"; exit {dry_rc} ;;\n'
        f'  *) cat "{tmp_path}/apply.out"; exit {apply_rc} ;;\n'
        "esac\n")
    app.chmod(0o755)
    r = _bash('rc=0; nic_standard_apply_now || rc=$?; echo "rc=$rc"', env={"NIC_STANDARD_APPLIER": str(app)})
    calls = log.read_text().splitlines() if log.exists() else []
    return r, calls


def test_apply_now_runs_the_dry_run_then_the_apply_and_passes_a_clean_box(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "0 change(s) planned, 0 FAIL", 0, "0 change(s) made")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=0"), r.stdout
    # the launcher carries the standard and the --no-dante list: apply_now adds only --dry-run
    assert calls == ["--dry-run", ""], calls
    assert "WARNING" not in r.stdout


def test_apply_now_warns_before_a_change_dstack_says_may_reset_a_link(tmp_path):
    plan = "PLAN  enp7s0  pause  on -> off  (ethtool -A)\nWARN  enp7s0  pause: may renegotiate or reset the link"
    r, calls = _apply_now(tmp_path, 0, plan, 0, "DONE  enp7s0  pause")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert out.index("nic-standard (plan): PLAN  enp7s0") \
        < out.index("WARNING: nic-standard: the plan above changes an UP link") \
        < out.index("nic-standard: DONE  enp7s0"), out
    assert len(calls) == 2 and out.rstrip().endswith("rc=0")


def test_apply_now_does_not_warn_on_a_plan_without_a_warn_line(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "INFO  enp1s0  pause  kept: negotiated", 0, "0 change(s) made")
    assert "WARNING" not in r.stdout and r.stdout.rstrip().endswith("rc=0"), r.stdout


def test_apply_now_fails_setup_on_an_unusable_standard_and_never_applies(tmp_path):
    r, calls = _apply_now(tmp_path, 2, "FAIL  cannot read the standard", 0, "")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=1"), r.stdout
    assert "unusable" in r.stderr
    assert calls == ["--dry-run"], calls


def test_apply_now_fails_setup_when_the_apply_reads_the_standard_unusable(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "plan", 2, "standard gone")
    assert r.stdout.rstrip().endswith("rc=1") and "unusable" in r.stderr, (r.stdout, r.stderr)
    assert len(calls) == 2


def test_apply_now_fails_setup_when_the_launcher_or_python3_cannot_run(tmp_path):
    """rc 126/127 is not "a NIC outside the standard": nothing ran, so setup stops naming it."""
    for dry_rc, apply_rc, ncalls in ((127, 0, 1), (0, 126, 2)):
        d = tmp_path / f"case{dry_rc}-{apply_rc}"
        d.mkdir()
        r, calls = _apply_now(d, dry_rc, "", apply_rc, "")
        assert r.stdout.rstrip().endswith("rc=1"), r.stdout
        assert "cannot run" in r.stderr and "outside dstack's standard" not in r.stdout, (r.stdout, r.stderr)
        assert len(calls) == ncalls, calls


def test_apply_now_warns_but_never_fails_setup_on_a_nic_it_could_not_set(tmp_path):
    r, calls = _apply_now(tmp_path, 1, "FAIL  enp3s0  ring:rx  several values: not set", 1, "FAIL  enp3s0  pause")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=0"), r.stdout
    assert len(calls) == 2
    assert "WARNING: nic-standard: a NIC is still outside dstack's standard (above, rc=1)" in r.stdout


@pytest.mark.parametrize("role", ["cambox", "obs-box"])
def test_the_launcher_gives_its_setter_a_path_when_udev_started_it_without_one(tmp_path, role):
    """issue 1703: udev starts a program with no PATH, dstack's setter then found no `ethtool`, and no box got its
    network standard at boot or after a re-plug (stream-snv 27.12.2026: exit code 1 at every add since 13.12.)."""
    d = tmp_path / "std"
    d.mkdir()
    (d / "nic-standard-apply.py").write_text(
        "import shutil, os\nprint('PATH', os.environ.get('PATH'))\nprint('sh', shutil.which('sh', path=os.environ.get('PATH', '')))\n")
    launcher = tmp_path / "launcher"
    text = subprocess.run(["bash", "-c", f'. "{F.REPO}/scripts/lib/nic-standard.sh"; nic_standard_launcher_text {role}'],
                          capture_output=True, text=True, timeout=30, env={**os.environ, "NIC_STANDARD_DIR": str(d)})
    assert text.returncode == 0, text.stderr
    launcher.write_text(text.stdout)
    r = subprocess.run(["/bin/bash", str(launcher)], capture_output=True, text=True, timeout=30,
                       env={"ACTION": "add", "INTERFACE": "rig0", "NIC_STANDARD_SYS": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    path = next(ln for ln in r.stdout.splitlines() if ln.startswith("PATH "))[5:].split(":")
    assert "/usr/sbin" in path and "/usr/bin" in path, r.stdout
    assert "sh None" not in r.stdout
