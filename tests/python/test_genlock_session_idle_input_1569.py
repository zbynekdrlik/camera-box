"""Issue 1569: an UNDECLARED JPEG XS input that never received a frame in the whole OBS session is
idle (no sender in this rig layout), graded and shown but never gating. A DECLARED camera with no
frame stays UNKNOWN, and an undeclared input that ever had frames, or has genlock audit lines,
is graded as before (E2E 46715972235: the joint layout 1 3 4 6 7 left `JXS cam2 src` and
`JXS cam5 src` idle in strih OBS, and the whole-session gate read them UNKNOWN)."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import e2e_report_session_continuity as rep  # noqa: E402
import genlock_session_continuity as gsc  # noqa: E402

LOG = "2026-12-01 20-40-36.txt"
T0 = 20 * 3600 + 40 * 60 + 45.0


def ts(t):
    t %= 86400
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def audit(t, name, rx, u=0):
    return (f"{ts(t)}: genlock-fifo audit '{name}': received={rx} consumed={rx} underruns={u} holds=0 "
            f"overruns=0 backward_steps=0 dropped_due=0 relocks=0 late_holds=0 locked=1 depth=2 peak=6 "
            f"latency_ms=36 (≈1 frames @ 30.000fps) src_latency_ms=36 n2_early=0 stamp_gap=0")


def jxs(t, name, frames=150, lost=0):
    return (f"{ts(t)}: [distroav] jxs-source '{name}': fps={frames / 5:.2f} frames={frames} lost_slices={lost} "
            f"concealed=0 undecodable=0 reopens=0 decoder_reopens=0 bpp=4.00 reports=5 "
            f"report_errors=0 dropped_unread=0 foreign=0 camera=3 link_mbps=10000 fec_repaired=0 (issue 1387)")


def session(minutes=10, live=("JXS cam3 src",), idle=("JXS cam5 src",), idle_audit=(), idle_frames_at=None):
    """`live` inputs: audit + a 150-frame window every 5 s. `idle` inputs: a frames=0 window every
    5 s (what DistroAV prints for a JPEG XS source nobody sends to), plus an audit line when named in
    `idle_audit`; `idle_frames_at` = the second from the start at which they get ONE window with frames."""
    lines = ["20:40:36.543: Command Line Arguments: --profile strih-snv"]
    for k in range(int(minutes * 12)):
        t = T0 + 5 * k
        for n in live:
            lines.append(audit(t, n, 150 * (k + 1)))
            lines.append(jxs(t - 0.05, n))
        for n in idle:
            if n in idle_audit:
                lines.append(audit(t, n, 0))
            lines.append(jxs(t - 0.04, n, frames=150 if idle_frames_at == 5 * k else 0))
    return "\n".join(lines) + "\n"


def raw_read(text):
    out, off = [], 0
    for line in text.split("\n"):
        if "genlock-fifo audit '" in line or ("] jxs-source '" in line and " fps=" in line):
            out.append(f"{off}:{line}")
        off += len(line.encode()) + 1
    return f"#newest\t{LOG}\t{len(text.encode())}\n" + "\n".join(out) + "\n"


def decide(text, declared=("JXS cam3 src",)):
    read = raw_read(text)
    size = int(read.split("\n", 1)[0].split("\t")[2])
    return gsc.decide_box("strih", read, list(declared), log_name=LOG, start_byte=0, stop_byte=size - 1)


def _inp(res, name):
    return next(i for i in res["inputs"] if i["input"] == name)


def test_an_undeclared_input_with_no_frame_in_the_session_is_idle_and_never_gates():
    res = decide(session())
    assert res["verdict"] == "PASS", res
    cam5 = _inp(res, "JXS cam5 src")
    assert cam5["verdict"] == "IDLE", cam5
    assert cam5["idle"] is True and cam5["declared"] is False, cam5
    assert "report-only" in cam5["note"], cam5
    assert not any("cam5" in u for u in res["unknown_reasons"]), res["unknown_reasons"]


def test_a_declared_camera_with_no_frame_stays_unknown():
    res = decide(session(), declared=("JXS cam3 src", "JXS cam5 src"))
    assert res["verdict"] == "UNKNOWN", res
    assert any("'JXS cam5 src': no JPEG XS window with frames" in u for u in res["unknown_reasons"]), res
    assert not _inp(res, "JXS cam5 src").get("idle"), _inp(res, "JXS cam5 src")


def test_an_undeclared_input_that_had_frames_is_graded_as_before():
    res = decide(session(idle_frames_at=60))
    cam5 = _inp(res, "JXS cam5 src")
    assert cam5["verdict"] != "IDLE" and not cam5.get("idle"), cam5


def test_an_undeclared_input_with_genlock_audit_lines_is_not_idle():
    res = decide(session(idle_audit=("JXS cam5 src",)))
    cam5 = _inp(res, "JXS cam5 src")
    assert not cam5.get("idle"), cam5
    assert res["verdict"] == "UNKNOWN", res


def test_the_report_names_an_idle_input_and_does_not_block_on_it():
    blk = gsc.combine([decide(session())])
    verdict = {"genlock_session_continuity": blk}
    assert not rep.blocks(verdict)
    text = "\n".join(rep.section(verdict))
    line = next(x for x in text.split("\n") if "'JXS cam5 src'" in x)
    assert "nečinný" in line and "len informatívne" in line, line
    assert "❌" not in line, line
    summary = "\n".join(gsc.summary_lines(blk))
    assert "'JXS cam5 src': IDLE" in summary, summary
