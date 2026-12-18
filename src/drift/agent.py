"""The observe -> decide -> act loop."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .actions import Action, ActionParseError, parse_decision
from .controller import Controller, os_name
from .prompts import build_system_prompt
from .providers.base import Provider, Turn
from .screen import ScreenSource

CONFIRM_MODES = ("risky", "always", "never")


@dataclass
class Result:
    status: str          # done | asked | stopped | max_steps | error
    message: str = ""
    steps: int = 0


class Agent:
    def __init__(
        self,
        provider: Provider,
        screen: ScreenSource,
        controller: Controller,
        *,
        max_steps: int = 25,
        confirm: str = "risky",
        settle: float = 0.6,
        on_event: Callable[[str, str], None] | None = None,
        confirm_fn: Callable[[Action], bool] | None = None,
        ask_fn: Callable[[str], str | None] | None = None,
        interrupt_fn: Callable[[], str | None] | None = None,
        dry_run: bool = False,
    ):
        if confirm not in CONFIRM_MODES:
            raise ValueError(f"confirm must be one of {CONFIRM_MODES}")
        self.provider, self.screen, self.controller = provider, screen, controller
        self.max_steps, self.confirm, self.settle = max_steps, confirm, settle
        self.on_event = on_event or (lambda kind, msg: None)
        self.confirm_fn = confirm_fn or (lambda a: False)   # deny by default: fail safe
        self.ask_fn = ask_fn or (lambda q: None)
        self.interrupt_fn = interrupt_fn or (lambda: None)
        self.dry_run = dry_run

    def _needs_confirm(self, a: Action) -> bool:
        if a.type in {"wait", "done", "ask", "move"}:
            return False
        if self.confirm == "never":
            return False
        return self.confirm == "always" or a.risky

    def run(self, goal: str) -> Result:
        history: list[str] = []
        notes: list[str] = []
        parse_error: str | None = None
        bad_replies = 0
        steps = 0

        while steps < self.max_steps:
            # Follow-up typed (or spoken) by the user while we work; this is how you steer mid-task.
            interjection = self.interrupt_fn()
            if interjection:
                if interjection.strip().lower() in {"stop", "cancel", "abort"}:
                    return Result("stopped", "Stopped by user.", steps)
                notes.append(interjection.strip())
                self.on_event("user", interjection.strip())

            frame = self.screen.capture()
            system = build_system_prompt(os_name(), frame.width, frame.height)
            turn = Turn(goal, history, frame, system, notes, parse_error)

            try:
                raw = self.provider.complete(turn)
            except Exception as e:  # network / auth / quota
                return Result("error", f"Model call failed: {e}", steps)

            try:
                decision = parse_decision(raw)
                parse_error, bad_replies = None, 0
            except ActionParseError as e:
                bad_replies += 1
                parse_error = str(e)
                self.on_event("warn", f"unparseable reply ({e})")
                if bad_replies >= 3:
                    return Result("error", f"Model kept returning invalid output: {e}", steps)
                continue

            steps += 1
            if decision.thought:
                self.on_event("thought", decision.thought)

            for a in decision.actions:
                if a.type == "done":
                    return Result("done", a.message or "Done.", steps)
                if a.type == "ask":
                    answer = self.ask_fn(a.message or "?")
                    if answer is None:
                        return Result("asked", a.message or "", steps)
                    notes.append(f"Answer to '{a.message}': {answer}")
                    history.append(f"ask({a.message!r}) -> answered")
                    break  # re-observe with the answer in context

                if self._needs_confirm(a):
                    if not self.confirm_fn(a):
                        history.append(f"{a.describe()} -> DENIED by user")
                        notes.append(f"The user declined: {a.describe()}. Choose another approach or ask.")
                        self.on_event("denied", a.describe())
                        break
                self.on_event("action", a.describe())
                if not self.dry_run:
                    try:
                        self.controller.execute(a, frame.scale)
                    except Exception as e:
                        # pyautogui.FailSafeException lands here too: treat as an emergency stop.
                        if type(e).__name__ == "FailSafeException":
                            return Result("stopped", "Fail-safe triggered (mouse in screen corner).", steps)
                        history.append(f"{a.describe()} -> ERROR {e}")
                        break
                history.append(a.describe())
            time.sleep(self.settle)  # let the UI react before the next screenshot

        return Result("max_steps", f"Gave up after {self.max_steps} steps.", steps)
