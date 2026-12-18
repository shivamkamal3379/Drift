"""Drift's UI, built on Qt: the Dynamic-Island-style notch, the companion overlay,
the tray icon and the settings dialog.

All Qt objects live on the GUI thread. Other threads (agent, hotkeys) use
`UI.post()` / `UI.call()`. The agent-facing methods (status, fly, ripple, mark,
note, confirm, finish, prepare_capture, passthrough) are thread-safe.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QConicalGradient, QCursor, QFont,
                           QFontMetricsF, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from . import win32ui
from .config import MODE_LABELS, MODES, Config
from .screen import primary_monitor

log = logging.getLogger("drift.ui")

VIOLET = QColor(139, 124, 255)
TEAL = QColor(94, 230, 208)
GREEN = QColor(52, 199, 89)
RED = QColor(255, 95, 87)
AMBER = QColor(255, 179, 64)
WHITE = QColor(255, 255, 255)
MUTED = QColor(255, 255, 255, 140)
FAINT = QColor(255, 255, 255, 110)


def _font(size: float, weight=QFont.Weight.Normal, display=False) -> QFont:
    fams = ["Segoe UI Variable Display" if display else "Segoe UI Variable Text", "Segoe UI"]
    f = QFont()
    f.setFamilies(fams)
    f.setPointSizeF(size)
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def _rounded(rect: QRectF, r: float) -> QPainterPath:
    p = QPainterPath()
    p.addRoundedRect(rect, r, r)
    return p


# ====================================================================== bridge

class _Bridge(QObject):
    run = Signal(object)


# ====================================================================== island

class Island(QWidget):
    """The black pill at the top of the screen. It morphs between states."""

    W, H = 700, 300           # fixed window; the island is painted inside it
    TOP = 8

    def __init__(self, ui: "UI"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.ui = ui
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.state = "idle"
        self.hover = False
        self.text = ""
        self.sub = ""
        self.icon = ""
        self.step = 0
        self.t0 = time.monotonic()
        self.content = 1.0
        self.rect_ = self._target_rect()
        self.hits: dict[str, QRectF] = {}

        self.edit = QLineEdit(self)
        self.edit.setFrame(False)
        self.edit.setFont(_font(12.5))
        self.edit.setStyleSheet("QLineEdit{background:transparent;color:white;border:none;"
                                "selection-background-color:rgba(139,124,255,160);}")
        self.edit.hide()
        self.edit.returnPressed.connect(self._submit)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(180)
        self._fade.valueChanged.connect(lambda v: (setattr(self, "content", float(v)), self.update()))
        self._tick = QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self.update)
        self._tick.start()
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(lambda: self.set_state("idle"))
        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(200)
        self._voice_timer.timeout.connect(self._voice_tick)
        self._voice = {"on": False, "t": 0.0, "start": 0.0}
        self._confirm_done = None
        self._confirm_fg = 0
        self.place()

    # ---------------------------------------------------------------- geometry
    def place(self) -> None:
        geo = QGuiApplication.primaryScreen().geometry()
        self.setGeometry(int(geo.x() + (geo.width() - self.W) / 2), geo.y(), self.W, self.H)

    def _size_for(self, state: str) -> tuple[float, float]:
        if state == "idle":
            return (236, 40) if self.hover else (196, 36)
        if state in ("listen", "type"):
            return 580, 58
        if state == "work":
            return 500, 48
        if state in ("answer", "confirm", "toast"):
            fm = QFontMetricsF(_font(11.5))
            w = 580
            text_w = w - 76
            br = fm.boundingRect(QRectF(0, 0, text_w, 2000), Qt.TextFlag.TextWordWrap, self.text)
            h = min(br.height(), fm.lineSpacing() * 7) + (96 if state == "confirm" else 62)
            return w, max(h, 72)
        return 196, 36

    def _target_rect(self, state: str | None = None) -> QRectF:
        w, h = self._size_for(state or self.state)
        return QRectF((self.W - w) / 2, self.TOP, w, h)

    def _morph(self) -> None:
        target = self._target_rect()
        grow = target.width() * target.height() >= self.rect_.width() * self.rect_.height()
        self._anim.stop()
        self._anim.setStartValue(QRectF(self.rect_))
        self._anim.setEndValue(target)
        self._anim.setDuration(520 if grow else 380)
        curve = QEasingCurve(QEasingCurve.Type.OutBack if grow else QEasingCurve.Type.OutCubic)
        if grow:
            curve.setOvershoot(1.25)
        self._anim.setEasingCurve(curve)
        self.content = 0.0
        self._anim.start()
        QTimer.singleShot(int(self._anim.duration() * 0.45), self._fade_in)

    def _fade_in(self) -> None:
        self._fade.stop()
        self._fade.setStartValue(self.content)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def _on_anim(self, v) -> None:
        self.rect_ = QRectF(v)
        self._layout_edit()
        self.update()

    def _layout_edit(self) -> None:
        if self.state in ("listen", "type"):
            r = self.rect_
            self.edit.setGeometry(int(r.left() + 52), int(r.center().y() - 16), int(max(40, r.width() - 52 - 150)), 32)

    # ---------------------------------------------------------------- states
    def set_state(self, state: str, text: str = "", sub: str = "", icon: str = "", hold: float = 0) -> None:
        if self.state == "confirm" and state != "confirm" and self._confirm_done:
            self._finish_confirm(False)
        prev = self.state
        self.state, self.text, self.sub, self.icon = state, text, sub, icon
        self.t0 = time.monotonic()
        self._collapse_timer.stop()
        if state in ("listen", "type"):
            self.edit.show()
            self.edit.setPlaceholderText("Listening… just speak" if state == "listen"
                                         else "Tell Drift what to do, then Enter")
            self._layout_edit()
        else:
            self.edit.hide()
        if hold:
            self._collapse_timer.start(int(hold * 1000))
        if prev != state or state in ("answer", "confirm", "toast"):
            self._morph()
        self.update()

    # ---------------------------------------------------------------- input
    def open_input(self, voice: bool) -> None:
        if self.ui.agent and self.ui.agent.busy:
            return
        if self.state == "confirm":
            return
        fg = win32ui.foreground()
        if fg and not win32ui.same_process(fg):
            self.ui.prev_fg = fg
        self.set_state("listen" if voice else "type")
        self.edit.clear()
        self.activateWindow()
        win32ui.force_foreground(int(self.winId()))
        self.edit.setFocus()
        if self.ui.brain:
            self.ui.brain.prewarm()
        if voice:
            QTimer.singleShot(260, self._start_voice)

    def _start_voice(self) -> None:
        from . import winput
        self.edit.setFocus()
        self._voice.update(on=True, t=time.monotonic(), start=time.monotonic())
        try:
            winput.press("win+h")
        except OSError as e:
            self.set_state("answer", f"Couldn't start voice typing: {e}", icon="✕", hold=6)
            return
        self._voice_timer.start()

    def _on_text(self) -> None:
        if self._voice["on"]:
            self._voice["t"] = time.monotonic()

    def _voice_tick(self) -> None:
        v = self._voice
        if not v["on"] or self.state not in ("listen", "type"):
            v["on"] = False
            self._voice_timer.stop()
            return
        text = self.edit.text().strip()
        now = time.monotonic()
        if self.ui.cfg.voice_autosend and text and now - v["t"] >= self.ui.cfg.voice_pause_seconds:
            v["on"] = False
            self._voice_timer.stop()
            self._submit()
        elif not text and now - v["start"] > 25:
            v["on"] = False
            self._voice_timer.stop()
            self.close_input()

    def close_input(self) -> None:
        self._voice["on"] = False
        self.edit.clear()
        self.set_state("idle")
        if self.ui.prev_fg:
            win32ui.force_foreground(self.ui.prev_fg)

    def _submit(self) -> None:
        task = self.edit.text().strip()
        if not task or not self.ui.agent or self.ui.agent.busy:
            return
        self._voice["on"] = False
        self.edit.clear()
        self.set_state("work", "Starting…")
        if self.ui.prev_fg:
            win32ui.force_foreground(self.ui.prev_fg)
        mode = self.ui.cfg.mode
        QTimer.singleShot(150, lambda: self.ui.agent.start(task, mode))

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == ev.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape:
                self.close_input()
                return True
            if ev.key() == Qt.Key.Key_Tab:
                self.ui.cycle_mode()
                return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if self.state == "confirm":
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._finish_confirm(True)
            elif ev.key() == Qt.Key.Key_Escape:
                self._finish_confirm(False)
        elif ev.key() == Qt.Key.Key_Escape and self.state in ("answer", "toast"):
            self.set_state("idle")

    # ---------------------------------------------------------------- confirm
    def ask_confirm(self, question: str, done) -> None:
        self._confirm_done = done
        self._confirm_fg = win32ui.foreground()
        self.set_state("confirm", question, icon="!")
        self.activateWindow()
        win32ui.force_foreground(int(self.winId()))
        self.setFocus()

    def _finish_confirm(self, ok: bool) -> None:
        done, self._confirm_done = self._confirm_done, None
        fg = self._confirm_fg
        self.state = "work"
        self.set_state("work", "Allowed, continuing…" if ok else "Declined")
        if fg and not win32ui.same_process(fg):
            win32ui.force_foreground(fg)
        elif self.ui.prev_fg:
            win32ui.force_foreground(self.ui.prev_fg)
        if done:
            QTimer.singleShot(150, lambda: done(ok))

    # ---------------------------------------------------------------- mouse
    def _inside(self, pos: QPointF) -> bool:
        return self.rect_.adjusted(-2, -2, 2, 2).contains(pos)

    def mouseMoveEvent(self, ev):
        inside = self._inside(ev.position())
        if inside != self.hover:
            self.hover = inside
            if self.state == "idle":
                self._morph()
        self.setCursor(Qt.CursorShape.PointingHandCursor if inside and self.state != "type"
                       else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, ev):
        if self.hover:
            self.hover = False
            if self.state == "idle":
                self._morph()

    def mousePressEvent(self, ev):
        pos = ev.position()
        if not self._inside(pos):
            ev.ignore()
            return
        if ev.button() == Qt.MouseButton.RightButton:
            self.ui.menu.popup(QCursor.pos())
            return
        for name, r in self.hits.items():
            if r.contains(pos):
                return self._hit(name)
        if self.state == "idle":
            self.open_input(voice=self.ui.cfg.click_to_talk)
        elif self.state in ("answer", "toast"):
            self.open_input(voice=self.ui.cfg.click_to_talk)

    def _hit(self, name: str) -> None:
        if name == "stop" and self.ui.agent:
            self.ui.agent.request_stop("Stopped.")
        elif name == "allow":
            self._finish_confirm(True)
        elif name == "deny":
            self._finish_confirm(False)
        elif name == "mode":
            self.ui.cycle_mode()
        elif name == "mic":
            if self.state == "type":
                self.state = "listen"
                self.edit.setPlaceholderText("Listening… just speak")
                self._start_voice()
            else:
                self.close_input()

    # ---------------------------------------------------------------- paint
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        r = self.rect_
        rad = min(r.height() / 2, 26)
        now = time.monotonic()
        # soft shadow
        for i in range(10, 0, -1):
            a = int(5 * (11 - i) / 10)
            p.fillPath(_rounded(r.adjusted(-i, -i + 3, i, i + 3), rad + i), QColor(0, 0, 0, a))
        path = _rounded(r, rad)
        p.fillPath(path, QColor(0, 0, 0, 252))
        # living border while listening or working
        if self.state in ("listen", "work"):
            g = QConicalGradient(r.center(), (now * 140) % 360)
            g.setColorAt(0.0, QColor(139, 124, 255, 230))
            g.setColorAt(0.33, QColor(94, 230, 208, 200))
            g.setColorAt(0.66, QColor(255, 120, 200, 140))
            g.setColorAt(1.0, QColor(139, 124, 255, 230))
            p.setPen(QPen(g, 1.6))
        elif self.hover and self.state == "idle":
            p.setPen(QPen(QColor(255, 255, 255, 50), 1))
        else:
            p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawPath(path)
        p.setClipPath(path)
        p.setOpacity(self.content)
        self.hits = {}
        getattr(self, f"_paint_{self.state}", self._paint_idle)(p, r, now)

    def _orb(self, p: QPainter, c: QPointF, radius: float, now: float, speed: float = 1.2) -> None:
        breathe = 1 + 0.08 * math.sin(now * speed * 2)
        rr = radius * breathe
        glow = QRadialGradient(c, rr * 2.2)
        glow.setColorAt(0, QColor(139, 124, 255, 90))
        glow.setColorAt(1, QColor(139, 124, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, rr * 2.2, rr * 2.2)
        g = QConicalGradient(c, (now * 90) % 360)
        g.setColorAt(0, VIOLET)
        g.setColorAt(0.5, TEAL)
        g.setColorAt(1, VIOLET)
        p.setBrush(g)
        p.drawEllipse(c, rr, rr)
        hl = QRadialGradient(QPointF(c.x() - rr * 0.35, c.y() - rr * 0.4), rr)
        hl.setColorAt(0, QColor(255, 255, 255, 170))
        hl.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(hl)
        p.drawEllipse(c, rr, rr)

    def _mic(self, p: QPainter, c: QPointF, color: QColor, size: float = 1.0) -> None:
        p.setPen(QPen(color, 1.6 * size, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        body = QRectF(c.x() - 3.2 * size, c.y() - 7 * size, 6.4 * size, 10 * size)
        p.drawRoundedRect(body, 3.2 * size, 3.2 * size)
        arc = QRectF(c.x() - 6 * size, c.y() - 4 * size, 12 * size, 11 * size)
        p.drawArc(arc, 200 * 16, 140 * 16)
        p.drawLine(QPointF(c.x(), c.y() + 7 * size), QPointF(c.x(), c.y() + 9.5 * size))

    def _wave(self, p: QPainter, c: QPointF, now: float, active: bool) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5):
            phase = now * (7 + i * 1.3) + i * 1.7
            amp = (0.35 + 0.65 * abs(math.sin(phase))) if active else 0.25
            h = 4 + 16 * amp
            x = c.x() - 12 + i * 6
            grad = QLinearGradient(QPointF(x, c.y() - h / 2), QPointF(x, c.y() + h / 2))
            grad.setColorAt(0, TEAL)
            grad.setColorAt(1, VIOLET)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(x - 1.6, c.y() - h / 2, 3.2, h), 1.6, 1.6)

    def _chip(self, p: QPainter, rect: QRectF, text: str, name: str, fg=WHITE, bg=QColor(255, 255, 255, 28)):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setPen(fg)
        p.setFont(_font(9.5, QFont.Weight.DemiBold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        self.hits[name] = rect

    def _paint_idle(self, p, r, now):
        self._orb(p, QPointF(r.left() + 22, r.center().y()), 7, now)
        p.setFont(_font(10.5, QFont.Weight.DemiBold, display=True))
        p.setPen(WHITE)
        label = "Click to talk" if self.hover else "Drift"
        p.drawText(QRectF(r.left() + 38, r.top(), r.width() - 76, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        mode = self.ui.cfg.mode
        if not self.hover and mode != "drive":
            p.setFont(_font(8.5))
            p.setPen(MUTED)
            p.drawText(QRectF(r.left() + 80, r.top(), r.width() - 118, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, MODE_LABELS[mode])
        self._mic(p, QPointF(r.right() - 22, r.center().y()), WHITE if self.hover else MUTED, 0.9)

    def _paint_listen(self, p, r, now):
        c = QPointF(r.left() + 28, r.center().y())
        if self.state == "listen":
            self._wave(p, c, now, active=bool(self._voice["on"]))
        else:
            self._orb(p, c, 9, now)
        self._chip(p, QRectF(r.right() - 140, r.center().y() - 13, 84, 26),
                   MODE_LABELS[self.ui.cfg.mode], "mode")
        mic_r = QRectF(r.right() - 46, r.center().y() - 15, 30, 30)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(VIOLET if self.state == "listen" else QColor(255, 255, 255, 28))
        p.drawEllipse(mic_r)
        self._mic(p, mic_r.center(), WHITE, 0.85)
        self.hits["mic"] = mic_r

    _paint_type = _paint_listen

    def _paint_work(self, p, r, now):
        c = QPointF(r.left() + 26, r.center().y())
        p.setPen(QPen(QColor(255, 255, 255, 40), 2.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, 8, 8)
        g = QConicalGradient(c, -(now * 360) % 360)
        g.setColorAt(0, TEAL)
        g.setColorAt(0.6, VIOLET)
        g.setColorAt(1, QColor(139, 124, 255, 0))
        p.setPen(QPen(g, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(c.x() - 8, c.y() - 8, 16, 16), int(-(now * 400) % 360 * 16), 260 * 16)
        stop = QRectF(r.right() - 42, r.center().y() - 14, 28, 28)
        step_w = 0
        if self.step:
            p.setFont(_font(8.5))
            p.setPen(FAINT)
            st = f"step {self.step}"
            step_w = QFontMetricsF(p.font()).horizontalAdvance(st) + 12
            p.drawText(QRectF(stop.left() - step_w - 4, r.top(), step_w, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, st)
        p.setFont(_font(11, QFont.Weight.Medium))
        p.setPen(WHITE)
        text_r = QRectF(r.left() + 46, r.top(), r.width() - 46 - 50 - step_w, r.height())
        txt = QFontMetricsF(p.font()).elidedText(self.text, Qt.TextElideMode.ElideRight, text_r.width())
        p.drawText(text_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 95, 87, 60))
        p.drawEllipse(stop)
        p.setBrush(RED)
        p.drawRoundedRect(QRectF(stop.center().x() - 4.5, stop.center().y() - 4.5, 9, 9), 2, 2)
        self.hits["stop"] = stop

    def _badge(self, p, c: QPointF, color: QColor, glyph: str) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color.red(), color.green(), color.blue(), 50))
        p.drawEllipse(c, 15, 15)
        p.setBrush(color)
        p.drawEllipse(c, 10, 10)
        p.setPen(QColor(0, 0, 0))
        p.setFont(_font(9.5, QFont.Weight.Bold))
        p.drawText(QRectF(c.x() - 10, c.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, glyph)

    def _paint_message(self, p, r, now, color, glyph, footer):
        self._badge(p, QPointF(r.left() + 32, r.top() + 32), color, glyph)
        p.setFont(_font(11.5))
        p.setPen(WHITE)
        text_r = QRectF(r.left() + 58, r.top() + 18, r.width() - 76, r.height() - 46)
        p.drawText(text_r, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   self.text)
        if footer:
            p.setFont(_font(8.5))
            p.setPen(FAINT)
            p.drawText(QRectF(r.left() + 58, r.bottom() - 26, r.width() - 76, 18),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, footer)

    def _paint_answer(self, p, r, now):
        ok = self.icon != "✕"
        self._paint_message(p, r, now, GREEN if ok else RED, "✓" if ok else "✕",
                            "Click to ask again  ·  right-click for more")

    def _paint_toast(self, p, r, now):
        self._orb(p, QPointF(r.left() + 32, r.top() + 32), 9, now)
        p.setFont(_font(11.5))
        p.setPen(WHITE)
        p.drawText(QRectF(r.left() + 58, r.top() + 18, r.width() - 76, r.height() - 46),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self.text)
        p.setFont(_font(8.5))
        p.setPen(FAINT)
        p.drawText(QRectF(r.left() + 58, r.bottom() - 26, r.width() - 76, 18),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.sub)

    def _paint_confirm(self, p, r, now):
        self._paint_message(p, r, now, AMBER, "!", "")
        by = r.bottom() - 44
        allow = QRectF(r.right() - 116, by, 98, 30)
        deny = QRectF(r.right() - 224, by, 98, 30)
        self._chip(p, deny, "Deny  Esc", "deny")
        self._chip(p, allow, "Allow  ⏎", "allow", fg=QColor(0, 0, 0), bg=WHITE)


# ====================================================================== overlay

class Overlay(QWidget):
    """Full-screen, click-through layer for the companion cursor, ripples and marks."""

    def __init__(self, ui: "UI"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput)
        self.ui = ui
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        screen = QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.dpr = screen.devicePixelRatio()
        self.mon = primary_monitor()
        self.comp: QPointF | None = None
        self.comp_label = ""
        self.comp_alpha = 0.0
        self.ripples: list[tuple[QPointF, float]] = []
        self.marks: list[tuple[QPointF, str]] = []
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._moved)
        self._done = None
        self._anim.finished.connect(self._landed)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def local(self, x: float, y: float) -> QPointF:
        return QPointF((x - self.mon["left"]) / self.dpr, (y - self.mon["top"]) / self.dpr)

    def fly(self, x, y, label, done) -> None:
        target = self.local(x, y)
        start = self.comp or QPointF(target.x() - 120, target.y() + 80)
        self.comp_label = ""
        self.comp_alpha = 1.0
        self._done = done
        self._pending_label = label
        dist = math.hypot(target.x() - start.x(), target.y() - start.y())
        self._anim.stop()
        self._anim.setStartValue(start)
        self._anim.setEndValue(target)
        self._anim.setDuration(int(min(560, 170 + dist * 0.45)))
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self._anim.start()

    def _moved(self, v) -> None:
        self.comp = QPointF(v)

    def _landed(self) -> None:
        self.comp_label = self._pending_label
        done, self._done = self._done, None
        if done:
            done()

    def ripple(self, x, y) -> None:
        self.ripples.append((self.local(x, y), time.monotonic()))

    def mark(self, x, y, label) -> None:
        self.marks.append((self.local(x, y), label))

    def clear(self, marks: bool = True) -> None:
        self.comp = None
        self.comp_label = ""
        if marks:
            self.marks = []

    def fade_companion(self) -> None:
        self.comp_label = ""
        QTimer.singleShot(1400, lambda: self.clear(marks=False))

    def _tick(self) -> None:
        now = time.monotonic()
        self.ripples = [(c, t) for c, t in self.ripples if now - t < 0.5]
        if self.comp or self.ripples or self.marks or self.isVisible():
            self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = time.monotonic()
        for c, label in self.marks:
            self._paint_mark(p, c, label)
        for c, t in self.ripples:
            k = (now - t) / 0.5
            col = QColor(TEAL)
            col.setAlphaF(max(0.0, 1 - k))
            p.setPen(QPen(col, 2.5 * (1 - k) + 0.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            rr = 6 + 30 * (1 - (1 - k) ** 3)
            p.drawEllipse(c, rr, rr)
        if self.comp:
            self._paint_companion(p, self.comp, now)

    def _paint_companion(self, p: QPainter, c: QPointF, now: float) -> None:
        pulse = 1 + 0.12 * math.sin(now * 5)
        halo = QRadialGradient(c, 26 * pulse)
        halo.setColorAt(0, QColor(139, 124, 255, 110))
        halo.setColorAt(1, QColor(139, 124, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(c, 26 * pulse, 26 * pulse)
        pts = [(0, 0), (0, 22), (5.6, 17), (9.6, 26), (13.6, 24.3), (9.7, 15.6), (16.8, 15.6)]
        path = QPainterPath(QPointF(c.x() + pts[0][0], c.y() + pts[0][1]))
        for x, y in pts[1:]:
            path.lineTo(c.x() + x, c.y() + y)
        path.closeSubpath()
        p.fillPath(path.translated(1.5, 2.5), QColor(0, 0, 0, 90))
        g = QLinearGradient(c, QPointF(c.x() + 14, c.y() + 24))
        g.setColorAt(0, QColor(170, 155, 255))
        g.setColorAt(1, QColor(110, 90, 240))
        p.fillPath(path, g)
        p.setPen(QPen(WHITE, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        if self.comp_label:
            p.setFont(_font(10, QFont.Weight.Medium))
            fm = QFontMetricsF(p.font())
            text = fm.elidedText(self.comp_label, Qt.TextElideMode.ElideRight, 320)
            w = fm.horizontalAdvance(text) + 24
            h = fm.height() + 12
            x = c.x() + 22
            y = c.y() + 26
            if x + w > self.width() - 8:
                x = c.x() - w - 10
            if y + h > self.height() - 8:
                y = c.y() - h - 10
            box = QRectF(x, y, w, h)
            p.fillPath(_rounded(box.adjusted(0, 2, 0, 2), h / 2), QColor(0, 0, 0, 70))
            p.fillPath(_rounded(box, h / 2), QColor(10, 10, 14, 235))
            p.setPen(QPen(QColor(139, 124, 255, 160), 1))
            p.drawPath(_rounded(box, h / 2))
            p.setPen(WHITE)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_mark(self, p: QPainter, c: QPointF, label: str) -> None:
        p.setPen(QPen(TEAL, 2.5))
        p.setBrush(QColor(94, 230, 208, 40))
        p.drawEllipse(c, 16, 16)
        num = label.split(".", 1)[0] if label[:1].isdigit() else "•"
        b = QPointF(c.x() - 16, c.y() - 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(TEAL)
        p.drawEllipse(b, 10, 10)
        p.setPen(QColor(0, 0, 0))
        p.setFont(_font(8.5, QFont.Weight.Bold))
        p.drawText(QRectF(b.x() - 10, b.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, num)


# ====================================================================== settings

DIALOG_QSS = """
QDialog { background: #0E0E13; color: #F2F2F7; }
QLabel { color: #F2F2F7; font-size: 10pt; }
QLabel#hint { color: #8C8CA0; font-size: 8.5pt; }
QLabel#head { color: #A99CFF; font-size: 12pt; font-weight: 600; padding-top: 8px; }
QLineEdit, QComboBox, QSpinBox { background: #1B1B23; color: #F2F2F7; border: 1px solid #2E2E3C;
  border-radius: 8px; padding: 6px 8px; font-size: 10pt; selection-background-color: #8B7CFF; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #8B7CFF; }
QComboBox QAbstractItemView { background: #1B1B23; color: #F2F2F7; selection-background-color: #3A3260; }
QCheckBox { color: #F2F2F7; font-size: 10pt; spacing: 8px; }
QPushButton { background: #23232D; color: #F2F2F7; border: 1px solid #33333F; border-radius: 9px;
  padding: 7px 16px; font-size: 10pt; }
QPushButton:hover { background: #2C2C38; }
QPushButton#primary { background: #8B7CFF; border: none; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #9A8DFF; }
"""

MENU_QSS = """
QMenu { background: #121218; color: #F2F2F7; border: 1px solid #2A2A36; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; }
QMenu::item:selected { background: #2B2544; }
QMenu::item:disabled { color: #66667A; }
QMenu::separator { height: 1px; background: #2A2A36; margin: 5px 8px; }
"""


class SettingsDialog(QDialog):
    def __init__(self, ui: "UI"):
        super().__init__()
        from .providers import PROVIDERS, get_key
        self.ui = ui
        cfg = ui.cfg
        self.setWindowTitle("Drift settings")
        self.setStyleSheet(DIALOG_QSS)
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        lay.addLayout(form)

        def head(t):
            lab = QLabel(t)
            lab.setObjectName("head")
            form.addRow(lab)

        def hint(t):
            lab = QLabel(t)
            lab.setObjectName("hint")
            lab.setWordWrap(True)
            form.addRow("", lab)
            return lab

        self.names = list(PROVIDERS)
        head("Model")
        self.prov = QComboBox()
        self.prov.addItems([f"{PROVIDERS[k][0]}" for k in self.names])
        self.prov.setCurrentIndex(self.names.index(cfg.provider) if cfg.provider in self.names else 0)
        form.addRow("Provider", self.prov)
        self.model = QLineEdit(cfg.model)
        form.addRow("Model", self.model)
        self.model_hint = hint("")
        self.effort = QComboBox()
        self.effort.addItems(["", "low", "medium", "high"])
        self.effort.setCurrentText(cfg.effort)
        form.addRow("Effort", self.effort)
        hint("Claude only. Low answers fastest.")
        self.url = QLineEdit(cfg.base_url)
        self.url.setPlaceholderText("provider default")
        form.addRow("Base URL", self.url)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API key", self.key)
        self.key_hint = hint("")
        self.cli = QLineEdit(cfg.claude_path)
        self.cli.setPlaceholderText("found on PATH")
        form.addRow("Claude CLI", self.cli)

        head("Behaviour")
        self.click_talk = QCheckBox("Clicking the island starts talking (otherwise typing)")
        self.click_talk.setChecked(cfg.click_to_talk)
        form.addRow("", self.click_talk)
        self.autosend = QCheckBox("Run the task when I stop talking")
        self.autosend.setChecked(cfg.voice_autosend)
        form.addRow("", self.autosend)
        self.confirm = QCheckBox("Ask before risky actions (send, delete, pay…)")
        self.confirm.setChecked(cfg.confirm_risky)
        form.addRow("", self.confirm)
        self.instant = QCheckBox("Instant commands without a model (scroll, new tab…)")
        self.instant.setChecked(cfg.instant_commands)
        form.addRow("", self.instant)
        self.steps = QSpinBox()
        self.steps.setRange(1, 100)
        self.steps.setValue(cfg.max_steps)
        form.addRow("Max steps", self.steps)
        self.hotkey = QLineEdit(cfg.hotkey)
        form.addRow("Hotkey", self.hotkey)
        hint("Takes effect after restarting Drift.")

        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        test = QPushButton("Test model")
        test.clicked.connect(self.test)
        row.addWidget(test)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(lambda: self.save() and self.accept())
        row.addWidget(cancel)
        row.addWidget(save)
        lay.addLayout(row)
        self.prov.currentIndexChanged.connect(self.refresh)
        self._get_key = get_key
        self.refresh()

    def provider(self) -> str:
        return self.names[self.prov.currentIndex()]

    def refresh(self) -> None:
        from .providers import PROVIDERS
        p = self.provider()
        _, dmodel, durl, env, _ = PROVIDERS[p]
        self.model.setPlaceholderText(dmodel or "required")
        self.model_hint.setText(f"Empty uses {dmodel}." if dmodel else "Any model that accepts images.")
        self.url.setEnabled(p not in ("claude-cli", "anthropic", "gemini"))
        self.key.setEnabled(p != "claude-cli")
        if p == "claude-cli":
            self.key_hint.setText("Uses your Claude Code login. No key needed.")
        else:
            saved = "A key is saved. " if self._get_key(p) else ""
            src = f"{env} or " if env else ""
            self.key_hint.setText(f"{saved}Read from {src}Windows Credential Manager, never a file.")

    def save(self) -> bool:
        from .providers import set_key
        cfg = self.ui.cfg
        p = self.provider()
        cfg.provider = p
        cfg.model = self.model.text().strip()
        cfg.effort = self.effort.currentText()
        cfg.base_url = self.url.text().strip()
        cfg.claude_path = self.cli.text().strip()
        cfg.click_to_talk = self.click_talk.isChecked()
        cfg.voice_autosend = self.autosend.isChecked()
        cfg.confirm_risky = self.confirm.isChecked()
        cfg.instant_commands = self.instant.isChecked()
        cfg.max_steps = self.steps.value()
        cfg.hotkey = self.hotkey.text().strip() or "ctrl+space"
        if self.key.text().strip() and p != "claude-cli":
            try:
                set_key(p, self.key.text().strip())
                self.key.clear()
            except Exception as e:
                self.status.setText(f"Couldn't save the key: {e}")
                return False
        cfg.save()
        if self.ui.brain:
            self.ui.brain.prewarm()
        self.refresh()
        return True

    def test(self) -> None:
        if not self.save():
            return
        self.status.setText("Testing…")
        cfg = self.ui.cfg

        def run():
            from .config import WORK_DIR
            from .providers import make_session
            try:
                s = make_session(cfg, "Reply with exactly: ok", WORK_DIR)
                t0 = time.monotonic()
                try:
                    r = s.ask([{"type": "text", "text": "Say ok."}], timeout=90)
                finally:
                    s.kill()
                msg = f"Works ✓ ({time.monotonic() - t0:.1f} s): {r.strip()[:60]}"
            except Exception as e:
                msg = f"Failed: {e}"
            self.ui.post(lambda: self.status.setText(msg))
        threading.Thread(target=run, daemon=True).start()


# ====================================================================== UI facade

class UI:
    def __init__(self, cfg: Config, app: QApplication):
        self.cfg = cfg
        self.app = app
        self.agent = None
        self.brain = None
        self.on_quit = None
        self.on_setup = None
        self.prev_fg = 0
        self._bridge = _Bridge()
        self._bridge.run.connect(lambda fn: fn(), Qt.ConnectionType.QueuedConnection)
        self.island = Island(self)
        self.overlay = Overlay(self)
        self.menu = self._build_menu()
        self.tray = self._build_tray()
        self.settings_dlg = None
        self.overlay.show()
        self.island.show()
        # DRIFT_SHOW_IN_RECORDINGS=1 keeps the island visible to screen recorders (demos).
        self.capture_excluded = False
        if os.environ.get("DRIFT_SHOW_IN_RECORDINGS") != "1":
            self.capture_excluded = win32ui.exclude_from_capture(int(self.overlay.winId()))
            win32ui.exclude_from_capture(int(self.island.winId()))
        self._fg_timer = QTimer()
        self._fg_timer.setInterval(300)
        self._fg_timer.timeout.connect(self._track_foreground)
        self._fg_timer.start()
        self._top_timer = QTimer()
        self._top_timer.setInterval(1500)
        self._top_timer.timeout.connect(self._keep_on_top)
        self._top_timer.start()

    # ---------------------------------------------------------------- threading
    def post(self, fn, *args) -> None:
        self._bridge.run.emit(lambda: fn(*args))

    def call(self, fn, *args, timeout: float = 10.0):
        box = {"ev": threading.Event()}

        def run():
            try:
                r = fn(*args)
            except Exception:
                log.exception("ui call failed")
                r = None
            if callable(r):
                r(lambda v=None, b=box: (b.__setitem__("r", v), b["ev"].set()))
            else:
                box["r"] = r
                box["ev"].set()
        self._bridge.run.emit(run)
        box["ev"].wait(timeout)
        return box.get("r")

    def _track_foreground(self) -> None:
        fg = win32ui.foreground()
        if fg and not win32ui.same_process(fg):
            self.prev_fg = fg

    def _keep_on_top(self) -> None:
        for w in (self.overlay, self.island):
            win32ui.keep_topmost(int(w.winId()))

    # ---------------------------------------------------------------- menu & tray
    def _build_menu(self) -> QMenu:
        from .config import HISTORY_FILE, LOG_FILE
        m = QMenu()
        m.setStyleSheet(MENU_QSS)
        m.addAction("Talk", lambda: self.island.open_input(True))
        m.addAction(f"Type  ({self.cfg.hotkey.title()})", lambda: self.island.open_input(False))
        modes = m.addMenu("Mode")
        modes.setStyleSheet(MENU_QSS)
        group = QActionGroup(modes)
        self._mode_actions = {}
        for mode in MODES:
            a = QAction(MODE_LABELS[mode], modes, checkable=True)
            a.setChecked(self.cfg.mode == mode)
            a.triggered.connect(lambda _=False, mm=mode: self.set_mode(mm))
            group.addAction(a)
            modes.addAction(a)
            self._mode_actions[mode] = a
        self._stop_action = m.addAction("Stop task", lambda: self.agent and self.agent.request_stop("Stopped."))
        m.addSeparator()
        m.addAction("Set up Drift (connect a model)…", lambda: self.on_setup and self.on_setup())
        m.addAction("Settings…", self.open_settings)
        m.addAction("History", lambda: HISTORY_FILE.exists() and os.startfile(HISTORY_FILE))
        m.addAction("Log", lambda: LOG_FILE.exists() and os.startfile(LOG_FILE))
        m.addSeparator()
        m.addAction("Quit Drift", lambda: self.on_quit and self.on_quit())
        m.aboutToShow.connect(lambda: self._stop_action.setEnabled(bool(self.agent and self.agent.busy)))
        return m

    def _build_tray(self) -> QSystemTrayIcon:
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(0, 0, 0))
        p.setPen(QPen(QColor(139, 124, 255), 3))
        p.drawRoundedRect(QRectF(4, 16, 56, 32), 16, 16)
        g = QConicalGradient(QPointF(22, 32), 0)
        g.setColorAt(0, VIOLET)
        g.setColorAt(0.5, TEAL)
        g.setColorAt(1, VIOLET)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(22, 32), 8, 8)
        p.end()
        tray = QSystemTrayIcon(QIcon(pm))
        tray.setToolTip("Drift: click the island or press " + self.cfg.hotkey.title())
        tray.setContextMenu(self.menu)
        tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                               and self.island.open_input(self.cfg.click_to_talk))
        tray.show()
        return tray

    def set_mode(self, mode: str) -> None:
        self.cfg.mode = mode
        self.cfg.save()
        if mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)
        self.island.update()

    def cycle_mode(self) -> None:
        i = MODES.index(self.cfg.mode)
        self.set_mode(MODES[(i + 1) % len(MODES)])

    def open_settings(self) -> None:
        if self.settings_dlg is None or not self.settings_dlg.isVisible():
            self.settings_dlg = SettingsDialog(self)
        self.settings_dlg.show()
        self.settings_dlg.raise_()
        self.settings_dlg.activateWindow()

    # ---------------------------------------------------------------- hotkeys
    def toggle(self, voice: bool = False) -> None:
        if self.island.state in ("listen", "type"):
            self.island.close_input()
        else:
            self.island.open_input(voice)

    # ---------------------------------------------------------------- agent API
    def status(self, text: str, working: bool = True, step: int | None = None) -> None:
        def _do():
            if step:
                self.island.step = step
            if self.island.state != "work":
                self.overlay.marks = []
                self.island.set_state("work", text)
            else:
                self.island.text = text
        self.post(_do)

    def note(self, text: str) -> None:
        self.status(text)

    def fly(self, x: int, y: int, label: str = "") -> None:
        def start():
            return lambda done: self.overlay.fly(x, y, label, done)
        self.call(start, timeout=3)

    def ripple(self, x: int, y: int) -> None:
        self.post(self.overlay.ripple, x, y)

    def mark(self, x: int, y: int, label: str) -> None:
        self.post(self.overlay.mark, x, y, label)

    def prepare_capture(self) -> None:
        if not self.capture_excluded:
            self.call(lambda: self.overlay.clear(marks=True), timeout=2)
            time.sleep(0.05)

    def passthrough(self, on: bool) -> None:
        """Let Drift's own clicks fall through the island while it acts."""
        hwnd = int(self.island.winId())
        style = win32ui.user32.GetWindowLongPtrW(hwnd, win32ui.GWL_EXSTYLE)
        if on:
            style |= win32ui.WS_EX_TRANSPARENT | win32ui.WS_EX_LAYERED
        else:
            style &= ~win32ui.WS_EX_TRANSPARENT
        win32ui.user32.SetWindowLongPtrW(hwnd, win32ui.GWL_EXSTYLE, style)

    def confirm(self, question: str) -> bool:
        def start():
            return lambda done: self.island.ask_confirm(question, done)
        return bool(self.call(start, timeout=300))

    def cancel_confirm(self) -> None:
        def _do():
            if self.island.state == "confirm":
                self.island._finish_confirm(False)
        self.post(_do)

    def finish(self, answer: str, ok: bool) -> None:
        def _do():
            self.island.step = 0
            self.island.set_state("answer", answer, icon="✓" if ok else "✕",
                                  hold=min(25, 6 + len(answer) / 14))
            self.overlay.fade_companion()
            QTimer.singleShot(12000, lambda: self.overlay.marks.clear())
        self.post(_do)

    def toast(self, text: str, sub: str = "", secs: float = 6) -> None:
        self.post(lambda: self.island.set_state("toast", text, sub=sub, hold=secs))
