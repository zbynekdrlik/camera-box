"""issue 1567 -- the three facets that let the dev1 readers stop logging in to the Linux OBS boxes.

  * `genlock_audit_lines`  -- the newest raw `genlock-fifo audit '<input>':` line of every input among the
    log's last 800 lines (the window the frozen-input watchdog read over ssh);
  * `strih_obs_service`    -- the word `systemctl --user is-active strih-obs.service` answered;
  * `dsync_version_output` -- what `dsync --version` printed (the dev1 gate keeps the one parser).
A Windows box serves none of them: its payload is unchanged. A read that could not run omits its key
(UNKNOWN for the reader), never a guessed value.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys

import pytest

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import bundle_state_gather as bsg  # noqa: E402
import bundle_state_host as host  # noqa: E402
import bundle_state_video as bsv  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("bundle_state_server_facets_1567",
                                               _SCRIPTS / "bundle-state-server.py")
bss = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bss)


def _audit(name, received, t="12:00:00.000"):
    return f"{t}: genlock-fifo audit '{name}': received={received} consumed=1 locked=1"


# --- genlock_audit_lines -------------------------------------------------------------------------

def test_the_newest_audit_line_of_every_input_is_kept_raw_in_log_order():
    text = "\n".join([_audit("NDI cam1", 1), _audit("JXS cam2 src", 5), "12:00:00.1: other",
                      _audit("NDI cam1", 2)]) + "\n"
    assert bsv.genlock_audit_lines(text) == [_audit("JXS cam2 src", 5), _audit("NDI cam1", 2)]


def test_only_the_last_800_lines_count():
    old = _audit("NDI gone", 9)
    assert bsv.genlock_audit_lines("\n".join([old] + ["x"] * 799)) == [old]
    assert bsv.genlock_audit_lines("\n".join([old] + ["x"] * 800)) is None


def test_no_audit_line_omits_the_facet_like_every_other_one():
    assert bsv.genlock_audit_lines("12:00:00.000: hello\n") is None
    assert bsv.genlock_audit_lines("") is None


# --- strih_obs_service ---------------------------------------------------------------------------

def _run(stdout="", rc=0, exc=None, calls=None):
    def run(argv, **kw):
        if calls is not None:
            calls.append(argv)
        assert kw.get("timeout"), "every on-box read is bounded"
        if exc:
            raise exc
        return subprocess.CompletedProcess(argv, rc, stdout, "")
    return run


@pytest.mark.parametrize("stdout,rc,want", [
    ("active\n", 0, "active"), ("inactive\n", 3, "inactive"), ("activating\n", 3, "activating"),
    ("failed\n", 3, "failed"), ("", 1, "inactive")])
def test_the_unit_state_is_the_word_systemctl_answered(stdout, rc, want):
    calls = []
    assert host.strih_obs_service_state(run=_run(stdout, rc, calls=calls)) == want
    assert calls == [["systemctl", "--user", "is-active", "strih-obs.service"]]


@pytest.mark.parametrize("exc", [OSError("no systemctl"), subprocess.TimeoutExpired("systemctl", 5)])
def test_a_unit_read_that_did_not_run_is_unknown(exc):
    assert host.strih_obs_service_state(run=_run(exc=exc)) == ""


# --- dsync_version_output ------------------------------------------------------------------------

def _bin(d, name, body):
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return p


def test_the_dsync_version_is_the_binarys_own_output_cached_per_binary(tmp_path):
    d = tmp_path / "bin"
    cache = {}
    _bin(d, "dsync", f"echo run >> {tmp_path}/runs\necho 'dsync 1.22.0'\n")
    for _ in range(3):
        assert host.dsync_version_output(path=str(d), cache=cache) == "dsync 1.22.0"
    assert (tmp_path / "runs").read_text().count("run") == 1
    _bin(d, "dsync", "echo 'dsync 1.23.0 new'\n")        # an upgrade replaces the binary
    assert host.dsync_version_output(path=str(d), cache=cache) == "dsync 1.23.0 new"


def test_a_box_with_only_the_old_binary_name_is_read_too(tmp_path):
    _bin(tmp_path / "bin", "dantesync", "echo 'dantesync 1.17.0'\n")
    assert host.dsync_version_output(path=str(tmp_path / "bin"), cache={}) == "dantesync 1.17.0"


def test_a_failed_version_read_is_empty_and_never_cached(tmp_path):
    d, cache = tmp_path / "bin", {}
    assert host.dsync_version_output(path=str(d), cache=cache) == ""
    p = _bin(d, "dsync", "exit 1\n")
    st = p.stat()
    assert host.dsync_version_output(path=str(d), cache=cache) == ""
    assert cache == {}
    p.write_text("#!/bin/sh\necho 'dsync 1.22.0'\n")
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert host.dsync_version_output(path=str(d), cache=cache) == "dsync 1.22.0"


# --- the server ----------------------------------------------------------------------------------

def _gather(monkeypatch, tmp_path, windows):
    monkeypatch.setattr(bss, "IS_WINDOWS", windows)
    monkeypatch.setattr(bss, "gather_ndi_inputs", lambda *_a: {})
    monkeypatch.setattr(bss, "_windows_identity_facets", lambda *_a, **_k: {})
    monkeypatch.setattr(bss, "_obs_handles_facets", lambda: {})
    monkeypatch.setattr(bss.bsg, "linux_box_facets",
                        lambda: {"strih_obs_service": "active", "dsync_version_output": "dsync 1.22.0"})
    (tmp_path / "obs.txt").write_text(_audit("NDI cam1", 7) + "\n")
    return bss.gather_bundle_state("127.0.0.1", "", str(tmp_path), "", [], genlock_build_sha_file="")


def test_a_linux_box_serves_the_three_facets(monkeypatch, tmp_path):
    body = _gather(monkeypatch, tmp_path, windows=False)
    assert body["genlock_audit_lines"] == [_audit("NDI cam1", 7)]
    assert body["strih_obs_service"] == "active"
    assert body["dsync_version_output"] == "dsync 1.22.0"


def test_a_windows_box_serves_none_of_them(monkeypatch, tmp_path):
    body = _gather(monkeypatch, tmp_path, windows=True)
    assert not {"genlock_audit_lines", "strih_obs_service", "dsync_version_output"} & set(body)


def test_linux_box_facets_names_every_read(monkeypatch):
    monkeypatch.setattr(host, "lan_nic_state", lambda: "b rig0 3 1")   # issue 1553
    monkeypatch.setattr(host, "strih_obs_service_state", lambda: "failed")
    monkeypatch.setattr(host, "dsync_version_output", lambda: "")
    assert bsg.linux_box_facets() == {"strih_obs_service": "failed", "dsync_version_output": "",
                                       "lan_nic": "b rig0 3 1"}
