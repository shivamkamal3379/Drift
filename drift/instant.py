"""Instant commands: common requests that run in milliseconds with no model call."""
from __future__ import annotations

import re

STOPWORDS = {"the", "my", "a", "an", "in", "on", "and", "from", "to", "latest", "last", "first",
             "new", "this", "that", "with", "for", "of", "at", "about", "it", "file", "folder"}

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
    "mute": "mute", "volume up": "volumeup", "volume down": "volumedown",
    "play": "playpause", "pause": "playpause", "next song": "nexttrack",
    "close window": "alt+f4",
}
RISKY_KEYS = {"alt+f4", "win+l"}

_SCROLL = re.compile(r"^(?:please\s+)?scroll\s+(down|up|left|right)(?:\s+(a lot|a little|a bit|more|\d+))?$")
_PRESS = re.compile(r"^(?:press|hit)\s+(.+)$")
_TYPE = re.compile(r"^type\s+(.+)$", re.S)
_OPEN = re.compile(r"^(?:open|launch|start)\s+(.+)$")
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
        return [{"do": "key", "keys": keys, "label": t, "risky": keys in RISKY_KEYS}]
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
    m = _OPEN.match(t)
    if m:
        target = m.group(1).strip()
        if _URL.match(target):
            url = target if target.startswith("http") else "https://" + target
            return [{"do": "open", "target": url}]
        words = target.split()
        if 1 <= len(words) <= 2 and not (set(words) & STOPWORDS):
            return [{"do": "open", "target": target}]
    return None
