"""Screen capture of the primary display, sized so the model never resizes it."""
from __future__ import annotations

import base64
import ctypes
import io
import math
from dataclasses import dataclass, field

import mss
from PIL import Image, ImageChops

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = ctypes.c_void_p
user32.GetForegroundWindow.restype = ctypes.c_void_p
user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
user32.GetWindowTextW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)

# Stay inside the limits every current Claude model accepts without resizing,
# so the coordinates Claude returns are pixels of the exact image we sent.
MAX_EDGE = 1568
MAX_TOKENS = 1568


def resized_size(width: int, height: int, max_edge: int = MAX_EDGE, max_tokens: int = MAX_TOKENS):
    def fits(w, h):
        return (math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge
                and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens)
    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


@dataclass
class Shot:
    left: int
    top: int
    width: int          # physical screen pixels
    height: int
    img_w: int          # pixels of the image sent to the model
    img_h: int
    jpeg_b64: str
    thumb: Image.Image | None = field(default=None, repr=False)   # small grayscale copy, to spot changes

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        x = min(max(float(x), 0), self.img_w - 1)
        y = min(max(float(y), 0), self.img_h - 1)
        return (self.left + round(x * self.width / self.img_w),
                self.top + round(y * self.height / self.img_h))

    def to_image(self, sx: int, sy: int) -> tuple[int, int]:
        return (round((sx - self.left) * self.img_w / self.width),
                round((sy - self.top) * self.img_h / self.height))


def _primary(monitors: list[dict]) -> dict:
    """Windows puts the primary display at (0, 0); it isn't always first in the list."""
    return next((m for m in monitors[1:] if m["left"] == 0 and m["top"] == 0), monitors[1])


def primary_monitor() -> dict:
    with mss.MSS() as m:
        mon = _primary(m.monitors)
        return {"left": mon["left"], "top": mon["top"], "width": mon["width"], "height": mon["height"]}


def _grab() -> tuple[dict, Image.Image]:
    with mss.MSS() as m:
        mon = _primary(m.monitors)
        raw = m.grab(mon)
    return mon, Image.frombuffer("RGB", raw.size, raw.bgra, "raw", "BGRX", 0, 1)


def _thumb(img: Image.Image) -> Image.Image:
    return img.reduce(4).convert("L")


def capture() -> Shot:
    mon, img = _grab()
    size = img.size
    thumb = _thumb(img)
    w, h = resized_size(*size)
    if (w, h) != size:
        img = img.resize((w, h), Image.BICUBIC)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return Shot(mon["left"], mon["top"], size[0], size[1], w, h,
                base64.b64encode(buf.getvalue()).decode("ascii"), thumb)


def glance() -> Image.Image:
    """A quick low-resolution look at the screen, only for comparing."""
    return _thumb(_grab()[1])


def changed_pixels(a: Image.Image | None, b: Image.Image | None) -> int:
    """How many (quarter-resolution) pixels differ visibly between two glances."""
    if a is None or b is None or a.size != b.size:
        return 1 << 30
    hist = ImageChops.difference(a, b).histogram()
    return sum(hist[17:])


def is_blank(view: Image.Image) -> bool:
    """Is the middle of the screen practically one color?"""
    w, h = view.size
    hist = view.crop((w // 5, h // 5, w * 4 // 5, h * 4 // 5)).histogram()
    top = max(range(256), key=hist.__getitem__)
    return sum(hist[max(0, top - 4):top + 5]) > 0.985 * sum(hist)


def foreground_window() -> int:
    return user32.GetForegroundWindow() or 0


def foreground_process() -> str:
    """Lowercase exe name of the window in front, like "chrome.exe"; "" if unknown."""
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(ctypes.c_void_p(foreground_window()), ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)     # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        if not kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def foreground_title() -> str:
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value
