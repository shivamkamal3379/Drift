"""Model providers. Add a new one by implementing `Session` and registering it here."""
from __future__ import annotations

import base64
import io
import os
import time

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
    """Save a key where `get_key` will find it: a key in .env wins, so it is replaced there."""
    from .. import envfile
    env = PROVIDERS[provider][3]
    if key and env and os.environ.get(env):
        if envfile.set_in_windows(env) and os.environ[env] != key:
            raise ValueError(f"{env} is set in Windows' environment variables, which come first. Change it there.")
        if not envfile.set_in_windows(env):
            envfile.set_value(env, key)
        return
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


def check(cfg, timeout: float = 90) -> str:
    """Prove the model works *and can see*: show it a red square. Returns a short success line."""
    from PIL import Image

    from ..config import WORK_DIR
    buf = io.BytesIO()
    Image.new("RGB", (112, 112), (220, 20, 20)).save(buf, "PNG")
    session = make_session(cfg, "Answer with one word.", WORK_DIR)
    started = time.monotonic()
    try:
        reply = session.ask([
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": base64.b64encode(buf.getvalue()).decode("ascii")}},
            {"type": "text", "text": "What color is this picture? One English word."}], timeout=timeout)
    finally:
        session.kill()
    if not any(w in reply.lower() for w in ("red", "crimson", "scarlet")):
        raise BrainError(f"The model answered, but it couldn't see the test picture (it said “{reply.strip()[:60]}”). "
                         "Drift needs a model that accepts images.")
    return f"Connected ✓ It can see. ({time.monotonic() - started:.1f} s)"


def list_models(provider: str, key: str | None = None, base_url: str = "", timeout: float = 15) -> list[str]:
    """Model ids the provider offers, only those that accept images where it says so."""
    from .http import request_json
    key = key or get_key(provider)
    if provider == "gemini":
        data = request_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", None,
                            {"x-goog-api-key": key or ""}, timeout)
        return sorted(m["name"].removeprefix("models/") for m in data.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", []))
    url = (base_url or PROVIDERS[provider][2]).rstrip("/")
    if not url:
        raise BrainError("Enter the server's base URL first.")
    data = request_json(url + "/models", None, {"Authorization": f"Bearer {key}"} if key else {}, timeout)
    out = []
    for m in data.get("data") or []:
        inputs = (m.get("architecture") or {}).get("input_modalities")
        if inputs is None or "image" in inputs:
            out.append(str(m.get("id")))
    return sorted(out)
