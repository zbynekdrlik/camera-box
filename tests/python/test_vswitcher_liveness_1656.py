"""Issue 1656: while vswitcher cuts in the place of a switched-off OBS, the liveness watchdog on dev1 judges it by
the word of its own page (:8780/api/status, "bad" = the engine is silent or a recording is not written)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
BODY = """. "$SCRIPTS_DIR/obs-liveness-watchdog.sh"
obs_fleet_boxes() { echo "strih-snv|1.1.1.1"; }
STRIH_HOST=1.1.1.1; CONFIRM_THRESHOLD=2; STATE_FILE="$T/state"; NOTIFY="$T/notify.py"; DRY_RUN=0
curl() { case "$*" in *1.1.1.1:8899*) echo '{"state": "off"}' ;; *1.1.1.1:8780*) [ -n "$DOC" ] || return 7; echo "$DOC" ;; *) return 7 ;; esac; }
main
"""


@pytest.fixture
def one_pass(tmp_path):
    (tmp_path / "notify.py").write_text(
        "import sys\nopen(%r, 'a').write(sys.argv[sys.argv.index('--body') + 1] + '\\n')\n" % str(tmp_path / "pages"))

    def run(doc):
        r = subprocess.run(["bash", "-c", BODY], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "SCRIPTS_DIR": str(SCRIPTS), "T": str(tmp_path),
                                "DOC": json.dumps(doc) if isinstance(doc, dict) else doc})
        pages = tmp_path / "pages"
        return r.stdout + r.stderr, pages.read_text() if pages.exists() else ""
    return run


def _doc(health, *problems, state="on"):
    return {"app": "vswitcher", "state": state, "health": health, "problems": list(problems)}


def test_a_bad_vswitcher_is_paged_once_it_is_confirmed(one_pass):
    bad = _doc("bad", "Program strihu neodpovedá")
    assert one_pass(bad)[1] == ""
    pages = one_pass(bad)[1]
    assert pages.count("\n") == 1 and "Vswitcher má poruchu" in pages and "Program strihu neodpovedá" in pages
    assert "strih-cutter status" in pages and "OBS zamrznuté" not in pages


@pytest.mark.parametrize("doc", [_doc("ok"), _doc("warn", "Cam 1: nemá obraz")])
def test_a_vswitcher_that_cuts_is_healthy(one_pass, doc):
    for _ in range(3):
        log, pages = one_pass(doc)
    assert pages == "" and "strih-snv: verdict=HEALTHY" in log


def test_a_vswitcher_that_was_on_and_stops_answering_is_paged(one_pass):
    one_pass(_doc("ok"))
    one_pass("")
    assert "VSWITCHER-UNREACHABLE" in one_pass("<html>")[1]


@pytest.mark.parametrize("doc", ["", _doc("bad", state="off")])
def test_a_box_where_nobody_cuts_is_nobodys_fault(one_pass, doc):
    for _ in range(3):
        log, pages = one_pass(doc)
    assert pages == "" and "vswitcher does not cut" in log


def test_switched_off_after_it_was_on_ends_the_watch(one_pass):
    for doc in (_doc("ok"), _doc("ok", state="off"), "", "", ""):
        _, pages = one_pass(doc)
    assert pages == ""
