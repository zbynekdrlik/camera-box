"""Issue 1593 (release CI 49160234625): the issue-1551 YouTube pre-roll returned after 1.12 s of a 2 s
hold. `_youtube_leg_preroll` took its deadline from whole seconds (`date +%s`): started at X.95 with
one `sleep 1` that overran by 0.1 s, the next read was already X+2 and the loop ended after 1.1 s.
The pre-roll must hold AT LEAST its seconds whatever the start's fraction and the sleep's overrun.

The clock is simulated: a fake `date` prints the simulated time (whole seconds for `+%s`, milliseconds
for `+%s%3N`), a fake `sleep` advances it by its argument plus a fixed overrun, so the boundary case
is exact and the test takes no real time. The channel-guard watch is a real live process."""
import decimal
import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "youtube-leg.sh"

FAKE_DATE = r'''#!/usr/bin/env python3
import sys, decimal
t = decimal.Decimal(open(sys.argv[0] + ".clock").read().strip())
fmt = sys.argv[1] if len(sys.argv) > 1 else ""
if fmt == "+%s":
    print(int(t))
elif fmt == "+%s%3N":
    print(int(t * 1000))
else:
    sys.exit("fake date: unexpected format %r" % fmt)
'''

FAKE_SLEEP = r'''#!/usr/bin/env python3
import sys, os, decimal
clock = os.path.join(os.path.dirname(sys.argv[0]), "date.clock")
t = decimal.Decimal(open(clock).read().strip())
t += decimal.Decimal(sys.argv[1]) + decimal.Decimal(os.environ.get("FAKE_SLEEP_OVERRUN", "0"))
open(clock, "w").write(str(t))
'''


def _preroll(tmp_path, start, secs, overrun):
    fake = tmp_path / "bin"
    fake.mkdir()
    for name, body in (("date", FAKE_DATE), ("sleep", FAKE_SLEEP)):
        p = fake / name
        p.write_text(body)
        p.chmod(0o755)
    (fake / "date.clock").write_text(start)
    d = tmp_path / "youtube-leg"
    d.mkdir()
    watch = subprocess.Popen(["/bin/sleep", "60"])
    try:
        (d / "watch.pid").write_text(str(watch.pid))
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", FAKE_SLEEP_OVERRUN=overrun)
        script = 'set -euo pipefail\n. "$1"\n_youtube_leg_preroll "$2" "$3"\necho rc=$?'
        r = subprocess.run(["bash", "-c", script, "h", str(LIB), str(d), str(secs)],
                           capture_output=True, text=True, env=env, timeout=60)
    finally:
        watch.kill()
        watch.wait()
    assert r.returncode == 0 and r.stdout.endswith("rc=0\n"), r.stdout + r.stderr
    return decimal.Decimal((fake / "date.clock").read_text().strip()) - decimal.Decimal(start)


@pytest.mark.parametrize("start", ["100.95", "100.0", "100.5", "100.999"])
@pytest.mark.parametrize("overrun", ["0.1", "0", "0.4"])
def test_the_preroll_holds_at_least_its_seconds_from_any_start_fraction_1593(tmp_path, start, overrun):
    held = _preroll(tmp_path, start, 2, overrun)
    assert held >= 2, f"start {start}, sleep overrun {overrun}: held {held} s of 2"


def test_the_preroll_does_not_overshoot_by_a_whole_second_1593(tmp_path):
    held = _preroll(tmp_path, "100.0", 3, "0")
    assert 3 <= held < 3.5, held
