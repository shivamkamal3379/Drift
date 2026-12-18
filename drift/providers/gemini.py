"""Google Gemini through the generateContent REST API."""
from __future__ import annotations

from urllib.parse import quote

from .base import BrainError, Session, split_content
from .http import post_json

KEEP_IMAGES = 3
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiSession(Session):
    provider = "gemini"

    def __init__(self, model: str, system: str, api_key: str | None):
        if not api_key:
            raise BrainError("Set GEMINI_API_KEY or save a Gemini key in Settings.")
        if not model:
            raise BrainError("Set a Gemini model in Settings.")
        self.model = model
        self.url = API.format(model=quote(model, safe=""))
        self.headers = {"x-goog-api-key": api_key}
        self.system = system
        self.contents: list[dict] = []
        self.cost = 0.0
        self._killed = False

    def ask(self, content, timeout=180.0, cancelled=None) -> str:
        images, text = split_content(content)
        parts = [{"inline_data": {"mime_type": mt, "data": data}} for mt, data in images]
        parts.append({"text": text})
        self.contents.append({"role": "user", "parts": parts})
        self._trim_images()
        body = {"systemInstruction": {"parts": [{"text": self.system}]},
                "contents": self.contents,
                "generationConfig": {"responseMimeType": "application/json"}}
        try:
            data = post_json(self.url, body, self.headers, timeout,
                             cancelled=lambda: self._killed or (cancelled and cancelled()))
            reply = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except BrainError:
            self.contents.pop()
            raise
        except (KeyError, IndexError, TypeError):
            self.contents.pop()
            raise BrainError(f"Gemini returned no text: {str(data)[:300]}") from None
        self.contents.append({"role": "model", "parts": [{"text": reply}]})
        return reply

    def _trim_images(self) -> None:
        seen = 0
        for msg in reversed(self.contents):
            if msg["role"] != "user" or not any("inline_data" in p for p in msg["parts"]):
                continue
            seen += 1
            if seen > KEEP_IMAGES:
                msg["parts"] = [{"text": "[older screenshot omitted]"}] + \
                               [p for p in msg["parts"] if "inline_data" not in p]

    def kill(self) -> None:
        self._killed = True
