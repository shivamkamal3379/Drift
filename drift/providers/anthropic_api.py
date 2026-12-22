"""Claude through the Anthropic API (official `anthropic` SDK).

Credentials: ANTHROPIC_API_KEY, or a key saved in Drift's settings (Windows
Credential Manager), or an `ant auth login` profile, which the SDK picks up.
"""
from __future__ import annotations

import threading

from .base import BrainError, Session

FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
                   "claude-sonnet-5-5"}


class AnthropicSession(Session):
    provider = "anthropic"

    def __init__(self, model: str, system: str, api_key: str | None, effort: str):
        try:
            import anthropic
        except ModuleNotFoundError:
            raise BrainError("The anthropic package is missing: pip install anthropic") from None
        except ImportError as e:
            raise BrainError(f"Windows didn't let the anthropic package load ({e}). Smart App Control blocks it "
                             "on some PCs. Use the Claude Code CLI, or Claude through OpenRouter.") from None
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.model = model or "claude-opus-5-5"
        self.system = system
        self.effort = effort
        self.messages: list = []   # append-only, as preserved thinking requires
        self.cost = 0.0
        self._killed = False

    def ask(self, content, timeout=180.0, cancelled=None) -> str:
        self.messages.append({"role": "user", "content": content})
        kwargs = dict(model=self.model, max_tokens=16000, system=self.system,
                      messages=self.messages, cache_control={"type": "ephemeral"})
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        use_fallback = self.model in FALLBACK_MODELS
        box: dict = {}

        def _call():
            a = self._anthropic
            try:
                client = self.client.with_options(timeout=timeout)
                if use_fallback:
                    box["r"] = client.beta.messages.create(
                        betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
                else:
                    box["r"] = client.messages.create(**kwargs)
            except a.AuthenticationError:
                box["e"] = "Anthropic rejected the API key. Set ANTHROPIC_API_KEY or save a key in Settings."
            except a.NotFoundError:
                box["e"] = f"Anthropic has no model named {self.model!r}."
            except a.RateLimitError:
                box["e"] = "Anthropic rate limit reached. Try again in a moment."
            except a.BadRequestError as e:
                box["e"] = f"Anthropic refused the request: {e.message}"
            except a.APIStatusError as e:
                box["e"] = f"Anthropic API error {e.status_code}: {e.message}"
            except a.APIConnectionError:
                box["e"] = "Cannot reach the Anthropic API. Check your internet connection."
            except Exception as e:
                box["e"] = f"Anthropic call failed: {e}"

        t = threading.Thread(target=_call, daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.2)
            if self._killed or (cancelled and cancelled()):
                raise BrainError("cancelled")
        if "e" in box:
            self.messages.pop()
            raise BrainError(box["e"])
        r = box["r"]
        if r.stop_reason == "refusal":
            self.messages.pop()
            raise BrainError("Claude declined this request.")
        self.messages.append({"role": "assistant", "content": r.content})
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")

    def kill(self) -> None:
        self._killed = True
