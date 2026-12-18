"""OpenAI and any OpenAI-compatible server (Ollama, LM Studio, vLLM, OpenRouter...)."""

from __future__ import annotations

import base64
import os

from .base import Provider, Turn, user_text


class OpenAICompatProvider(Provider):
    name = "openai"

    def __init__(self, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, **_):
        try:
            import openai
        except ImportError as e:
            raise RuntimeError("Install the extra: pip install 'drift-agent[openai]'") from e
        self.model = model or os.environ.get("DRIFT_MODEL", "gpt-4.1")
        self.client = openai.OpenAI(
            api_key=api_key or os.environ.get("OPENAI_API_KEY", "not-needed"),
            base_url=base_url or os.environ.get("DRIFT_BASE_URL") or None,
        )

    def complete(self, turn: Turn) -> str:
        b64 = base64.standard_b64encode(turn.frame.png).decode()
        resp = self.client.chat.completions.create(
            model=self.model,
            max_tokens=1024,
            messages=[
                {"role": "system", "content": turn.system},
                {"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    {"type": "text", "text": user_text(turn)},
                ]},
            ],
        )
        return resp.choices[0].message.content or ""
