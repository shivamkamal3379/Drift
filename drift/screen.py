"""Screen capture of the primary display, sized so the model never resizes it."""
from __future__ import annotations

import base64
import ctypes
import io
import math
from dataclasses import dataclass

import mss
from PIL import Image

user32 = ctypes.WinDLL("user32", use_last_error=True)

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

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        x = min(max(float(x), 0), self.img_w - 1)
        y = min(max(float(y), 0), self.img_h - 1)
        return (self.left + round(x * self.width / self.img_w),
                self.top + round(y * self.height / self.img_h))

    def to_image(self, sx: int, sy: int) -> tuple[int, int]:
        return (round((sx - self.left) * self.img_w / self.width),
                round((sy - self.top) * self.img_h / self.height))


def primary_monitor() -> dict:
    with mss.MSS() as m:
        mon = m.monitors[1]
        return {"left": mon["left"], "top": mon["top"], "width": mon["width"], "height": mon["height"]}


def capture() -> Shot:
    with mss.MSS() as m:
        mon = m.monitors[1]
        raw = m.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.rgb)
    w, h = resized_size(img.width, img.height)
    if (w, h) != img.size:
        img = img.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82, optimize=True)
    return Shot(mon["left"], mon["top"], raw.size[0], raw.size[1], w, h,
                base64.b64encode(buf.getvalue()).decode("ascii"))


def foreground_title() -> str:
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value
