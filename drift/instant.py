"""Instant commands: common requests that run in milliseconds with no model call."""
from __future__ import annotations

import re
import time
from urllib.parse import quote_plus

from . import apps, winput

KEY_PHRASES = {
    "new tab": "ctrl+t", "close tab": "ctrl+w", "next tab": "ctrl+tab",
    "previous tab": "ctrl+shift+tab", "prev tab": "ctrl+shift+tab", "reopen tab": "ctrl+shift+t",
    "go back": "alt+left", "back": "alt+left", "go forward": "alt+right", "forward": "alt+right",
    "refresh": "f5", "reload": "f5", "zoom in": "ctrl+plus", "zoom out": "ctrl+minus",
    "reset zoom": "ctrl+0", "copy": "ctrl+c", "paste": "ctrl+v", "cut": "ctrl+x",
    "undo": "ctrl+z", "redo": "ctrl+y", "select all": "ctrl+a", "save": "ctrl+s",
    "find": "ctrl+f", "minimize": "win+down", "maximize": "win+up", "show desktop": "win+d",
    "switch window": "alt+tab", "next window": "alt+tab", "page down": "pagedown",
    "page up": "pageup", "go to top": "ctrl+home", "go to bottom": "ctrl+end",
    "top": "ctrl+home", "bottom": "ctrl+end", "task view": "win+tab",
    "snip": "win+shift+s", "take a screenshot": "win+shift+s", "lock": "win+l",
    "mute": "mute", "unmute": "mute", "volume up": "volumeup", "volume down": "volumedown",
    "play": "playpause", "pause": "playpause", "next song": "nexttrack",
    "close window": "alt+f4",
}
RISKY_KEYS = {"alt+f4", "win+l"}
REPEAT = {"volumeup": 5, "volumedown": 5}      # one press is only 2%

_SCROLL = re.compile(r"^(?:please\s+)?scroll\s+(down|up|left|right)(?:\s+(a lot|a little|a bit|more|\d+))?$")
_PRESS = re.compile(r"^(?:press|hit)\s+(.+)$")
_TYPE = re.compile(r"^type\s+(.+)$", re.S | re.I)
_QUOTED = re.compile(r"^([\"'“‘])(.+)([\"'”’])$", re.S)
# "type a thank you email to Rahul" describes the text; only the model can write it
_DESCRIBED = re.compile(r"^(?:a|an|the|my|me|some|something|this|that|it|out|up|in|your)\b"
                        r"|\b(?:in|into|to|for|about|on|saying)\b", re.I)
_OPEN = re.compile(r"^(?:open|launch|start)\s+(.+)$")
_KHOLO = re.compile(r"^(.+?)\s+(?:kholo|khol\s*do|open\s+kar(?:o|\s*do))$")      # "youtube kholo"
_SEARCH_ON = re.compile(r"^(?:please\s+)?(?:(?:open|go to)\s+(youtube|google|amazon|github|wikipedia|maps|google maps)"
                        r"\s+and\s+)?(?:search(?:\s+(?:for|up))?|look\s+(?:for|up))\s+(.+?)"
                        r"(?:\s+(?:on|in)\s+(youtube|google|amazon|github|wikipedia|maps|google maps))?$", re.I)
_SEARCH_SITE = re.compile(r"^(?:please\s+)?search\s+(youtube|google|amazon|github|wikipedia|google maps)"
                          r"\s+for\s+(.+)$", re.I)
SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query=", "google": "https://www.google.com/search?q=",
    "amazon": "https://www.amazon.com/s?k=", "github": "https://github.com/search?q=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
    "maps": "https://www.google.com/maps/search/", "google maps": "https://www.google.com/maps/search/",
}
_MULTI_STEP = re.compile(r"\b(and|then|after that|aur|phir)\b|,", re.I)
_URL = re.compile(r"^(https?://\S+|[\w-]+(\.[\w-]+)*\.[a-z]{2,}(/\S*)?|\d{1,3}(\.\d{1,3}){3}(/\S*)?)$")
_FILE = re.compile(r"^[^/]+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|md|rtf|png|jpe?g|gif|webp|svg|heic|mp3|wav|m4a|mp4|mkv|mov|avi|"
                   r"zip|rar|7z|iso|exe|msi|bat|cmd|ps1|py|ipynb|js|ts|json|xml|ya?ml|html?|css|log|ini|dll|psd)$")

SCROLL_AGAIN_SECONDS = 60
_last_scroll: tuple[float, dict] | None = None


def _search(site: str, query: str) -> dict:
    site = site.lower()
    name = {"youtube": "YouTube", "github": "GitHub"}.get(site, site.title())
    return {"do": "open", "target": SEARCH_URLS[site] + quote_plus(query), "label": f"search {name} for {query}"}


def parse(text: str) -> list[dict] | None:
    """Return a list of actions for an instant command, or None to ask the model."""
    global _last_scroll
    raw = text.strip()
    t = raw.lower().rstrip(".!").strip()
    if not t:
        return None
    last, _last_scroll = _last_scroll, None      # "again" only means the scroll right before it
    if t in ("again", "more", "a little more", "keep going", "scroll more"):
        if not last or time.monotonic() - last[0] > SCROLL_AGAIN_SECONDS:
            return None
        _last_scroll = (time.monotonic(), last[1])
        return [dict(last[1])]
    if t in KEY_PHRASES:
        keys = KEY_PHRASES[t]
        return [{"do": "key", "keys": keys, "label": t, "risky": keys in RISKY_KEYS, "times": REPEAT.get(keys, 1)}]
    m = _SCROLL.match(t)
    if m:
        direction, amt = m.group(1), m.group(2)
        n = {"a lot": 15, "a little": 2, "a bit": 2, "more": 8}.get(amt or "", None)
        if n is None:
            n = int(amt) if amt and amt.isdigit() else 5
        signed = -n if direction in ("down", "right") else n
        act = {"do": "scroll", "here": True, "amount": signed,
               "horizontal": direction in ("left", "right"), "label": f"scroll {direction}"}
        _last_scroll = (time.monotonic(), act)
        return [dict(act)]
    m = _PRESS.match(t)
    if m:
        keys = m.group(1).replace(" plus ", "+").replace(" ", "")
        keys = keys.replace("control", "ctrl")
        try:
            winput.parse_combo(keys)
        except ValueError:
            return None                  # "press the submit button"
        return [{"do": "key", "keys": keys, "label": f"press {keys}"}]
    m = _TYPE.match(raw)
    if m and len(m.group(1)) < 500:
        quoted = _QUOTED.match(m.group(1))
        if quoted:
            return [{"do": "type", "text": quoted.group(2)}]
        return None if _DESCRIBED.search(m.group(1)) else [{"do": "type", "text": m.group(1)}]
    m = _SEARCH_SITE.match(raw.rstrip(".!").strip())
    if m and not _MULTI_STEP.search(m.group(2)):
        return [_search(m.group(1), m.group(2))]
    m = _SEARCH_ON.match(raw.rstrip(".!").strip())
    if m and (m.group(1) or m.group(3)) and not _MULTI_STEP.search(m.group(2)):
        return [_search(m.group(3) or m.group(1), m.group(2))]
    m = _OPEN.match(t) or _KHOLO.match(t)
    if m:
        target = m.group(1).strip()
        if _URL.match(target) and not _FILE.match(target):
            url = target if target.startswith("http") else "https://" + target
            return [{"do": "open", "target": url}]
        if not _MULTI_STEP.search(target) and apps.resolve(target):
            return [{"do": "open", "target": target}]
    return None
