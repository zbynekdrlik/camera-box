"""issue 1487: intercom v1.9.43 removed Janus, so setup-strih step 14 takes it off every box and
verify-strih item 17 FAILs anything left (scripts/lib/strih-janus-remove.sh).

The real lib runs under the callers' `set -euo pipefail` against a fake root (STRIH_JANUS_REMOVE_ROOT) with
fake `systemctl` / `apt-get` / `dpkg-query` on PATH that share one state directory: a purge drops the
package, the unit and the files the package owns, exactly like dpkg. No root, no box.
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "strih-janus-remove.sh"
SETUP = REPO / "scripts" / "setup-strih.sh"
VERIFY = REPO / "scripts" / "verify-strih.sh"

JCFGS = ["janus.plugin.audiobridge.jcfg", "janus.transport.websockets.jcfg", "janus.transport.http.jcfg",
         "janus.jcfg"]
DROPIN = "etc/systemd/system/intercom-hub.service.d/20-no-janus-credential.conf"
SECRET = "etc/intercom-hub/janus-room.secret"

FAKE_SYSTEMCTL = r"""#!/bin/bash
st="$FAKE_STATE"; echo "systemctl $*" >> "$st/calls"
case "$*" in
  "show -p LoadState --value janus.service") if [ -e "$st/masked" ]; then echo masked; elif [ -e "$st/unit" ]; then echo loaded; else echo not-found; fi ;;
  "unmask janus.service") rm -f "$st/masked" ;;
  "disable --now janus.service") [ -e "$st/fail-disable" ] && exit 1; rm -f "$st/active" "$st/enabled" ;;
  "is-active janus.service") if [ -e "$st/active" ]; then echo active; else echo inactive; exit 3; fi ;;
  "is-enabled janus.service") if [ -e "$st/enabled" ]; then echo enabled; elif [ -e "$st/unit" ]; then echo disabled; exit 1; else echo not-found; exit 1; fi ;;
  "daemon-reload") : ;;
  *) echo "unexpected systemctl $*" >&2; exit 9 ;;
esac
"""

FAKE_DPKG_QUERY = r"""#!/bin/bash
st="$FAKE_STATE"
[ -e "$st/pkg" ] || exit 1
cat "$st/pkg"
"""

FAKE_APT_GET = r"""#!/bin/bash
st="$FAKE_STATE"; echo "apt-get $* DEBIAN_FRONTEND=${DEBIAN_FRONTEND:-}" >> "$st/calls"
[ "$*" = "purge -y janus" ] || { echo "unexpected apt-get $*" >&2; exit 9; }
[ -e "$st/fail-purge" ] && exit 100
# dpkg --purge: the package, its unit and its conffiles go (janus.jcfg is the package's conffile)
rm -f "$st/pkg" "$st/unit" "$st/active" "$st/enabled" "$FAKE_ROOT/etc/janus/janus.jcfg"
exit 0
"""


class Box:
    def __init__(self, tmp):
        self.root = tmp / "root"
        self.st = tmp / "state"
        self.bin = tmp / "bin"
        for d in (self.root, self.st, self.bin):
            d.mkdir(parents=True)
        for name, body in (("systemctl", FAKE_SYSTEMCTL), ("dpkg-query", FAKE_DPKG_QUERY),
                           ("apt-get", FAKE_APT_GET)):
            p = self.bin / name
            p.write_text(body)
            p.chmod(0o755)

    def janus_box(self, pkg="ii "):
        """What the old step 14 left: package + running enabled unit + the jcfgs + the secret + the drop-in."""
        (self.st / "pkg").write_text(pkg)
        for f in ("unit", "active", "enabled"):
            (self.st / f).write_text("")
        for j in JCFGS:
            self.put("etc/janus/" + j)
        self.put(SECRET)
        self.put(DROPIN)

    def put(self, rel, text="x\n"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def calls(self):
        p = self.st / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def run(self, body):
        env = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ["PATH"]), FAKE_STATE=str(self.st),
                   FAKE_ROOT=str(self.root), STRIH_JANUS_REMOVE_ROOT=str(self.root))
        script = 'set -euo pipefail\n. "%s"\nok() { echo "PASS $*"; }\nbad() { echo "FAIL $*"; }\n%s\n' % (LIB, body)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)

    def left(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file())


def test_a_janus_box_loses_everything_and_then_grades_absent(tmp_path):
    box = Box(tmp_path)
    box.janus_box()
    (box.root / "etc/intercom-hub/intercom.toml").write_text("[http]\n")
    before = box.run("strih_janus_absent_grade")
    assert before.returncode == 0 and before.stdout.startswith("FAIL (janus) left on the box:"), before.stdout
    for word in ("package=installed", "janus.service=active", "janus.service=enabled", "janus-room.secret",
                 "20-no-janus-credential.conf", "janus.plugin.audiobridge.jcfg"):
        assert word in before.stdout, (word, before.stdout)
    r = box.run("strih_janus_remove")
    assert r.returncode == 0, r.stderr
    calls = box.calls()
    i_dis = calls.index("systemctl disable --now janus.service")
    i_purge = calls.index("apt-get purge -y janus DEBIAN_FRONTEND=noninteractive")
    i_reload = calls.index("systemctl daemon-reload")
    assert i_dis < i_purge < i_reload, calls
    assert box.left() == ["etc/intercom-hub/intercom.toml"], "only Janus goes, the hub's own files stay"
    assert not (box.root / "etc/janus").exists(), "the emptied /etc/janus is removed"
    assert "stopped + disabled" in r.stdout and "purged (was installed)" in r.stdout
    after = box.run("strih_janus_absent_grade")
    assert after.stdout.startswith("PASS (janus) absent"), after.stdout


def test_a_second_run_changes_nothing(tmp_path):
    box = Box(tmp_path)
    box.janus_box()
    assert box.run("strih_janus_remove").returncode == 0
    (box.st / "calls").write_text("")
    r = box.run("strih_janus_remove")
    assert r.returncode == 0, r.stderr
    assert "nothing to do" in r.stdout and r.stdout.count("\n") == 1, r.stdout
    assert not [c for c in box.calls() if not c.startswith("systemctl show")], box.calls()


def test_a_box_that_never_had_janus_prints_one_line(tmp_path):
    box = Box(tmp_path)
    r = box.run("strih_janus_remove")
    assert r.returncode == 0 and "nothing to do" in r.stdout, r.stdout + r.stderr
    assert box.run("strih_janus_absent_grade").stdout.startswith("PASS")


def test_leftover_config_files_of_a_removed_package_are_purged(tmp_path):
    box = Box(tmp_path)
    (box.st / "pkg").write_text("rc ")
    box.put("etc/janus/janus.jcfg")
    assert "package=config-files" in box.run("strih_janus_absent_grade").stdout
    r = box.run("strih_janus_remove")
    assert r.returncode == 0 and "purged (was config-files)" in r.stdout, r.stdout + r.stderr
    assert box.left() == []


def test_only_the_stale_hub_dropin_reloads_systemd(tmp_path):
    """A stream box (issue 1412) had no Janus, only the hub's credential reset: it goes, then a reload."""
    box = Box(tmp_path)
    box.put(DROPIN)
    r = box.run("strih_janus_remove")
    assert r.returncode == 0, r.stderr
    assert box.left() == []
    assert box.calls()[-1] == "systemctl daemon-reload", box.calls()
    assert not [c for c in box.calls() if c.startswith("apt-get")]


@pytest.mark.parametrize("abbrev,state", [
    ("ii ", "installed"), ("iU ", "installed"), ("hi ", "installed"), ("ri ", "installed"),
    ("pi ", "installed"), ("rH ", "installed"), ("pF ", "installed"), ("rc ", "config-files"),
    ("pc ", "config-files"), ("un ", "absent"), ("pn ", "absent"), ("", "absent"),
])
def test_dpkg_status_is_read_by_its_status_letter(tmp_path, abbrev, state):
    """A package marked for remove/purge (`ri`, `pH`) is still on disk: it must never read as absent."""
    box = Box(tmp_path)
    (box.st / "pkg").write_text(abbrev)
    assert box.run("strih_janus_package_state").stdout == state


def test_a_masked_unit_is_unmasked_then_graded_absent(tmp_path):
    box = Box(tmp_path)
    (box.st / "masked").write_text("")
    assert "janus.service=masked" in box.run("strih_janus_absent_grade").stdout
    r = box.run("strih_janus_remove")
    assert r.returncode == 0 and "unmasked" in r.stdout, r.stdout + r.stderr
    assert "systemctl unmask janus.service" in box.calls()
    assert box.run("strih_janus_absent_grade").stdout.startswith("PASS"), box.calls()


def test_foreign_files_in_etc_janus_stay_and_fail_the_grade(tmp_path):
    box = Box(tmp_path)
    box.janus_box()
    box.put("etc/janus/hand-notes.txt")
    r = box.run("strih_janus_remove")
    assert r.returncode == 0 and "hand-notes.txt" in r.stdout, r.stdout + r.stderr
    assert box.left() == ["etc/janus/hand-notes.txt"], "a file setup never wrote is never deleted"
    g = box.run("strih_janus_absent_grade").stdout
    assert g.startswith("FAIL") and "/etc/janus" in g, g


@pytest.mark.parametrize("flag,word", [("fail-disable", "disable --now janus failed"),
                                       ("fail-purge", "apt-get purge janus failed")])
def test_a_failed_step_fails_loud_with_rc_1(tmp_path, flag, word):
    box = Box(tmp_path)
    box.janus_box()
    (box.st / flag).write_text("")
    r = box.run("if strih_janus_remove; then echo RC=0; else echo RC=1; fi")
    assert "RC=1" in r.stdout and word in r.stderr, r.stdout + r.stderr
    assert (box.root / SECRET).exists(), "a failed step stops before the files"


def test_setup_step_14_and_verify_item_17_call_the_lib_on_every_role():
    s = SETUP.read_text()
    step14 = s[s.index('step 14 "'):s.index("\nstep ", s.index('step 14 "') + 1)]
    removal = step14[:step14.index("strih_janus_remove || fail")]
    assert "obs_box_step_applies" not in removal and "\nif " not in removal, "the removal is not role-gated"
    v = VERIFY.read_text()
    item = v[v.index("# 17) Janus ABSENT"):]
    assert item.splitlines()[2] == "strih_janus_absent_grade"
    prov = (REPO / "scripts" / "lib" / "strih-provision.sh").read_text()
    assert "strih-janus-remove.sh" in prov
    for gone in ("scripts/janus_ice_cfg.py", "scripts/janus_turn_rest_cfg.py", "scripts/lib/strih-janus-ice.sh"):
        assert not (REPO / gone).exists(), gone
