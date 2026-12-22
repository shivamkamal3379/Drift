"""Hands out model sessions, keeping one Claude CLI process warm ahead of time."""
from __future__ import annotations

import logging
import threading
import time

from .config import WORK_DIR, Config
from .prompts import system_prompt
from .providers import BrainError, Session, make_session  # noqa: F401  (re-export)

log = logging.getLogger("drift.brain")


MAX_SPARE_AGE = 3600


def _usable(s: Session | None) -> bool:
    return bool(s and s.alive() and time.monotonic() - getattr(s, "started", 0) < MAX_SPARE_AGE)


class Brain:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._spare: Session | None = None
        self._spare_key = None
        self._lock = threading.Lock()
        self._closed = False

    def _key(self):
        c = self.cfg
        return (c.provider, c.model, c.effort, c.claude_path, c.base_url, c.reply_language)

    def _new(self) -> Session:
        return make_session(self.cfg, system_prompt(self.cfg.reply_language), WORK_DIR)

    def prewarm(self) -> None:
        """Start the slow Claude CLI ahead of time; API providers need no warm-up."""
        if self.cfg.provider != "claude-cli" or self._closed:
            return

        def _start():
            with self._lock:
                if self._closed:
                    return
                if _usable(self._spare) and self._spare_key == self._key():
                    return
                if self._spare:
                    self._spare.kill()
                try:
                    self._spare = self._new()
                    self._spare_key = self._key()
                except Exception as e:
                    log.warning("prewarm failed: %s", e)
                    self._spare = None
        threading.Thread(target=_start, daemon=True, name="prewarm").start()

    def take(self) -> Session:
        with self._lock:
            s, key, self._spare = self._spare, self._spare_key, None
        if _usable(s) and key == self._key():
            return s
        if s:
            s.kill()
        return self._new()

    def fresh(self) -> Session:
        """A brand new session, for picking up a task after the old one died."""
        return self._new()

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            if self._spare:
                self._spare.kill()
                self._spare = None
