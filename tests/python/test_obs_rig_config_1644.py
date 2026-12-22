"""Issue 1644 / dcontroller#252: the OBS box's settings (obs-rig's /api/config, obs v0.4.101) at the box's one
address, and kept over an OBS restart:

  * :8899 hands GET / PUT /api/config and GET /api/schema to obs-rig unchanged: body, code, ETag, If-Match, token;
  * both launch seeders take their manifest through `obs-rig seeded`, so a saved value is not healed away;
  * a pick of a camera that only the box's own manifest declares is kept;
  * an old, failing or absent obs-rig leaves the plain seed: OBS always comes up on something.
"""
import http.client
import importlib.util
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
for p in (str(SCRIPTS), str(Path(__file__).resolve().parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import bundle_state_switch as sw  # noqa: E402
import strih_scenes  # noqa: E402
from test_jxs_camera_pick_1387 import CAM2, CAM3, CAM5, _obs, _pair  # noqa: E402
from test_obs_jxs_inputs_1387 import _manifest, oji  # noqa: E402

_spec = importlib.util.spec_from_file_location("bss_1644", SCRIPTS / "bundle-state-server.py")
bss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bss)


@pytest.fixture
def rig():
    """obs-rig: records each request, answers what the test set (raw bytes, so a changed body shows)."""
    r = SimpleNamespace(seen=[], answer=(200, b'{"b": 1,  "a":2}\n', {"ETag": '"v1"'}))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            r.seen.append((self.command, self.path, body, dict(self.headers)))
            code, raw, headers = r.answer
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_PUT = _any

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    r.addr = f"127.0.0.1:{srv.server_address[1]}"
    yield r
    srv.shutdown()
    srv.server_close()


def _server(tmp_path, switch):
    state = bss._State()
    state.output = SimpleNamespace(status=SimpleNamespace(switch=switch), clock=lambda: 0.0)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), bss.make_handler(SimpleNamespace(obs_log_dir=str(tmp_path)), state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def ask(tmp_path, rig):
    srv = _server(tmp_path, sw.Switch(rig.addr))

    def _ask(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        c.request(method, path, body=body, headers=headers or {})
        a = c.getresponse()
        out = (a.status, a.read(), dict(a.getheaders()))
        c.close()
        return out

    yield _ask
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("path", ["/api/config", "/api/schema"])
def test_a_read_comes_back_byte_for_byte_with_its_etag(ask, rig, path):
    code, raw, headers = ask("GET", path)
    assert (code, raw, headers.get("ETag")) == (200, b'{"b": 1,  "a":2}\n', '"v1"')
    assert rig.seen[0][:2] == ("GET", path)


def test_a_change_reaches_obs_rig_with_its_tag_token_and_caller(ask, rig):
    rig.answer = (200, b'{"ok":1}', {"ETag": '"v2"'})
    body = b'{ "program_audio_sync_ms": 40 }'
    code, raw, headers = ask("PUT", "/api/config", body, {"If-Match": '"v1"', "Authorization": "Bearer t",
                                                          "User-Agent": "dcontroller/9", "X-Dcontroller-User": "zbynek"})
    assert (code, raw, headers["ETag"]) == (200, b'{"ok":1}', '"v2"')
    method, path, got, sent = rig.seen[0]
    assert (method, path, got) == ("PUT", "/api/config", body)
    assert (sent["If-Match"], sent["Authorization"]) == ('"v1"', "Bearer t")
    assert "127.0.0.1" in sent["User-Agent"] and "dcontroller/9" in sent["User-Agent"] and "zbynek" in sent["User-Agent"]


def test_a_missing_if_match_stays_missing(ask, rig):
    ask("PUT", "/api/config", b"{}")
    assert "If-Match" not in rig.seen[0][3] and "Authorization" not in rig.seen[0][3]


@pytest.mark.parametrize("code", [400, 401, 409, 412, 500, 503])
def test_a_refusal_comes_back_unchanged(ask, rig, code):
    rig.answer = (code, b'{"error":"inputs[0].jxs_port: in use"}', {})
    assert ask("PUT", "/api/config", b"{}")[:2] == (code, b'{"error":"inputs[0].jxs_port: in use"}')


def test_a_silent_obs_rig_is_503_and_a_box_without_one_is_404(tmp_path, ask, rig):
    rig.answer = None  # the handler dies: no answer
    code, raw, _ = ask("GET", "/api/config")
    assert code == 503 and b"obs-rig" in raw
    srv = _server(tmp_path, None)
    try:
        for method, path in (("GET", "/api/config"), ("GET", "/api/schema"), ("PUT", "/api/config")):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request(method, path, body=b"{}" if method == "PUT" else None)
            assert c.getresponse().status == 404, (method, path)
            c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_body_over_the_limit_is_refused_here_and_the_schema_takes_no_put(ask, rig):
    assert ask("PUT", "/api/config", b"x" * (sw.MAX_CONFIG_BODY + 1))[0] == 400
    assert ask("PUT", "/api/schema", b"{}")[0] == 404
    assert rig.seen == []


# --- the launch seeding ----------------------------------------------------------------------------------------

def _obs_rig(tmp_path, monkeypatch, body):
    exe = tmp_path / "obs-rig"
    exe.write_text("#!/bin/sh\n" + body)
    exe.chmod(0o755)
    monkeypatch.setenv("OBS_RIG_BIN", str(exe))


def test_the_seed_is_asked_of_obs_rig_with_the_operators_config(tmp_path, monkeypatch):
    seed = tmp_path / "seed.json"
    seed.write_text('{"a": 1}')
    _obs_rig(tmp_path, monkeypatch, 'printf \'%s\\n\' "$*" > "$0.args"\necho \'{"a": 2}\'\n')
    assert json.loads(strih_scenes.seeded_text(str(seed), "/home/op/.local/state/obs-rig/config.json")) == {"a": 2}
    args = (tmp_path / "obs-rig.args").read_text().split()
    assert args == ["seeded", "--config-file", "/home/op/.local/state/obs-rig/config.json", str(seed)]


@pytest.mark.parametrize("body", ["exit 2\n", "echo not-json\n", "exit 0\n", None])
def test_a_broken_or_absent_obs_rig_leaves_the_plain_seed(tmp_path, monkeypatch, capsys, body):
    seed = tmp_path / "seed.json"
    seed.write_text('{"a": 1}')
    if body is None:
        monkeypatch.setenv("OBS_RIG_BIN", str(tmp_path / "none"))
    else:
        _obs_rig(tmp_path, monkeypatch, body)
    assert strih_scenes.seeded_text(str(seed)) == '{"a": 1}'
    assert ("WARN" in capsys.readouterr().err) == (body is not None), "a box without obs-rig is not a fault"


def test_a_missing_seed_file_is_still_not_found(tmp_path, monkeypatch):
    monkeypatch.setenv("OBS_RIG_BIN", str(tmp_path / "none"))
    with pytest.raises(FileNotFoundError):
        strih_scenes.seeded_text(str(tmp_path / "absent.json"))


def _saved_cam3_on_camera_9():
    return dict(CAM3, settings=dict(CAM3["settings"], jxs_port=7009, jxs_camera=9, genlock_latency_ms_src=50))


def _run_seeder(tmp_path, monkeypatch, obs, mode="--bootstrap"):
    seed, saved = tmp_path / "jxs-seed.json", tmp_path / "saved.json"
    seed.write_text(_manifest(CAM2, CAM3, CAM5))
    saved.write_text(_manifest(CAM2, _saved_cam3_on_camera_9(), CAM5))
    _obs_rig(tmp_path, monkeypatch, f"cat {saved}\n")
    monkeypatch.setattr(oji, "_client", lambda args: SimpleNamespace(req=obs.rpc))
    return oji.main([mode, "--manifest", str(seed)])


def test_a_saved_camera_and_pin_survive_the_launch_seeding(tmp_path, monkeypatch):
    obs = _obs()
    assert _run_seeder(tmp_path, monkeypatch, obs) == 0
    assert _pair(obs, "JXS cam3 src") == (7009, 9)
    assert obs.inputs["JXS cam3 src"][1]["genlock_latency_ms_src"] == 50


@pytest.mark.parametrize("name", ["JXS_cam2_src", "JXS_cam3_src"])
def test_a_pick_of_a_camera_only_the_box_manifest_declares_is_kept(tmp_path, monkeypatch, name):
    """The saved config moved cam3's input to camera 9; the operator then picks camera 3 on an input."""
    obs = _obs(JXS_cam3_src=dict(jxs_port=7009, jxs_camera=9), **{})
    obs.inputs[name.replace("_", " ")][1].update(jxs_port=7003, jxs_camera=3)
    assert _run_seeder(tmp_path, monkeypatch, obs) == 0
    assert _pair(obs, name.replace("_", " ")) == (7003, 3)


def test_enforce_mapping_puts_the_box_facts_back_not_the_saved_values(tmp_path, monkeypatch):
    obs = _obs(JXS_cam3_src=dict(jxs_port=7009, jxs_camera=9))
    assert _run_seeder(tmp_path, monkeypatch, obs, "--enforce-mapping") == 0
    assert _pair(obs, "JXS cam3 src") == (7003, 3)


def test_verify_grades_against_the_saved_values(tmp_path, monkeypatch, capsys):
    obs = _obs(JXS_cam3_src=dict(jxs_port=7009, jxs_camera=9, genlock_latency_ms_src=50))
    assert _run_seeder(tmp_path, monkeypatch, obs, "--verify") == 0
    out = capsys.readouterr().out
    assert "PASS (jxs-inputs) 'JXS cam3 src': port 7009 camera 9 pin 50 ms" in out and "FAIL (jxs-inputs)" not in out
