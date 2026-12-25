"""Issue 1627 (owner 19.12.2026): what camera-box's tooling stops, it starts again.

The resolume cg OBS relaunch (`launch-obs-genlock.sh --box resolume`) stops the owner's AutoHotkey
watcher (it would respawn a second obs64) and, under the issue-1372 guard, never started it again:
on 19.12.2026 05:23 it left the watcher that respawns Resolume Arena and the cg OBS off until the
owner was told to start it himself. The guard keeps the issue-1372 half (a watcher that was OFF is
never started) and gains the restore half:

- the guard stop records the running watcher's command line on the box BEFORE it stops it;
- the launch program starts exactly that again after the launch, verified, and removes the record;
- a deploy (which leaves OBS down) records too, so its STEP-2 relaunch restores the watcher;
- no record = nothing is started.

The fragments RUN in pwsh 7 with stub functions for the process cmdlets (the issue-1367 pattern:
a function outranks the cmdlet). A missing pwsh FAILS, never skips.
"""
import pytest
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_LIB = _ROOT / "scripts" / "lib" / "ahk-watchdog.sh"
_LAUNCH = _ROOT / "scripts" / "launch-obs-genlock.sh"
_DEPLOY = _ROOT / "scripts" / "deploy-genlock-fleet.sh"

_AHK_EXE = r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe"
_AHK_ARGS = r'"C:\Users\Resolume\Documents\_NLMEDIA resolume\_APPS\NL_STARTUP.ahk"'

@pytest.fixture(autouse=True)
def _the_windows_path_of_a_box_with_an_obs(monkeypatch):
    """issue 1647: resolume-snv's own OBS is retired; these tests drive the Windows path every box with
    an OBS (resolume-pp, grading-pp) still takes, so they switch that fact off."""
    monkeypatch.setenv("OBS_FLEET_NO_OBS", "")


def _pwsh():
    pwsh = os.environ.get("PWSH") or shutil.which("pwsh")
    home = os.path.expanduser("~/.local/pwsh74/pwsh")
    if not pwsh and os.access(home, os.X_OK):
        pwsh = home
    if not pwsh:
        raise AssertionError("no pwsh: install PowerShell 7 or set PWSH=/path/to/pwsh (the fragments must really run)")
    return pwsh


def _fragment(fn, *args):
    """The lib's PowerShell text, printed under the callers' set -euo pipefail."""
    script = 'set -euo pipefail\n. "$1"\nshift\n"$@"\n'
    r = subprocess.run(["bash", "-c", script, "harness", str(_LIB), fn, *args],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, f"{fn} {args}: rc={r.returncode}\n{r.stderr}"
    return r.stdout


# A model of the box: which AutoHotkey64 runs (state.json), what was started (started.log).
_STUBS = r"""
$ErrorActionPreference = 'Stop'
$global:State = $args[0]
$global:Started = $args[1]
function Read-Ahk { @(Get-Content -LiteralPath $global:State -Raw | ConvertFrom-Json) | Where-Object { $_ } }
function Write-Ahk($list) { ConvertTo-Json -InputObject @($list) -Depth 3 | Set-Content -LiteralPath $global:State }
function Get-Process {
  [CmdletBinding()] param([Parameter(Position=0)][string[]]$Name, [int]$Id)
  if ($Name -contains 'AutoHotkey64') {
    foreach ($a in Read-Ahk) { [pscustomobject]@{ Name='AutoHotkey64'; Id=$a.id; HasExited=$false; Threads=@(1,2); SessionId=1 } }
  }
}
function Wait-Process { [CmdletBinding()] param([Parameter(ValueFromPipeline=$true)]$InputObject, [int]$Timeout) process { } }
function Stop-Process {
  [CmdletBinding()] param([string]$Name, [int]$Id, [switch]$Force)
  if ($Name -eq 'AutoHotkey64') { Write-Ahk @() }
}
function Get-CimInstance {
  [CmdletBinding()] param([string]$ClassName, [string]$Filter)
  foreach ($a in Read-Ahk) { [pscustomobject]@{ Name='AutoHotkey64.exe'; ProcessId=$a.id; ExecutablePath=$a.exe; CommandLine=$a.cl } }
}
function Start-Process {
  [CmdletBinding()] param([string]$FilePath, [string[]]$ArgumentList, [string]$WorkingDirectory)
  Add-Content -LiteralPath $global:Started -Value ("START " + $FilePath + " | " + ($ArgumentList -join ' '))
  if ($env:STUB_START_FAILS -ne '1' -and $FilePath -like '*AutoHotkey64.exe') {
    $cl = '"' + $FilePath + '" ' + ($ArgumentList -join ' ')
    Write-Ahk @(@(Read-Ahk) + [pscustomobject]@{ id = 4242; exe = $FilePath; cl = $cl.Trim() })
  }
}
function Start-Sleep { [CmdletBinding()] param([int]$Seconds, [int]$Milliseconds) }
"""


class _Box:
    def __init__(self, running):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="ahk1627-"))
        self.state = self.dir / "state.json"
        self.started = self.dir / "started.log"
        self.started.write_text("")
        self.programdata = self.dir / "ProgramData"
        self.programdata.mkdir()
        self.set_running(running)

    def set_running(self, running):
        self.state.write_text(json.dumps(running))

    def running(self):
        v = json.loads(self.state.read_text() or "[]")
        return v if isinstance(v, list) else [v]

    def marker(self):
        return self.programdata / "camera-box" / "ahk-stopped-by-camera-box.json"

    def run(self, body, extra_env=None):
        script = self.dir / "run.ps1"
        script.write_text(_STUBS + "\n" + body + "\nexit 0\n")
        env = dict(os.environ, ProgramData=str(self.programdata), **(extra_env or {}))
        return subprocess.run([_pwsh(), "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script),
                               str(self.state), str(self.started)],
                              capture_output=True, text=True, env=env, timeout=120)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


_OWNER_WATCHER = [{"id": 17924, "exe": _AHK_EXE, "cl": f'"{_AHK_EXE}" {_AHK_ARGS}'}]


class GuardFragments1627(unittest.TestCase):
    def setUp(self):
        self.stop = _fragment("ahk_guard_stop_ps")
        self.restore = _fragment("ahk_guard_restore_ps", "verified")
        self.best = _fragment("ahk_guard_restore_ps", "best-effort")

    def test_a_watcher_camera_box_stopped_is_started_again_exactly_as_it_ran(self):
        box = _Box(_OWNER_WATCHER)
        self.addCleanup(box.close)
        r = box.run(self.stop)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(box.running(), [], "the guard stop must stop the running watcher")
        rec = json.loads(box.marker().read_text(encoding="utf-8-sig"))
        rec = rec if isinstance(rec, list) else [rec]
        self.assertEqual([(w["exe"], w["args"]) for w in rec], [(_AHK_EXE, _AHK_ARGS)],
                         "the stop records exactly what ran, before it stops it")
        r = box.run(self.restore)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(box.started.read_text().splitlines(), [f"START {_AHK_EXE} | {_AHK_ARGS}"],
                         "the restore starts the recorded command line, once")
        self.assertEqual(len(box.running()), 1, "the watcher runs again")
        self.assertFalse(box.marker().exists(), "a verified restore removes the record")
        self.assertIn("#1627: AutoHotkey64 watcher started again", r.stdout)

    def test_a_watcher_that_was_off_is_never_started(self):
        box = _Box([])
        self.addCleanup(box.close)
        r = box.run(self.stop + "\n" + self.restore)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(box.marker().exists(), "nothing ran, nothing is recorded")
        self.assertEqual(box.started.read_text(), "", "issue 1372: an OFF watcher is never started")
        self.assertEqual(box.running(), [])

    def test_a_deploy_stop_is_restored_by_the_next_launch(self):
        box = _Box(_OWNER_WATCHER)
        self.addCleanup(box.close)
        self.assertEqual(box.run(self.stop).returncode, 0)  # the deploy program's (1)
        # the STEP-2 relaunch runs its own guard stop (nothing running now) and then the restore
        r = box.run(self.stop + "\n" + self.restore)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(box.started.read_text().splitlines()), 1, box.started.read_text())
        self.assertEqual(len(box.running()), 1)
        self.assertFalse(box.marker().exists())

    def test_a_watcher_already_back_is_not_started_twice(self):
        box = _Box(_OWNER_WATCHER)
        self.addCleanup(box.close)
        self.assertEqual(box.run(self.stop).returncode, 0)
        box.set_running(_OWNER_WATCHER)  # the owner started it by hand meanwhile
        r = box.run(self.restore)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(box.started.read_text(), "", "a running watcher is never started a second time")
        self.assertFalse(box.marker().exists())

    def test_a_restore_that_does_not_come_back_fails_loud_and_keeps_the_record(self):
        box = _Box(_OWNER_WATCHER)
        self.addCleanup(box.close)
        self.assertEqual(box.run(self.stop).returncode, 0)
        r = box.run(self.restore, {"STUB_START_FAILS": "1"})
        self.assertEqual(r.returncode, 9, r.stdout + r.stderr)
        self.assertIn("#1627 FAIL", r.stderr)
        self.assertTrue(box.marker().exists(), "the record stays for the next relaunch")

    def test_the_best_effort_restore_never_fails_the_program(self):
        box = _Box(_OWNER_WATCHER)
        self.addCleanup(box.close)
        self.assertEqual(box.run(self.stop).returncode, 0)
        r = box.run(self.best, {"STUB_START_FAILS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(box.marker().exists())

    def test_a_watcher_whose_command_line_is_unreadable_is_not_stopped(self):
        box = _Box([{"id": 17924, "exe": None, "cl": None}])
        self.addCleanup(box.close)
        r = box.run(self.stop)
        self.assertNotEqual(r.returncode, 0, "a watcher camera-box could not start again is never stopped")
        self.assertIn("#1627 FAIL", r.stdout + r.stderr)
        self.assertEqual(len(box.running()), 1)


def _cli(*args):
    r = subprocess.run(["bash", str(_LAUNCH), *args], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


class LaunchWiring1627(unittest.TestCase):
    def test_the_resolume_relaunch_restores_after_the_launch_and_before_the_session_gate(self):
        p = _cli("--box", "resolume", "--force")
        # the shared restore fragment also sits before the early exits (best-effort copies), so the
        # one verified restore point is the LAST occurrence -- and only it carries the exit 9 fail line
        restore = p.rfind("#1627: AutoHotkey64 watcher started again")
        self.assertGreater(restore, 0, "the resolume relaunch must restore the watcher it stopped:\n" + p)
        last_launch = p.rfind("Start-Process -FilePath $lnk")
        gate = p.find("expected exactly 1 LIVE obs64 process")
        self.assertTrue(last_launch < restore < gate,
                        f"launch@{last_launch} < restore@{restore} < session gate@{gate} expected:\n{p}")
        self.assertIn("exit 9", p[restore:gate], "the verified restore fails loud:\n" + p)
        self.assertEqual(p.count("exit 9"), 1, "only the one verified restore point may exit 9:\n" + p)
        # the verified restore is the one with the fail-loud exit; the early exits carry best-effort ones
        for code in ("exit 5", "exit 6"):
            at = p.find(code)
            self.assertGreater(at, 0, code)
            self.assertIn("#1627: best-effort", p[max(0, at - 2500):at],
                          f"the early failure {code} must try to start the stopped watcher first:\n{p}")

    def test_the_resolume_deploy_records_and_names_the_relaunch_as_the_restore(self):
        script = ('set -euo pipefail\n. "$1"\n'
                  'build_windows_deploy_program resolume-snv full "C:\\stage-genlock-RUN" '
                  '"C:\\Program Files\\obs-studio" guard "C:\\obs-backup" 3 SHA789 DSHA789\n')
        r = subprocess.run(["bash", "-c", script, "harness", str(_DEPLOY)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        p = r.stdout
        self.assertIn("ahk-stopped-by-camera-box.json", p, "the deploy's guard stop records the watcher")
        self.assertIn("started again by the STEP-2 relaunch (issue 1627)", p,
                      "step (8) names the relaunch as the restore:\n" + p)


if __name__ == "__main__":
    unittest.main()
