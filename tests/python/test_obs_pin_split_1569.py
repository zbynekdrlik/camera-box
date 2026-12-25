"""Issue 1569 (owner 1.12.2026): the Linux OBS release must not wait on the Windows build.

`scripts/obs-release.pin` may carry the Windows half under its OWN tag + commit
(`OBS_RELEASE_WINDOWS_TAG` / `OBS_RELEASE_WINDOWS_COMMIT`, always as a pair): the Linux boxes then take
the new release while the Windows boxes stay on the release their zip came from. Without the pair the
Windows half is the Linux tag + commit (every pin before this change). The Windows zip is fetched from,
cached under and verified against the Windows tag + commit, and the deploy planner writes that commit
into a Windows box's markers. The fake releases of test_obs_release_windows_1505.py are reused (imported
as a module, so its tests are not collected twice)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_obs_release_windows_1505 as w  # noqa: E402

LX_TAG = "v9.9.8"
LX_COMMIT = "def1569"


def _split(tmp, windows=True):
    """The 1505 fake Windows release (tag w.TAG, commit w.COMMIT) + a pin whose LINUX half is a newer
    release; WINDOWS=False drops the Windows tag/commit pair (the pre-split pin shape)."""
    env = w._release(tmp)
    pin = tmp / "obs-release.pin"
    text = pin.read_text().replace("OBS_RELEASE_TAG=%s\n" % w.TAG, "OBS_RELEASE_TAG=%s\n" % LX_TAG)
    text = text.replace("OBS_RELEASE_COMMIT=%s\n" % w.COMMIT, "OBS_RELEASE_COMMIT=%s\n" % LX_COMMIT)
    if windows:
        text += "OBS_RELEASE_WINDOWS_TAG=%s\nOBS_RELEASE_WINDOWS_COMMIT=%s\n" % (w.TAG, w.COMMIT)
    pin.write_text(text)
    return env


def test_the_windows_half_has_its_own_tag_and_commit(tmp_path):
    env = _split(tmp_path)
    r = w._lib('obs_pin_tag "$1"; obs_pin_commit "$1"; obs_pin_windows_tag "$1"; obs_pin_windows_commit "$1"',
               str(w.REPO), env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [LX_TAG, LX_COMMIT, w.TAG, w.COMMIT]


def test_a_pin_without_the_pair_uses_the_linux_release_for_windows(tmp_path):
    env = w._release(tmp_path)
    r = w._lib('obs_pin_windows_tag "$1"; obs_pin_windows_commit "$1"', str(w.REPO), env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [w.TAG, w.COMMIT]


def test_half_a_pair_or_a_malformed_value_is_a_named_failure(tmp_path):
    env = _split(tmp_path)
    pin = tmp_path / "obs-release.pin"
    base = pin.read_text()
    for bad, want in ((base.replace("OBS_RELEASE_WINDOWS_COMMIT=%s\n" % w.COMMIT, ""), "OBS_RELEASE_WINDOWS_COMMIT"),
                      (base.replace("OBS_RELEASE_WINDOWS_TAG=%s\n" % w.TAG, ""), "OBS_RELEASE_WINDOWS_TAG"),
                      (base.replace("OBS_RELEASE_WINDOWS_TAG=%s" % w.TAG, "OBS_RELEASE_WINDOWS_TAG=9.9.7"),
                       "OBS_RELEASE_WINDOWS_TAG"),
                      (base.replace("OBS_RELEASE_WINDOWS_COMMIT=%s" % w.COMMIT, "OBS_RELEASE_WINDOWS_COMMIT=xyz"),
                       "OBS_RELEASE_WINDOWS_COMMIT")):
        pin.write_text(bad)
        for fn in ("obs_pin_windows_tag", "obs_pin_windows_commit"):
            r = w._lib('%s "$1"' % fn, str(w.REPO), env=env)
            assert r.returncode == 1 and want in r.stderr and r.stdout == "", (fn, want, r.stdout, r.stderr)


def test_the_windows_zip_comes_from_the_windows_release(tmp_path):
    env = _split(tmp_path)
    r, dest = w._bundle(tmp_path, env)
    assert r.returncode == 0, r.stderr
    assert (dest / "GENLOCK_BUILD_SHA.txt").read_text().strip() == w.COMMIT
    assert (tmp_path / "cache" / w.TAG / w.ZIP).is_file(), "cached under the Windows tag"
    assert not (tmp_path / "cache" / LX_TAG).exists(), "never fetched under the Linux tag"
    assert "%s (%s) Windows bundle" % (w.TAG, w.COMMIT) in r.stderr


def test_the_plan_writes_the_windows_commit_into_a_windows_box(tmp_path, monkeypatch):
    monkeypatch.setenv("OBS_FLEET_NO_OBS", "")   # issue 1647: the Windows path, on a box that has an OBS
    env = _split(tmp_path)
    r, tree = w._bundle(tmp_path, env)
    assert r.returncode == 0, r.stderr
    r = w._deploy(tmp_path, env, "--plan", "--stage", str(tree), "--boxes", "resolume-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "Write-MarkerAtomic (Join-Path $obsDir 'GENLOCK_BUILD_SHA.txt')  '%s'" % w.COMMIT in out
    assert "C:\\stage-genlock-%s" % w.COMMIT in out
    assert w.ZIP in out and "obs-windows-x64-%s.zip" % LX_TAG not in out
    assert "@('4', 'output_stats=1')" in out, "the stats pair of the Windows release's own manifest"
    assert "take the pinned obs release %s (%s)" % (w.TAG, w.COMMIT) in out
    assert "\tobs-%s\t%s\tresolume-snv\tfull" % (w.TAG, w.COMMIT) in out
    assert LX_COMMIT not in out.split("box=resolume-snv", 1)[1]


def test_the_real_pin_parses_both_halves():
    r = w._lib('obs_pin_tag "$1"; obs_pin_commit "$1"; obs_pin_windows_tag "$1"; obs_pin_windows_commit "$1"',
               str(w.REPO))
    assert r.returncode == 0, r.stderr
    assert len(r.stdout.split()) == 4
