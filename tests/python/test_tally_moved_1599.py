"""Issue 1599: the tally code moved to zbynekdrlik/tally; camera-box keeps only the install of its pinned
release. These pin that the moved code stays out of this tree, CI builds no firmware any more, and the
strih deploy stages the release instead of archiving a tally dir.
"""
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent


MOVED = ("tally", "scripts/strih_tally.py", "scripts/strih_tally_decision.py", "scripts/cambox_tally.py",
         "scripts/tally-set-id-of.py", "systemd/strih-tally.service.in", "systemd/strih-tally-mdns.service",
         "systemd/cambox-tally.service", "docs/superpowers/specs/2026-10-12-strih-tally-design.md",
         "docs/superpowers/plans/2026-10-12-strih-tally.md")


def test_the_moved_tally_code_is_not_in_this_tree():
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    for path in MOVED:
        assert not any(t == path or t.startswith(path + "/") for t in tracked), f"{path} lives in zbynekdrlik/tally now"


def test_ci_builds_no_tally_firmware_any_more():
    ci = (REPO / ".github/workflows/ci.yml").read_text()
    assert "\n  tally-firmware:\n" not in ci and "build-firmware" not in ci
    notify = ci[ci.index("\n  notify-on-failure:"):]
    assert "tally-firmware" not in notify.split("needs:", 1)[1].split("\n", 1)[0]


def test_the_strih_deploy_stages_the_release_and_archives_no_tally_dir():
    deploy = (REPO / "scripts/lib/strih-snv-deploy.sh").read_text()
    assert deploy.count('tally_release_ensure "$w/repo"') == 1
    assert deploy.index('shading_release_service "$w/repo"') < deploy.index('tally_release_ensure "$w/repo"') \
        < deploy.index('strih_lx_tree_check "$w/repo"')
    r = subprocess.run(["bash", "-c", '. "$1" && strih_lx_tree_paths', "h", str(REPO / "scripts/lib/strih-snv-deploy.sh")],
                       capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stderr
    assert not any(p.startswith("tally") for p in r.stdout.split()), r.stdout
