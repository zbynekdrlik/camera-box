"""Issue 1561 (owner 28.11.2026): the stream's JPEG XS program input must name what it receives
("STRIH-SNV program"), never the stream id "cam100". The seed manifest's program entry carries a `label`
rendered from the box facts (the venue's strih prefix): the obs Kamera list shows it (obs#134, since obs
v0.4.76), and the bundle-state node read reports it as the connection's `label`. The connection's `source`
stays the NODE the program comes from, the venue strih (issue 1569: dcontroller draws the map line from that
name, so a label there would be a phantom node, like `cam100` was)."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import bundle_state_video as bsv  # noqa: E402

_spec = importlib.util.spec_from_file_location("oji_1561", SCRIPTS / "obs_jxs_inputs.py")
oji = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oji)


def _manifest(box):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1/lib/strih-box-facts.sh"\n. "$1/lib/strih-jxs-provision.sh"\n'
                        'strih_box_load "$2" >/dev/null\nstrih_jxs_seed_manifest_json', "h", str(SCRIPTS), box],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _prefix(box):
    for line in (SCRIPTS / "strih-boxes" / f"{box}.env").read_text().splitlines():
        if line.startswith("STRIH_NDI_PREFIX="):
            return line.split("=", 1)[1]
    raise AssertionError(box)


def test_the_stream_program_entry_names_its_venue_strih():
    for stream, strih in (("stream-snv", "strih-snv"), ("stream-pp", "strih-pp")):
        (ent,) = json.loads(_manifest(stream))["inputs"]
        assert ent["name"] == "JXS PGM src" and ent["label"] == f"{_prefix(strih)} program", ent


def test_camera_entries_carry_no_label_and_the_seeder_still_parses_both():
    text = _manifest("strih-snv")
    for ent in json.loads(text)["inputs"]:
        assert "label" not in ent, ent
    oji.parse_manifest(text)
    oji.parse_manifest(_manifest("stream-snv"))


SRC = ("{t}: [distroav] jxs-source 'JXS PGM src': fps=30.00 frames=150 lost_slices=0 concealed=0 "
       "undecodable=0 decoder_opens=1 camera=100 link_mbps=2500 (issue 1387)\n")


def _snapshot(tmp_path, seed):
    log = tmp_path / "logs"
    log.mkdir()
    p = log / "2026-12-02 13-19-42.txt"
    p.write_text(SRC.format(t="13:20:00.000"))
    f = bsv.VideoFollower("stream-snv", seed_path=str(seed))
    f.update(str(log))
    (c,) = [x for x in f.snapshot()["connections"] if x["sink_input"] == "JXS PGM src"]
    return c


def test_the_node_read_labels_the_program_and_keeps_its_source_node(tmp_path):
    seed = tmp_path / "jxs-seed.json"
    seed.write_text(_manifest("stream-snv"))
    c = _snapshot(tmp_path, seed)
    assert c["label"] == f"{_prefix('strih-snv')} program"
    assert c["source"] == "strih-snv"  # the node dcontroller draws the line from (issue 1569)


def test_without_a_label_the_connection_carries_none(tmp_path):
    c = _snapshot(tmp_path, tmp_path / "absent.json")
    assert "label" not in c and c["source"] == "strih-snv"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert bsv.seed_labels(str(bad)) == {}
