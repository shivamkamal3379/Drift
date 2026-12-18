from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..screen import Frame


@dataclass
class Turn:
    goal: str
    history: list[str]       # compact log of actions already taken
    frame: Frame
    system: str
    user_notes: list[str]    # follow-ups / answers the user gave mid-task
    parse_error: str | None = None  # set when the previous reply was unparseable


class Provider(ABC):
    """A vision model that returns raw text containing the JSON decision."""

    name = "base"

    @abstractmethod
    def complete(self, turn: Turn) -> str: ...


def user_text(turn: Turn) -> str:
    parts = [f"Goal: {turn.goal}"]
    if turn.user_notes:
        parts.append("User follow-ups (newest last):\n" + "\n".join(f"- {n}" for n in turn.user_notes))
    if turn.history:
        parts.append("Actions so far:\n" + "\n".join(turn.history[-25:]))
    if turn.parse_error:
        parts.append(f"Your previous reply could not be parsed ({turn.parse_error}). Reply with only the JSON object.")
    parts.append("Current screenshot attached. What next?")
    return "\n\n".join(parts)
