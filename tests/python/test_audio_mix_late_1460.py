"""issue 1460 -- the audio-mixer pager pages a MIXED_LATE member of the OBS audio mix.

libobs logs `audio-telemetry #800 mix: frozen=<0|1> mixed_late=<N>` once a minute
(vendor/obs-studio/libobs/obs-audio.c, the same 60 s block as the `#800` summary line). N is
cumulative since the audio reset: every rise is a mix member that fell behind the frozen mix window
and was re-anchored, an audible hole on air. Before this slice only the E2E read it (design comment
6480263478):

  * gather (`bundle_state_gather.audio_mix_late_from_log`): the newest `#800 mix:` line's count,
    frozen flag and in-log age, served as `audio_mix_mixed_late` / `audio_mix_frozen` /
    `audio_mix_age_s`;
  * decision (`audio_mixer_decision.classify_mix_late`): LATE when the count rose since the count
    the watchdog stored, BASELINE with none stored or a lower one (a new audio session);
  * watchdog: a fourth arm, 2-pass confirm (the stored count holds its pre-rise value until the
    page, so ONE rise pages), PRODUCTION-CRITICAL time-bucketed key `audio-mixer-mixlate-<box>`,
    recovery a machine-channel log line only.

Tier-0 pytest (no cargo).
"""
import importlib.util
import json
import pathlib
import re
import subprocess
import sys

import pytest

import obs_src
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import audio_mixer_decision as amd  # noqa: E402
import bundle_state_gather as bsg  # noqa: E402

SEP = bsg.LOG_BOUNDED_READ_SEPARATOR
OBS_AUDIO = obs_src.path("vendor/obs-studio/libobs/obs-audio.c")


def _c_format_mix():
    """The REAL `#800 mix:` format string from obs-audio.c (never a hand-typed copy). The C string
    ends in `%` and the `PRIu64` macro supplies the conversion (`llu`), a decimal: rendered `d`."""
    src = OBS_AUDIO.read_text()
    start = src.index('"audio-telemetry #800 mix: frozen=')
    end = src.index(",", src.index("PRIu64", start))
    text = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', src[start:end]))
    assert text.endswith("mixed_late=%"), text
    return text + "d"


def _mix(ts, late, frozen=1):
    return f"{ts}: " + _c_format_mix() % (frozen, late)


def _text(lines, crlf=False):
    nl = "\r\n" if crlf else "\n"
    return nl.join(lines) + nl


# ---------------------------------------------------------------------------------------------
# gather: audio_mix_late_from_log
# ---------------------------------------------------------------------------------------------
def test_the_rendered_line_matches_the_live_shape():
    assert _mix("12:00:00.000", 7) == "12:00:00.000: audio-telemetry #800 mix: frozen=1 mixed_late=7"


def test_no_mix_line_is_absent():
    assert bsg.audio_mix_late_from_log("") == ("", "", "")
    assert bsg.audio_mix_late_from_log(_text(["12:00:00.000: something else"])) == ("", "", "")


def test_one_line_reads_count_frozen_and_age():
    log = _text([_mix("12:00:00.000", 3, frozen=0), "12:00:07.500: program-render-audit: x"])
    assert bsg.audio_mix_late_from_log(log) == ("3", "0", "8")


def test_zero_is_a_reading_never_absent():
    assert bsg.audio_mix_late_from_log(_text([_mix("12:00:00.000", 0)])) == ("0", "1", "0")


def test_the_newest_line_wins_also_when_lower_after_an_audio_reset():
    log = _text([_mix("12:00:00.000", 9), _mix("12:01:00.000", 11),
                 _mix("12:02:00.000", 0), "12:02:04.000: x"])
    assert bsg.audio_mix_late_from_log(log) == ("0", "1", "4")


def test_crlf_is_tolerated():
    log = _text([_mix("12:00:00.000", 5), "12:00:02.000: x"], crlf=True)
    assert bsg.audio_mix_late_from_log(log) == ("5", "1", "2")


def test_a_bounded_read_takes_only_the_tail():
    head = _text([_mix("10:00:00.000", 4)])
    assert bsg.audio_mix_late_from_log(head + SEP + _text(["12:00:00.000: x"])) == ("", "", "")
    tail = _text([_mix("12:00:00.000", 6), "12:00:30.000: x"])
    assert bsg.audio_mix_late_from_log(head + SEP + tail) == ("6", "1", "30")


def test_the_shared_tail_gives_the_same_result():
    log = _text([_mix("12:00:00.000", 2), _mix("12:01:00.000", 3), "12:01:05.000: x"])
    assert bsg.audio_mix_late_from_log(log, tail=bsg.timestamped_tail_lines(log)) == \
        bsg.audio_mix_late_from_log(log) == ("3", "1", "5")


def test_the_per_source_800_line_is_never_read_as_the_mix_line():
    log = _text(["12:00:00.000: audio-telemetry #800 'mbc': ts_lag_ms=5 buffered_ms=9 mixed_late=4"])
    assert bsg.audio_mix_late_from_log(log) == ("", "", "")


def test_build_bundle_state_carries_the_keys_and_omits_empty():
    state = bsg.build_bundle_state(**dict(zip(bsg.AUDIO_MIX_LATE_KEYS, ("0", "1", "4"))))
    assert state == {"audio_mix_mixed_late": "0", "audio_mix_frozen": "1", "audio_mix_age_s": "4"}
    assert bsg.build_bundle_state(**dict(zip(bsg.AUDIO_MIX_LATE_KEYS, ("", "", "")))) == {}


def _load_server():
    spec = importlib.util.spec_from_file_location("bundle_state_server_1460",
                                                  _SCRIPTS / "bundle-state-server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_server_serves_the_mix_late_facet():
    bss = _load_server()
    log = _text([_mix("12:00:00.000", 2), _mix("12:01:00.000", 5), "12:01:03.000: x"])
    facets = bss._audio_log_facets(log, 12 * 3600 + 65, "mbc")
    assert (facets["audio_mix_mixed_late"], facets["audio_mix_frozen"],
            facets["audio_mix_age_s"]) == ("5", "1", "3")


# ---------------------------------------------------------------------------------------------
# decision: classify_mix_late (the truth table)
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("now, prev, age, reachable, verdict", [
    (5, 5, 0, 0, "SKIP"),
    (None, 5, 0, 1, "UNKNOWN"),
    (None, None, None, 1, "UNKNOWN"),
    (6, 5, amd.DEFAULT_STALE_AFTER_S + 1, 1, "STALE"),
    (6, 5, amd.DEFAULT_STALE_AFTER_S, 1, "LATE"),
    (5, None, 0, 1, "BASELINE"),
    (0, 5, 0, 1, "BASELINE"),
    (6, 5, 0, 1, "LATE"),
    (6, 5, None, 1, "LATE"),
    (5, 5, 0, 1, "HEALTHY"),
    (0, 0, 0, 1, "HEALTHY"),
])
def test_the_truth_table(now, prev, age, reachable, verdict):
    assert amd.classify_mix_late(now, prev, age, reachable) == verdict


def test_the_stale_bound_is_the_mixer_arms():
    assert amd.classify_mix_late(6, 5, 50, 1, stale_s=40) == "STALE"


def test_analyze_reads_the_facets_and_the_stored_count():
    body = json.dumps({"audio_mix_mixed_late": "7", "audio_mix_frozen": "1",
                       "audio_mix_age_s": "4"})
    res = amd.analyze(body, 1, prev_mix_late=5)
    assert (res["mix_late_verdict"], res["mix_late"], res["mix_late_prev"], res["mix_frozen"],
            res["mix_late_age_s"]) == ("LATE", 7, 5, 1, 4)
    assert amd.analyze(body, 1)["mix_late_verdict"] == "BASELINE"
    assert amd.analyze("{}", 1, prev_mix_late=5)["mix_late_verdict"] == "UNKNOWN"
    assert amd.analyze("", 0, prev_mix_late=5)["mix_late_verdict"] == "SKIP"


def test_the_cli_prints_the_mix_late_keys():
    body = json.dumps({"audio_mix_mixed_late": "7", "audio_mix_frozen": "1",
                       "audio_mix_age_s": "4"})
    out = subprocess.run([sys.executable, str(_SCRIPTS / "audio_mixer_decision.py"), "analyze",
                          "--box-reachable", "1", "--prev-mix-late", "5"],
                         input=body, capture_output=True, text=True, check=True).stdout
    for line in ("mix_late_verdict=LATE", "mix_late=7", "mix_late_prev=5", "mix_frozen=1",
                 "mix_late_age_s=4"):
        assert line in out.splitlines(), out


# ---------------------------------------------------------------------------------------------
# the real bash watchdog through the AUDIO_MIXER_FETCH_CMD seam
# ---------------------------------------------------------------------------------------------


def _stored(state_file):
    for ln in state_file.read_text(encoding="utf-8").splitlines():
        if ln.startswith("stream-snv_mix_late_prev="):
            return ln.split("=", 1)[1]
    return None


# ---------------------------------------------------------------------------------------------
# the 28.10 review follow-ups (comment 6480741240): the audio SESSION identity, handle_arm's return
# ---------------------------------------------------------------------------------------------
def _reset(ts):
    """The audio reset block's `buffering type:` line, from the shipped obs.c format string."""
    src = obs_src.path("vendor/obs-studio/libobs/obs.c").read_text()
    start = src.index('"\\tbuffering type:')
    fmt = re.findall(r'"((?:[^"\\]|\\.)*)"', src[start:src.index('",', start) + 1])[0]
    return f"{ts}: " + fmt.replace("\\t", "\t") % 0


def test_the_session_is_the_newest_buffering_type_stamp():
    log = _text([_reset("11:00:00.100"), _mix("11:01:00.000", 4), _reset("12:00:00.250"),
                 _mix("12:01:00.000", 4)])
    assert bsg.audio_mix_session_from_log(log) == "12:00:00.250"


def test_the_session_comes_from_the_head_slice_of_a_long_session():
    head = _text([_reset("08:00:00.500"), _mix("08:01:00.000", 0)])
    tail = _text([_mix("12:00:00.000", 3)])
    assert bsg.audio_mix_session_from_log(head + SEP + tail) == "08:00:00.500"


def test_no_reset_line_is_no_session():
    assert bsg.audio_mix_session_from_log(_text([_mix("12:00:00.000", 3)])) == ""


def test_the_server_serves_the_session():
    bss = _load_server()
    log = _text([_reset("12:00:00.250"), _mix("12:01:00.000", 2), "12:01:03.000: x"])
    facets = bss._audio_log_facets(log, 12 * 3600 + 65, "mbc")
    assert facets["audio_mix_session"] == "12:00:00.250"
    assert bsg.build_bundle_state(audio_mix_session="12:00:00.250") == {"audio_mix_session": "12:00:00.250"}
