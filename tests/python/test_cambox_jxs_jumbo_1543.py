"""issue 1543 -- the per-camera jumbo JPEG XS datagram PERMISSION (scripts/lib/cambox-jxs-target.sh).

vstack v0.1.35 (vstack#58) lets a cambox sender TRY 8972-byte datagrams behind a DF probe, with an
automatic fallback to 1472, when camera-box runs with CAMERA_BOX_JXS_DATAGRAM=8972; unset or 1472 =
today's sender, no probe. The permission is declared ONCE (CAMBOX_JXS_JUMBO_SET, empty by default:
owner 8.12.2026, jumbo only where an A/B proved it helps) and rides in the same provisioned drop-in as
the target: setup-device STEP 7 writes it, verify-device (ay) grades it loaded + running, and the live
apply restarts camera-box when only the datagram differs.

The fake box is the issue-1407 read-only-root box (ro_window_fakes_1407.py) with a systemctl wrapper
whose loaded environment is EVERY Environment= assignment of the drop-ins (recomputed at a
daemon-reload) and whose running environ is copied from it at a restart. Nothing touches the host.
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ro_window_fakes_1407 import build, index, log, make_box, root, run_text, starts_on_rw  # noqa: E402

REPO = HERE.parents[1]
LIB = REPO / "scripts" / "lib" / "cambox-jxs-target.sh"
SETUP = REPO / "scripts" / "setup-device.sh"
VERIFY = REPO / "scripts" / "verify-device.sh"
T = "10.77.9.202:7003"
FIX = ("fix: bash scripts/lib/cambox-jxs-target.sh --apply-program <this box> | ssh root@<this box> bash -s "
       "(issue 1387)")


def _bash(body, *args, env=None):
    e = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    e.update(env or {})
    return subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{body}', "harness", *args],
                          env=e, capture_output=True, text=True, timeout=60)


def _content(t, d=""):
    return build(f'. "{LIB}"\nprintf "%s\\n" "$(cambox_jxs_dropin_content "$1" "$2")"', t, d)


# --- the declaration ---------------------------------------------------------------------------------

def test_the_committed_declaration_is_empty_so_every_camera_keeps_1472():
    s = LIB.read_text()
    assert len(re.findall(r'(?m)^CAMBOX_JXS_JUMBO_SET=', s)) == 1, "ONE declaration"
    assert re.search(r'(?m)^CAMBOX_JXS_JUMBO_SET="\$\{CAMBOX_JXS_JUMBO_SET-\}"$', s)
    r = _bash('for n in 1 2 3 4 5 6 7; do printf "%s " "$(cambox_jxs_datagram "cam$n")"; done')
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["1472"] * 7


def test_a_listed_camera_may_try_jumbo_and_only_that_word_matches():
    env = {"CAMBOX_JXS_JUMBO_SET": "cam3 cam10"}
    r = _bash('for c in cam1 cam3 cam10 cam31; do printf "%s=%s " "$c" "$(cambox_jxs_datagram "$c")"; done',
              env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["cam1=1472", "cam3=8972", "cam10=8972", "cam31=1472"]


# en_US.utf8: the locale where a `[0-9]` range would also match other digits (the issue-1302 gotcha), so
# a range slipping back into the lib's patterns fails the Arabic-Indic digit case here.
LOCALE = {"LC_ALL": "en_US.utf8"}


def test_a_set_that_does_not_parse_refuses_never_guesses():
    for bad in ("cam03", "CAM3", "cam3,cam4", "cam", "cam1x", "cam٣", "cam1٣"):
        r = _bash('cambox_jxs_datagram cam1', env={"CAMBOX_JXS_JUMBO_SET": bad, **LOCALE})
        assert r.returncode == 1 and r.stdout == "", (bad, r.stdout)
        assert "is no camN (issue 1543)" in r.stderr, bad


def test_a_camera_argument_that_is_no_camn_refuses():
    for bad in ("", "cam", "cam03", "CAM3", "strih-snv", "cam٣", "cam1٣"):
        r = _bash('cambox_jxs_datagram "$1"', bad, env={"CAMBOX_JXS_JUMBO_SET": "cam1", **LOCALE})
        assert r.returncode == 1 and r.stdout == "", (bad, r.stdout)
        assert "is no camN (issue 1543)" in r.stderr, bad


def test_the_camn_patterns_spell_their_digits_out():
    s = LIB.read_text()
    pats = re.findall(r"=~ (\S+) \]\]", s)
    assert len(pats) >= 2, pats
    for p in pats:
        assert not re.search(r"\[[^]]*\d-\d", p), p


def test_the_cli_prints_the_datagram():
    for env, want in (({}, "1472"), ({"CAMBOX_JXS_JUMBO_SET": "cam5"}, "8972")):
        e = {"PATH": "/usr/bin:/bin", **env}
        r = subprocess.run(["bash", str(LIB), "--datagram", "cam5"], env=e, capture_output=True, text=True,
                           timeout=60)
        assert r.returncode == 0 and r.stdout == want + "\n", (env, r.stdout, r.stderr)


# --- the drop-in ---------------------------------------------------------------------------------------

def test_a_1472_dropin_is_byte_identical_to_the_issue_1387_one():
    old = ("# issue 1387: the JPEG XS link target, derived from the venue fact files "
           "(scripts/lib/cambox-jxs-target.sh).\n[Service]\nEnvironment=CAMERA_BOX_JXS_TARGET=" + T + "\n")
    assert _content(T) == old and _content(T, "1472") == old


def test_a_jumbo_dropin_adds_exactly_the_permission_line():
    c = _content(T, "8972")
    assert c.startswith(_content(T))
    assert c.splitlines()[-1] == "Environment=CAMERA_BOX_JXS_DATAGRAM=8972"
    assert c.count("Environment=") == 2
    assert _bash('cambox_jxs_dropin_content "$1" 9000', T).returncode == 1
    assert _bash('cambox_jxs_dropin_content none 8972').returncode == 1
    sha = _bash('cambox_jxs_sha "$1" 8972; cambox_jxs_sha "$1"; cambox_jxs_sha none 8972', T).stdout.split()
    assert sha[0] != sha[1] and sha[2] == "__ABSENT__"


def test_dropin_install_writes_the_jumbo_line_and_refuses_a_bad_size(tmp_path):
    dropin = tmp_path / "etc" / "jxs.conf"
    env = {"CAMBOX_JXS_DROPIN": str(dropin)}
    r = _bash('cambox_jxs_dropin_install "" "$1" 8972', T, env=env)
    assert r.returncode == 0 and "datagram 8972 (may try jumbo" in r.stdout, r.stdout + r.stderr
    assert dropin.read_text() == _content(T, "8972")
    r = _bash('cambox_jxs_dropin_install "" "$1" 1500', T, env=env)
    assert r.returncode == 1 and "is not a JPEG XS datagram size" in r.stderr
    assert dropin.read_text() == _content(T, "8972"), "a refused size writes nothing"


# --- the fake box --------------------------------------------------------------------------------------

_SYSTEMCTL = r'''
import os, subprocess, sys
st = os.environ["FAKE_STATE"]
args = sys.argv[1:]
base = os.path.join(os.path.dirname(sys.argv[0]), "systemctl-base")


def loaded_from_dropins():
    """Every Environment= assignment across the drop-ins, /etc masking a /run file of the same name; a
    later assignment of a name wins."""
    files = {}
    for d in (os.environ["RUN_DIR"], os.environ["ETC_DIR"]):
        if os.path.isdir(d):
            for n in os.listdir(d):
                if n.endswith(".conf"):
                    files[n] = os.path.join(d, n)
    env = {}
    for n in sorted(files):
        for line in open(files[n]):
            line = line.strip()
            if line.startswith("Environment="):
                k, v = line[len("Environment="):].split("=", 1)
                env[k] = v
    return env


def read(name, default=""):
    p = os.path.join(st, name)
    return open(p).read().strip() if os.path.exists(p) else default


if args[:3] == ["show", "-p", "MainPID"]:
    print(read("mainpid", "0"))
elif args[:3] == ["show", "-p", "Environment"]:
    print(" ".join(["NDI_RUNTIME_DIR_V6=/usr/lib/ndi"] + read("loaded").split()))
elif args[:1] == ["daemon-reload"]:
    open(os.path.join(st, "loaded"), "w").write(" ".join(f"{k}={v}" for k, v in loaded_from_dropins().items()) + "\n")
elif args[:2] == ["restart", "vcapture"]:
    env = b"NDI_RUNTIME_DIR_V6=/usr/lib/ndi\0" + b"".join(f"{kv}\0".encode() for kv in read("loaded").split())
    open(os.path.join(os.environ["PROC_DIR"], read("mainpid", "0"), "environ"), "wb").write(env)
sys.exit(subprocess.run([base] + args).returncode)
'''


def _box(tmp_path, etc=None, run=None, running=None):
    """A fake cambox: the persistent drop-in text `etc` (None = absent), a runtime hand.conf of the
    `run` lines (None = none; another name than jxs.conf, which /etc masks), camera-box running with the `running` environ lines (None = no process)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    box = make_box(tmp_path, root="ro")
    stub, state = box["stub"], box["state"]
    stub.joinpath("mkdir").symlink_to(shutil.which("mkdir", path="/usr/bin:/bin"))
    # issue 1643: a vcapture before v1.9.25 answers its status without a config_source = the drop-in runs
    stub.joinpath("curl").write_text("#!/bin/sh\necho '{\"contract\":2}'\n")
    stub.joinpath("curl").chmod(0o755)
    stub.joinpath("systemctl").rename(stub / "systemctl-base")
    stub.joinpath("systemctl").write_text(f"#!{sys.executable}\n{_SYSTEMCTL}")
    stub.joinpath("systemctl").chmod(0o755)
    fs = state / "fs"
    etc_dir, run_dir, proc = fs / "etc", fs / "run", fs / "proc"
    for d in (etc_dir, run_dir, proc / "4242"):
        d.mkdir(parents=True)
    if etc is not None:
        (etc_dir / "jxs.conf").write_text(etc)
    if run is not None:
        (run_dir / "hand.conf").write_text("[Service]\n" + "".join(f"Environment={kv}\n" for kv in run))
    if running is not None:
        (state / "mainpid").write_text("4242\n")
        (proc / "4242" / "environ").write_bytes(b"".join(f"{kv}\0".encode() for kv in running))
    box["env"] = {"CAMBOX_JXS_DROPIN": str(etc_dir / "jxs.conf"), "CAMBOX_JXS_RUNTIME_DIR": str(run_dir),
                  "CAMBOX_JXS_PROC": str(proc)}
    box["fake"] = {"ETC_DIR": str(etc_dir), "RUN_DIR": str(run_dir), "PROC_DIR": str(proc)}
    subprocess.run([str(stub / "systemctl"), "daemon-reload"],
                   env={"PATH": str(stub), "FAKE_STATE": str(state), **box["fake"]}, check=True)
    (state / "log").write_text("")
    return box


def _gather(box):
    snippet = build(f'. "{LIB}"\ncambox_jxs_gather_remote_snippet', env=box["env"])
    return run_text(box, snippet, **box["fake"]).stdout


def _verdict(block, want, wantd=""):
    return _bash('cambox_jxs_verdict "$1" "$2" "$3"', block, want, wantd).stdout


def _program(box, t, d=""):
    return build(f'. "{LIB}"\ncambox_jxs_apply_program "$1" "$2"', t, d, env=box["env"])


TGT = f"CAMERA_BOX_JXS_TARGET={T}"
JUMBO = "CAMERA_BOX_JXS_DATAGRAM=8972"


# --- the gather + verdict (verify-device (ay)) ----------------------------------------------------------

def test_ay_passes_a_jumbo_camera_and_a_1472_camera(tmp_path):
    box = _box(tmp_path / "j", etc=_content(T, "8972"), running=[TGT, JUMBO])
    block = _gather(box)
    assert "JXS_LOADED_DGRAM=8972" in block and "JXS_RUNNING_DGRAM=8972" in block, block
    assert _verdict(block, T, "8972") == "ok\n"
    box = _box(tmp_path / "d", etc=_content(T), running=[TGT])
    block = _gather(box)
    assert "JXS_LOADED_DGRAM=\n" in block and "JXS_RUNNING_DGRAM=__NONE__" in block, block
    assert _verdict(block, T, "1472") == "ok\n"
    assert _verdict(block, T) == "ok\n", "no third argument = 1472, the issue-1387 callers"


def test_ay_fails_a_hand_jumbo_on_an_undeclared_camera(tmp_path):
    # the provisioned 1472 file, a hand /run drop-in permitting jumbo, camera-box restarted onto it
    box = _box(tmp_path, etc=_content(T), run=[JUMBO], running=[TGT, JUMBO])
    v = _verdict(_gather(box), T, "1472")
    assert "loads CAMERA_BOX_JXS_DATAGRAM=8972, not 1472 (CAMBOX_JXS_JUMBO_SET='' declares it" in v, v
    assert "running camera-box has CAMERA_BOX_JXS_DATAGRAM=8972, not 1472" in v, v
    assert "a runtime drop-in sets CAMERA_BOX_JXS_TARGET or CAMERA_BOX_JXS_DATAGRAM" in v, v
    assert v.count("FAIL:") == 3, v


def test_ay_fails_a_declared_jumbo_camera_not_yet_provisioned_or_restarted(tmp_path):
    box = _box(tmp_path / "a", etc=_content(T), running=[TGT])
    v = _verdict(_gather(box), T, "8972")
    assert "differs from the declared target" in v
    assert "loads CAMERA_BOX_JXS_DATAGRAM=<unset>, not 8972" in v
    assert "running camera-box has CAMERA_BOX_JXS_DATAGRAM=<unset>, not 8972" in v
    # setup-device is enable-only: file + loaded unit right, the running process still on 1472
    box = _box(tmp_path / "b", etc=_content(T, "8972"), running=[TGT])
    v = _verdict(_gather(box), T, "8972")
    assert v == ("FAIL: the running camera-box has CAMERA_BOX_JXS_DATAGRAM=<unset>, not 8972 -- it was not "
                 f"restarted onto the declared datagram (issue 1543); {FIX}\n")


def test_ay_a_none_camera_wants_1472_even_when_declared():
    # a camera its venue gives no JPEG XS target carries no drop-in, so no datagram either
    block = ("JXS_DROPIN_SHA=__ABSENT__\nJXS_LOADED_READ=1\nJXS_LOADED=\nJXS_LOADED_DGRAM=\n"
             "JXS_RUNNING=__NONE__\nJXS_RUNNING_DGRAM=__NONE__\nJXS_RUNTIME_DROPINS=\n")
    assert _verdict(block, "none", "8972") == "ok\n"


def test_ay_datagram_facets_fail_closed():
    base = f"JXS_LOADED_READ=1\nJXS_LOADED={T}\nJXS_RUNNING={T}\nJXS_RUNTIME_DROPINS=\n"
    v = _verdict(base, T, "1472")
    assert "the loaded camera-box CAMERA_BOX_JXS_DATAGRAM was not read" in v
    assert "the running camera-box's CAMERA_BOX_JXS_DATAGRAM could not be read" in v
    v = _verdict(base + "JXS_LOADED_DGRAM=\nJXS_RUNNING_DGRAM=__UNREAD__\n", T, "1472")
    assert "CAMBOX_JXS_JUMBO_SET=''" not in v, "the set is named only on a datagram mismatch"
    assert "CAMERA_BOX_JXS_DATAGRAM could not be read" in v
    # an unparsed declaration (verify-device passes `unparsed`) is one FAIL, never a guessed 1472
    assert _verdict(base, T, "unparsed").startswith("FAIL: no JPEG XS datagram size resolved")


# --- the live-box apply ---------------------------------------------------------------------------------

def test_apply_puts_a_running_1472_camera_on_jumbo_after_the_close_and_is_idempotent(tmp_path):
    box = _box(tmp_path, etc=_content(T), running=[TGT])
    r = run_text(box, _program(box, T, "8972"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "datagram 8972 (camera-box runs 1472)" in r.stdout
    lines = log(box)
    ro = index(lines, "mount -o remount,ro /")
    restart = index(lines, "systemctl restart vcapture", ro)
    assert index(lines, "systemctl daemon-reload", ro) < restart
    assert starts_on_rw(lines) == [] and root(box) == "ro"
    assert f"restarted camera-box ({T} -> {T}) (datagram 1472 -> 8972)" in r.stdout
    assert "CAMERA_BOX_JXS_DATAGRAM=8972 (running 8972)" in r.stdout and "READBACK" in r.stdout
    assert pathlib.Path(box["env"]["CAMBOX_JXS_DROPIN"]).read_text() == _content(T, "8972")
    assert _verdict(_gather(box), T, "8972") == "ok\n"
    (box["state"] / "log").write_text("")
    r = run_text(box, _program(box, T, "8972"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stderr
    assert not any(ln.startswith(("mount", "systemctl restart")) for ln in log(box)), log(box)
    assert "not restarted" in r.stdout


def test_apply_takes_a_hand_jumbo_off_an_undeclared_camera(tmp_path):
    box = _box(tmp_path, etc=_content(T), run=[JUMBO, "CAMERA_BOX_JXS_BPP=8"], running=[TGT, JUMBO])
    r = run_text(box, _program(box, T), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "also sets CAMERA_BOX_JXS_BPP=8" in r.stdout and "DATAGRAM" not in r.stdout.split("also sets")[1].split("\n")[0]
    assert not (pathlib.Path(box["env"]["CAMBOX_JXS_RUNTIME_DIR"]) / "hand.conf").exists()
    assert "(datagram 8972 -> 1472)" in r.stdout
    assert _verdict(_gather(box), T) == "ok\n"


def test_apply_refuses_a_bad_datagram():
    r = _bash('cambox_jxs_apply_program "$1" 9000', T)
    assert r.returncode == 1 and r.stdout == "" and "datagram size" in r.stderr


# --- the callers -----------------------------------------------------------------------------------------

def test_setup_device_resolves_the_datagram_with_the_target_and_passes_it_in_step7():
    s = SETUP.read_text()
    code = "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("#"))
    target = code.index('CAMBOX_JXS_TARGET="$(cambox_jxs_target "$CAMERA_NAME")"')
    dgram = code.index('CAMBOX_JXS_DATAGRAM="$(cambox_jxs_datagram "$CAMERA_NAME")"')
    assert target < dgram < code.index("\nensure_root_writable\n"), "resolved before anything is written"
    step7 = s[s.index("# STEP 7: Create systemd service"):s.index("# STEP 8")]
    assert 'cambox_jxs_dropin_install "" "$CAMBOX_JXS_TARGET" "$CAMBOX_JXS_DATAGRAM"' in step7


def test_verify_device_ay_grades_the_declared_datagram():
    s = VERIFY.read_text()
    ay = s.find("\n# (ay) ")
    block = s[ay:s.find("\n# (", ay + 10)]
    assert 'JXS_WANTD="$(cambox_jxs_datagram "$CAMERA_NAME")"' in block
    assert 'cambox_jxs_verdict "$JXS_BLOCK" "$JXS_WANT" "${JXS_WANTD:-unparsed}"' in block


def test_apply_on_a_none_camera_ignores_a_jumbo_declaration(tmp_path):
    # no target = no drop-in = no datagram line: the camera wants 1472 and is not restarted for it
    box = _box(tmp_path, running=["NDI_RUNTIME_DIR_V6=/usr/lib/ndi"])
    r = run_text(box, _program(box, "none", "8972"), strict="set -euo pipefail", **box["fake"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "CAMERA_BOX_JXS_DATAGRAM=1472 (running 1472)" in r.stdout
    assert not any(ln.startswith("systemctl restart") for ln in log(box)), log(box)
