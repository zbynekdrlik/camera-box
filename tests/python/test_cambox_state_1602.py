"""Issue 1602 -- scripts/lib/cambox-state.sh: the persistent place for a service's on/off on a camera box
(the journal partition bind-mounted at /var/lib/private, plus the link a read-only root cannot make)."""
import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib/cambox-state.sh"


def _sh(body, *args, path=None):
    env = dict(os.environ, PATH=f"{path}:{os.environ['PATH']}") if path else None
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift\n' + body, "t", str(LIB), *map(str, args)],
                          capture_output=True, text=True, env=env)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "var/lib").mkdir(parents=True)
    return tmp_path


def _write(root, svc="cambox-tally"):
    return _sh('cambox_state_write "$1" "$2"', root, svc)


def test_the_unit_the_mount_point_and_the_link_are_made_once(root):
    for svc in ("cambox-tally", "cambox-tally", "intercom-cambox"):  # a second run / service changes nothing else
        r = _write(root, svc)
        assert r.returncode == 0, r.stderr
        assert os.readlink(root / "var/lib" / svc) == "private/" + svc
    assert (root / "var/lib/private").stat().st_mode & 0o777 == 0o700
    assert os.listdir(root / "etc/systemd/system") == ["cambox-state.service"]


def test_a_real_directory_is_never_replaced(root):
    (root / "var/lib/cambox-tally").mkdir()
    r = _write(root)
    assert r.returncode == 1 and "is not the link" in r.stderr
    assert (root / "var/lib/cambox-tally").is_dir()


@pytest.mark.parametrize("state, want", [
    ("STATE ext4 private/cambox-tally", "ok"),
    ("STATE none private/cambox-tally", "not on the persistent partition"),
    ("STATE tmpfs private/cambox-tally", "not on the persistent partition"),
    ("STATE ext4 none", "not the link"),
    ("", "not on the persistent partition"),
])
def test_the_verdict(state, want):
    out = _sh('cambox_state_verdict "$1" cambox-tally', state).stdout
    assert (out == "ok\n") if want == "ok" else (want in out)


def _exec(tmp_path, **fake):
    """The unit's own ExecStart= command, run with fake mount tools; returns what it mounted."""
    text = _sh("cambox_state_unit_content").stdout
    line = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    assert "$" not in line and "%" not in line  # nothing systemd would expand
    log = tmp_path / "log"
    for name, body in (("mountpoint", "exit %d" % fake.get("mounted", 1)), ("findmnt", "exit %d" % fake.get("ext4", 0)),
                       ("mkdir", "exit 0"), ("chown", 'echo "chown $*" >> %s' % log),
                       ("chmod", 'echo "chmod $*" >> %s' % log), ("mount", 'echo "$*" >> %s; [ "$1" != --bind ] || exit %d'
                                             % (log, fake.get("bind", 0)))):
        p = tmp_path / name
        p.write_text("#!/bin/bash\n" + body + "\n")
        p.chmod(0o755)
    r = subprocess.run(["bash", "-c", line.removeprefix("ExecStart=")], capture_output=True, text=True,
                       env=dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}"))
    return r, (log.read_text().splitlines() if log.exists() else [])


SRC = "/var/log/journal/.service-state"
# live on PP cam7 15.12.2026: /var/log/journal is setgid systemd-journal, so a new directory in it gets that
# group and systemd refuses it ("is owned by 0:999 (0:0 was requested), refusing", exit 238)
OWN = ["chown 0:0 " + SRC, "chmod 00700 " + SRC]
BIND = "--bind /var/log/journal/.service-state /var/lib/private"
TMPFS = "-t tmpfs -o mode=0700,size=1M,nosuid,nodev tmpfs /var/lib/private"


@pytest.mark.parametrize("fake, want", [
    ({}, OWN + [BIND]),
    ({"mounted": 0}, []),
    ({"ext4": 1}, [TMPFS]),
    ({"bind": 1}, OWN + [BIND, TMPFS]),
])
def test_the_place_is_the_partition_and_a_tmpfs_only_without_it(tmp_path, fake, want):
    """The intercom must start on a camera whose journal partition is gone: the place then is a tmpfs."""
    r, mounts = _exec(tmp_path, **fake)
    assert r.returncode == 0 and mounts == want, r.stderr
    assert ("forgotten at the next boot" in r.stderr) == (TMPFS in want)
