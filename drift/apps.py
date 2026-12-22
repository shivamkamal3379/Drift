"""Finds installed apps, folders and well-known sites by name, so "open spotify"
launches at once instead of typing into Start search and hoping."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading

from .config import HOME

log = logging.getLogger("drift.apps")
CACHE = HOME / "apps.json"
CREATE_NO_WINDOW = 0x08000000

ALIASES = {
    "chrome": "google chrome", "edge": "microsoft edge", "vs code": "visual studio code",
    "vscode": "visual studio code", "code": "visual studio code", "calc": "calculator",
    "explorer": "file explorer", "files": "file explorer", "file manager": "file explorer",
    "cmd": "command prompt", "windows terminal": "terminal", "ms paint": "paint", "mspaint": "paint",
    "powerpoint": "powerpoint", "ppt": "powerpoint", "ms word": "word", "ms excel": "excel",
    "teams": "microsoft teams", "store": "microsoft store", "windows settings": "settings",
}
BUILT_IN = {        # on every Windows PC, so they work before the app list has loaded
    "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe", "settings": "ms-settings:",
    "file explorer": "explorer.exe", "command prompt": "cmd.exe", "task manager": "taskmgr.exe",
    "control panel": "control.exe",
}
FOLDERS = {
    "downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
    "pictures": "shell:My Pictures", "photos folder": "shell:My Pictures", "videos": "shell:My Video",
    "music folder": "shell:My Music", "recycle bin": "shell:RecycleBinFolder", "this pc": "shell:MyComputerFolder",
}
SITES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "whatsapp": "https://web.whatsapp.com", "whatsapp web": "https://web.whatsapp.com",
    "github": "https://github.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com", "google maps": "https://maps.google.com", "maps": "https://maps.google.com",
    "google drive": "https://drive.google.com", "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com", "google calendar": "https://calendar.google.com",
    "instagram": "https://www.instagram.com", "linkedin": "https://www.linkedin.com", "x": "https://x.com",
    "twitter": "https://x.com", "facebook": "https://www.facebook.com", "reddit": "https://www.reddit.com",
    "amazon": "https://www.amazon.com", "netflix": "https://www.netflix.com", "wikipedia": "https://www.wikipedia.org",
    "spotify": "https://open.spotify.com",
}
_SKIP = re.compile(r"\b(uninstall|readme|help|documentation|website|release notes|manual)\b", re.I)

_index: dict[str, tuple[str, str]] = {}     # lowercase name -> (display name, AppID)
_lock = threading.Lock()


def _set(items: list[dict]) -> None:
    new = {}
    for it in items:
        name, app_id = str(it.get("Name") or "").strip(), str(it.get("AppID") or "").strip()
        if name and app_id and not _SKIP.search(name):
            new.setdefault(name.lower(), (name, app_id))
    with _lock:
        _index.clear()
        _index.update(new)


def load_async() -> None:
    """Use the cached list at once, then refresh it in the background."""
    def run():
        try:
            _set(json.loads(CACHE.read_text(encoding="utf-8")))
        except (OSError, ValueError, AttributeError):
            pass
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; ConvertTo-Json -Compress @(Get-StartApps)"],
                capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW).stdout.decode("utf-8", "replace")
            items = json.loads(out)
            _set(items)
            CACHE.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            log.info("found %d apps", len(_index))
        except Exception as e:
            log.warning("could not list apps: %s", e)
    threading.Thread(target=run, daemon=True, name="apps").start()


def find_app(query: str) -> tuple[str, str] | None:
    """Best installed app for a spoken name, or None when unsure."""
    q = re.sub(r"\s+", " ", query.lower().strip(" .!\"'"))
    q = re.sub(r"^(?:the|my)\s+|\s+app(?:lication)?$", "", q)
    if not q:
        return None
    with _lock:
        items = dict(_index)
    for cand in (q, ALIASES.get(q, "")):
        if cand in items:
            return items[cand]
    q = ALIASES.get(q, q)
    words = q.split()
    best = None
    for name, entry in items.items():
        nw = re.findall(r"[\w+#.]+", name)
        if name.startswith(q + " "):
            score = 80
        elif all(w in nw for w in words):
            score = 60
        else:
            continue
        score -= len(nw)
        if best is None or score > best[0]:
            best = (score, entry)
    return best[1] if best else None


def resolve(target: str) -> tuple[str, str] | None:
    """-> (kind, launch target), kind being "app", "folder" or "site"; None if unknown."""
    q = re.sub(r"\s+", " ", target.lower().strip(" .!\"'"))
    q = re.sub(r"^(?:the|my)\s+", "", q)
    folder = FOLDERS.get(re.sub(r"\s+folder$", "", q)) or FOLDERS.get(q)
    if folder:
        return "folder", folder
    app = find_app(q)
    if app:
        return "app", "shell:AppsFolder\\" + app[1]
    built_in = BUILT_IN.get(ALIASES.get(q, q))
    if built_in:
        return "app", built_in
    if q in SITES:
        return "site", SITES[q]
    return None


def launch(path: str) -> None:
    os.startfile(path)
