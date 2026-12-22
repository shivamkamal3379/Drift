"""Draw docs/island.png: the island's states, painted by the app's own code (nothing is mocked up).

    .venv\\Scripts\\python scripts\\render_island.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DRIFT_SHOW_IN_RECORDINGS"] = "1"

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QRadialGradient  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from drift.config import Config  # noqa: E402
from drift.island import UI, _font  # noqa: E402

SCALE = 2
STATES = [
    ("At rest", "idle", "", ""),
    ("Listening", "listen", "", ""),
    ("Live", "live", "", ""),
    ("Working", "work", "Searching YouTube for lo-fi beats", ""),
    ("Asking first", "confirm", "Allow this? type “On my way, see you at 7” and press Enter", ""),
    ("Done", "answer", "Playing “lofi hip hop radio”, the first result on YouTube.", "✓"),
]


def main() -> None:
    app = QApplication([])
    ui = UI(Config(), app)
    isl = ui.island
    isl._mouse.stop()
    isl._begin_voice = lambda *a: None               # no microphone is opened, only drawn
    ui._fg_timer.stop()

    def wait(secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
    shots = []
    for title, state, text, icon in STATES:
        isl.step = 2 if state == "work" else 0
        isl.live = state in ("live", "work", "answer")
        isl.set_state(state, text, icon=icon)
        isl._voice["on"] = state == "listen"
        wait(1.1)
        h = int(isl.rect_.height()) + 26
        img = QImage(isl.W * SCALE, h * SCALE, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(SCALE)
        img.fill(0)
        isl.render(img, QPoint())
        shots.append((title, img, h))
    w, total = 860, sum(h for *_, h in shots) + 22 * len(shots) + 40
    out = QImage(w * SCALE, total * SCALE, QImage.Format.Format_RGB32)
    out.setDevicePixelRatio(SCALE)
    p = QPainter(out)
    bg = QLinearGradient(QPointF(0, 0), QPointF(w, total))
    for at, c in ((0, "#1b2a6b"), (0.5, "#5b3fa8"), (1, "#c65b8f")):
        bg.setColorAt(at, QColor(c))
    p.fillRect(0, 0, w, total, bg)
    glow = QRadialGradient(QPointF(w * 0.2, total * 0.8), w * 0.6)
    glow.setColorAt(0, QColor(94, 230, 208, 90))
    glow.setColorAt(1, QColor(94, 230, 208, 0))
    p.fillRect(0, 0, w, total, glow)
    y = 26
    p.setFont(_font(9.5))
    for title, img, h in shots:
        p.setPen(QColor(255, 255, 255, 190))
        p.drawText(22, y, 110, h - 20, Qt.AlignmentFlag.AlignVCenter, title)
        p.drawImage(QPointF((w - isl.W) / 2 + 50, y - isl.TOP), img)
        y += h + 22
    p.end()
    target = ROOT / "docs" / "island.png"
    out.save(str(target))
    print(target, out.width(), "x", out.height())
    ui.tray.hide()


if __name__ == "__main__":
    main()
