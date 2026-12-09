"""Issue 1569 (owner ROZHODNUTÉ 8.12.2026): a cambox addresses its venue strih by the venue-local name
`strih.lan`, never a fact-derived IPv4.

Owner, 8.12.2026: "pouzivas dns?? lebo ak by si pouzival dns strih.lan tak by sa to nestalo!" -- the log
sink and the JPEG XS target were the fact file's STRIH_IP, so a camera moved between venues / layouts kept
sending to the old strih until it was re-provisioned. Interkom (CAMBOX_INTERCOM_HUB), the shading relay
registration (issue 1431) and dsync's --ntp-server already use the name.

These tests pin:
  * remote_log_sink_host CAMERA -> strih.lan for every camera a venue lists, a refusal for one no venue lists;
  * the journal-upload URL and the JPEG XS target carry the name;
  * the netconsole setup script resolves the name at boot (the kernel target needs an IPv4 + MAC) inside a
    bounded retry, and fails loud when it never resolves;
  * the (ak) verdict FAILs when strih.lan, resolved ON the box, is not the venue fact's STRIH_IP (the gate
    that fails when the name points at another strih), and when the name is unread;
  * setup-device / verify-device / the live re-point pass the name.
"""

import os
import pathlib
import stat
import subprocess

REPO = pathlib.Path(__file__).resolve().parents[2]
RL = REPO / "scripts" / "lib" / "remote-logging.sh"
JXS = REPO / "scripts" / "lib" / "cambox-jxs-target.sh"
BOXES = REPO / "scripts" / "strih-boxes"
SETUP = REPO / "scripts" / "setup-device.sh"
VERIFY = REPO / "scripts" / "verify-device.sh"
RO_APPLY = REPO / "scripts" / "cambox-ro-units-apply.sh"


def _bash(lib, body, *args, env=None):
    e = dict(os.environ)
    e.pop("STRIH_BOXES_DIR", None)
    e.update(env or {})
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{lib}"\n{body}', "harness", *args],
                          capture_output=True, text=True, timeout=60, env=e)


def _fact(box, key):
    for line in (BOXES / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(key)


def _listed():
    out = {}
    for box in ("strih-snv", "strih-pp"):
        for n in _fact(box, "STRIH_CAMERAS").replace("none", "").split():
            out[f"cam{n}"] = box
    return out


# --- the name ---------------------------------------------------------------------------------------------

def test_the_one_name_is_strih_lan():
    r = _bash(RL, 'printf "%s\\n" "$CAMBOX_STRIH_HOST"')
    assert r.returncode == 0 and r.stdout == "strih.lan\n", r


def test_every_listed_camera_sinks_to_strih_lan_and_an_unlisted_one_refuses():
    listed = _listed()
    assert listed
    for cam in listed:
        r = _bash(RL, 'remote_log_sink_host "$1"', cam)
        assert r.returncode == 0 and r.stdout == "strih.lan\n", (cam, r.stdout, r.stderr)
    for cam in sorted({f"cam{n}" for n in "1234567"} - set(listed)) + ["camX"]:
        r = _bash(RL, 'remote_log_sink_host "$1"', cam)
        assert r.returncode != 0 and r.stdout == "", (cam, r.stdout)


def test_the_journal_url_carries_the_name_and_refuses_another_name():
    r = _bash(RL, 'remote_log_journal_upload_conf_content strih.lan')
    assert r.returncode == 0 and "URL=http://strih.lan:19532\n" in r.stdout, r
    for bad in ("evil.example", "strih", "strih.lan.", ""):
        r = _bash(RL, 'remote_log_journal_upload_conf_content "$1"', bad)
        assert r.returncode != 0 and r.stdout == "", bad
    # an IPv4 sink (the handheld board's) still works
    assert _bash(RL, 'remote_log_journal_url 10.77.9.202').stdout == "http://10.77.9.202:19532\n"


# --- the netconsole script resolves the name at boot ------------------------------------------------------

FAKE_IP = r"""#!/usr/bin/env bash
case "$*" in
  *"route get 10.77.9.202"*) echo "10.77.9.202 dev eth0 src 10.77.9.99 uid 0 cache" ;;
  *"neigh show 10.77.9.202"*) echo "10.77.9.202 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE" ;;
  *) : ;;
esac
"""

FAKE_GETENT = r"""#!/usr/bin/env bash
n=$(( $(cat "__CNT__" 2>/dev/null || echo 0) + 1 )); echo "$n" > "__CNT__"
[ "$1 $2" = "ahostsv4 strih.lan" ] || exit 2
[ "$n" -le __FAIL_UNTIL__ ] && exit 2
printf '10.77.9.202     STREAM strih.lan\n10.77.9.202     DGRAM\n'
"""

STUB = "#!/usr/bin/env bash\nexit 0\n"


def _exe(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _run_setup(tmp_path, fail_until):
    cfg = tmp_path / "cfg"
    env = {"REMOTE_LOG_NC_CONFIGFS": str(cfg), "REMOTE_LOG_NC_ROUTE_RETRIES": "5",
           "REMOTE_LOG_NC_ROUTE_RETRY_SLEEP_S": "0", "REMOTE_LOG_NC_MAC_RETRIES": "3",
           "REMOTE_LOG_NC_MAC_RETRY_SLEEP_S": "0", "REMOTE_LOG_PRINTK_PATH": str(tmp_path / "printk")}
    r = _bash(RL, 'remote_log_netconsole_setup_script_content strih.lan', env=env)
    assert r.returncode == 0, r.stderr
    assert 'SINK_HOST="strih.lan"' in r.stdout
    sp = tmp_path / "setup.sh"
    sp.write_text(r.stdout)
    b = tmp_path / "bin"
    b.mkdir()
    _exe(b / "ip", FAKE_IP)
    cnt = tmp_path / "getent_calls"
    _exe(b / "getent", FAKE_GETENT.replace("__CNT__", str(cnt)).replace("__FAIL_UNTIL__", str(fail_until)))
    for name in ("ping", "modprobe", "mount", "mountpoint", "perl"):
        _exe(b / name, STUB)
    e = dict(os.environ, PATH=f"{b}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(["bash", str(sp)], capture_output=True, text=True, timeout=60, env=e), cfg, cnt


def test_the_netconsole_script_resolves_strih_lan_late_and_arms_its_address(tmp_path):
    r, cfg, cnt = _run_setup(tmp_path, fail_until=2)
    assert r.returncode == 0, r.stderr
    assert (cfg / "remote_ip").read_text().strip() == "10.77.9.202"
    assert (cfg / "remote_mac").read_text().strip() == "aa:bb:cc:dd:ee:ff"
    assert int(cnt.read_text()) >= 3, "the name lookup must be retried, not tried once"
    assert "strih.lan" in r.stdout


def test_the_netconsole_script_fails_loud_when_strih_lan_never_resolves(tmp_path):
    r, cfg, _ = _run_setup(tmp_path, fail_until=99)
    assert r.returncode != 0
    assert "strih.lan" in r.stderr and "not armed" in r.stderr
    assert not (cfg / "remote_ip").exists()


# --- the (ak) gate grades the name ------------------------------------------------------------------------

def _block(strih_lan_v4="10.77.9.202", url="http://strih.lan:19532"):
    return "\n".join([
        "NC_SVC_ENABLED=enabled", "NC_SVC_ACTIVE=active", "NC_SVC_RESULT=success", "NC_SCRIPT_X=yes",
        "NC_ENABLED=1", "NC_REMOTE_IP=10.77.9.202", "NC_REMOTE_PORT=514", "JU_SVC_ENABLED=enabled",
        f"JU_URL={url}", "JU_STATE_SAVE=--save-state=/run/systemd/journal-upload/state",
        "CONSOLE_LOGLEVEL=7", "KMSG_REDIRECT=12", f"STRIH_LAN_V4={strih_lan_v4}"])


def _verdict(block, ip="10.77.9.202", host="strih.lan"):
    return _bash(RL, 'remote_log_verdict "$1" "$2" "$3"', block, ip, host).stdout


def test_the_gather_reads_what_strih_lan_resolves_to_on_the_box():
    s = _bash(RL, "remote_log_gather_remote_snippet").stdout
    assert "STRIH_LAN_V4=$(getent ahostsv4 strih.lan" in s


def test_ak_passes_a_box_whose_strih_lan_is_its_venue_strih():
    assert _verdict(_block()) == "ok\n"


def test_ak_fails_when_strih_lan_points_at_another_strih_or_is_unread():
    v = _verdict(_block(strih_lan_v4="10.77.8.202"))
    assert "FAIL: strih.lan resolves to 10.77.8.202 on this box, not its venue strih 10.77.9.202" in v
    v = _verdict(_block(strih_lan_v4=""))
    assert "FAIL: strih.lan does not resolve on this box" in v


def test_ak_fails_an_old_ip_url_once_the_name_is_wanted():
    v = _verdict(_block(url="http://10.77.9.202:19532"))
    assert "journal-upload URL=http://10.77.9.202:19532 != http://strih.lan:19532" in v


# --- the JPEG XS target ----------------------------------------------------------------------------------

def test_every_jxs_camera_targets_strih_lan_with_its_port():
    for box in ("strih-snv", "strih-pp"):
        raw = _fact(box, "STRIH_JXS_CAMERAS")
        jxs = dict(e.split(":") for e in raw.split()) if raw != "none" else {}
        for n in _fact(box, "STRIH_CAMERAS").replace("none", "").split():
            r = _bash(JXS, 'cambox_jxs_target "$1"', f"cam{n}")
            want = f"strih.lan:{jxs[n]}" if n in jxs else "none"
            assert r.returncode == 0 and r.stdout == want + "\n", (n, r.stdout, r.stderr)


def test_the_target_shape_takes_the_name_and_no_other():
    ok = _bash(JXS, 'cambox_jxs_target_ok "$1"', "strih.lan:7002")
    assert ok.returncode == 0
    for bad in ("host:7000", "strih.lan", "strih.lan:0", "strih.lan:65536", "evil.lan:7000"):
        assert _bash(JXS, 'cambox_jxs_target_ok "$1"', bad).returncode != 0, bad
    c = _bash(JXS, 'cambox_jxs_dropin_content "$1"', "strih.lan:7002").stdout
    assert c.endswith("Environment=CAMERA_BOX_JXS_TARGET=strih.lan:7002")


# --- the consumers pass the name -------------------------------------------------------------------------

def test_setup_device_writes_the_logging_files_with_the_name():
    s = SETUP.read_text()
    assert 'REMOTE_LOG_SINK_HOST="$(remote_log_sink_host "$CAMERA_NAME")"' in s
    assert 'remote_log_netconsole_setup_script_content "$REMOTE_LOG_SINK_HOST" > "$REMOTE_LOG_NC_SCRIPT_PATH"' in s
    assert 'remote_log_journal_upload_conf_content "$REMOTE_LOG_SINK_HOST" > "$REMOTE_LOG_JU_CONF_PATH"' in s


def test_verify_device_ak_grades_the_name_against_the_venue_ip():
    s = VERIFY.read_text()
    ak = s.index("\n# (ak) off-box remote logging")
    block = s[ak:s.index("\n# (", ak + 10)]
    assert 'REMOTELOG_HOST="$(remote_log_sink_host "$CAMERA_NAME")"' in block
    assert 'remote_log_verdict "$REMOTELOG_BLOCK" "$REMOTELOG_SINK" "$REMOTELOG_HOST"' in block


def test_the_live_repoint_writes_the_name():
    s = RO_APPLY.read_text()
    assert 'remote_log_sink_host "$1"' in s


def test_verify_device_never_hands_the_verdict_an_empty_name():
    """Review 9.12.2026: an empty third argument is the IPv4-only mode of the verdict, so a failed name
    lookup in verify-device must not turn into it (it must FAIL by name)."""
    s = VERIFY.read_text()
    ak = s.index("\n# (ak) off-box remote logging")
    block = s[ak:s.index("\n# (", ak + 10)]
    assert '|| REMOTELOG_HOST=""' not in block
    assert '|| REMOTELOG_HOST="<unresolved>"' in block
    v = _verdict(_block(), host="<unresolved>")
    assert "FAIL: the wanted sink name '<unresolved>' is not strih.lan" in v


# --- deep review 9.12.2026 --------------------------------------------------------------------------------

PROGRAM_INPUTS = REPO / "scripts" / "lib" / "program-inputs.sh"


def _burn_setenv(tmp_path, env_line):
    b = tmp_path / "burnbin"
    b.mkdir(exist_ok=True)
    _exe(b / "systemctl", f"#!/bin/bash\nprintf '%s\\n' '{env_line}'\n")
    _exe(b / "hostname", "#!/bin/bash\necho cam2\n")
    return _bash(PROGRAM_INPUTS, 'eval "$(cambox_jxs_burn_setenv_resolve_cmd)"; printf "[%s]" "$CAMBOX_JXS_BURN_SETENV"',
                 env={"PATH": f"{b}:{os.environ['PATH']}"})


def test_the_e2e_burn_unit_takes_a_strih_lan_target(tmp_path):
    """The E2E burn unit copies the loaded target: a strih.lan target must reach it, or the burned camera
    sends NDI only and the JPEG XS inputs freeze."""
    r = _burn_setenv(tmp_path, "CAMERA_BOX_JXS_TARGET=strih.lan:7002")
    assert r.stdout.endswith("[--setenv=CAMERA_BOX_JXS_TARGET=strih.lan:7002]"), (r.stdout, r.stderr)
    for bad in ("evil.lan:7002", "strih.lan", "strih.lan:", "strih.lan:7002;touch x", "strih.lan:7:2"):
        r = _burn_setenv(tmp_path, f"CAMERA_BOX_JXS_TARGET={bad}")
        assert r.stdout.endswith("[]") and "WARNING: [jxs-burn]" in r.stderr, bad


def test_ak_fails_when_strih_lan_answers_ipv6_first():
    """vstack's JxsSocket takes the FIRST address getaddrinfo returns; an IPv6 one fails and is not
    retried, so the camera's JPEG XS stays off. The gather reads the first `getent ahosts` answer."""
    s = _bash(RL, "remote_log_gather_remote_snippet").stdout
    assert "STRIH_LAN_FIRST=$(getent ahosts strih.lan" in s
    v = _verdict(_block() + "\nSTRIH_LAN_FIRST=fd00::202")
    assert "FAIL: strih.lan answers IPv6 (fd00::202) first on this box" in v
    assert _verdict(_block() + "\nSTRIH_LAN_FIRST=10.77.9.202") == "ok\n"
