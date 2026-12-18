"""Any OpenAI-compatible Chat Completions server with vision.

Covers OpenAI, OpenRouter, Groq, Together, Ollama (http://localhost:11434/v1),
LM Studio (http://localhost:1234/v1), vLLM and similar.
"""
from __future__ import annotations

from .base import BrainError, Session, split_content
from .http import post_json

KEEP_IMAGES = 3  # older screenshots are replaced by a note to keep requests small


class OpenAICompatSession(Session):
    def __init__(self, provider: str, base_url: str, model: str, system: str, api_key: str | None,
                 extra_headers: dict | None = None):
        if not model:
            raise BrainError(f"Set a model for provider {provider!r} in Settings.")
        self.provider = provider
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.headers = dict(extra_headers or {})
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"
        self.messages: list[dict] = [{"role": "system", "content": system}]
        self.cost = 0.0
        self._killed = False

    def ask(self, content, timeout=180.0, cancelled=None) -> str:
        images, text = split_content(content)
        parts = [{"type": "image_url", "image_url": {"url": f"data:{mt};base64,{data}"}}
                 for mt, data in images]
        parts.append({"type": "text", "text": text})
        self.messages.append({"role": "user", "content": parts})
        self._trim_images()
        body = {"model": self.model, "messages": self.messages, "max_tokens": 4000}
        try:
            data = post_json(self.url, body, self.headers, timeout,
                             cancelled=lambda: self._killed or (cancelled and cancelled()))
        except BrainError:
            self.messages.pop()
            raise
        try:
            reply = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            self.messages.pop()
            raise BrainError(f"Unexpected reply from {self.provider}: {str(data)[:300]}") from None
        if isinstance(reply, list):
            reply = "".join(p.get("text", "") for p in reply if isinstance(p, dict))
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    def _trim_images(self) -> None:
        seen = 0
        for msg in reversed(self.messages):
            if msg["role"] != "user" or not isinstance(msg["content"], list):
                continue
            has_img = any(p.get("type") == "image_url" for p in msg["content"])
            if not has_img:
                continue
            seen += 1
            if seen > KEEP_IMAGES:
                msg["content"] = [p for p in msg["content"] if p.get("type") != "image_url"]
                msg["content"].insert(0, {"type": "text", "text": "[older screenshot omitted]"})

    def kill(self) -> None:
        self._killed = True
