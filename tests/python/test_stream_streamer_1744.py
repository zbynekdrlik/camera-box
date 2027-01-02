"""issue 1744: streamer lies beside the OBS of a stream box, as pinned and as the box facts say, and does not run.

The real library (scripts/lib/stream-streamer.sh) with the real fact files installs a small release made here into a
temp home. Fakes only for what leaves the box or needs root: systemd-tmpfiles, dpkg-query, apt-get and systemctl.
"""
import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PROVISION = REPO / "scripts/lib/strih-provision.sh"
BASELINE = REPO / "scripts/lib/obs-box-baseline.sh"
PARTS = ["streamer-%s.service" % p for p in ("engine", "final", "ndi", "out", "pages", "server", "tray", "view")]
UNITS = [*PARTS, "streamer.target", "streamerpages.slice"]
USER = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
TRY = "--user try-restart streamer.target"
WINDOW = "window-streamer.service"
WINDOW_TRY = "--user restart " + WINDOW


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class Box:
    def __init__(self, tmp):
        self.tmp, self.home, self.root, self.fake = tmp, tmp / "home", tmp / "fs", tmp / "bin"
        for d in (self.home, self.root, self.fake):
            d.mkdir()
        # enable makes the links of the units' WantedBy=, as the real one
        self.tool("systemctl", 'case "$1" in show) echo 4242; exit 0 ;; esac\necho "$*" >> "%s"\n[ "${2-}" = enable ] || exit 0\nd="%s/.config/systemd/user/streamer.target.wants"; '
                  'mkdir -p "$d"; for u in "${@:4}"; do ln -sfn "../$u" "$d/$u"; done' % (tmp / "systemctl.log", self.home))
        self.site = tmp / "dante-input.site.conf"
        self.site.write_text("RX2=R|desk-x|STREAM master R\nRX1=L|desk-x|STREAM master L\nRX3=M|cam2|marker\n")
        self.tool("systemd-tmpfiles", "exit 0")
        self.tool("dpkg-query", 'grep -qx "${@: -1}" "%s" 2>/dev/null || { cat "%s" 2>/dev/null; echo "amd64 installed"; }' % (tmp / "missing", tmp / "i386"))
        self.limit = tmp / "rtprio"                         # soft and hard of the user's running manager
        self.limit.write_text("0 0\n")
        self.tool("prlimit", 'case "$*" in *--output*) cat "%s" ;; *) for a; do case "$a" in --rtprio=*) a="${a#*=}"; echo "${a/:/ }" > "%s" ;; esac; done ;; esac'
                  % (self.limit, self.limit))
        self.tool("apt-get", 'echo "$*" >> "%s"' % (tmp / "apt.log"))

    def tool(self, name, body):
        p = self.fake / name
        p.write_text("#!/bin/bash\n%s\n" % body)
        p.chmod(0o755)

    def release(self, tag, sha=None):
        top = self.tmp / "src" / tag / ("streamer-" + tag)
        (top / "bin").mkdir(parents=True)
        (top / "systemd").mkdir()
        (top / "bin/streamer-engine").write_text("engine " + tag)
        for u in UNITS:
            (top / "systemd" / u).write_text("# %s\n" % u)
        files = sorted(p for p in top.rglob("*") if p.is_file())
        (top / "SHA256SUMS").write_text("".join("%s  %s\n" % (_sha(p.read_bytes()), p.relative_to(top)) for p in files))
        out = self.tmp / "www" / tag
        out.mkdir(parents=True)
        archive = out / ("streamer-%s-linux-amd64.tar.zst" % tag)
        subprocess.run(["tar", "--zstd", "-cf", archive, "-C", top.parent, top.name], check=True)
        (self.tmp / "pin").write_text("STREAMER_RELEASE_TAG=%s\nSTREAMER_LINUX_AMD64_SHA256=%s\n"
                                      % (tag, sha or _sha(archive.read_bytes())))

    def run(self, script, box="stream-snv"):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "OBS_", "STREAM"))}
        env.update(PATH="%s:%s" % (self.fake, env["PATH"]), STREAMER_PIN_FILE=str(self.tmp / "pin"),
                   STREAMER_RELEASE_URL="file://%s" % (self.tmp / "www"), STREAMER_RELEASE_CACHE=str(self.tmp / "cache"),
                   STREAM_STREAMER_ROOT=str(self.root), OBS_BOX_ONLINE_CPUS="0-19", STRIH_DANTE_INPUT_SITE_FILE=str(self.site), STRIH_DANTE_INPUT_IFACE="rig0.70")
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail\n. "$1"; . "$2"\nstrih_session_apps_user_systemctl() { shift; systemctl --user "$@"; }\n'
             'strih_box_load "$3"\n' + script, "t", str(BASELINE), str(PROVISION), box, str(REPO), str(self.home), USER],
            capture_output=True, text=True, env=env, timeout=120)

    def install(self, **kw):
        return self.run('stream_streamer_install "$4" "$5" "$6"', **kw)

    def rows(self, **kw):
        r = self.run('stream_streamer_grade_rows "$4" "$5" "$6"', **kw)
        assert r.returncode == 0, r.stderr
        return r.stdout.splitlines()

    def row(self, name):
        hit = [x for x in self.rows() if "|(%s)" % name in x]
        assert len(hit) == 1, hit
        return hit[0]

    def read(self, path):
        return (self.home / path).read_text()

    def unit(self, path):
        return self.read(".config/systemd/user/" + path)

    def asked(self):
        log = self.tmp / "systemctl.log"
        got = log.read_text().splitlines() if log.exists() else []
        log.unlink(missing_ok=True)
        return got

    def tree(self):
        return {str(p.relative_to(self.tmp)): p.lstat().st_mtime_ns
                for base in (self.home, self.root) for p in base.rglob("*") if p.is_file() and not p.is_symlink()}


@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    b.release("v1.0.0")
    return b


@pytest.mark.parametrize("name,options", [
    ("stream-snv", "--box stream-snv --restreamer rtmp://127.0.0.1:1234/live/stream-snv --strih strih-snv --listen 0.0.0.0:7100"
     " --hold-ms 800 --latency-ms 893 --sound-ms 147 --dante rig0.70 --dante-name stream-snv-streamer"),
    ("stream-pp", "--box stream-pp --restreamer rtmp://127.0.0.1:1234/live/stream-pp --strih strih-pp --listen 0.0.0.0:7100"
     " --hold-ms 70 --latency-ms 163 --sound-ms 284 --dante rig0.70 --dante-name stream-pp-streamer")])
def test_both_stream_boxes_get_the_options_from_the_facts_of_obs(box, name, options):
    old = box.home / ".config/streamer/pages.env"
    old.parent.mkdir(parents=True)
    old.write_text("OPTIONS=\n")
    r = box.install(box=name)
    assert r.returncode == 0, r.stderr
    engine = box.home / ".config/streamer/engine.env"
    options += ' --people companion,page,dcontroller-page,mcontrol-page'   # issue 1766: the confirmed press in dcontroller's page is a person
    options += ' --keep-free-gb 20' + (' --picture-bits 42000000' if name == "stream-snv" else "")   # issue 1794
    options += ' --hears "STREAM master L@desk-x" "STREAM master R@desk-x"'   # RX1 and RX2 of OBS, the marker is not sound
    assert "OPTIONS=" + options in engine.read_text().splitlines()
    assert "--sends" not in engine.read_text()             # issue 1777: streamer 1.0.1 ends at once with it
    assert engine.stat().st_mode & 0o777 == 0o600          # it holds the key of the broadcast
    assert box.read(".config/streamer/out.env").splitlines()[1:] == ["FOLDER=%s" % box.home]
    assert not old.exists()   # issue 1747: nothing reads it since 0.13.0
    assert "\nd /run/vstack/share 0750 %s video -\n" % USER in (box.root / "etc/tmpfiles.d/streamer-share.conf").read_text()


def test_it_is_enabled_for_its_target_and_nothing_is_started(box):
    assert box.install().returncode == 0
    assert box.asked() == ["daemon-reload", "--user daemon-reload", "--user enable --quiet " + " ".join(PARTS + [WINDOW]), TRY]
    before = box.tree()
    assert box.install().returncode == 0
    assert box.tree() == before
    assert TRY not in box.asked()                          # nothing changed, so a broadcast goes on
    box.release("v1.1.0")
    assert box.install().returncode == 0
    assert box.asked()[-1] == TRY
    assert os.readlink(box.home / ".local/lib/streamer") == "streamer-v1.1.0"


def _shell(line):
    return re.search(r"^Exec(?:Condition|Start)=/bin/sh -c '(.*)'$", line, re.M)[1].replace("$$", "$")


# obs-rig allowed: 0 = OBS is on, 1 = off, anything else = it is broken, and then OBS starts
@pytest.mark.parametrize("obs_runs,rig,starts", [(False, 1, True), (True, 0, False), (True, 1, False), (False, 0, False),
                                                 (False, 2, False), (False, None, False)])
def test_no_part_and_no_target_starts_while_obs_runs_or_is_switched_on(box, obs_runs, rig, starts):
    assert box.install().returncode == 0
    cond = {_shell(box.unit("%s.d/10-mediabox.conf" % u)) for u in PARTS} | {_shell(box.unit("streamer-gate.service"))}
    assert len(cond) == 1
    assert "\nRequires=streamer-gate.service\nAfter=streamer-gate.service\n" in box.unit("streamer.target.d/10-mediabox.conf")
    assert "\nCPUAffinity=2-11\n" in box.unit("streamer-engine.service.d/10-mediabox.conf")
    box.tool("systemctl", "exit %d" % (0 if obs_runs else 3))
    if rig is not None:
        box.tool("obs-rig", "exit %d" % rig)
    cmd = cond.pop().replace("/opt/obs-genlock/bin/obs-rig", str(box.fake / "obs-rig"))
    r = subprocess.run(["/bin/sh", "-c", cmd], env={"PATH": "%s:/usr/bin:/bin" % box.fake})
    assert (r.returncode == 0) == starts


@pytest.mark.parametrize("engine_runs", [True, False])
def test_obs_does_not_start_beside_a_streamer_that_runs(box, engine_runs):
    assert box.install().returncode == 0
    cmd = _shell(box.unit("strih-obs.service.d/30-streamer.conf"))
    box.tool("systemctl", '[ "${@: -1}" = streamer-engine.service ] || exit 9; exit %d' % (0 if engine_runs else 3))
    r = subprocess.run(["/bin/sh", "-c", cmd], env={"PATH": "%s:/usr/bin:/bin" % box.fake})
    assert (r.returncode == 0) == (not engine_runs)


def test_only_missing_packages_are_installed(box):
    assert box.install().returncode == 0 and not (box.tmp / "apt.log").exists()
    (box.tmp / "missing").write_text("libnss3\n")
    assert "packages: libnss3" in box.row("streamer-config")
    assert box.install().returncode == 0
    assert (box.tmp / "apt.log").read_text() == "install -y libnss3\n"


def test_another_archive_or_a_missing_delay_writes_nothing(box):
    before = box.tree()
    r = box.run('strih_jxs_program_resend_hold() { echo none; }\nstream_streamer_install "$4" "$5" "$6"')
    assert r.returncode == 1 and "is 'none', not a number" in r.stderr
    (box.tmp / "pin").write_text("STREAMER_RELEASE_TAG=v1.0.0\nSTREAMER_LINUX_AMD64_SHA256=%s\n" % ("0" * 64))
    r = box.install()
    assert r.returncode == 1 and "is not the pinned one" in r.stderr
    assert box.tree() == before


def test_a_box_whose_obs_hears_one_channel_gets_no_silent_or_one_sided_broadcast(box):
    box.site.write_text("RX1=L|desk-x|STREAM master L\n")
    r = box.install()
    assert r.returncode == 1 and "needs left and right" in r.stderr and not box.tree()


def test_a_strih_gets_nothing(box):
    r = box.install(box="strih-snv")
    assert r.returncode == 0 and "no streamer on this box" in r.stdout and not box.tree()
    assert [x.split("|")[0] for x in box.rows(box="strih-snv")] == ["NOTE"]


def test_the_page_is_a_window_that_never_stands_in_the_way_of_the_picture(box):
    """issue 1762 (owner 30.12.2026)."""
    assert box.install().returncode == 0
    lines = box.unit(WINDOW).splitlines()
    run = next(x for x in lines if x.startswith("ExecStart="))
    assert "google-chrome-stable --app=http://127.0.0.1:8785/ " in run and " --class=streamer-window " in run
    assert "--ignore-gpu-blocklist" in run                 # without the card it takes two cores
    for want in ("PartOf=streamer.target", "WantedBy=streamer.target", "Restart=always", "CPUSchedulingPolicy=idle"):
        assert want in lines
    assert "CPUWeight" not in box.unit(WINDOW)             # one weight changes the share of every other service
    assert box.unit(WINDOW + ".d/10-mediabox.conf") == box.unit("streamer-view.service.d/10-mediabox.conf")
    # stream-program waits for the end of every streamer-* unit on the way back to OBS
    assert not WINDOW.startswith("streamer-")


@pytest.mark.parametrize("on", [True, False])
def test_a_changed_window_restarts_only_itself_and_only_while_streamer_runs(box, on):
    assert box.install().returncode == 0
    box.asked()
    (box.home / ".config/systemd/user" / WINDOW).write_text("made by hand")
    if not on:
        box.tool("systemctl", 'echo "$*" >> "%s"\n[ "$2" != is-active ]' % (box.tmp / "systemctl.log"))
    assert box.install().returncode == 0
    asked = box.asked()
    assert (WINDOW_TRY in asked) is on and TRY not in asked


def test_the_rate_of_the_picture_is_a_fact_and_streamers_trial_file_goes(box):
    """issue 1794: the engine refuses the option when it stands there twice, and then it does not start."""
    fact = "STRIH_BOX_FACTS[STRIH_STREAMER_PICTURE_BITS]=%s\n"
    for bits, want in (("none", None), ("42000000", "42000000")):
        r = box.run(fact % bits + "stream_streamer_engine_env")
        assert r.returncode == 0, r.stderr
        assert re.findall(r"--picture-bits (\S+)", r.stdout) == ([want] if want else [])
    trial = box.home / ".config/systemd/user/streamer-engine.service.d/90-rate-trial.conf"
    assert box.install().returncode == 0
    assert box.row("streamer-config").startswith("OK")
    trial.write_text("[Service]\n")
    assert box.row("streamer-config").startswith("FAIL") and "90-rate-trial.conf" in box.row("streamer-config")
    box.asked()
    assert box.install().returncode == 0
    assert not trial.exists() and TRY in box.asked()       # the engine has to start anew without it
    assert box.row("streamer-config").startswith("OK")


def test_the_grade_sees_each_kind_of_drift(box):
    assert box.row("streamer-release").startswith("FAIL")
    assert box.install().returncode == 0
    assert box.row("streamer-release").startswith("OK") and box.row("streamer-config").startswith("OK")
    assert box.row("streamer-state") == "NOTE|(streamer-state) OBS is chosen on this box"
    assert box.row("streamer-share").startswith("FAIL")    # the fake made no folder
    (box.home / ".config/streamer/engine.env").chmod(0o644)
    (box.home / ".config/systemd/user/strih-obs.service.d/30-streamer.conf").unlink()
    (box.home / ".config/systemd/user/streamer.target.wants/streamer-out.service").unlink()
    (box.home / ".local/lib/streamer/bin/streamer-engine").write_text("another")
    (box.home / ".config/systemd/user/streamer.target.wants" / WINDOW).unlink()
    (box.home / ".config/systemd/user" / WINDOW).write_text("made by hand")
    row = box.row("streamer-config")
    assert row.startswith("FAIL")
    for want in ("streamer/engine.env", "strih-obs.service.d/30-streamer.conf", "streamer-out.service(not enabled)",
                 WINDOW + "(not enabled)", "systemd/user/" + WINDOW + " "):
        assert want in row
    assert box.row("streamer-release").startswith("FAIL")


RTPRIO = "etc/systemd/system/user@.service.d/streamer-rtprio.conf"


def test_only_a_unit_that_asks_gets_the_real_time_priority(box):
    """issue 1777 (streamer issue 34): the engine waited up to 28 ms for a processor beside two open pages in Chrome."""
    assert box.install().returncode == 0
    assert (box.root / RTPRIO).read_text().splitlines()[1:] == ["[Service]", "LimitRTPRIO=0:10"]
    assert box.limit.read_text() == "0 10\n"                # the manager that runs, no restart of the computer
    asked = box.asked()
    assert "daemon-reload" in asked and asked[-1] == TRY     # raised before the engine starts again
    assert box.row("streamer-priority").startswith("OK")
    box.limit.write_text("0 50\n")                          # what is there is never lowered
    assert box.install().returncode == 0
    assert box.limit.read_text() == "0 50\n" and "daemon-reload" not in box.asked()
    box.limit.write_text("0 0\n")
    assert "the computer starts" in box.row("streamer-priority") and box.row("streamer-priority").startswith("FAIL")
    (box.root / RTPRIO).unlink()
    assert box.row("streamer-priority").startswith("FAIL")


def test_setup_installs_it_and_verify_grades_it():
    setup, verify = ((REPO / "scripts" / n).read_text() for n in ("setup-strih.sh", "verify-strih.sh"))
    assert setup.index("\nstrih_vswitcher_install ") < setup.index("\nstream_streamer_install ") < setup.index("step 17 ")
    assert "\nstream_streamer_grade_report " in verify


def test_a_library_that_is_there_for_i386_too_is_not_missing(box):
    """stream-snv 30.12.2026: libgbm1 for both architectures, and verify-strih called it missing. The one of i386 alone is."""
    (box.tmp / "i386").write_text("i386 installed\n")
    assert box.install().returncode == 0
    assert not (box.tmp / "apt.log").exists()
    box.tool("dpkg-query", "echo 'i386 installed'")
    box.install()
    assert "libgbm1" in (box.tmp / "apt.log").read_text()
