"""Issue 1465: the headphones of a stream computer are the notebook's own jack, never a USB audio interface
(scripts/stream_operator_audio.py resolve_headphone over a fake /proc/asound), and no unit of this repo closes an
ordering cycle at login. Pytest only, no sound device."""
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from stream_operator_fakes_1465 import REPO, add_usb_card, asound  # noqa: E402


def _mod():
    spec = importlib.util.spec_from_file_location("stream_operator_audio_jack_rule_1465", REPO / "scripts" / "stream_operator_audio.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _pick(m, root):
    """((card id, device) or None, why, note) of the headphones."""
    pcm, why, note = m.resolve_headphone(m.list_playback_pcms(str(root)))
    return pcm and (pcm["card_id"], pcm["device"]), why, note


def test_the_playback_pcms_are_read_from_proc_asound(tmp_path):
    m = _mod()
    root, _proc = asound(tmp_path)
    assert [(p["card"], p["card_id"], p["device"], p["name"]) for p in m.list_playback_pcms(str(root))] == [
        (0, "Generic", 3, "HDMI 0"), (0, "Generic", 7, "HDMI 1"), (1, "Generic_1", 0, "ALC257 Analog")]


def test_no_or_two_matching_pcms_resolve_nothing_and_say_why(tmp_path):
    m = _mod()
    root, _proc = asound(tmp_path, analog=False)
    got, why, _note = _pick(m, root)
    assert got is None and "no playback PCM" in why and "HDMI 0" in why, why
    root2, _p = asound(tmp_path / "b", second_analog=True)
    got, why, _note = _pick(m, root2)
    assert got is None and "2 playback PCMs" in why, why
    assert m.resolve_headphone([])[0] is None


def test_a_realtek_alt_analog_pcm_is_never_the_jack(tmp_path):
    root, _proc = asound(tmp_path, alt_analog=True)
    assert _pick(_mod(), root) == (("Generic_1", 0), None, None)


def test_the_pcm_walk_marks_a_usb_card(tmp_path):
    m = _mod()
    root, _proc = asound(tmp_path)
    add_usb_card(root, 2, "Gen")
    usb = {(p["card_id"], p["device"]): p["usb"] for p in m.list_playback_pcms(str(root))}
    assert usb == {("Generic", 3): False, ("Generic", 7): False, ("Generic_1", 0): False, ("Gen", 0): True}


def test_a_usb_interface_is_never_the_headphones(tmp_path):
    # ROZHODNUTE 6383739315 (owner 24.10.2026): the notebook jack on every stream box, never a USB interface;
    # the plugged-in Focusrite is named once and left unused
    m = _mod()
    root, _proc = asound(tmp_path)
    add_usb_card(root, 2, "Gen")
    got, why, note = _pick(m, root)
    assert why is None and got == ("Generic_1", 0), (why, note)
    assert "Gen:0 USB Audio" in note and "never" in note, note


def test_no_usb_interface_keeps_the_jack(tmp_path):
    # stream-pp: no USB card, `ALC257 Analog` on Generic_1, exactly as before
    m = _mod()
    root, _proc = asound(tmp_path)
    got, why, note = _pick(m, root)
    assert why is None and note is None and got == ("Generic_1", 0)


def test_two_usb_playback_pcms_are_named_and_the_jack_plays(tmp_path):
    m = _mod()
    root, _proc = asound(tmp_path)
    add_usb_card(root, 2, "Gen")
    add_usb_card(root, 3, "Device", name="USB PnP Sound Device")
    got, why, note = _pick(m, root)
    assert why is None and got == ("Generic_1", 0)
    assert "Gen:0 USB Audio" in note and "Device:0" in note and "never" in note, note


def test_one_usb_card_with_two_playback_pcms_is_left_alone_too(tmp_path):
    m = _mod()
    root, _proc = asound(tmp_path)
    add_usb_card(root, 2, "Gen", devices=(0, 1))
    got, _why, note = _pick(m, root)
    assert got == ("Generic_1", 0) and note, note


# --- no login ordering cycle -------------------------------------------------------------------------------

def _unit_name(path):
    return path.name[:-3] if path.name.endswith(".in") else path.name


def _sections(text):
    out, sec = {}, None
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(("#", ";")):
            continue
        if ln.startswith("[") and ln.endswith("]"):
            sec = ln[1:-1]
            continue
        k, _, v = ln.partition("=")
        out.setdefault((sec, k.strip()), []).extend(v.split())
    return out


def ordering_graph(units):
    """{unit: set(units it starts AFTER)} for UNITS = {name: unit text}, with the ordering a target adds by
    itself: a target is After= every unit it Wants (an [Install] WantedBy= link), unless that unit has
    DefaultDependencies=no or is already After= the target (systemd's own loop guard,
    unit_add_default_target_dependency: "Don't create loops")."""
    after = {}
    for name, text in units.items():
        s = _sections(text)
        after.setdefault(name, set()).update(s.get(("Unit", "After"), []))
        for other in s.get(("Unit", "Before"), []):
            after.setdefault(other, set()).add(name)
    for name, text in units.items():
        s = _sections(text)
        if s.get(("Unit", "DefaultDependencies"), ["yes"])[-1] == "no":
            continue
        for target in s.get(("Install", "WantedBy"), []):
            if target.endswith(".target") and target not in after.get(name, set()):
                after.setdefault(target, set()).add(name)
    return after


def find_cycle(after):
    state, stack = {}, []

    def visit(u):
        state[u] = 1
        stack.append(u)
        for v in sorted(after.get(u, ())):
            if state.get(v) == 1:
                return stack[stack.index(v):] + [v]
            if not state.get(v):
                c = visit(v)
                if c:
                    return c
        stack.pop()
        state[u] = 2
        return None

    for u in sorted(after):
        if not state.get(u):
            c = visit(u)
            if c:
                return c
    return None


def _repo_units():
    d = REPO / "systemd"
    return {_unit_name(p): p.read_text() for p in sorted(d.iterdir())
            if re.search(r"\.(service|timer|path|socket|target)(\.in)?$", p.name)}


def test_the_checker_sees_the_live_login_cycle():
    # the journal line of 23.10.2026: strih-stream-monitor after strih-obs after graphical-session.target
    # after strih-stream-monitor -- proves the model finds exactly that shape
    units = {"strih-obs.service": "[Unit]\nAfter=graphical-session.target\n[Install]\n"
                                  "WantedBy=graphical-session.target\n",
             "strih-stream-monitor.service": "[Unit]\nAfter=strih-obs.service\n[Install]\n"
                                             "WantedBy=graphical-session.target\n"}
    cycle = find_cycle(ordering_graph(units))
    assert cycle and set(cycle) == {"strih-stream-monitor.service", "strih-obs.service",
                                    "graphical-session.target"}, cycle
    assert find_cycle(ordering_graph({"strih-obs.service": units["strih-obs.service"]})) is None


def test_no_unit_in_the_checkout_has_an_ordering_cycle():
    cycle = find_cycle(ordering_graph(_repo_units()))
    assert cycle is None, " after ".join(cycle or [])


def test_the_keeper_still_follows_obs_and_stays_enableable():
    s = _sections(_repo_units()["strih-browser-keeper.service"])
    assert "strih-obs.service" in s[("Unit", "After")]
    assert s[("Install", "WantedBy")] == ["graphical-session.target"]
