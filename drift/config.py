"""Settings, paths and logging."""
from __future__ import annotations

import json
import logging
import os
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
    voice_pause_seconds: float = 1.8
    typing_delay_ms: int = 12
    settle_seconds: float = 0.7
    claude_path: str = ""               # empty = find `claude` on PATH
    instant_commands: bool = True
    setup_done: bool = False            # the first-run setup window was completed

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
                setattr(cfg, attr, os.environ[env].strip())
        return cfg

    def save(self) -> None:
        HOME.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def setup_logging() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_FILE, level=logging.INFO, encoding="utf-8",
        format="%(asctime)s %(levelname)s %(threadName)s: %(message)s")


def append_history(entry: dict) -> None:
    try:
        with HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
