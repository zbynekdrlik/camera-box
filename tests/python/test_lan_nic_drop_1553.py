"""issue 1553 -- the page when the LAN card of an OBS box drops out for a moment.

17.12.2026 18:25:51: stream-snv's USB card left the bus and was back in the same second, ~10 s without
picture. The 5-minute reach check never saw it. The box now serves `lan_nic` ("<boot> <card> <index>
<link losses>") and dev1 compares it with the last pass.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import bundle_state_host as host  # noqa: E402

BOOT = "0f1e2d3c-0000-4000-8000-000000000000\n"
ROUTE = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
         "rig0.70\t0007A80A\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
         "rig0\t00000000\t01084D0A\t0003\t0\t0\t100\t00000000\n")


def _box(tmp_path, route=ROUTE, index="3\n", downs="1\n"):
    (tmp_path / "proc/net").mkdir(parents=True)
    (tmp_path / "proc/net/route").write_text(route)
    (tmp_path / "proc/sys/kernel/random").mkdir(parents=True)
    (tmp_path / "proc/sys/kernel/random/boot_id").write_text(BOOT)
    nic = tmp_path / "sys/class/net/rig0"
    nic.mkdir(parents=True)
    (nic / "ifindex").write_text(index)
    if downs is not None:
        (nic / "carrier_down_count").write_text(downs)
    return str(tmp_path)


# --- what the box serves -------------------------------------------------------------------------

def test_the_card_of_the_default_route_is_named_with_its_index_and_link_losses(tmp_path):
    assert host.lan_nic_state(_box(tmp_path)) == "0f1e2d3c rig0 3 1"


@pytest.mark.parametrize("kw", [{"route": ROUTE.splitlines()[0] + "\n"}, {"downs": None}, {"index": "x\n"}])
def test_an_unreadable_card_is_omitted_never_guessed(tmp_path, kw):
    assert host.lan_nic_state(_box(tmp_path, **kw)) == ""


def test_the_state_page_of_a_linux_box_carries_it(monkeypatch):
    monkeypatch.setattr(host, "strih_obs_service_state", lambda: "active")
    monkeypatch.setattr(host, "dsync_version_output", lambda: "dsync 1")
    monkeypatch.setattr(host, "lan_nic_state", lambda: "b rig0 3 1")
    assert host.linux_box_facets()["lan_nic"] == "b rig0 3 1"


# --- the decision --------------------------------------------------------------------------------

@pytest.mark.parametrize("prev, cur, want", [
    ("", "b rig0 3 1", "none"),                    # the first pass knows no earlier state
    ("b rig0 3 1", "b rig0 3 1", "none"),
    ("b rig0 3 1", "b rig0 7 1", "card"),          # a new index in the same boot: it left the bus
    ("b rig0 3 1", "b eth1 7 0", "card"),
    ("b rig0 3 1", "b rig0 3 2", "link"),          # the cable or the switch port
    ("b rig0 3 1", "c rig0 5 0", "none"),          # a restart of the box is no drop
    ("b rig0 3 1", "", "none"),                    # not read this pass
    ("b rig0 3 1", "b rig0 x y", "none"),
])
def test_the_decision(prev, cur, want):
    r = subprocess.run(["bash", "-c", '. "$1"; net_reach_nic_event "$2" "$3"', "t",
                        str(_SCRIPTS / "lib/network-reach-health.sh"), prev, cur],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == want


# --- the watchdog --------------------------------------------------------------------------------

class Dev1:
    def __init__(self, tmp_path):
        self.t = tmp_path
        (tmp_path / "bin").mkdir()
        for name, body in {"ping": "exit 0", "timeout": "exit 0",
                           "python3": 'case "$2" in notify) printf "%s\\n" "$*" >> "$NOTIFIED";; '
                                      f'*) exec {sys.executable} "$@";; esac'}.items():
            p = tmp_path / "bin" / name
            p.write_text(f"#!/usr/bin/env bash\n{body}\n")
            p.chmod(0o755)

    def run(self, nic, *args, boxes="stream-snv|192.0.2.4", **extra):
        body = self.t / "body.json"
        body.write_text(json.dumps({"obs_version": "1", **({"lan_nic": nic} if nic else {})}))
        env = {**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}", "NOTIFIED": str(self.t / "sent"),
               "NETWORK_REACH_BOXES": boxes, "NETWORK_REACH_REPORT_ONLY_BOXES": "",
               "NETWORK_REACH_REFERENCE_HOSTS": "192.0.2.9",
               "NETWORK_REACH_ALERT_STATE_DIR": str(self.t), "AIRULESET_NOTIFY": "notify.py", **extra}
        fetch = self.t / "fetch.sh"
        fetch.write_text(f"#!/bin/sh\ncat {body}\n")
        fetch.chmod(0o755)
        env["NETWORK_REACH_FETCH_CMD"] = str(fetch)
        r = subprocess.run(["bash", str(_SCRIPTS / "network-reach-alert-watchdog.sh"), *args],
                           capture_output=True, text=True, timeout=60, env=env)
        assert r.returncode == 0, r.stderr
        return r.stderr

    def sent(self):
        p = self.t / "sent"
        return p.read_text().splitlines() if p.exists() else []


def test_a_card_that_left_the_bus_is_paged_once(tmp_path):
    d = Dev1(tmp_path)
    d.run("b rig0 3 1")
    assert d.sent() == []
    d.run("b rig0 7 0")
    assert len(d.sent()) == 1 and "stream-snv" in d.sent()[0] and "rig0" in d.sent()[0]
    d.run("b rig0 7 0")
    assert len(d.sent()) == 1


def test_a_pass_that_could_not_read_the_card_keeps_the_last_known_state(tmp_path):
    d = Dev1(tmp_path)
    d.run("b rig0 3 1")
    d.run("")
    d.run("b rig0 3 2")
    assert len(d.sent()) == 1


def test_a_report_only_box_and_a_dry_run_never_page(tmp_path):
    d = Dev1(tmp_path)
    for nic in ("b rig0 3 1", "b rig0 7 0"):
        d.run(nic, NETWORK_REACH_REPORT_ONLY_BOXES="stream-snv")
        d.run(nic, "--dry-run")
    assert d.sent() == []
