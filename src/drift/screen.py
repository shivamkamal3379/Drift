"""Screen capture. Frames are downscaled for the model; `scale` maps model
coordinates back to real screen pixels."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Protocol

from PIL import Image


@dataclass
class Frame:
    png: bytes
    width: int      # size the model sees
    height: int
    scale: float    # real_pixels = model_pixels * scale
    real_width: int
    real_height: int


class ScreenSource(Protocol):
    def capture(self) -> Frame: ...


def frame_from_image(img: Image.Image, max_width: int = 1280) -> Frame:
    img = img.convert("RGB")
    rw, rh = img.size
    scale = max(rw / max_width, 1.0)
    if scale > 1.0:
        img = img.resize((round(rw / scale), round(rh / scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Frame(buf.getvalue(), img.width, img.height, scale, rw, rh)


class MssScreen:
    """Captures one monitor with mss (fast, works on Windows/macOS/Linux)."""

    def __init__(self, monitor: int = 1, max_width: int = 1280):
        import mss  # imported lazily so tests run headless

        self._mss = mss.mss()
        self.monitor = monitor
        self.max_width = max_width

    def capture(self) -> Frame:
        shot = self._mss.grab(self._mss.monitors[self.monitor])
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        return frame_from_image(img, self.max_width)

    @property
    def origin(self) -> tuple[int, int]:
        m = self._mss.monitors[self.monitor]
        return m["left"], m["top"]
