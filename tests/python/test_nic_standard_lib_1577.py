"""Issue 1577: scripts/lib/nic-standard.sh -- fetch by the pinned tag + sha256, install, gather, verdict.

Every bash run sources the lib under the CALLER's `set -euo pipefail` (setup-strih / verify-strih),
values go in as positional arguments, never inside the script text.
"""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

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


# ---- ensure: the exact tag, the pinned bytes, never another file -------------------------------

def test_ensure_fetches_both_files_by_the_pinned_tag_and_proves_them(tmp_path):
    base, tag = F.mirror(tmp_path)
    r = _bash('nic_standard_ensure "$1"', str(F.REPO),
              env={"NIC_STANDARD_URL": f"file://{base}", "NIC_STANDARD_CACHE": str(tmp_path / "cache")})
    assert r.returncode == 0, r.stderr
    d = Path(r.stdout.strip())
    assert d == tmp_path / "cache" / tag
    assert _sha(d / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(d / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")


def test_ensure_refuses_bytes_that_are_not_the_pin_and_leaves_none(tmp_path):
    base, tag = F.mirror(tmp_path)
    (base / tag / "docs" / "nic-standard.json").write_text('{"schema": "tampered"}\n')
    r = _bash('nic_standard_ensure "$1"', str(F.REPO),
              env={"NIC_STANDARD_URL": f"file://{base}", "NIC_STANDARD_CACHE": str(tmp_path / "cache")})
    assert r.returncode == 1
    assert "the pin says" in r.stderr
    assert not (tmp_path / "cache" / tag / "nic-standard.json").exists()
    assert not list((tmp_path / "cache" / tag).glob("*.part"))


def test_ensure_refuses_a_missing_tag(tmp_path):
    base, tag = F.mirror(tmp_path)
    pin = tmp_path / "pin"
    pin.write_text(F.PIN.read_text().replace(tag, "v0.0.1"))
    r = _bash('nic_standard_ensure "$1"', str(F.REPO),
              env={"NIC_STANDARD_URL": f"file://{base}", "NIC_STANDARD_CACHE": str(tmp_path / "cache"),
                   "NIC_STANDARD_PIN_FILE": str(pin)})
    assert r.returncode == 1 and "cannot fetch" in r.stderr and "never another file" in r.stderr


def test_ensure_keeps_a_cached_file_and_never_refetches(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = {"NIC_STANDARD_URL": f"file://{base}", "NIC_STANDARD_CACHE": str(tmp_path / "cache")}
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


# ---- install --------------------------------------------------------------------------------

def test_install_writes_the_pinned_files_the_setter_and_the_rule_then_is_idempotent(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    legacy = Path(env["NIC_STANDARD_LEGACY_UDEV_RULE"])
    legacy.parent.mkdir(parents=True)
    legacy.write_text("old EEE-only rule\n")
    r = _bash('nic_standard_install "$1"', str(F.REPO), env=env)
    assert r.returncode == 0, r.stderr + r.stdout
    d = Path(env["NIC_STANDARD_DIR"])
    assert _sha(d / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(d / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")
    app = Path(env["NIC_STANDARD_APPLIER"])
    assert app.read_bytes() == F.APPLIER.read_bytes() and os.access(app, os.X_OK)
    rule = Path(env["NIC_STANDARD_UDEV_RULE"]).read_text()
    assert 'RUN+="/usr/local/sbin/nic-standard-apply $name"' in rule
    assert 'TEST!="wireless"' in rule and 'ACTION=="add"' in rule
    assert not legacy.exists() and "removed the retired EEE-only rule" in r.stdout
    assert (tmp_path / "udevadm.log").read_text() == "control --reload-rules\n"
    again = _bash('nic_standard_install "$1"', str(F.REPO), env=env)
    assert again.returncode == 0 and "written" not in again.stdout
    assert (tmp_path / "udevadm.log").read_text() == "control --reload-rules\n"   # no second reload


def test_install_refuses_when_the_pin_cannot_be_met(tmp_path):
    base, tag = F.mirror(tmp_path)
    (base / tag / "tools" / "linux" / "nic-standard-check.py").write_text("print('other')\n")
    env = _install_env(tmp_path, base)
    r = _bash('nic_standard_install "$1"', str(F.REPO), env=env)
    assert r.returncode == 1
    assert not Path(env["NIC_STANDARD_APPLIER"]).exists()


def test_hook_cmd_never_fails_its_caller():
    r = _bash('nic_standard_hook_cmd; nic_standard_hook_cmd "\\$IFACE"')
    assert r.stdout.splitlines() == [
        "/usr/local/sbin/nic-standard-apply || true",
        "/usr/local/sbin/nic-standard-apply $IFACE || true",
    ]


# ---- gather + verdict --------------------------------------------------------------------------

def _fake_checker_timeout(tmp_path, rc, out):
    stub = tmp_path / "chk"
    stub.mkdir()
    (stub / "checker.out").write_text(out + "\n")
    (stub / "timeout").write_text(f'#!/bin/bash\ncat "{stub}/checker.out"\nexit {rc}\n')
    (stub / "timeout").chmod(0o755)
    return stub


def _gather(tmp_path, env, rc, out):
    stub = _fake_checker_timeout(tmp_path, rc, out)
    e = dict(env, PATH=f"{stub}:{env['PATH']}")
    snippet = _bash('nic_standard_gather_snippet "$1"', str(F.REPO), env=e)
    assert snippet.returncode == 0, snippet.stderr
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + snippet.stdout], capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    return dict(ln.split("=", 1) for ln in r.stdout.splitlines())


def test_gather_reads_ok_on_an_installed_box_whose_checker_passes(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _bash('nic_standard_install "$1"', str(F.REPO), env=env).returncode == 0
    facts = _gather(tmp_path, env, 0, "PASS  enp7s0  pause:rx")
    assert facts == {"nicstd_files": "1", "nicstd_apply": "1", "nicstd_udev": "1",
                     "nicstd_check_rc": "0", "nicstd_fail": ""}
    v = _bash('nic_standard_verdict "$@"', "1", "1", "1", "0", "")
    assert v.returncode == 0, v.stdout


def test_gather_carries_the_checkers_fail_lines_and_rc(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _bash('nic_standard_install "$1"', str(F.REPO), env=env).returncode == 0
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


def test_gather_reads_a_changed_setter_as_not_ok(tmp_path):
    base, tag = F.mirror(tmp_path)
    env = _install_env(tmp_path, base)
    assert _bash('nic_standard_install "$1"', str(F.REPO), env=env).returncode == 0
    Path(env["NIC_STANDARD_APPLIER"]).write_text("#!/bin/sh\nexit 0\n")
    assert _gather(tmp_path, env, 0, "")["nicstd_apply"] == "0"


def test_verdict_needs_every_fact():
    for args in (["0", "1", "1", "0", ""], ["1", "0", "1", "0", ""], ["1", "1", "0", "0", ""],
                 ["1", "1", "1", "1", "x"], ["1", "1", "1", "", ""]):
        assert _bash('nic_standard_verdict "$@"', *args).returncode == 1, args


def test_expected_shas_read_under_set_e_even_without_a_setter(tmp_path):
    """nic_standard_expected runs in verify on dev1 under set -euo pipefail: an unreadable file is an
    empty sha (graded FAIL later), never an abort of the whole verify."""
    r = _bash('dstack_pinned_sha "$1"; echo "rc=$?"; v="$(dstack_pinned_sha "$1")"; echo "v=[$v]"',
              str(tmp_path / "absent"))
    assert r.returncode == 0 and r.stdout.splitlines() == ["rc=0", "v=[]"], r.stderr


# ---- apply_now: the dry run first, then the apply; only an unusable standard fails setup ----------

def _apply_now(tmp_path, dry_rc, dry_out, apply_rc, apply_out):
    """Run the real nic_standard_apply_now against a fake setter that logs its argv and answers the
    dry run and the apply with the given output + exit code."""
    app = tmp_path / "sbin" / "nic-standard-apply"
    app.parent.mkdir(parents=True)
    log = tmp_path / "setter.log"
    app.write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{log}"\n'
        'case " $* " in\n'
        f'  *" --dry-run "*) printf "%s\\n" "{dry_out}"; exit {dry_rc} ;;\n'
        f'  *) printf "%s\\n" "{apply_out}"; exit {apply_rc} ;;\n'
        "esac\n")
    app.chmod(0o755)
    env = {"NIC_STANDARD_APPLIER": str(app), "NIC_STANDARD_DIR": str(tmp_path / "lib")}
    r = _bash('rc=0; nic_standard_apply_now || rc=$?; echo "rc=$rc"', env=env)
    calls = log.read_text().splitlines() if log.exists() else []
    return r, calls


def test_apply_now_runs_the_dry_run_then_the_apply_and_passes_a_clean_box(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "enp3s0: in standard", 0, "enp3s0: in standard")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=0"), r.stdout
    assert len(calls) == 2 and "--dry-run" in calls[0] and "--dry-run" not in calls[1], calls
    std = str(tmp_path / "lib" / "nic-standard.json")
    assert all(f"--standard {std}" in c for c in calls), calls
    assert "WARNING" not in r.stdout


def test_apply_now_warns_before_changing_an_up_link(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "enp7s0: pause rx/tx on -> off (link UP)", 0, "enp7s0: set")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert out.index("nic-standard (plan): enp7s0") < out.index("WARNING: nic-standard: a pause/EEE change on an UP link") \
        < out.index("nic-standard: enp7s0: set"), out
    assert len(calls) == 2 and out.rstrip().endswith("rc=0")


def test_apply_now_fails_setup_on_an_unusable_standard_and_never_applies(tmp_path):
    r, calls = _apply_now(tmp_path, 2, "unknown rule key pause:autoneg", 0, "")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=1"), r.stdout
    assert "unusable" in r.stderr
    assert len(calls) == 1 and "--dry-run" in calls[0], calls


def test_apply_now_fails_setup_when_the_apply_reads_the_standard_unusable(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "plan", 2, "standard gone")
    assert r.stdout.rstrip().endswith("rc=1") and "unusable" in r.stderr, (r.stdout, r.stderr)
    assert len(calls) == 2


def test_apply_now_warns_but_never_fails_setup_on_a_nic_it_could_not_set(tmp_path):
    r, calls = _apply_now(tmp_path, 0, "plan", 1, "enp3s0: ethtool -A refused")
    assert r.returncode == 0, r.stderr
    assert r.stdout.rstrip().endswith("rc=0"), r.stdout
    assert "WARNING: nic-standard: a NIC is still outside dstack's standard (above, rc=1)" in r.stdout
