"""Issue 1567: the dev1 wrong-cadence pager reads each camera's own counter page, never ssh.

`cadence-alert-watchdog` logged in to the strih box every 5 min for the `NDI camN` audit lines of its OBS
log. On the JPEG XS rig those inputs are gone: 78 passes read 546 of 546 inputs UNKNOWN (16.12.2026), so a
camera left on 50 fps would never have paged. It now reads `http://<camera>:8896/video.json` and measures
delta(capture_frames) / delta(capture_window_at): both are written at the same 5-s fold on the camera. Not
`read_at`: that is the moment of the request, up to 5 s after the counter last moved.

The real script runs here pass by pass with its fetch, camera, state and notify seams, over a page captured
from cam3 on 16.12.2026 (one read-only curl). ssh / sshpass on PATH are traps: a call is logged and fails.
"""
import json
import os
import re
import subprocess
import time
from calendar import timegm
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
WATCHDOG = SCRIPTS / "cadence-alert-watchdog.sh"
REAL = json.loads((ROOT / "tests" / "fixtures" / "video_json_cam3_1567.json").read_text())
T0 = timegm(time.strptime(REAL["capture_window_at"], "%Y-%m-%dT%H:%M:%SZ"))
ADDR = {"cam3": "10.0.0.3", "cam5": "10.0.0.5"}


def utc(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def page(cam="cam3", at=0, frames=0, read_lag=3, **over):
    """The real page, its last capture window AT seconds and its counter FRAMES after the captured one."""
    doc = dict(REAL, node=cam, capture_frames=REAL["capture_frames"] + frames,
               capture_window_at=utc(T0 + at), read_at=utc(T0 + at + read_lag))
    doc.update(over)
    return doc


class Rig:
    def __init__(self, tmp_path, cameras=("cam3",), active="cam3 cam5"):
        self.t, self.cameras, self.active = tmp_path, cameras, active
        (tmp_path / "bin").mkdir()
        for tool in ("ssh", "sshpass"):
            self._exe(tmp_path / "bin" / tool, '#!/bin/sh\necho "$0 $*" >> "$SSH_LOG"\nexit 1\n')
        self._exe(tmp_path / "fetch", '#!/bin/sh\necho "$1" >> "$FETCH_LOG"\n[ -f "$FX/$1" ] && cat "$FX/$1"\n')
        (tmp_path / "notify.py").write_text(
            "import json, os, sys\nopen(os.environ['NOTIFY_LOG'], 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")

    @staticmethod
    def _exe(path, body):
        path.write_text(body)
        path.chmod(0o755)

    def run(self, *docs, dry_run=False, **env):
        """One pass; DOCS are the pages the cameras serve now (none for a camera = it does not answer)."""
        for a in ADDR.values():
            (self.t / a).unlink(missing_ok=True)
        for cam, doc in zip(self.cameras, docs):
            if doc is not None:
                (self.t / ADDR[cam]).write_text(doc if isinstance(doc, str) else json.dumps(doc))
        e = {"PATH": f"{self.t / 'bin'}:{os.environ['PATH']}", "HOME": str(self.t), "FX": str(self.t),
             "SSH_LOG": str(self.t / "ssh.log"), "FETCH_LOG": str(self.t / "fetch.log"),
             "NOTIFY_LOG": str(self.t / "notify.log"), "AIRULESET_NOTIFY": str(self.t / "notify.py"),
             "CADENCE_CAMERAS": " ".join(f"{c}|{ADDR[c]}" for c in self.cameras),
             "CADENCE_FETCH_CMD": str(self.t / "fetch"), "CAMERA_ACTIVE_SET": self.active,
             "CADENCE_ALERT_STATE_FILE": str(self.t / "state"), **env}
        r = subprocess.run(["bash", str(WATCHDOG)] + (["--dry-run"] if dry_run else []), env=e,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        assert not (self.t / "ssh.log").exists(), (self.t / "ssh.log").read_text()
        return r.stderr

    def pages(self):
        log = self.t / "notify.log"
        return [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []


def verdict(log, cam="cam3"):
    found = re.findall(rf"\b{cam}\b.* -> (\w+)$", log, re.M)
    assert len(found) == 1, log
    return found[0]


def test_a_healthy_camera_slightly_off_nominal_is_ok(tmp_path):
    rig = Rig(tmp_path)
    assert verdict(rig.run(page())) == "UNKNOWN"  # the first read only seeds
    log = rig.run(page(at=300, frames=17998))  # 59.993 fps
    assert verdict(log) == "OK" and "fps=59.993" in log, log
    assert rig.pages() == []


def test_a_camera_on_50_fps_pages_once_confirmed_then_is_throttled_and_recovers(tmp_path):
    rig = Rig(tmp_path)
    rig.run(page())
    assert verdict(rig.run(page(at=300, frames=15000))) == "WRONG"
    assert rig.pages() == [], "one wrong window never pages"
    assert verdict(rig.run(page(at=600, frames=30000))) == "WRONG"
    sent = rig.pages()
    assert len(sent) == 1, sent
    body, key = sent[0][sent[0].index("--body") + 1], sent[0][sent[0].index("--dedup-key") + 1]
    assert "kadencia kamery" in body and "cam3" in body and "50.0 fps" in body and "prepni kameru späť" in body, body
    assert key == "cadence-cam3", key
    rig.run(page(at=900, frames=45000))
    assert len(rig.pages()) == 1, "a standing fault is throttled"
    log = rig.run(page(at=1200, frames=63000))
    assert verdict(log) == "OK" and "RECOVERY" in log and len(rig.pages()) == 1, log


def test_the_rate_uses_the_time_the_counter_moved_not_the_time_of_the_request(tmp_path):
    # 65 s of a true 60 fps; the first request came 0 s after the fold and the second 5 s after it
    rig = Rig(tmp_path)
    rig.run(page(read_lag=0))
    log = rig.run(page(at=65, frames=3900, read_lag=5))
    assert verdict(log) == "OK" and "fps=60.000" in log, log


def test_an_unreachable_camera_is_unknown_and_never_pages(tmp_path):
    rig = Rig(tmp_path)
    for _ in range(30):  # past the 24-pass blind-tap threshold
        assert verdict(rig.run(None)) == "UNKNOWN"
    assert rig.pages() == []


def test_an_unreachable_pass_breaks_the_confirm_streak(tmp_path):
    rig = Rig(tmp_path)
    rig.run(page())
    assert verdict(rig.run(page(at=300, frames=15000))) == "WRONG"
    assert verdict(rig.run(None)) == "UNKNOWN"
    assert verdict(rig.run(page(at=900, frames=45000))) == "WRONG"
    assert rig.pages() == []


def test_a_camera_outside_the_active_set_is_not_read_and_never_pages(tmp_path):
    rig = Rig(tmp_path, cameras=("cam3", "cam5"), active="cam5")
    for i in range(3):
        log = rig.run(page(at=300 * i, frames=7500 * i), page("cam5", at=300 * i, frames=18000 * i))
        assert verdict(log, "cam3") == "SKIP", log
    assert verdict(log, "cam5") == "OK", log
    assert rig.pages() == []
    assert set((tmp_path / "fetch.log").read_text().split()) == {ADDR["cam5"]}


def test_a_restarted_program_reseeds(tmp_path):
    rig = Rig(tmp_path)
    rig.run(page())
    # the counter went back
    assert verdict(rig.run(page(at=300, capture_frames=9000))) == "UNKNOWN"
    # a new run whose counter is already higher than the kept one
    assert verdict(rig.run(page(at=600, capture_frames=9500, run_id="other:1"))) == "UNKNOWN"
    # the next window of the new run is graded
    assert verdict(rig.run(page(at=900, capture_frames=27500, run_id="other:1"))) == "OK"
    assert rig.pages() == []


def test_a_short_window_and_a_stalled_capture_are_unknown(tmp_path):
    rig = Rig(tmp_path)
    rig.run(page())
    assert verdict(rig.run(page(at=30, frames=1500))) == "UNKNOWN"
    assert verdict(rig.run(page(at=30, frames=1500, read_lag=300))) == "UNKNOWN"  # no new window since
    assert rig.pages() == []


def test_the_first_minute_of_a_program_start_is_no_sample(tmp_path):
    rig = Rig(tmp_path)
    log = rig.run(page(run_start=utc(T0 - 20)))
    assert verdict(log) == "UNKNOWN" and "SETTLING" in log, log
    assert verdict(rig.run(page(at=300, frames=15000))) == "UNKNOWN", "the settling read was no base"


def test_a_camera_that_answers_with_no_usable_counters_says_so_once(tmp_path):
    rig = Rig(tmp_path)
    bad = page()
    del bad["capture_window_at"]
    for body in (bad, page(cam="cam5"), page(schema=2), page(capture_frames="x"), "{broken"):
        log = rig.run(body, CADENCE_TAP_BROKEN_THRESHOLD="5")
        assert verdict(log) == "UNKNOWN" and "INVALID" in log, log
    sent = rig.pages()
    assert len(sent) == 1 and sent[0][-1] == "cadence-tap-cam3", sent
    rig.run(bad, CADENCE_TAP_BROKEN_THRESHOLD="5")
    assert len(rig.pages()) == 1


def test_a_dry_run_sends_nothing(tmp_path):
    rig = Rig(tmp_path)
    for i in range(3):
        log = rig.run(page(at=300 * i, frames=15000 * i), dry_run=True)
    assert "WOULD alert" in log and rig.pages() == [], log


def test_the_script_holds_no_ssh_and_its_unit_outlasts_a_worst_pass():
    code = [ln for ln in WATCHDOG.read_text().splitlines() if not ln.lstrip().startswith("#")]
    for word in ("ssh", "powershell", "strih-log-read", "ps-encoded"):
        assert not [ln for ln in code if word in ln.lower()], word
    consts = dict(re.findall(r"^(\w+_TIMEOUT)=(\d+)$", WATCHDOG.read_text(), re.M))
    c = {k: int(v) for k, v in consts.items()}
    worst = c["ROSTER_TIMEOUT"] + 7 * (c["CURL_TIMEOUT"] + c["DECIDE_TIMEOUT"] + c["NOTIFY_TIMEOUT"])
    unit = (ROOT / "systemd" / "cadence-alert-watchdog.service").read_text()
    assert int(re.search(r"^TimeoutStartSec=(\d+)$", unit, re.M).group(1)) > worst, worst
