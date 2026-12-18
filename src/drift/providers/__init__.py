from __future__ import annotations

from .base import Provider, Turn

OLLAMA_URL = "http://localhost:11434/v1"


def make_provider(name: str, model: str | None = None, base_url: str | None = None) -> Provider:
    name = name.lower()
    if name == "anthropic":
        from .anthropic import AnthropicProvider
        return AnthropicProvider(model=model)
    if name == "openai":
        from .openai_compat import OpenAICompatProvider
        return OpenAICompatProvider(model=model, base_url=base_url)
    if name == "ollama":
        from .openai_compat import OpenAICompatProvider
        return OpenAICompatProvider(model=model or "qwen2.5vl", base_url=base_url or OLLAMA_URL)
    raise ValueError(f"unknown provider {name!r} (choose anthropic, openai, ollama)")


__all__ = ["Provider", "Turn", "make_provider"]
