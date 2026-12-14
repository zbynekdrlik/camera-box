"""Issue 1593 (release E2E 49139623930 attempt 2): YouTube served a VOD with its WHOLE audio
(1079.6 s) and only 219.6 s of its video. The issue-1482 partial-archive guard read the
container's duration, which is the longest stream, so the partial file was judged and the decode
fell 7 frames short of its packets (UNKNOWN). The guard must read the SHORTER of the video and the
audio stream."""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
import youtube_leg_verdict as v  # noqa: E402

VOD = "B88_lESDOrc"


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _fake_streams(calls, fetches):
    """yt-dlp writes a file; the n-th fetch's file has fetches[n] = (video_s, audio_s) (the last
    repeats). ffprobe answers like the real one: the container = the longest stream, a stream query
    = that stream."""
    streams = {}

    def fake_run(cmd, timeout, text=False, check=False):
        calls.append(cmd)
        if cmd[0] == "yt-dlp":
            path = cmd[cmd.index("-o") + 1]
            n = sum(1 for c in calls if c[0] == "yt-dlp") - 1
            streams[path] = fetches[min(n, len(fetches) - 1)]
            open(path, "wb").close()
            return None
        assert cmd[0] == "ffprobe", cmd
        video, audio = streams[cmd[-1]]
        if "-select_streams" in cmd:
            sel = cmd[cmd.index("-select_streams") + 1]
            out = {"v:0": video, "a:0": audio}[sel]
        else:
            out = max(video, audio)
        return type("R", (), {"stdout": f"{out}\n"})()

    return fake_run


def test_a_vod_whose_video_lags_its_audio_is_fetched_again_1593(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(v, "run_bounded", _fake_streams(calls, [(219.6, 1079.6), (1079.6, 1079.6)]))
    clk = FakeClock()
    path = v.fetch_vod(VOD, str(tmp_path), ready_deadline_s=600, sleep=clk.sleep, clock=clk.now,
                       min_duration_s=1080.0 - v.VOD_SHORT_SLACK_S)
    assert os.path.isfile(path)
    assert [c[0] for c in calls].count("yt-dlp") == 2
    assert clk.t == v.YTDLP_RETRY_S


def test_a_vod_whose_video_stays_short_fails_at_the_deadline_naming_the_video_1593(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(v, "run_bounded", _fake_streams(calls, [(219.6, 1079.6)]))
    clk = FakeClock()
    with pytest.raises(RuntimeError, match=r"219\.6 s"):
        v.fetch_vod(VOD, str(tmp_path), ready_deadline_s=100, sleep=clk.sleep, clock=clk.now,
                    min_duration_s=990.0)
    assert not os.path.exists(os.path.join(str(tmp_path), f"vod-{VOD}.mp4"))


def test_media_duration_reads_the_shorter_stream_of_a_real_file_1593(tmp_path):
    f = str(tmp_path / "partial.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x36:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=f=1000:d=6", "-c:v", "mpeg4", "-c:a", "aac", f],
                   check=True, timeout=60)
    assert v.media_duration(f) == pytest.approx(2.0, abs=0.1)
