"""issue 1602: the media-box services facts and the manifest generator (scripts/mediabox_manifest.py).

The real facts (scripts/mediabox-services/*.env, scripts/mediabox-boxes/*.env) must load, agree with the
facts the boxes already have elsewhere (scripts/strih-boxes/*.env, camera_resolve + CAMERA_INTERCOM_MODES in
scripts/camera-set.sh, the strih boxes' cambox relays), and every malformed fact refuses the load by name.
The Rust side loads every generated manifest in crates/mediabox-status/tests/manifest_from_facts.rs.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))

import mediabox_manifest as M  # noqa: E402
# issue 1584: the SNV boxes' addresses come from their facts, never typed here.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from snv_facts_1584 import STRIH_SNV  # noqa: E402

GEN = SCRIPTS / "mediabox_manifest.py"


def run(*args):
    return subprocess.run([sys.executable, str(GEN), *args], capture_output=True, text=True, check=False)


def strih_facts():
    """{box: {KEY: value}} of scripts/strih-boxes/*.env (plain line read, the loader's grammar)."""
    out = {}
    for f in sorted((SCRIPTS / "strih-boxes").glob("*.env")):
        facts = {}
        for line in f.read_text().splitlines():
            if line.startswith("STRIH_") and "=" in line:
                k, _, v = line.partition("=")
                facts[k] = v
        out[f.stem] = facts
    return out


def camera_set(expr):
    """Evaluate EXPR after sourcing scripts/camera-set.sh (the one camera table)."""
    r = subprocess.run(["bash", "-c", f'. "{SCRIPTS}/camera-set.sh" >/dev/null 2>&1; {expr}'],
                       capture_output=True, text=True, check=True)
    return r.stdout


@pytest.fixture(scope="module")
def facts():
    return M.load_facts(SCRIPTS)


# --- the real facts -------------------------------------------------------------------------------

def test_the_real_facts_load_and_check(facts):
    r = run("--check")
    assert r.returncode == 0, r.stderr
    services, boxes = facts
    assert "ok, %d boxes, %d services" % (len(boxes), len(services)) in r.stdout


def test_every_box_lists_the_agent_and_nothing_unknown(facts):
    services, boxes = facts
    for name, box in boxes.items():
        assert M.AGENT_ID in box["services"], name
        assert set(box["services"]) <= set(services), name


def test_the_agent_is_the_machine_service(facts):
    services, _ = facts
    agent = services["mediabox-status"]
    assert agent["app"] == "machine", "contract v2 section 4"
    assert agent["version"] == {"from": "self"}
    assert agent["status"] == ("lan", 8893, "/api/status")


def test_no_fact_says_whether_a_service_is_on(facts):
    services, boxes = facts
    for sid, svc in services.items():
        assert "switchable" not in svc, sid
    for f in sorted((SCRIPTS / "mediabox-services").glob("*.env")) + sorted((SCRIPTS / "mediabox-boxes").glob("*.env")):
        assert "SWITCHABLE" not in f.read_text() and "MEDIABOX_ROOT" not in f.read_text(), f


def test_the_box_kinds_the_ticket_names(facts):
    _, boxes = facts
    cams = [n for n in boxes if re.fullmatch(r"cam[0-9]+", n)]
    assert cams, "no camera box"
    for c in cams:
        assert boxes[c]["services"][0] == "vcapture", c
        assert "dsync" in boxes[c]["services"], c
    for obs_box in ("strih-snv", "stream-snv", "strih-pp", "stream-pp"):
        assert "obs" in boxes[obs_box]["services"], obs_box
        assert "dsync" in boxes[obs_box]["services"], obs_box
    for stream in ("stream-snv", "stream-pp"):   # issue 1759: dcontroller's Map sees who makes the broadcast
        assert {"obs", "streamer"} <= set(boxes[stream]["services"]), stream
    assert [b for b in boxes if "smixer" in boxes[b]["services"]] == ["stream-snv"]   # issue 1793: the stream's sound
    for strih in ("strih-snv", "strih-pp"):
        for sid in ("intercom-hub", "strih-tally", "bkshading-service"):
            assert sid in boxes[strih]["services"], (strih, sid)
    # owner 18.12.2026 (vstack#51): besiedka's sound comes over NDI through vdisplay, no dlisten any more
    assert boxes["mediabox-besiedka-snv"]["services"] == ["vdisplay", "dsync", "mediabox-status"]


def strih_loaded(box, *keys):
    """What the REAL strih-box loader (scripts/lib/strih-box-facts.sh, strih_box_load + strih_box_fact)
    returns for KEYS of BOX: an independent reading of the fact file, with its validation."""
    script = ('set -euo pipefail; . "$1/lib/strih-box-facts.sh"; strih_box_load "$2" >/dev/null; shift 2; '
              'for k in "$@"; do strih_box_fact "$k"; echo; done')
    r = subprocess.run(["bash", "-c", script, "_", str(SCRIPTS), box, *keys],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, (box, r.stderr)
    return r.stdout.splitlines()


def test_obs_boxes_agree_with_their_strih_box_facts(facts):
    _, boxes = facts
    strih = strih_facts()
    assert strih, "no strih box fact file"
    for name in strih:
        assert name in boxes, f"{name} has strih-box facts but no media-box facts"
        ip, venue, hostname = strih_loaded(name, "STRIH_IP", "STRIH_VENUE", "STRIH_HOSTNAME")
        assert boxes[name]["lan_ip"] == ip, name
        assert boxes[name]["venue"] == venue, name
        assert hostname == name


def test_camera_boxes_agree_with_camera_resolve_and_the_strih_camera_lists(facts):
    _, boxes = facts
    strih = strih_facts()
    venue_of = {}
    for f in strih.values():
        if f["STRIH_CAMERAS"] != "none":
            for n in f["STRIH_CAMERAS"].split():
                venue_of[f"cam{n}"] = f["STRIH_VENUE"]
    known = camera_set('for c in cam1 cam2 cam3 cam4 cam5 cam6 cam7 cam8 cam9; do '
                       'if camera_resolve "$c" 2>/dev/null; then echo "$c $CAMERA_IP"; fi; done').split("\n")
    rows = [r.split() for r in known if r.strip()]
    assert rows, "camera_resolve knows no camera"
    for cam, ip in rows:
        assert cam in boxes, f"{cam} is in camera_resolve but has no media-box facts"
        assert boxes[cam]["lan_ip"] == ip, cam
        assert boxes[cam]["venue"] == venue_of[cam], cam
    cams_here = {n for n in boxes if re.fullmatch(r"cam[0-9]+", n)}
    assert cams_here == {c for c, _ in rows}


def test_the_intercom_service_is_listed_exactly_where_the_mode_is_service(facts):
    _, boxes = facts
    modes = dict(line.split() for line in camera_set('printf "%s" "$CAMERA_INTERCOM_MODES"').split("\n")
                 if line.strip())
    assert modes, "no CAMERA_INTERCOM_MODES"
    for cam, mode in modes.items():
        assert ("intercom-cambox" in boxes[cam]["services"]) == (mode == "service"), (cam, mode)


def test_every_cambox_relay_a_strih_names_is_on_that_camera_box(facts):
    _, boxes = facts
    by_ip = {b["lan_ip"]: n for n, b in boxes.items()}
    seen = 0
    for name, f in strih_facts().items():
        for entry in f["STRIH_BKSHADING_RELAYS"].split():
            m = re.fullmatch(r"([0-9]+)=cambox-relay@([0-9.]+):8771", entry)
            if not m:
                continue
            seen += 1
            cam = f"cam{m.group(1)}"
            assert by_ip.get(m.group(2)) == cam, (name, entry)
            assert "bkshading-relay" in boxes[cam]["services"], (name, cam)
    assert seen, "no cambox relay in any strih box's facts"


def test_every_manifest_lists_its_venue_and_builds_urls_on_the_lan_address(facts, tmp_path):
    services, boxes = facts
    r = run("--all-dir", str(tmp_path))
    assert r.returncode == 0, r.stderr
    for name, box in boxes.items():
        doc = json.loads((tmp_path / name / "services.json").read_text())
        assert doc == M.manifest(name, services, boxes)
        assert json.loads((tmp_path / name / "machine.json").read_text()) == M.identity(name, boxes)
        assert doc["schema"] == 1 and doc["machine"] == name
        assert set(doc) == {"schema", "generated_by", "machine", "services", "machines"}, doc.keys()
        assert [s["id"] for s in doc["services"]] == box["services"]
        venue = sorted(n for n, b in boxes.items() if b["venue"] == box["venue"])
        assert [m["name"] for m in doc["machines"]] == venue
        for m in doc["machines"]:
            assert m["status_url"] == f"http://{boxes[m['name']]['lan_ip']}:8893/api/status"
        for s in doc["services"]:
            if s["status_url"] is not None:
                assert s["status_url"].startswith(f"http://{box['lan_ip']}:"), (name, s)
                assert s["probe_url"] == s["status_url"]


def test_the_cambox_intercom_status_is_named_for_dcontroller(facts):
    """issue 1566: the page is on the camera's LAN address, so dcontroller reads it there."""
    services, boxes = facts
    ic = next(s for s in M.manifest("cam3", services, boxes)["services"] if s["id"] == "intercom-cambox")
    assert ic["status_url"] == ic["probe_url"] == f"http://{boxes['cam3']['lan_ip']}:8793/api/status"


def test_a_local_only_status_is_read_on_the_loopback_and_never_named(facts):
    import copy
    services, boxes = copy.deepcopy(facts[0]), facts[1]
    svc = services["intercom-cambox"] if isinstance(services, dict) else next(s for s in services if s["id"] == "intercom-cambox")
    svc["status"] = ("local", 8793, "/api/status")
    ic = next(s for s in M.manifest("cam3", services, boxes)["services"] if s["id"] == "intercom-cambox")
    assert ic["status_url"] is None
    assert ic["probe_url"] == "http://127.0.0.1:8793/api/status"


def test_the_obs_service_is_the_operators_user_unit_with_a_file_version(facts):
    services, boxes = facts
    doc = M.manifest("strih-snv", services, boxes)
    obs = next(s for s in doc["services"] if s["id"] == "obs")
    assert obs["user"] == "newlevel"
    assert obs["units"] == ["strih-obs.service"]
    # issue 1600: the :8899 server serves the OBS's contract status
    assert obs["status_url"] == obs["probe_url"] == f"http://{boxes['strih-snv']['lan_ip']}:8899/api/status"
    assert obs["version"] == {"from": "file", "path": "/opt/obs-genlock/OBS_RELEASE.txt", "key": "tag"}
    tally = next(s for s in doc["services"] if s["id"] == "strih-tally")
    assert tally["units"] == ["strih-tally.service", "strih-tally-mdns.service"]


# --- the CLI ---------------------------------------------------------------------------------------

def test_box_out_dir_writes_the_manifest_and_the_identity(tmp_path, facts):
    services, boxes = facts
    out = tmp_path / "etc-mediabox"
    r = run("--box", "cam2", "--out-dir", str(out))
    assert r.returncode == 0, r.stderr
    assert json.loads((out / "services.json").read_text()) == M.manifest("cam2", services, boxes)
    assert json.loads((out / "machine.json").read_text()) == {
        "name": "cam2", "venue": "snv", "addresses": ["10.77.9.62"], "dante": "none"}
    for f in ("services.json", "machine.json"):
        assert oct((out / f).stat().st_mode & 0o777) == "0o644", f
    assert sorted(x.name for x in out.iterdir()) == ["machine.json", "services.json"], "no temp file left"


def test_box_print_writes_one_document(facts):
    services, boxes = facts
    r = run("--box", "strih-pp", "--print", "services")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == M.manifest("strih-pp", services, boxes)
    r = run("--box", "strih-pp", "--print", "machine")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"name": "strih-pp", "venue": "pp", "addresses": ["10.77.8.202"],
                                    "dante": "dhcp"}


def test_an_unknown_box_is_refused_by_name(tmp_path):
    r = run("--box", "cam99", "--out-dir", str(tmp_path))
    assert r.returncode == 1
    assert "no box 'cam99'" in r.stderr


@pytest.mark.parametrize("args", [
    ["--box", "cam2"],
    ["--box", "cam2", "--out-dir", "x", "--print", "machine"],
    ["--all-dir", "x", "--out-dir", "y"],
    ["--check", "--print", "services"],
])
def test_a_wrong_combination_is_refused(args):
    r = run(*args)
    assert r.returncode == 1, r.stdout
    assert "--out-dir" in r.stderr, r.stderr


def test_every_identity_names_the_box_and_its_rig_addresses(facts):
    _, boxes = facts
    for name, box in boxes.items():
        ident = M.identity(name, boxes)
        assert ident["name"] == name and ident["venue"] == box["venue"]
        assert ident["addresses"][0] == box["lan_ip"], name
        fixed = box["dante_ip"] not in ("none", "dhcp")
        assert ident["addresses"][1:] == ([box["dante_ip"]] if fixed else []), name
        # the Dante leg is recorded, so the machine service can say when its address is missing
        assert ident["dante"] == ("fixed" if fixed else box["dante_ip"]), name
        assert ident.get("dante_address") == (box["dante_ip"] if fixed else None), name


def test_the_obs_boxes_record_their_dante_leg(facts):
    """A DHCP leg names no address (no lease is known when the facts are written); a static leg (strih-snv
    since the issue-1584 renumber: static:10.77.7.22/24) is a fixed address in the identity."""
    _, boxes = facts
    legs = {name: f["STRIH_PROGRAM_VBAN_LEG_ADDR"] for name, f in strih_facts().items()}
    assert legs["strih-snv"].startswith("static:"), legs
    for name in ("strih-snv", "stream-snv", "strih-pp", "stream-pp"):
        ident = M.identity(name, boxes)
        if legs[name].startswith("dhcp:"):
            assert ident["dante"] == "dhcp", name
            assert "dante_address" not in ident, name
        else:
            want = legs[name].removeprefix("static:").split("/")[0]
            assert ident["dante"] == "fixed" and ident["dante_address"] == want, (name, ident)
            assert want in ident["addresses"], (name, ident)


def test_the_dante_side_agrees_with_the_strih_box_facts(facts):
    _, boxes = facts
    for name, f in strih_facts().items():
        leg = f["STRIH_PROGRAM_VBAN_LEG_ADDR"]
        if leg == "none":
            want = "none"
        elif leg.startswith("dhcp:"):
            want = "dhcp"
        else:
            want = leg.removeprefix("static:").split("/")[0]
        assert boxes[name]["dante_ip"] == want, (name, leg)
    for name, box in boxes.items():
        if name not in strih_facts():
            # a display box's fixed leg comes with its network facts (issue 1598, scripts/mediabox-net.sh)
            assert box["dante_ip"] == "none" or box["net"], f"{name}: no Dante leg in any fact"


# --- refusals --------------------------------------------------------------------------------------

AGENT = """SERVICE_APP=machine
SERVICE_UNITS=mediabox-status.service
SERVICE_SCOPE=system
SERVICE_STATUS=lan:8893/api/status
SERVICE_VERSION=self
"""
CAPTURE = """SERVICE_APP=vcapture
SERVICE_UNITS=vcapture.service
SERVICE_SCOPE=system
SERVICE_STATUS=lan:8896/video.json
SERVICE_VERSION=status
"""
BOX = """MEDIABOX_NAME=box1
MEDIABOX_VENUE=snv
MEDIABOX_LAN_IP=10.0.0.5
MEDIABOX_DANTE_IP=none
MEDIABOX_SERVICES=capture mediabox-status
"""


def fact_root(tmp_path, services=None, boxes=None):
    services = {"mediabox-status": AGENT, "capture": CAPTURE, **(services or {})}
    boxes = {"box1": BOX, **(boxes or {})}
    for kind, files in (("mediabox-services", services), ("mediabox-boxes", boxes)):
        d = tmp_path / kind
        d.mkdir()
        for stem, text in files.items():
            if text is not None:
                (d / f"{stem}.env").write_text(text)
    return tmp_path


def refused(root, needle):
    r = run("--facts-root", str(root), "--check")
    assert r.returncode == 1, r.stdout
    assert needle in r.stderr, r.stderr
    with pytest.raises(M.FactError):
        M.load_facts(root)
    return r.stderr


def test_the_minimal_fact_root_loads(tmp_path):
    r = run("--facts-root", str(fact_root(tmp_path)), "--check")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("text, needle", [
    (CAPTURE + "SERVICE_COLOUR=red\n", "unknown fact SERVICE_COLOUR"),
    (CAPTURE + "SERVICE_APP=other\n", "SERVICE_APP is set twice"),
    (CAPTURE.replace("SERVICE_SCOPE=system\n", ""), "SERVICE_SCOPE is missing"),
    (CAPTURE.replace("SERVICE_APP=vcapture", "SERVICE_APP=cam;rm"), "unsafe character"),
    (CAPTURE + "just words\n", "not KEY=value"),
    (CAPTURE.replace("vcapture.service", "-vcapture.service"), "is not a unit name"),
    (CAPTURE.replace("vcapture.service", "camera-box"), "is not a unit name"),
    # a bare template unit: systemctl show refuses it (and with it the agent's ONE batched read)
    (CAPTURE.replace("vcapture.service", "camera-box@.service"), "is a template"),
    (CAPTURE.replace("vcapture.service", "a.service a.service"), "names a unit twice"),
    (CAPTURE.replace("SERVICE_SCOPE=system", "SERVICE_SCOPE=user:Root"), "must be system or user:<name>"),
    (CAPTURE.replace("lan:8896/video.json", "wan:8896/video.json"), "SERVICE_STATUS"),
    (CAPTURE.replace("lan:8896/video.json", "lan:99999/video.json"), "SERVICE_STATUS"),
    (CAPTURE.replace("SERVICE_STATUS=lan:8896/video.json", "SERVICE_STATUS=none"), "SERVICE_VERSION status needs"),
    (CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=command:camera-box --version"), "SERVICE_VERSION"),
    (CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=file:/a b c"), "SERVICE_VERSION"),
    # the agent's reader refuses a `..` part (crates/mediabox-status/src/manifest.rs is_abs_path)
    (CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=file:/opt/x/../OBS_RELEASE.txt"), "SERVICE_VERSION"),
    (CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=command:/usr/../bin/relay --version"),
     "SERVICE_VERSION"),
    (CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=self"), "the agent's own"),
    (CAPTURE + "SERVICE_SWITCHABLE=yes\n", "unknown fact SERVICE_SWITCHABLE"),
])
def test_a_malformed_service_fact_is_refused_by_name(tmp_path, text, needle):
    stderr = refused(fact_root(tmp_path, services={"capture": text}), needle)
    assert "capture.env" in stderr


@pytest.mark.parametrize("text, needle", [
    (AGENT.replace("SERVICE_APP=machine", "SERVICE_APP=mediabox-status"), "SERVICE_APP must be machine"),
    (AGENT.replace("SERVICE_VERSION=self", "SERVICE_VERSION=status"), "must be self"),
    (AGENT.replace("lan:8893/api/status", "lan:8894/api/status"), "must be lan:8893/api/status"),
])
def test_the_agent_fact_is_pinned(tmp_path, text, needle):
    refused(fact_root(tmp_path, services={"mediabox-status": text}), needle)


@pytest.mark.parametrize("text, needle", [
    (BOX.replace("MEDIABOX_NAME=box1", "MEDIABOX_NAME=box2"), "is not the file's name"),
    (BOX.replace("10.0.0.5", "10.0.0"), "is not a unicast IPv4 address"),
    (BOX.replace("10.0.0.5", "127.0.0.1"), "is not a unicast IPv4 address"),
    (BOX.replace("MEDIABOX_VENUE=snv", "MEDIABOX_VENUE=S-NV"), "MEDIABOX_VENUE"),
    (BOX + "MEDIABOX_ROOT=rw\n", "unknown fact MEDIABOX_ROOT"),
    (BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=auto"), "MEDIABOX_DANTE_IP 'auto' must be none"),
    (BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=169.254.1.2"), "MEDIABOX_DANTE_IP '169.254.1.2'"),
    (BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=10.0.0.5"), "MEDIABOX_DANTE_IP is the LAN address"),
    (BOX.replace("MEDIABOX_DANTE_IP=none\n", ""), "MEDIABOX_DANTE_IP is missing"),
    (BOX.replace("10.0.0.5", "169.254.0.5"), "is not a unicast IPv4 address"),
    # like the agent's is_rig_ipv4 (identity.rs): the limited broadcast is no machine's address
    (BOX.replace("10.0.0.5", "255.255.255.255"), "is not a unicast IPv4 address"),
    (BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=255.255.255.255"), "MEDIABOX_DANTE_IP"),
    (BOX.replace("capture mediabox-status", "capture"), "must include mediabox-status"),
    (BOX.replace("capture mediabox-status", "capture capture mediabox-status"), "names a service twice"),
    (BOX.replace("capture mediabox-status", "ghost mediabox-status"), "names 'ghost', which has no"),
    (BOX + "MEDIABOX_EXTRA=1\n", "unknown fact MEDIABOX_EXTRA"),
])
def test_a_malformed_box_fact_is_refused_by_name(tmp_path, text, needle):
    refused(fact_root(tmp_path, boxes={"box1": text}), needle)


def test_two_services_of_one_box_on_one_status_port_are_refused(tmp_path):
    twin = CAPTURE.replace("SERVICE_APP=vcapture", "SERVICE_APP=twin").replace(
        "vcapture.service", "twin.service")
    box = BOX.replace("capture mediabox-status", "capture twin mediabox-status")
    refused(fact_root(tmp_path, services={"twin": twin}, boxes={"box1": box}),
            "twin and capture both serve their status on port 8896")


def test_an_empty_fact_directory_is_refused(tmp_path):
    root = fact_root(tmp_path, boxes={"box1": None})
    refused(root, "no *.env fact file")


def test_every_problem_is_reported_not_only_the_first(tmp_path):
    bad = BOX.replace("10.0.0.5", "nope").replace("MEDIABOX_VENUE=snv", "MEDIABOX_VENUE=X")
    stderr = refused(fact_root(tmp_path, boxes={"box1": bad}), "MEDIABOX_LAN_IP")
    assert "MEDIABOX_VENUE" in stderr


def test_the_venue_list_holds_only_the_boxes_of_that_venue(tmp_path):
    other = BOX.replace("box1", "box2").replace("snv", "pp").replace("10.0.0.5", "10.0.0.6")
    third = BOX.replace("box1", "box3").replace("10.0.0.5", "10.0.0.7")
    services, boxes = M.load_facts(fact_root(tmp_path, boxes={"box2": other, "box3": third}))
    doc = M.manifest("box1", services, boxes)
    assert doc["machines"] == [
        {"name": "box1", "status_url": "http://10.0.0.5:8893/api/status"},
        {"name": "box3", "status_url": "http://10.0.0.7:8893/api/status"},
    ]
    assert [m["name"] for m in M.manifest("box2", services, boxes)["machines"]] == ["box2"]


def test_a_file_version_without_a_key_reads_the_first_line(tmp_path):
    svc = CAPTURE.replace("SERVICE_VERSION=status", "SERVICE_VERSION=file:/etc/capture-version")
    services, boxes = M.load_facts(fact_root(tmp_path, services={"capture": svc}))
    cap = M.manifest("box1", services, boxes)["services"][0]
    assert cap["version"] == {"from": "file", "path": "/etc/capture-version", "key": None}


def test_a_fixed_dante_address_is_written_into_the_identity(tmp_path):
    box = BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=10.77.7.115")
    services, boxes = M.load_facts(fact_root(tmp_path, boxes={"box1": box}))
    assert M.identity("box1", boxes) == {"name": "box1", "venue": "snv",
                                         "addresses": ["10.0.0.5", "10.77.7.115"],
                                         "dante": "fixed", "dante_address": "10.77.7.115"}
    dhcp = BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=dhcp")
    (tmp_path / "mediabox-boxes" / "box1.env").write_text(dhcp)
    services, boxes = M.load_facts(tmp_path)
    assert M.identity("box1", boxes) == {"name": "box1", "venue": "snv", "addresses": ["10.0.0.5"],
                                         "dante": "dhcp"}, "a DHCP leg has no address to write"


def test_status_url_names_only_a_contract_status(facts):
    """A service's status_url is the contract's GET /api/status (dcontroller reads it as one); any
    other status document (video.json, /api/version, /api/state, dsync's /status) is only the
    probe_url, which still shows its host:port."""
    services, boxes = facts
    for name in boxes:
        for s in M.manifest(name, services, boxes)["services"]:
            if s["status_url"] is not None:
                assert s["status_url"].endswith("/api/status"), (name, s)
                assert s["probe_url"] == s["status_url"], s
    doc = M.manifest("cam5", services, boxes)
    by_id = {s["id"]: s for s in doc["services"]}
    # contract v2 since vcapture v1.9.5 (vstack#72): dcontroller reads the capture program's own state there
    assert by_id["vcapture"]["status_url"] == "http://10.77.9.65:8896/api/status"
    # rig-service contract v2 since shading v0.2.28 and intercom v1.9.60 (camera-box 1.8.37)
    assert by_id["bkshading-relay"]["status_url"] == "http://10.77.9.65:8771/api/status"
    assert by_id["dsync"]["status_url"] is None
    assert by_id["mediabox-status"]["status_url"] == "http://10.77.9.65:8893/api/status"
    strih = {s["id"]: s for s in M.manifest("strih-snv", services, boxes)["services"]}
    # issue 1606 (tally v0.1.1): the contract status lives on :9247, the API that answers while the service
    # is switched off (the off stops the :9240 relay)
    assert strih["strih-tally"]["status_url"] == f"http://{STRIH_SNV}:9247/api/status"
    assert strih["intercom-hub"]["status_url"] == f"http://{STRIH_SNV}:8790/api/status"
    assert strih["bkshading-service"]["status_url"] == f"http://{STRIH_SNV}:8770/api/status"
    besiedka = {s["id"]: s for s in M.manifest("mediabox-besiedka-snv", services, boxes)["services"]}
    assert besiedka["vdisplay"]["status_url"] == "http://10.77.9.27:8790/api/status"
    assert "dlisten" not in besiedka   # owner 18.12.2026: the sound over NDI through vdisplay (vstack#51)


# ---- `MEDIABOX_LAN_IP=strih-fact`: an OBS box's address lives only in its strih fact (issue 1584's rule)
def test_the_obs_boxes_take_their_address_from_the_strih_fact_only(facts):
    services, boxes = facts
    for name in ("strih-snv", "stream-snv", "strih-pp", "stream-pp"):
        text = (SCRIPTS / "mediabox-boxes" / f"{name}.env").read_text()
        assert "MEDIABOX_LAN_IP=strih-fact\n" in text, name
        fact = (SCRIPTS / "strih-boxes" / f"{name}.env").read_text()
        want = [ln.split("=", 1)[1] for ln in fact.splitlines() if ln.startswith("STRIH_IP=")]
        assert boxes[name]["lan_ip"] == want[0], name


def test_strih_fact_resolves_and_refuses_by_name(tmp_path):
    root = fact_root(tmp_path, boxes={"box1": BOX.replace("10.0.0.5", "strih-fact")})
    (root / "strih-boxes").mkdir()
    refused(root, "is unreadable")
    (root / "strih-boxes" / "box1.env").write_text("STRIH_ROLE=strih\n")
    refused(root, "has 0 STRIH_IP lines")
    (root / "strih-boxes" / "box1.env").write_text("STRIH_IP=10.0.0.9\nSTRIH_IP=10.0.0.9\n")
    refused(root, "has 2 STRIH_IP lines")
    (root / "strih-boxes" / "box1.env").write_text("STRIH_IP=10.0.0.9\n")
    _services, boxes = M.load_facts(root)
    assert boxes["box1"]["lan_ip"] == "10.0.0.9"


def test_strih_fact_dante_maps_the_leg_fact(tmp_path):
    """`MEDIABOX_DANTE_IP=strih-fact`: static:<ip>/<len> -> the address, dhcp:<net> -> dhcp, none -> none."""
    for leg, want in (("static:10.0.1.9/24", "10.0.1.9"), ("dhcp:10.0.1.0/24", "dhcp"), ("none", "none")):
        root = tmp_path / leg.replace(":", "_").replace("/", "_")
        root.mkdir()
        fact_root(root, boxes={"box1": BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=strih-fact")})
        (root / "strih-boxes").mkdir()
        (root / "strih-boxes" / "box1.env").write_text(f"STRIH_IP=10.0.0.9\nSTRIH_PROGRAM_VBAN_LEG_ADDR={leg}\n")
        _services, boxes = M.load_facts(root)
        assert boxes["box1"]["dante_ip"] == want, leg
    bad = tmp_path / "bad"
    bad.mkdir()
    fact_root(bad, boxes={"box1": BOX.replace("MEDIABOX_DANTE_IP=none", "MEDIABOX_DANTE_IP=strih-fact")})
    (bad / "strih-boxes").mkdir()
    (bad / "strih-boxes" / "box1.env").write_text("STRIH_IP=10.0.0.9\nSTRIH_PROGRAM_VBAN_LEG_ADDR=vlan:70\n")
    refused(bad, "is not none, dhcp:<net> or static:<ip>/<len>")


# ---- the network facts of a display box (issue 1598, scripts/mediabox-net.sh)
NET = """MEDIABOX_LAN_MAC=88:ae:dd:00:00:01
MEDIABOX_LAN_PREFIX=24
MEDIABOX_LAN_GATEWAY=10.0.0.1
MEDIABOX_LAN_DNS=10.0.0.2
"""
LEG = "MEDIABOX_DANTE_VLAN=70\nMEDIABOX_DANTE_PREFIX=24\n"
NETBOX = BOX.replace("capture ", "") + NET
LEGBOX = NETBOX.replace("DANTE_IP=none", "DANTE_IP=10.0.7.5") + LEG


def test_the_besiedka_network_is_the_one_proven_by_its_reboot():
    r = run("--box", "mediabox-besiedka-snv", "--print", "net")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {
        "mac": "88:ae:dd:06:d7:97", "lan": "10.77.9.27/23", "gateway": "10.77.8.1", "dns": "10.77.8.1",
        "dante_vlan": None, "dante": None}
    ident = json.loads(run("--box", "mediabox-besiedka-snv", "--print", "machine").stdout)
    assert ident["addresses"] == ["10.77.9.27"] and ident["dante"] == "none"  # off since 18.12.2026, dstack#539


def test_the_network_facts_load_with_and_without_a_dante_leg(tmp_path):
    root = fact_root(tmp_path, boxes={"box1": LEGBOX})
    assert M.load_facts(root)[1]["box1"]["net"]["dante"] == "10.0.7.5/24"
    (root / "mediabox-boxes" / "box1.env").write_text(NETBOX)
    net = M.load_facts(root)[1]["box1"]["net"]
    assert net["dante"] is None and net["dante_vlan"] is None and net["lan"] == "10.0.0.5/24"
    (root / "mediabox-boxes" / "box1.env").write_text(BOX)
    assert M.load_facts(root)[1]["box1"]["net"] is None
    r = run("--facts-root", str(root), "--box", "box1", "--print", "net")
    assert r.returncode == 1 and "no network facts" in r.stderr


@pytest.mark.parametrize("text, needle", [
    (NETBOX.replace("MEDIABOX_LAN_DNS=10.0.0.2\n", ""), "MEDIABOX_LAN_DNS is missing"),
    (NETBOX + "MEDIABOX_LAN_DNS=10.0.0.3\n", "MEDIABOX_LAN_DNS is set twice"),
    (NETBOX.replace("88:ae:dd:00:00:01", "88:AE:dd:00:00:01"), "MEDIABOX_LAN_MAC"),
    (NETBOX.replace("88:ae:dd:00:00:01", "89:ae:dd:00:00:01"), "MEDIABOX_LAN_MAC"),
    (NETBOX.replace("LAN_PREFIX=24", "LAN_PREFIX=33"), "MEDIABOX_LAN_PREFIX"),
    (NETBOX.replace("LAN_PREFIX=24", "LAN_PREFIX=024"), "MEDIABOX_LAN_PREFIX"),
    (NETBOX.replace("GATEWAY=10.0.0.1", "GATEWAY=10.0.9.1"), "is not in the LAN"),
    (NETBOX.replace("GATEWAY=10.0.0.1", "GATEWAY=10.0.0.5"), "MEDIABOX_LAN_GATEWAY"),
    (NETBOX.replace("DNS=10.0.0.2", "DNS=127.0.0.1"), "MEDIABOX_LAN_DNS"),
    (NETBOX.replace("LAN_IP=10.0.0.5", "LAN_IP=10.0.0.255"), "no host address"),
    (NETBOX + LEG, "no fixed MEDIABOX_DANTE_IP"),
    (BOX + LEG, "MEDIABOX_LAN_MAC is missing"),
    (LEGBOX.replace(LEG, ""), "MEDIABOX_DANTE_VLAN is missing"),
    (LEGBOX.replace("VLAN=70", "VLAN=4095"), "MEDIABOX_DANTE_VLAN"),
    (LEGBOX.replace("10.0.7.5", "10.0.0.9"), "overlaps the LAN"),
    (NETBOX.replace("DANTE_IP=none", "DANTE_IP=dhcp"), "none or a fixed address"),
], ids=lambda v: v if "\n" not in v else "")
def test_bad_network_facts_are_refused(tmp_path, text, needle):
    refused(fact_root(tmp_path, boxes={"box1": text}), needle)


@pytest.mark.parametrize("service", ["vcapture", "obs"])
def test_a_box_with_its_own_network_path_carries_no_network_facts(tmp_path, service):
    text = NETBOX.replace("MEDIABOX_SERVICES=", f"MEDIABOX_SERVICES={service} ")
    refused(fact_root(tmp_path, services={service: CAPTURE}, boxes={"box1": text}), "has its own network path")


# ---- issue 1614 / 1553: the owner's power exceptions of a box --------------------------------------------
def test_only_stream_pp_carries_a_power_exception_and_it_is_the_amd_graphics(facts):
    _, boxes = facts
    assert {n: b["power_exceptions"] for n, b in boxes.items() if b["power_exceptions"]} == {"stream-pp": ["amd-gpu-auto"]}
    out = subprocess.run([sys.executable, str(SCRIPTS / "mediabox_manifest.py"), "--box", "stream-pp", "--print", "rig-awake"],
                         capture_output=True, text=True, check=True).stdout
    assert out.splitlines()[-1] == "AMD_GPU_LEVEL=auto"
    snv = subprocess.run([sys.executable, str(SCRIPTS / "mediabox_manifest.py"), "--box", "stream-snv", "--print", "rig-awake"],
                         capture_output=True, text=True, check=True).stdout
    assert all(line.startswith("#") for line in snv.splitlines())


@pytest.mark.parametrize("value", ["cpu-cstates", "", "amd-gpu-auto amd-gpu-auto"])
def test_an_exception_rig_awake_does_not_know_is_refused(tmp_path, value):
    root = fact_root(tmp_path, boxes={"box1": BOX + f"MEDIABOX_POWER_EXCEPTIONS={value}\n"})
    refused(root, "MEDIABOX_POWER_EXCEPTIONS")


def test_every_camera_lists_its_tally_service(facts):
    """cambox-tally runs on every camera box and takes PUT /api/state on :9247. While the manifest left it
    out, dcontroller could neither show it nor switch it off (issue 1602, read on cam1-cam7 22.12.2026)."""
    services, boxes = facts
    cams = [b for b in boxes if b.startswith("cam")]
    assert len(cams) == 7, cams
    for cam in cams:
        doc = M.manifest(cam, services, boxes)
        by_id = {s["id"]: s for s in doc["services"]}
        assert "cambox-tally" in by_id, cam
        tally = by_id["cambox-tally"]
        assert tally["units"] == ["cambox-tally.service"]
        assert tally["status_url"].endswith(":9247/api/status"), tally


def test_every_camera_lists_its_shading_relay_1599(facts):
    """setup-device installs bkshading-relay on every camera box and it always runs (owner 10.11.2026). The facts
    of cam1-cam4 left it out, so their machine status hid a running service (read 23.12.2026)."""
    services, boxes = facts
    cams = [b for b in boxes if b.startswith("cam")]
    assert len(cams) == 7, cams
    for cam in cams:
        by_id = {s["id"]: s for s in M.manifest(cam, services, boxes)["services"]}
        assert "bkshading-relay" in by_id, cam
        assert by_id["bkshading-relay"]["status_url"].endswith(":8771/api/status"), cam
