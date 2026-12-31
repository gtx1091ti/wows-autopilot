"""One key catalogue for the installer, game settings, battle HUD and queue."""
import json
import time
from pathlib import Path

DEFAULT_VK = 0x2D
# Windows VK -> BigWorld Keys suffix, display name, short keycap. The two
# numeric key spaces are unrelated. Never accept keys the solver itself sends.
KEYS = {
    DEFAULT_VK: ("INSERT", "Insert", "INS"),
    0x24: ("HOME", "Home", "HOME"), 0x23: ("END", "End", "END"),
    0x21: ("PGUP", "Page Up", "PGUP"), 0x22: ("PGDN", "Page Down", "PGDN"),
    0x91: ("SCROLL", "Scroll Lock", "SCRL"),
    **{ord(c): (c, c, c) for c in "BFGIJKLNOVZ056789"},
    **{111+i: ("F%d" % i,)*3 for i in range(1,12) if i != 4},
    **{96+i: ("NUMPAD%d" % i, "Num %d" % i, "N%d" % i) for i in range(10)},
}


def valid_vk(value):
    return value if type(value) is int and value in KEYS else DEFAULT_VK


def name(vk):
    return KEYS[valid_vk(vk)][1]


def cap(vk):
    return KEYS[valid_vk(vk)][2]


class Binding:
    """Read only the existing task heartbeat. A partial rewrite cannot reset a binding."""
    def __init__(self, path=None, vk=DEFAULT_VK, clock=time.monotonic):
        self.path = Path(path) if path else None
        self.clock = clock
        self.vk = valid_vk(vk)
        self.editing = False
        self.down = False
        self.next_check = 0
        self.expiry = 0
        self.refresh()

    def refresh(self, *, force=False):
        if not self.path:
            return
        now = self.clock()
        if not force and now < self.next_check:
            return
        self.next_check = now + .1
        try:
            with self.path.open("rb") as stream:
                state = json.loads(stream.read(65536))
            if not isinstance(state, dict) or state.get("schema") != 3 or not state.get("session"):
                return
        except (ValueError, OSError):
            return
        self.vk = valid_vk(state.get("toggle_vk"))
        if state.get("key_capture") is not True:
            self.editing = False
            self.expiry = 0
        elif not self.expiry:
            self.editing = True
            self.expiry = now + 12

    def pressed(self, user):
        previous = self.vk, self.editing
        self.refresh()
        if self.editing and self.clock() > self.expiry:
            self.editing = False
        down = bool(user.GetAsyncKeyState(self.vk) & 0x8000)
        if down and not self.down and self.path:
            # A press can arrive between two heartbeat polls while rebinding.
            self.refresh(force=True)
        edge = down and not self.down and not self.editing and previous == (self.vk, False)
        self.down = down
        return edge
