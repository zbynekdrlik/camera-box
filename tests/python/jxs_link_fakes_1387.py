"""issue 1387 slice 2 -- shared fixtures of the JPEG XS link continuity tests (not a test module).

The window lines are rendered from the SHIPPED C format strings of the pinned OBS's jxs-source.cpp
(`jxs_log_status`) and jxs-output.cpp (`jxs_output_log_status`), so a format change that would blind
the gate fails the tests. A line is `HH:MM:SS.mmm: [distroav] <message>`, as libobs writes the OBS log
on the Linux boxes.
"""
import re
import sys
from pathlib import Path

import obs_src

REPO = Path(__file__).resolve().parent.parent.parent
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
SOURCE_CPP = obs_src.path("vendor/distroav/src/jxs-source.cpp")
OUTPUT_CPP = obs_src.path("vendor/distroav/src/jxs-output.cpp")
OUTPUT = "camera-box JPEG XS program"
LOG_NAME = "2026-11-01 08-00-00.txt"


def c_format(path, head):
    """The format string starting at `head` (adjacent literals joined, PRIu64 / PRId64 -> llu)."""
    s = path.read_text()
    i = s.index(head)
    out, j = "", i
    while True:
        m = re.match(r'\s*(?:"((?:[^"\\]|\\.)*)"|(PRIu64|PRId64))', s[j:])
        if not m:
            break
        out += m.group(1) if m.group(1) is not None else "llu"
        j += m.end()
    assert out.endswith("(issue 1387)"), out
    return out


SOURCE_FMT = c_format(SOURCE_CPP, "\"jxs-source '%s': fps=%.2f")
OUTPUT_FMT = c_format(OUTPUT_CPP, "\"jxs-output '%s': fps=%.2f")

_CONV = re.compile(r"%[0-9.]*(?:llu|u|s|f|d)")
SOURCE_DEFAULTS = {"fps": "30.00", "frames": "150", "lost_slices": "0", "concealed": "0", "undecodable": "0",
                   "reopens": "0", "decoder_reopens": "0", "bpp": "8.00", "reports": "5", "report_errors": "0",
                   "dropped_unread": "0", "foreign": "0", "foreign_sender": "0", "camera": "5",
                   "link_mbps": "10000", "jumbo_dgrams": "0", "probes": "0", "hold_ms": "0", "max_missing_dgrams": "0",
                   "asked_datagrams": "0", "asked_slices": "0", "asked_again": "0", "recovered": "0", "too_late": "0",
                   "requests_sent": "0", "frames_skipped": "0", "decoder_opens": "0",
                   "fec_repaired": "0"}
OUTPUT_DEFAULTS = {"fps": "30.00", "frames": "150", "dropped_busy": "0", "offered": "150", "taken": "150",
                   "not_taken": "0", "refused": "0", "stamp_dup": "0", "encode_ms_avg/max": "9.10/11.20",
                   "first_slice_ms_avg": "0.40", "copy_ms_avg/max": "0.31/0.60", "bpp": "8", "auto": "on",
                   "reports": "5", "report_age_s": "0.4", "send_errors": "0", "encode_errors": "0",
                   "pace_mbps": "900", "wire_ms_avg/max": "19.80/21.10", "pace_src": "receiver-link",
                   "rx_link_mbps": "1000", "tx_link_mbps": "10000", "path": "clean", "cong_pct": "100",
                   "queue_ms": "0.1", "fec_sent": "1380", "fec_repaired": "0"}


def _render(fmt, name, defaults, values):
    text = fmt.replace("'%s'", f"'{name}'", 1).replace(" %s (issue 1387)", " resend_requests=- (issue 1387)")
    out, pos = [], 0
    for m in re.finditer(r"([a-z_/]+)=((?:%[0-9.]*(?:llu|u|s|f|d)[./]?)+)", text):
        key = m.group(1)
        assert key in defaults, f"the shipped format has a key the fixture does not know: {key}"
        out.append(text[pos:m.start()] + f"{key}={values.get(key, defaults[key])}")
        pos = m.end()
    out.append(text[pos:])
    line = "".join(out)
    assert not _CONV.search(line), line
    return line


def source_line(t, name, **values):
    return f"{t}: [distroav] " + _render(SOURCE_FMT, name, SOURCE_DEFAULTS, {k: str(v) for k, v in values.items()})


