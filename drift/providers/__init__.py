"""Model providers. Add a new one by implementing `Session` and registering it here."""
from __future__ import annotations

import os

from .base import BrainError, Session

# name -> (label, default model, default base_url, key env var, needs key)
PROVIDERS: dict[str, tuple[str, str, str, str, bool]] = {
    "claude-cli": ("Claude Code CLI (your Claude login, no key)", "opus", "", "", False),
    "anthropic": ("Anthropic API", "claude-opus-5-5", "", "ANTHROPIC_API_KEY", False),
    "openai": ("OpenAI", "", "https://api.openai.com/v1", "OPENAI_API_KEY", True),
    "gemini": ("Google Gemini", "", "", "GEMINI_API_KEY", True),
    "openrouter": ("OpenRouter", "", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", True),
    "ollama": ("Ollama (local)", "qwen2.5vl", "http://localhost:11434/v1", "", False),
    "lmstudio": ("LM Studio (local)", "", "http://localhost:1234/v1", "", False),
    "openai-compatible": ("Other OpenAI-compatible server", "", "", "OPENAI_COMPATIBLE_API_KEY", False),
}

KEYRING_SERVICE = "drift-agent"


def get_key(provider: str) -> str | None:
    env = PROVIDERS.get(provider, ("", "", "", "", False))[3]
    if env and os.environ.get(env):
        return os.environ[env]
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, provider)
    except Exception:
        return None


def set_key(provider: str, key: str) -> None:
    import keyring
    if key:
        keyring.set_password(KEYRING_SERVICE, provider, key)
    else:
        try:
            keyring.delete_password(KEYRING_SERVICE, provider)
        except Exception:
            pass


def make_session(cfg, system: str, work_dir) -> Session:
    name = cfg.provider
    if name not in PROVIDERS:
        raise BrainError(f"Unknown provider {name!r}. Choose one of: {', '.join(PROVIDERS)}")
    _, default_model, default_url, _, needs_key = PROVIDERS[name]
    model = cfg.model or default_model
    key = get_key(name)
    if needs_key and not key:
        env = PROVIDERS[name][3]
        raise BrainError(f"No API key for {name}. Set {env} or save a key in Settings.")
    if name == "claude-cli":
        from .claude_cli import ClaudeCliSession, find_claude
        return ClaudeCliSession(find_claude(cfg.claude_path), model, cfg.effort, system, work_dir)
    if name == "anthropic":
        from .anthropic_api import AnthropicSession
        return AnthropicSession(model, system, key, cfg.effort)
    if name == "gemini":
        from .gemini import GeminiSession
        return GeminiSession(model, system, key)
    from .openai_compat import OpenAICompatSession
    url = cfg.base_url or default_url
    if not url:
        raise BrainError(f"Set a base URL for provider {name!r} in Settings.")
    headers = {"X-Title": "Drift"} if name == "openrouter" else None
    return OpenAICompatSession(name, url, model, system, key, headers)
