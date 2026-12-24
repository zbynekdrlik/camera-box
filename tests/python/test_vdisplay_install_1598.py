"""issue 1598: vstack's vdisplay onto a plain Linux media box (scripts/vdisplay-install.sh + scripts/lib/vdisplay-install.sh).

The box is the fake of vdisplay_install_fakes_1598 (a temp root + stubs, the program RUN there, no network);
the config is graded against vdisplay-config's own source at the pinned tag (tests/fixtures/vdisplay_pinned_1598,
verbatim, git blob ids checked), the unit against the tag's own unit file.
"""
import json
import re
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import vdisplay_install_fakes_1598 as V  # noqa: E402

sys.path.insert(0, str(V.REPO / "scripts"))
import vdisplay_readback as RB  # noqa: E402

LIB_RS = (V.FIX / "vdisplay-config-lib.rs").read_text()
CPUS_RS = (V.FIX / "vdisplay-config-cpus.rs").read_text()
CONFIG_PATH = "etc/vstack/vdisplay.json"
BIN_PATH = "usr/local/bin/vdisplay"
UNIT_PATH = "etc/systemd/system/vdisplay.service"


# ------------------------------------------------------------------------------------------------
# vdisplay-config's own shape, read from the pinned tag's source
# ------------------------------------------------------------------------------------------------

def _snake(name):
    return re.sub(r"(?<!^)([A-Z])", r"_\1", name).lower()


def rust_model(src=LIB_RS):
    structs = {}
    for m in re.finditer(r"((?:#\[[^\n]*\]\s*)*)pub struct (\w+) \{\n(.*?)\n\}", src, re.S):
        attrs, name, body = m.groups()
        # a retired key (`skip_serializing`, v0.1.46's dante_channel) is read and never written
        fields = re.findall(r"((?:^\s*#\[[^\n]*\]\n)*)^\s*pub (\w+): ([^\n]+),\s*$", body, re.M)
        structs[name] = ("deny_unknown_fields" in attrs, [(f, t) for at, f, t in fields if "skip_serializing" not in at])
    enums = {}
    for m in re.finditer(r'#\[serde\(rename_all = "(\w+)"\)\]\s*pub enum (\w+) \{\n(.*?)\n\}', src, re.S):
        rename, name, body = m.groups()
        variants = re.findall(r"^\s*([A-Z]\w*),\s*$", body, re.M)
        default = re.search(r"#\[default\]\s*(\w+),", body)
        enums[name] = ([v.lower() if rename == "lowercase" else _snake(v) for v in variants],
                       (default.group(1).lower() if rename == "lowercase" else _snake(default.group(1))) if default else None)
    consts = {k: float(v) for k, v in re.findall(r"pub const (\w+): \w+ = (-?[\d.]+);", src + CPUS_RS)}
    return structs, enums, consts


def _check_value(v, ty, model, at):
    structs, enums, _ = model
    ty = ty.strip()
    if ty.startswith("Option<"):
        return [] if v is None else _check_value(v, ty[7:-1], model, at)
    if ty in ("u32",):
        return [] if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else [f"{at}: {v!r} is no u32"]
    if ty == "f32":
        return [] if isinstance(v, (int, float)) and not isinstance(v, bool) else [f"{at}: {v!r} is no number"]
    if ty == "bool":
        return [] if isinstance(v, bool) else [f"{at}: {v!r} is no bool"]
    if ty == "String":
        return [] if isinstance(v, str) else [f"{at}: {v!r} is no string"]
    if ty.startswith("Vec<"):
        if not isinstance(v, list):
            return [f"{at}: {v!r} is no list"]
        return [e for i, x in enumerate(v) for e in _check_value(x, ty[4:-1], model, f"{at}[{i}]")]
    if "BTreeMap<String," in ty:
        if not isinstance(v, dict):
            return [f"{at}: {v!r} is no map"]
        inner = ty.split(",", 1)[1].rstrip(">").strip()
        return [e for k, x in v.items() for e in _check_value(x, inner, model, f"{at}.{k}")]
    if ty in enums:
        return [] if v in enums[ty][0] else [f"{at}: {v!r} is none of {enums[ty][0]}"]
    if ty in structs:
        if not isinstance(v, dict):
            return [f"{at}: {v!r} is no object"]
        deny, fields = structs[ty]
        names = [f for f, _ in fields]
        errs = []
        if deny and set(v) - set(names):
            errs.append(f"{at}: unknown keys {sorted(set(v) - set(names))} (deny_unknown_fields)")
        if list(v) != [n for n in names if n in v] or set(names) - set(v):
            errs.append(f"{at}: keys {list(v)} are not {ty}'s fields in serde order {names}")
        for f, fty in fields:
            if f in v:
                errs += _check_value(v[f], fty, model, f"{at}.{f}")
        return errs
    return [f"{at}: unknown type {ty}"]


def validate_config(cfg, model=None):
    """vdisplay-config's Config: the serde shape (every field, in order, deny_unknown_fields) + Config::validate."""
    model = model or rust_model()
    _, _, c = model
    errs = _check_value(cfg, "Config", model, "config")
    if errs:
        return errs
    if cfg["version"] != c["CONFIG_VERSION"]:
        errs.append(f"version {cfg['version']} is not {c['CONFIG_VERSION']}")
    cpus = cfg["cpus"]
    if cpus is not None and (not cpus or len(set(cpus)) != len(cpus) or max(cpus) >= c["CPUS_MAX"]):
        errs.append(f"cpus {cpus}: cpus::validate refuses it")
    if len(cfg["screens"]) > c["MAX_SCREENS"]:
        errs.append("too many screens")
    for key, s in cfg["screens"].items():
        if not key.strip() or (key.lower() == "auto" and key != "auto"):
            errs.append(f"screen key {key!r}")
        if s["video"]["ndi_source"] is not None and not s["video"]["ndi_source"].strip():
            errs.append("ndi_source blank")
        a = s["audio"]
        if a["source"] != "off" and not a["pcm"].strip():
            errs.append("audio.pcm blank")
        if not c["LATENCY_MIN_MS"] <= a["latency_ms"] <= c["LATENCY_MAX_MS"]:
            errs.append(f"latency_ms {a['latency_ms']}")
        if not c["GAIN_MIN_DB"] <= a["gain_db"] <= c["GAIN_MAX_DB"]:
            errs.append(f"gain_db {a['gain_db']}")
        if a["limiter_ceiling_dbfs"] is not None and not c["CEILING_MIN_DBFS"] <= a["limiter_ceiling_dbfs"] <= c["CEILING_MAX_DBFS"]:
            errs.append(f"limiter_ceiling_dbfs {a['limiter_ceiling_dbfs']}")
        o = s["output"]
        if not (o["card"] == "auto" or re.fullmatch(r"/dev/dri/card\d+", o["card"])):
            errs.append(f"output.card {o['card']!r}")
        m = re.fullmatch(r"(\d+)x(\d+)@(\d+)", o["mode"])
        if o["mode"] != "auto" and not (m and c["MODE_MIN_WIDTH"] <= int(m[1]) <= c["MODE_MAX_WIDTH"]
                                        and c["MODE_MIN_HEIGHT"] <= int(m[2]) <= c["MODE_MAX_HEIGHT"]
                                        and c["MODE_MIN_HZ"] <= int(m[3]) <= c["MODE_MAX_HZ"]):
            errs.append(f"output.mode {o['mode']!r}")
    return errs


def config_json(conn="HDMI-A-1", src=V.SOURCE, pcm="hdmi:CARD=PCH,DEV=0", card="/dev/dri/card1", cpus="0,1", bw="full"):
    r = V.run_lib('vdisplay_config_json "$@"', conn, src, pcm, card, cpus, bw)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_the_fixtures_are_the_pinned_tags_own_files():
    manifest = (V.FIX / "SOURCE.txt").read_text()
    assert re.search(r"^tag (\S+)$", manifest, re.M).group(1) == V.pin_values()["VDISPLAY_RELEASE_TAG"], \
        "issue 1598: the vdisplay pin moved; refresh tests/fixtures/vdisplay_pinned_1598 from the new tag"
    rows = re.findall(r"^(\S+\.(?:service|rs)) (\S+) ([0-9a-f]{40})$", manifest, re.M)
    assert len(rows) == 3
    for name, _path, blob in rows:
        got = subprocess.run(["git", "hash-object", str(V.FIX / name)], capture_output=True, text=True, check=True).stdout.strip()
        assert got == blob, f"{name} is not the tag's file (git blob {got} != {blob})"
    assert V.sha256((V.FIX / "vdisplay.service").read_bytes()) == V.pin_values()["VDISPLAY_UNIT_SHA256"]


def test_the_pinned_unit_matches_what_the_installer_writes_and_reads():
    unit = (V.FIX / "vdisplay.service").read_text()
    r = V.run_lib('printf "%s\\n%s\\n%s\\n" "$VDISPLAY_EXECSTART" "$VDISPLAY_PORT" "$VDISPLAY_NDI_DIR"')
    execstart, port, ndi = r.stdout.splitlines()
    assert execstart in unit.splitlines(), "the unit's ExecStart names the binary, config and port the lib uses"
    assert port == "8790"
    assert f"Environment=NDI_RUNTIME_DIR_V6={ndi}" in unit.splitlines(), "the NDI runtime goes where the unit loads it"
    assert not re.search(r"^User=", unit, re.M), "the unit runs as root (no User=): the installer needs no account"


def test_the_shape_reader_reads_the_pinned_source():
    structs, enums, consts = rust_model()
    assert [f for f, _ in structs["Config"][1]] == ["version", "cpus", "screens"]
    assert {"ScreenConfig", "VideoSettings", "AudioSettings", "OutputSettings"} <= set(structs)
    assert all(structs[n][0] for n in ("Config", "ScreenConfig", "VideoSettings", "AudioSettings", "OutputSettings"))
    assert enums["AudioSync"] == (["lowest_latency", "lip_sync"], "lowest_latency")
    assert consts["CONFIG_VERSION"] == 2 and consts["CPUS_MAX"] == 1024


def test_the_config_is_vdisplays_own_v2_shape_and_passes_its_validate():
    text = config_json()
    cfg = json.loads(text, object_pairs_hook=OrderedDict)
    assert validate_config(cfg) == []
    assert list(cfg["screens"]) == ["HDMI-A-1"]
    s = cfg["screens"]["HDMI-A-1"]
    assert s["video"]["ndi_source"] == V.SOURCE and s["audio"]["pcm"] == "hdmi:CARD=PCH,DEV=0"
    assert s["output"]["card"] == "/dev/dri/card1" and cfg["cpus"] == [0, 1]
    # the form vdisplay's to_json writes (serde_json pretty: 2 spaces, a final newline)
    assert text == json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    assert json.loads(config_json(cpus=""))["cpus"] is None


def test_the_config_keeps_vdisplays_own_defaults():
    a = json.loads(config_json())["screens"]["HDMI-A-1"]["audio"]
    assert a["latency_ms"] == int(re.search(r"fn default_latency_ms\(\) -> u32 \{\s*(\d+)\s*\}", LIB_RS).group(1))
    assert a["limiter_ceiling_dbfs"] == float(re.search(r"fn default_ceiling\(\) -> Option<f32> \{\s*Some\((-?[\d.]+)\)", LIB_RS).group(1))
    assert a["gain_db"] == float(re.search(r"gain_db: (-?[\d.]+),", LIB_RS).group(1))
    _, enums, _ = rust_model()
    assert a["sync"] == enums["AudioSync"][1] and a["source"] == enums["AudioSource"][1]


@pytest.mark.parametrize("mutate", [
    lambda c: c.update(version=1),
    lambda c: c.update(extra=1),
    lambda c: c["screens"]["HDMI-A-1"]["audio"].update(latency_ms=2000),
    lambda c: c["screens"]["HDMI-A-1"]["output"].update(card="/dev/fb0"),
    lambda c: c["screens"]["HDMI-A-1"]["audio"].update(source="dante"),
    lambda c: c.update(cpus=[0, 0]),
    lambda c: c["screens"]["HDMI-A-1"]["video"].update(bandwidth="half"),
    lambda c: c["screens"]["HDMI-A-1"].move_to_end("enabled"),
])
def test_the_shape_check_can_fail(mutate):
    cfg = json.loads(config_json(), object_pairs_hook=OrderedDict)
    mutate(cfg)
    assert validate_config(cfg) != []


def test_the_config_escapes_a_quote_and_a_backslash():
    src = 'BOX ("Q" \\ 1)'
    cfg = json.loads(config_json(src=src))
    assert cfg["screens"]["HDMI-A-1"]["video"]["ndi_source"] == src


# ------------------------------------------------------------------------------------------------
# pure functions
# ------------------------------------------------------------------------------------------------

def test_the_edid_and_eld_vendor_bytes_match_on_the_1424_fixtures():
    edid = V.run_lib('vdisplay_edid_vendor "$1"', V.fixture_1424("edid", "benq-hdmi0"))
    eld = V.run_lib('vdisplay_eld_vendor "$1"', V.fixture_1424("eld", "benq-card0-pcm3"))
    assert edid.stdout.strip() == eld.stdout.strip() == "09d12480"
    bmd = V.run_lib('vdisplay_edid_vendor "$1"', V.fixture_1424("edid", "blackmagic-hdmi1"))
    assert bmd.stdout.strip() == "09a40cbe"
    bad = V.fixture_1424("edid", "benq-hdmi0")
    bad = bad[:40] + ("00" if bad[40:42] != "00" else "01") + bad[42:]
    assert V.run_lib('vdisplay_edid_vendor "$1"', bad).returncode == 1, "a broken checksum is no EDID"
    assert V.run_lib('vdisplay_eld_vendor "$1"', "").returncode == 1, "an empty ELD = no monitor"


@pytest.mark.parametrize("lines,want,rc,out", [
    ("0 3 PCH 09d12480\n0 7 PCH -\n", "09d12480", 0, "0 3 PCH"),
    ("0 3 PCH 09d12480\n0 7 PCH 09a40cbe\n", "09a40cbe", 0, "0 7 PCH"),
    ("0 3 PCH -\n0 7 PCH -\n", "09d12480", 2, ""),
    ("0 3 PCH 09a40cbe\n", "09d12480", 3, ""),
    ("0 3 PCH 09d12480\n0 7 PCH 09d12480\n", "09d12480", 4, ""),
])
def test_the_pcm_pick_never_guesses(lines, want, rc, out):
    r = V.run_lib('printf "%s" "$1" | vdisplay_pick_pcm "$2"', lines, want)
    assert (r.returncode, r.stdout.strip()) == (rc, out)


def test_amixer_bytes_and_the_hdmi_alias():
    r = V.run_lib('printf "%s\\n" "numid=12,iface=PCM,name=\'ELD\',device=3" "  ; type=BYTES,count=2" "  : values=0x10,0xAb" | vdisplay_amixer_bytes')
    assert r.stdout.strip() == "10ab"
    empty = V.run_lib('printf "%s\\n" "  ; type=BYTES,count=0" "  : values=" | vdisplay_amixer_bytes')
    assert (empty.returncode, empty.stdout.strip()) == (0, "")
    assert V.run_lib('printf "x\\n" | vdisplay_amixer_bytes').returncode == 1
    devs = V.run_lib('for d in 3 7 8 9 10; do vdisplay_hdmi_dev "$d"; done; vdisplay_hdmi_dev 0 || echo none')
    assert devs.stdout.split() == ["0", "1", "2", "3", "4", "none"]


@pytest.mark.parametrize("text,want", [("0,1", "0,1"), ("0-1", "0,1"), ("0-1, 3", "0,1,3"), ("2,0", "2,0")])
def test_cpus_take_vdisplays_forms(text, want):
    r = V.run_lib('vdisplay_cpus_list "$1"', text)
    assert (r.returncode, r.stdout.strip()) == (0, want)


@pytest.mark.parametrize("text", ["", "1-0", "0,0", "a", "1024", "0,", ",0", "0-1-2"])
def test_cpus_refuse_what_vdisplay_refuses(text):
    assert V.run_lib('vdisplay_cpus_list "$1"', text).returncode == 1


@pytest.mark.parametrize("body", [
    "VDISPLAY_RELEASE_TAG=v0.1.46\nVDISPLAY_BINARY_SHA256={a}\n",
    "VDISPLAY_RELEASE_TAG=v0.1.46\nVDISPLAY_BINARY_SHA256={a}\nVDISPLAY_UNIT_SHA256={a}\nVDISPLAY_UNIT_SHA256={a}\n",
    "VDISPLAY_RELEASE_TAG=latest\nVDISPLAY_BINARY_SHA256={a}\nVDISPLAY_UNIT_SHA256={a}\n",
    "VDISPLAY_RELEASE_TAG=v0.1.46\nVDISPLAY_BINARY_SHA256=abc\nVDISPLAY_UNIT_SHA256={a}\n",
    "VDISPLAY_RELEASE_TAG=v0.1.46\nVDISPLAY_BINARY_SHA256={a}\nVDISPLAY_UNIT_SHA256={a}\nOTHER=1\n",
])
def test_the_pin_is_strict(tmp_path, body):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "vdisplay-release.pin").write_text(body.format(a="a" * 64))
    assert V.run_lib('vdisplay_pin "$1"', str(tmp_path)).returncode == 1


def test_the_repo_pin_reads():
    r = V.run_lib('vdisplay_pin "$1"', str(V.REPO))
    tag, bsha, usha = r.stdout.split()
    assert tag == "v1.9.45" and len(bsha) == len(usha) == 64


# ------------------------------------------------------------------------------------------------
# the CLI: usage refusals and the plan
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("screen", ["auto=STRIH-SNV (2ME PGM)", "HDMI1=STRIH-SNV (2ME PGM)", "hdmi-a-1=STRIH-SNV (2ME PGM)",
                                    "card1-HDMI-A-1=STRIH-SNV (2ME PGM)", "HDMI-A-0=STRIH-SNV (2ME PGM)",
                                    "HDMI-A-1=STRIH-SNV", "HDMI-A-1=", "HDMI-A-1"])
def test_an_unknown_connector_or_source_form_is_refused(tmp_path, screen):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run("--plan", "--box", "10.77.8.118", "--screen", screen, "--audio", "auto")
    assert r.returncode == 2, r.stdout + r.stderr
    assert cli.calls() == [] and cli.http() == []


@pytest.mark.parametrize("extra", [("--cpus", "1-0"), ("--audio", "hdmi:CARD=PCH;rm"), ("--bandwidth", "half"),
                                   ("--screen", "HDMI-A-2=STRIH-SNV (2ME PGM)"), ("--user", "Root!")])
def test_bad_arguments_are_refused_before_anything_runs(tmp_path, extra):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    args = ["--plan", "--box", "10.77.8.118", "--screen", f"HDMI-A-1={V.SOURCE}"]
    if extra[0] != "--audio":
        args += ["--audio", "auto"]
    r = cli.run(*args, *extra)
    assert r.returncode == 2, r.stdout + r.stderr
    assert cli.calls() == []


def test_the_plan_prints_every_remote_command_and_runs_none(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.PLAN, VDISPLAY_INSTALL_ROOT="", CAM_PW="s3cret-peer")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert cli.calls() == [] and cli.http() == [] and box.log() == [], "the plan contacts nothing"
    for n in range(1, 7):
        assert f"  [{n}] " in out
    assert "newlevel@10.77.8.118 true" in out
    assert "'sudo -S -p \"\" bash /tmp/vdisplay-install.XXXXXX'" in out
    assert "http://10.77.8.118:8790/api/status" in out and "http://10.77.8.118:8790/api/sources" in out
    program = out.split("----- program -----\n", 1)[1].split("----- end of program -----", 1)[0]
    assert subprocess.run(["bash", "-n"], input=program, text=True, capture_output=True).returncode == 0
    assert "s3cret-peer" not in out and "REDACTED-CAM_PW" in program, "the peer password never prints"
    assert "_vd_root=''" in program
    assert "_vd_url=https://github.com/zbynekdrlik/vstack/releases/download" in program
    assert f"_vd_tag={cli.tag}" in program
    assert "_vd_conn=HDMI-A-1" in program and "_vd_cpus=0,1" in program and "_vd_audio=auto" in program
    # setup-device's peer order: CAMERA_BOX_NDI_PEER first, then the CAMERA_SET cameras
    assert re.search(r"^_vd_ndi_peers='10\.77\.9\.61 ", program, re.M)
    assert "_vd_src='STRIH-SNV (2ME PGM)'" in program
    assert "root@10.77.9.61:/usr/lib/ndi/libndi.so.'*.*.*'" in program


# ------------------------------------------------------------------------------------------------
# --apply on the fake box
# ------------------------------------------------------------------------------------------------

def test_apply_installs_reads_back_and_a_second_apply_changes_nothing(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    mirror = cli.mirror()
    r = cli.run(*V.APPLY, mirror=mirror, BOX_PW="boxpw")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "AUDIO auto: HDMI-A-1's monitor (EDID vendor 09d12480) is on card 0 (PCH) PCM device 3 -> hdmi:CARD=PCH,DEV=0" in r.stdout
    assert "RESOLVED pcm=hdmi:CARD=PCH,DEV=0 card=/dev/dri/card1" in r.stdout
    assert "RESULT-BOX: changed=binary unit config enabled" in r.stdout
    assert box.path(BIN_PATH).read_text() == cli.binary and box.path(BIN_PATH).stat().st_mode & 0o777 == 0o755
    assert box.path(UNIT_PATH).read_bytes() == (V.FIX / "vdisplay.service").read_bytes()
    cfg = json.loads(box.path(CONFIG_PATH).read_text(), object_pairs_hook=OrderedDict)
    assert validate_config(cfg) == []
    assert box.path(CONFIG_PATH).read_text() == config_json()
    assert "vdisplay.service" in box.units()["enabled"] and "restart vdisplay.service" in box.units()["starts"]
    assert "READBACK vdisplay 1.9.45 on 10.77.8.118" in r.stdout and "RESULT-READBACK: ok" in r.stdout
    assert "NDI 'STRIH-SNV (2ME PGM)'" in r.stdout and "picture: received" in r.stdout and "sound: frames" in r.stdout
    assert r.stdout.rstrip().splitlines()[-1].startswith("RESULT: vdisplay v1.9.45 runs on 10.77.8.118")
    calls = cli.calls()
    assert (tmp_path / "cli" / "dev1" / "sudo-stdin").read_text() == "boxpw\n", "the sudo password goes on stdin"
    assert not any("boxpw" in c for c in calls), "never in argv"
    assert any(c.startswith("-e ssh") and c.endswith("rm -f -- /tmp/vdisplay-install.Ab12Cd") for c in calls)
    assert not (tmp_path / "cli" / "dev1" / "boxtmp" / "vdisplay-install.Ab12Cd").exists(), "the program file is removed"
    log1 = box.log()
    assert not any(c.startswith("apt-get") for c in log1), "every package already there: no apt"

    mtimes = {p: box.path(p).stat().st_mtime_ns for p in (BIN_PATH, UNIT_PATH, CONFIG_PATH)}
    cli.set_status([V.status(i) for i in range(1, 4)])
    r2 = cli.run(*V.APPLY, mirror=mirror)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "RESULT-BOX: changed=none" in r2.stdout
    new = box.log()[len(log1):]
    assert not any(c.startswith(("curl", "apt-get", "systemctl restart", "systemctl start", "systemctl enable",
                                 "systemctl daemon-reload")) for c in new), new
    assert {p: box.path(p).stat().st_mtime_ns for p in mtimes} == mtimes


def test_a_media_box_receives_ndi_over_one_tcp_connection(tmp_path):
    """Issue 1553: over UDP a new receiver of resolume-snv's graphics cost strih-snv frames of the same source."""
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    mirror = cli.mirror()
    r = cli.run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = box.path("etc/ndi/ndi-config.v1.json")
    off = {"recv": {"enable": False}}
    want = {"ndi": {"rudp": off, "tcp": off, "unicast": off}}
    assert json.loads(cfg.read_text()) == want
    assert "Environment=NDI_CONFIG_DIR=/etc/ndi" in (V.FIX / "vdisplay.service").read_text().splitlines()
    # another content is shown and replaced; the SDK reads the file at vdisplay's start, so it restarts
    cfg.write_text('{"ndi": {"networks": {"discovery": "10.0.0.1"}}}\n')
    n = len(box.units()["starts"])
    cli.set_status([V.status(i) for i in range(1, 4)])
    r = cli.run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0 and "RESULT-BOX: changed=ndi-config\n" in r.stdout, r.stdout + r.stderr
    assert "10.0.0.1" in r.stdout and json.loads(cfg.read_text()) == want
    assert box.units()["starts"][n:] == ["restart vdisplay.service"]


def test_apply_installs_missing_packages_and_a_config_change_restarts(tmp_path):
    box = V.Box(tmp_path / "box", installed=["curl", "ca-certificates"], enabled=(), active=())
    cli = V.Cli(tmp_path / "cli", box)
    mirror = cli.mirror()
    r = cli.run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0, r.stdout + r.stderr
    apt = [c for c in box.log() if c.startswith("apt-get")]
    assert apt == ["apt-get install -y --no-install-recommends avahi-daemon libavahi-client3 libavahi-common3 "
                   "libasound2t64 alsa-utils"]
    assert {"avahi-daemon.service", "vdisplay.service"} <= set(box.units()["enabled"]) & set(box.units()["active"])
    assert "changed=packages avahi-enabled avahi-started binary unit config enabled" in r.stdout
    n = len(box.units()["starts"])
    cli.set_status([V.status(i, pcm="hdmi:CARD=PCH,DEV=1") for i in range(1, 4)], V.sources(pcm="hdmi:CARD=PCH,DEV=1"))
    r2 = cli.run(*V.APPLY[:5], "--audio", "hdmi:CARD=PCH,DEV=1", "--cpus", "0,1", mirror=mirror)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "RESULT-BOX: changed=config" in r2.stdout
    assert box.units()["starts"][n:] == ["restart vdisplay.service"]
    assert json.loads(box.path(CONFIG_PATH).read_text())["screens"]["HDMI-A-1"]["audio"]["pcm"] == "hdmi:CARD=PCH,DEV=1"


def _nothing_installed(box):
    assert box.written() == [], box.written()
    assert "vdisplay.service" not in box.units()["enabled"]
    assert not any(c.startswith(("systemctl restart", "systemctl start vdisplay")) for c in box.log())


def test_a_sha_mismatch_installs_nothing(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror(binary_text=V.fake_binary("1.9.45") + "# tampered\n"))
    assert r.returncode == 1
    assert "FAIL: [issue 1598] sha256 mismatch for vdisplay-x86_64-linux v1.9.45" in r.stdout
    _nothing_installed(box)
    assert cli.http() == [], "no read-back after a failed program"


def test_a_release_without_the_asset_installs_nothing(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror(binary=False))
    assert r.returncode == 1
    assert "the download of vdisplay-x86_64-linux v1.9.45 failed" in r.stdout
    _nothing_installed(box)


def test_a_binary_that_names_another_version_is_not_installed(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box, binary_version="0.1.40")
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1
    assert "says 'vdisplay 0.1.40', not 'vdisplay 1.9.45'" in r.stdout
    _nothing_installed(box)


def test_a_read_only_box_is_installed_in_a_window_and_starts_after_it(tmp_path):
    """issue 1615: a media box is pulled from the mains, so its root is read-only."""
    box = V.Box(tmp_path / "box", installed=[])
    box.read_only()
    cli = V.Cli(tmp_path / "cli", box)
    mirror = cli.mirror()
    r = cli.run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log()
    assert V.starts_outside_the_window(log), log
    assert (box.state / "root-options").read_text().startswith("ro")
    assert len(box.written()) == 3
    (box.state / "log").write_text("")
    r = V.Cli(tmp_path / "again", box).run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout
    assert not [ln for ln in box.log() if ln.startswith("mount")], "nothing to write: no window"


def test_an_upgrade_on_a_read_only_box_stops_the_old_program_before_the_window_closes(tmp_path):
    """A running program whose file was replaced keeps the old one open, and the root could not go back to ro."""
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    mirror = cli.mirror()
    assert cli.run(*V.APPLY, mirror=mirror).returncode == 0
    box.path("usr/local/bin/vdisplay").write_text("old\n")
    box.read_only()
    r = V.Cli(tmp_path / "again", box).run(*V.APPLY, mirror=mirror)
    assert r.returncode == 0, r.stdout + r.stderr
    log = [ln for ln in box.log() if ln.startswith("mount") or "stop vdisplay" in ln or "start vdisplay" in ln]
    assert log == ["mount -o remount,rw /", "systemctl stop vdisplay.service", "mount -o remount,ro /",
                   "systemctl restart vdisplay.service"], log


def test_a_camera_box_given_by_address_is_refused_before_any_write(tmp_path):
    """Its HDMI and its cores have their own program (--box camN); until issue 1615 the ro root alone refused it."""
    box = V.Box(tmp_path / "box", installed=[])
    unit = box.path("etc/systemd/system/vcapture.service")
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Service]\n")
    box.read_only()
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1 and "is a camera box" in r.stdout
    _nothing_installed(box)
    assert box.log() == []


def test_a_root_that_stays_writable_is_named_and_a_failed_install_closes_its_window(tmp_path):
    box = V.Box(tmp_path / "box", installed=[])
    box.read_only()
    cli = V.Cli(tmp_path / "cli", box, binary_version="0.1.40")
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1 and "says 'vdisplay 0.1.40'" in r.stdout
    assert (box.state / "root-options").read_text().startswith("ro"), "the window was left open"
    _nothing_installed(box)
    cli = V.Cli(tmp_path / "cli2", box)
    (box.state / "ro-busy").write_text("")
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1 and "root is NOT read-only after the remount-rw window" in r.stdout + r.stderr
    assert "systemctl restart vdisplay.service" not in box.log()


def test_an_upgrade_that_fails_half_way_still_closes_the_window_and_the_program_runs_again(tmp_path):
    """issue 1615: the new binary is in place, the unit's download fails; the old program still holds its file."""
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    assert cli.run(*V.APPLY, mirror=cli.mirror()).returncode == 0
    box.path("usr/local/bin/vdisplay").write_text("old\n")
    box.path("etc/systemd/system/vdisplay.service").write_text("old\n")
    (box.state / "ro-held-by").write_text("vdisplay.service")
    box.read_only_held()
    again = V.Cli(tmp_path / "again", box)
    r = again.run(*V.APPLY, mirror=again.mirror(unit=False))
    assert r.returncode == 1 and "the unit was not installed" in r.stdout
    assert (box.state / "root-options").read_text().startswith("ro"), "the root was left writable"
    assert "vdisplay.service" in json.loads((box.state / "units.json").read_text())["active"], "left stopped"
    assert V.starts_outside_the_window(box.log()), box.log()


def test_a_connector_the_box_lacks_is_refused_naming_its_connectors(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run("--apply", "--box", "10.77.8.118", "--screen", f"HDMI-A-3={V.SOURCE}", "--audio", "auto", mirror=cli.mirror())
    assert r.returncode == 1
    assert "has no DRM connector HDMI-A-3; its connectors: card1-HDMI-A-1 card1-HDMI-A-2" in r.stdout
    _nothing_installed(box)
    assert box.log() == []


def test_a_port_without_a_monitor_is_refused_by_name(tmp_path):
    """`mode: auto` on an empty port has no usable mode and reads health bad (cam1, 15.12.2026)."""
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run("--apply", "--box", "10.77.8.118", "--screen", f"HDMI-A-2={V.SOURCE}", "--audio", "off", mirror=cli.mirror())
    assert r.returncode == 1 and "HDMI-A-2 of mediabox-test has no monitor" in r.stdout, r.stdout
    _nothing_installed(box)
    assert box.log() == []


def test_a_core_that_is_not_online_is_refused(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY[:-1], "0-2", mirror=cli.mirror())
    assert r.returncode == 1 and "core 2 is not online" in r.stdout
    _nothing_installed(box)


def test_no_ndi_runtime_and_no_peer_serving_it_is_refused(tmp_path):
    box = V.Box(tmp_path / "box", ndi=False)
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror(), FAKE_PEERS_UP="10.77.9.62")
    assert r.returncode == 1
    assert "could not obtain the NDI runtime (libndi.so.6) on mediabox-test from the cambox peers [10.77.9.61 10.77.9.62" in r.stdout
    log = box.log()
    assert "probe 10.77.9.61" in log and "probe 10.77.9.62" in log
    scp = [c for c in log if c.startswith("box-sshpass")]
    assert len(scp) == 1 and "root@10.77.9.62:/usr/lib/ndi/libndi.so.*.*.*" in scp[0], "only the answering peer is copied from"
    _nothing_installed(box)


def test_an_ndi_runtime_off_the_fleet_pin_is_refused(tmp_path):
    box = V.Box(tmp_path / "box", ndi=False)
    nd = box.path("usr/lib/ndi")
    nd.mkdir(parents=True)
    (nd / "libndi.so.6.2.1").write_text("old\n")
    (nd / "libndi.so.6").symlink_to("libndi.so.6.2.1")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1 and "is 'libndi.so.6.2.1', not the fleet NDI runtime 6.3.2" in r.stdout
    _nothing_installed(box)


def test_audio_auto_without_a_monitor_eld_is_refused(tmp_path):
    box = V.Box(tmp_path / "box", elds={(0, 3): "", (0, 7): ""})
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 1 and "no HDMI/DP PCM of mediabox-test reports a monitor (no ELD)" in r.stdout
    _nothing_installed(box)


def test_audio_auto_picks_the_pcm_the_monitor_moved_to(tmp_path):
    # the dynamic pcm assignment put HDMI-A-1's monitor on the second HDMI PCM (device 7)
    box = V.Box(tmp_path / "box", elds={(0, 3): "", (0, 7): V.fixture_1424("eld", "benq-card0-pcm3")})
    cli = V.Cli(tmp_path / "cli", box)
    cli.set_status([V.status(i, pcm="hdmi:CARD=PCH,DEV=1") for i in range(1, 4)], V.sources(pcm="hdmi:CARD=PCH,DEV=1"))
    r = cli.run(*V.APPLY, mirror=cli.mirror())
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESOLVED pcm=hdmi:CARD=PCH,DEV=1 card=/dev/dri/card1" in r.stdout


def test_an_explicit_pcm_the_box_does_not_list_is_refused(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY[:5], "--audio", "hdmi:CARD=PCH,DEV=7", mirror=cli.mirror())
    assert r.returncode == 1 and "'hdmi:CARD=PCH,DEV=7' is no ALSA playback PCM of mediabox-test" in r.stdout
    _nothing_installed(box)


def test_an_unreachable_box_is_refused_untouched(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run(*V.APPLY, mirror=cli.mirror(), FAKE_UNREACHABLE="1")
    assert r.returncode == 1 and "is unreachable over ssh" in r.stderr
    _nothing_installed(box)


# ------------------------------------------------------------------------------------------------
# the read-back
# ------------------------------------------------------------------------------------------------

def _apply_with(tmp_path, statuses, src=None, **env):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box, statuses=statuses, src=src)
    return cli.run(*V.APPLY, mirror=cli.mirror(), **env), cli


def test_readback_fails_when_the_sound_never_moves(tmp_path):
    seq = [V.status(i) for i in range(1, 8)]
    for i, s in enumerate(seq):
        s["screens"]["HDMI-A-1"]["totals"]["audio_frames"] = 470
    r, cli = _apply_with(tmp_path, seq)
    assert r.returncode == 1
    assert "no new sound on screen HDMI-A-1" in r.stdout
    assert "FAIL: [issue 1598] the picture and the sound did not both flow" in r.stdout
    assert len([h for h in cli.http() if h.endswith("/api/status")]) == 6, "bounded by VDISPLAY_READBACK_TRIES"


def test_readback_fails_on_another_source_a_bad_health_or_another_version(tmp_path):
    r, _ = _apply_with(tmp_path / "a", [V.status(i, connected="STRIH-SNV (interkom)") for i in range(1, 8)])
    assert r.returncode == 1 and "is connected to 'STRIH-SNV (interkom)'" in r.stdout
    r, _ = _apply_with(tmp_path / "b", [V.status(i, health="bad", problems=["no pictures reach the output"]) for i in range(1, 4)])
    assert r.returncode == 1 and "vdisplay judges itself bad" in r.stdout and "HDMI-A-1: no pictures reach the output" in r.stdout
    r, _ = _apply_with(tmp_path / "c", [V.status(i, version="0.1.40") for i in range(1, 4)])
    assert r.returncode == 1 and "vdisplay reports version '0.1.40', the pin installs '1.9.45'" in r.stdout


def test_readback_fails_when_vdisplay_does_not_list_the_pcm(tmp_path):
    r, _ = _apply_with(tmp_path, [V.status(i) for i in range(1, 4)], src=V.sources(pcm="hdmi:CARD=PCH,DEV=2"))
    assert r.returncode == 1 and "vdisplay's own ALSA listing has no hdmi:CARD=PCH,DEV=0" in r.stdout


def test_readback_warns_but_passes_on_warn(tmp_path):
    r, _ = _apply_with(tmp_path, [V.status(i, health="warn", problems=["underruns 0.4/s"]) for i in range(1, 4)])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARNING: [issue 1598] vdisplay judges itself warn" in r.stdout and "RESULT-READBACK: ok with 1 warning(s)" in r.stdout


def test_a_vdisplay_switched_off_on_purpose_is_a_note(tmp_path):
    """issue 1602: its own on/off; no picture and no sound are expected, the version still is."""
    seq = [{**V.status(i), "state": "off", "screens": {}} for i in range(1, 4)]
    r, _ = _apply_with(tmp_path / "a", seq)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "switched off by its own on/off" in r.stdout and "FAIL" not in r.stdout
    r, _ = _apply_with(tmp_path / "b", [{**s, "version": "0.1.40"} for s in seq])
    assert r.returncode == 1 and "vdisplay reports version '0.1.40'" in r.stdout


def test_readback_fails_when_the_api_is_unreachable(tmp_path):
    r, _ = _apply_with(tmp_path, [V.status(1)], FAKE_HTTP_DOWN="1")
    assert r.returncode == 1
    assert "GET http://10.77.8.118:8790/api/status failed" in r.stdout and "no status was read from vdisplay" in r.stdout


# --- the box's clock (the 15.12.2026 defect: vdisplay reported installed on a box without dsync) ----

@pytest.mark.parametrize("mode,why", [("missing", "no dsync answers"), ("unlocked", "dsync is not locked")])
def test_no_success_on_a_box_whose_dsync_is_missing_or_not_locked(tmp_path, mode, why):
    r, _ = _apply_with(tmp_path, [V.status(i) for i in range(1, 4)], FAKE_DSYNC=mode)
    out = r.stdout + r.stderr
    assert r.returncode == 1, out
    assert "RESULT-READBACK: ok" in r.stdout, "vdisplay itself is fine: only the clock fails"
    last = out.rstrip().splitlines()[-1]
    assert last.startswith("RESULT: FAILED") and why in last, out
    assert "scripts/mediabox-dsync.sh --apply --box" in last, last
    assert "RESULT: vdisplay" not in out


def test_the_clock_failure_names_the_box_of_the_address(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    cli.set_status([V.status(i, sound="off") for i in range(1, 4)])
    args = ["--apply", "--box", "10.77.9.27", "--screen", f"HDMI-A-1={V.SOURCE}", "--audio", "off"]
    r = cli.run(*args, mirror=cli.mirror(), FAKE_DSYNC="missing")
    assert r.returncode == 1
    assert "scripts/mediabox-dsync.sh --apply --box mediabox-besiedka-snv" in r.stderr, r.stderr


# --- the box's network (its two netplan files were typed by hand until 15.12.2026) --------------------

def _at(argv, addr):
    """The same run on ADDR; besiedka's sound is declared off (dlisten plays there), so its runs say so."""
    swap = {"10.77.8.118": addr, **({"auto": "off"} if addr == "10.77.9.27" else {})}
    return [swap.get(a, a) for a in argv]


def _apply_at(tmp_path, addr, **env):
    cli = V.Cli(tmp_path / "cli", V.Box(tmp_path / "box"))
    if addr == "10.77.9.27":
        cli.set_status([V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run(*_at(V.APPLY, addr), mirror=cli.mirror(), **env)
    net = cli.fake / "net-calls"
    return r, net.read_text().splitlines() if net.exists() else []


def test_success_needs_the_boxs_network_verified(tmp_path):
    r, net = _apply_at(tmp_path, "10.77.9.27", BOX_PW="boxpw")
    assert r.returncode == 0, r.stdout + r.stderr
    assert net == ["--verify --box mediabox-besiedka-snv --user newlevel pw=boxpw"]


def test_no_success_on_a_box_whose_network_is_not_the_standard_one(tmp_path):
    r, _ = _apply_at(tmp_path, "10.77.9.27", FAKE_NET_RC="1")
    last = (r.stdout + r.stderr).rstrip().splitlines()[-1]
    assert r.returncode == 1 and last.startswith("RESULT: FAILED"), last
    assert "scripts/mediabox-net.sh --apply --box mediabox-besiedka-snv" in last
    assert "RESULT: vdisplay" not in r.stdout


def test_no_success_on_a_box_with_an_open_dante_leg(tmp_path):
    """dstack issue 609, 15.12.2026: besiedka heard RESOLUME-SNV at its Dante address and showed no picture."""
    r, _ = _apply_at(tmp_path, "10.77.9.27", FAKE_DANTE_RC="1", BOX_PW="boxpw")
    last = (r.stdout + r.stderr).rstrip().splitlines()[-1]
    assert r.returncode == 1 and last.startswith("RESULT: FAILED"), last
    assert "scripts/mediabox-dante-filter.sh --apply --box mediabox-besiedka-snv" in last
    calls = (tmp_path / "cli" / "dev1" / "dante-calls").read_text().splitlines()
    assert calls == ["--verify --box mediabox-besiedka-snv --user newlevel pw=boxpw"]


def test_an_unreadable_dante_leg_is_not_called_open(tmp_path):
    r, _ = _apply_at(tmp_path, "10.77.9.27", FAKE_DANTE_RC="3")
    last = (r.stdout + r.stderr).rstrip().splitlines()[-1]
    assert r.returncode == 1 and last.startswith("RESULT: FAILED") and "could not be checked" in last, last
    assert "is open" not in last


def test_the_plan_names_the_network_check(tmp_path):
    cli = V.Cli(tmp_path / "cli", V.Box(tmp_path / "box"))
    out = cli.run(*_at(V.PLAN, "10.77.9.27")).stdout
    assert "scripts/mediabox-net.sh --verify --box mediabox-besiedka-snv" in out
    assert "no network check" in cli.run(*V.PLAN).stdout


def test_an_address_of_no_known_box_is_said_not_graded(tmp_path):
    r, net = _apply_at(tmp_path, "10.77.8.118")
    assert r.returncode == 0 and net == [], r.stdout + r.stderr
    assert "WARNING: [issue 1598] 10.77.8.118 is no box of scripts/mediabox-boxes/" in r.stdout + r.stderr


def test_the_plan_names_the_clock_read(tmp_path):
    cli = V.Cli(tmp_path / "cli", V.Box(tmp_path / "box"))
    assert "http://10.77.8.118:8898/status" in cli.run(*V.PLAN).stdout


# --- sound off, a declared value (vstack#76: dlisten plays the sound of mediabox-besiedka-snv) ------------

BESIEDKA = "mediabox-besiedka-snv"


def test_the_committed_besiedka_row_plays_the_ndi_sound_on_its_hdmi_pcm():
    # owner 18.12.2026 (vstack#51): besiedka's sound comes over NDI through vdisplay, no dlisten; the other
    # tests of this section run on a test copy where its row is still off (vdisplay_install_fakes_1598.Cli)
    rows = (HERE.parent.parent / "scripts" / "vdisplay-screens.txt").read_text().splitlines()
    row = [r for r in rows if r.startswith(BESIEDKA + " |")]
    assert row == [BESIEDKA + " | HDMI-A-1 | STRIH-SNV (2ME PGM) | plughw:CARD=PCH,DEV=3 | 0,1 | full"], row
    facts = (HERE.parent.parent / "scripts" / "mediabox-boxes" / (BESIEDKA + ".env")).read_text()
    assert "MEDIABOX_SERVICES=vdisplay dsync mediabox-status\n" in facts and "dlisten" not in facts.split("MEDIABOX_SERVICES=")[1]


def test_sound_off_is_vdisplays_own_off_and_names_no_pcm():
    cfg = json.loads(config_json(pcm="off"), object_pairs_hook=OrderedDict)
    assert validate_config(cfg) == []
    a = cfg["screens"]["HDMI-A-1"]["audio"]
    assert a["source"] == "off" and a["pcm"] == re.search(r'fn default_pcm\(\) -> String \{\s*"(\w+)"', LIB_RS).group(1)
    assert "dante_channel" not in a, "retired in v0.1.46: never written back"


def test_the_declared_box_is_installed_by_name_with_its_sound_off(tmp_path):
    box = V.Box(tmp_path / "box", elds={(0, 3): "", (0, 7): ""})  # no monitor sound needed
    cli = V.Cli(tmp_path / "cli", box, statuses=[V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror())
    assert r.returncode == 0, r.stdout + r.stderr
    assert any("newlevel@10.77.9.27" in c for c in cli.calls())
    cfg = json.loads(box.path(CONFIG_PATH).read_text())
    assert cfg["screens"]["HDMI-A-1"]["audio"]["source"] == "off" and cfg["cpus"] == [0, 1]
    assert "RESOLVED pcm=off " in r.stdout and "its sound off" in r.stdout
    n = len(box.units()["starts"])
    cli.set_status([V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert len(box.units()["starts"]) == n


PICKED = "RESOLUME-SNV (SP-program)"


def _picked_on_the_box(tmp_path, text=None):
    """besiedka installed from its row, then PICKED saved over vdisplay's API (Companion's button)."""
    box = V.Box(tmp_path / "box", elds={(0, 3): "", (0, 7): ""})
    cli = V.Cli(tmp_path / "cli", box, statuses=[V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror())
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = box.path(CONFIG_PATH)
    cfg.write_text(cfg.read_text().replace(V.SOURCE, PICKED) if text is None else text)
    cli.set_status([V.status(i, source=PICKED, sound="off") for i in range(1, 4)])
    return box, cli


def test_a_repeated_apply_keeps_the_source_the_operator_picked(tmp_path):
    box, cli = _picked_on_the_box(tmp_path)
    n = len(box.units()["starts"])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert PICKED in box.path(CONFIG_PATH).read_text() and len(box.units()["starts"]) == n
    assert f"shows '{PICKED}'" in r.stdout and "picked on the box" in r.stdout


def test_a_repeated_apply_keeps_the_delay_and_gain_set_on_the_box(tmp_path):
    """22.12.2026: the install of a new version put besiedka's sound delay from 120 back to 60 ms."""
    box, cli = _picked_on_the_box(tmp_path)
    cfg = box.path(CONFIG_PATH)
    tuned = cfg.read_text().replace('"latency_ms": 60', '"latency_ms": 120').replace('"gain_db": 0.0', '"gain_db": -3.5')
    assert tuned != cfg.read_text()
    cfg.write_text(tuned)
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert cfg.read_text() == tuned
    assert "latency_ms 120, gain_db -3.5" in r.stdout and "they stay" in r.stdout
    cli.set_status([V.status(i, source=PICKED, sound="off") for i in range(1, 4)])
    cfg.write_text(tuned.replace("120", '"x"').replace("-3.5", "1e9"))      # not a number vdisplay writes
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0, r.stdout + r.stderr
    assert '"latency_ms": 60' in cfg.read_text() and '"gain_db": 0.0' in cfg.read_text()


def test_a_repeated_apply_keeps_the_wall_reserve_set_on_the_box(tmp_path):
    """vdisplay v1.9.29 (vstack#130): `null` = the screen plays alone; a wall's reserve is set on the box."""
    box, cli = _picked_on_the_box(tmp_path)
    cfg = box.path(CONFIG_PATH)
    tuned = cfg.read_text().replace('"wall_reserve_ms": null', '"wall_reserve_ms": 30')
    assert tuned != cfg.read_text()
    cfg.write_text(tuned)
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert cfg.read_text() == tuned and "wall_reserve_ms 30" in r.stdout


def test_a_repeated_apply_keeps_the_receiving_library_and_the_return_wait_set_on_the_box(tmp_path):
    """vdisplay v1.9.45 (issue 1664): the library that receives and the wait after a loss are set over its API."""
    box, cli = _picked_on_the_box(tmp_path)
    cfg = box.path(CONFIG_PATH)
    for library, wait in (("nstack", "20"), ("nstack", "null"), ("sdk", "45")):
        tuned = re.sub(r'"library": "\w+"', f'"library": "{library}"', cfg.read_text())
        tuned = re.sub(r'"return_wait_s": \w+', f'"return_wait_s": {wait}', tuned)
        assert f'"library": "{library}"' in tuned and f'"return_wait_s": {wait}' in tuned
        cfg.write_text(tuned)
        cli.set_status([V.status(i, source=PICKED, sound="off") for i in range(1, 4)])
        r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
        assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
        assert cfg.read_text() == tuned and f"library {library}, return_wait_s {wait}" in r.stdout
    cfg.write_text(tuned.replace('"library": "sdk"', '"library": "other"').replace(": 45", ": 999"))
    cli.set_status([V.status(i, source=PICKED, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0, r.stdout + r.stderr
    assert '"library": "sdk"' in cfg.read_text() and '"return_wait_s": 20' in cfg.read_text()


def test_verify_grades_the_source_the_operator_picked(tmp_path):
    _, cli = _picked_on_the_box(tmp_path)
    n = len(cli.calls())
    r = cli.run("--verify", "--box", BESIEDKA)
    assert r.returncode == 0 and f"NDI '{PICKED}'" in r.stdout, r.stdout + r.stderr
    assert len(cli.calls()) == n, "--verify opens no ssh"
    cli.set_status([V.status(i, source=PICKED, connected=V.SOURCE, sound="off") for i in range(1, 4)])
    r = cli.run("--verify", "--box", BESIEDKA)
    assert r.returncode == 1 and f"is not connected to '{PICKED}'" in r.stdout, "picked, not shown"


@pytest.mark.parametrize("text", ["{broken", "[]", '{"screens": {"HDMI-A-1": {"video": {"ndi_source": null}}}}',
                                  '{"screens": {"HDMI-A-1": {"video": {"ndi_source": "no name form"}}}}',
                                  '{"screens": {"HDMI-A-2": {"video": {"ndi_source": "A (B)"}}}}'])
def test_a_config_without_a_usable_source_gets_the_declared_one(tmp_path, text):
    box, cli = _picked_on_the_box(tmp_path, text)
    cli.set_status([V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=config" in r.stdout, r.stdout + r.stderr
    assert V.SOURCE in box.path(CONFIG_PATH).read_text()


def test_a_config_that_cannot_be_read_stops_the_apply(tmp_path):
    box, cli = _picked_on_the_box(tmp_path)
    r = cli.run("--apply", "--box", BESIEDKA, mirror=cli.mirror_again(), FAKE_CFG_READ_FAILS="1")
    assert r.returncode == 1 and "nothing was changed" in r.stderr, r.stdout + r.stderr
    assert PICKED in box.path(CONFIG_PATH).read_text()


def test_an_explicit_screen_still_writes_its_source(tmp_path):
    box, cli = _picked_on_the_box(tmp_path)
    cli.set_status([V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--apply", "--box", "10.77.9.27", "--screen", f"HDMI-A-1={V.SOURCE}", "--audio", "off", "--cpus", "0,1",
                mirror=cli.mirror_again())
    assert r.returncode == 0 and "RESULT-BOX: changed=config" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("audio", ["auto", "hdmi:CARD=PCH,DEV=0"])
def test_a_box_declared_silent_never_gets_its_sound_back(tmp_path, audio):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box)
    r = cli.run("--apply", "--box", "10.77.9.27", "--screen", f"HDMI-A-1={V.SOURCE}", "--audio", audio, mirror=cli.mirror())
    assert r.returncode == 2 and "scripts/vdisplay-screens.txt" in r.stderr and "off" in r.stderr, r.stderr
    assert cli.calls() == []


def test_a_box_name_takes_only_its_declared_settings(tmp_path):
    cli = V.Cli(tmp_path / "cli", V.Box(tmp_path / "box"))
    for args in (("--box", BESIEDKA, "--screen", f"HDMI-A-1={V.SOURCE}"), ("--box", BESIEDKA, "--audio", "auto"),
                 ("--box", BESIEDKA, "--cpus", "0"), ("--box", "strih-snv"), ("--box", "10.77.8.118")):
        r = cli.run("--plan", *args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    assert cli.calls() == []


def test_verify_reads_the_box_back_and_installs_nothing(tmp_path):
    box = V.Box(tmp_path / "box")
    cli = V.Cli(tmp_path / "cli", box, statuses=[V.status(i, sound="off") for i in range(1, 4)])
    r = cli.run("--verify", "--box", BESIEDKA)
    assert r.returncode == 0 and "RESULT-READBACK: ok" in r.stdout, r.stdout + r.stderr
    assert cli.calls() == [] and box.log() == []
    cli.set_status([V.status(i) for i in range(1, 4)])
    r = cli.run("--verify", "--box", BESIEDKA)
    assert r.returncode == 1 and "runs another config" in r.stdout, "the sound is on, declared off"


def test_flowing_without_sound_needs_the_picture_only():
    a, b = V.status(1, sound="off"), V.status(2, sound="off")
    assert RB.flowing(a, b, "HDMI-A-1", V.SOURCE)[0] is False
    assert RB.flowing(a, b, "HDMI-A-1", V.SOURCE, sound=False)[0] is True
    assert RB.flowing(b, b, "HDMI-A-1", V.SOURCE, sound=False)[0] is False


def test_flowing_needs_the_full_health_window():
    prev, now = V.status(1), V.status(2, window=False)
    assert RB.flowing(prev, now, "HDMI-A-1", V.SOURCE)[0] is False
    assert RB.flowing(prev, V.status(2), "HDMI-A-1", V.SOURCE) == (True, f"screen HDMI-A-1 shows {V.SOURCE!r}: picture and sound move, health window full")
    assert RB.flowing(V.status(2), V.status(2), "HDMI-A-1", V.SOURCE)[0] is False, "counters that stand still"


def test_report_fails_on_a_config_error_or_another_config():
    lines, rc = RB.report(V.status(2, config_error="screens.HDMI-A-1.audio.pcm: empty"), V.sources(), "HDMI-A-1",
                          V.SOURCE, "hdmi:CARD=PCH,DEV=0", "1.9.45", "box", "yes")
    assert rc == 1 and any("refused its config file" in ln for ln in lines)
    lines, rc = RB.report(V.status(2, pcm="default"), V.sources(), "HDMI-A-1", V.SOURCE, "hdmi:CARD=PCH,DEV=0",
                          "1.9.45", "box", "yes")
    assert rc == 1 and any("runs another config" in ln for ln in lines)
    lines, rc = RB.report(V.status(2), V.sources(), "HDMI-A-1", V.SOURCE, "hdmi:CARD=PCH,DEV=0", "1.9.45", "box", "yes")
    assert rc == 0 and lines[-1] == "RESULT-READBACK: ok"
