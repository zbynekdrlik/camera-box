"""issue 1642 -- scripts/avsync-report-post.sh posts the lip-sync report of every venue and raises no alarm.

Hermetic: a fake `curl` is dev2's status page and Discord, a fake `sshpass` is cam2's mode read.
"""

import pathlib
import subprocess

import pytest
from snv_facts_1584 import STREAM_SNV

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_REPORT = _ROOT / "scripts" / "avsync-report-post.sh"
_UNIT = _ROOT / "systemd" / "avsync-report-post.service"
_TIMER = _ROOT / "systemd" / "avsync-report-post.timer"

FITS = "measured: db=-5.0 [x] AV offset +0 fr (+0 ms) conf 6.0 :: A/V sync OK (offset 0 ms)"


def _exe(path, body):
    path.write_text(body)
    path.chmod(0o755)


def _run(tmp_path, args=(), rows=(), **extra):
    """One pass. `rows` = the venues dev2 has three fresh readings of. -> (process, urls read, posts)."""
    stub = tmp_path / "stub"
    stub.mkdir()
    urls, posts = tmp_path / "urls.log", tmp_path / "posts.log"
    _exe(
        stub / "curl",
        "#!/usr/bin/env python3\n"
        "import sys, time\n"
        "url = sys.argv[-1]\n"
        "if ':9898/' in url:\n"
        f"    open({str(urls)!r}, 'a').write(url + '\\n')\n"
        f"    if {extra.pop('down', False)!r}:\n"
        "        sys.exit(7)\n"
        f"    if url.rsplit('/', 1)[1] in {tuple(rows)!r}:\n"
        "        for d in (180, 90, 0):\n"
        f"            print(f'{{int(time.time()) - d}}\\t{FITS}')\n"
        "    sys.exit(0)\n"
        f"open({str(posts)!r}, 'a').write(sys.argv[sys.argv.index('-d') + 1].replace('\\n', ' ') + '\\n')\n"
        "print('{\"id\":\"1\"}\\n200', end='')\n",
    )
    _exe(stub / "sshpass", "#!/bin/sh\necho 'no test may log in to a camera' >&2\nexit 1\n")
    (tmp_path / "discord.env").write_text("DISCORD_BOT_TOKEN=fake\n")
    env = {
        "PATH": f"{stub}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "AVSYNC_DISCORD_ENV": str(tmp_path / "discord.env"),
        "AVSYNC_REPORT_STATE_FILE": str(tmp_path / "report-state.json"),
        "AVSYNC_PRODUCTION": "yes",
        **extra,
    }
    p = subprocess.run(["bash", str(_REPORT), *args], env=env, capture_output=True, text=True, timeout=60)

    def lines(f):
        return f.read_text().splitlines() if f.exists() else []

    return p, lines(urls), lines(posts)


def test_every_venue_is_read_from_dev2s_page_whether_its_box_is_on_or_not(tmp_path):
    p, urls, posts = _run(tmp_path, OBS_FLEET_HOME="nothing-is-home")
    assert p.returncode == 0, p.stderr
    assert sorted(urls) == ["http://10.77.9.12:9898/rows/pp", "http://10.77.9.12:9898/rows/snv"]
    assert posts == []


def test_a_post_names_its_venue(tmp_path):
    p, _, posts = _run(tmp_path, rows=["pp"])
    assert p.returncode == 0, p.stderr
    assert len(posts) == 1 and "[PP] 📐 A/V overené" in posts[0] and "(vysielanie)" in posts[0], posts


def test_two_venues_are_two_sessions(tmp_path):
    p, _, posts = _run(tmp_path, rows=["pp", "snv"])
    assert p.returncode == 0, p.stderr
    assert len(posts) == 2
    assert (tmp_path / "report-state-snv.json").exists() and (tmp_path / "report-state-pp.json").exists()


def test_a_page_that_does_not_answer_is_said_and_posts_nothing(tmp_path):
    p, _, posts = _run(tmp_path, down=True)
    assert p.returncode == 0 and p.stderr.count("does not answer") == 2, p.stderr
    assert posts == []


def test_a_table_without_any_venue_fails_the_pass(tmp_path):
    p, urls, _ = _run(tmp_path, AVSYNC_VENUES="nowhere")
    assert p.returncode == 1 and "selects no venue" in p.stderr, (p.returncode, p.stderr)
    assert urls == []


def test_it_raises_no_alarm_and_types_no_box_address():
    code = "\n".join(x for x in _REPORT.read_text().splitlines() if not x.lstrip().startswith("#"))
    assert "airuleset.py" not in code and "--dedup-key" not in code
    assert STREAM_SNV not in code


@pytest.mark.parametrize("want", ["OnUnitActiveSec=5min", "WantedBy=timers.target"])
def test_the_timer_runs_it_every_five_minutes(want):
    assert want in _TIMER.read_text()
    assert "/scripts/avsync-report-post.sh" in _UNIT.read_text()
