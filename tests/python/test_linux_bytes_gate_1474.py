"""issue 1474 (owner 24.10.2026: "a teda pritvrdil si e2e ci testy aby bola kvalita rovnaka alebo vacsia
ako ked bezal stream/strih na windows?") -- the `[0/8]` version-integrity gate grades the DEPLOYED
library BYTES of a Linux OBS box (strih-snv, stream-snv) against the build's BUNDLE_MANIFEST.json, the
same way the issue-1082 imag facet does, and fails CLOSED on a missing gather or manifest.

On Windows the obs.dll / distroav.dll byte rows were graded; on the Linux boxes they read SKIPPED, so a
deploy of the wrong library never failed the E2E. Every gate test runs the REAL
scripts/version-integrity-gate.sh (and through it drift-guard.sh's `manifest_sha_for_path`) over state
files shaped like the live `:8899/bundle-state.json` of the two boxes. The gather runs the REAL remote
snippet on a fake box (the issue-1462 fake sshpass), the recording-e2e.sh wiring is the REAL gate block.
Tier-0: no rig, no cargo, no network.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stream_box_fakes_1462 import calls, link_box_tools, make_rig  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
GATE = SCRIPTS / "version-integrity-gate.sh"
LIB = SCRIPTS / "lib" / "manifest-autosource.sh"

SHA = "b" * 40  # a synthetic build sha (a real 40-hex run reads as a key to the secret scan)
HERMETIC = {**os.environ, "VERSION_INTEGRITY_GATE_VENDOR_NEWEST": SHA, "VERSION_INTEGRITY_GATE_VENDOR_PENDING": ""}

# The six files of the strih-variant linux bundle whose bytes carry our code (read live on strih-snv
# 24.10.2026: each one hashes equal to its BUNDLE_MANIFEST.json entry), manifest-relative.
PATHS = [
    "lib/x86_64-linux-gnu/libobs.so.30",
    "lib/x86_64-linux-gnu/libobs-frontend-api.so.30",
    "lib/x86_64-linux-gnu/obs-plugins/distroav.so",
    "lib/x86_64-linux-gnu/obs-plugins/obs-vban.so",
    "lib/x86_64-linux-gnu/obs-plugins/obs-audio-video-sync-dock.so",
    "bin/obs",
]
HASH = {p: ("%x" % (i + 1)) * 64 for i, p in enumerate(PATHS)}

STREAM_LX = {
    "obs_version": "32.2.0",
    "distroav_version": "6.2.1",
    "output_fps": "30",
    "genlock_wall_clock": "1",
    "ndi_input_latency": "NDI 2ME PGM=0,Zaloha kamera=0",
    "genlock_build_sha": SHA,
}
STRIH_LX = dict(STREAM_LX, ndi_input_latency="NDI cam1=0,NDI cam2=0,NDI cam3=0,NDI cam5=0")


def _manifest(tmp_path, name="bundle_linux_1474", hashes=None, drop=()):
    """A multi-line BUNDLE_MANIFEST.json (drift-guard's parsers are line-based: one files[] entry per line)."""
    hashes = hashes or HASH
    rows = ['    { "path": "%s", "sha256": "%s", "size": 1 }' % (p, h) for p, h in hashes.items() if p not in drop]
    p = tmp_path / ("%s.json" % name)
    p.write_text('{\n  "schema": "camera-box/genlock-bundle-manifest@1",\n  "generated_at": "2026-10-24T00:00:00Z",\n'
                 '  "build_sha": "%s",\n  "files": [\n%s\n  ]\n}\n' % (SHA, ",\n".join(rows)))
    return p


def _csv(hashes=None, drop=()):
    hashes = hashes or HASH
    return ",".join("%s=%s" % (p, h) for p, h in hashes.items() if p not in drop)


def _bytes_args(tmp_path, box, manifest=None, csv=None):
    m = manifest if manifest is not None else _manifest(tmp_path)
    return ["--linux-manifest", "%s=%s" % (box, m), "--linux-bytes", "%s=%s" % (box, _csv() if csv is None else csv)]


def _gate(tmp_path, *extra):
    s = tmp_path / "state-strih.json"
    t = tmp_path / "state-stream.json"
    s.write_text(json.dumps(STRIH_LX))
    t.write_text(json.dumps(STREAM_LX))
    args = ["bash", str(GATE), "--win-state", "strih=%s" % s, "--win-state", "stream=%s" % t,
            "--imag-acked-offline", "issue-1474 fixture has no imag", *extra]
    r = subprocess.run(args, cwd=REPO, env=HERMETIC, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


def _rows(out, box):
    start = out.index("-- %s linux .so byte parity" % box)
    nxt = out.find("\n  -- ", start + 1)
    return out[start:nxt if nxt != -1 else len(out)]


def _clean(tmp_path):
    return [*_bytes_args(tmp_path, "strih"), *_bytes_args(tmp_path, "stream")]


# --- the gate --------------------------------------------------------------------------------------

def test_both_linux_boxes_pass_with_every_library_graded_ok(tmp_path):
    rc, out, err = _gate(tmp_path, *_clean(tmp_path), "--linux", "stream", "--strih-linux")
    assert rc == 0, out + err
    assert "GATE PASS" in out, out
    for box in ("strih", "stream"):
        rows = _rows(out, box)
        oks = [ln for ln in rows.splitlines() if ln.strip().startswith("linux_so_bytes") and " OK " in ln]
        assert len(oks) == len(PATHS), rows
        for p in PATHS:
            assert any(p.rsplit("/", 1)[-1] in ln for ln in oks), (p, rows)
        assert "SKIPPED" not in rows and "UNKNOWN" not in rows, rows


def test_a_linux_box_without_its_byte_gather_refuses_unknown(tmp_path):
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"), "--linux", "stream", "--strih-linux")
    assert rc == 11, out + err
    assert "stream:so_bytes" in err, err
    assert "UNKNOWN" in _rows(out, "stream"), out


def test_a_missing_manifest_refuses_unknown_never_a_pass(tmp_path):
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         "--linux-bytes", "stream=%s" % _csv(), "--linux", "stream", "--strih-linux")
    assert rc == 11, out + err
    assert "stream:so_bytes" in err, err


def test_an_unreadable_manifest_refuses_unknown(tmp_path):
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         *_bytes_args(tmp_path, "stream", manifest=tmp_path / "absent.json"),
                         "--linux", "stream", "--strih-linux")
    assert rc == 11, out + err
    assert "not readable" in _rows(out, "stream"), out


def test_a_drifted_library_refuses_and_names_the_file_and_the_box(tmp_path):
    bad = dict(HASH)
    bad["lib/x86_64-linux-gnu/obs-plugins/obs-vban.so"] = "f" * 64
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         *_bytes_args(tmp_path, "stream", csv=_csv(bad)), "--linux", "stream", "--strih-linux")
    assert rc == 20, out + err
    rows = _rows(out, "stream")
    drift = [ln for ln in rows.splitlines() if "DRIFT" in ln]
    assert len(drift) == 1 and "obs-vban.so" in drift[0] and "stream" in drift[0], rows


def test_a_library_the_box_did_not_hash_is_unknown_by_name(tmp_path):
    """The gather prints no line for a file it cannot read: the gate names it, never grades the rest as clean."""
    gone = "lib/x86_64-linux-gnu/obs-plugins/obs-audio-video-sync-dock.so"
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         *_bytes_args(tmp_path, "stream", csv=_csv(drop=[gone])), "--linux", "stream", "--strih-linux")
    assert rc == 11, out + err
    rows = _rows(out, "stream")
    assert any("UNKNOWN" in ln and gone in ln for ln in rows.splitlines()), rows


def test_a_library_the_manifest_does_not_list_is_unknown(tmp_path):
    gone = "bin/obs"
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         *_bytes_args(tmp_path, "stream", manifest=_manifest(tmp_path, "bundle_short_1474", drop=[gone])),
                         "--linux", "stream", "--strih-linux")
    assert rc == 11, out + err
    assert any("UNKNOWN" in ln and gone in ln for ln in _rows(out, "stream").splitlines()), out


def test_a_drift_outranks_an_unknown(tmp_path):
    bad = dict(HASH)
    bad["bin/obs"] = "e" * 64
    rc, out, err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"),
                         *_bytes_args(tmp_path, "stream", csv=_csv(bad, drop=[PATHS[1]])),
                         "--linux", "stream", "--strih-linux")
    assert rc == 20, out + err


def test_byte_args_for_a_box_that_is_not_linux_graded_are_a_usage_error(tmp_path):
    rc, out, err = _gate(tmp_path, *_clean(tmp_path), "--strih-linux")
    assert rc == 1, out + err
    assert "stream" in err, err


def test_a_windows_box_gets_no_linux_byte_row(tmp_path):
    rc, out, _err = _gate(tmp_path, *_bytes_args(tmp_path, "strih"), "--strih-linux")
    assert "-- stream linux .so byte parity" not in out, out
    assert "-- strih linux .so byte parity" in out, out


def test_the_byte_row_runs_per_box_after_the_box_rows(tmp_path):
    _rc, out, _err = _gate(tmp_path, *_clean(tmp_path), "--linux", "stream", "--strih-linux")
    assert out.index("-- strih (") < out.index("-- strih linux .so byte parity") < out.index("-- stream (")
    assert out.index("-- stream (") < out.index("-- stream linux .so byte parity") < out.index("cross-box genlock parity")


# --- the lib: one path list, the gather, the parser ----------------------------------------------

def _lib(body, *args):
    script = 'set -euo pipefail\n. "%s"\n%s\n' % (LIB, body)
    r = subprocess.run(["bash", "-c", script, "lib", *args], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_the_lib_names_the_six_bundle_files_once():
    assert _lib("linux_obs_box_byte_paths").split() == PATHS


def test_the_bundle_artifact_is_the_one_the_deploy_installs():
    art = _lib("linux_obs_box_bundle_artifact").strip()
    deploy = subprocess.run(
        ["bash", "-c", 'set -uo pipefail\n. "$1"\nfleet_linux_bundle_artifact_for strih-snv\nfleet_linux_bundle_artifact_for stream-snv',
         "t", str(SCRIPTS / "deploy-genlock-fleet.sh")], capture_output=True, text=True, timeout=30, cwd=REPO)
    assert deploy.returncode == 0, deploy.stdout + deploy.stderr
    assert deploy.stdout.split() == [art, art], deploy.stdout


# --- the E2E helper: gather + manifest, appended to LINUX_BYTES_GATE_ARGS ---------------------------


# --- recording-e2e.sh wiring ------------------------------------------------------------------------


