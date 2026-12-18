from __future__ import annotations

import base64
import os

from .base import Provider, Turn, user_text


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None, **_):
        try:
            import anthropic
        except ImportError as e:
            raise RuntimeError("Install the extra: pip install 'drift-agent[anthropic]'") from e
        self.model = model or os.environ.get("DRIFT_MODEL", "claude-sonnet-4-5")
        self.client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"))

    def complete(self, turn: Turn) -> str:
        b64 = base64.standard_b64encode(turn.frame.png).decode()
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=turn.system,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                    {"type": "text", "text": user_text(turn)},
                ],
            }],
        )
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
