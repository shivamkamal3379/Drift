"""The provider interface every model backend implements.

A Session lives for one task. `ask()` takes Anthropic-style content blocks
(one base64 image block plus one text block per step) and returns the model's
text reply. Sessions keep their own conversation history, so the model
remembers earlier steps of the task.
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class BrainError(RuntimeError):
    """A readable error for the user. `retryable` means a new session may well succeed."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class Session(ABC):
    provider: str = ""
    model: str = ""
    cost: float = 0.0
    on_partial = None        # callable(text so far), for providers that stream their reply

    @abstractmethod
    def ask(self, content: list[dict], timeout: float = 180.0, cancelled=None) -> str:
        ...

    def alive(self) -> bool:
        return True

    def kill(self) -> None:
        """Abort any request in flight and free resources. Must be safe to call twice."""


def split_content(content: list[dict]) -> tuple[list[tuple[str, str]], str]:
    """-> ([(media_type, base64), ...], text)"""
    images, texts = [], []
    for block in content:
        if block.get("type") == "image":
            src = block["source"]
            images.append((src["media_type"], src["data"]))
        elif block.get("type") == "text":
            texts.append(block["text"])
    return images, "\n".join(texts)
