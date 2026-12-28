"""issue 1553 (dstack#524, owner 8.12.2026 08:15 CET, dstack issuecomment-7509292167): resend on request for the
stream program audio. dstack v0.6.264 (obs v0.4.82) asks a source device again for a lost packet when the
receiving device's STATE file names it in `resend_from`; smixer-snv serves resends since 8.12.2026.

Pinned here:
  * the facts: STRIH_DANTE_RESEND_FROM (stream-snv `smixer-snv`, every other box `none`), stream-snv's +10 ms
    receive buffer (P 23.041666 ms) and its A/V compensation on the mbc sync offset (123 -> 113, the pin kept);
  * the validator (`none` or Dante device names, none without a program device);
  * setup-strih step 13's state writer: a fresh state file = what dlink derives with no file + `resend_from`; a
    dlink-owned file gets ONLY that key upserted / removed (every other key kept, verified by re-parsing); our
    own file is removed for `none`; a symlink is refused; the fact on below dstack v0.6.264 refuses (an older
    dstack refuses a state file holding `resend_from`: the device would not start);
  * verify item 9: the state file against the fact, and dlink's `resend: links on` line in the OBS log.
"""
import os
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BOXES = SCRIPTS / "strih-boxes"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_NIC_IFACE", "STRIH_BOXES_DIR", "OBS_FLEET", "GH_TOKEN",
         "STRIH_DANTE_INPUT_SITE_FILE", "STRIH_DANTE_INPUT_TOML", "STRIH_DANTE_INPUT_IFACE", "STRIH_DANTE_INPUT_STATE",
         "STRIH_DANTE_PTP_OBS_PIN", "STRIH_DANTE_PTP_INTERCOM_PIN")
ROWS = "Program L\tmix-tx\tMIX-L\nProgram R\tmix-tx\tMIX-R"
HEADER_START = "# ~/.camera-box/dante-input.state.toml -- created by camera-box setup-strih step 13 (issue 1553)"
LINKS_ON = ('12:00:01.000: dante-input dlink:  INFO dstack::daemon::media::resend: resend: links on, lost packets of '
            'their flows are asked again (dstack #524) links=["smixer-snv"]\n')
LAST_MINUTE = ("12:01:01.000: dante-input dlink:  INFO dstack::resend::run: resend: a link's last minute (dstack #524) "
               "slot=1 source=Some(10.77.7.232:31848) state=Granted asked=4 lost=4 recovered=3 duplicated=0 too_late=1 "
               "nacks=3 nack_errors=0 dropped=0 hellos=1 granted=1 refused=0\n")
LOW_LATENCY = ('12:00:01.000: dante-input dlink:  WARN dstack::daemon::media::resend: resend: the state names links, but a '
               'low_latency device never asks: every link off (dstack #524) links=["smixer-snv"]\n')
# a file dlink saved (toml::to_string, no comments): every optional key, the subscriptions, a multicast table
DLINK_STATE = ('name = "stream-obs"\nconfig_name = "stream-obs"\nrx = ["Program L", "Program R"]\n'
               'tx = ["PGM L", "PGM R"]\nlatency_ns = 5000000\nconfig_latency_ns = 13041666\n\n'
               '[subscriptions]\n1 = { tx_channel = "MIX-L", tx_device = "mix-tx" }\n\n'
               '[[multicast]]\nslot = 0\nchannels = [1, 2]\n')


def _bash(body, *args, env=None):
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    e.update({k: str(v) for k, v in (env or {}).items()})
    script = 'set -euo pipefail\n. "%s"\n%s' % (PROVISION, body)
    return subprocess.run(["bash", "-c", script, "harness", *[str(a) for a in args]], capture_output=True,
                          text=True, env=e, cwd=str(REPO), timeout=60)


def _facts(box):
    out = {}
    for line in (BOXES / ("%s.env" % box)).read_text().splitlines():
        if line.startswith("STRIH_") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _pin(tmp_path, version):
    p = tmp_path / ("obs-%s.pin" % version)
    p.write_text("OBS_RELEASE_TAG=v0.4.99\nOBS_RELEASE_DSTACK_VERSION=%s\n" % version)
    return p


def _user():
    u = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    g = subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
    return u, g


def _install(tmp_path, box, version="v0.6.264", state=None):
    user, group = _user()
    state = state or tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True, exist_ok=True)
    env = {"STRIH_DANTE_INPUT_STATE": state, "STRIH_DANTE_PTP_OBS_PIN": _pin(tmp_path, version)}
    r = _bash('strih_box_load "$1" >/dev/null\ndev="$(strih_dante_input_device)"\n'
              'strih_dante_input_state_install "$2" "$3" "$4" "$dev" "$5"',
              box, user, group, tmp_path / "home" / ".camera-box" / "dante-input.toml", ROWS, env=env)
    return r, state


# --- the facts ----------------------------------------------------------------------------------------------------

def test_only_the_stream_boxes_ask_their_program_transmitter_again():
    assert _facts("stream-snv")["STRIH_DANTE_RESEND_FROM"] == "smixer-snv"
    # issue 1553 (owner 18.12.2026, dstack#524): dsg serves resends since 18.12. 11:16 CET; PP = SNV
    assert _facts("stream-pp")["STRIH_DANTE_RESEND_FROM"] == "soundgrid-pp"
    # dstack switched strih-pp-obs to dsg too (18.12.2026 11:35 CET, dcontroller's runtime switch): the fact follows,
    # inside strih-pp's own 12 ms buffer (no added reserve, no A/V change)
    assert _facts("strih-pp")["STRIH_DANTE_RESEND_FROM"] == "soundgrid-pp"
    for box in ("strih-snv",):
        assert _facts(box)["STRIH_DANTE_RESEND_FROM"] == "none", box


def test_stream_snv_takes_the_10_ms_reserve_and_moves_its_audio_offset_not_its_pin():
    f = _facts("stream-snv")
    assert f["STRIH_DANTE_RECEIVE_BUFFER_MS"] == "22.041666"   # P 13.041666 -> 23.041666 ms
    # 123 - 10: the audio plays 10 ms later; + 34 = the strih camera pin's added frame (issue 1553, comment 7553152348)
    assert f["STRIH_PROGRAM_AUDIO_SYNC_MS"] == "147"
    assert f["STRIH_JXS_PROGRAM_PIN_MS"] == "893"              # whole frames, phase kept (issue 1482)
    for box in ("strih-snv", "strih-pp"):
        assert _facts(box)["STRIH_DANTE_RECEIVE_BUFFER_MS"] == "12.041666", box
    # issue 1553 (18.12.2026): stream-pp takes the same +10 ms reserve for dsg's resends
    assert _facts("stream-pp")["STRIH_DANTE_RECEIVE_BUFFER_MS"] == "22.041666"


def test_the_expected_dante_latency_follows_the_new_term():
    r = _bash("strih_box_load stream-snv >/dev/null; strih_dante_input_expected_latency_ns")
    assert r.returncode == 0 and r.stdout == "23041666\n", r.stdout + r.stderr


@pytest.mark.parametrize("value", ["smixer-snv", "none", "smixer-snv dsg", "SMIXER-SNV", "a", "a1-b2"])
def test_the_validator_takes_device_names(value):
    r = _bash('_strih_box_dante_resend_ok box 1 "$1"', value)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("value", ["", "-mbc", "mbc-", "mbc_snv", "mbc.snv", "a" * 32, "smixer-snv smixer-snv",
                                   "smixer-snv SMIXER-SNV", "smixer-snv none", "méc", "mbc,snv"])
def test_the_validator_refuses_anything_else(value):
    r = _bash('_strih_box_dante_resend_ok box 1 "$1"', value)
    assert r.returncode == 1 and "STRIH_DANTE_RESEND_FROM" in r.stderr, (value, r.stderr)


def test_a_box_without_a_program_device_must_say_none():
    r = _bash('_strih_box_dante_resend_ok box 0 smixer-snv')
    assert r.returncode == 1 and "must be none" in r.stderr
    assert _bash('_strih_box_dante_resend_ok box 0 none').returncode == 0


def test_the_loader_takes_every_committed_box():
    for box in ("stream-snv", "strih-snv", "strih-pp", "stream-pp"):
        r = _bash('strih_box_load "$1" >/dev/null; strih_box_fact STRIH_DANTE_RESEND_FROM', box)
        assert r.returncode == 0, (box, r.stderr)


# --- setup-strih step 13: the state writer ------------------------------------------------------------------------

def test_a_fresh_state_file_is_what_dlink_derives_plus_resend_from(tmp_path):
    r, state = _install(tmp_path, "stream-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    text = state.read_text()
    assert text.startswith(HEADER_START), text
    d = tomllib.loads(text)
    assert d == {"name": "stream-snv-obs", "config_name": "stream-snv-obs", "rx": ["Program L", "Program R"],
                 "tx": ["PGM L", "PGM R"], "resend_from": ["smixer-snv"]}
    assert oct(state.stat().st_mode & 0o777) == "0o644"
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0 and "unchanged" in r.stdout, r.stdout + r.stderr


def test_our_own_file_follows_a_relabel_of_the_site_file(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    r, _ = _install(tmp_path, "stream-snv")
    text = state.read_text().replace("Program L", "Old L")
    state.write_text(text)
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0, r.stderr
    assert tomllib.loads(state.read_text())["rx"] == ["Program L", "Program R"]


def test_a_dlink_owned_file_gets_only_the_key(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text(DLINK_STATE)
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    want = tomllib.loads(DLINK_STATE)
    want["resend_from"] = ["smixer-snv"]
    got = tomllib.loads(state.read_text())
    assert got == want
    assert state.read_text().startswith(DLINK_STATE.split("\n\n")[0]), "dlink's own lines kept as they were"
    assert not state.read_text().startswith("#"), "never takes over a dlink file"
    before = state.stat().st_mtime_ns
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0 and state.stat().st_mtime_ns == before, "an equal file is never rewritten"


def test_an_old_multi_line_resend_from_is_replaced(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text(DLINK_STATE.replace('latency_ns = 5000000\n', 'resend_from = [\n    "other",\n    "x-y",\n]\n'
                                         'latency_ns = 5000000\n'))
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0, r.stderr
    got = tomllib.loads(state.read_text())
    assert got["resend_from"] == ["smixer-snv"] and got["latency_ns"] == 5000000 and got["multicast"] == [
        {"slot": 0, "channels": [1, 2]}]
    assert state.read_text().count("resend_from") == 1


def test_none_removes_only_the_key_from_a_dlink_file(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text(DLINK_STATE.replace("[subscriptions]", 'resend_from = ["smixer-snv"]\n\n[subscriptions]'))
    r, _ = _install(tmp_path, "strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert tomllib.loads(state.read_text()) == tomllib.loads(DLINK_STATE)


def test_none_removes_our_own_file_and_is_silent_without_one(tmp_path):
    r, state = _install(tmp_path, "stream-snv")
    assert state.exists()
    r, _ = _install(tmp_path, "strih-snv")
    assert r.returncode == 0 and not state.exists() and "removed" in r.stdout, r.stdout + r.stderr
    r, _ = _install(tmp_path, "strih-snv")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", r.stdout + r.stderr


def test_none_leaves_a_dlink_file_without_the_key_untouched(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text(DLINK_STATE)
    os.chmod(state, 0o664)
    before = state.stat().st_mtime_ns
    r, _ = _install(tmp_path, "strih-snv")
    assert r.returncode == 0 and state.stat().st_mtime_ns == before and oct(state.stat().st_mode & 0o777) == "0o664"


def test_the_fact_on_below_dstack_v0_6_264_refuses(tmp_path):
    r, state = _install(tmp_path, "stream-snv", version="v0.6.247")
    assert r.returncode == 1 and not state.exists(), r.stdout + r.stderr
    assert "v0.6.264" in r.stderr and "v0.6.247" in r.stderr and "STRIH_DANTE_RESEND_FROM" in r.stderr, r.stderr


def test_none_below_v0_6_264_still_removes_the_key(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text(DLINK_STATE.replace("[subscriptions]", 'resend_from = ["smixer-snv"]\n\n[subscriptions]'))
    r, _ = _install(tmp_path, "strih-snv", version="v0.6.247")
    assert r.returncode == 0 and "resend_from" not in state.read_text(), r.stderr


def test_a_symlinked_state_file_is_refused(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    target = tmp_path / "elsewhere.toml"
    target.write_text(DLINK_STATE)
    state.symlink_to(target)
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 1 and "symlink" in r.stderr, r.stderr
    assert state.is_symlink() and target.read_text() == DLINK_STATE


def test_an_unparseable_state_file_is_refused_never_rewritten(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    state.write_text('name = "stream-obs\n')
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 1 and state.read_text() == 'name = "stream-obs\n', r.stderr


def test_a_key_already_as_wanted_is_never_rewritten_whatever_its_layout(tmp_path):
    state = tmp_path / "home" / ".camera-box" / "dante-input.state.toml"
    state.parent.mkdir(parents=True)
    text = 'resend_from = [\n  "SMIXER-SNV",\n]\n' + DLINK_STATE
    state.write_text(text)
    os.chmod(state, 0o664)
    before = state.stat().st_mtime_ns
    r, _ = _install(tmp_path, "stream-snv")
    assert r.returncode == 0 and "unchanged" in r.stdout, r.stdout + r.stderr
    assert state.read_text() == text and state.stat().st_mtime_ns == before
    assert oct(state.stat().st_mode & 0o777) == "0o664"


def test_the_refusal_comes_before_the_toml_is_written(tmp_path):
    site = tmp_path / "site.conf"
    site.write_text("RX1=Program L|mix-tx|MIX-L\nRX2=Program R|mix-tx|MIX-R\n")
    dest = tmp_path / "home" / ".camera-box" / "dante-input.toml"
    env = {"STRIH_DANTE_INPUT_SITE_FILE": site, "STRIH_DANTE_INPUT_TOML": dest, "STRIH_DANTE_INPUT_IFACE": "rig0.70",
           "STRIH_DANTE_RX_PIN_ROOT": tmp_path / "root", "STRIH_DANTE_PTP_OBS_PIN": _pin(tmp_path, "v0.6.247")}
    user, _ = _user()
    r = _bash('strih_box_load stream-snv >/dev/null\nstrih_dante_cpu_leftovers_remove() { :; }\n'
              'strih_dante_ptp_port_install() { echo PORT; }\nstrih_dante_input_install "$1" "$2"',
              user, tmp_path / "home", env=env)
    assert r.returncode == 1 and "v0.6.264" in r.stderr, r.stdout + r.stderr
    assert not dest.exists() and not dest.parent.exists() and "PORT" not in r.stdout, "a refusal writes nothing"


def test_a_box_that_leaves_dante_removes_only_our_state_file(tmp_path):
    r, state = _install(tmp_path, "stream-snv")
    assert state.exists()
    boxes = tmp_path / "boxes"
    boxes.mkdir()
    for f in BOXES.glob("*.env"):
        t = f.read_text()
        if f.stem == "stream-snv":   # its VBAN rollback shape: no program device, every Dante term none
            for k, v in (("STRIH_DANTE_DEVICES", "none"), ("STRIH_PROGRAM_VBAN_STREAMS", "stream"),
                         ("STRIH_PROGRAM_VBAN_PORT", "6980"), ("STRIH_PROGRAM_VBAN_RESERVE_MS", "80"),
                         ("STRIH_DANTE_NETWORK_LATENCY_MS", "none"), ("STRIH_DANTE_RECEIVE_BUFFER_MS", "none"),
                         ("STRIH_DANTE_TX", "none"), ("STRIH_DANTE_TX_TRACK", "none"), ("STRIH_DANTE_RESEND_FROM", "none"),
                         ("STRIH_DANTE_RX_WORK_MARGIN_MS", "none"),   # issue 1708
                         ("STRIH_PROGRAM_VBAN_LEG_ADDR", "10.77.7.204")):   # a VBAN-only leg is a fixed /32 (DHCP lane)
                lines = [("%s=%s" % (k, v)) if ln.startswith(k + "=") else ln for ln in t.splitlines()]
                t = "\n".join(lines) + "\n"
        (boxes / f.name).write_text(t)
    env = {"STRIH_BOXES_DIR": boxes, "STRIH_DANTE_INPUT_TOML": state.parent / "dante-input.toml",
           "STRIH_DANTE_RX_PIN_ROOT": tmp_path / "root"}
    body = ('strih_box_load stream-snv >/dev/null\nstrih_dante_cpu_leftovers_remove() { :; }\n'
            'strih_dante_ptp_port_remove() { :; }\nstrih_dante_input_install "$(id -un)" "$1"')
    r = _bash(body, tmp_path / "home", env=env)
    assert r.returncode == 0 and not state.exists() and "removed" in r.stdout, r.stdout + r.stderr
    state.write_text(DLINK_STATE)
    r = _bash(body, tmp_path / "home", env=env)
    assert r.returncode == 0 and state.read_text() == DLINK_STATE, "dlink's own file is left"


def test_step13_writes_the_state_after_the_toml():
    s = (SCRIPTS / "lib" / "strih-dante-input.sh").read_text()
    body = s[s.index("strih_dante_input_install() {"):]
    body = body[:body.index("\n}\n")]
    assert body.index("strih_dante_input_toml") < body.index("strih_dante_input_state_install")


# --- verify item 9 ------------------------------------------------------------------------------------------------

GRADER = 'ok() { echo "OK|$*"; }\nbad() { echo "BAD|$*"; }\nnote() { echo "NOTE|$*"; }\n'


def _state_grade(tmp_path, box, text, version="v0.6.264"):
    state = tmp_path / "s.toml"
    if text is not None:
        state.write_text(text)
    elif state.exists():
        state.unlink()   # "no state file": a previous call in the same test may have written one
    env = {"STRIH_DANTE_INPUT_STATE": state, "STRIH_DANTE_PTP_OBS_PIN": _pin(tmp_path, version)}
    return _bash(GRADER + 'strih_box_load "$1" >/dev/null\nstrih_dante_input_resend_state_grade "$2"', box,
                 tmp_path / "dante-input.toml", env=env)


def test_verify_passes_a_state_that_names_the_fact(tmp_path):
    r = _state_grade(tmp_path, "stream-snv", 'name = "stream-obs"\nrx = []\ntx = []\nresend_from = ["SMIXER-SNV"]\n')
    assert r.returncode == 0 and r.stdout.startswith("OK|(program-dante) resend state"), r.stdout + r.stderr


@pytest.mark.parametrize("text", [None, 'name = "stream-obs"\nrx = []\ntx = []\n',
                                  'name = "stream-obs"\nrx = []\ntx = []\nresend_from = ["other"]\n', "garbage ="])
def test_verify_fails_a_state_that_does_not_carry_the_link(tmp_path, text):
    r = _state_grade(tmp_path, "stream-snv", text)
    assert r.returncode == 0 and r.stdout.startswith("BAD|(program-dante) resend state"), r.stdout + r.stderr


def test_verify_fails_the_fact_on_below_the_pin(tmp_path):
    r = _state_grade(tmp_path, "stream-snv", 'name = "s"\nrx = []\ntx = []\nresend_from = ["smixer-snv"]\n', "v0.6.247")
    assert "BAD|" in r.stdout and "v0.6.264" in r.stdout, r.stdout


def test_verify_fails_a_link_the_facts_do_not_declare(tmp_path):
    r = _state_grade(tmp_path, "strih-snv", 'name = "strih-obs"\nrx = []\ntx = []\nresend_from = ["smixer-snv"]\n')
    assert r.stdout.startswith("BAD|(program-dante) resend state"), r.stdout
    for ok_text in (None, 'name = "strih-obs"\nrx = []\ntx = []\n'):
        r = _state_grade(tmp_path, "strih-snv", ok_text)
        assert r.stdout.startswith("OK|(program-dante) resend state"), r.stdout + r.stderr


def _log_grade(tmp_path, box, text):
    log = tmp_path / "obs.log"
    log.write_text(text)
    return _bash(GRADER + 'strih_box_load "$1" >/dev/null\nstrih_dante_input_resend_log_grade "$2"', box, log)


def test_verify_fails_links_off_when_the_fact_says_on(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", "12:00:00.000: dante-input start: config=x\n")
    assert r.returncode == 0 and "BAD|(program-dante) resend links" in r.stdout and "restart OBS" in r.stdout, r.stdout


def test_verify_passes_links_on_and_notes_the_counters(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", LINKS_ON + LAST_MINUTE)
    assert "OK|(program-dante) resend links: smixer-snv" in r.stdout, r.stdout
    note = [ln for ln in r.stdout.splitlines() if ln.startswith("NOTE|(program-dante) resend counters")]
    assert len(note) == 1 and "asked=4" in note[0] and "recovered=3" in note[0] and "too_late=1" in note[0], r.stdout
    assert "state=Granted" in note[0]


# dstack v0.6.313 (obs v0.4.103): no `links on` line, dlink asks every dstack source by itself and logs it by device
ASKS = ("00:35:01.816: dante-input dlink:  INFO dstack::subscribe: resend: the source's ARC record carries dstack_vers; "
        "asking it for a lease (dstack #524) slot=1 device=smixer-snv resend=10.77.7.32:31849\n")
GRANTED = ("00:35:01.855: dante-input dlink:  INFO dstack::resend::run: resend: lease granted, lost packets of the flow "
           "are asked again (dstack #524) slot=1 source=10.77.7.32:31849 lease_ms=3000 history=256\n")


def test_verify_passes_a_source_that_granted_its_lease_1650(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", ASKS + GRANTED)
    assert "OK|(program-dante) resend links: smixer-snv" in r.stdout and "BAD|" not in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("text", [ASKS, GRANTED, ASKS.replace("device=smixer-snv", "device=other") + GRANTED,
                                  ASKS.replace("device=smixer-snv", "device=smixer-snv2") + GRANTED,
                                  ASKS + GRANTED.replace("slot=1", "slot=2")])
def test_verify_fails_a_declared_source_without_a_lease_1650(tmp_path, text):
    r = _log_grade(tmp_path, "stream-snv", text)
    assert "BAD|(program-dante) resend links" in r.stdout and "smixer-snv" in r.stdout, r.stdout + r.stderr


def test_verify_needs_no_link_in_the_state_where_dlink_asks_by_itself_1650(tmp_path):
    text = 'name = "stream-obs"\nrx = []\ntx = []\n'
    assert _state_grade(tmp_path, "stream-snv", text, "v0.6.322").stdout.startswith("OK|(program-dante) resend state")
    assert _state_grade(tmp_path, "stream-snv", text, "v0.6.312").stdout.startswith("BAD|(program-dante) resend state")


def test_verify_fails_links_on_that_miss_a_declared_device(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", LINKS_ON.replace('"smixer-snv"', '"other"'))
    assert "BAD|(program-dante) resend links" in r.stdout, r.stdout


def test_verify_fails_a_low_latency_device_that_never_asks(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", LOW_LATENCY)
    assert "BAD|(program-dante) resend links" in r.stdout and "low_latency" in r.stdout, r.stdout


@pytest.mark.parametrize("warn", [
    "12:00:01.001: dante-input dlink:  WARN dstack::daemon::media::resend: resend: a link is on but the device has no "
    "resend port (no slot, no resend_port): nothing is asked (dstack #524)\n",
    "12:00:01.001: dante-input dlink:  WARN dstack::daemon::media::resend: resend server: its port cannot be bound, no "
    "resends served (dstack #524) port=31848 error=Address in use\n"])
def test_verify_fails_a_link_on_that_asks_nothing(tmp_path, warn):
    r = _log_grade(tmp_path, "stream-snv", LINKS_ON + warn)
    assert "BAD|(program-dante) resend links: on, but dlink asks nothing" in r.stdout, r.stdout


def test_verify_counts_the_source_side_refusals(tmp_path):
    r = _log_grade(tmp_path, "stream-snv", LINKS_ON + LAST_MINUTE
                   + "12:02:00.000: dante-input dlink:  INFO dstack::resend::run: resend: no WELCOME within a lease time "
                     "(or the lease ran out): no resends, normal audio goes on; still asking (dstack #524)\n")
    assert "OK|(program-dante) resend links: smixer-snv" in r.stdout and "1 no-WELCOME line(s)" in r.stdout, r.stdout


def test_verify_fails_links_on_where_the_fact_says_none(tmp_path):
    r = _log_grade(tmp_path, "strih-snv", LINKS_ON)
    assert "BAD|(program-dante) resend links" in r.stdout, r.stdout
    r = _log_grade(tmp_path, "strih-snv", "12:00:00.000: dante-input start: config=x\n")
    assert "OK|(program-dante) resend links" in r.stdout, r.stdout


def test_item9_runs_both_resend_rows():
    s = (SCRIPTS / "lib" / "strih-dante-input.sh").read_text()
    body = s[s.index("strih_dante_input_grade() {"):]
    body = body[:body.index("\n}\n")]
    assert "strih_dante_input_resend_state_grade" in body and "strih_dante_input_resend_log_grade" in body


def test_an_edit_that_would_touch_another_key_is_refused(tmp_path, monkeypatch):
    """The line edit is verified by re-parsing: a scanner bug that drops or changes any other key refuses."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("dante_state_resend_1553", SCRIPTS / "dante_state_resend.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    state = tmp_path / "s.toml"
    state.write_text(DLINK_STATE)
    real = m.upsert
    monkeypatch.setattr(m, "upsert", lambda text, names: real(text, names).replace("latency_ns = 5000000\n", ""))
    rc = m.main(["render", str(state), "--name", "stream-obs", "--rx", "Program L", "--rx", "Program R",
                 "--resend", "smixer-snv"])
    assert rc == 1 and state.read_text() == DLINK_STATE
