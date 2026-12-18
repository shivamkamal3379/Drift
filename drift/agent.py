"""The agent loop: screenshot -> Claude -> actions -> screenshot ..."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import webbrowser

from . import instant, screen, winput
from .brain import Brain, BrainError
from .config import Config, append_history
from .prompts import DRY_RUN_NOTE, GUIDE_NOTE

log = logging.getLogger("drift.agent")

RISKY_WORDS = re.compile(
    r"\b(send|post|publish|delete|remove|erase|buy|purchase|pay|checkout|check out|order|"
    r"transfer|submit|confirm|uninstall|format|reset|sign out|log out|unsubscribe|empty trash|"
    r"place order|tweet|reply all|forward)\b", re.I)
MOUSE_TAKEOVER_PX = 40


class Stopped(Exception):
    pass


class Agent:
    def __init__(self, cfg: Config, brain: Brain, ui):
        self.cfg = cfg
        self.brain = brain
        self.ui = ui
        self.stop_event = threading.Event()
        self.takeover = threading.Event()
        self.executing = False            # True only while we are injecting input
        self.busy = False
        self._session = None
        self._expected_cursor: tuple[int, int] | None = None

    # ------------------------------------------------------------ control
    def request_stop(self, reason: str = "Stopped.") -> None:
        if self.busy:
            self._stop_reason = reason
            self.stop_event.set()
            s = self._session
            if s:
                s.kill()

    def on_user_key(self, vk: int) -> None:
        if self.executing:
            self.takeover.set()

    def _check(self) -> None:
        if self.stop_event.is_set():
            raise Stopped(getattr(self, "_stop_reason", "Stopped."))
        if self.takeover.is_set():
            raise Stopped("You took over the keyboard, so I stopped.")
        if self.executing and self._expected_cursor:
            x, y = winput.cursor_pos()
            ex, ey = self._expected_cursor
            if abs(x - ex) > MOUSE_TAKEOVER_PX or abs(y - ey) > MOUSE_TAKEOVER_PX:
                raise Stopped("You moved the mouse, so I stopped.")

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._check()
            time.sleep(0.05)

    # ------------------------------------------------------------ entry
    def start(self, task: str, mode: str) -> None:
        if self.busy:
            return
        self.busy = True
        self.stop_event.clear()
        self.takeover.clear()
        self._stop_reason = "Stopped."
        threading.Thread(target=self._run, args=(task, mode), daemon=True, name="agent").start()

    def _run(self, task: str, mode: str) -> None:
        started = time.time()
        answer, ok, steps = "", True, 0
        try:
            self.ui.status("Starting…", working=True)
            self._expected_cursor = winput.cursor_pos()
            acts = instant.parse(task) if self.cfg.instant_commands else None
            if acts is not None:
                answer = self._run_instant(acts, mode)
            else:
                answer, steps = self._run_model(task, mode)
        except Stopped as e:
            answer, ok = str(e), False
        except BrainError as e:
            answer, ok = (str(e) if str(e) != "cancelled" else getattr(self, "_stop_reason", "Stopped.")), False
        except OSError as e:
            answer, ok = f"Windows blocked the input: {e}", False
        except Exception as e:  # keep the app alive whatever happens
            log.exception("task failed")
            answer, ok = f"Something went wrong: {e}", False
        finally:
            self.executing = False
            winput.release_all_modifiers()
            if self._session:
                cost = self._session.cost
                self._session.kill()
                self._session = None
            else:
                cost = 0.0
            self.busy = False
            self.brain.prewarm()
        append_history({"time": started, "task": task, "mode": mode, "ok": ok, "steps": steps,
                        "answer": answer, "seconds": round(time.time() - started, 1),
                        "cost_usd_equiv": round(cost, 4)})
        self.ui.finish(answer or ("Done." if ok else "Stopped."), ok)

    # ------------------------------------------------------------ instant
    def _run_instant(self, acts: list[dict], mode: str) -> str:
        shot = None
        for a in acts:
            if a.get("do") in ("click", "scroll", "drag", "point") and not a.get("here"):
                shot = shot or screen.capture()
        labels = ", ".join(a.get("label") or a.get("target") or a.get("text", "")[:30] or a["do"] for a in acts)
        if mode != "drive":
            return f"{'Dry run' if mode == 'dry-run' else 'Guide'}: would {labels} (instant command, no model)."
        self.ui.status(f"Instant: {labels}", working=True)
        for a in acts:
            self._perform(a, shot)
        return f"Done: {labels}."

    # ------------------------------------------------------------ model loop
    def _run_model(self, task: str, mode: str) -> tuple[str, int]:
        self.ui.status("Waking up Claude…", working=True)
        self._session = self.brain.take()
        results: list[str] = []
        recent: list[str] = []
        for step in range(1, self.cfg.max_steps + 1):
            self._check()
            self.ui.status("Looking at the screen…", working=True, step=step)
            self.ui.prepare_capture()
            shot = screen.capture()
            cx, cy = shot.to_image(*winput.cursor_pos())
            lines = []
            if step == 1:
                lines.append(f"User request: {task}")
                lines.append(f"Mode: {mode}")
                if mode == "guide":
                    lines.append(GUIDE_NOTE)
                elif mode == "dry-run":
                    lines.append(DRY_RUN_NOTE)
            else:
                lines.append(f"Step {step} of at most {self.cfg.max_steps}. Results of your last actions:")
                lines.extend(f"- {r}" for r in results) if results else lines.append("- (none)")
                lines.append(f"Reminder, the user's request: {task}")
            lines.append(f"Screenshot: {shot.img_w}x{shot.img_h} px. Foreground window: "
                         f"{json.dumps(screen.foreground_title())}. Mouse at ({cx},{cy}).")
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": shot.jpeg_b64}},
                {"type": "text", "text": "\n".join(lines)},
            ]
            self.ui.status("Thinking…", working=True, step=step)
            t0 = time.monotonic()
            reply = self._session.ask(content, cancelled=self.stop_event.is_set)
            log.info("step %d: %.1fs reply=%s", step, time.monotonic() - t0, reply[:600])
            self._check()
            plan = parse_reply(reply)
            if plan is None:
                results = ["Your reply was not valid JSON. Reply with exactly one JSON object."]
                continue
            say = str(plan.get("say") or "").strip()
            if say:
                self.ui.status(say, working=True, step=step)
            actions = [a for a in (plan.get("actions") or []) if isinstance(a, dict)][:8]
            done = bool(plan.get("done"))
            answer = str(plan.get("answer") or "").strip()

            if mode in ("guide", "dry-run"):
                self._show_only(actions, shot)
                return (answer or say or "Here's what I'd do."), step

            results = []
            for a in actions:
                self._check()
                results.append(self._perform(a, shot))
            if done:
                return (answer or say or "Done."), step
            # loop detection: same actions three times in a row
            sig = json.dumps(actions, sort_keys=True)
            recent = (recent + [sig])[-3:]
            if len(recent) == 3 and len(set(recent)) == 1 and actions:
                results.append("You have repeated the same actions three times with no progress. "
                               "Try something different or stop with done=true.")
            self._sleep(self.cfg.settle_seconds)
        return f"I stopped after {self.cfg.max_steps} steps without finishing.", self.cfg.max_steps

    def _show_only(self, actions: list[dict], shot) -> None:
        n = 0
        for a in actions:
            if "x" in a and "y" in a:
                x, y = shot.to_screen(a["x"], a["y"])
                n += 1
                self.ui.fly(x, y, f"{n}. {describe(a)}")
                self.ui.mark(x, y, f"{n}. {describe(a)}")
                self._sleep(0.35)
            elif a.get("do") != "wait":
                n += 1
                self.ui.note(f"{n}. {describe(a)}")

    # ------------------------------------------------------------ actions
    def _confirm_if_risky(self, a: dict) -> None:
        if not self.cfg.confirm_risky:
            return
        text = " ".join(str(a.get(k, "")) for k in ("label", "text", "target"))
        risky = bool(a.get("risky")) or (a.get("do") in ("click", "key") and RISKY_WORDS.search(text))
        if a.get("do") == "key" and str(a.get("keys", "")).lower().replace(" ", "") in ("shift+delete", "alt+f4"):
            risky = True
        if not risky:
            return
        self.executing = False
        ok = self.ui.confirm(f"Allow this? {describe(a)}")
        self._expected_cursor = winput.cursor_pos()
        if not ok:
            raise Stopped(f"You declined: {describe(a)}. I stopped there.")

    def _perform(self, a: dict, shot) -> str:
        kind = str(a.get("do", "")).lower()
        label = describe(a)
        self._confirm_if_risky(a)
        self._check()
        try:
            if kind in ("click", "move", "point", "scroll", "drag") and not a.get("here"):
                if shot is None:
                    return f"skipped {label}: no screenshot"
                x, y = shot.to_screen(a.get("x", 0), a.get("y", 0))
                self.ui.fly(x, y, label)
                self._check()
            elif kind == "scroll":
                x, y = winput.cursor_pos()
            self.executing = True
            self.ui.passthrough(True)
            if kind == "click":
                btn = str(a.get("button", "left")).lower()
                clicks = int(a.get("clicks", 1) or 1)
                winput.click(x, y, btn, clicks)
                self._expected_cursor = (x, y)
                self.ui.ripple(x, y)
                return f"clicked {label}"
            if kind == "move":
                winput.move(x, y)
                self._expected_cursor = (x, y)
                return f"moved to {label}"
            if kind == "point":
                self.ui.mark(x, y, label)
                return f"pointed at {label}"
            if kind == "scroll":
                amt = int(a.get("amount", -5) or -5)
                winput.scroll(x, y, amt, bool(a.get("horizontal")))
                self._expected_cursor = (x, y)
                return f"scrolled {amt:+d} at {label}"
            if kind == "drag":
                x2, y2 = shot.to_screen(a.get("x2", 0), a.get("y2", 0))
                winput.drag(x, y, x2, y2)
                self._expected_cursor = (x2, y2)
                return f"dragged {label}"
            if kind == "type":
                text = str(a.get("text", ""))
                self.ui.status(f"Typing “{text[:40]}{'…' if len(text) > 40 else ''}”", working=True)
                n = winput.type_text(text, self.cfg.typing_delay_ms / 1000,
                                     should_stop=lambda: self.stop_event.is_set() or self.takeover.is_set())
                self._check()
                return f"typed {n} characters"
            if kind == "key":
                keys = str(a.get("keys", ""))
                self.ui.status(f"Pressing {keys}", working=True)
                winput.press(keys)
                return f"pressed {keys}"
            if kind == "open":
                return self._open(str(a.get("target", "")))
            if kind == "wait":
                self.executing = False
                self._sleep(min(float(a.get("seconds", 1) or 1), 10))
                return "waited"
            return f"unknown action {kind!r} ignored"
        except ValueError as e:
            return f"failed {label}: {e}"
        finally:
            self.executing = False
            self.ui.passthrough(False)

    def _open(self, target: str) -> str:
        target = target.strip()
        if not target:
            return "open failed: no target"
        self.ui.status(f"Opening {target}", working=True)
        if re.match(r"^https?://", target, re.I):
            webbrowser.open(target)
            self._sleep(1.5)
            return f"opened {target} in the browser"
        if os.path.exists(target):
            os.startfile(target)
            self._sleep(1.5)
            return f"opened {target}"
        winput.press("win")
        self._sleep(0.8)
        winput.type_text(target, 0.01)
        self._sleep(0.9)
        winput.press("enter")
        self._sleep(1.8)
        return f"launched {target} via Start search"


def describe(a: dict) -> str:
    kind = str(a.get("do", "")).lower()
    label = str(a.get("label") or "").strip()
    if kind == "type":
        t = str(a.get("text", ""))
        return f"type “{t[:40]}{'…' if len(t) > 40 else ''}”"
    if kind == "key":
        return f"press {a.get('keys', '')}"
    if kind == "open":
        return f"open {a.get('target', '')}"
    if kind == "scroll":
        amt = int(a.get("amount", -5) or -5)
        return label or ("scroll down" if amt < 0 else "scroll up")
    if kind == "wait":
        return "wait"
    verb = {"click": "click", "move": "move to", "point": "", "drag": "drag"}.get(kind, kind)
    if a.get("clicks", 1) == 2:
        verb = "double-click"
    if str(a.get("button", "")).lower() == "right":
        verb = "right-click"
    return f"{verb} {label}".strip() or kind


def parse_reply(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start = text.find("{")
    while start != -1:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        start = text.find("{", start + 1)
    return None
