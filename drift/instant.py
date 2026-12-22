"""Instant commands: common requests that run in milliseconds with no model call."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from . import apps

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
_TYPE = re.compile(r"^type\s+(.+)$", re.S)
_OPEN = re.compile(r"^(?:open|launch|start)\s+(.+)$")
_KHOLO = re.compile(r"^(.+?)\s+(?:kholo|khol\s*do|open\s+kar(?:o|\s*do))$")      # "youtube kholo"
_SEARCH_ON = re.compile(r"^(?:please\s+)?(?:(?:open|go to)\s+(youtube|google|amazon|github|wikipedia|maps|google maps)"
                        r"\s+and\s+)?(?:search|look)(?:\s+(?:for|up))?\s+(.+?)"
                        r"(?:\s+(?:on|in)\s+(youtube|google|amazon|github|wikipedia|maps|google maps))?$", re.I)
SEARCH_URLS = {
    "youtube": "https://www.youtube.com/results?search_query=", "google": "https://www.google.com/search?q=",
    "amazon": "https://www.amazon.com/s?k=", "github": "https://github.com/search?q=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=",
    "maps": "https://www.google.com/maps/search/", "google maps": "https://www.google.com/maps/search/",
}
_MULTI_STEP = re.compile(r"\b(and|then|after that|aur|phir)\b|,", re.I)
_URL = re.compile(r"^(https?://\S+|[\w-]+(\.[\w-]+)+(/\S*)?)$")

_last_scroll: dict | None = None


def parse(text: str) -> list[dict] | None:
    """Return a list of actions for an instant command, or None to ask the model."""
    global _last_scroll
    raw = text.strip()
    t = raw.lower().rstrip(".!").strip()
    if not t:
        return None
    if t in ("again", "more", "a little more", "keep going", "scroll more") and _last_scroll:
        return [dict(_last_scroll)]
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
        _last_scroll = act
        return [act]
    m = _PRESS.match(t)
    if m:
        keys = m.group(1).replace(" plus ", "+").replace(" ", "")
        keys = keys.replace("control", "ctrl")
        return [{"do": "key", "keys": keys, "label": f"press {keys}"}]
    m = _TYPE.match(raw.strip())
    if m and len(m.group(1)) < 500:
        return [{"do": "type", "text": m.group(1)}]
    m = _SEARCH_ON.match(raw.rstrip(".!").strip())
    if m and (m.group(1) or m.group(3)) and not _MULTI_STEP.search(m.group(2)):
        site = (m.group(3) or m.group(1)).lower()
        return [{"do": "open", "target": SEARCH_URLS[site] + quote_plus(m.group(2)),
                 "label": f"search {site.title() if site != 'youtube' else 'YouTube'} for {m.group(2)}"}]
    m = _OPEN.match(t) or _KHOLO.match(t)
    if m:
        target = m.group(1).strip()
        if _URL.match(target):
            url = target if target.startswith("http") else "https://" + target
            return [{"do": "open", "target": url}]
        if not _MULTI_STEP.search(target) and apps.resolve(target):
            return [{"do": "open", "target": target}]
    return None
