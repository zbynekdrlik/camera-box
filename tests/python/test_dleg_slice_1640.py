"""issue 1640 (dstack issue 629, owner 18.12.2026) -- only approved programs use the Dante VLAN.

dstack's leg filter lets a program send on the Dante leg only from `dleg.slice`. On the Linux OBS boxes
that is intercom-hub and dsync (system manager), OBS and dtray (the desktop user's). The slice of a
running service changes only at its restart, so the grade reads the live control group."""
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "obs-box-dleg-slice.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"


def _bash(code, *args):
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + code, "t", *args],
                          capture_output=True, text=True, timeout=60)


def _service_lines(text):
    out, section = [], ""
    for line in text.splitlines():
        if line.startswith("["):
            section = line
        elif section == "[Service]":
            out.append(line)
    return out


@pytest.mark.parametrize("unit", ["strih-obs.service", "dtray.service"])
def test_the_user_units_name_the_slice(unit):
    assert "Slice=dleg.slice" in _service_lines((REPO / "systemd" / unit).read_text())


@pytest.mark.parametrize("role", ["server", 'client "--ntp-server strih.lan"'])
def test_the_dsync_unit_names_the_slice(role):
    r = _bash(f'. "{PROVISION}"; strih_dantesync_unit_text {role}')
    assert r.returncode == 0, r.stderr
    assert "Slice=dleg.slice" in _service_lines(r.stdout)


def test_the_hub_gets_a_drop_in_because_its_unit_comes_from_the_intercom_release(tmp_path):
    r = _bash(f'. "{LIB}"; obs_box_dleg_hub_dropin_install "$1"', str(tmp_path / "hub.d"))
    assert r.returncode == 0, r.stderr
    f = tmp_path / "hub.d" / "40-dleg-slice.conf"
    assert _service_lines(f.read_text()) == ["Slice=dleg.slice"]
    assert f.stat().st_mode & 0o777 == 0o644


def test_a_hub_drop_in_that_cannot_be_written_fails(tmp_path):
    (tmp_path / "file").write_text("")
    assert _bash(f'. "{LIB}"; obs_box_dleg_hub_dropin_install "$1"', str(tmp_path / "file" / "x")).returncode != 0


def _show(load="loaded", active="active", slice_="dleg.slice", group="/dleg.slice/x.service"):
    return f"LoadState={load}\nActiveState={active}\nSlice={slice_}\nControlGroup={group}\n"


USER = "/user.slice/user-1000.slice/user@1000.service"


@pytest.mark.parametrize("show,want", [
    (_show(), "OK"),
    (_show(group=USER + "/dleg.slice/strih-obs.service"), "OK"),
    (_show(group="/system.slice/dsync.service"), "NOTE"),        # configured, not restarted yet
    (_show(active="inactive", group=""), "OK"),
    (_show(slice_="app.slice", group=USER + "/app.slice/strih-obs.service"), "FAIL"),
    (_show(group="/system.slice/not-dleg.slice/x.service"), "NOTE"),
    (_show(load="not-found", active="inactive", slice_="", group=""), "ABSENT"),
    ("", "FAIL"),                                                # unreadable is never a pass
])
def test_the_grade_reads_the_live_control_group(show, want):
    r = _bash(f'. "{LIB}"; obs_box_dleg_verdict x "$1"', show)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split("|")[0] == want


def test_the_report_grades_all_four_and_a_box_without_the_hub(tmp_path):
    fake = tmp_path / "systemctl"
    fake.write_text(
        '#!/bin/bash\n'
        'case "$*" in\n'
        f' *intercom-hub*) printf "{_show(load="not-found", slice_="", group="")!r}" ;;\n'.replace("'", "") +
        f' *) printf "{_show()!r}" ;;\n'.replace("'", "") +
        'esac\n')
    fake.chmod(0o755)
    r = _bash(f'''PATH="{tmp_path}:$PATH"
ok() {{ echo "PASS $1"; }}; bad() {{ echo "FAIL $1"; }}; note() {{ echo "NOTE $1"; }}
strih_session_apps_user_systemctl() {{ shift; systemctl --user "$@"; }}
. "{LIB}"; obs_box_dleg_grade_report somebody''')
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert len(lines) == 4
    assert sorted(ln.split()[0] for ln in lines) == ["NOTE", "PASS", "PASS", "PASS"]
    for unit in ("intercom-hub", "dsync", "strih-obs", "dtray"):
        assert sum(unit in ln for ln in lines) == 1


def test_setup_installs_the_hub_drop_in_before_its_reload_and_verify_grades():
    setup = (SCRIPTS / "setup-strih.sh").read_text()
    call = setup.index("obs_box_dleg_hub_dropin_install /etc/systemd/system/intercom-hub.service.d")
    assert setup.index('install -Dm644 "${IH_BUNDLE}/intercom-hub.service"') < call
    assert "systemctl daemon-reload" in setup[call:setup.index("systemctl enable intercom-hub")]
    assert "obs_box_dleg_grade_report" in (SCRIPTS / "verify-strih.sh").read_text()


def test_strih_pp_gets_the_weight_and_no_other_box_does(tmp_path):
    """issue 1710: on strih-pp the hub shares CPU 0 with RustDesk's polling; 49 late passes in ten minutes, 0 with it."""
    d = tmp_path / "dleg.slice.d"
    r = _bash(f'. "{LIB}"; obs_box_dleg_weight_install strih-pp "$1"', str(d))
    assert r.returncode == 0, r.stderr
    f = d / "50-cpu-weight.conf"
    assert "[Slice]\nCPUWeight=1000\n" in f.read_text() and f.stat().st_mode & 0o777 == 0o644
    # a box without a weight of its own keeps no file of ours: strih-snv's priorities are frozen (owner 21.12.2026)
    assert _bash(f'. "{LIB}"; obs_box_dleg_weight_install strih-snv "$1"', str(d)).returncode == 0
    assert not f.exists()
    (tmp_path / "file").write_text("")
    assert _bash(f'. "{LIB}"; obs_box_dleg_weight_install strih-pp "$1"', str(tmp_path / "file" / "x")).returncode != 0


@pytest.mark.parametrize("box,live,want", [
    ("strih-pp", "1000", "PASS"), ("strih-pp", "[not set]", "FAIL"), ("strih-pp", "", "FAIL"), ("strih-snv", "[not set]", None)])
def test_the_report_reads_the_live_weight(tmp_path, box, live, want):
    fake = tmp_path / "systemctl"
    fake.write_text('#!/bin/bash\ncase "$*" in *CPUWeight*) echo "%s" ;; *) echo LoadState=not-found ;; esac\n' % live)
    fake.chmod(0o755)
    r = _bash(f'''PATH="{tmp_path}:$PATH"
ok() {{ echo "PASS $1"; }}; bad() {{ echo "FAIL $1"; }}; note() {{ echo "NOTE $1"; }}
strih_session_apps_user_systemctl() {{ shift; systemctl --user "$@"; }}
. "{LIB}"; obs_box_dleg_grade_report somebody {box}''')
    assert r.returncode == 0, r.stderr
    rows = [ln.split()[0] for ln in r.stdout.splitlines() if "CPUWeight" in ln]
    assert rows == ([want] if want else [])


def test_setup_and_verify_pass_the_box():
    setup = (SCRIPTS / "setup-strih.sh").read_text()
    at = setup.index('obs_box_dleg_weight_install "$(strih_box_loaded_name)"')
    assert at < setup.index("systemctl enable intercom-hub")
    assert 'obs_box_dleg_grade_report "${STRIH_LX_USER:-newlevel}" "$(strih_box_loaded_name)"' in (SCRIPTS / "verify-strih.sh").read_text()
