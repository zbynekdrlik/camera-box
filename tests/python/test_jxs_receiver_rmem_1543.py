"""issue 1543 -- the JPEG XS RECEIVERS keep net.core.rmem_max >= 16 MiB (vstack#58).

vstack v0.1.35's jumbo link asks the receiver socket for a 16 MiB buffer (an 8972-byte datagram burst
of a whole 1080p frame must not overflow it; vstack .claude/rules/jxs-pace.md), and the kernel caps
the grant at net.core.rmem_max. The strih / stream OBS boxes get it from the ONE shared network tuning
(setup-strih step 11 -> obs_box_network_tuning, scripts/lib/obs-box-baseline.sh) and the shared verify
item `net` grades the exact value (scripts/lib/obs-box-baseline-verify.sh). Read live 8.12.2026:
134217728 on strih-snv, stream-snv, strih-pp and stream-pp. This test pins that the value setup writes,
the value verify grades and the cambox's own (setup-device STEP 14) stay >= 16 MiB, so lowering it
later fails here, not on the rig.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
BASELINE = REPO / "scripts" / "lib" / "obs-box-baseline.sh"
VERIFY = REPO / "scripts" / "lib" / "obs-box-baseline-verify.sh"
SETUP_STRIH = REPO / "scripts" / "setup-strih.sh"
SETUP_DEVICE = REPO / "scripts" / "setup-device.sh"
MIN = 16 * 1024 * 1024


def _written(text):
    vals = [int(v) for v in re.findall(r"(?m)^net\.core\.rmem_max = (\d+)$", text)]
    assert len(vals) == 1, vals
    return vals[0]


def test_the_obs_box_tuning_writes_at_least_16_mib_and_setup_strih_runs_it():
    s = BASELINE.read_text()
    fn = s[s.index("obs_box_network_tuning() {"):]
    assert _written(fn[:fn.index("\n}\n")]) >= MIN
    assert re.search(r'(?m)^obs_box_network_tuning "\$STRIH_NIC" strih$', SETUP_STRIH.read_text())


def test_verify_grades_the_same_value_setup_writes():
    v = VERIFY.read_text()
    graded = re.findall(r'\[ "\$\(_obs_box_f rmem_max\)" = (\d+) \]', v)
    assert len(graded) == 1, graded
    assert int(graded[0]) == _written(BASELINE.read_text()) >= MIN


def test_the_cambox_sender_side_keeps_the_same_buffer():
    assert _written(SETUP_DEVICE.read_text()) >= MIN
