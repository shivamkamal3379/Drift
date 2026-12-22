""".env support: API keys and overrides live in a .env file that is never committed.

Drift reads, in order (earlier wins, and real environment variables win over both):
  1. <Drift folder>\\.env        (next to pyproject.toml, for a git checkout)
  2. %USERPROFILE%\\.drift\\.env
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .config import HOME

REPO_ROOT = Path(__file__).resolve().parents[1]
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


_ours: set[str] = set()       # variables whose value came from a .env file


def set_in_windows(key: str) -> bool:
    """True if the variable comes from Windows itself, which wins over anything Drift saves."""
    return bool(os.environ.get(key)) and key not in _ours


def env_path() -> Path:
    """Where Drift writes keys: the checkout's .env, or ~/.drift/.env for a pip install."""
    if (REPO_ROOT / "pyproject.toml").exists() and os.access(REPO_ROOT, os.W_OK):
        return REPO_ROOT / ".env"
    return HOME / ".env"


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        else:
            val = val.split(" #", 1)[0].strip()
        out[key] = val
    return out


def load() -> list[Path]:
    """Load .env files into os.environ without overriding variables that are already set."""
    loaded = []
    for path in (REPO_ROOT / ".env", HOME / ".env"):
        try:
            values = parse(path.read_text(encoding="utf-8-sig"))
        except OSError:
            continue
        for k, v in values.items():
            if v and not os.environ.get(k):
                os.environ[k] = v
                _ours.add(k)
        loaded.append(path)
    return loaded


def set_value(key: str, value: str, path: Path | None = None) -> Path:
    """Add or replace KEY=value in the .env file, keeping everything else."""
    path = path or env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else [
        "# Drift settings. This file is in .gitignore: never commit it."]
    new = f"{key}={value}"
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m and m.group(1) == key and not line.lstrip().startswith("#"):
            lines[i] = new
            break
    else:
        lines.append(new)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value
    _ours.add(key)
    return path
