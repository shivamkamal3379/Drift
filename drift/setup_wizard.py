"""First-run setup: connect a model (Claude Code CLI, an API key in .env, or a local model)."""
from __future__ import annotations

import math
import os
import threading
import time
from dataclasses import asdict

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QConicalGradient, QDesktopServices, QPainter, QRadialGradient
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget)

from . import envfile, startup
from .config import Config
from .providers import PROVIDERS, check, list_models
from .providers.claude_cli import find_claude

QSS = """
QDialog { background: #0B0B10; }
QLabel { color: #EDEDF3; font-size: 10pt; }
QLabel#title { font-size: 20pt; font-weight: 600; color: white; }
QLabel#sub { color: #9C9CB0; font-size: 10.5pt; }
QLabel#hint { color: #8A8AA0; font-size: 9pt; }
QLabel#ok { color: #4CD97B; font-size: 10pt; }
QLabel#bad { color: #FF7A72; font-size: 10pt; }
QFrame#card { background: #15151C; border: 1px solid #262633; border-radius: 14px; }
QPushButton#tab { background: #15151C; color: #CFCFE0; border: 1px solid #262633; border-radius: 12px;
  padding: 12px 10px; font-size: 10pt; text-align: center; }
QPushButton#tab:hover { border-color: #3A3A4C; }
QPushButton#tab:checked { background: #1E1A33; color: white; border: 1px solid #8B7CFF; }
QLineEdit, QComboBox { background: #0F0F15; color: #F2F2F7; border: 1px solid #2B2B38; border-radius: 9px;
  padding: 7px 10px; font-size: 10pt; selection-background-color: #8B7CFF; }
QLineEdit:focus, QComboBox:focus { border-color: #8B7CFF; }
QComboBox QAbstractItemView { background: #15151C; color: #F2F2F7; selection-background-color: #3A3260; }
QCheckBox { color: #D8D8E6; font-size: 10pt; spacing: 8px; }
QPushButton#primary { background: #8B7CFF; color: white; border: none; border-radius: 11px;
  padding: 10px 22px; font-size: 10.5pt; font-weight: 600; }
QPushButton#primary:hover { background: #9C8FFF; }
QPushButton#primary:disabled { background: #3A3560; color: #A9A4D0; }
QPushButton#link { background: transparent; color: #A99CFF; border: none; font-size: 9.5pt; padding: 0; }
QPushButton#ghost { background: transparent; color: #9C9CB0; border: none; font-size: 10pt; padding: 10px 12px; }
"""

API_PROVIDERS = ["anthropic", "openai", "gemini", "openrouter", "openai-compatible"]
LOCAL_PROVIDERS = ["ollama", "lmstudio"]


class Orb(QWidget):
    def __init__(self, size=44):
        super().__init__()
        self.setFixedSize(size, size)
        t = QTimer(self)
        t.timeout.connect(self.update)
        t.start(16)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        r = self.width() * 0.3 * (1 + 0.06 * math.sin(time.monotonic() * 2.4))
        glow = QRadialGradient(c, self.width() / 2)
        glow.setColorAt(0, QColor(139, 124, 255, 110))
        glow.setColorAt(1, QColor(139, 124, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, self.width() / 2, self.height() / 2)
        g = QConicalGradient(c, (time.monotonic() * 90) % 360)
        g.setColorAt(0, QColor(139, 124, 255))
        g.setColorAt(0.5, QColor(94, 230, 208))
        g.setColorAt(1, QColor(139, 124, 255))
        p.setBrush(g)
        p.drawEllipse(c, r, r)
        hl = QRadialGradient(QPointF(c.x() - r * 0.35, c.y() - r * 0.4), r)
        hl.setColorAt(0, QColor(255, 255, 255, 170))
        hl.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(hl)
        p.drawEllipse(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r))


def _hint(text: str, name: str = "hint") -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


class ModelBox(QWidget):
    """A model field you can type in, or fill from the provider's own list."""

    listed = Signal(list, str)

    def __init__(self, text: str, ask):
        super().__init__()
        self._ask = ask            # () -> (provider, key, base url)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.box = QComboBox()
        self.box.setEditable(True)
        self.box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.box.setCurrentText(text)
        self.button = QPushButton("Show models")
        self.button.setObjectName("link")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self._load)
        self.listed.connect(self._show)
        lay.addWidget(self.box, 1)
        lay.addWidget(self.button)

    def text(self) -> str:
        return self.box.currentText().strip()

    def set_placeholder(self, text: str) -> None:
        self.box.lineEdit().setPlaceholderText(text)

    def _load(self) -> None:
        self.button.setEnabled(False)
        self.button.setText("Loading…")
        args = self._ask()

        def run():
            try:
                self.listed.emit(list_models(*args), "")
            except Exception as e:
                self.listed.emit([], str(e))
        threading.Thread(target=run, daemon=True).start()

    def _show(self, models: list, error: str) -> None:
        self.button.setEnabled(True)
        self.button.setText("Show models")
        self.button.setToolTip(error)
        if not models:
            self.window().show_status(error or "The server lists no models.", ok=False)
            return
        current = self.text()
        self.box.clear()
        self.box.addItems(models)
        self.box.setCurrentText(current)
        self.window().show_status(f"{len(models)} models. Pick one that accepts images.")
        self.box.showPopup()


class SetupWizard(QDialog):
    tested = Signal(bool, str)

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self._before = asdict(cfg)       # put back if the user leaves without a working model
        self.setWindowTitle("Set up Drift")
        self.setStyleSheet(QSS)
        self.setMinimumWidth(600)
        self.tested.connect(self._on_tested)
        root = QVBoxLayout(self)
        root.setContentsMargins(30, 26, 30, 22)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.addWidget(Orb())
        titles = QVBoxLayout()
        t = QLabel("Welcome to Drift")
        t.setObjectName("title")
        s = QLabel("Connect a model once. Then click the island at the top of your screen and just talk.")
        s.setObjectName("sub")
        s.setWordWrap(True)
        titles.addWidget(t)
        titles.addWidget(s)
        head.addLayout(titles, 1)
        root.addLayout(head)

        tabs = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.tabs = []
        for i, label in enumerate(["Claude Code CLI\nno key, uses your login",
                                   "API key\nAnthropic, OpenAI, Gemini…",
                                   "Local model\nOllama, LM Studio"]):
            b = QPushButton(label)
            b.setObjectName("tab")
            b.setCheckable(True)
            self.group.addButton(b, i)
            tabs.addWidget(b)
            self.tabs.append(b)
        root.addLayout(tabs)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._page_cli())
        self.stack.addWidget(self._page_api())
        self.stack.addWidget(self._page_local())
        root.addWidget(self.stack)
        self.group.idClicked.connect(self.stack.setCurrentIndex)

        self.autostart = QCheckBox("Start Drift when Windows starts, so the island is always there")
        self.autostart.setChecked(True if not cfg.setup_done else startup.is_enabled())
        root.addWidget(self.autostart)

        self.status = _hint("")
        root.addWidget(self.status)
        bottom = QHBoxLayout()
        later = QPushButton("Later")
        later.setObjectName("ghost")
        later.clicked.connect(self.reject)
        bottom.addWidget(later)
        bottom.addStretch(1)
        self.go = QPushButton("Test and start")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self._test)
        bottom.addWidget(self.go)
        root.addLayout(bottom)

        start = 0
        if cfg.provider in API_PROVIDERS:
            start = 1
        elif cfg.provider in LOCAL_PROVIDERS:
            start = 2
        elif not find_claude(cfg.claude_path):
            start = 1 if any(os.environ.get(PROVIDERS[p][3]) for p in API_PROVIDERS) else 0
        self.tabs[start].setChecked(True)
        self.stack.setCurrentIndex(start)

    # ---------------------------------------------------------------- pages
    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        return card, lay

    def _page_cli(self) -> QWidget:
        card, lay = self._card()
        exe = find_claude(self.cfg.claude_path)
        if exe:
            lay.addWidget(_hint(f"✓  Found Claude Code at {exe}", "ok"))
            lay.addWidget(_hint("Drift runs it in the background with your Claude login. No API key needed. "
                                "If you haven't signed in yet, run  claude  once in a terminal."))
        else:
            lay.addWidget(_hint("✕  Claude Code isn't installed (or not on PATH).", "bad"))
            lay.addWidget(_hint("Install it, open a new terminal, run  claude  once to sign in, then come back "
                                "here. Or pick API key / Local model above."))
            link = QPushButton("Get Claude Code →")
            link.setObjectName("link")
            link.setCursor(Qt.CursorShape.PointingHandCursor)
            link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://claude.com/claude-code")))
            lay.addWidget(link, alignment=Qt.AlignmentFlag.AlignLeft)
        form = QFormLayout()
        self.cli_model = QComboBox()
        self.cli_model.addItems(["opus", "sonnet", "haiku", "fable"])
        if self.cfg.provider == "claude-cli" and self.cfg.model:
            self.cli_model.setCurrentText(self.cfg.model)
        form.addRow("Model", self.cli_model)
        self.cli_path = QLineEdit(self.cfg.claude_path)
        self.cli_path.setPlaceholderText("found automatically")
        form.addRow("Path", self.cli_path)
        lay.addLayout(form)
        return card

    def _page_api(self) -> QWidget:
        card, lay = self._card()
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.api_prov = QComboBox()
        self.api_prov.addItems([PROVIDERS[p][0] for p in API_PROVIDERS])
        if self.cfg.provider in API_PROVIDERS:
            self.api_prov.setCurrentIndex(API_PROVIDERS.index(self.cfg.provider))
        form.addRow("Provider", self.api_prov)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API key", self.api_key)
        self.api_model = ModelBox(self.cfg.model if self.cfg.provider in API_PROVIDERS else "", lambda: (
            API_PROVIDERS[self.api_prov.currentIndex()], self.api_key.text().strip(), self.api_url.text().strip()
            if API_PROVIDERS[self.api_prov.currentIndex()] == "openai-compatible" else ""))
        form.addRow("Model", self.api_model)
        self.api_url = QLineEdit(self.cfg.base_url if self.cfg.provider == "openai-compatible" else "")
        self.api_url.setPlaceholderText("https://your-server/v1")
        form.addRow("Base URL", self.api_url)
        lay.addLayout(form)
        self.api_note = _hint("")
        lay.addWidget(self.api_note)
        self.api_prov.currentIndexChanged.connect(self._refresh_api)
        self._refresh_api()
        return card

    def _refresh_api(self) -> None:
        p = API_PROVIDERS[self.api_prov.currentIndex()]
        _, dmodel, _, env, _ = PROVIDERS[p]
        have = bool(os.environ.get(env))
        self.api_key.setPlaceholderText("already set (leave empty to keep)" if have else f"paste your {env}")
        self.api_model.set_placeholder(f"default: {dmodel}" if dmodel else "any model that accepts images")
        self.api_model.button.setVisible(p != "anthropic")
        self.api_url.setEnabled(p == "openai-compatible")
        self.api_note.setText(f"Your key is saved as {env} in {envfile.env_path()}. That file is in .gitignore "
                              "and never leaves your PC, except to the provider itself.")

    def _page_local(self) -> QWidget:
        card, lay = self._card()
        form = QFormLayout()
        self.loc_prov = QComboBox()
        self.loc_prov.addItems([PROVIDERS[p][0] for p in LOCAL_PROVIDERS])
        if self.cfg.provider in LOCAL_PROVIDERS:
            self.loc_prov.setCurrentIndex(LOCAL_PROVIDERS.index(self.cfg.provider))
        form.addRow("Server", self.loc_prov)
        self.loc_model = ModelBox(self.cfg.model if self.cfg.provider in LOCAL_PROVIDERS else "", lambda: (
            LOCAL_PROVIDERS[self.loc_prov.currentIndex()], None, self.loc_url.text().strip()))
        self.loc_model.set_placeholder("e.g. qwen2.5vl")
        form.addRow("Model", self.loc_model)
        self.loc_url = QLineEdit(self.cfg.base_url if self.cfg.provider in LOCAL_PROVIDERS else "")
        form.addRow("Base URL", self.loc_url)
        lay.addLayout(form)
        lay.addWidget(_hint("Screenshots never leave your PC. Small local models miss small buttons more often; "
                            "a vision model of 7B or more works best."))
        self.loc_prov.currentIndexChanged.connect(
            lambda i: self.loc_url.setPlaceholderText(PROVIDERS[LOCAL_PROVIDERS[i]][2]))
        self.loc_url.setPlaceholderText(PROVIDERS[LOCAL_PROVIDERS[self.loc_prov.currentIndex()]][2])
        return card

    # ---------------------------------------------------------------- test & save
    def _apply(self) -> str | None:
        """Copy the form into cfg (and .env). Returns an error message or None."""
        page = self.stack.currentIndex()
        c = self.cfg
        if page == 0:
            c.provider, c.model, c.base_url = "claude-cli", self.cli_model.currentText(), ""
            c.claude_path = self.cli_path.text().strip()
            if not find_claude(c.claude_path):
                return "Claude Code wasn't found. Install it, or choose another option."
        elif page == 1:
            p = API_PROVIDERS[self.api_prov.currentIndex()]
            env = PROVIDERS[p][3]
            key = self.api_key.text().strip()
            if key:
                if envfile.set_in_windows(env) and os.environ[env] != key:
                    return f"{env} is set in Windows' environment variables, which come first. Change it there."
                envfile.set_value(env, key)
            elif not os.environ.get(env):
                return f"Paste your {PROVIDERS[p][0]} key first."
            c.provider, c.model = p, self.api_model.text()
            c.base_url = self.api_url.text().strip() if p == "openai-compatible" else ""
            if not c.model and not PROVIDERS[p][1]:
                return "Enter a model id that accepts images."
            if p == "openai-compatible" and not c.base_url:
                return "Enter the server's base URL."
        else:
            p = LOCAL_PROVIDERS[self.loc_prov.currentIndex()]
            c.provider, c.model, c.base_url = p, self.loc_model.text(), self.loc_url.text().strip()
            if not c.model and not PROVIDERS[p][1]:
                return "Enter the model you loaded."
        return None

    def _test(self) -> None:
        err = self._apply()
        if err:
            self.show_status(err, ok=False)
            return
        self.go.setEnabled(False)
        slow = " Claude Code can take ~10 s on its first start." if self.cfg.provider == "claude-cli" else ""
        self.show_status("Testing the model…" + slow)
        cfg = self.cfg

        def run():
            try:
                self.tested.emit(True, check(cfg, timeout=120))
            except Exception as e:
                self.tested.emit(False, str(e))
        threading.Thread(target=run, daemon=True).start()

    def _on_tested(self, ok: bool, msg: str) -> None:
        self.go.setEnabled(True)
        self.show_status(msg, ok=ok)
        if not ok:
            return
        self.cfg.setup_done = True
        self.cfg.save()
        try:
            startup.set_enabled(self.autostart.isChecked())
        except Exception:
            pass
        QTimer.singleShot(700, self.accept)

    def reject(self) -> None:
        for k, v in self._before.items():
            setattr(self.cfg, k, v)
        super().reject()

    def show_status(self, text: str, ok: bool | None = None) -> None:
        self.status.setObjectName({True: "ok", False: "bad", None: "hint"}[ok])
        self.status.setStyleSheet("")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)


def run_setup(cfg: Config) -> bool:
    dlg = SetupWizard(cfg)
    dlg.raise_()
    dlg.activateWindow()
    return dlg.exec() == QDialog.DialogCode.Accepted
