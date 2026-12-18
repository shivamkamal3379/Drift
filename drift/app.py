"""Drift: talk or type, and it uses your Windows PC for you."""
from __future__ import annotations

import argparse
import ctypes
import logging
import sys
import threading
import time

from . import __version__

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _dpi_aware() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _single_instance() -> bool:
    kernel32.CreateMutexW(None, False, "Local\\DriftDesktopAgent")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def run_gui(force_setup: bool = False) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .agent import Agent
    from .brain import Brain
    from .config import Config, setup_logging
    from .hooks import InputWatcher

    setup_logging()
    if not _single_instance():
        ctypes.windll.user32.MessageBoxW(None, "Drift is already running (it's the island at the top "
                                         "of your screen).", "Drift", 0x40)
        return 0
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Drift")
    from .island import UI

    cfg = Config.load()
    logging.info("Drift %s starting, provider=%s", __version__, cfg.provider)
    ui = UI(cfg, app)
    brain = Brain(cfg)
    agent = Agent(cfg, brain, ui)
    ui.agent, ui.brain = agent, brain

    def on_hotkey(name):
        ui.post(ui.toggle, name == "voice")

    def on_esc_twice():
        if agent.busy:
            agent.request_stop("Stopped (Esc pressed twice).")
            ui.cancel_confirm()

    watcher = InputWatcher(on_hotkey, on_esc_twice, agent.on_user_key)
    watcher.start([("toggle", cfg.hotkey), ("voice", cfg.voice_hotkey)])
    if "toggle" not in watcher.registered:
        watcher.stop()
        cfg.hotkey = "ctrl+alt+space"
        watcher = InputWatcher(on_hotkey, on_esc_twice, agent.on_user_key)
        watcher.start([("toggle", cfg.hotkey), ("voice", cfg.voice_hotkey)])

    logging.info("hotkeys registered=%s failed=%s", watcher.registered, getattr(watcher, "failed", None))

    def quit_app():
        agent.request_stop("Quitting.")
        watcher.stop()
        brain.shutdown()
        ui.tray.hide()
        app.quit()
    ui.on_quit = quit_app

    hk = watcher.registered.get("toggle", "")
    tips = f"{hk.title()} to type  ·  right-click for settings" if hk else "right-click for settings"

    def setup():
        from .setup_wizard import run_setup
        ok = run_setup(cfg)
        brain.prewarm()
        if ok:
            ui.toast("You're all set. Click me and just talk.", sub=tips, secs=8)
        elif not cfg.setup_done:
            ui.toast("No model connected yet. Right-click me > Set up Drift.", sub=tips, secs=10)
    ui.on_setup = setup

    if not cfg.setup_done or force_setup:
        QTimer.singleShot(400, setup)
    else:
        brain.prewarm()
        ui.toast("Drift is ready. Click me and just talk.", sub=tips, secs=7)
    try:
        app.exec()
    finally:
        watcher.stop()
        brain.shutdown()
    return 0


# ---------------------------------------------------------------- headless

class ConsoleUI:
    """Prints what the overlay would show. Used by `drift --task`."""

    def __init__(self, auto_yes: bool):
        self.auto_yes = auto_yes
        self.t0 = time.monotonic()

    def _p(self, *a):
        print(f"[{time.monotonic() - self.t0:6.1f}s]", *a, flush=True)

    def status(self, text, working=True, step=None):
        self._p(f"step {step}:" if step else "", text)

    def fly(self, x, y, label=""):
        self._p(f"-> ({x},{y}) {label}")

    def ripple(self, x, y):
        pass

    def mark(self, x, y, label):
        self._p(f"[mark] ({x},{y}) {label}")

    def note(self, text):
        self._p("[note]", text)

    def prepare_capture(self):
        pass

    def passthrough(self, on):
        pass

    def confirm(self, q):
        if self.auto_yes:
            self._p("[confirm] auto-yes:", q)
            return True
        try:
            return input(f"{q} [y/N] ").strip().lower().startswith("y")
        except EOFError:
            return False

    def finish(self, answer, ok):
        self._p("DONE" if ok else "STOPPED", "-", answer)
        self.done = (answer, ok)
        self.ev.set()


def run_headless(args) -> int:
    from .agent import Agent
    from .brain import Brain
    from .config import Config, setup_logging
    from .hooks import InputWatcher

    setup_logging()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    cfg = Config.load()
    if args.provider:
        cfg.provider = args.provider
    if args.model:
        cfg.model = args.model
    if args.max_steps:
        cfg.max_steps = args.max_steps
    ui = ConsoleUI(args.yes)
    ui.ev = threading.Event()
    brain = Brain(cfg)
    agent = Agent(cfg, brain, ui)
    watcher = InputWatcher(lambda n: None, lambda: agent.request_stop("Stopped (Esc pressed twice)."),
                           agent.on_user_key)
    watcher.start([])
    mode = args.mode or ("dry-run" if not args.live else "drive")
    print(f"Drift {__version__} · provider={cfg.provider} model={cfg.model or 'default'} mode={mode}"
          " · Esc twice stops", flush=True)
    agent.start(args.task, mode)
    try:
        while not ui.ev.wait(0.2):
            pass
    except KeyboardInterrupt:
        agent.request_stop("Interrupted.")
        ui.ev.wait(10)
    watcher.stop()
    return 0 if getattr(ui, "done", ("", False))[1] else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="drift", description="Drift: a voice and screen agent for Windows.")
    p.add_argument("--task", help="run one task from the terminal instead of starting the tray app")
    p.add_argument("--mode", choices=["drive", "dry-run", "guide"],
                   help="with --task: default dry-run (shows the plan, acts on nothing)")
    p.add_argument("--live", action="store_true", help="with --task: act for real (same as --mode drive)")
    p.add_argument("--yes", action="store_true", help="with --task: accept risky-action prompts")
    p.add_argument("--provider", help="override the provider for this run")
    p.add_argument("--model", help="override the model for this run")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--setup", action="store_true", help="open the setup window (connect a model) on start")
    p.add_argument("--version", action="version", version=f"drift {__version__}")
    args = p.parse_args(argv)
    if args.task:
        _dpi_aware()
        return run_headless(args)
    return run_gui(force_setup=args.setup)


if __name__ == "__main__":
    sys.exit(main())
