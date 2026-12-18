"""Action schema and parsing of model output.

Models reply with a JSON object: {"thought": str, "actions": [ {...}, ... ]}.
Coordinates are in the screenshot space the model was shown; the agent scales
them back to real screen pixels.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

VALID_TYPES = {
    "click", "double_click", "right_click", "move", "drag", "type",
    "key", "scroll", "wait", "ask", "done",
}


class ActionParseError(ValueError):
    pass


@dataclass
class Action:
    type: str
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    text: str | None = None
    keys: list[str] = field(default_factory=list)
    amount: int = 0          # scroll clicks; positive = down
    seconds: float = 0.0
    risky: bool = False
    message: str | None = None  # for done / ask

    def describe(self) -> str:
        t = self.type
        if t in {"click", "double_click", "right_click", "move"}:
            return f"{t}({self.x},{self.y})"
        if t == "drag":
            return f"drag({self.x},{self.y}->{self.x2},{self.y2})"
        if t == "type":
            shown = (self.text or "")
            shown = shown if len(shown) <= 40 else shown[:37] + "..."
            return f"type({shown!r})"
        if t == "key":
            return "key(" + "+".join(self.keys) + ")"
        if t == "scroll":
            return f"scroll({self.amount})"
        if t == "wait":
            return f"wait({self.seconds}s)"
        return f"{t}({self.message or ''})"


@dataclass
class Decision:
    thought: str
    actions: list[Action]


def _extract_json(raw: str) -> Any:
    raw = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    else:
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            raise ActionParseError("no JSON object found in model output")
        raw = raw[start : end + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ActionParseError(f"invalid JSON: {e}") from e


def _int(v: Any, name: str) -> int:
    try:
        return int(round(float(v)))
    except (TypeError, ValueError) as e:
        raise ActionParseError(f"{name} must be a number, got {v!r}") from e


def _one(d: dict[str, Any]) -> Action:
    t = str(d.get("type", "")).strip().lower()
    if t not in VALID_TYPES:
        raise ActionParseError(f"unknown action type {t!r}")
    a = Action(type=t, risky=bool(d.get("risky", False)))
    if t in {"click", "double_click", "right_click", "move", "drag"}:
        a.x, a.y = _int(d.get("x"), "x"), _int(d.get("y"), "y")
    if t == "drag":
        a.x2, a.y2 = _int(d.get("x2"), "x2"), _int(d.get("y2"), "y2")
    if t == "type":
        if not isinstance(d.get("text"), str):
            raise ActionParseError("type action needs string 'text'")
        a.text = d["text"]
    if t == "key":
        keys = d.get("keys")
        if isinstance(keys, str):
            keys = [k.strip() for k in keys.split("+")]
        if not keys or not all(isinstance(k, str) for k in keys):
            raise ActionParseError("key action needs 'keys' list, e.g. [\"ctrl\",\"l\"]")
        a.keys = [k.lower() for k in keys]
    if t == "scroll":
        a.amount = _int(d.get("amount", 0), "amount")
        if d.get("x") is not None and d.get("y") is not None:
            a.x, a.y = _int(d["x"], "x"), _int(d["y"], "y")
    if t == "wait":
        a.seconds = min(max(float(d.get("seconds", 1)), 0.0), 10.0)
    if t in {"done", "ask"}:
        a.message = str(d.get("message", ""))
    return a


def parse_decision(raw: str) -> Decision:
    data = _extract_json(raw)
    if not isinstance(data, dict):
        raise ActionParseError("top-level JSON must be an object")
    items = data.get("actions")
    if items is None and "type" in data:  # tolerate a bare single action
        items = [data]
    if not isinstance(items, list) or not items:
        raise ActionParseError("'actions' must be a non-empty list")
    actions = [_one(i) for i in items if isinstance(i, dict)]
    if not actions:
        raise ActionParseError("no valid actions")
    # Terminal actions end the batch: anything after done/ask is dropped.
    for i, a in enumerate(actions):
        if a.type in {"done", "ask"}:
            actions = actions[: i + 1]
            break
    return Decision(thought=str(data.get("thought", "")), actions=actions)
