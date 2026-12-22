"""Low-level Windows input: SendInput for keyboard and mouse.

Every event we inject carries INJECT_TAG in dwExtraInfo, and Windows also marks
it LLKHF_INJECTED, so the keyboard hook can tell our input from the user's.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
INJECT_TAG = 0xD71F7

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)


def _send(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(f"SendInput blocked ({sent}/{len(inputs)} events). "
                      "Windows refuses input to windows running as administrator "
                      "unless Drift runs as administrator too.")


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, INJECT_TAG)
    return inp


def _mouse_input(flags: int, data: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, INJECT_TAG)
    return inp


# ---------------------------------------------------------------- keys

VK_NAMES = {
    "ctrl": 0xA2, "control": 0xA2, "lctrl": 0xA2, "rctrl": 0xA3,
    "shift": 0xA0, "lshift": 0xA0, "rshift": 0xA1,
    "alt": 0xA4, "lalt": 0xA4, "ralt": 0xA5, "option": 0xA4,
    "win": 0x5B, "windows": 0x5B, "cmd": 0x5B, "command": 0x5B, "super": 0x5B, "meta": 0x5B, "start": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "spacebar": 0x20, "backspace": 0x08, "bksp": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "ins": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21, "page_up": 0x21,
    "pagedown": 0x22, "pgdn": 0x22, "page_down": 0x22, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "arrowleft": 0x25, "arrowup": 0x26, "arrowright": 0x27, "arrowdown": 0x28,
    "capslock": 0x14, "printscreen": 0x2C, "prtsc": 0x2C, "menu": 0x5D, "apps": 0x5D,
    "contextmenu": 0x5D, "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "volumemute": 0xAD,
    "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "plus": 0xBB, "minus": 0xBD,
    "equal": 0xBB, "equals": 0xBB, "comma": 0xBC, "period": 0xBE, "dot": 0xBE, "slash": 0xBF,
    "backslash": 0xDC, "semicolon": 0xBA, "quote": 0xDE, "backquote": 0xC0, "grave": 0xC0,
    "bracketleft": 0xDB, "bracketright": 0xDD, "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13,
}
for _i in range(1, 25):
    VK_NAMES[f"f{_i}"] = 0x6F + _i

EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
            0xA3, 0xA5, 0x6F, 0x90}
MODIFIERS = {0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C}


def _vk_for(name: str) -> tuple[int, list[int]]:
    """Return (vk, implied_modifiers) for one key name."""
    raw = name.strip()
    n = raw.lower().replace(" ", "")
    if n in VK_NAMES:
        return VK_NAMES[n], []
    if len(raw) == 1:
        ch = raw
        if ch.isalpha() and ch.isascii():
            return ord(ch.upper()), []
        if ch.isdigit():
            return ord(ch), []
        res = user32.VkKeyScanW(ch)
        if res == -1:
            raise ValueError(f"no key for {ch!r} on this keyboard layout")
        vk, shift_state = res & 0xFF, (res >> 8) & 0xFF
        mods = []
        if shift_state & 1:
            mods.append(0xA0)
        if shift_state & 2:
            mods.append(0xA2)
        if shift_state & 4:
            mods.append(0xA4)
        return vk, mods
    raise ValueError(f"unknown key {name!r}")


def parse_combo(combo: str) -> list[int]:
    """'ctrl+shift+t' -> [VK_LCONTROL, VK_LSHIFT, 'T']. Modifiers first, in order."""
    combo = combo.strip()
    # allow "ctrl++" / "ctrl+-" style
    parts = []
    buf = ""
    for ch in combo:
        if ch == "+" and buf:
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf:
        parts.append(buf)
    keys: list[int] = []
    for p in parts:
        vk, implied = _vk_for(p)
        for m in implied:
            if m not in keys:
                keys.append(m)
        if vk not in keys:
            keys.append(vk)
    if not keys:
        raise ValueError("empty key combo")
    return keys


def _key_event(vk: int, up: bool) -> INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, 0)
    return _key_input(vk, scan, flags)


def press(combo: str, hold: float = 0.02) -> None:
    keys = parse_combo(combo)
    held: list[int] = []
    try:
        for vk in keys:
            _send(_key_event(vk, False))
            held.append(vk)
            time.sleep(0.012)
        time.sleep(hold)
    finally:
        for vk in reversed(held):
            _send(_key_event(vk, True))
            time.sleep(0.008)


def modifiers_down() -> bool:
    """Is ctrl, shift, alt or win held right now?"""
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in MODIFIERS)


def release_all_modifiers() -> None:
    for vk in MODIFIERS:
        if user32.GetAsyncKeyState(vk) & 0x8000:
            try:
                _send(_key_event(vk, True))
            except OSError:
                pass


def type_text(text: str, delay: float = 0.012, should_stop=None) -> int:
    """Type text one character at a time. Returns characters typed."""
    n = 0
    for ch in text:
        if should_stop and should_stop():
            break
        if ch == "\n":
            press("enter")
        elif ch == "\t":
            press("tab")
        elif ch == "\r":
            continue
        else:
            units = ch.encode("utf-16-le")
            codes = [int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)]
            downs = [_key_input(0, c, KEYEVENTF_UNICODE) for c in codes]
            ups = [_key_input(0, c, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP) for c in codes]
            _send(*downs, *ups)
        n += 1
        time.sleep(delay)
    return n


# ---------------------------------------------------------------- mouse

def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def left_button_down() -> bool:
    swapped = user32.GetSystemMetrics(23)       # SM_SWAPBUTTON
    return bool(user32.GetAsyncKeyState(0x02 if swapped else 0x01) & 0x8000)


def move(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def click(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    move(x, y)
    time.sleep(0.03)
    for i in range(max(1, min(clicks, 3))):
        _send(_mouse_input(down))
        time.sleep(0.02)
        _send(_mouse_input(up))
        if i + 1 < clicks:
            time.sleep(0.06)


def scroll(x: int, y: int, notches: int, horizontal: bool = False, should_stop=None) -> None:
    move(x, y)
    time.sleep(0.02)
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    step = 1 if notches > 0 else -1
    for _ in range(min(abs(int(notches)), 40)):
        if should_stop and should_stop():
            break
        _send(_mouse_input(flag, 120 * step))
        time.sleep(0.025)


def drag(x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
    move(x1, y1)
    time.sleep(0.05)
    _send(_mouse_input(MOUSEEVENTF_LEFTDOWN))
    try:
        time.sleep(0.08)
        for i in range(1, steps + 1):
            move(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
            time.sleep(0.015)
        time.sleep(0.06)
    finally:
        _send(_mouse_input(MOUSEEVENTF_LEFTUP))
