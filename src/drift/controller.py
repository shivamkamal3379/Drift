"""Mouse and keyboard execution."""

from __future__ import annotations

import platform
import time
from typing import Protocol

from .actions import Action


class Controller(Protocol):
    def execute(self, action: Action, scale: float) -> None: ...


def os_name() -> str:
    return {"Windows": "Windows", "Darwin": "macOS"}.get(platform.system(), "Linux")


def enable_windows_dpi_awareness() -> None:
    """Without this, coordinates are wrong on scaled (125%/150%) Windows displays."""
    if platform.system() != "Windows":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v1
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


KEY_ALIASES = {
    "return": "enter", "escape": "esc", "windows": "win", "super": "win", "cmd": "command",
    "control": "ctrl", "del": "delete", "pgup": "pageup", "pgdn": "pagedown",
}


class PyAutoGuiController:
    def __init__(self, pause: float = 0.05, move_duration: float = 0.12, offset: tuple[int, int] = (0, 0)):
        enable_windows_dpi_awareness()
        import pyautogui

        pyautogui.FAILSAFE = True   # slam the mouse into a screen corner to abort
        pyautogui.PAUSE = pause
        self.pg = pyautogui
        self.move_duration = move_duration
        self.offset = offset

    def _pt(self, x: int | None, y: int | None, scale: float) -> tuple[int, int]:
        assert x is not None and y is not None
        return round(x * scale) + self.offset[0], round(y * scale) + self.offset[1]

    def _type_text(self, text: str) -> None:
        if text.isascii() and text.isprintable():
            self.pg.write(text, interval=0.005)
            return
        # Non-ASCII / multi-line text: paste via clipboard (pyautogui can't type unicode).
        import pyperclip

        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        self.pg.hotkey("command" if os_name() == "macOS" else "ctrl", "v")
        time.sleep(0.1)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass

    def execute(self, a: Action, scale: float) -> None:
        pg, t = self.pg, a.type
        if t in {"click", "double_click", "right_click"}:
            x, y = self._pt(a.x, a.y, scale)
            pg.moveTo(x, y, duration=self.move_duration)
            if t == "click":
                pg.click()
            elif t == "double_click":
                pg.doubleClick()
            else:
                pg.rightClick()
        elif t == "move":
            x, y = self._pt(a.x, a.y, scale)
            pg.moveTo(x, y, duration=self.move_duration)
        elif t == "drag":
            x, y = self._pt(a.x, a.y, scale)
            x2, y2 = self._pt(a.x2, a.y2, scale)
            pg.moveTo(x, y, duration=self.move_duration)
            pg.dragTo(x2, y2, duration=0.3, button="left")
        elif t == "type":
            self._type_text(a.text or "")
        elif t == "key":
            keys = [KEY_ALIASES.get(k, k) for k in a.keys]
            pg.hotkey(*keys) if len(keys) > 1 else pg.press(keys[0])
        elif t == "scroll":
            if a.x is not None and a.y is not None:
                x, y = self._pt(a.x, a.y, scale)
                pg.moveTo(x, y, duration=self.move_duration)
            pg.scroll(-a.amount * 120 if os_name() == "Windows" else -a.amount)
        elif t == "wait":
            time.sleep(a.seconds)
