"""issue 1749: icons that vanish while the panel embeds them. Usage: tray_vanish.py ROUNDS. rc 0 = the panel lived."""
import sys
import time

from Xlib import X, display
from Xlib.protocol import event


def owner(d):
    return d.get_selection_owner(d.intern_atom("_NET_SYSTEM_TRAY_S0"))


def dock(d, tray):
    w = d.screen().root.create_window(0, 0, 24, 24, 0, X.CopyFromParent)
    w.set_wm_name("vanish")
    tray.send_event(event.ClientMessage(window=tray, client_type=d.intern_atom("_NET_SYSTEM_TRAY_OPCODE"),
                                        data=(32, [X.CurrentTime, 0, w.id, 0, 0])), event_mask=X.NoEventMask)
    d.sync()
    return w


d = display.Display()
d.set_error_handler(lambda *a: None)
end = time.time() + 10
while not getattr(owner(d), "id", 0):
    if time.time() > end:
        sys.exit("no tray")
    time.sleep(0.1)
first = owner(d).id
stay = [dock(d, owner(d)) for _ in range(3)]  # held: an icon that stays
time.sleep(1)
for n in range(int(sys.argv[1])):
    t = owner(d)
    if getattr(t, "id", 0) != first:
        print("the panel died in round", n)
        sys.exit(1)
    w = dock(d, t)
    time.sleep((n % 20) * 0.0005)
    w.destroy()
    d.sync()
    time.sleep(0.03)
time.sleep(0.5)
alive = getattr(owner(d), "id", 0) == first
print("the panel lives" if alive else "the panel died")
sys.exit(0 if alive else 1)
