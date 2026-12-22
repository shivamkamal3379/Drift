"""Settings, paths and logging."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import threading
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

HOME = Path.home() / ".drift"
CONFIG_FILE = HOME / "config.json"
HISTORY_FILE = HOME / "history.jsonl"
LOG_FILE = HOME / "drift.log"
WORK_DIR = HOME / "work"

MODES = ("drive", "dry-run", "guide")
MODE_LABELS = {"drive": "Drive", "dry-run": "Dry run", "guide": "Guide"}
EFFORTS = ("", "low", "medium", "high")


@dataclass
class Config:
    mode: str = "drive"                 # drive | dry-run | guide
    provider: str = "claude-cli"        # see drift/providers/__init__.py
    model: str = ""                     # empty = the provider's default
    effort: str = "low"                 # Claude only; low keeps each step quick
    base_url: str = ""                  # OpenAI-compatible servers only
    max_steps: int = 25
    confirm_risky: bool = True
    hotkey: str = "ctrl+space"
    voice_hotkey: str = "ctrl+shift+space"
    click_to_talk: bool = True          # clicking the island starts dictation
    voice_autosend: bool = True
    voice_live: bool = True             # one click listens on, request after request, until the next click
    voice_pause: float = 0.8            # silence after a finished sentence before it is sent
    voice_engine: str = "local"         # local = Whisper on this PC | windows = Win+H voice typing
    voice_languages: str = ""           # e.g. "en, hi"; empty = detect any language
    reply_language: str = "English"     # what Drift answers in, whatever you speak; empty = your language
    typing_delay_ms: int = 12
    settle_max: float = 1.6             # longest wait for the screen to stop changing after a step
    claude_path: str = ""               # empty = find `claude` on PATH
    instant_commands: bool = True
    hide_in_fullscreen: bool = True     # the island steps aside for videos, games and slides
    setup_done: bool = False            # the first-run setup window was completed

    def __post_init__(self) -> None:
        self._overrides: dict[str, tuple[str, str]] = {}   # attr -> (from env, from file)

    @classmethod
    def load(cls) -> "Config":
        HOME.mkdir(parents=True, exist_ok=True)
        from . import envfile
        envfile.load()
        cfg = cls()
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                names = {f.name for f in fields(cls)}
                for k, v in data.items():
                    if k in names:
                        setattr(cfg, k, v)
                if "setup_done" not in data:   # config from before the setup window existed
                    cfg.setup_done = True
            except Exception:
                logging.exception("bad config file, using defaults")
        if cfg.mode not in MODES:
            cfg.mode = "drive"
        cfg.save()
        # optional overrides from the environment or .env (not written back)
        for env, attr in (("DRIFT_PROVIDER", "provider"), ("DRIFT_MODEL", "model"),
                          ("DRIFT_BASE_URL", "base_url")):
            if os.environ.get(env):
                value = os.environ[env].strip()
                cfg._overrides[attr] = (value, getattr(cfg, attr))
                setattr(cfg, attr, value)
        return cfg

    def save(self) -> None:
        HOME.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        for attr, (env_value, file_value) in self._overrides.items():
            if data[attr] == env_value:      # still the override, so keep what the file had
                data[attr] = file_value
        tmp = CONFIG_FILE.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            for attempt in range(5):         # another Drift or a virus scanner may hold the file for a moment
                try:
                    os.replace(tmp, CONFIG_FILE)
                    return
                except PermissionError:
                    time.sleep(0.02 * (attempt + 1))
            logging.warning("settings file is in use, not saved")
        except OSError:
            logging.exception("could not save settings")
        finally:
            tmp.unlink(missing_ok=True)


def setup_logging() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(threadName)s: %(message)s")


def append_history(entry: dict) -> None:
    try:
        with HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
