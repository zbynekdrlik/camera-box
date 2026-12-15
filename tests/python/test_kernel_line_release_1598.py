"""Issue 1598 -- the fleet kernel LINE is per Ubuntu release (noble today, resolute for the media boxes).

scripts/lib/rt-kernel-plan.sh names the line through scripts/lib/appliance-release.sh: every line
function takes an optional RELEASE (default noble, the fleet and rt-kernel-upgrade.sh's planner). The
verify-device (aw) gather names the box's OWN release (its os-release) and reads that release's
packages; the verdict grades the line of the release the block names and fails a release the appliance
does not know, never grading it against another release's names.

Resolute line (the real archive, 14.12.2026): linux-lowlatency-7.0 -> linux-image-generic-7.0
(Depends linux-image-7.0.0-48-generic, ...) + linux-headers-generic-7.0 + lowlatency-kernel.

Tier-0: stdlib + bash only. Values reach bash as ARGUMENTS or env (the issue-1302 harness rule).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "rt-kernel-plan.sh"
VERIFY_DEVICE = REPO / "scripts" / "verify-device.sh"

NOBLE_METAS = ["linux-lowlatency-hwe-24.04", "linux-image-generic-hwe-24.04",
               "linux-headers-generic-hwe-24.04", "lowlatency-kernel"]
RESOLUTE_METAS = ["linux-lowlatency-7.0", "linux-image-generic-7.0", "linux-headers-generic-7.0",
                  "lowlatency-kernel"]
K48 = "7.0.0-48-generic"
# linux-image-generic-7.0 7.0.0-48.48 Depends, apt-cache show in the resolute chroot (14.12.2026)
DEPS_48 = ("linux-image-7.0.0-48-generic, linux-modules-7.0.0-48-generic, "
           "linux-main-modules-zfs-7.0.0-48-generic, linux-main-modules-v4l2loopback-7.0.0-48-generic, "
           "linux-firmware, intel-microcode, amd64-microcode")
CMDLINE = f"BOOT_IMAGE=/boot/vmlinuz-{K48} root=UUID=0b1c ro console=tty0 preempt=full rcu_nocbs=all"
RESOLUTE_OSR = 'VERSION_ID="26.04"\nVERSION_CODENAME=resolute\nUBUNTU_CODENAME=resolute\n'
PLUCKY_OSR = 'VERSION_ID="25.04"\nVERSION_CODENAME=plucky\n'


def _lib(snippet, *args, env=None):
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{snippet}', "h", *args],
                          capture_output=True, text=True, timeout=60, env=dict(os.environ, **(env or {})))


def _rc_out(snippet, *args):
    r = _lib(f'rc=0; {snippet} || rc=$?; printf "|RC=%s" "$rc"', *args)
    assert r.returncode == 0, r.stderr
    out, _, rc = r.stdout.rpartition("|RC=")
    return int(rc), out


def _block(release="resolute", kernel=K48, flavour="hold ok installed", hwe="hold ok installed",
           deps=DEPS_48, cmdline=CMDLINE):
    rows = [] if release is None else [f"release={release}"]
    rows += [f"kernel={kernel}", f"cmdline={cmdline}", f"flavour={flavour}", f"hwe={hwe}",
             f"hwe_depends={deps}", "end"]
    return "\n".join(rows) + "\n"


def _verdict(block):
    return _rc_out('rt_kernel_line_verdict "$1"', block)


def _fails(out):
    return [ln for ln in out.splitlines() if ln.startswith("FAIL: ")]


# --- the line's names per release -------------------------------------------------------------------

def test_the_held_metas_per_release_and_noble_stays_the_default():
    assert _rc_out("rt_kernel_line_held_metas")[1].split() == NOBLE_METAS
    assert _rc_out('rt_kernel_line_held_metas "$1"', "noble")[1].split() == NOBLE_METAS
    assert _rc_out('rt_kernel_line_held_metas "$1"', "resolute")[1].split() == RESOLUTE_METAS


def test_the_flavour_and_image_meta_per_release():
    assert _rc_out("rt_kernel_flavour") == (0, "linux-lowlatency-hwe-24.04")
    assert _rc_out('rt_kernel_flavour "$1"', "resolute") == (0, "linux-lowlatency-7.0")
    assert _rc_out("rt_kernel_hwe_image_meta") == (0, "linux-image-generic-hwe-24.04")
    assert _rc_out('rt_kernel_hwe_image_meta "$1"', "resolute") == (0, "linux-image-generic-7.0")


def test_an_unknown_release_names_no_line_and_never_half_a_list():
    for fn in ("rt_kernel_flavour", "rt_kernel_hwe_image_meta", "rt_kernel_line_held_metas"):
        assert _rc_out(f'{fn} "$1"', "plucky") == (1, ""), fn


# --- the verdict grades the release the block names --------------------------------------------------

def test_a_resolute_box_on_its_line_passes_and_says_its_release():
    rc, out = _verdict(_block())
    assert rc == 0 and out.startswith("OK: ") and not _fails(out), out
    assert K48 in out and "linux-lowlatency-7.0" in out and "linux-image-generic-7.0" in out, out
    assert "(resolute)" in out, out


def test_a_resolute_box_without_its_line_fails_naming_the_resolute_packages():
    rc, out = _verdict(_block(flavour="", hwe="", deps=""))
    assert rc == 1, out
    fails = _fails(out)
    assert any("linux-lowlatency-7.0" in f and "not installed" in f for f in fails), out
    assert any("linux-image-generic-7.0" in f for f in fails), out
    assert "hwe-24.04" not in out, out


def test_a_noble_block_with_the_resolute_facts_is_graded_as_noble():
    # the release row decides which names the facts belong to; here the facts are a resolute box's
    # but the row says noble, so the noble names are reported (never a silent pass on mixed data)
    rc, out = _verdict(_block(release="noble", flavour="", hwe=""))
    assert rc == 1 and any("linux-lowlatency-hwe-24.04" in f for f in _fails(out)), out


def test_an_unknown_or_empty_release_is_one_fail_never_graded():
    for rel in ("plucky", "", "Resolute", "noble resolute"):
        rc, out = _verdict(_block(release=rel))
        fails = _fails(out)
        assert rc == 1 and len(fails) == 1 and "OK" not in out, (rel, out)
        assert "not an appliance release" in fails[0] and "cannot read" in fails[0], (rel, out)
        assert "noble resolute" in fails[0], out


def test_a_block_without_the_release_row_fails_as_unreadable():
    rc, out = _verdict(_block(release=None))
    assert rc == 1 and _fails(out) == [
        f"FAIL: the release fact could not be read -- cannot name the kernel line {K48} should run"], out


# --- the gather names the box's own release ------------------------------------------------------------

FAKE_DPKG = r'''
import fnmatch, json, os, sys
db = json.load(open(os.environ["FAKE_DPKG_DB"]))
args = sys.argv[1:]
fmt, pats, i = None, [], 0
while i < len(args):
    a = args[i]
    if a.startswith("-f="):
        fmt = a[3:]
    elif a == "-f":
        i += 1
        fmt = args[i]
    elif a != "-W":
        pats.append(a)
    i += 1
with open(os.environ["FAKE_DPKG_LOG"], "a") as log:
    log.write(" ".join(pats) + "\n")
hit = False
for pat in pats:
    for name in sorted(db):
        if fnmatch.fnmatchcase(name, pat):
            hit = True
            row = db[name]
            out = fmt.replace("${Package}", name).replace("${Status}", row["status"])
            sys.stdout.write(out.replace("${Depends}", row.get("depends", "")).replace("\\n", "\n"))
sys.exit(0 if hit else 1)
'''


def _gather(tmp_path, db, os_release):
    d = tmp_path / "bin"
    d.mkdir()
    (tmp_path / "db.json").write_text(json.dumps(db))
    (tmp_path / "cmdline").write_text(CMDLINE + "\n")
    (tmp_path / "os-release").write_text(os_release)
    dpkg = d / "dpkg-query"
    dpkg.write_text(f"#!{sys.executable}\n{FAKE_DPKG}")
    dpkg.chmod(0o755)
    uname = d / "uname"
    uname.write_text(f"#!/bin/sh\necho {K48}\n")
    uname.chmod(0o755)
    snip = _lib('rt_kernel_line_gather_remote_snippet "$1" "$2"', str(tmp_path / "cmdline"),
                str(tmp_path / "os-release"))
    assert snip.returncode == 0, snip.stderr
    env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE_DPKG_DB=str(tmp_path / "db.json"),
               FAKE_DPKG_LOG=str(tmp_path / "dpkg.log"))
    # the gather runs in a bare shell on the box: the lib is NOT sourced there
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + snip.stdout], capture_output=True,
                       text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    log = (tmp_path / "dpkg.log").read_text() if (tmp_path / "dpkg.log").exists() else ""
    return r.stdout, log.split()


RESOLUTE_DB = {"linux-lowlatency-7.0": {"status": "hold ok installed"},
               "linux-image-generic-7.0": {"status": "hold ok installed", "depends": DEPS_48},
               "lowlatency-kernel": {"status": "hold ok installed"}}


def test_the_gather_on_a_resolute_box_reads_the_resolute_line_and_passes(tmp_path):
    out, queried = _gather(tmp_path, RESOLUTE_DB, RESOLUTE_OSR)
    assert out.splitlines()[0] == "release=resolute" and out.splitlines()[-1] == "end", out
    assert f"hwe_depends={DEPS_48}" in out.splitlines(), out
    assert set(queried) == {"linux-lowlatency-7.0", "linux-image-generic-7.0"}, queried
    rc, v = _verdict(out)
    assert rc == 0 and v.startswith("OK: ") and "(resolute)" in v, v


def test_the_gather_on_a_resolute_box_carrying_the_noble_line_fails(tmp_path):
    db = {"linux-lowlatency-hwe-24.04": {"status": "hold ok installed"},
          "linux-image-generic-hwe-24.04": {"status": "hold ok installed", "depends": DEPS_48}}
    out, _ = _gather(tmp_path, db, RESOLUTE_OSR)
    rc, v = _verdict(out)
    assert rc == 1 and any("linux-lowlatency-7.0" in f for f in _fails(v)), v


def test_the_gather_on_an_unknown_release_queries_nothing_and_fails(tmp_path):
    out, queried = _gather(tmp_path, RESOLUTE_DB, PLUCKY_OSR)
    assert out.splitlines()[0] == "release=plucky", out
    assert "flavour=" in out.splitlines() and "hwe=" in out.splitlines(), out
    assert queried == [], queried
    rc, v = _verdict(out)
    assert rc == 1 and "not an appliance release" in v, v


def test_the_gather_with_no_os_release_reads_an_empty_release_and_fails(tmp_path):
    out, _ = _gather(tmp_path, RESOLUTE_DB, "")
    assert out.splitlines()[0] == "release=", out
    rc, v = _verdict(out)
    assert rc == 1 and "'<unknown>'" in v and "not an appliance release" in v, v


# --- rt_kernel_line_unheld_metas RELEASE ------------------------------------------------------------

def test_unheld_metas_reads_the_release_given(tmp_path):
    d = tmp_path / "bin"
    d.mkdir()
    db = {"linux-lowlatency-7.0": {"status": "install ok installed"},
          "linux-image-generic-7.0": {"status": "hold ok installed"},
          "linux-headers-generic-7.0": {"status": "hold ok installed"},
          "lowlatency-kernel": {"status": "install ok installed"},
          # a noble name on the box is not the resolute line's business
          "linux-lowlatency-hwe-24.04": {"status": "install ok installed"}}
    (tmp_path / "db.json").write_text(json.dumps(db))
    dpkg = d / "dpkg-query"
    dpkg.write_text(f"#!{sys.executable}\n{FAKE_DPKG}")
    dpkg.chmod(0o755)
    env = {"PATH": f"{d}:{os.environ['PATH']}", "FAKE_DPKG_DB": str(tmp_path / "db.json"),
           "FAKE_DPKG_LOG": str(tmp_path / "dpkg.log")}
    r = _lib('rt_kernel_line_unheld_metas "$1"', "resolute", env=env)
    assert r.returncode == 0 and r.stdout.split() == ["linux-lowlatency-7.0", "lowlatency-kernel"], r
    r = _lib('rt_kernel_line_unheld_metas "$1"', "plucky", env=env)
    assert r.returncode == 0 and r.stdout == "", r


# --- verify-device (aw) on a resolute box ---------------------------------------------------------------

def _aw_block(text):
    s = text.find("\n# (aw) ")
    e = text.find("\n# (", s + 10)
    assert 0 <= s < e
    return text[s:e]


def _run_aw(ssh_out):
    prelude = (f'. "{LIB}"\nIP=10.77.9.68\nok() {{ echo "OK $1"; }}\nfail() {{ echo "FAIL $1"; }}\n'
               'ssh_box() { printf "%s" "$SSH_OUT"; }\n')
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + prelude + _aw_block(VERIFY_DEVICE.read_text())],
                       capture_output=True, text=True, timeout=60, env=dict(os.environ, SSH_OUT=ssh_out))
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_verify_device_aw_certifies_a_resolute_box_on_its_line():
    out = _run_aw(_block())
    assert out.startswith("OK fleet kernel line: ") and "FAIL" not in out, out
    assert "linux-lowlatency-7.0" in out and "(resolute)" in out, out


def test_verify_device_aw_fails_an_unknown_release_without_a_mover_hint():
    out = _run_aw(_block(release="plucky"))
    assert out.startswith("FAIL ") and "OK " not in out, out
    assert "rt-kernel-upgrade" not in out, out
