"""vstack issue 51 (tracked on issue 1599) -- vdisplay as a service on a read-only camera box.

The real on-box program runs on the issue-1407 fake read-only box (stub-only PATH, one root state, the box's
filesystem under VDISPLAY_INSTALL_ROOT); the real grader grades what the real gather prints; the real CLI
runs in a scratch tree whose facts declare the box, with a fake ssh, a fake OBS read and a lease of its own.
No test reaches a box, the rig lease or an OBS.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import ro_window_fakes_1407 as fk
import vdisplay_install_fakes_1598 as V

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import mediabox_manifest as mm  # noqa: E402

LIB = SCRIPTS / "lib" / "vdisplay-cambox.sh"
OWNER_LIB = SCRIPTS / "lib" / "display-owner.sh"
CAMS = [f"cam{n}" for n in range(1, 8)]
BIN = "usr/local/bin/vdisplay"
UNIT = "etc/systemd/system/vdisplay.service"
DROPIN = "etc/systemd/system/vdisplay.service.d/camera-box-cambox.conf"
CONFIG = "etc/vstack/vdisplay.json"
OWNER = "etc/systemd/system/vcapture.service.d/zzz-vdisplay-owns-hdmi.conf"
FILES = (BIN, UNIT, DROPIN, CONFIG, OWNER)
STATE_UNIT = "etc/systemd/system/cambox-state.service"
RUN = "run/vdisplay/vdisplay.json"
TAG = V.pin_values()["VDISPLAY_RELEASE_TAG"]
BINARY = V.fake_binary(TAG[1:])
TOOLS = ("mkdir", "cmp", "cut", "ln", "touch", "setsid", "true", "rmdir", "od", "diff", "tar", "ls", "cp", "find", "stat")

# What the shared fake does not model: the main PID and its environment / threads, the runtime directory.
SYSTEMCTL = r"""#!/bin/bash
u="${!#}"; r="$BOX_ROOT"; s="$FAKE_STATE"
case " $* " in
  *" MainPID "*) [ -f "$s/active-$u" ] && cat "$s/pid-$u" 2>/dev/null || echo 0; exit 0 ;;
  *" LoadState "*" vdisplay.service "*) [ -e "$r/etc/systemd/system/$u" ] && echo loaded || echo not-found; exit 0 ;;
  *" NeedDaemonReload "*) cat "$s/needs-reload" 2>/dev/null || echo no; exit 0 ;;
esac
"$s/systemctl.real" "$@"; rc=$?
[ "$rc" = 0 ] || exit "$rc"
case "$1" in
  daemon-reload) rm -f "$s/needs-reload" ;;
  start | restart)
    n=$(($(cat "$s/pids" 2>/dev/null || echo 4000) + 1)); echo "$n" >"$s/pids"; echo "$n" >"$s/pid-$u"
    mkdir -p "$r/proc/$n/task/$n"
    case "$u" in
      vcapture.service)
        { printf 'PATH=/usr/bin\0'; [ ! -e "$r/etc/systemd/system/vcapture.service.d/zzz-vdisplay-owns-hdmi.conf" ] || [ -n "$FAKE_DEAF_CAMERA_BOX" ] || printf 'CAMERA_BOX_NO_DISPLAY=1\0'; } >"$r/proc/$n/environ"
        [ -z "$FAKE_CAMERA_BOX_DIES" ] || rm -f "$s/active-$u" ;;
      vdisplay.service)
        mkdir -p "$r/run/vdisplay"; [ -s "$r/run/vdisplay/vdisplay.json" ] || cp "$r/etc/vstack/vdisplay.json" "$r/run/vdisplay/vdisplay.json"
        printf 'Cpus_allowed_list:\t0-1\n' >"$r/proc/$n/task/$n/status" ;;
    esac ;;
esac
exit 0
"""


def _stub(box, name, body):
    p = box["stub"] / name
    p.unlink(missing_ok=True)
    p.write_text(body)
    p.chmod(0o755)


def _box(tmp_path, root="ro"):
    box = fk.make_box(tmp_path, root)
    shutil.move(box["stub"] / "systemctl", box["state"] / "systemctl.real")
    _stub(box, "systemctl", SYSTEMCTL)
    for t in TOOLS:
        (box["stub"] / t).unlink(missing_ok=True)
        (box["stub"] / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))
    _stub(box, "id", "#!/bin/bash\necho 0\n")
    _stub(box, "uname", '#!/bin/bash\n[ "$1" = -v ] && echo "#1 SMP PREEMPT_DYNAMIC" || echo x86_64\n')
    _stub(box, "hostname", "#!/bin/bash\necho cam5\n")
    _stub(box, "sleep", "#!/bin/bash\n")
    shutil.move(box["stub"] / "findmnt", box["state"] / "findmnt.real")  # issue 1602: what the state place is mounted from
    _stub(box, "findmnt", '#!/bin/bash\ncase "$*" in *FSTYPE*) cat "$FAKE_STATE/place" ;; *) exec "$FAKE_STATE/findmnt.real" "$@" ;; esac\n')
    (box["state"] / "place").write_text("ext4\n")
    _stub(box, "pgrep", '#!/bin/bash\n[ -f "$FAKE_STATE/frame-probe" ] && echo 77\n')
    _stub(box, "aplay", '#!/bin/bash\ncat "$FAKE_STATE/aplay-L"\n')
    _stub(box, "amixer", f"#!{sys.executable}\n{V._AMIXER}")
    _stub(box, "curl", '#!/bin/bash\n[ -f "$FAKE_STATE/active-vdisplay.service" ] || exit 7\n'
                       'n=$(($(cat "$FAKE_STATE/api-n" 2>/dev/null || echo 0) + 1)); echo "$n" >"$FAKE_STATE/api-n"\n'
                       'cat "$FAKE_STATE/api-$((n > 40 ? 40 : n)).json"\n')
    (box["state"] / "aplay-L").write_text(V.APLAY_L)
    (box["state"] / "eld").mkdir()
    (box["state"] / "eld" / "0-3").write_text(V.fixture_1424("eld", "benq-card0-pcm3"))
    root_dir = box["root"] = tmp_path / "root"
    for name, status, edid in (("card1-HDMI-A-1", "disconnected", ""),
                               ("card1-HDMI-A-2", "connected", V.fixture_1424("edid", "benq-hdmi0")),
                               ("card1-Writeback-1", "unknown", "")):
        d = root_dir / "sys/class/drm" / name
        d.mkdir(parents=True)
        (d / "status").write_text(status + "\n")
        (d / "edid").write_bytes(bytes.fromhex(edid))
    (root_dir / "dev/dri").mkdir(parents=True)
    (root_dir / "dev/dri/card1").write_text("")
    cpu = root_dir / "sys/devices/system/cpu"
    cpu.mkdir(parents=True)
    (cpu / "online").write_text("0-3\n")
    (cpu / "isolated").write_text("3\n")
    (root_dir / "proc/asound/card0/pcm3p").mkdir(parents=True)
    (root_dir / "proc/asound/card0/id").write_text("PCH\n")
    ndi = root_dir / "usr/lib/nstack"
    ndi.mkdir(parents=True)
    (ndi / "libnstack.so").write_text("fake\n")
    st = box["state"]
    (st / "active-avahi-daemon.service").write_text("active\n")
    (st / "active-vcapture.service").write_text("active\n")
    (st / "pid-vcapture.service").write_text("3000\n")
    (root_dir / "proc/3000").mkdir()
    (root_dir / "proc/3000/environ").write_bytes(b"PATH=/usr/bin\0")
    _api(box)
    return box


def _api(box, **kw):
    (box["state"] / "api-n").unlink(missing_ok=True)
    kw.setdefault("sound", "off")
    for n in range(1, 41):  # the counters move on every read
        (box["state"] / f"api-{n}.json").write_text(json.dumps(V.status(n, key="HDMI-A-2", **kw)))


def _sh(script, *args, env=None, lib=LIB):
    e = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8", **(env or {})}
    return subprocess.run(["bash", "-c", f'set -euo pipefail; . "{lib}"\n' + script, "h", *map(str, args)],
                          capture_output=True, text=True, env=e, timeout=60)


def _run(box, text, **fake):
    return fk.run_text(box, text, strict="", VDISPLAY_INSTALL_ROOT=str(box["root"]), BOX_ROOT=str(box["root"]),
                       TMPDIR=str(box["state"]), **fake)


def _stage(tmp_path, binary=BINARY):
    d = tmp_path / f"stage-{len(list(tmp_path.glob('stage-*')))}"
    d.mkdir()
    (d / "vdisplay").write_text(binary)
    (d / "vdisplay").chmod(0o755)
    shutil.copy(V.FIX / "vdisplay.service", d / "vdisplay.service")
    return d


def _on(tmp_path, box, conn="auto", audio="off", binary=BINARY, source=V.SOURCE, **fake):
    r = _sh('vdisplay_cambox_program on "$1" "$2" "$3" "$4" full "$5"', _stage(tmp_path, binary), conn, source, audio, TAG)
    assert r.returncode == 0, r.stderr
    return _run(box, r.stdout, **fake)


def _off(box, **fake):
    r = _sh("vdisplay_cambox_program off")
    assert r.returncode == 0, r.stderr
    return _run(box, r.stdout, **fake)


def _tree(box):
    return {str(p.relative_to(box["root"])): p.read_bytes() for p in sorted(box["root"].rglob("*"))
            if p.is_file() and not str(p.relative_to(box["root"])).startswith(("proc/", "run/"))}


def _dirs(box):
    return {str(p.relative_to(box["root"])) for p in (box["root"] / "etc").rglob("*") if p.is_dir()}


def _installed(tmp_path, **kw):
    box = _box(tmp_path)
    r = _on(tmp_path, box, **kw)
    assert r.returncode == 0, r.stdout + r.stderr
    (box["state"] / "log").write_text("")
    return box


# --- the install --------------------------------------------------------------------------------------------

def test_one_window_then_camera_box_gives_the_hdmi_up_then_vdisplay_starts(tmp_path):
    box = _box(tmp_path)
    r = _on(tmp_path, box)
    assert r.returncode == 0, r.stdout + r.stderr
    log = fk.log(box)
    rw, ro = fk.index(log, "mount -o remount,rw"), fk.index(log, "mount -o remount,ro")
    reload_, cam, vd = (fk.index(log, f"systemctl {x}") for x in
                        ("daemon-reload", "restart vcapture.service", "start vdisplay.service"))
    assert rw < fk.index(log, "systemctl enable vdisplay.service") < ro < reload_ < cam < vd
    assert sum("remount,rw" in x for x in log) == 1 and fk.root(box) == "ro" and fk.starts_on_rw(log) == []
    root = box["root"]
    assert (root / BIN).read_text() == BINARY and (root / BIN).stat().st_mode & 0o777 == 0o755
    assert (root / UNIT).read_bytes() == (V.FIX / "vdisplay.service").read_bytes()
    assert "RESOLVED connector=HDMI-A-2 pcm=off card=/dev/dri/card1 cpus=0,1" in r.stdout
    cfg = json.loads((root / CONFIG).read_text())
    assert cfg["cpus"] == [0, 1] and list(cfg["screens"]) == ["HDMI-A-2"]
    assert cfg["screens"]["HDMI-A-2"]["audio"]["source"] == "off"
    assert cfg["screens"]["HDMI-A-2"]["output"]["card"] == "auto", "a card's number changes from boot to boot"
    assert [p.name for p in root.rglob("*.new")] == []


def test_the_unit_drop_in_writes_only_to_run_and_stays_off_the_capture_cores(tmp_path):
    box = _installed(tmp_path)
    lines = (box["root"] / DROPIN).read_text().splitlines()
    assert lines.index("CPUAffinity=") + 1 == lines.index("CPUAffinity=0 1")
    for reset in ("ConfigurationDirectory=", "StateDirectory=", "ReadWritePaths=", "ExecStart="):
        assert reset in lines, "a list setting is reset before ours"
    assert "ReadWritePaths=/dev /run /var/lib/private" in lines and "RuntimeDirectory=vdisplay" in lines
    assert "RuntimeDirectoryPreserve=yes" in lines, "a saved setting survives a service restart"
    start = [x for x in lines if x.startswith("ExecStart=/")]
    assert start == ["ExecStart=/usr/local/bin/vdisplay --config /run/vdisplay/vdisplay.json --listen 0.0.0.0:8790 "
                     "--usage /run/vdisplay/ui-usage.json --state /var/lib/private/vdisplay/state.json"]
    # the seed: a missing run copy is made from the declared config, an existing one is kept
    pre = next(x for x in lines if x.startswith("ExecStartPre=")).removeprefix("ExecStartPre=")
    cmd = re.fullmatch(r"/bin/sh -c '([^']*)'", pre).group(1)
    sand = tmp_path / "seed"
    (sand / "run/vdisplay").mkdir(parents=True)
    (sand / "etc/vstack").mkdir(parents=True)
    (sand / CONFIG).write_text("declared\n")
    cmd = cmd.replace("/run/", f"{sand}/run/").replace("/etc/", f"{sand}/etc/")
    subprocess.run(["sh", "-c", cmd], check=True)
    assert (sand / RUN).read_text() == "declared\n"
    (sand / RUN).write_text("saved\n")
    subprocess.run(["sh", "-c", cmd], check=True)
    assert (sand / RUN).read_text() == "saved\n" and len(list((sand / "run/vdisplay").iterdir())) == 1


def test_its_on_off_lives_on_the_persistent_partition(tmp_path):
    """Issue 1602: /var/lib/vdisplay is on the read-only root, so a PUT /api/state there fails: no off at all."""
    box = _box(tmp_path)
    assert _on(tmp_path, box).returncode == 0
    lines = (box["root"] / DROPIN).read_text().splitlines()
    unit = lines[lines.index("[Unit]"):lines.index("[Service]")]
    assert "Wants=cambox-state.service" in unit and "After=cambox-state.service" in unit
    assert "ExecStartPre=/bin/mkdir -p -m 0700 /var/lib/private/vdisplay" in lines
    want = _sh("cambox_state_unit_content", lib=REPO / "scripts/lib/cambox-state.sh").stdout
    assert (box["root"] / STATE_UNIT).read_text() == want + "\n"
    assert (box["root"] / "var/lib/private").stat().st_mode & 0o777 == 0o700
    # root's StateDirectory= would undo a link into private/, so vdisplay gets none
    assert not (box["root"] / "var/lib/vdisplay").is_symlink()


def test_a_missing_state_place_is_repaired_by_the_next_apply(tmp_path):
    box = _installed(tmp_path)
    (box["root"] / STATE_UNIT).unlink()
    r = _on(tmp_path, box)
    assert r.returncode == 0 and "changed=cambox-state" in r.stdout, r.stdout + r.stderr
    assert (box["root"] / STATE_UNIT).exists() and fk.root(box) == "ro"
    log = fk.log(box)
    assert fk.index(log, "systemctl stop vdisplay") < fk.index(log, "systemctl daemon-reload") < fk.index(log, "systemctl start vdisplay")


def test_taking_vdisplay_off_the_box_forgets_its_saved_off(tmp_path):
    box = _installed(tmp_path)
    other = box["root"] / "var/lib/private/cambox-tally/state.json"
    for p in (box["root"] / "var/lib/private/vdisplay/state.json", other):
        p.parent.mkdir(parents=True)
        p.write_text('{"state":"off"}')
    assert _off(box).returncode == 0
    assert not (box["root"] / "var/lib/private/vdisplay").exists() and other.exists()


def test_a_second_apply_changes_nothing(tmp_path):
    box = _installed(tmp_path)
    r = _on(tmp_path, box)
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert not [x for x in fk.log(box) if x.startswith(("mount", "systemctl stop", "systemctl enable", "systemctl daemon"))]
    assert fk.starts(fk.log(box)) == []


def test_a_new_binary_stops_vdisplay_first_and_never_restarts_the_capture(tmp_path):
    box = _installed(tmp_path)
    (box["root"] / BIN).write_text("old\n")
    r = _on(tmp_path, box)
    assert "RESULT-BOX: changed=vdisplay\n" in r.stdout, r.stdout + r.stderr
    log = fk.log(box)
    assert fk.index(log, "systemctl stop vdisplay.service") < fk.index(log, "mount -o remount,rw")
    assert not [x for x in log if "restart vcapture" in x], "its process has no display already"


def test_audio_auto_is_the_connectors_own_hdmi_pcm(tmp_path):
    box = _box(tmp_path)
    r = _on(tmp_path, box, conn="HDMI-A-2", audio="auto")
    assert r.returncode == 0 and "pcm=hdmi:CARD=PCH,DEV=0" in r.stdout, r.stdout + r.stderr
    a = json.loads((box["root"] / CONFIG).read_text())["screens"]["HDMI-A-2"]["audio"]
    assert a["source"] == "ndi" and a["pcm"] == "hdmi:CARD=PCH,DEV=0"


WALL = "wall 40: RESOLUME-SNV (Arena - out1); RESOLUME-SNV (Arena - out2)"


def test_a_wall_shows_one_source_per_port_in_the_ports_order(tmp_path):
    """dcontroller issue 464: the wall's screens hang on cam3, each with its own picture of Arena, all in step."""
    box = _box(tmp_path)
    (box["root"] / "sys/class/drm/card1-HDMI-A-1/status").write_text("connected\n")
    r = _on(tmp_path, box, conn="HDMI-A-2,HDMI-A-1", source=WALL, audio="off")
    assert r.returncode == 0, r.stdout + r.stderr
    screens = json.loads((box["root"] / CONFIG).read_text())["screens"]
    assert {p: x["video"]["ndi_source"] for p, x in screens.items()} == {
        "HDMI-A-2": "RESOLUME-SNV (Arena - out1)", "HDMI-A-1": "RESOLUME-SNV (Arena - out2)"}
    assert {(x["video"]["wall_reserve_ms"], x["audio"]["source"]) for x in screens.values()} == {(40, "off")}
    assert {x["output"]["mode"] for x in screens.values()} == {"1920x1080@60"}
    assert "NSTACK_DIR=/usr/lib/nstack" in (box["root"] / DROPIN).read_text(), "the library vcapture has there"


PARTS = "wall 60: SONGS-SNV (Arena - bridge) @860x360+0+0; SONGS-SNV (Arena - bridge) @860x360+860+0"


def test_a_wall_can_cut_one_source_into_parts(tmp_path):
    """The owner's idea of 31.12.2026: one picture of the whole composition, each screen shows its third."""
    import argparse
    import vdisplay_cambox_grade as g
    r = _sh('vdisplay_wall_ok "$1" HDMI-A-1,HDMI-A-2 && vdisplay_config_json HDMI-A-1,HDMI-A-2 "$1" off auto 0,1 full', PARTS)
    assert r.returncode == 0, r.stderr
    cfg = json.loads(r.stdout)
    assert [(x["video"]["ndi_source"], x["video"]["part"], x["video"]["wall_reserve_ms"]) for x in cfg["screens"].values()] == [
        ("SONGS-SNV (Arena - bridge)", "860x360+0+0", 60), ("SONGS-SNV (Arena - bridge)", "860x360+860+0", 60)]
    a = argparse.Namespace(source=PARTS, ports="HDMI-A-1,HDMI-A-2", bandwidth="full", sound="off")
    assert g.config_faults(cfg, a, {0, 1}) == []
    cfg["screens"]["HDMI-A-2"]["video"]["part"] = "860x360+0+0"
    assert ["part" in t for t in g.config_faults(cfg, a, {0, 1})] == [True]
    cfg["screens"]["HDMI-A-2"]["video"]["part"] = "860x360+860+0"
    cfg["screens"]["HDMI-A-2"]["output"]["card"] = "/dev/dri/card0"
    assert ["card" in t for t in g.config_faults(cfg, a, {0, 1})] == [True], "dark after the next boot"
    assert _sh('vdisplay_wall_ok "$1" HDMI-A-1,HDMI-A-2', PARTS.replace("860x360+0+0", "860x360")).returncode == 1


def test_the_read_back_asks_each_screen_of_a_wall_for_its_own_source():
    r = _sh('vdisplay_readback() { echo "$2 <- $3 $4"; }; _vdc_print_rows() { :; }; curl() { return 7; }; DIAL=x LOCAL_TMP=/nonexistent; '
            '_vdc_readback root cam3 1 "$1"', f"HDMI-A-2,HDMI-A-1|{WALL}|off|housekeeping|full")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["HDMI-A-2 <- RESOLUME-SNV (Arena - out1) off", "HDMI-A-1 <- RESOLUME-SNV (Arena - out2) off"]


def test_one_source_may_go_to_several_ports_with_the_sound_on_the_first(tmp_path):
    box = _box(tmp_path)
    (box["root"] / "sys/class/drm/card1-HDMI-A-1/status").write_text("connected\n")
    r = _on(tmp_path, box, conn="HDMI-A-2,HDMI-A-1", audio="hdmi:CARD=PCH,DEV=0")
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = json.loads((box["root"] / CONFIG).read_text())
    assert list(cfg["screens"]) == ["HDMI-A-1", "HDMI-A-2"], "vdisplay's own key order"
    assert {x["video"]["ndi_source"] for x in cfg["screens"].values()} == {V.SOURCE}
    assert [x["audio"]["source"] for x in cfg["screens"].values()] == ["off", "ndi"], "one sound, the first port named"


def test_a_setting_saved_over_the_api_is_replaced_by_the_declared_one_and_named(tmp_path):
    box = _installed(tmp_path)
    saved = (box["root"] / CONFIG).read_text().replace("2ME PGM", "interkom")
    (box["root"] / RUN).write_text(saved)
    r = _on(tmp_path, box)
    assert r.returncode == 0 and "changed=saved-config" in r.stdout and "interkom" in r.stdout, r.stdout + r.stderr
    assert (box["root"] / RUN).read_text() == (box["root"] / CONFIG).read_text()
    log = fk.log(box)
    assert not [x for x in log if x.startswith("mount")], "/run needs no window"
    assert fk.index(log, "systemctl stop vdisplay") < fk.index(log, "systemctl start vdisplay")


# --- refusals: nothing written, no window, nothing restarted ------------------------------------------------

def _flag(name):
    return lambda b: (b["state"] / name).write_text("x\n")


def _file(rel, text):
    return lambda b: (b["root"] / rel).write_text(text)


@pytest.mark.parametrize("break_it,kw,want", [
    (_flag("enabled-cam2-painter.service"), {}, "cam2-painter"),
    (_flag("active-cam2-painter.service"), {}, "cam2-painter"),
    (_flag("frame-probe"), {}, "frame-probe"),
    (lambda b: (b["state"] / "active-vcapture.service").unlink(), {}, "vcapture.service"),
    (lambda b: (b["state"] / "active-avahi-daemon.service").unlink(), {}, "avahi"),
    (lambda b: (b["state"] / "root").write_text("rw\n"), {}, "read-only"),
    (_file("sys/devices/system/cpu/isolated", "\n"), {}, "isolated"),
    (_file("sys/class/drm/card1-HDMI-A-2/status", "disconnected\n"), {}, "no connected"),
    (_file("sys/class/drm/card1-HDMI-A-1/status", "connected\n"), {}, "more than one"),
    (lambda b: None, {"conn": "HDMI-A-3"}, "HDMI-A-3"),
    (lambda b: None, {"conn": "HDMI-A-1"}, "HDMI-A-1 of cam5 has no monitor"),
    (lambda b: None, {"conn": "HDMI-A-1,HDMI-A-2"}, "HDMI-A-1 of cam5 has no monitor"),
    (lambda b: (b["root"] / "usr/lib/nstack/libnstack.so").unlink(), {}, "libnstack.so is not on"),
    (lambda b: None, {"binary": V.fake_binary("0.0.1")}, "0.0.1"),
    (lambda b: (b["state"] / "eld/0-3").write_text(""), {"audio": "auto"}, "ELD"),
])
def test_a_refusal_changes_nothing(tmp_path, break_it, kw, want):
    box = _box(tmp_path)
    break_it(box)
    before = _tree(box)
    r = _on(tmp_path, box, **kw)
    assert r.returncode == 1 and want in r.stderr and "nothing was changed" in r.stderr, r.stdout + r.stderr
    log = fk.log(box)
    assert _tree(box) == before and not [x for x in log if x.startswith("mount")] and fk.starts(log) == []


def test_a_failed_close_starts_nothing_and_leaves_camera_box_running(tmp_path):
    box = _box(tmp_path)
    r = _on(tmp_path, box, FAKE_RO_FAIL="1")
    assert r.returncode == 1 and "root is NOT read-only" in r.stderr, r.stdout + r.stderr
    assert fk.starts(fk.log(box)) == []


def test_a_refused_window_leaves_the_old_vdisplay_running(tmp_path):
    box = _installed(tmp_path)
    (box["root"] / BIN).write_text("old\n")
    r = _on(tmp_path, box, FAKE_RW_FAIL="1")
    assert r.returncode == 1 and "nothing was changed" in r.stderr
    assert (box["state"] / "active-vdisplay.service").exists() and (box["root"] / BIN).read_text() == "old\n"


def test_a_failed_write_closes_the_window_and_starts_nothing(tmp_path):
    box = _box(tmp_path)
    (box["root"] / "etc").mkdir()
    (box["root"] / "etc/vstack").write_text("a file where the directory goes")
    r = _on(tmp_path, box)
    assert r.returncode == 1 and fk.root(box) == "ro" and fk.starts(fk.log(box)) == [], r.stdout + r.stderr


@pytest.mark.parametrize("knob", ["FAKE_DEAF_CAMERA_BOX", "FAKE_CAMERA_BOX_DIES"])
def test_vdisplay_never_starts_beside_a_camera_box_that_still_draws(tmp_path, knob):
    box = _box(tmp_path)
    r = _on(tmp_path, box, **{knob: "1"})
    assert r.returncode == 1 and "vdisplay was not started" in r.stderr, r.stdout + r.stderr
    assert not (box["state"] / "active-vdisplay.service").exists()


def test_a_run_that_died_after_its_window_is_finished_by_the_next_one(tmp_path):
    box = _installed(tmp_path)
    (box["state"] / "active-vdisplay.service").unlink()
    (box["state"] / "needs-reload").write_text("yes\n")
    (box["root"] / "proc" / (box["state"] / "pid-vcapture.service").read_text().strip() / "environ").write_bytes(b"A=1\0")
    r = _on(tmp_path, box)
    assert r.returncode == 0 and "changed=none" not in r.stdout, r.stdout + r.stderr
    log = fk.log(box)
    assert fk.index(log, "systemctl daemon-reload") < fk.index(log, "systemctl restart vcapture") < fk.index(log, "systemctl start vdisplay")
    assert not [x for x in log if x.startswith("mount")]


# --- switching back -----------------------------------------------------------------------------------------

def test_switching_back_restores_the_box_exactly(tmp_path):
    box = _box(tmp_path)
    before = _tree(box)
    (box["root"] / "etc/systemd/system").mkdir(parents=True)
    dirs = _dirs(box)
    assert _on(tmp_path, box).returncode == 0
    (box["state"] / "log").write_text("")
    r = _off(box)
    assert r.returncode == 0, r.stdout + r.stderr
    left = _tree(box)
    assert left.pop(STATE_UNIT), "the state place is shared with the other services: it stays (issue 1602)"
    assert left == before and _dirs(box) == dirs and not (box["root"] / "run/vdisplay").exists()
    log = fk.log(box)
    stop, rw = fk.index(log, "systemctl stop vdisplay.service"), fk.index(log, "mount -o remount,rw")
    dis, ro = fk.index(log, "systemctl disable vdisplay.service"), fk.index(log, "mount -o remount,ro")
    assert stop < rw < dis < ro < fk.index(log, "systemctl daemon-reload") < fk.index(log, "systemctl restart vcapture")
    assert fk.root(box) == "ro" and fk.starts_on_rw(log) == []
    pid = (box["state"] / "pid-vcapture.service").read_text().strip()
    assert b"NO_DISPLAY" not in (box["root"] / "proc" / pid / "environ").read_bytes(), "the preview is back"
    (box["state"] / "log").write_text("")
    r = _off(box)
    assert r.returncode == 0 and "changed=none" in r.stdout and fk.starts(fk.log(box)) == []


def test_a_switch_back_that_died_before_the_restart_is_finished(tmp_path):
    box = _installed(tmp_path)
    r = _off(box, FAKE_DAEMON_RELOAD_RC="1")
    assert r.returncode == 1 and not (box["root"] / OWNER).exists()
    r = _off(box)
    assert r.returncode == 0 and "changed=" in r.stdout and "changed=none" not in r.stdout, r.stdout + r.stderr
    assert [x for x in fk.log(box) if "restart vcapture" in x]


def test_a_box_that_never_had_vdisplay_is_not_touched(tmp_path):
    box = _box(tmp_path)
    before = _tree(box)
    r = _off(box)
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    log = fk.log(box)
    assert _tree(box) == before and fk.starts(log) == []
    assert not [x for x in log if x.startswith(("mount", "systemctl stop", "systemctl disable", "systemctl daemon"))]


# --- the ssh goes away in the middle ------------------------------------------------------------------------

# Holds the box's program at one command until the test took its reader away (or signalled it).
GATE = ('if [ "$FAKE_GATE" = "%s" ] && [ ! -e "$FAKE_STATE/go" ]; then\n  touch "$FAKE_STATE/at-gate"\n'
        '  for _ in $(seq 500); do [ ! -e "$FAKE_STATE/go" ] || break; %s 0.02; done\nfi\n')


def _cut(box, program, at, how):
    """Runs PROGRAM; at the gate AT its reader goes (`pipe`) or its bash gets a signal. -> the return code."""
    real_sleep = shutil.which("sleep", path="/usr/bin:/bin")
    for name in ("seq",):
        if not (box["stub"] / name).exists():
            (box["stub"] / name).symlink_to(shutil.which(name, path="/usr/bin:/bin"))
    if not (box["state"] / "mount.real").exists():
        shutil.move(box["stub"] / "mount", box["state"] / "mount.real")
    _stub(box, "mount", '#!/bin/bash\n"$FAKE_STATE/mount.real" "$@" || exit $?\ncase "$*" in *remount,rw*) ;; *) exit 0 ;; esac\n'
          + GATE % ("window", real_sleep) + "exit 0\n")
    _stub(box, "systemctl", SYSTEMCTL.replace('case "$1" in\n', GATE.replace('if [', 'if [ "$1 $2" = "restart vcapture.service" ] && [', 1)
          % ("restart", real_sleep) + 'case "$1" in enable | disable) echo "symlink of $2" >&2 ;; esac\ncase "$1" in\n', 1))
    (box["state"] / "go").unlink(missing_ok=True)
    (box["state"] / "at-gate").unlink(missing_ok=True)
    env = fk.box_env(box, VDISPLAY_INSTALL_ROOT=str(box["root"]), BOX_ROOT=str(box["root"]), TMPDIR=str(box["state"]), FAKE_GATE=at)
    rd, wr = os.pipe()
    p = subprocess.Popen(["/bin/bash", "-c", program], env=env, stdin=subprocess.DEVNULL, stdout=wr, stderr=wr)
    os.close(wr)
    end = time.monotonic() + 20
    while not (box["state"] / "at-gate").exists():
        assert p.poll() is None and time.monotonic() < end, os.read(rd, 65536)
        time.sleep(0.01)
    if how != "pipe":
        p.send_signal(getattr(signal, how))
    os.close(rd)
    (box["state"] / "go").write_text("")
    return p.wait(timeout=30)


def _owners(box):
    """The programs that draw on the HDMI now."""
    pid = (box["state"] / "pid-vcapture.service").read_text().strip()
    cam = (box["state"] / "active-vcapture.service").exists() \
        and b"CAMERA_BOX_NO_DISPLAY=" not in (box["root"] / "proc" / pid / "environ").read_bytes()
    return ["camera-box"] * cam + ["vdisplay"] * (box["state"] / "active-vdisplay.service").exists()


@pytest.mark.parametrize("how", ["pipe", "SIGHUP", "SIGTERM"])
@pytest.mark.parametrize("mode,at", [("on", "window"), ("on", "restart"), ("update", "window"), ("off", "window"), ("off", "restart")])
def test_a_lost_ssh_never_leaves_the_window_open_or_the_hdmi_without_one_owner(tmp_path, mode, at, how):
    box = _box(tmp_path) if mode == "on" else _installed(tmp_path)
    if mode == "update":  # camera-box is dark already: a vdisplay left stopped is a dark HDMI
        (box["root"] / BIN).write_text("old\n")
    program = (_sh("vdisplay_cambox_program off") if mode == "off" else
               _sh('vdisplay_cambox_program on "$1" auto "$2" off full "$3"', _stage(tmp_path), V.SOURCE, TAG)).stdout
    _cut(box, program, at, how)
    assert fk.root(box) == "ro", fk.log(box)
    assert len(_owners(box)) == 1, (_owners(box), fk.log(box))
    assert fk.starts_on_rw(fk.log(box)) == []
    r = _off(box) if mode == "off" else _on(tmp_path, box)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _owners(box) == ["camera-box" if mode == "off" else "vdisplay"]


@pytest.mark.parametrize("mode", ["on", "off"])
def test_a_failed_step_in_the_window_still_leaves_one_owner(tmp_path, mode):
    box = _installed(tmp_path)
    if mode == "on":
        (box["root"] / BIN).write_text("old\n")
    _stub(box, "mv" if mode == "on" else "rm", "#!/bin/bash\nexit 1\n")
    r = _on(tmp_path, box) if mode == "on" else _off(box)
    assert r.returncode == 1 and fk.root(box) == "ro", r.stdout + r.stderr
    assert _owners(box) == ["vdisplay"], "its files are still there"


# --- the declarations ---------------------------------------------------------------------------------------

def test_only_cam3_is_switched_on_and_every_camera_box_has_a_row():
    _, boxes = mm.load_facts(SCRIPTS)
    # the wall of the hall in SNV hangs on cam3 (owner 31.12.2026, dcontroller issue 464)
    assert [b for b in CAMS if "vdisplay" in boxes[b]["services"]] == ["cam3"]
    for name in CAMS + [b for b in boxes if "vdisplay" in boxes[b]["services"]]:
        r = _sh('vdisplay_screen_row "$1" "$2"', REPO, name)
        assert r.returncode == 0, r.stderr
        conn, src, audio, cpus, bw = r.stdout.rstrip("\n").split("|")
        venue = {"snv": "STRIH-SNV (2ME PGM)", "pp": "STRIH-PP (2ME PGM)"}[boxes[name]["venue"]]
        wall = "wall 60: " + "; ".join(f"SONGS-SNV (Arena - bridge) @860x360+{x}+0" for x in (0, 860, 1720))
        assert src == (wall if name == "cam3" else venue) and bw == "full"
        assert (cpus == "housekeeping") == (name in CAMS)
        # owner 18.12.2026 (vstack#51): besiedka's sound comes over NDI on its HDMI PCM, no dlisten any more
        assert name in CAMS or (conn, audio) == ("HDMI-A-1", "plughw:CARD=PCH,DEV=3"), "besiedka plays the NDI sound"


@pytest.mark.parametrize("rows,want", [
    ("", "no row"), ("cam5 | auto | STRIH-SNV (2ME PGM) | off | housekeeping | full\n" * 2, "more than one row"),
    ("cam5 | HDMI-A-1 | STRIH-SNV (2ME PGM) | off | housekeeping | full\n"
     "cam5 | HDMI-A-2 | CAM5 (usb) | off | housekeeping | full\n", "fps backoff"),
    ("cam5 | HDMI-A-1,HDMI-A-1 | STRIH-SNV (2ME PGM) | off | housekeeping | full\n", "connector"),
    ("cam5 | auto,HDMI-A-1 | STRIH-SNV (2ME PGM) | off | housekeeping | full\n", "connector"),
    ("cam5 | auto | STRIH-SNV (2ME PGM) | off | housekeeping\n", "6 fields"),
    ("cam5 | auto | STRIH-SNV | off | housekeeping | full\n", "source"),
    ("cam5 | auto | STRIH-SNV (2ME PGM) | hw:CARD=HID,DEV=0 | housekeeping | full\n", "sound"),
    ("cam5 | auto | STRIH-SNV (2ME PGM) | off | 0,3 | full\n", "housekeeping"),
    ("cam5 | auto | STRIH-SNV (2ME PGM) | off | housekeeping | half\n", "bandwidth"),
    (f"cam5 | auto | {WALL} | off | housekeeping | full\n", "no wall"),
    (f"cam5 | HDMI-A-1 | {WALL} | off | housekeeping | full\n", "no wall"),
    (f"cam5 | HDMI-A-1,HDMI-A-2,HDMI-A-3 | {WALL} | off | housekeeping | full\n", "no wall"),
    (f"cam5 | HDMI-A-1,HDMI-A-2 | {WALL.replace('40', '101')} | off | housekeeping | full\n", "no wall"),
    (f"cam5 | HDMI-A-1,HDMI-A-2 | {WALL.replace('RESOLUME-SNV (Arena - out2)', 'out2')} | off | housekeeping | full\n", "no wall"),
    (f"cam5 | HDMI-A-1,HDMI-A-2 | {WALL} | auto | housekeeping | full\n", "sound"),
])
def test_a_bad_row_is_refused_by_name(tmp_path, rows, want):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/vdisplay-screens.txt").write_text(rows)
    r = _sh('vdisplay_cambox_settings "$1" cam5', tmp_path)
    assert r.returncode == 1 and want in r.stderr, r.stdout + r.stderr


def test_a_wall_row_is_accepted(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/vdisplay-screens.txt").write_text(f"cam5 | HDMI-A-1,HDMI-A-2 | {WALL} | off | housekeeping | full\n")
    r = _sh('vdisplay_cambox_settings "$1" cam5', tmp_path)
    assert r.returncode == 0 and r.stdout == f"HDMI-A-1,HDMI-A-2|{WALL}|off|housekeeping|full\n", r.stderr


def test_the_grader_holds_each_screen_of_a_wall_to_its_own_source():
    import argparse
    import vdisplay_cambox_grade as g
    a = argparse.Namespace(source=WALL, ports="HDMI-A-1,HDMI-A-2", bandwidth="full", sound="off")

    def cfg(one, two, ms=40):
        def screen(src):
            return {"video": {"ndi_source": src, "bandwidth": "full", "wall_reserve_ms": ms}, "audio": {"source": "off"}}
        return {"cpus": [0, 1], "screens": {"HDMI-A-1": screen(one), "HDMI-A-2": screen(two)}}
    out1, out2 = "RESOLUME-SNV (Arena - out1)", "RESOLUME-SNV (Arena - out2)"
    assert g.config_faults(cfg(out1, out2), a, {0, 1}) == []
    assert len(g.config_faults(cfg(out2, out1), a, {0, 1})) == 2
    assert all("wall_reserve_ms" in t for t in g.config_faults(cfg(out1, out2, None), a, {0, 1})) and g.config_faults(cfg(out1, out2, None), a, {0, 1})
    run = {"RUNCONFIG": json.dumps(cfg(out1, out2)), "API2": ""}
    a.version, a.want_picture = "1", False
    assert not [t for _, t in g.running(run, a, cfg(out1, out2)) if "NDI sources" in t]


def _facts(tmp_path, *on):
    d = tmp_path / "mediabox-boxes"
    shutil.copytree(SCRIPTS / "mediabox-boxes", d)
    for name in on:
        p = d / f"{name}.env"
        p.write_text(re.sub(r"^(MEDIABOX_SERVICES=.*)$", r"\1 vdisplay", p.read_text(), flags=re.M))
    return d


def test_one_owner_per_box(tmp_path):
    d = _facts(tmp_path, "cam5", "cam2")
    for name, real, switched in (("cam5", "camera-box", "vdisplay"), ("cam2", "rig", "vdisplay"),
                                 ("cam1", "camera-box", "camera-box")):
        assert _sh('display_owner "$1"', name, lib=OWNER_LIB).stdout.strip() == real
        assert _sh('display_owner "$1"', name, lib=OWNER_LIB, env={"DISPLAY_OWNER_FACTS": str(d)}).stdout.strip() == switched
    r = _sh("display_owner cam99", lib=OWNER_LIB)
    assert r.returncode != 0 and "cam99" in r.stderr


def test_the_owner_drop_in_wins_over_every_other_camera_box_drop_in():
    r = _sh('printf "%s\\n" "$DISPLAY_OWNER_DROPIN"; display_owner_dropin_text', lib=OWNER_LIB)
    path, *text = r.stdout.splitlines()
    assert path == "/" + OWNER
    names = set(re.findall(r"vcapture\.service\.d/([\w.-]+\.conf)", "".join(
        p.read_text() for p in SCRIPTS.rglob("*.sh") if p.name != "display-owner.sh")))
    assert "zz-event-program-display.conf" in names
    assert all(n <= Path(OWNER).name for n in names), names
    # EVENT's drop-in unsets the variable: the list is reset first, then the opt-out is set
    assert [x for x in text if not x.startswith("#")] == ["[Service]", "UnsetEnvironment=", "Environment=CAMERA_BOX_NO_DISPLAY=1"]


def test_the_rig_test_mode_refuses_while_cam2_is_vdisplays(tmp_path):
    lib = SCRIPTS / "lib/rig-test-feed.sh"
    assert _sh("rig_test_feed_display_precheck", lib=lib).returncode == 0
    r = _sh("rig_test_feed_display_precheck", lib=lib, env={"DISPLAY_OWNER_FACTS": str(_facts(tmp_path, "cam2"))})
    assert r.returncode == 1 and "cam2" in r.stderr and "before any change" in r.stderr, r.stderr
    s = (SCRIPTS / "rig-mode.sh").read_text()
    body = s[s.index("\ndo_test() {"):]
    assert body.index("rig_test_feed_display_precheck || exit 1") < body.index('\n  rig_heartbeat_write "rig-mode:test"')


def test_the_rig_test_mode_also_refuses_on_a_cam2_that_still_carries_the_drop_in(tmp_path):
    lib, box = SCRIPTS / "lib/rig-test-feed.sh", _box(tmp_path)
    owner = box["root"] / OWNER
    env = {"DISPLAY_OWNER_DROPIN": str(owner)}
    text = _sh("rig_test_feed_display_gate_cmds", lib=lib, env=env).stdout
    assert fk.run_text(box, text).returncode == 0
    owner.parent.mkdir(parents=True)
    owner.write_text("x")
    r = fk.run_text(box, text + "echo NEXT")
    assert r.returncode == 1 and "NEXT" not in r.stdout and "vdisplay" in r.stderr


# --- the grades ---------------------------------------------------------------------------------------------

def _tree_with(tmp_path, *on):
    """A repo tree whose facts declare vdisplay on ON (scripts/ = links to the real files)."""
    t = tmp_path / "tree" / "scripts"
    t.mkdir(parents=True)
    for e in SCRIPTS.iterdir():
        if e.name not in ("mediabox-boxes", "obs_phase2.py", "vdisplay-release.pin"):
            (t / e.name).symlink_to(e)
    shutil.move(_facts(tmp_path, *on), t / "mediabox-boxes")
    (t / "vdisplay-release.pin").write_text(f"VDISPLAY_RELEASE_TAG={TAG}\nVDISPLAY_BINARY_SHA256={V.sha256(BINARY)}\n"
                                            f"VDISPLAY_UNIT_SHA256={V.pin_values()['VDISPLAY_UNIT_SHA256']}\n")
    return t.parent


def _rows(tmp_path, box, name="cam5", picture="", **fake):
    tree = tmp_path / "tree"
    g = _sh('vdisplay_cambox_gather_snippet "$1"', tree)
    assert g.returncode == 0, g.stderr
    b = _run(box, g.stdout, **fake)
    assert b.returncode == 0, b.stderr
    r = _sh('vdisplay_cambox_rows "$1" "$2" "$3" "$4"', tree, name, b.stdout, picture)
    assert r.returncode == 0, r.stderr
    return [tuple(x.split("|", 1)) for x in r.stdout.splitlines()]


def _fails(rows):
    return [t for s, t in rows if s == "FAIL"]


def test_an_installed_box_grades_clean_and_the_gather_writes_nothing(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    before = _tree(box)
    rows = _rows(tmp_path, box, picture="yes")
    assert _fails(rows) == [], rows
    assert any("HDMI" in t for s, t in rows if s == "OK") and _tree(box) == before
    assert not [x for x in fk.log(box) if x.startswith("mount")] and fk.starts(fk.log(box)) == []


def _thread(cpus):
    def f(b):
        pid = (b["state"] / "pid-vdisplay.service").read_text().strip()
        d = b["root"] / "proc" / pid / "task/9999"
        d.mkdir()
        (d / "status").write_text(f"Cpus_allowed_list:\t{cpus}\n")
    return f


def _lit(b):
    pid = (b["state"] / "pid-vcapture.service").read_text().strip()
    (b["root"] / "proc" / pid / "environ").write_bytes(b"A=1\0")


@pytest.mark.parametrize("break_it,want", [
    (_thread("0-3"), "core"), (_thread("3"), "core"),
    (_lit, "camera-box"),
    (_flag("active-cam2-painter.service"), "painter"),
    (lambda b: (b["state"] / "root").write_text("rw\n"), "read-only"),
    (lambda b: (b["state"] / "active-vdisplay.service").unlink(), "running"),
    (lambda b: (b["state"] / "enabled-vdisplay.service").unlink(), "enabled"),
    (_file(BIN, "x"), "binary"), (_file(UNIT, "x"), "unit"), (_file(DROPIN, "x"), "drop-in"), (_file(OWNER, "x"), "drop-in"),
    (_file(CONFIG, "{}"), "config"),
    (lambda b: (b["state"] / "place").write_text("tmpfs\n"), "forgets an off"),
    (_file("etc/systemd/system/cambox-state.service", "x"), "state place"),
    (lambda b: _api(b, version="0.0.1"), "0.0.1"),
    (lambda b: _api(b, config_error="bad key"), "bad key"),
])
def test_each_fault_fails_by_name(tmp_path, break_it, want):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    break_it(box)
    fails = _fails(_rows(tmp_path, box))
    assert fails and want in " ".join(fails), fails


def test_a_still_picture_is_a_note_and_a_fail_only_where_asked(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    _api(box, moving=False)
    assert _fails(_rows(tmp_path, box)) == []
    _api(box, moving=False)
    assert "picture" in " ".join(_fails(_rows(tmp_path, box, picture="yes")))


def test_a_vdisplay_switched_off_is_a_note_never_a_missing_picture(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    _api(box, moving=False)
    for f in box["state"].glob("api-*.json"):
        f.write_text(json.dumps({**json.loads(f.read_text()), "state": "off"}))
    rows = _rows(tmp_path, box, picture="yes")
    assert _fails(rows) == [] and any("switched off" in t for s, t in rows if s == "NOTE"), rows


def test_a_setting_saved_over_the_api_is_a_note(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    (box["root"] / RUN).write_text((box["root"] / CONFIG).read_text().replace("2ME PGM", "interkom"))
    rows = _rows(tmp_path, box)
    assert _fails(rows) == [] and any("interkom" in t for s, t in rows if s == "NOTE"), rows


def test_a_second_source_saved_over_the_api_fails(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _installed(tmp_path)
    cfg = json.loads((box["root"] / CONFIG).read_text())
    cfg["screens"]["HDMI-A-1"] = json.loads(json.dumps(cfg["screens"]["HDMI-A-2"]))
    (box["root"] / RUN).write_text(json.dumps(cfg))
    assert not [t for t in _fails(_rows(tmp_path, box)) if "sources" in t], "the same source twice is allowed"
    cfg["screens"]["HDMI-A-1"]["video"]["ndi_source"] = "CAM5 (usb)"
    (box["root"] / RUN).write_text(json.dumps(cfg))
    assert any("2 NDI sources" in t and "capture" in t for t in _fails(_rows(tmp_path, box)))


@pytest.mark.parametrize("frames,lost,dropped,run,state", [
    (36000, 0, 0, "r", "OK"), (36000, 1, 0, "r", "NOTE"), (600, 1, 0, "r", "NOTE"), (36000, 27, 0, "r", "FAIL"),
    (36000, 0, 1, "r", "FAIL"), (0, 0, 0, "r", "FAIL"), (36000, 0, 0, "other", "FAIL")])
def test_the_capture_read_is_graded_on_the_step_between_two_reads(tmp_path, frames, lost, dropped, run, state):
    a = {"run_id": "r", "capture_frames": 100, "capture_lost": 5, "capture_dropped": 2, "capture_corrupted": 0}
    b = {**a, "run_id": run, "capture_frames": 100 + frames, "capture_lost": 5 + lost, "capture_dropped": 2 + dropped}
    for n, d in (("a", a), ("b", b)):
        (tmp_path / n).write_text(json.dumps(d))
    r = subprocess.run([sys.executable, str(SCRIPTS / "vdisplay_cambox_grade.py"), "capture", str(tmp_path / "a"), str(tmp_path / "b")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.startswith(state + "|"), r.stdout + r.stderr


def test_declared_but_missing_and_undeclared_but_present_fail_and_an_untouched_box_passes(tmp_path):
    _tree_with(tmp_path, "cam5")
    box = _box(tmp_path)
    assert "not installed" in _fails(_rows(tmp_path, box))[0]
    assert _fails(_rows(tmp_path, box, name="cam1")) == []
    assert _on(tmp_path, box).returncode == 0
    fails = _fails(_rows(tmp_path, box, name="cam1"))
    assert len(fails) == 1 and "does not declare vdisplay" in fails[0]


def test_verify_device_grades_it(tmp_path):
    s = (SCRIPTS / "verify-device.sh").read_text()
    assert len(re.findall(r"^(?:#   |  )\(bg\)", s, re.M)) == 2, "the header list and usage() both name it"
    a = s.index("# (bg) who drives the HDMI")
    assert a < s.index("# (bf) the machine service (issue 1602) -- HARD")
    body = s[a:s.index("# (bf) the machine service (issue 1602) -- HARD")]
    tree, box = _tree_with(tmp_path, "cam5"), _installed(tmp_path)
    pre = ('HERE="$1"; CAMERA_NAME=cam5; FAILS=0; ok() { echo "OK $1"; }; warn() { echo "WARN $1"; }\n'
           'fail() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }; ssh_box() { bash -c "$1"; }\n')
    env = {**fk.box_env(box), "VDISPLAY_INSTALL_ROOT": str(box["root"]), "BOX_ROOT": str(box["root"])}
    (box["stub"] / "python3").symlink_to(sys.executable)
    r = _sh(pre + body + '\necho "fails=$FAILS"', tree / "scripts", env=env)
    assert "fails=0" in r.stdout, r.stdout + r.stderr
    (box["root"] / BIN).write_text("x")
    r = _sh(pre + body + '\necho "fails=$FAILS"', tree / "scripts", env=env)
    assert "fails=1" in r.stdout and "scripts/vdisplay-install.sh --apply --box cam5" in r.stdout, r.stdout + r.stderr
    r = _sh(pre + "ssh_box() { return 255; }\n" + body + '\necho "fails=$FAILS"', tree / "scripts", env=env)
    assert "fails=1" in r.stdout and "could not read" in r.stdout, r.stdout + r.stderr


# --- the command --------------------------------------------------------------------------------------------

def _cli(tmp_path, box, *args, busy=False, **env):
    """The real CLI in the scratch tree; ssh runs on the fake box, the OBS read is a fake, the lease is local."""
    tree = tmp_path / "tree" / "scripts"
    if not tree.exists():
        _tree_with(tmp_path, "cam5")
    (tree / "obs_phase2.py").write_text(
        "import sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n" % str(tmp_path / "obs.log")
        + "print('{\"busy\": %s, \"reasons\": [], \"diagnostics\": []}')\n" % ("true" if busy else "false"))
    d = tmp_path / "dev1"
    d.mkdir(exist_ok=True)
    (d / "sshpass").write_text(
        '#!/bin/bash\nwhile [ "$#" -gt 0 ] && [[ "$1" != *@* ]]; do shift; done; [ "$#" -gt 0 ] || exit 2\necho "$1 :: ${*:2}" >>"$SSH_LOG"\nshift\n'
        '[ -z "${SSH_DOWN:-}" ] || exit 255\n'
        'exec env -i PATH="$BOX_PATH" FAKE_STATE="$FAKE_STATE" HOME=/ VDISPLAY_INSTALL_ROOT="$BOX_ROOT" BOX_ROOT="$BOX_ROOT" bash -c "$*"\n')
    (d / "gh").write_text("#!/bin/bash\nexit 1\n")
    # dev1's own reads: the release (file://) is the real curl, the box's API and dsync are fakes
    (d / "curl").write_text(
        '#!/bin/bash\nurl="${!#}"\ncase "$url" in file://*) exec /usr/bin/curl "$@" ;; esac\n'
        'while [ "$#" -gt 0 ] && [ "$1" != -o ]; do shift; done; [ "$#" -gt 0 ] || exit 2\nout="$2"\necho "$url" >>"$HTTP_LOG"\ncase "$url" in\n'
        '  *:8898/status) echo \'{"is_locked": true, "version": "1"}\' >"$out" ;;\n'
        '  *:8790/api/status) PATH="$BOX_PATH" curl >"$out" ;;\n'
        '  *:8896/video.json) n=$(($(cat "$FAKE_STATE/video-n" 2>/dev/null || echo 0) + 1)); echo "$n" >"$FAKE_STATE/video-n"\n'
        '    echo "{\\"run_id\\": \\"r\\", \\"capture_frames\\": $((n * 600)), \\"capture_lost\\": 0, \\"capture_dropped\\": 0, \\"capture_corrupted\\": 0}" >"$out" ;;\n'
        '  *:8790/api/sources) cat "$FAKE_STATE/sources.json" >"$out" ;;\n  *) exit 97 ;;\nesac\n')
    for f in d.iterdir():
        f.chmod(0o755)
    (box["state"] / "sources.json").write_text(json.dumps(V.sources(key="HDMI-A-2")))
    (box["state"] / "api-n").unlink(missing_ok=True)
    (tmp_path / "lease").mkdir(exist_ok=True)
    mirror = tmp_path / "mirror"
    if not mirror.exists():
        V.make_mirror(tmp_path, TAG, BINARY)
    e = {k: v for k, v in os.environ.items() if not k.startswith(
        ("RIG_LEASE", "STRIH_", "STREAM_", "MEDIABOX_", "VDISPLAY_", "CAM", "DANTESYNC_", "OBS_", "DISPLAY_"))}
    e.update(PATH=f"{d}:/usr/bin:/bin", BOX_PATH=str(box["stub"]), BOX_ROOT=str(box["root"]), FAKE_STATE=str(box["state"]),
             SSH_LOG=str(tmp_path / "ssh.log"), HTTP_LOG=str(tmp_path / "http.log"), TMPDIR=str(tmp_path),
             VDISPLAY_RELEASE_URL=f"file://{mirror}", VDISPLAY_READBACK_INTERVAL_S="0", VDISPLAY_READBACK_TRIES="4",
             RIG_LEASE_DIR=str(tmp_path / "lease/rig.lock"), CAMERA_BOX_RIG_HEARTBEAT=str(tmp_path / "heartbeat"),
             OBS_FLEET_RESOLVE_CMD="/bin/false", OBS_FLEET_STATUS_PROBE_CMD="/bin/false", CAM_PW="campw", **env)
    r = subprocess.run(["bash", str(tree / "vdisplay-install.sh"), *args], capture_output=True, text=True, env=e, timeout=90)
    log = tmp_path / "ssh.log"
    return r, (log.read_text() if log.exists() else "")


def test_the_plan_contacts_nothing_and_shows_the_program(tmp_path):
    r, ssh = _cli(tmp_path, _box(tmp_path), "--plan", "--box", "cam5")
    assert r.returncode == 0 and ssh == "" and not (tmp_path / "obs.log").exists(), r.stdout + r.stderr
    assert "root@10.77.9.65" in r.stdout and V.SOURCE in r.stdout and "campw" not in r.stdout
    program = r.stdout.split("----- program -----\n", 1)[1].split("----- end of program -----", 1)[0]
    assert subprocess.run(["bash", "-n"], input=program, text=True, capture_output=True).returncode == 0
    r, ssh = _cli(tmp_path, _box(tmp_path / "b2") if (tmp_path / "b2").mkdir() is None else None, "--plan", "--box", "cam1")
    assert r.returncode == 0 and "does not declare vdisplay" in r.stdout and ssh == "", r.stdout + r.stderr


def test_apply_verify_and_switch_back_through_the_command(tmp_path):
    box = _box(tmp_path)
    r, ssh = _cli(tmp_path, box, "--apply", "--box", "cam5")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESULT: vdisplay" in r.stdout and "root@10.77.9.65" in ssh and "campw" not in ssh + r.stdout
    assert "mediabox-status-deploy.sh --apply --box cam5" in r.stdout, "the box's service list needs its new line"
    assert (tmp_path / "obs.log").exists() and not (tmp_path / "lease/rig.lock").exists(), "guarded, and the lease is freed"
    r, _ = _cli(tmp_path, box, "--apply", "--box", "cam5")
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout + r.stderr
    r, _ = _cli(tmp_path, box, "--verify", "--box", "cam5", "--capture-secs", "0")
    assert r.returncode == 0 and "FAIL" not in r.stdout + r.stderr, r.stdout + r.stderr
    assert "0 of 600 captured frames lost" in r.stdout, r.stdout
    fact = tmp_path / "tree/scripts/mediabox-boxes/cam5.env"
    fact.write_text(fact.read_text().replace(" vdisplay", ""))
    r, _ = _cli(tmp_path, box, "--verify", "--box", "cam5", "--capture-secs", "0")
    assert r.returncode == 1 and "does not declare vdisplay" in r.stdout
    r, _ = _cli(tmp_path, box, "--apply", "--box", "cam5")
    assert r.returncode == 0 and not (box["root"] / OWNER).exists(), r.stdout + r.stderr
    r, _ = _cli(tmp_path, box, "--verify", "--box", "cam5", "--capture-secs", "0")
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_switched_off_vdisplay_verifies_through_the_command(tmp_path):
    box = _box(tmp_path)
    assert _cli(tmp_path, box, "--apply", "--box", "cam5")[0].returncode == 0
    _api(box, moving=False)
    for f in box["state"].glob("api-*.json"):
        f.write_text(json.dumps({**json.loads(f.read_text()), "state": "off"}))
    r, _ = _cli(tmp_path, box, "--verify", "--box", "cam5", "--capture-secs", "0")
    assert r.returncode == 0 and "switched off" in r.stdout and "FAIL" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_a_held_lease_or_a_live_broadcast_refuses_before_the_box_is_dialled(tmp_path):
    box = _box(tmp_path)
    r, ssh = _cli(tmp_path, box, "--apply", "--box", "cam5", busy=True)
    assert r.returncode == 1 and "records or streams" in r.stderr and ssh == "", r.stdout + r.stderr
    (tmp_path / "obs.log").unlink()
    lease = tmp_path / "lease/rig.lock"
    lease.mkdir(parents=True)
    (lease / "holder.json").write_text(json.dumps({
        "repo": "camera-box", "run_id": "e2e-1", "run_url": "", "job": "full-path-e2e",
        "acquired_at": "2099-01-01T00:00:00Z", "expected_release_at": "2099-01-01T01:00:00Z"}))
    (lease / "heartbeat").touch()
    r, ssh = _cli(tmp_path, box, "--apply", "--box", "cam5")
    assert r.returncode == 1 and "lease is held" in r.stderr and ssh == "" and not (tmp_path / "obs.log").exists()


def test_a_bad_download_never_reaches_the_lease_or_the_box(tmp_path):
    V.make_mirror(tmp_path, TAG, BINARY + "# tampered\n")
    r, ssh = _cli(tmp_path, _box(tmp_path), "--apply", "--box", "cam5")
    assert r.returncode == 1 and "sha256 mismatch" in r.stderr and ssh == "" and not (tmp_path / "obs.log").exists()


def test_an_unreachable_camera_box_fails_untouched(tmp_path):
    r, _ = _cli(tmp_path, _box(tmp_path), "--apply", "--box", "cam5", SSH_DOWN="1")
    assert r.returncode == 1 and "nothing was changed" in r.stderr, r.stdout + r.stderr
