"""Drift's UI, built on Qt: the Dynamic-Island-style notch, the companion overlay,
the tray icon and the settings dialog.

All Qt objects live on the GUI thread. Other threads (agent, hotkeys) use
`UI.post()` / `UI.call()`. The agent-facing methods (status, fly, ripple, mark,
note, confirm, finish, prepare_capture, passthrough...) are thread-safe.

Nothing repaints while nothing moves: both windows run their 60 fps timer only
during animations, and only redraw the area that changed.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import threading
import time

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QConicalGradient, QCursor, QFont,
                           QFontMetricsF, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient, QRegion)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from . import startup, win32ui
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


def _fit_text(text: str, fm: QFontMetricsF, width: float, max_lines: int) -> tuple[str, float]:
    """Shorten text so it wraps into at most max_lines. Returns (text, height)."""
    def height(t):
        return fm.boundingRect(QRectF(0, 0, width, 1e6), Qt.TextFlag.TextWordWrap, t).height()
    limit = fm.lineSpacing() * max_lines + 2
    if height(text) <= limit:
        return text, height(text)
    lo, hi = 0, len(text)
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if height(text[:mid] + "…") <= limit else (lo, mid)
    short = text[:lo].rstrip(" .,;:\n") + "…"
    return short, height(short)


def _rounded(rect: QRectF, r: float) -> QPainterPath:
    p = QPainterPath()
    p.addRoundedRect(rect, r, r)
    return p


# ====================================================================== bridge

class _Bridge(QObject):
    run = Signal(object)


# ====================================================================== island

# What the always-on microphone picks up that needs no model. Compared without punctuation, in lower case.
_STOP = re.compile(r"(?:(?:hey|ok|okay|please|drift|no|wait) )*(?:stop|cancel|abort|never ?mind)(?: (?:stop|it|that|this|now|drift|please))*")
_NO = re.compile(r"(?:no|nope|don'?t|do not|deny|decline)(?: (?:no|don'?t|do it|do that|thanks|please|drift))*")
_MIC_OFF = re.compile(r"(?:(?:ok|okay|please|drift) )*(?:stop listening|go to sleep|(?:turn|switch) off (?:the |your )?mic(?:rophone)?"
                      r"|(?:(?:turn|switch) )?(?:the |your )?mic(?:rophone)? off)(?: (?:now|please|drift))*")
_CHATTER = re.compile(r"(?:(?:ok|okay|yes|yeah|yep|no|nope|thanks|thank you|so much|very much|h+m+|m+|u+h+|u+m+|oh|ah|wow|great|nice|cool|"
                      r"good|perfect|alright|all right|right|hello|hi|hey|bye|so|well|and|the|a) ?)+")


LIVE_BOX_SECONDS = 10         # the box closes when nothing is said for this long; the microphone stays on


class Island(QWidget):
    """The black pill at the top of the screen. It morphs between states."""

    W, H = 720, 520           # fixed window; the island is painted inside it
    TOP = 6
    MAX_LINES = 14            # longer answers are shortened; Copy always gives the full text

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
        self.hwnd = 0
        self.acting = False       # the agent is clicking: let everything fall through
        self.solid = True         # the window takes clicks right now (the cursor is on the pill)
        self._old_text, self._text_t = "", 0.0
        self._shown = ""          # self.text shortened to fit
        self._copied = 0.0
        self._recall: list[str] = []
        self._recall_i = 0
        self.rect_ = self._target_rect()
        self._last_rect = QRectF(self.rect_)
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
        self._fade.valueChanged.connect(lambda v: (setattr(self, "content", float(v)), self._refresh()))
        self._tick = QTimer(self)
        self._tick.setTimerType(Qt.TimerType.PreciseTimer)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._on_tick)
        self._breath = QTimer(self)       # at rest only the orb moves, slowly, so it costs next to nothing
        self._breath.setInterval(90)
        self._breath.timeout.connect(self._breathe)
        self._breath.start()
        self._mouse = QTimer(self)
        self._mouse.setInterval(40)
        self._mouse.timeout.connect(self._poll_mouse)
        self._mouse.start()
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._collapse)
        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(200)
        self._voice_timer.timeout.connect(self._voice_tick)
        self._voice = {"on": False, "t": 0.0, "start": 0.0}
        self._listener = None             # hears the user when the voice engine is our own
        self._level = 0.0                 # how loud it is right now, 0..1
        self._voice_id = 0        # each time we listen; a late timer of an earlier one does nothing
        self.live = False         # the microphone stays on from one request to the next
        self._overheard = ""      # what is being said while an answer or a question is on the island
        self._pending: tuple[str, bool] | None = None      # a result that came while the user was typing
        self._had_focus = False
        self._confirm_done = None
        self._confirm_fg = 0
        self.place()

    # ---------------------------------------------------------------- geometry
    def place(self) -> None:
        geo = QGuiApplication.primaryScreen().geometry()
        self.setGeometry(int(geo.x() + (geo.width() - self.W) / 2), geo.y(), self.W, self.H)

    # ---------------------------------------------------------------- redraw only what moves
    def _refresh(self) -> None:
        area = self.rect_.united(self._last_rect).adjusted(-14, -14, 14, 18)
        self._last_rect = QRectF(self.rect_)
        self.update(area.toAlignedRect())

    def _wake(self) -> None:
        self._refresh()
        if not self._tick.isActive():
            self._tick.start()

    def _breathe(self) -> None:
        if not self.isVisible() or self._tick.isActive():
            return
        r = self.rect_
        if self.state == "idle":
            self.update(QRectF(r.left(), r.top(), 40, r.height()).toAlignedRect())
        elif self.live and self._level > 0.04:
            self._wake()
        elif self.live:                                         # the little waveform, wherever it is now
            self.update(QRectF(r.left(), max(r.top(), r.bottom() - 40), 56, min(40, r.height())).toAlignedRect())

    def _on_tick(self) -> None:
        self._refresh()
        now = time.monotonic()
        moving = (self.state in ("listen", "type", "work", "toast") or self.hover or now - self.t0 < 1.0
                  or (self.live and self._level > 0.04) or (self.state == "live" and self.text)
                  or self._anim.state() == QVariantAnimation.State.Running
                  or self._fade.state() == QVariantAnimation.State.Running or now - self._copied < 1.6)
        if not moving:
            self._tick.stop()

    def _size_for(self, state: str) -> tuple[float, float]:
        if state == "idle":
            return (212, 38) if self.hover else (96, 28)
        if state == "live":
            if self.text:
                text_w = QFontMetricsF(_font(11, QFont.Weight.Medium)).horizontalAdvance(self.text)
                return max(180, min(640, text_w + 74)), 38
            return (244, 38) if self.hover else (96, 28)
        if state in ("listen", "type"):
            return 600, 58
        if state == "work":
            # the pill hugs its text, like a Live Activity
            text_w = QFontMetricsF(_font(11, QFont.Weight.Medium)).horizontalAdvance(self.text)
            return max(280, min(680, text_w + 46 + 146)), 40
        if state in ("answer", "confirm", "toast"):
            fm = QFontMetricsF(_font(11.5))
            w = 600 if state != "toast" else 470
            self._shown, h = _fit_text(self.text, fm, w - 80, self.MAX_LINES)
            return w, max(h + {"confirm": 82, "answer": 74, "toast": 50}[state], 72)
        return 96, 28

    def _target_rect(self, state: str | None = None) -> QRectF:
        w, h = self._size_for(state or self.state)
        return QRectF((self.W - w) / 2, self.TOP, w, h)

    def _morph(self, fade: bool = True) -> None:
        self._wake()
        target = self._target_rect()
        grow = target.width() * target.height() >= self.rect_.width() * self.rect_.height()
        self._anim.stop()
        self._anim.setStartValue(QRectF(self.rect_))
        self._anim.setEndValue(target)
        self._anim.setDuration(520 if grow else 380)
        curve = QEasingCurve(QEasingCurve.Type.OutBack if grow else QEasingCurve.Type.OutCubic)
        if grow:
            curve.setOvershoot(1.15)
        self._anim.setEasingCurve(curve)
        self._anim.start()
        if not fade:
            return
        self._fade.stop()
        self.content = 0.0
        QTimer.singleShot(int(self._anim.duration() * 0.45), self._fade_in)

    def _fade_in(self) -> None:
        self._fade.stop()
        self._fade.setStartValue(self.content)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def _on_anim(self, v) -> None:
        self.rect_ = QRectF(v)
        self._layout_edit()
        self._refresh()

    def _layout_edit(self) -> None:
        if self.state in ("listen", "type"):
            r = self.rect_
            self.edit.setGeometry(int(r.left() + 52), int(r.center().y() - 16), int(max(40, r.width() - 52 - 150)), 32)

    def _collapse(self) -> None:
        if self.state == "listen":           # nothing said for a while: listen on without the box
            self.close_input(end=False)
        elif self.hover:                     # someone is reading: wait until they move away
            self._collapse_timer.start(1500)
        else:
            self.set_state("idle")

    # ---------------------------------------------------------------- states
    def set_state(self, state: str, text: str = "", sub: str = "", icon: str = "", hold: float = 0) -> None:
        if self.state == "confirm" and state != "confirm" and self._confirm_done:
            self._finish_confirm(False)
        if state == "idle" and self.live:
            state = "live"
        prev = self.state
        self.state, self.text, self.sub, self.icon = state, text, sub, icon
        self.t0 = time.monotonic()
        self._old_text = self._overheard = ""
        self._collapse_timer.stop()
        if state != "idle" and not self.isVisible():
            self.show()                      # hidden while something was full screen
        if state in ("listen", "type"):
            self.edit.show()
            self.edit.setPlaceholderText(self._placeholder())
            self._layout_edit()
        else:
            self.edit.hide()
        if hold:
            self._collapse_timer.start(int(hold * 1000))
        if prev != state or state in ("answer", "confirm", "toast"):
            self._morph()
        self._wake()
        if self.live and not self._listener and state not in ("listen", "type"):
            self._begin_voice()              # off only while the user types

    def set_text(self, text: str) -> None:
        """Change the working text in place: the old line slides out, the pill resizes to fit."""
        if text == self.text:
            return
        self._old_text, self._text_t, self.text = self.text, time.monotonic(), text
        if abs(self._target_rect().width() - self.rect_.width()) > 16:
            self._morph(fade=False)
        self._wake()

    def _busy(self) -> bool:
        return bool(self.ui.agent and self.ui.agent.busy)

    def _placeholder(self) -> str:
        if self.state == "listen":
            return "Listening… add to the task" if self._busy() else "Listening… just speak"
        return "Paused. Add an instruction, or Esc to continue" if self._busy() else "Tell Drift what to do, then Enter"

    # ---------------------------------------------------------------- input
    def open_input(self, voice: bool) -> None:
        if self.state in ("confirm", "listen", "type"):
            return
        if self._busy():
            self.ui.agent.pause()            # hold still while the user talks
        fg = win32ui.foreground()
        if fg and not win32ui.same_process(fg):
            self.ui.prev_fg = fg
        self._pending, self._had_focus = None, False
        if voice:
            self.live = self._can_live()
        else:
            self._stop_voice()
        self.set_state("listen" if voice else "type", hold=LIVE_BOX_SECONDS if voice and self.live else 0)
        self.edit.clear()
        self._recall = self.ui.recent_tasks()
        self._recall_i = len(self._recall)
        self.activateWindow()
        win32ui.force_foreground(self.hwnd)
        self.edit.setFocus()
        if self.ui.brain:
            self.ui.brain.prewarm()
        if voice and not self._listener:
            self._begin_voice()

    # ---------------------------------------------------------------- live listening
    def _can_live(self) -> bool:
        cfg = self.ui.cfg
        return cfg.voice_live and cfg.voice_autosend and cfg.voice_engine != "windows"

    def end_live(self) -> None:
        """The click that turns the microphone off again. A running task goes on."""
        if self.state == "listen":
            self.close_input()
            return
        self.live = False
        self._stop_voice()
        if self.state == "live":
            self.set_state("idle")
        elif self.state == "work":
            self.set_text(self.ui.last_status or self.text)
        self._wake()

    def _said(self, text: str) -> None:
        """One request heard in live mode."""
        plain = " ".join(re.sub(r"[^\w\s']", " ", text).lower().split())
        if self.state == "listen" and _MIC_OFF.fullmatch(plain):
            self.end_live()
        elif self.state == "listen" and self._busy() and _STOP.fullmatch(plain):
            self.close_input(end=False)
            self.ui.agent.request_stop("Stopped.")
        elif self.state == "listen":
            self._send(text, spoken=True)
        elif self.state == "confirm":
            if _NO.fullmatch(plain) or _STOP.fullmatch(plain):
                self._finish_confirm(False)  # but a "yes" needs a click: it could be anyone's
            self._overheard = ""
        elif _MIC_OFF.fullmatch(plain):
            self.end_live()
        elif self._busy():
            if _STOP.fullmatch(plain):
                self.ui.agent.request_stop("Stopped.")
            elif not _CHATTER.fullmatch(plain):
                self.ui.agent.add(text)
                self.set_text(f"Heard “{text}”")
        elif _CHATTER.fullmatch(plain) and not (self.state == "answer" and "?" in self.text):
            self._heard("")
        else:
            self._send(text, spoken=True, overheard=True)

    def _begin_voice(self, delay: int = 260) -> None:
        self._voice_id += 1
        if self.ui.cfg.voice_engine == "windows":
            QTimer.singleShot(delay, lambda n=self._voice_id: self._start_windows_voice(n))
            return
        from . import speech
        if not speech.installed():
            self.live = False
            self.type_by_hand()
            self.edit.setPlaceholderText("Getting voice ready, one time only… type here meanwhile")
            self.ui.get_voice()
            return
        self._level = 0.0
        self._voice["on"] = True

        def mine(fn, n=self._voice_id):       # callbacks of an earlier listener are ignored
            return lambda *a: self.ui.post(lambda: fn(*a) if n == self._voice_id and self._voice["on"] else None)
        languages = [c for c in re.split(r"[\s,]+", self.ui.cfg.voice_languages.lower()) if c]
        self._listener = speech.Listener(self._heard_level, mine(self._heard), mine(self._heard_all),
                                         mine(self._voice_failed), languages, self.ui.cfg.voice_pause,
                                         keep=self.live).start()

    def _heard_level(self, level: float) -> None:
        self._level += (level - self._level) * (0.6 if level > self._level else 0.25)

    def _heard(self, text: str) -> None:
        if text and self.ui.brain:
            self.ui.brain.prewarm()          # after a long silence the model may need waking
        if self.state in ("listen", "type"):
            self.edit.setText(text)
            if self.live:
                self._collapse_timer.stop() if text else self._collapse_timer.start(LIVE_BOX_SECONDS * 1000)
        elif self.state == "live":
            self.set_text(text)
        elif self.state == "work":
            self.set_text(f"“{text}”" if text else self.ui.last_status or self.text)
        else:
            self._overheard = text
            self._wake()

    def _heard_all(self, text: str) -> None:
        if self.live:
            self._said(text)
            return
        silent = self._listener is not None and self._listener.silent
        self._stop_voice()
        if not text:
            self.close_input()
            if silent and self.state == "idle":
                self.set_state("toast", "I heard nothing. If you did speak, check that the microphone isn't muted.", hold=6)
            return
        self.edit.setText(text)
        if self.ui.cfg.voice_autosend:
            self._send(text, spoken=True)
        else:
            self.type_by_hand()

    def _voice_failed(self, message: str) -> None:
        log.warning("voice: %s", message)
        self.live = False
        if self.state != "listen":           # it broke while listening on without the box
            self._stop_voice()
            if self.state == "live":
                self.set_state("toast", message, hold=8)
            return
        self.type_by_hand()
        self.edit.setPlaceholderText(message if len(message) < 60 else message.split(". ")[0])
        self.edit.setToolTip(message)

    def _stop_voice(self) -> None:
        self._voice["on"] = False
        self._voice_timer.stop()
        self._level = 0.0
        listener, self._listener = self._listener, None
        if listener:
            listener.cancel()

    def _start_windows_voice(self, voice_id: int) -> None:
        from . import winput
        if self.state != "listen" or voice_id != self._voice_id:
            return                           # closed again meanwhile: Win+H would go to the user's app
        if winput.modifiers_down():          # Ctrl+Shift+Space still held would make it Ctrl+Shift+Win+H
            QTimer.singleShot(50, lambda: self._start_windows_voice(voice_id))
            return
        self.edit.setFocus()
        self._voice.update(on=True, t=time.monotonic(), start=time.monotonic())
        try:
            winput.press("win+h")
        except OSError as e:
            log.warning("voice typing did not start: %s", e)
            self.type_by_hand()
            self.edit.setPlaceholderText("Voice typing didn't start. Type here instead")
            return
        self._voice_timer.start()

    def type_by_hand(self) -> None:
        """The user reached for the keyboard while we listened: from now on only Enter sends."""
        if self.state != "listen":
            return
        self._stop_voice()
        self.state = "type"
        self.edit.setPlaceholderText(self._placeholder())
        self._wake()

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
        # Windows writes the text with a delay of its own, so it needs more patience
        if self.ui.cfg.voice_autosend and text and now - v["t"] >= self.ui.cfg.voice_pause + 1:
            v["on"] = False
            self._voice_timer.stop()
            self._send(text, spoken=True)
        elif not text and now - v["start"] > 25:
            v["on"] = False
            self._voice_timer.stop()
            self.close_input()

    def close_input(self, refocus: bool = True, end: bool = True) -> None:
        """Close the box. In live mode that also turns the microphone off, unless `end` is False."""
        if end and self.state == "listen":
            self.live = False
        if not self.live:
            self._stop_voice()
        self.edit.clear()
        pending, self._pending = self._pending, None
        if self._busy():
            self.set_state("work", self.ui.last_status or "Continuing…")
        elif pending:
            self._set_answer(*pending)
        else:
            self.set_state("idle")
        if refocus and self.ui.prev_fg:
            win32ui.force_foreground(self.ui.prev_fg)
        if self.ui.agent:
            self.ui.agent.resume()

    def show_answer(self, answer: str, ok: bool) -> None:
        if self.state in ("listen", "type"):
            self._pending = (answer, ok)     # never wipe what the user is typing; shown if they close the box
            self.edit.setPlaceholderText(self._placeholder())
        else:
            self._set_answer(answer, ok)

    def _set_answer(self, answer: str, ok: bool) -> None:
        self.set_state("answer", answer, icon="✓" if ok else "✕", hold=min(30, 5 + len(answer) / 14))

    def watch_focus(self, ours: bool) -> None:
        """Clicking away from an empty box closes it, so a paused task goes on. Live listening goes on too."""
        listening = self.state == "listen" and self.live
        if self.state != "type" and not listening:
            self._had_focus = False
        elif ours:
            self._had_focus = True
        elif self._had_focus and (listening or not self.edit.text().strip()):
            self.close_input(refocus=False, end=False)

    def _submit(self) -> None:
        if self._listener:                   # Enter while talking: send what was said, once it is written down
            self._listener.finish()
            return
        self._send(self.edit.text())

    def _send(self, task: str, spoken: bool = False, overheard: bool = False) -> None:
        task = task.strip()
        if not self.ui.agent or not task:
            return
        if not self.live:
            self._stop_voice()
        self._pending = None
        boxed = self.state in ("listen", "type")
        self.edit.clear()
        steering = self._busy()
        self.set_state("work", "Got it…" if steering else "Starting…")
        if boxed and self.ui.prev_fg:        # only the box ever takes the focus
            win32ui.force_foreground(self.ui.prev_fg)
        if steering:
            self.ui.agent.resume(task)
            return
        mode = self.ui.cfg.mode
        QTimer.singleShot(150 if boxed else 0, lambda: self.ui.agent.start(task, mode, spoken, overheard))

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == ev.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Escape:
                self.close_input()
                return True
            if ev.key() == Qt.Key.Key_Tab:
                self.ui.cycle_mode()
                return True
            if ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self._recall:
                self.type_by_hand()          # browsing old tasks must not run one
                step = -1 if ev.key() == Qt.Key.Key_Up else 1
                self._recall_i = max(0, min(len(self._recall), self._recall_i + step))
                self.edit.setText(self._recall[self._recall_i] if self._recall_i < len(self._recall) else "")
                return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if self.state == "confirm":
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                # an Enter already on its way to another window must not count as "Allow"
                if time.monotonic() - self.t0 > 0.7 and not ev.isAutoRepeat():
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
        win32ui.force_foreground(self.hwnd)
        self.setFocus()

    def _finish_confirm(self, ok: bool) -> None:
        done, self._confirm_done = self._confirm_done, None
        fg = self._confirm_fg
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

    def _poll_mouse(self) -> None:
        """Follow the cursor ourselves: outside the visible pill the window is click-through,
        so its soft shadow never swallows a click meant for a browser tab underneath."""
        if not self.isVisible():
            return
        pos = QPointF(self.mapFromGlobal(QCursor.pos()))
        inside = self._inside(pos)
        self._set_solid(inside)
        if inside != self.hover:
            self.hover = inside
            if inside and self.ui.cfg.voice_engine != "windows":
                self.ui.warm_voice()         # the click comes a moment later
            if self.state == "idle" or (self.state == "live" and not self.text):
                self._morph()
            self._wake()
        if inside:
            typing = self.edit.isVisible() and self.edit.geometry().contains(pos.toPoint())
            self.setCursor(Qt.CursorShape.IBeamCursor if typing else Qt.CursorShape.PointingHandCursor)

    # Only the GUI thread may change window styles: Windows sends it a message and waits for the answer.
    def _set_solid(self, solid: bool) -> None:
        self.solid = solid
        if self.hwnd:
            win32ui.set_click_through(self.hwnd, self.acting or not solid)

    def set_acting(self, on: bool) -> None:
        self.acting = on
        self._set_solid(self.solid)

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
        if self.live and self.state not in ("type", "confirm"):
            self.end_live()
        elif self.state == "idle":
            self.open_input(voice=self.ui.cfg.click_to_talk)
        elif self.state in ("answer", "toast", "work"):
            self.open_input(voice=self.ui.cfg.click_to_talk)

    def _hit(self, name: str) -> None:
        if name == "stop" and self.ui.agent:
            self.ui.agent.request_stop("Stopped.")
        elif name == "allow":
            self._finish_confirm(True)
        elif name == "deny":
            self._finish_confirm(False)
        elif name == "copy":
            QApplication.clipboard().setText(self.text)
            self._copied = time.monotonic()
            self._wake()
        elif name == "close":
            self.set_state("idle")
        elif name == "mode":
            self.ui.cycle_mode()
        elif name == "mic":
            if self.live and self.state == "listen":
                self.end_live()
            elif self.state == "type":
                self.live = self._can_live()
                self.state = "listen"
                self.edit.setPlaceholderText(self._placeholder())
                self._begin_voice(0)
            elif self._listener and self.edit.text():
                self._listener.finish()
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
        elif self.state == "live":
            p.setPen(QPen(QColor(94, 230, 208, 150), 1.3))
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

    def _wave(self, p: QPainter, c: QPointF, now: float, active: bool, k: float = 1.0) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5):
            phase = now * (7 + i * 1.3) + i * 1.7
            wobble = 0.35 + 0.65 * abs(math.sin(phase))
            if self._listener:               # the bars follow the real voice
                amp = 0.12 + min(1.0, self._level * 1.6) * wobble
            else:
                amp = wobble if active else 0.25
            h = (4 + 16 * amp) * k
            x = c.x() + (i * 6 - 12) * k
            grad = QLinearGradient(QPointF(x, c.y() - h / 2), QPointF(x, c.y() + h / 2))
            grad.setColorAt(0, TEAL)
            grad.setColorAt(1, VIOLET)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(x - 1.6 * k, c.y() - h / 2, 3.2 * k, h), 1.6 * k, 1.6 * k)

    def _chip(self, p: QPainter, rect: QRectF, text: str, name: str, fg=WHITE, bg=QColor(255, 255, 255, 28)):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setPen(fg)
        p.setFont(_font(9.5, QFont.Weight.DemiBold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        self.hits[name] = rect

    def _paint_idle(self, p, r, now):
        if not self.hover and r.width() < 150:
            # at rest: just the orb and a quiet mic, small enough to sit between browser tabs
            sway = QPointF(1.8 * math.sin(now * 0.9), 0.9 * math.sin(now * 1.7))
            self._orb(p, QPointF(r.left() + 18, r.center().y()) + sway, 5.5, now, speed=0.8)
            mode = self.ui.cfg.mode
            if mode != "drive":
                p.setFont(_font(8, QFont.Weight.DemiBold))
                p.setPen(MUTED)
                p.drawText(r.adjusted(28, 0, -6, 0), Qt.AlignmentFlag.AlignCenter, MODE_LABELS[mode])
            else:
                self._mic(p, QPointF(r.right() - 17, r.center().y() - 0.5), MUTED, 0.72)
            return
        self._orb(p, QPointF(r.left() + 22, r.center().y()), 7, now)
        p.setFont(_font(10.5, QFont.Weight.DemiBold, display=True))
        p.setPen(WHITE)
        label = "Click to talk" if self.ui.cfg.click_to_talk else "Click to type"
        p.drawText(QRectF(r.left() + 38, r.top(), r.width() - 76, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        self._mic(p, QPointF(r.right() - 22, r.center().y()), WHITE, 0.9)

    def _paint_live(self, p, r, now):
        """The microphone is on, without a box: talk whenever you like."""
        if self.text:
            self._wave(p, QPointF(r.left() + 28, r.center().y()), now, True, 0.9)
            self._shimmer_text(p, QRectF(r.left() + 52, r.top(), r.width() - 70, r.height()), now)
        elif self.hover or r.width() > 150:
            self._wave(p, QPointF(r.left() + 26, r.center().y()), now, True, 0.8)
            p.setFont(_font(10.5, QFont.Weight.DemiBold, display=True))
            p.setPen(WHITE)
            p.drawText(QRectF(r.left() + 48, r.top(), r.width() - 60, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Listening. Click to stop")
        else:
            self._wave(p, QPointF(r.left() + 26, r.center().y()), now, True, 0.8)
            self._mic(p, QPointF(r.right() - 20, r.center().y() - 0.5), TEAL, 0.72)

    def _paint_ears(self, p, r, now, text: str) -> None:
        """At the bottom left of a bigger card: the microphone is on, and what it hears."""
        self._wave(p, QPointF(r.left() + 32, r.bottom() - 19), now, True, 0.6)
        p.setFont(_font(8.5))
        p.setPen(WHITE if self._overheard else FAINT)
        box = QRectF(r.left() + 58, r.bottom() - 28, r.width() - 58 - 240, 18)
        p.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(p.font()).elidedText(self._overheard or text, Qt.TextElideMode.ElideLeft, box.width()))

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
        mic_c = QPointF(stop.left() - 20 - step_w, r.center().y())
        if self.live:
            self._wave(p, mic_c, now, True, 0.62)
        else:
            self._mic(p, mic_c, WHITE if self.hover else FAINT, 0.8)
        self._shimmer_text(p, QRectF(r.left() + 46, r.top(), mic_c.x() - 16 - r.left() - 46, r.height()), now)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 95, 87, 60))
        p.drawEllipse(stop)
        p.setBrush(RED)
        p.drawRoundedRect(QRectF(stop.center().x() - 4.5, stop.center().y() - 4.5, 9, 9), 2, 2)
        self.hits["stop"] = stop

    def _shimmer_text(self, p, box: QRectF, now: float) -> None:
        """The status line, with a soft light passing over it; a new line slides up into place."""
        p.setFont(_font(11, QFont.Weight.Medium))
        fm = QFontMetricsF(p.font())
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        k = min(1.0, (now - self._text_t) / 0.24) if self._old_text else 1.0
        k = 1 - (1 - k) ** 3
        base = p.opacity()
        if k < 1:
            p.setOpacity(base * (1 - k))
            p.setPen(WHITE)
            p.drawText(box.translated(0, -12 * k), flags,
                       fm.elidedText(self._old_text, Qt.TextElideMode.ElideRight, box.width()))
        p.setOpacity(base * k)
        x = box.left() - 120 + ((now * 0.55) % 1.0) * (box.width() + 240)
        g = QLinearGradient(QPointF(x - 90, 0), QPointF(x + 90, 0))
        g.setColorAt(0, QColor(255, 255, 255, 175))
        g.setColorAt(0.5, WHITE)
        g.setColorAt(1, QColor(255, 255, 255, 175))
        p.setPen(QPen(g, 1))
        p.drawText(box.translated(0, 12 * (1 - k)), flags,
                   fm.elidedText(self.text, Qt.TextElideMode.ElideRight, box.width()))
        p.setOpacity(base)

    def _badge(self, p, c: QPointF, color: QColor, glyph: str) -> None:
        pop = QEasingCurve(QEasingCurve.Type.OutBack).valueForProgress(
            min(1.0, max(0.0, (time.monotonic() - self.t0 - 0.2) / 0.35)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color.red(), color.green(), color.blue(), 50))
        p.drawEllipse(c, 15 * pop, 15 * pop)
        p.setBrush(color)
        p.drawEllipse(c, 10 * pop, 10 * pop)
        p.setPen(QColor(0, 0, 0))
        p.setFont(_font(9.5, QFont.Weight.Bold))
        p.drawText(QRectF(c.x() - 10, c.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, glyph)

    def _paint_message(self, p, r, now, color, glyph, footer):
        self._badge(p, QPointF(r.left() + 32, r.top() + 32), color, glyph)
        p.setFont(_font(11.5))
        p.setPen(WHITE)
        text_r = QRectF(r.left() + 58, r.top() + 20, r.width() - 80, r.height() - 40)
        p.drawText(text_r, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   self._shown)
        if footer:
            p.setFont(_font(8.5))
            p.setPen(FAINT)
            p.drawText(QRectF(r.left() + 58, r.bottom() - 26, r.width() - 76, 18),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, footer)

    def _paint_answer(self, p, r, now):
        ok = self.icon != "✕"
        self._paint_message(p, r, now, GREEN if ok else RED, "✓" if ok else "✕",
                            "" if self.live else "Click to ask a follow-up")
        if self.live:
            self._paint_ears(p, r, now, "Listening. Click to stop")
        copied = now - self._copied < 1.5
        by = r.bottom() - 36
        self._chip(p, QRectF(r.right() - 90, by, 74, 24), "Copied ✓" if copied else "Copy", "copy")
        self._chip(p, QRectF(r.right() - 124, by, 26, 24), "✕", "close", fg=MUTED)

    def _paint_toast(self, p, r, now):
        self._orb(p, QPointF(r.left() + 32, r.top() + 32), 9, now)
        p.setFont(_font(11.5))
        p.setPen(WHITE)
        p.drawText(QRectF(r.left() + 58, r.top() + 16, r.width() - 80, r.height() - 30),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self._shown)
        p.setFont(_font(8.5))
        p.setPen(FAINT)
        p.drawText(QRectF(r.left() + 58, r.bottom() - 26, r.width() - 76, 18),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "" if self.live else self.sub)
        if self.live:
            self._paint_ears(p, r, now, "Listening. Click to stop")

    def _paint_confirm(self, p, r, now):
        self._paint_message(p, r, now, AMBER, "!", "")
        if self.live:
            self._paint_ears(p, r, now, "Click Allow, or say “no”")
        by = r.bottom() - 42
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
        self.place()
        self.comp: QPointF | None = None
        self.comp_label = ""
        self.comp_alpha = 0.0
        self.ripples: list[tuple[QPointF, float]] = []
        self.marks: list[tuple[QPointF, str]] = []
        self._dirty = QRegion()
        self._path = (QPointF(), QPointF(), QPointF())
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._moved)
        self._done = None
        self._anim.finished.connect(self._landed)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.dpr = screen.devicePixelRatio()
        self.mon = primary_monitor()

    def _wake(self) -> None:
        """The overlay only exists on screen while it has something to show."""
        if not self.isVisible():
            self.show()
            win32ui.keep_topmost(int(self.winId()))
        if not self._timer.isActive():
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
        dx, dy = target.x() - start.x(), target.y() - start.y()
        dist = math.hypot(dx, dy)
        bend = min(60.0, dist * 0.14) * (1 if dx >= 0 else -1)     # a gentle arc, the way a hand moves
        mid = QPointF(start.x() + dx / 2 + dy / max(dist, 1) * bend, start.y() + dy / 2 - dx / max(dist, 1) * bend)
        self._path = (QPointF(start), mid, target)
        self._wake()
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(int(min(300, 110 + dist * 0.22)))
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutCubic))
        self._anim.start()

    def _moved(self, v) -> None:
        a, b, c = self._path
        t, u = float(v), 1 - float(v)
        self.comp = QPointF(u * u * a.x() + 2 * u * t * b.x() + t * t * c.x(),
                            u * u * a.y() + 2 * u * t * b.y() + t * t * c.y())

    def _landed(self) -> None:
        self.comp_label = self._pending_label
        done, self._done = self._done, None
        if done:
            done()

    def ripple(self, x, y) -> None:
        self.ripples.append((self.local(x, y), time.monotonic()))
        self._wake()

    def mark(self, x, y, label) -> None:
        self.marks.append((self.local(x, y), label))
        self._wake()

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
        area = QRegion()
        for c, _ in self.ripples:
            area += QRectF(c.x() - 40, c.y() - 40, 80, 80).toAlignedRect()
        for c, _ in self.marks:
            area += QRectF(c.x() - 34, c.y() - 34, 64, 64).toAlignedRect()
        if self.comp is not None:
            area += QRectF(self.comp.x() - 380, self.comp.y() - 60, 780, 130).toAlignedRect()
        self.update(area.united(self._dirty))
        self._dirty = area
        if area.isEmpty():
            self._timer.stop()
            self.hide()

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
        if self.comp is not None:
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
        self.stay = QCheckBox("Keep listening after each request, until I click again")
        self.stay.setChecked(cfg.voice_live)
        form.addRow("", self.stay)
        self.engine = QComboBox()
        self.engine.addItems(["On this PC, no window (Whisper)", "Windows voice typing (Win+H)"])
        self.engine.setCurrentIndex(cfg.voice_engine == "windows")
        form.addRow("Voice", self.engine)
        self.languages = QLineEdit(cfg.voice_languages)
        self.languages.setPlaceholderText("detect any language")
        form.addRow("I speak", self.languages)
        hint("Codes like en, hi. Naming your languages makes recognition more reliable.")
        self.reply_language = QLineEdit(cfg.reply_language)
        self.reply_language.setPlaceholderText("the language I speak")
        form.addRow("Drift answers in", self.reply_language)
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
        self.fullscreen = QCheckBox("Hide the island while something is full screen (videos, games, slides)")
        self.fullscreen.setChecked(cfg.hide_in_fullscreen)
        form.addRow("", self.fullscreen)
        self.autostart = QCheckBox("Start Drift when Windows starts")
        self.autostart.setChecked(startup.is_enabled())
        form.addRow("", self.autostart)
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
            where = f"your .env file if it already has {env}, otherwise in " if env else ""
            self.key_hint.setText(f"{saved}A key typed here is kept in {where}Windows Credential Manager.")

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
        cfg.voice_live = self.stay.isChecked()
        cfg.voice_engine = "windows" if self.engine.currentIndex() else "local"
        cfg.voice_languages = self.languages.text().strip()
        cfg.reply_language = self.reply_language.text().strip()
        cfg.confirm_risky = self.confirm.isChecked()
        cfg.instant_commands = self.instant.isChecked()
        cfg.max_steps = self.steps.value()
        cfg.hide_in_fullscreen = self.fullscreen.isChecked()
        if self.autostart.isChecked() != startup.is_enabled():
            startup.set_enabled(self.autostart.isChecked())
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
            from .providers import check
            try:
                msg = check(cfg)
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
        self.last_status = ""
        self.hotkey = cfg.hotkey          # the one that really got registered, see set_hotkey
        self._bridge = _Bridge()
        self._bridge.run.connect(lambda fn: fn(), Qt.ConnectionType.QueuedConnection)
        self.island = Island(self)
        self.overlay = Overlay(self)
        self.menu = self._build_menu()
        self.tray = self._build_tray()
        self.settings_dlg = None
        self.island.show()
        self.island.hwnd = int(self.island.winId())
        # DRIFT_SHOW_IN_RECORDINGS=1 keeps the island visible to screen recorders (demos).
        self.capture_excluded = False
        if os.environ.get("DRIFT_SHOW_IN_RECORDINGS") != "1":
            self.capture_excluded = win32ui.exclude_from_capture(int(self.overlay.winId()))
            win32ui.exclude_from_capture(self.island.hwnd)
        self._fg_timer = QTimer()
        self._fg_timer.setInterval(300)
        self._fg_timer.timeout.connect(self._track_foreground)
        self._fg_timer.start()
        self._top_timer = QTimer()
        self._top_timer.setInterval(1500)
        self._top_timer.timeout.connect(self._keep_on_top)
        self._top_timer.start()
        self._getting_voice = False
        self._voice_rest = QTimer()
        self._voice_rest.setInterval(60_000)
        self._voice_rest.timeout.connect(self._rest_voice)
        self._voice_rest.start()
        app.primaryScreenChanged.connect(self._watch_screen)
        self._screen = None
        self._watch_screen()

    # ---------------------------------------------------------------- voice model
    def warm_voice(self) -> None:
        from . import speech
        speech.preload()

    def _rest_voice(self) -> None:
        speech = sys.modules.get("drift.speech")
        if speech:
            speech.unload_if_idle()

    def get_voice(self) -> None:
        """Download the voice model once, in the background."""
        if self._getting_voice:
            return
        self._getting_voice = True
        from . import speech
        shown = [-1]

        def progress(part: float) -> None:
            percent = int(part * 100)
            if percent != shown[0]:
                shown[0] = percent
                self.post(lambda: self.island.state == "type" and self.island.edit.setPlaceholderText(
                    f"Getting voice ready, one time only: {percent}%. Type here meanwhile"))

        def run() -> None:
            try:
                speech.download(progress)
                speech.preload()
                text = "Voice is ready. Click me and just talk."
            except Exception as e:
                log.warning("voice download: %s", e)
                text = str(e)
            self._getting_voice = False
            self.post(lambda: self.island.state in ("idle", "toast") and self.island.set_state("toast", text, hold=6))
        threading.Thread(target=run, daemon=True, name="voice-download").start()

    def _watch_screen(self, *_):
        """Stay centered when the resolution, scaling or main monitor changes."""
        screen = QGuiApplication.primaryScreen()
        if screen is not None and screen is not self._screen:
            self._screen = screen
            screen.geometryChanged.connect(self._replace)
            screen.logicalDotsPerInchChanged.connect(self._replace)
        self._replace()

    def _replace(self, *_):
        if QGuiApplication.primaryScreen() is not None:
            self.island.place()
            self.overlay.place()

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
        if fg:
            ours = win32ui.same_process(fg)
            if not ours:
                self.prev_fg = fg
            self.island.watch_focus(ours)
        full = self.cfg.hide_in_fullscreen and self.island.state == "idle" and win32ui.is_fullscreen(fg)
        if full == self.island.isVisible():
            self.island.setVisible(not full)

    def _keep_on_top(self) -> None:
        if self.island.live and win32ui.is_locked():
            self.island.end_live()                 # nobody is here to talk to us
        for w in (self.overlay, self.island):
            if w.isVisible():
                win32ui.keep_topmost(int(w.winId()))

    # ---------------------------------------------------------------- menu & tray
    def _build_menu(self) -> QMenu:
        from .config import LOG_FILE
        m = QMenu()
        m.setStyleSheet(MENU_QSS)
        m.addAction("Talk", lambda: self.island.open_input(True))
        self._type_action = m.addAction("Type", lambda: self.island.open_input(False))
        self._recent_menu = m.addMenu("Recent tasks")
        self._recent_menu.setStyleSheet(MENU_QSS)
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
        m.addAction("Log", lambda: LOG_FILE.exists() and os.startfile(LOG_FILE))
        m.addSeparator()
        m.addAction("Quit Drift", lambda: self.on_quit and self.on_quit())
        m.aboutToShow.connect(self._refresh_menu)
        return m

    def _refresh_menu(self) -> None:
        self._stop_action.setEnabled(bool(self.agent and self.agent.busy))
        self._recent_menu.clear()
        tasks = self.recent_tasks()[-8:][::-1]
        for t in tasks:
            label = (t if len(t) <= 60 else t[:59] + "…").replace("&", "&&")
            self._recent_menu.addAction(label, lambda tt=t: self._edit_task(tt))
        self._recent_menu.setEnabled(bool(tasks))

    def _edit_task(self, task: str) -> None:
        self.island.open_input(False)
        self.island.edit.setText(task)

    def recent_tasks(self) -> list[str]:
        """What the user asked before, oldest first, without repeats."""
        from .config import HISTORY_FILE
        out: dict[str, None] = {}
        try:
            for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines()[-60:]:
                try:
                    task = str(json.loads(line)["task"]).split("\n")[0]
                except (ValueError, KeyError, TypeError):
                    continue
                out.pop(task, None)
                out[task] = None
        except OSError:
            pass
        return list(out)

    def set_hotkey(self, spec: str) -> None:
        self.hotkey = spec
        self._type_action.setText(f"Type  ({spec.title()})" if spec else "Type")
        self.tray.setToolTip("Drift: click the island" + (f" or press {spec.title()}" if spec else ""))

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
        tray.setToolTip("Drift: click the island")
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
        elif voice and self.island.live:
            self.island.end_live()
        else:
            self.island.open_input(voice)

    # ---------------------------------------------------------------- agent API
    def status(self, text: str, working: bool = True, step: int | None = None) -> None:
        def _do():
            if step:
                self.island.step = step
            if text:
                self.last_status = text
            if self.island.state in ("listen", "type"):
                return                    # the user is talking to us; shown when they are done
            if self.island.state != "work":
                self.overlay.marks = []
                self.island.set_state("work", text or self.last_status)
            elif text:
                self.island.set_text(text)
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

    def clear_marks(self) -> None:
        self.post(self.overlay.clear)

    def prepare_capture(self) -> None:
        if not self.capture_excluded:
            self.call(lambda: self.overlay.clear(marks=True), timeout=2)
            time.sleep(0.05)

    def passthrough(self, on: bool) -> None:
        """Let Drift's own clicks fall through the island while it acts."""
        if on:
            self.call(self.island.set_acting, True, timeout=2)      # must be so before the click
        else:
            self.post(self.island.set_acting, False)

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
            self.last_status = ""
            if answer:
                self.island.show_answer(answer, ok)
            elif self.island.state == "work":      # nothing to answer: it wasn't meant for us
                self.island.set_state("idle")
            late = self.agent.take_added() if self.agent else ""
            if late and self.island.live and self.island.state not in ("listen", "type"):
                self.island._send(late, spoken=True, overheard=True)     # said just as the last task ended
            self.overlay.fade_companion()
            marks = self.overlay.marks
            QTimer.singleShot(12000, marks.clear)
        self.post(_do)

    def toast(self, text: str, sub: str = "", secs: float = 6) -> None:
        self.post(lambda: self.island.set_state("toast", text, sub=sub, hold=secs))
