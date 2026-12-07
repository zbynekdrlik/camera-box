"""issue 1579 (7.12.2026, intercom#69): intercom hub >= v1.9.50 answers every PUT /api/config with 403 unless
/etc/intercom-hub/site.toml names the controllers that may write it (dcontroller's server = the venue
companion PC, the box fact STRIH_COMPANION_HOST). The file is kept out of the public intercom repo, so
setup-strih step 13 writes it and verify-strih item 16 grades it.
"""
import grp
import os
import pwd
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
HUB_UNIT = SCRIPTS / "lib" / "strih-intercom-hub-unit.sh"
WRITE = SCRIPTS / "lib" / "obs-box-write.sh"


def _bash(body, *args):
    script = 'set -euo pipefail\n. "%s"\n. "%s"\nok() { echo "OK $*"; }\nbad() { echo "BAD $*"; }\n%s' % (
        WRITE, HUB_UNIT, body)
    return subprocess.run(["bash", "-c", script, "harness", *args], capture_output=True, text=True)


def test_the_site_file_names_the_controller():
    r = _bash('strih_intercom_hub_site_text "$1"', "10.77.9.205")
    assert r.returncode == 0, r.stderr
    assert r.stdout == '[control]\ncontrollers = ["10.77.9.205"]\n'


def test_a_controller_that_is_not_an_ipv4_address_renders_nothing():
    for bad in ("", "companion.lan", "10.77.9", "10.77.9.205; rm", '1.2.3.4"]'):
        r = _bash('strih_intercom_hub_site_text "$1"', bad)
        assert r.returncode != 0 and r.stdout == "", bad


def test_install_writes_0644_and_a_rerun_is_unchanged(tmp_path):
    dst = tmp_path / "site.toml"
    # the writer compares the owner by NAME (stat %U:%G), so the fixture passes names
    owner = "%s:%s" % (pwd.getpwuid(os.getuid()).pw_name, grp.getgrgid(os.getgid()).gr_name)
    body = 'strih_intercom_hub_site_install "$1" "$2" "$3"'
    r = _bash(body, "10.77.8.205", str(dst), owner)
    assert r.returncode == 0, r.stderr
    assert dst.read_text() == '[control]\ncontrollers = ["10.77.8.205"]\n'
    assert oct(dst.stat().st_mode & 0o777) == "0o644"
    r2 = _bash(body, "10.77.8.205", str(dst), owner)
    assert r2.returncode == 0 and "unchanged" in (r2.stdout + r2.stderr)


def test_the_grade_passes_the_rendered_file_and_fails_anything_else(tmp_path):
    dst = tmp_path / "site.toml"
    grade = 'strih_intercom_hub_site_grade "$1" "$2"'
    r = _bash(grade, "10.77.9.205", str(dst))
    assert r.stdout.startswith("BAD") and "site.toml" in r.stdout
    dst.write_text('[control]\ncontrollers = ["10.77.9.99"]\n')
    assert _bash(grade, "10.77.9.205", str(dst)).stdout.startswith("BAD")
    dst.write_text('[control]\ncontrollers = ["10.77.9.205"]\n')
    assert _bash(grade, "10.77.9.205", str(dst)).stdout.startswith("OK")


def test_setup_step_13_installs_it_and_verify_item_16_grades_it():
    setup = (SCRIPTS / "setup-strih.sh").read_text()
    step13 = setup.split('step 13 "', 1)[1].split('step 14 "', 1)[0]
    assert "strih_intercom_hub_site_install" in step13
    assert step13.find("strih_intercom_hub_config_install") < step13.find("strih_intercom_hub_site_install")
    verify = (SCRIPTS / "verify-strih.sh").read_text()
    item16 = verify.split("# 16) intercom hub unit", 1)[1].split("# 17)", 1)[0]
    assert "strih_intercom_hub_site_grade" in item16
