"""intercom#85 (owner 18.12.2026): the strih-pp vestibule TV plays the program through dstack's dlisten on
the Blackmagic HDMI output, no longer through the intercom hub's alsa_hdmi leg. verify-strih item 9 grades
dlisten on a box whose media-box facts declare it (the read dstack wrote on intercom#85) and the hub leg
only on a box that does not.

The real lib runs under the callers' `set -euo pipefail`; the status reads come from fixture files
(STRIH_DLISTEN_STATUS_FILES) and the PCM state from a fake /proc (STRIH_DLISTEN_PROC_ROOT).
"""
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts" / "lib" / "strih-dlisten-grade.sh"
VERIFY = REPO / "scripts" / "verify-strih.sh"

GOOD = {
    "app": "dlisten", "health": "ok", "flowing": True, "pinned": "Blackmagic", "version": "0.6.309",
    "line": "HDA NVidia, Blackmagic [alsa:hw:CARD=NVidia,DEV=7] (48000 Hz): audio flowing, depth 8.7 ms, 0 underruns",
    "depth_ms": 8.7, "underruns": 0, "output_gaps": 0, "problems": [],
}


def _grade(tmp_path, first, second=None, pcm="state: RUNNING\nowner_pid   : 1\n"):
    files = []
    for i, st in enumerate([first, second if second is not None else first]):
        if st is None:
            continue
        f = tmp_path / f"s{i}.json"
        f.write_text(st if isinstance(st, str) else json.dumps(st))
        files.append(str(f))
    proc = tmp_path / "proc"
    if pcm is not None:
        d = proc / "asound" / "NVidia" / "pcm7p" / "sub0"
        d.mkdir(parents=True)
        (d / "status").write_text(pcm)
    script = ('set -euo pipefail\n. "$1"\n'
              'ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_dlisten_grade "http://192.0.2.1:8711/api/status"\necho END')
    env = {"PATH": "/usr/bin:/bin", "STRIH_DLISTEN_STATUS_FILES": " ".join(files),
           "STRIH_DLISTEN_PROC_ROOT": str(proc), "STRIH_DLISTEN_GAP_S": "0"}
    r = subprocess.run(["bash", "-c", script, "harness", str(LIB)], capture_output=True, text=True,
                       env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.strip().splitlines()
    assert lines[-1] == "END", r.stdout
    return lines[:-1]


def test_a_playing_dlisten_passes(tmp_path):
    rows = _grade(tmp_path, GOOD)
    assert len(rows) == 1 and rows[0].startswith("PASS (vestibule) dlisten 0.6.309 plays the vestibule on Blackmagic"), rows


def test_not_flowing_fails(tmp_path):
    rows = _grade(tmp_path, dict(GOOD, flowing=False, health="degraded", problems=["no RX"]))
    assert rows[0].startswith("FAIL (vestibule)") and "not flowing" in rows[0] and "degraded" in rows[0], rows


def test_playing_another_output_than_pinned_fails(tmp_path):
    rows = _grade(tmp_path, dict(GOOD, line="HDA NVidia, BenQ LCD [alsa:hw:CARD=NVidia,DEV=3] (48000 Hz): audio flowing"))
    assert rows[0].startswith("FAIL (vestibule)") and "not its pinned 'Blackmagic'" in rows[0], rows


def test_a_screen_that_went_off_is_a_note_1441(tmp_path):
    """strih-pp, 30.12.2026 (dstack#733): with its screen off ALSA calls the output `HDMI <n>`; dlisten keeps playing."""
    off = dict(GOOD, line="HDA NVidia, HDMI 1 [alsa:hw:CARD=NVidia,DEV=7] (48000 Hz): audio flowing, depth 8.0 ms")
    rows = _grade(tmp_path, off)
    assert len(rows) == 1 and rows[0].startswith("NOTE (vestibule)") and "screen of 'Blackmagic' is off" in rows[0], rows


def test_a_screen_that_went_off_hides_no_other_fault_1441(tmp_path):
    off = dict(GOOD, line="HDA NVidia, HDMI 1 [alsa:hw:CARD=NVidia,DEV=7] (48000 Hz): audio flowing, depth 8.0 ms")
    rows = _grade(tmp_path, off, dict(off, underruns=3))
    assert rows[0].startswith("FAIL (vestibule)") and "underruns rose 0 -> 3" in rows[0], rows


def test_rising_underruns_fail(tmp_path):
    rows = _grade(tmp_path, GOOD, dict(GOOD, underruns=3))
    assert rows[0].startswith("FAIL (vestibule)") and "underruns rose 0 -> 3" in rows[0], rows


def test_rising_output_gaps_fail(tmp_path):
    rows = _grade(tmp_path, GOOD, dict(GOOD, output_gaps=1))
    assert rows[0].startswith("FAIL (vestibule)") and "output_gaps rose" in rows[0], rows


def test_a_pcm_that_is_not_running_fails(tmp_path):
    rows = _grade(tmp_path, GOOD, pcm="closed\n")
    assert rows[0].startswith("FAIL (vestibule)") and "pcm7p/sub0/status is not RUNNING (closed)" in rows[0], rows


def test_a_missing_pcm_fails(tmp_path):
    rows = _grade(tmp_path, GOOD, pcm=None)
    assert rows[0].startswith("FAIL (vestibule)") and "not RUNNING" in rows[0], rows


def test_a_silent_dlisten_fails(tmp_path):
    rows = _grade(tmp_path, None)
    assert rows == ["FAIL (vestibule) dlisten does not answer on http://192.0.2.1:8711/api/status "
                    "-- systemctl status dlisten; dstack owns it (intercom#85)"], rows


def test_garbage_status_fails(tmp_path):
    rows = _grade(tmp_path, "not json")
    assert rows[0].startswith("FAIL (vestibule) dlisten status is not JSON"), rows


def _declared(tmp_path, services):
    d = tmp_path / "scripts" / "mediabox-boxes"
    d.mkdir(parents=True, exist_ok=True)
    (d / "box-x.env").write_text(f"MEDIABOX_NAME=box-x\nMEDIABOX_SERVICES={services}\n")
    r = subprocess.run(["bash", "-c", '. "$1"; strih_dlisten_declared "$2" box-x && echo yes || echo no',
                        "h", str(LIB), str(tmp_path)], capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


def test_declared_reads_the_box_services(tmp_path):
    assert _declared(tmp_path, "obs dsync dlisten mediabox-status") == "yes"
    assert _declared(tmp_path, "obs dsync dlistener mediabox-status") == "no"
    assert _declared(tmp_path, "obs dsync") == "no"


def test_the_bare_call_reads_the_loaded_strih_box_from_this_checkout():
    for box, want in (("strih-pp", "yes"), ("strih-snv", "no")):
        r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; B="$2"; strih_box_loaded_name() { echo "$B"; }; '
                            'strih_dlisten_declared && echo yes || echo no', "h", str(LIB), box],
                           capture_output=True, text=True, timeout=30)
        assert r.stdout.strip() == want, (box, r.stdout, r.stderr)
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; strih_dlisten_declared && echo yes || echo no',
                        "h", str(LIB)], capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "no", r.stdout + r.stderr  # no strih box loaded: the hub leg is graded


def test_strih_pp_declares_dlisten_and_strih_snv_does_not():
    for box, want in (("strih-pp", "yes"), ("strih-snv", "no")):
        r = subprocess.run(["bash", "-c", '. "$1"; strih_dlisten_declared "$2" "$3" && echo yes || echo no',
                            "h", str(LIB), str(REPO), box], capture_output=True, text=True, timeout=30)
        assert r.stdout.strip() == want, (box, r.stdout, r.stderr)


def test_verify_item9_grades_dlisten_and_no_hub_hdmi_leg():
    """intercom v1.9.68 has no vestibule HDMI leg: item 9 grades dlisten where a box declares it, and the
    hub's HDMI-leg grade is gone (it read `vestibule.hdmi`, which the hub no longer has)."""
    v = VERIFY.read_text()
    assert v.count('. "${HERE}/lib/strih-dlisten-grade.sh"') == 1
    i = v.index('  if strih_dlisten_declared; then\n    strih_dlisten_grade "http://127.0.0.1:8711/api/status"')
    assert v.index('if WHY="$(obs_box_step_applies 13)"; then') < i < v.index("strih_intercom_hub_alsa_leg_grade")
    assert "hdmi_leg_grade" not in v
    assert "hdmi_leg_grade" not in (REPO / "scripts" / "lib" / "strih-intercom-hub-unit.sh").read_text()
