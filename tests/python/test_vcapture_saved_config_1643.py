"""issue 1643 (vstack issue 126): vcapture may keep its settings, and verify-device reads which ones run.

From v1.9.25 vcapture takes its JPEG XS target over PUT :8896/api/config and saves it under /var/lib/private,
which cambox-state.service mounts. The drop-in state.conf opens that place and orders the start; the (ay) check
then reads the running config from vcapture itself, because a saved one wins over jxs.conf.
"""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
STATE = REPO / "scripts" / "lib" / "cambox-state.sh"
JXS = REPO / "scripts" / "lib" / "cambox-jxs-target.sh"
DROPIN = "etc/systemd/system/vcapture.service.d/state.conf"


def _root(tmp_path):
    root = tmp_path / "root"
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/vcapture.service").write_text("[Service]\nExecStart=/usr/local/bin/vcapture\n")
    return root


def _install(tmp_path, root):
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    log.write_text("")
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
    (stub / "systemctl").chmod(0o755)
    out = subprocess.run(["bash", "-c", f'. "{STATE}"; p="$(vcapture_state_dropin_cmds)"; exec bash -c "$p"'],
                         env={"PATH": f"{stub}:/usr/bin:/bin", "VCAPTURE_STATE_ROOT": str(root)},
                         capture_output=True, text=True)
    return out, log.read_text().splitlines()


def test_the_dropin_opens_the_state_place_and_starts_after_its_mount(tmp_path):
    root = _root(tmp_path)
    out, calls = _install(tmp_path, root)
    assert out.returncode == 0, out.stderr
    lines = (root / DROPIN).read_text().splitlines()
    assert [x for x in lines if not x.startswith("#")] == [
        "[Unit]", "Wants=cambox-state.service", "After=cambox-state.service",
        "[Service]", "ReadWritePaths=-/var/lib/private"]
    # the mounting unit and its mount point come with it: a camera without the tally or the intercom has neither
    assert (root / "etc/systemd/system/cambox-state.service").is_file() and (root / "var/lib/private").is_dir()
    assert calls == ["daemon-reload"]


def test_a_second_run_changes_nothing_and_a_box_without_vcapture_is_left_alone(tmp_path):
    root = _root(tmp_path)
    _install(tmp_path, root)
    assert _install(tmp_path, root)[1] == []
    (root / DROPIN).write_text("[Service]\n")
    assert _install(tmp_path, root)[1] == ["daemon-reload"]
    bare = tmp_path / "bare"
    (bare / "etc/systemd/system").mkdir(parents=True)
    out, calls = _install(tmp_path, bare)
    assert out.returncode == 0 and calls == [] and not (bare / DROPIN).exists()


def test_a_failed_write_fails_the_snippet(tmp_path):
    root = _root(tmp_path)
    (root / "etc/systemd/system/vcapture.service.d").write_text("not a directory")
    out, calls = _install(tmp_path, root)
    assert out.returncode != 0 and calls == []


def test_both_installers_write_it():
    setup = (REPO / "scripts" / "setup-device.sh").read_text()
    deploy = (REPO / "scripts" / "deploy-fleet.sh").read_text()
    for text in (setup, deploy):
        assert re.search(r'^\s*\.\s+"\$\w+/lib/cambox-state\.sh"', text, re.M)
        assert "$(vcapture_state_dropin_cmds)" in text
    window = deploy[deploy.index("$(vcapture_unit_migrate_cmds)"):]
    assert "$(vcapture_state_dropin_cmds)" in window[: window.index("systemctl stop vcapture")]


# --- which config runs ----------------------------------------------------------------------------------

STATUS = '{"contract":2,"app":"vcapture","config_source":"%s","config_error":%s,"links":[]}'
CONFIG = ('{\n  "version": 1,\n  "jxs": {"host": "%s", "port": 7003, "name": "%s", "resend_hold_ms": %d, '
          '"bpp_max": 8}\n}')


def _read(tmp_path, status, config):
    """The remote read of vcapture's own answer, with a stub curl (None = the page does not answer)."""
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    for name, body in (("status", status), ("config", config)):
        f = tmp_path / name
        f.unlink(missing_ok=True)
        if body is not None:
            f.write_text(body)
    (stub / "curl").write_text(f'#!/bin/sh\nfor a; do u="$a"; done\ncat "{tmp_path}/${{u##*/}}" 2>/dev/null || exit 22\n')
    (stub / "curl").chmod(0o755)
    r = subprocess.run(["bash", "-c", f'. "{JXS}"; p="$(cambox_jxs_config_remote_snippet)"; exec bash -c "$p"'],
                       env={"PATH": f"{stub}:/usr/bin:/bin"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _run(body, *args):
    return subprocess.run(["bash", "-c", f'. "{JXS}"; {body}', "t", *args], capture_output=True, text=True).stdout.strip()


def test_the_read_names_the_source_and_the_saved_target(tmp_path):
    assert _read(tmp_path, STATUS % ("saved", "null"), CONFIG % ("192.0.2.22", "strih-snv", 70)) \
        == "JXS_CONFIG=saved 192.0.2.22:7003 strih-snv 70"
    assert _read(tmp_path, STATUS % ("saved", "null"), CONFIG % ("", "", 0)) == "JXS_CONFIG=saved none none 0"
    assert _read(tmp_path, STATUS % ("drop-in", "null"), CONFIG % ("strih.lan", "strih-snv", 70)) == "JXS_CONFIG=drop-in"
    assert _read(tmp_path, STATUS % ("drop-in", '"bad port"'), CONFIG % ("x", "y", 0)) == "JXS_CONFIG=refused bad port"


def test_a_vcapture_before_1_9_25_reads_as_the_dropin(tmp_path):
    assert _read(tmp_path, '{"contract":2,"app":"vcapture"}', None) == "JXS_CONFIG=drop-in"
    assert _read(tmp_path, None, None) == "JXS_CONFIG=__UNREAD__"
    assert _read(tmp_path, STATUS % ("saved", "null"), None) == "JXS_CONFIG=__UNREAD__"


def _facts(config, live):
    return ("JXS_DROPIN_SHA=" + _run('cambox_jxs_sha strih.lan:7003 1472 70 strih-snv') + "\nJXS_LOADED_READ=1\n"
            "JXS_LOADED=strih.lan:7003\nJXS_LOADED_DGRAM=1472\nJXS_LOADED_RHOLD=70\nJXS_LOADED_RCAP="
            + _run('printf %s "$STRIH_JXS_RESEND_CAP"') + "\nJXS_RUNNING=strih.lan:7003\nJXS_RUNNING_DGRAM=1472\n"
            "JXS_RUNNING_RHOLD=70\nJXS_RUNNING_RCAP=" + _run('printf %s "$STRIH_JXS_RESEND_CAP"')
            + f"\nJXS_SEND_RESEND={live}\nJXS_RUNTIME_DROPINS=\n" + config)


ON = "resend_requests=0 resent=0 resend_missed=0 resend_capped=0 resend_fails=0"
OFF = "resend_requests=- resent=- resend_missed=- resend_capped=- resend_fails=-"


def _verdict(config, live=ON):
    return _run('cambox_jxs_verdict "$1" strih.lan:7003 1472 70 strih-snv', _facts(config, live))


def test_the_resend_is_graded_against_the_config_that_runs():
    assert _verdict("JXS_CONFIG=drop-in") == "ok"
    assert _verdict("JXS_CONFIG=drop-in", OFF).startswith("FAIL:")
    assert _verdict("JXS_CONFIG=saved 10.76.9.22:7003 strih-pp 70") == "ok"
    assert _verdict("JXS_CONFIG=saved 10.76.9.22:7003 strih-pp 0", OFF) == "ok"
    assert _verdict("JXS_CONFIG=saved 10.76.9.22:7003 strih-pp 0", ON).startswith("FAIL:")
    assert _verdict("JXS_CONFIG=saved none none 0", "__NOLINE__") == "ok"


def test_a_saved_target_other_than_the_declared_one_is_a_warning():
    other = 'cambox_jxs_saved_other "$1" strih.lan:7003 strih-snv'
    assert _run(other, "JXS_CONFIG=drop-in") == ""
    assert _run(other, "JXS_CONFIG=saved 192.0.2.22:7003 strih-snv 70") == ""
    assert "sends JPEG XS nowhere" in _run(other, "JXS_CONFIG=saved none none 0")
    for saved in ("10.76.9.22:7003 strih-pp 70", "192.0.2.22:7005 strih-snv 70"):
        assert f"{saved.split()[0]}" in _run(other, f"JXS_CONFIG=saved {saved}")
    assert "192.0.2.22:7003" in _run('cambox_jxs_saved_other "$1" none none', "JXS_CONFIG=saved 192.0.2.22:7003 strih-snv 70")
    verify = (REPO / "scripts" / "verify-device.sh").read_text()
    assert verify.count('cambox_jxs_saved_other "$JXS_BLOCK" "$JXS_WANT" "$JXS_WANTN"') == 1


def test_a_place_that_forgets_the_settings_fails():
    def got(block):
        return subprocess.run(["bash", "-c", f'. "{REPO}/scripts/lib/cambox-state.sh"; vcapture_state_verdict "$1"', "t", block],
                              capture_output=True, text=True).stdout.strip()
    assert got("VSTATE ext4 1") == "ok"
    assert "forgets a saved config at a reboot" in got("VSTATE tmpfs 1")
    assert "cannot save a config" in got("VSTATE ext4 0")
    assert got("") != "ok"


def test_a_refused_or_unread_config_fails():
    assert "refused its saved config: bad port" in _verdict("JXS_CONFIG=refused bad port")
    assert "could not be read" in _verdict("JXS_CONFIG=__UNREAD__")


def test_the_check_names_a_saved_target():
    note = 'cambox_jxs_saved_note "$1"'
    assert _run(note, "JXS_CONFIG=drop-in") == ""
    assert _run(note, "JXS_CONFIG=saved 10.76.9.22:7003 strih-pp 70") \
        == "; it RUNS a saved config (:8896/api/config): 10.76.9.22:7003 (strih-pp), resend 70 ms"
    verify = (REPO / "scripts" / "verify-device.sh").read_text()
    assert verify.count('$(cambox_jxs_saved_note "$JXS_BLOCK")') == 2
