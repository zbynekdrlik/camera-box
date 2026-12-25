"""Issue 1485: strih-snv takes its program from the Dante device strih-snv-obs (the obs release's dante_input;
`strih-obs` until the SNV line of issue 1570).

Covers the facts (the loader's one-program-source rule), the seed manifest + the seeder's switch to the
dante_input kind (operator state kept), the ~/.camera-box/dante-input.toml render from the facts + the
untracked site file, the install / removal, verify item 9's (program-dante) rows, the PipeWire-purge
condition, and the E2E continuity grade of the Dante source (decide, fold, the gate through its seam).
"""
import importlib.util
import json
import os
import subprocess
import tomllib
from pathlib import Path

import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vban_leg_fakes_1439 as fk  # noqa: E402
# issue 1584: strih-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STRIH_SNV  # noqa: E402


REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
CONT_LIB = SCRIPTS / "lib" / "program-audio-continuity.sh"
BOXES = SCRIPTS / "strih-boxes"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_NIC_IFACE", "STRIH_BOXES_DIR", "OBS_FLEET", "GH_TOKEN",
         "STRIH_DANTE_INPUT_SITE_FILE", "STRIH_DANTE_INPUT_TOML", "STRIH_DANTE_INPUT_IFACE", "STRIH_DANTE_INPUT_KIND_FILE",
         "STRIH", "STREAM", "STRIH_DANTE_RX_PIN_ROOT", "STRIH_DANTE_RX_PIN_OWNER", "OBS_BOX_ONLINE_CPUS")


def _stub(bindir, name, body):
    f = Path(bindir) / name
    f.write_text("#!/bin/bash\n" + body)
    f.chmod(0o755)
    return f


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CONT = _load("dante_input_continuity_1485", SCRIPTS / "dante_input_continuity.py")
PAV = _load("program_audio_vban_1485", SCRIPTS / "program_audio_vban.py")


def _bash(body, *args, env=None):
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    e.update(env or {})
    script = 'set -euo pipefail\n. "%s"\n%s' % (PROVISION, body)
    return subprocess.run(["bash", "-c", script, "harness", *[str(a) for a in args]], capture_output=True,
                          text=True, env=e, cwd=str(REPO), timeout=60)


def _boxes_with(tmp_path, box, pairs):
    d = tmp_path / "boxes"
    d.mkdir(exist_ok=True)
    for f in BOXES.glob("*.env"):
        (d / f.name).write_text(f.read_text())
    f = d / ("%s.env" % box)
    lines = f.read_text().splitlines()
    for k, v in pairs.items():
        lines = ["%s=%s" % (k, v) if l.startswith(k + "=") else l for l in lines]
    f.write_text("\n".join(lines) + "\n")
    return d


# ROZHODNUTE 6628785864 (4.11.2026): the sysctl drop-in step 13 writes on a Dante box, pinned literally
PTP_PORT_DROPIN = ("# issue 1485: written by camera-box setup-strih step 13 on a Dante-program box; every run rewrites it.\n"
                   "# The strih OBS dante-input (a desktop-user process under systemd --user) follows Dante PTP in process\n"
                   "# and binds UDP 319 (ROZHODNUTE 6628785864). Every unprivileged process may bind 319-1023 on this box.\n"
                   "net.ipv4.ip_unprivileged_port_start = 319\n")
# dstack's line as the obs release forwards it into the OBS log (the obs project, 4.11.2026)
MEDIA_CLOCK = "11:59:59.000: dante-input dlink:  INFO dstack::clock::linked: media clock source source=Internal from=Service"

SITE = "# test site file (fake names)\nRX1=Program L|foh-tx|MASTER-L\nRX2=Program R|foh-tx|MASTER-R\n"


# --- facts --------------------------------------------------------------------------------------------

def test_only_the_snv_boxes_take_the_program_from_dante():
    # issue 1495: stream-snv too, through its own device (issue 1570: `<box>-obs` on every box since the SNV line)
    r = _bash('for b in strih-snv strih-pp stream-snv stream-pp; do (strih_box_load "$b" >/dev/null; '
              'if strih_program_dante_declared; then echo "$b yes $(strih_dante_input_device)"; '
              'else echo "$b no"; fi); done')
    assert r.returncode == 0, r.stderr
    # issue 1536 (18.11.2026): the PP boxes take their program over Dante too (dsg on VLAN 70)
    assert r.stdout.split("\n")[:4] == ["strih-snv yes strih-snv-obs", "strih-pp yes strih-pp-obs",
                                        "stream-snv yes stream-snv-obs", "stream-pp yes stream-pp-obs"]


def test_strih_snv_has_no_vban_program_and_keeps_its_input_name():
    f = dict(l.split("=", 1) for l in (BOXES / "strih-snv.env").read_text().splitlines() if l and l[0] != "#")
    assert (f["STRIH_PROGRAM_VBAN_STREAMS"], f["STRIH_PROGRAM_VBAN_PORT"], f["STRIH_PROGRAM_VBAN_RESERVE_MS"]) == ("none",) * 3
    assert f["STRIH_PROGRAM_AUDIO_INPUT"] == "ASIO zvuk"
    assert "strih-snv-obs=4440:8800:4455" in f["STRIH_DANTE_DEVICES"].split()   # issue 1519: no RX range
    assert "master-asio-dante" not in (BOXES / "strih-snv.env").read_text(), "site data never in the public repo"


def test_a_dante_program_with_a_vban_program_too_is_refused(tmp_path):
    d = _boxes_with(tmp_path, "strih-snv", {"STRIH_PROGRAM_VBAN_STREAMS": "strih-obs", "STRIH_PROGRAM_VBAN_PORT": "6981",
                                           "STRIH_PROGRAM_VBAN_RESERVE_MS": "30"})
    r = _bash('strih_box_load "$1"', "strih-snv", env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "strih-snv-obs Dante device" in r.stderr, r.stderr


def test_a_dante_program_needs_its_input_name(tmp_path):
    d = _boxes_with(tmp_path, "strih-snv", {"STRIH_PROGRAM_AUDIO_INPUT": "none"})
    r = _bash('strih_box_load "$1"', "strih-snv", env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "issue 1485" in r.stderr, r.stderr


def test_the_seed_manifest_declares_the_dante_program():
    r = _bash('strih_box_load strih-snv >/dev/null; strih_lx_seed_manifest_json')
    assert r.returncode == 0, r.stderr
    m = json.loads(r.stdout)
    assert m["program_audio_input"] == "ASIO zvuk" and m["program_audio_dante"] == {"device": "strih-snv-obs"}
    assert "program_audio_vban" not in m


def test_a_vban_strih_manifest_is_unchanged():
    r = _bash('strih_box_load strih-pp >/dev/null; strih_lx_seed_manifest_json',
              env={"STRIH_BOXES_DIR": fk.pp_pre_1536_boxes_dir()})   # issue 1536: strih-pp's VBAN rollback shape
    m = json.loads(r.stdout)
    assert "program_audio_dante" not in m and m["program_audio_vban"]["stream_name"] == "strih-obs"


def test_the_purge_condition_counts_a_dante_program(tmp_path):
    toml = tmp_path / "hub.toml"
    toml.write_text('[[participants]]\nname = "x"\nadapter = "alsa"\n')
    r = _bash('strih_box_load strih-snv >/dev/null; strih_pipewire_purge_why', env={"STRIH_PW_PURGE_TOML": str(toml)})
    assert r.stdout.startswith("purge|") and "dante:strih-snv-obs" in r.stdout, r.stdout + r.stderr


# --- the toml -----------------------------------------------------------------------------------------

def _render(tmp_path, site=SITE):
    s = tmp_path / "site.conf"
    s.write_text(site)
    return _bash('strih_box_load strih-snv >/dev/null; rows="$(strih_dante_input_site_rows "$1")"; '
                 'strih_dante_input_toml enp7s0.70 "$(strih_dante_input_ports "$(strih_lx_dante_devices)")" "$rows"', s)


def test_the_toml_is_the_example_format_from_the_facts_and_the_site_file(tmp_path):
    r = _render(tmp_path)
    assert r.returncode == 0, r.stderr
    d = tomllib.loads(r.stdout)
    assert d == {"name": "strih-snv-obs", "iface": "enp7s0.70", "network_rate": 96000,
                 "rx": ["Program L", "Program R"], "arc_port": 4440, "cmc_port": 8800, "flows_port": 4455,
                 # issue 1519: no rx_port_base (obs v0.4.28: unset = the slot's fixed block)
                 # issues 1510 + 1513: the named latency terms, P = 1 + 12.041666 = today's 13.041666 ms
                 "network_latency_ms": 1.0, "receive_buffer_ms": 12.041666,
                 # issue 1425 (obs#96): strih-snv's 10 ms RX hand-off margin
                 "rx_stamp_margin_ms": 10.0,
                 "subscribe": [{"rx": 1, "tx_channel": "MASTER-L", "tx_device": "foh-tx"},
                               {"rx": 2, "tx_channel": "MASTER-R", "tx_device": "foh-tx"}]}
    assert "sample_rate" not in d and "latency_ms" not in d   # obs v0.4.27 refuses latency_ms
    assert "tx" not in d and "tx_track" not in d   # strih-snv-obs sends nothing (issue 1513 is stream-snv's)


@pytest.mark.parametrize("site,why", [
    ("RX1=a|b\n", "three fields"),
    ('RX1=a|b"x|c\n', "three fields"),
    ("RX1=a|b|c\nRX3=a|b|c\n", "no RX2"),
    ("RX1=a|b|c\nRX1=a|b|c\n", "twice"),
    ("RX9=a|b|c\n", "not RX<1-8>"),
    ("".join("RX%d=a|b|c\n" % i for i in range(1, 8)), "OBS takes 1 to 6 or 8"),
    ("# nothing\n", "OBS takes 1 to 6 or 8"),
])
def test_a_malformed_site_file_is_refused_by_name(tmp_path, site, why):
    r = _render(tmp_path, site)
    assert r.returncode != 0 and why in r.stderr, r.stderr


def test_install_writes_the_file_and_a_missing_site_file_fails(tmp_path):
    dest = tmp_path / "home" / ".camera-box" / "dante-input.toml"
    site = tmp_path / "site.conf"
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    group = subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    port = root / "proc" / "sys" / "net" / "ipv4" / "ip_unprivileged_port_start"   # ROZHODNUTE 6628785864
    port.parent.mkdir(parents=True)
    port.write_text("1024\n")
    obs_pin = tmp_path / "obs-release.pin"   # both pins READY (strih_dante_ptp_all_ready)
    obs_pin.write_text("OBS_RELEASE_DSTACK_VERSION=v0.6.23\n")
    ic_pin = tmp_path / "intercom-release.pin"
    ic_pin.write_text("INTERCOM_RELEASE_DSTACK_VERSION=v0.6.23\n")
    (tmp_path / "bin").mkdir()
    _stub(tmp_path / "bin", "systemctl", "exit 0\n")
    env = {"STRIH_DANTE_INPUT_TOML": str(dest), "STRIH_DANTE_INPUT_IFACE": "enp7s0.70",
           "STRIH_DANTE_INPUT_SITE_FILE": str(site), "STRIH_DANTE_RX_PIN_ROOT": str(root),
           "STRIH_DANTE_RX_PIN_OWNER": "%s:%s" % (user, group),
           "STRIH_DANTE_PTP_OBS_PIN": str(obs_pin), "STRIH_DANTE_PTP_INTERCOM_PIN": str(ic_pin),
           # issue 1536: strih-pp below is the box WITHOUT a device, i.e. its pre-1536 VBAN shape
           "STRIH_BOXES_DIR": fk.pp_pre_1536_boxes_dir(),
           "PATH": "%s:%s" % (tmp_path / "bin", os.environ["PATH"])}
    rx_conf = root / "etc" / "strih-dante-rx-cpu.conf"
    body = ('. scripts/lib/obs-box-baseline.sh; fail() { echo "FAIL $*" >&2; exit 1; }; strih_box_load strih-snv >/dev/null; '
            'strih_dante_input_install "$1" "$2"')
    r = _bash(body, user, tmp_path / "home", env=env)
    assert r.returncode == 1 and "is missing" in r.stderr, r.stderr
    site.write_text(SITE)
    r = _bash(body, user, tmp_path / "home", env=env)
    assert r.returncode == 0, r.stderr
    assert tomllib.loads(dest.read_text())["iface"] == "enp7s0.70"
    assert "written" in r.stdout
    assert not rx_conf.exists(), "no CPU reservation since dstack v0.6.28 (dstack#1)"
    sysctl = root / "etc" / "sysctl.d" / "60-strih-dante-ptp-port.conf"
    assert "net.ipv4.ip_unprivileged_port_start = 319\n" in sysctl.read_text(), "the OBS dante-input binds 319"
    assert port.read_text() == "319\n", "set live, no restart"
    r = _bash(body, user, tmp_path / "home", env=env)
    assert "unchanged" in r.stdout
    # a box without the device removes OUR file, never an operator's own
    r = _bash('strih_box_load strih-pp >/dev/null; strih_dante_input_install "$1" "$2"', user, tmp_path / "home", env=env)
    assert r.returncode == 0 and not dest.exists(), r.stdout + r.stderr
    assert not sysctl.exists() and port.read_text() == "1024\n", r.stdout + r.stderr
    assert not rx_conf.exists() and not (root / "usr" / "local" / "sbin" / "strih-dante-rx-pin").exists()
    assert not (root / "etc" / "sudoers.d" / "strih-dante-rx-pin").exists()
    dest.write_text("name = \"mine\"\n")
    r = _bash('strih_box_load strih-pp >/dev/null; strih_dante_input_install "$1" "$2"', user, tmp_path / "home", env=env)
    assert dest.exists() and "not ours" in r.stderr


# --- verify item 9 -----------------------------------------------------------------------------------

def _status(t, f, **k):
    v = dict(clock="media", holdover="0", gm="001dc1fffe0a", polls="1", re_anchors="0", rx_packets="10", rx_loss="0",
             rx_gaps="0", rx_late="0", socket_drops="0", blocks="5", underruns="0", overruns="0", delivered_frames=str(f),
             rx_holes="0", rx_written_late="0", late_blocks="0", rebootstraps="0", max_process_us="80",
             obs_dropped="0", max_obs_us="40")
    v.update(k)
    return "%s: dante-input status: %s" % (t, " ".join("%s=%s" % i for i in v.items()))


START = ("12:00:00.000: dante-input start: config=/home/newlevel/.camera-box/dante-input.toml name=strih-snv-obs "
         "iface=enp7s0.70 latency_ms=10 obs_rate=48000 sample_rate=48000 device_rate=96000 halved=true rx=[] "
         "ports=Some(4440)/Some(8800)/Some(4455) rx_port_base=Some(47200) subscriptions=2 state_file=x\n"
         # issues 1510 + 1513: the obs v0.4.27 split line, item 9 grades it against the facts' (a) + (b)
         "12:00:00.001: dante-input start: latency split dante_latency_ns=13041666 rx_path_ns=14999999 tx_path_ns=28677082\n"
         # issue 1425 (obs#96, obs v0.4.61): strih-snv's margin, printed at start
         "12:00:00.002: dante-input start: every RX chunk is stamped 10.000 ms after dlink's play time "
         "(rx_stamp_margin_ms, a hand-off margin for OBS's mix; obs#96)")


def _grade(tmp_path, log_lines, kind="dante_input", toml=True, grow=True, nxt=None, user=None):
    log = tmp_path / "obs.log"
    log.write_text("\n".join([MEDIA_CLOCK] + log_lines) + "\n")
    pin = tmp_path / "obs-release.pin"
    pin.write_text("OBS_RELEASE_DSTACK_VERSION=v0.6.23\n")
    ic_pin = tmp_path / "intercom-release.pin"
    ic_pin.write_text("INTERCOM_RELEASE_DSTACK_VERSION=v0.6.23\n")
    kf = tmp_path / "kind"
    kf.write_text(kind)
    dest = tmp_path / "dante-input.toml"
    if toml:
        # issues 1510 + 1513: the facts' named latency terms, as step 13 writes them
        dest.write_text('name = "strih-snv-obs"\nnetwork_latency_ms = 1.0\nreceive_buffer_ms = 12.041666\nrx_stamp_margin_ms = 10.0\n[[subscribe]]\n')
    # the "live window": a sleep stand-in that appends one more status line
    nxt = nxt or _status("12:00:20.000", 999999)
    sleep_fn = ('sleep() { printf "%%s\\n" %s >> %s; }' % (json.dumps(nxt), json.dumps(str(log)))) if grow else 'sleep() { :; }'
    body = ('ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }; note() { echo "NOTE $*"; }; %s; '
            'strih_box_load strih-snv >/dev/null; strih_dante_input_grade "$1" "$2" "$4"') % sleep_fn
    root = tmp_path / "rxroot"
    (root / "etc").mkdir(parents=True, exist_ok=True)
    # the ptp-port row (strih-dante-ptp.sh): the drop-in as setup writes it + the running value
    (root / "etc" / "sysctl.d").mkdir(parents=True, exist_ok=True)
    (root / "etc" / "sysctl.d" / "60-strih-dante-ptp-port.conf").write_text(PTP_PORT_DROPIN)
    (root / "proc" / "sys" / "net" / "ipv4").mkdir(parents=True, exist_ok=True)
    (root / "proc" / "sys" / "net" / "ipv4" / "ip_unprivileged_port_start").write_text("319\n")
    ch = tmp_path / "channels"   # issue 1495: the per-channel meter row's seam (a healthy stereo program)
    ch.write_text("channel_verdict=ok\nchannel_detail=ch1 -40.0 dB ch2 -41.0 dB\n")
    return _bash(body, "scn", "127.0.0.1", "unused", log,
                 env=dict({"STRIH_DANTE_INPUT_KIND_FILE": str(kf), "STRIH_DANTE_INPUT_TOML": str(dest),
                           "STRIH_PROGRAM_VBAN_CHANNELS_FILE": str(ch),
                           "STRIH_DANTE_INPUT_WAIT_S": "0", "STRIH_DANTE_RX_PIN_ROOT": str(root),
                           "STRIH_DANTE_PTP_OBS_PIN": str(pin), "STRIH_DANTE_PTP_INTERCOM_PIN": str(ic_pin)},
                          **({"STRIH_LX_USER": user} if user else {})))


def test_item9_passes_a_healthy_dante_source(tmp_path):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800)])
    assert r.returncode == 0, r.stderr
    assert "BAD" not in r.stdout, r.stdout
    assert "OK (program-dante) live: delivered_frames 4800 -> 999999" in r.stdout
    assert "rx-pin" not in r.stdout and "reserved-cpu" not in r.stdout, r.stdout   # dstack#1: no CPU pinning
    assert "OK (program-dante) media clock: source=Internal" in r.stdout, r.stdout
    assert "OK (program-dante) ptp-port: unprivileged processes may bind UDP 319" in r.stdout, r.stdout


# Live on strih-snv 3.11.2026 the v0.2.0 source ran ~200 underruns/s and ~9 overruns/s with a clean
# network, and item 9 passed it: a counter that grows over the live window is a loss NOW.
@pytest.mark.parametrize("key", ["rx_loss", "rx_holes", "underruns", "rx_gaps", "socket_drops", "rebootstraps",
                                 "rx_written_late", "obs_dropped"])
def test_item9_fails_a_counter_that_grows_over_the_live_window(tmp_path, key):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800, **{key: "18024"})],
               nxt=_status("12:00:20.000", 999999, **{key: "28036"}))
    assert ("BAD (program-dante) live: %s +10012" % key) in r.stdout, r.stdout


# obs 3.11.2026: these are timing only; a late packet that cost samples shows in rx_written_late.
@pytest.mark.parametrize("key", ["rx_late", "overruns", "late_blocks"])
def test_item9_names_a_timing_counter_without_failing_it(tmp_path, key):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800, **{key: "840"})],
               nxt=_status("12:00:20.000", 999999, **{key: "1292"}))
    assert "BAD" not in r.stdout, r.stdout
    assert ("%s=1292" % key) in r.stdout, r.stdout


def test_item9_fails_a_pre_v030_status_line_as_unreadable(tmp_path):
    old = lambda t, f: _status(t, f).split(" rx_holes=")[0]
    r = _grade(tmp_path, [START, old("12:00:10.000", 4800)], nxt=old("12:00:20.000", 999999))
    assert "BAD (program-dante) rx_holes unreadable" in r.stdout, r.stdout


def test_item9_keeps_a_counter_flat_over_the_window_as_history(tmp_path):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800, rx_late="27")],
               nxt=_status("12:00:20.000", 999999, rx_late="27"))
    assert "BAD" not in r.stdout, r.stdout
    assert "OK (program-dante) live: delivered_frames 4800 -> 999999" in r.stdout and "rx_late=27" in r.stdout


# CI 41574708709: the GitHub runner has no `newlevel`, getent exits 2 and the caller's errexit ended the
# grade before its first row. A user without a passwd entry must still be graded.
def test_item9_grades_when_the_obs_user_has_no_passwd_entry(tmp_path):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800)], user="no-such-user-1485")
    assert r.returncode == 0, r.stderr
    assert "OK (program-dante) live: delivered_frames 4800 -> 999999" in r.stdout, r.stdout


def test_item9_fails_each_fault_by_name(tmp_path):
    r = _grade(tmp_path, ["x", "12:00:01.000: dante-input error: the device did not start from x: boom"], kind="absent",
               toml=False, grow=False)
    out = r.stdout
    assert "BAD (program-dante) " in out and "is missing or names no strih-snv-obs" in out
    assert "is 'absent', not the dante_input source" in out
    assert "no 'dante-input start: config=' line" in out
    assert "1 'dante-input error:' line(s)" in out and "boom" in out
    assert "no dante-input status: line" in out


def test_item9_fails_a_free_clock_and_a_halved_false_start(tmp_path):
    start = START.replace("halved=true", "halved=false")
    r = _grade(tmp_path, [start, _status("12:00:10.000", 1, clock="free", holdover="1")], grow=False)
    assert "wants 96000 / true" in r.stdout
    assert "clock=free" in r.stdout and "holdover=1" in r.stdout


# obs v0.4.1 (dstack v0.6.8, dstack #90): the 2:1 halving became the `Rated` sinc converter and the
# start line says converts=true instead of halved=true; the status fields are unchanged.
def test_item9_passes_a_v041_converts_true_start(tmp_path):
    start = START.replace("halved=true", "converts=true")
    r = _grade(tmp_path, [start, _status("12:00:10.000", 4800)])
    assert "BAD" not in r.stdout, r.stdout
    assert "OK (program-dante) started: device_rate=96000 converts=true" in r.stdout, r.stdout


# review finding 10 (moved from the removed review file): the key PRESENT decides, also with an empty value.
def test_item9_grades_the_converts_key_when_present_even_with_an_empty_value(tmp_path):
    start = START.replace("halved=true", "converts= halved=true")
    r = _grade(tmp_path, [start, _status("12:00:10.000", 4800)])
    assert "wants 96000 / true" in r.stdout and "converts=" in r.stdout, r.stdout


def test_item9_fails_a_converts_false_start(tmp_path):
    start = START.replace("halved=true", "converts=false")
    r = _grade(tmp_path, [start, _status("12:00:10.000", 4800)])
    assert "wants 96000 / true" in r.stdout, r.stdout


def test_item9_fails_a_stalled_device(tmp_path):
    r = _grade(tmp_path, [START, _status("12:00:10.000", 4800)], grow=False)
    assert "BAD (program-dante) delivered_frames did not advance" in r.stdout, r.stdout


def test_verify_strih_dispatches_item9_to_the_dante_grade():
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert 'if strih_program_audio_declared; then' in v and 'strih_program_audio_grade "$SCN_BIN" "$WS_HOST" "$LOG"' in v
    leg = (SCRIPTS / "lib" / "strih-vban-leg.sh").read_text()
    assert "strih_dante_leg_filter_grade" in leg   # issue 1519: a Dante leg is graded as dstack's filter


def test_setup_strih_writes_the_toml_after_the_leg():
    s = (SCRIPTS / "setup-strih.sh").read_text()
    a, b = s.index("strih_vban_leg_install ||"), s.index('strih_dante_input_install "$DESKTOP_USER" "$USER_HOME"')
    assert a < b


# --- the seed -----------------------------------------------------------------------------------------

class FakeObs:
    def __init__(self, kind, kinds=("dante_input",)):
        self.kind, self.kinds, self.calls, self.present = kind, list(kinds), [], True
        self.aside = None   # issue 1495: the replace renames the old input aside, removes it last

    def req(self, t, d=None, ignore_err=False):
        self.calls.append((t, d))
        if t == "GetInputList":
            inputs = [{"inputName": "ASIO zvuk", "inputKind": self.kind}] if self.present else []
            return {"inputs": inputs + ([{"inputName": self.aside, "inputKind": "?"}] if self.aside else [])}
        if t == "SetInputName":
            if d["inputName"] == "ASIO zvuk" and self.present:
                self.aside, self.present = d["newInputName"], False
            return {}
        if t == "RemoveInput":
            if d["inputName"] == self.aside:
                self.aside = None
            return {}
        if t == "CreateInput":
            self.present, self.kind = True, d["inputKind"]
            return {"sceneItemId": 7}
        if t == "GetInputKindList":
            return {"inputKinds": self.kinds}
        if t == "GetSceneList":
            return {"currentProgramSceneName": "PRO", "scenes": [{"sceneName": "PRO"}]}
        if t == "GetSceneItemList":
            return {"sceneItems": [{"sourceName": "ASIO zvuk", "sceneItemEnabled": True}]}
        if t == "GetInputVolume":
            return {"inputVolumeMul": 0.5}
        return {}


def _scenes():
    return _load("strih_scenes_1485", SCRIPTS / "strih_scenes.py")


def test_the_seed_switches_a_vban_input_to_dante_keeping_its_state():
    s = _scenes()
    obs = FakeObs("net.nagater.obs-vban.source")
    st = s.seed_program_audio_input(obs, "ASIO zvuk", dict(PAV.DANTE_SEED))
    assert st.startswith("replaced (was net.nagater.obs-vban.source"), st
    created = [d for t, d in obs.calls if t == "CreateInput"]
    assert created and created[-1]["inputKind"] == "dante_input" and created[-1]["inputSettings"] == {}
    assert ("SetInputVolume", {"inputName": "ASIO zvuk", "inputVolumeMul": 0.5}) in obs.calls


def test_the_seed_matches_a_dante_input_and_keeps_one_when_the_kind_is_not_registered():
    s = _scenes()
    assert s.seed_program_audio_input(FakeObs("dante_input"), "ASIO zvuk", dict(PAV.DANTE_SEED)) == "matched"
    obs = FakeObs("net.nagater.obs-vban.source", kinds=())
    st = s.seed_program_audio_input(obs, "ASIO zvuk", dict(PAV.DANTE_SEED))
    assert st.startswith("kept net.nagater.obs-vban.source") and not [c for c in obs.calls if c[0] == "RemoveInput"]


def test_the_manifest_block_parses():
    assert PAV.parse_program_audio_dante('{"program_audio_dante": {"device": "strih-obs"}}') is True
    assert PAV.parse_program_audio_dante('{"program_audio_vban": {}}') is False
    with pytest.raises(ValueError):
        PAV.parse_program_audio_dante('{"program_audio_dante": 1}')


# --- the E2E continuity grade ------------------------------------------------------------------------

def _window(**closing):
    return [_status("12:00:00.000", 100), "mark", _status("12:00:10.000", 200), "stop",
            _status("12:00:20.000", 300), _status("12:00:30.000", 400, **closing)]


def test_a_clean_window_passes():
    r = CONT.decide(_window(), 1, 3)
    assert r["verdict"] == "PASS", r
    assert r["counters"]["delivered_frames"]["delta"] == 300


@pytest.mark.parametrize("key", ["rx_loss", "rx_holes", "underruns", "rx_gaps", "socket_drops", "rebootstraps",
                                 "rx_written_late", "re_anchors", "obs_dropped"])
def test_any_loss_gap_late_drop_underrun_or_overrun_fails(key):
    r = CONT.decide(_window(**{key: "2"}), 1, 3)
    assert r["verdict"] == "FAIL" and r["failures"] == ["%s +2" % key], r


@pytest.mark.parametrize("key", ["rx_late", "overruns", "late_blocks"])
def test_a_timing_counter_is_reported_never_graded(key):
    r = CONT.decide(_window(**{key: "2"}), 1, 3)
    assert r["verdict"] == "PASS" and r["counters"][key]["delta"] == 2, r


def test_rx_reordered_is_reported_never_graded_1508():
    """obs v0.4.29 (dstack #278): a reorder is not a loss; its count is shown, never a failure."""
    w = [l + " rx_reordered=%d" % (10 * n) if "dante-input status:" in l else l for n, l in enumerate(_window())]
    r = CONT.decide(w, 1, 3)
    assert r["verdict"] == "PASS" and r["counters"]["rx_reordered"]["delta"] == 50, r  # opening line n=0 (0) to closing n=5 (50)


def test_start_holes_is_reported_never_graded_1508():
    """obs v0.4.30 (dstack v0.6.126): the OBS-start burst moved out of rx_holes into start_holes."""
    w = [l + " rx_reordered=0 start_holes=%d" % (100 * n) if "dante-input status:" in l else l
         for n, l in enumerate(_window())]
    r = CONT.decide(w, 1, 3)
    assert r["verdict"] == "PASS" and r["counters"]["start_holes"]["delta"] == 500, r


def test_a_packet_sent_again_in_time_is_reported_never_graded_1650():
    w = [l + " rx_resend_lost=%d rx_resend_recovered=%d" % (n, n) if "dante-input status:" in l else l
         for n, l in enumerate(_window())]
    r = CONT.decide(w, 1, 3)
    assert r["verdict"] == "PASS", r
    assert r["counters"]["rx_resend_lost"]["delta"] == r["counters"]["rx_resend_recovered"]["delta"] == 5, r


def test_a_line_without_rx_reordered_is_not_unknown_1508():
    r = CONT.decide(_window(), 1, 3)
    assert r["verdict"] == "PASS" and "rx_reordered" not in r["counters"], r


def test_a_line_before_obs_v030_is_unknown():
    w = [l.split(" rx_holes=")[0] if "dante-input status:" in l else l for l in _window()]
    r = CONT.decide(w, 1, 3)
    assert r["verdict"] == "UNKNOWN" and any("rx_holes" in x for x in r["unknown_reasons"]), r


def test_unknown_fails_too():
    assert CONT.decide(_window()[1:], 0, 2)["verdict"] == "UNKNOWN"              # no opening line
    r = CONT.decide(_window()[:5], 1, 3)
    assert r["verdict"] == "UNKNOWN" and r["retryable"]                           # the closing line is not there yet
    w = _window()
    w[5] = _status("12:00:30.000", 400, rx_packets="1")
    assert CONT.decide(w, 1, 3)["verdict"] == "UNKNOWN"                           # a counter went backwards
    w = _window()
    w[5] = _status("12:00:30.000", 100)
    assert CONT.decide(w, 1, 3)["verdict"] == "UNKNOWN"                           # no audio delivered
    w = _window()
    w.insert(3, START)
    assert CONT.decide(w, 1, 4)["verdict"] == "UNKNOWN"                           # the device restarted


def test_a_free_clock_or_an_error_line_in_the_window_fails():
    w = _window()
    w[2] = _status("12:00:10.000", 200, clock="free")
    assert CONT.decide(w, 1, 3)["verdict"] == "FAIL"
    w = _window()
    w.insert(3, "12:00:11.000: dante-input error: the device ended by itself: x")
    assert CONT.decide(w, 1, 4)["verdict"] == "FAIL"


def test_the_fold_takes_the_worse_verdict_and_names_the_dante_reasons():
    f = CONT.fold({"verdict": "PASS", "pass": True, "gates_overall_pass": True, "failures": []},
                  CONT.decide(_window(rx_loss="1"), 1, 3))
    assert f["verdict"] == "FAIL" and f["pass"] is False and f["failures"] == ["strih Dante: rx_loss +1"]
    f = CONT.fold({"verdict": "PASS", "pass": True, "gates_overall_pass": True}, CONT.decide(_window(), 1, 3))
    assert f["verdict"] == "PASS" and f["strih_dante"]["verdict"] == "PASS"


def test_the_gate_marks_and_grades_the_strih_log_through_its_seam(tmp_path):
    log = tmp_path / "strih.log"
    lines = _window(rx_gaps="3")
    log.write_text("\n".join(lines[:2]) + "\n")
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/bash\nset -euo pipefail\nf=%s\nif [ \"$1\" = count ]; then wc -l < \"$f\"; "
                      "else tail -n +\"$(( $3 + 1 ))\" \"$f\"; fi\n" % log)
    reader.chmod(0o755)
    block = tmp_path / "program-audio-continuity.json"
    block.write_text(json.dumps({"verdict": "PASS", "pass": True, "gates_overall_pass": True, "failures": []}))
    env = {"PROGRAM_AUDIO_CONTINUITY_STRIH_READ_CMD": str(reader), "STRIH": STRIH_SNV,
           "PROGRAM_AUDIO_CONTINUITY_STEP_S": "0", "PROGRAM_AUDIO_CONTINUITY_WAIT_S": "0"}
    lib = 'set -euo pipefail\n. "%s"\n' % CONT_LIB
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    e.update(env)
    run = lambda body: subprocess.run(["bash", "-c", lib + body, "h", str(tmp_path), str(block)],
                                      capture_output=True, text=True, env=e, cwd=str(REPO), timeout=60)
    r = run('program_audio_continuity_mark start "$1" 127.0.0.9 >/dev/null 2>&1 || true; cat "$1/program-audio-continuity-strih-start.mark"')
    assert r.stdout.strip() == "2", r.stdout + r.stderr
    log.write_text("\n".join(lines[:4]) + "\n")
    run('program_audio_continuity_mark stop "$1" 127.0.0.9 >/dev/null 2>&1 || true')
    log.write_text("\n".join(lines) + "\n")
    r = run('_program_audio_continuity_strih_gate "$1" "$2"')
    assert r.returncode == 0, r.stderr
    b = json.loads(block.read_text())
    assert b["verdict"] == "FAIL" and "strih Dante: rx_gaps +3" in b["failures"], b


def test_the_strih_snv_manifest_parses_to_the_dante_seed():
    r = _bash('strih_box_load strih-snv >/dev/null; strih_lx_seed_manifest_json')
    assert PAV.parse_program_audio_vban(r.stdout) == PAV.DANTE_SEED
    assert PAV.program_audio_want(PAV.DANTE_SEED, "pulse", {"d": 1}) == ("dante_input", {})
    with pytest.raises(ValueError):
        PAV.parse_program_audio_vban('{"program_audio_dante": 1}')


def test_every_dante_device_takes_its_flow_ports_from_its_arc_slot():
    # dstack 5.11.2026: a fixed RX flow port inside Linux's ephemeral range (32768-60999) can be taken by any
    # socket the OS numbers itself ("RX flow port 47217: Address already in use"). Issue 1519 (dstack >=
    # 0.6.117): every device binds the fixed block of its slot in 29800-31847, from its ARC port in 4440-4471,
    # so a box declares no RX range at all and the ARC port must sit in the slots.
    for env in sorted(BOXES.glob("*.env")):
        f = dict(l.split("=", 1) for l in env.read_text().splitlines() if l and l[0] != "#" and "=" in l)
        for dev in f.get("STRIH_DANTE_DEVICES", "none").split():
            name, _, ports = dev.partition("=")
            if not ports:   # `none`: the box declares no Dante device
                continue
            arc, cmc, flows = (int(p) for p in ports.split(":"))
            assert 4440 <= arc <= 4471, f"{env.name}: {name} ARC port {arc} outside dstack's slots"


# owner 18.11.2026 ("preco e2e dovoli aby bol v produkcii rig co takto straca obsah"): the green runs of 14.11
# and 15.11 read 0 in their 4-5 min windows while stream-snv lost 85632 / 59808 packets between them. The
# counters are totals since the device started (0 at an OBS start), so a loss EARLIER in the session FAILs.
@pytest.mark.parametrize("key", ["rx_loss", "rx_holes", "underruns", "rx_gaps", "socket_drops", "rebootstraps",
                                 "rx_written_late", "re_anchors", "obs_dropped"])
def test_a_loss_earlier_in_the_obs_session_fails_even_with_a_clean_window(key):
    w = [_status("12:00:00.000", 100, **{key: "64"}), "mark", _status("12:00:10.000", 200, **{key: "64"}), "stop",
         _status("12:00:20.000", 300, **{key: "64"}), _status("12:00:30.000", 400, **{key: "64"})]
    r = CONT.decide(w, 1, 3)
    assert r["verdict"] == "FAIL", r
    assert r["failures"] == ["%s=64 earlier in this OBS session (the device's total since it started)" % key], r
    assert r["session"] == {key: 64}, r


def test_a_loss_inside_the_window_is_not_counted_twice_as_session():
    w = _window(rx_loss="2")
    r = CONT.decide(w, 1, 3)
    assert r["failures"] == ["rx_loss +2"] and r["session"] == {}, r


# owner 1.12.2026 (issue 1569): an OBS START is not counted, only the stabilised working state. The session check
# measures from the end of the OBS start settle (the device start + the whole-session video gate's SETTLE_S),
# never from the device start; the settle burst is reported, never graded.
def _ts(s):
    return "12:%02d:%02d.000" % (s // 60, s % 60)


def _session(burst=None, later=None, later_at=180, window_at=300, start=True):
    """A device start at 12:00:00, a status line every 10 s, the window opening at `window_at` s.
    `burst`: gated counters from 10 s on (inside the settle); `later`: their values from `later_at` s on."""
    out = [l for l in START.split("\n")] if start else []
    f = 0
    for s in range(10, window_at + 31, 10):
        k = dict(burst or {})
        if later and s >= later_at:
            k.update(later)
        f += 100
        out.append(_status(_ts(s), f, **k))
        if s == window_at:
            out.append("mark")
            mark = len(out)
        if s == window_at + 10:
            out.append("stop")
            stop = len(out)
    return out, mark, stop


def test_a_loss_inside_the_obs_start_settle_is_reported_not_graded_1569():
    w, s, e = _session(burst={"rx_holes": "128"})
    r = CONT.decide(w, s, e)
    assert r["verdict"] == "PASS", r
    assert r["session"] == {} and r["start_settle"]["counters"] == {"rx_holes": 128}, r
    assert r["start_settle"]["settle_line"].startswith("12:01:00.000"), r
    assert any("in the OBS start settle (not graded, owner 1.12.2026): rx_holes=128" in l
               for l in CONT.summary_lines(r)), CONT.summary_lines(r)


def test_a_loss_after_the_settle_before_the_window_fails_as_session_1569():
    w, s, e = _session(burst={"rx_holes": "128"}, later={"rx_holes": "192"}, later_at=180)
    r = CONT.decide(w, s, e)
    assert r["verdict"] == "FAIL" and r["session"] == {"rx_holes": 64}, r
    assert r["failures"] == ["rx_holes +64 earlier in this OBS session, after its start settle "
                             "(12:01:00.000 .. 12:05:00.000)"], r


def test_without_a_visible_start_line_the_session_stays_strict_1569():
    w, s, e = _session(burst={"rx_holes": "128"}, start=False)
    r = CONT.decide(w, s, e)
    assert r["verdict"] == "FAIL", r
    assert r["failures"] == ["rx_holes=128 earlier in this OBS session (the device's total since it started)"], r
    assert "no `dante-input start:` line" in r["start_settle"]["strict"], r


def test_the_start_from_the_head_read_sets_the_settle_for_a_mid_session_slice_1569():
    w, s, e = _session(burst={"rx_holes": "128"})
    numbered = ["%d:%s" % (i + 1, l) for i, l in enumerate(w) if "dante-input " in l]
    cut = 20   # the slice starts at log line 21: no start line in it
    r = CONT.decide(w[cut:], s - cut, e - cut, first_line=cut + 1, head=numbered[:12])
    assert r["verdict"] == "PASS" and r["start_settle"]["counters"] == {"rx_holes": 128}, r
    assert CONT.decide(w[cut:], s - cut, e - cut, first_line=cut + 1)["verdict"] == "FAIL"   # no head: strict


def test_a_window_opening_inside_the_settle_is_unknown_1569():
    w, s, e = _session(window_at=40)
    r = CONT.decide(w, s, e)
    assert r["verdict"] == "UNKNOWN" and any("inside the OBS start settle" in u for u in r["unknown_reasons"]), r


def test_a_settle_counter_above_the_opening_line_is_strict_1569():
    # the device restarted between the head read and the slice (no start line seen for it): never a negative session
    w, s, e = _session(burst={"rx_holes": "128"})
    numbered = ["%d:%s" % (i + 1, l) for i, l in enumerate(w) if "dante-input " in l]
    w2 = [l.replace("rx_holes=128", "rx_holes=0") for l in w]
    r = CONT.decide(w2[20:], s - 20, e - 20, first_line=21, head=numbered[:12])
    assert r["verdict"] == "PASS" and "went backwards" in r["start_settle"]["strict"], r


def test_the_settle_constant_is_the_whole_session_video_gates_1569():
    gsc = _load("genlock_session_continuity_1569", SCRIPTS / "genlock_session_continuity.py")
    assert CONT.SETTLE_S == gsc.SETTLE_S == 60.0


def test_the_gate_reads_the_start_settle_through_its_seam_1569(tmp_path):
    log = tmp_path / "strih.log"
    w, s, e = _session(burst={"rx_holes": "128"})   # the start lies before the lookback (5 lines here)
    log.write_text("\n".join(w[:s]) + "\n")
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/bash\nset -euo pipefail\nf=%s\ncase \"$1\" in count) wc -l < \"$f\" ;;\n"
                      "dantehead) grep -a -n -m 60 -e 'dante-input start:' -e 'dante-input status:' \"$f\" || true ;;\n"
                      "*) tail -n +\"$(( $3 + 1 ))\" \"$f\" ;; esac\n" % log)
    reader.chmod(0o755)
    block = tmp_path / "program-audio-continuity.json"
    block.write_text(json.dumps({"verdict": "PASS", "pass": True, "gates_overall_pass": True, "failures": []}))
    env = {"PROGRAM_AUDIO_CONTINUITY_STRIH_READ_CMD": str(reader), "STRIH": STRIH_SNV,
           "PROGRAM_AUDIO_CONTINUITY_STEP_S": "0", "PROGRAM_AUDIO_CONTINUITY_WAIT_S": "0",
           "PROGRAM_AUDIO_CONTINUITY_LOOKBACK": "5"}
    lib = 'set -euo pipefail\n. "%s"\n' % CONT_LIB
    en = {k: v for k, v in os.environ.items() if k not in LEAKY}
    en.update(env)
    run = lambda body: subprocess.run(["bash", "-c", lib + body, "h", str(tmp_path), str(block)],
                                      capture_output=True, text=True, env=en, cwd=str(REPO), timeout=60)
    run('program_audio_continuity_mark start "$1" 127.0.0.9 >/dev/null 2>&1 || true')
    log.write_text("\n".join(w[:e]) + "\n")
    run('program_audio_continuity_mark stop "$1" 127.0.0.9 >/dev/null 2>&1 || true')
    log.write_text("\n".join(w) + "\n")
    r = run('_program_audio_continuity_strih_gate "$1" "$2"')
    assert r.returncode == 0, r.stderr
    b = json.loads(block.read_text())
    assert b["verdict"] == "PASS" and b["strih_dante"]["start_settle"]["counters"] == {"rx_holes": 128}, b
