"""issue 1553 -- the hop a foreign sound enters the stream program at, named from the known audio path."""
import pathlib
import sys

import pytest

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import foreign_audio_trace as t  # noqa: E402
import program_audio_cg_advisory as adv  # noqa: E402


def _inv(*audible, muted=()):
    rows = [{"name": n, "peak_db": -12.0, "audible": n not in muted} for n in ("mbc", *audible, *muted)]
    return {"scene": "Development", "special": {}, "inputs": rows}


def _guard(verdict="FOREIGN", opened=None, present=False, **kw):
    mbc = adv.mbc_proof_verdict({"app": "smixer", "heard": ["hand1sync", *(opened.split(", ") if opened else [])]})
    text = adv.decide(adv.Reading(True, "mbc only", at=1.0), mbc._replace(at=1.0), 2.0, "mbc").text
    return {"verdict": verdict, "age_s": 1.0, "last_foreign_ts_utc": "2026-12-22T16:34:17Z",
            "cg": {"sources": [{"name": "RESOLUME-SNV (SP-program)", "level_dbfs": -12.6,
                                "in_program": "PRESENT" if present else "ABSENT"}], "advisory": {"text": text}}, **kw}


def test_nothing_foreign_reads_clean():
    rc, out = t.judge(_guard("MEASUREMENT"), _inv(muted=("Mic",)))
    assert rc == 0 and "nothing foreign" in out[0]


@pytest.mark.parametrize("guard, inv, word", [
    (_guard(), _inv("Mic"), "stream OBS: input 'Mic'"),
    (_guard(present=True), _inv(), "graphics PC: RESOLUME-SNV (SP-program)"),
    (_guard(opened="Hand4, Band"), _inv(), "open to the stream: Hand4, Band"),
    (_guard(), _inv(), "that channel itself"),
])
def test_each_hop_is_named(guard, inv, word):
    rc, out = t.judge(guard, inv)
    assert rc == 1 and len(out) == 1 and word in out[0], out


def test_an_open_channel_is_named_before_it_is_heard():
    assert t.judge(_guard("MEASUREMENT", opened="Hand4"), _inv())[0] == 1


def test_an_unknown_mixer_state_says_so():
    g = _guard()
    g["cg"]["advisory"]["text"] = "cg strict (mbc proof: the mbc proof answered HTTP 503, program tree: mbc only)"
    rc, out = t.judge(g, _inv())
    assert rc == 1 and "HTTP 503" in out[0]


@pytest.mark.parametrize("guard, inv", [(None, _inv()), (_guard("MEASUREMENT", age_s=60), _inv()),
                                        (_guard("MEASUREMENT"), None), (_guard("UNKNOWN", reason="no audio"), _inv())])
def test_a_missing_reading_is_never_clean(guard, inv):
    assert t.judge(guard, inv)[0] == 2


def test_it_reads_the_guard_where_it_runs_the_stream_box(monkeypatch):
    # the sampler runs on stream-snv since issue 1637; strih-snv only forwarded the port for a while
    read = []
    monkeypatch.setattr(t, "_sampler", read.append)
    monkeypatch.setattr(t, "_inventory", lambda host: None)
    t.main([])
    assert read == ["http://%s:8891/program-audio.json" % t.obs_fleet_table.fleet_host("stream-snv")]
