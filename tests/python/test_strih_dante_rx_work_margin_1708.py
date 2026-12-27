"""issue 1708 (obs#210, dstack#705): how late OBS may still take a received Dante block.

On both services of 27.12.2026 the sound pump woke 17.3 / 17.5 ms late; obs allowed 15 ms and left 8 to 17 ms of
silence. obs v1.1.0 takes `rx_work_margin_ms` (15..42.6, unset = 15). OBS plays the source on the two stream boxes
later than 40 ms after its play time, so the box fact STRIH_DANTE_RX_WORK_MARGIN_MS is 40 there and `none` on the
strih boxes. An older OBS refuses a file with the key and starts without its Dante device.
"""
import sys
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_strih_dante_terms_1513 as t  # noqa: E402

KEY = "STRIH_DANTE_RX_WORK_MARGIN_MS"
LINE = ("12:00:00.500: [dante-input] dante-input start: a received block may reach OBS up to 40 ms late "
        "(rx_work_margin_ms; dlink's rx_margin, 15 ms unless set; obs#210)")

TOML = t.TOML_STREAM.replace("[[subscribe]]", "rx_work_margin_ms = 40.0\n[[subscribe]]")


@pytest.fixture
def declared(monkeypatch):
    """The replayed stream-snv of test_strih_dante_terms_1513 with today's value of this fact."""
    monkeypatch.setitem(t.STREAM_SNV_PRE_1553, KEY, "40")


def _stream(tmp_path, toml=TOML, line=LINE):
    return t._stream(tmp_path, toml=toml, extra=(t.SPLIT, t.TXLINE, t.NETLAT) + ((line,) if line else ()))


def test_only_the_stream_boxes_declare_40_ms():
    got = {b: t._facts(b)[KEY] for b in ("strih-snv", "strih-pp", "stream-snv", "stream-pp")}
    assert got == {"strih-snv": "none", "strih-pp": "none", "stream-snv": "40", "stream-pp": "40"}


@pytest.mark.parametrize("value", ["none", "15", "15.0", "40", "42.6", "42.60"])
def test_a_valid_value_loads(tmp_path, value):
    r = t._load(tmp_path, "stream-snv", {KEY: value})
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("value", ["0", "14.9", "42.7", "43", "100", "-15", "x", "040", "40.", "4e1", "40 ms", "40.1234567", "٤٠"])
def test_a_value_obs_would_refuse_never_loads(tmp_path, value):
    r = t._load(tmp_path, "stream-snv", {KEY: value})
    assert r.returncode != 0 and KEY in r.stderr, r.stderr


def test_the_file_of_a_stream_box_has_the_key_above_the_subscriptions(tmp_path):
    r = t._render(tmp_path, "stream-snv", "enp56s0.70")
    assert r.returncode == 0, r.stderr
    assert tomllib.loads(r.stdout)["rx_work_margin_ms"] == 40.0
    assert "rx_work_margin_ms = 40.0\n" in r.stdout.split("[[subscribe]]", 1)[0]


def test_the_file_of_a_strih_never_has_it(tmp_path):
    r = t._render(tmp_path, "strih-snv", "enp7s0.70")
    assert r.returncode == 0 and "rx_work_margin_ms" not in r.stdout, r.stdout + r.stderr


def test_verify_passes_the_declared_value(tmp_path, declared):
    r = _stream(tmp_path)
    assert "BAD" not in r.stdout, r.stdout
    assert "OK (program-dante) rx work margin 40 ms" in r.stdout, r.stdout


def test_verify_fails_a_file_without_the_key(tmp_path, declared):
    r = _stream(tmp_path, toml=t.TOML_STREAM)
    assert "BAD (program-dante) latency terms" in r.stdout and "rx_work_margin_ms" in r.stdout, r.stdout


def test_verify_fails_an_obs_that_started_without_it(tmp_path, declared):
    r = _stream(tmp_path, line=None)
    assert "BAD (program-dante) no 'a received block may reach OBS' start line" in r.stdout, r.stdout


def test_verify_fails_an_obs_with_another_value(tmp_path, declared):
    r = _stream(tmp_path, line=LINE.replace("40 ms late", "20 ms late"))
    assert "BAD (program-dante) rx work margin 20 ms, the facts say 40 ms" in r.stdout, r.stdout


def test_verify_fails_an_obs_that_runs_it_undeclared(tmp_path):
    r = _stream(tmp_path, toml=t.TOML_STREAM)
    assert "BAD (program-dante) rx work margin 40 ms on a device whose facts declare none" in r.stdout, r.stdout


def test_verify_fails_the_key_on_a_strih_that_does_not_declare_it(tmp_path):
    r = t._strih(tmp_path, toml=t.TOML_STRIH.replace("[[subscribe]]", "rx_work_margin_ms = 40.0\n[[subscribe]]"))
    assert "BAD (program-dante) latency terms" in r.stdout and "rx_work_margin_ms" in r.stdout, r.stdout
