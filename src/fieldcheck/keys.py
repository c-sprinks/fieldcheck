"""The CardputerZero's keypad, and a USB keyboard if one is plugged in, read straight from evdev."""

import fcntl
import glob
import os
import select
import struct
import time

EV_FORMAT = "llHHi"
EV_SIZE = struct.calcsize(EV_FORMAT)
EV_KEY, EV_REL = 1, 2
EVIOCGBIT_0 = 0x80004520
KEYPAD = "/dev/input/by-path/platform-3f804000.i2c-event"

K_ESC, K_BKSP, K_ENTER, K_Q, K_UP, K_DOWN = 1, 14, 28, 16, 103, 108
K_SPACE = 57
K_S, K_N, K_V, K_R = 31, 49, 47, 19
K_NUM = {2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6, 8: 7, 9: 8, 10: 9}
K_0 = 11
# The keypad's arrows report the codes of f, x, z and c. The standard arrow codes are for a USB keyboard.
Z_UP, Z_DOWN, Z_LEFT, Z_RIGHT = 33, 45, 44, 46
UP_KEYS, DOWN_KEYS = {K_UP, Z_UP}, {K_DOWN, Z_DOWN}
BACK_KEYS = {K_ESC, K_BKSP, Z_LEFT}
CLOSE_KEYS = BACK_KEYS | {K_Q}  # on a screen where nothing is typed
GO_KEYS = {K_ENTER, Z_RIGHT}

# The keypad's Sym layer, from /usr/share/keymaps/tca8418_keypad_m5stack_keymap.map on the device.
# Its codes do not have their standard meanings: "-" is 71, and 74 (standard "keypad minus") is "[".
SYM_KEYS = {
    26: "!",
    27: "@",
    39: "#",
    40: "$",
    41: "%",
    43: "^",
    51: "&",
    52: "*",
    53: "(",
    94: ")",
    55: "~",
    69: "`",
    70: "_",
    71: "-",
    72: "+",
    73: "=",
    74: "[",
    75: "]",
    76: "{",
    77: "}",
    79: ";",
    80: ":",
    81: "'",
    82: '"',
    83: "<",
    85: ">",
    86: "\\",
    89: "|",
    90: ",",
    91: ".",
    92: "/",
    93: "?",
}
# Key code -> character. f, z, x and c are also the arrows, so a screen that takes typing must check here first.
TYPE_KEYS = {
    **{i + 2: c for i, c in enumerate("1234567890")},
    **{i + 16: c for i, c in enumerate("qwertyuiop")},
    **{i + 30: c for i, c in enumerate("asdfghjkl")},
    **{i + 44: c for i, c in enumerate("zxcvbnm")},
    K_SPACE: " ",
    **SYM_KEYS,
}

EXIT_HOLD_S = 2.0  # holding Esc this long leaves the app
HOLD_SHOWS_S = 0.6  # Esc down this long shows the countdown, so a tap doesn't
TAP_S = 1.0  # Esc let go within this time is a tap
HOLD_S, STEP_S = 0.4, 0.08  # an arrow held for HOLD_S scrolls on, one line every STEP_S

# Key code -> when it was pressed. The keypad reports press and release but never repeats, so a hold is
# measured from press to release and not by counting repeats.
KEY_DOWN = {}
REPEAT = {"on": False, "at": 0.0}


def _supports(fd, event_type):
    buf = bytearray(4)
    try:
        fcntl.ioctl(fd, EVIOCGBIT_0 | (len(buf) << 16), buf)
    except OSError:
        return False
    return bool(int.from_bytes(buf, "little") & (1 << event_type))


def open_keys():
    """Open every input device that has keys but doesn't move a pointer. Returns file descriptors."""
    fds, seen = [], set()
    for path in [KEYPAD] + sorted(glob.glob("/dev/input/event*")):
        device = os.path.realpath(path)
        if device in seen:
            continue
        seen.add(device)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        if _supports(fd, EV_KEY) and not _supports(fd, EV_REL):
            fds.append(fd)
        else:
            os.close(fd)
    return fds


def esc_held():
    """Seconds Esc has been down, 0 when it isn't."""
    pressed_at = KEY_DOWN.get(K_ESC)
    return time.monotonic() - pressed_at if pressed_at else 0.0


def read_keys(fds, timeout=0.2):
    """Wait up to timeout for keys. Returns the codes pressed; an unplugged keyboard is taken out of fds."""
    pressed = []
    try:
        ready, _, _ = select.select(fds, [], [], timeout)
    except (OSError, ValueError):
        return pressed
    for fd in ready:
        try:
            data = os.read(fd, EV_SIZE * 64)
        except BlockingIOError:
            continue
        except OSError:  # unplugged: it would read as ready forever
            os.close(fd)
            fds.remove(fd)
            KEY_DOWN.clear()
            continue
        for offset in range(0, len(data) - EV_SIZE + 1, EV_SIZE):
            _, _, event_type, code, value = struct.unpack(EV_FORMAT, data[offset : offset + EV_SIZE])
            if event_type != EV_KEY:
                continue
            if value == 1:
                KEY_DOWN[code] = time.monotonic()
            elif value == 0:
                KEY_DOWN.pop(code, None)
            if value in (1, 2):  # 2 = a repeat, which only a USB keyboard sends
                pressed.append(code)
    return pressed


class Tap:
    """Tells an Esc tap (back to the front page) from a hold (leave the app).

    Call it with each batch of keys; it returns True once Esc is let go again. An Esc that was already
    down when the menu came up doesn't count.
    """

    pressed_at = None

    def __call__(self, pressed):
        if K_ESC in pressed:
            self.pressed_at = time.monotonic()
        if self.pressed_at is None or K_ESC in KEY_DOWN:
            return False
        pressed_at, self.pressed_at = self.pressed_at, None
        return time.monotonic() - pressed_at < TAP_S


def scroll_keys(fds, timeout=0.2):
    """read_keys for a list: holding up or down keeps scrolling. Not for typing, where f and x are letters."""
    REPEAT["on"] = False
    held = max(((at, key) for key, at in KEY_DOWN.items() if key in UP_KEYS | DOWN_KEYS), default=None)
    if held:
        due = max(held[0] + HOLD_S, REPEAT["at"] + STEP_S)
        timeout = min(timeout, max(0.0, due - time.monotonic()))
    pressed = read_keys(fds, timeout)
    if pressed:
        REPEAT["at"] = time.monotonic()  # a USB keyboard repeats by itself: don't add to it
    elif held and held[1] in KEY_DOWN and time.monotonic() >= due:
        REPEAT.update(on=True, at=time.monotonic())
        return [held[1]]
    return pressed


def step(sel, by, n):
    """Next row in a list of n. A press wraps round the end, holding the key stops there."""
    return min(max(sel + by, 0), n - 1) if REPEAT["on"] else (sel + by) % n
