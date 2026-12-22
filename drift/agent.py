"""The agent loop: screenshot -> model -> actions -> screenshot ..."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import webbrowser
from collections import deque

from . import apps, instant, screen, winput
from .brain import Brain, BrainError
from .config import Config, append_history
from .prompts import ADDED_NOTE, DRY_RUN_NOTE, GUIDE_NOTE, OVERHEARD_NOTE, reply_rule

log = logging.getLogger("drift.agent")

# A second net under the model's own "risky" flag. These words mean trouble anywhere in a label...
RISKY_WORDS = re.compile(
    r"\b(send|publish|delete|erase|buy|purchase|pay|checkout|check out|place (?:your )?order|transfer|submit|"
    r"uninstall|sign out|log out|unsubscribe|empty (?:trash|recycle bin)|reply all|factory reset|"
    r"run anyway|run as administrator)\b", re.I)
# ...and these only as a command: "Post", "Confirm booking", "Remove button", not "Blog post" or "Sort order".
RISKY_COMMANDS = re.compile(
    r"^(?:the\s+)?(?:post|tweet|confirm|remove|order(?: now)?|reset|format|forward)"
    r"(?:\s+(?:button|now|all|it|this|email|message|mail|disk|drive|order|payment|booking|account|pc)\b.*)?$", re.I)


def _combo(keys: str) -> frozenset[int]:
    """The keys of a shortcut however it is written ("shift+del", "Delete + Shift"), left and right alike."""
    try:
        return frozenset({0xA1: 0xA0, 0xA3: 0xA2, 0xA5: 0xA4, 0x5C: 0x5B}.get(vk, vk) for vk in winput.parse_combo(keys))
    except ValueError:
        return frozenset()


RISKY_KEYS = {_combo(k) for k in ("shift+delete", "alt+f4", "win+l")}
SUBMIT_KEYS = {_combo(k) for k in ("enter", "ctrl+enter", "alt+s")}
DELETE_KEYS = {_combo(k) for k in ("delete", "ctrl+d")}
# Where Delete removes files, mails or photos instead of a letter
DELETES_ITEMS = re.compile(r"gmail|outlook|google drive|google photos|onedrive|dropbox", re.I)
DELETING_APPS = {"explorer.exe", "olk.exe", "outlook.exe", "photos.exe"}
# Where Enter sends a message or runs a command
SENDS_ON_ENTER = re.compile(
    r"whatsapp|telegram|slack|discord|microsoft teams|messenger|instagram|signal|gmail|outlook|google chat|"
    r"^run$|powershell|command prompt|cmd\.exe|terminal|git bash|\bssh\b", re.I)
SENDING_APPS = {"whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "slack.exe", "discord.exe", "ms-teams.exe",
                "teams.exe", "signal.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                "conhost.exe", "mintty.exe", "olk.exe", "outlook.exe"}
RUNS_CODE = re.compile(r"\.(exe|bat|cmd|ps1|vbs|vbe|js|jse|wsf|wsh|msi|msix|appx|scr|com|pif|cpl|msc|reg|hta|lnk|url|"
                       r"jar|py|pyw|chm|docm|xlsm|pptm)\b(?=\W*(?:$|\s))", re.I)
PLAIN_NAME = re.compile(r"^(?!.*(?:^|\s)-)[\w&'+. -]+$")       # an app name, not a command line
SETTINGS_PAGE = re.compile(r"^ms-settings:[\w-]*$", re.I)

MOUSE_TAKEOVER_PX = 40
CONTEXT_SECONDS = 15 * 60
GUIDE_WAIT_SECONDS = 120
LOAD_MAX = 4.0              # longest wait for a page or an app to appear
LOAD_BEGINS = 1.5           # nothing new after this long: look anyway
ENTER_VK = 0x0D
APPROVAL_SECONDS = 90
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}
LOADS_PAGE = {_combo(k) for k in ("enter", "f5", "ctrl+r", "alt+left", "alt+right", "ctrl+enter")}
_SAY = re.compile(r'"say"\s*:\s*("(?:[^"\\]|\\.)*")')


class Stopped(Exception):
    pass


class NotForUs(Exception):
    """The always-on microphone heard something that wasn't meant for Drift."""


class Replan(Exception):
    """The user added an instruction: drop the queued actions and look again."""


class Agent:
    def __init__(self, cfg: Config, brain: Brain, ui, interactive: bool = True):
        self.cfg = cfg
        self.brain = brain
        self.ui = ui
        self.interactive = interactive    # someone is at the screen: guide mode can wait for them
        self.stop_event = threading.Event()
        self.takeover = threading.Event()
        self.executing = False            # True only while we are injecting input
        self.busy = False
        self._session = None
        self._expected_cursor: tuple[int, int] | None = None
        self._resume = threading.Event()  # cleared while the user is talking to us mid-task
        self._resume.set()
        self._steer: list[str] = []
        self._added: list[str] = []       # said while we work; read at the next step, without breaking off this one
        self._task = ""
        self._spoken = self._heard = False       # see start()
        self._steps = 0
        self._stop_reason = "Stopped."
        self._user_enter = threading.Event()
        self._recent: deque[tuple[float, str, str]] = deque(maxlen=3)
        self._approved: dict[str, float] = {}    # allowed by the user but not done yet
        self._said = False                       # this step's "say" is already on the island

    # ------------------------------------------------------------ control
    def request_stop(self, reason: str = "Stopped.") -> None:
        if self.busy:
            self._stop_reason = reason
            self._added.clear()
            self.stop_event.set()
            self._resume.set()
            self.ui.cancel_confirm()
            s = self._session
            if s:
                threading.Thread(target=s.kill, daemon=True).start()

    def pause(self) -> None:
        """Hold still while the user types or says something."""
        if self.busy:
            self._resume.clear()

    def resume(self, instruction: str = "") -> None:
        if instruction.strip():
            self._steer.append(instruction.strip())
        self._resume.set()

    def add(self, text: str) -> None:
        """Something the user said while we work."""
        self._added.append(text)

    def take_added(self) -> str:
        """What was said too late to be part of the last task."""
        texts, self._added = self._added, []
        return " ".join(texts)

    def on_user_key(self, vk: int) -> None:
        if vk == ENTER_VK:
            self._user_enter.set()
        if self.executing and self._resume.is_set():
            self.takeover.set()

    def _check(self) -> None:
        if self.stop_event.is_set():
            raise Stopped(self._stop_reason)
        if not self._resume.is_set():
            was, self.executing = self.executing, False
            self._resume.wait()
            if self.stop_event.is_set():
                raise Stopped(self._stop_reason)
            time.sleep(0.25)             # focus is on its way back to the app
            self.takeover.clear()
            self._expected_cursor = winput.cursor_pos()
            self.executing = was
        if self._steer:
            raise Replan
        if self.takeover.is_set():
            raise Stopped("You took over the keyboard, so I stopped.")
        if self._mouse_taken():
            raise Stopped("You moved the mouse, so I stopped.")

    def _mouse_taken(self) -> bool:
        if not self.executing or not self._expected_cursor:
            return False
        x, y = winput.cursor_pos()
        ex, ey = self._expected_cursor
        return abs(x - ex) > MOUSE_TAKEOVER_PX or abs(y - ey) > MOUSE_TAKEOVER_PX

    def _interrupted(self) -> bool:
        """Checked between characters and scroll notches; `_check` then says what to do about it."""
        return (self.stop_event.is_set() or self.takeover.is_set() or not self._resume.is_set()
                or bool(self._steer) or self._mouse_taken())

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._check()
            time.sleep(0.04)

    def _settle(self, most: float | None = None, loading: bool = False, before=None) -> None:
        """Wait until the screen stops changing, so slow pages get time and fast ones cost none.

        `loading`: something new should appear (a page, an app), so also wait for that to begin and for
        a browser page to be more than empty. `before` is how the screen looked before the action."""
        start = time.monotonic()
        end = start + (most or (LOAD_MAX if loading else self.cfg.settle_max))
        self._sleep(0.12)
        last = screen.glance()
        before = before or last
        appeared, quiet_since = False, time.monotonic()
        while time.monotonic() < end:
            self._sleep(0.08)
            now = screen.glance()
            if screen.changed_pixels(last, now) >= 40:
                quiet_since = time.monotonic()
            last = now
            t = time.monotonic()
            if loading and not appeared:
                appeared = screen.changed_pixels(before, now) > now.width * now.height * 0.02
                if not appeared and t - start < LOAD_BEGINS:
                    continue
            if t - quiet_since >= (0.4 if loading else 0.2) and not self._page_is_empty(last):
                return

    @staticmethod
    def _page_is_empty(view) -> bool:
        """A browser that shows nothing but one color is still loading."""
        return screen.is_blank(view) and screen.foreground_process() in BROWSERS

    def _show_say(self, partial: str) -> None:
        """Show what Drift is about to do as soon as the model has written it, not when the reply is complete."""
        m = _SAY.search(partial)
        if not m or self._said:
            return
        self._said = True
        try:
            say = str(json.loads(m.group(1), strict=False)).strip()
        except ValueError:
            return
        if say and not self.stop_event.is_set() and not self._steer:
            self.ui.status(say, working=True, step=self._steps)

    # ------------------------------------------------------------ entry
    def start(self, task: str, mode: str, spoken: bool = False, overheard: bool = False) -> None:
        """`spoken`: written down from speech. `overheard`: picked up while the microphone is always on."""
        if self.busy:
            return
        self.busy = True
        self._task = task
        self._spoken, self._heard = spoken, overheard
        self._added.clear()
        self.stop_event.clear()
        self.takeover.clear()
        self._resume.set()
        self._steer.clear()
        self._approved.clear()
        self._steps = 0
        self._stop_reason = "Stopped."
        threading.Thread(target=self._run, args=(task, mode), daemon=True, name="agent").start()

    def _run(self, task: str, mode: str) -> None:
        started = time.time()
        answer, ok, ignored = "", True, False
        try:
            self.ui.status("Starting…", working=True)
            # in guide mode the user wants to be shown how, so the model answers
            acts = instant.parse(task) if self.cfg.instant_commands and mode != "guide" else None
            if acts is not None:
                answer = self._run_instant(acts, mode)
            else:
                answer = self._run_model(task, mode)
        except Stopped as e:
            answer, ok = str(e), False
        except NotForUs:
            ignored = True
        except Replan:       # only while an instant command runs: it is over in a blink
            answer = "Done."
        except BrainError as e:
            answer, ok = (self._stop_reason if self.stop_event.is_set() or str(e) == "cancelled" else str(e)), False
        except OSError as e:
            answer, ok = f"Windows blocked the input: {e}", False
        except Exception as e:  # keep the app alive whatever happens
            log.exception("task failed")
            answer, ok = f"Something went wrong: {e}", False
        finally:
            self.executing = False
            winput.release_all_modifiers()
            session, self._session = self._session, None
            cost = session.cost if session else 0.0
            if session:
                session.kill()
            answer = answer or ("Done." if ok else "Stopped.")
            if not ignored:
                self._recent.append((time.time(), task, answer))
            self.busy = False
            self.brain.prewarm()
        if ignored:                       # someone else's words: keep no record of them
            log.info("not meant for Drift, ignored")
            self.ui.finish("", True)
            return
        append_history({"time": started, "task": task, "mode": mode, "ok": ok, "steps": self._steps,
                        "answer": answer, "seconds": round(time.time() - started, 1),
                        "cost_usd_equiv": round(cost, 4)})
        self.ui.finish(answer, ok)

    # ------------------------------------------------------------ instant
    def _run_instant(self, acts: list[dict], mode: str) -> str:
        labels = ", ".join(a.get("label") or describe(a) for a in acts)
        if mode != "drive":
            return f"{MODE_WORD.get(mode, mode)}: would {labels} (instant command, no model)."
        self.ui.status(labels[:1].upper() + labels[1:], working=True)
        for a in acts:
            result = self._perform(a, None)
            if result.startswith(("failed", "open failed")):
                raise Stopped(result[:1].upper() + result[1:].split(". Get back")[0])
        return f"{labels[:1].upper() + labels[1:]} ✓"

    # ------------------------------------------------------------ model loop
    def _context_lines(self) -> list[str]:
        fresh = [(t, a) for when, t, a in self._recent if time.time() - when < CONTEXT_SECONDS]
        if not fresh:
            return []
        return ["Earlier in this session (already finished, only for context):",
                *(f"- User: {t[:200]} -> You: {a[:200]}" for t, a in fresh)]

    def _ask(self, content: list[dict], task: str, mode: str, journal: list[str]) -> str:
        """Ask the model; if its session died, continue once in a new one."""
        self._said = False
        self._session.on_partial = self._show_say
        try:
            return self._session.ask(content, cancelled=self.stop_event.is_set)
        except BrainError as e:
            if not e.retryable or self.stop_event.is_set():
                raise
            log.warning("session lost (%s), continuing in a new one", e)
            self.ui.status("Reconnecting to the model…", working=True)
            self._session.kill()
            self._session = self.brain.fresh()
            self._said = False
            self._session.on_partial = self._show_say
            recap = [f"User request: {task}", f"Mode: {mode}",
                     "You are picking up this task halfway. Done so far:",
                     *(f"- {j}" for j in journal[-12:] or ["(nothing yet)"])]
            content = [*content[:-1], {"type": "text", "text": "\n".join(recap) + "\n" + content[-1]["text"]}]
            return self._session.ask(content, cancelled=self.stop_event.is_set)

    def _run_model(self, task: str, mode: str) -> str:
        self.ui.status("Looking at your screen…", working=True)
        self._session = self.brain.take()
        results: list[str] = []
        recent: list[str] = []
        journal: list[str] = []
        before = None
        for step in range(1, self.cfg.max_steps + 1):
            self._steps = step
            steered = self._take_steer()
            if steered:
                task = f"{task}\nThe user then added: {steered}"
                results.append(f"The user interrupted with a new instruction. Follow it now: {steered}")
                recent = []
            added = self.take_added()
            if added:
                task = f"{task}\nHeard later, if meant for you: {added}"
                results.append(ADDED_NOTE.format(added))
                recent = []
            try:
                self._check()
            except Replan:
                continue
            self.ui.prepare_capture()
            shot = screen.capture()
            if before is not None and screen.changed_pixels(before, shot.thumb) < 12:
                results.append("Note: the screen looks the same as before these actions, so they may have had no effect.")
            cx, cy = shot.to_image(*winput.cursor_pos())
            lines = []
            if step == 1:
                lines += self._context_lines()
                lines += [f"User request: {task}", f"Mode: {mode}", reply_rule(self.cfg.reply_language)]
                if mode == "guide":
                    lines.append(GUIDE_NOTE)
                elif mode == "dry-run":
                    lines.append(DRY_RUN_NOTE)
                if self._heard:
                    lines.append(OVERHEARD_NOTE)
            else:
                lines.append(f"Step {step} of at most {self.cfg.max_steps}. Results of your last actions:")
                lines.extend(f"- {r}" for r in results or ["(none)"])
                lines.append(f"Reminder, the user's request: {task}")
            lines.append(f"Screenshot: {shot.img_w}x{shot.img_h} px. Foreground window: "
                         f"{json.dumps(screen.foreground_title(), ensure_ascii=False)}. Mouse at ({cx},{cy}).")
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": shot.jpeg_b64}},
                {"type": "text", "text": "\n".join(lines)},
            ]
            self.ui.status("Thinking…" if step == 1 else "", working=True, step=step)
            t0 = time.monotonic()
            reply = self._ask(content, task, mode, journal)
            log.info("step %d: %.1fs reply=%s", step, time.monotonic() - t0, reply[:600])
            results, before = [], None
            try:
                self._check()
                plan = parse_reply(reply)
                if plan is None:
                    results = ["Your reply was not valid JSON. Reply with exactly one JSON object."]
                    continue
                if self._heard and step == 1 and plan.get("ignore") and not plan.get("actions"):
                    raise NotForUs
                say = str(plan.get("say") or "").strip()
                if say:
                    journal.append(say)
                    self.ui.status(say, working=True, step=step)
                acts = plan.get("actions")
                actions = [a for a in acts if isinstance(a, dict)][:8] if isinstance(acts, list) else []
                done = bool(plan.get("done"))
                answer = str(plan.get("answer") or "").strip()

                if mode == "dry-run" or (mode == "guide" and not self.interactive):
                    self._show_only(actions, shot)
                    return answer or say or "Here's what I'd do."
                if mode == "guide":
                    self._show_only(actions, shot)
                    if done or not actions:
                        return answer or say or "That's it."
                    if not self._wait_for_user():
                        return "I'll stop guiding here. Ask me again whenever you're ready."
                    results = ["The user acted. Check the new screenshot and guide the next step."]
                    continue

                acted = False
                for a in actions:
                    self._check()
                    results.append(self._perform(a, shot))
                    acted = acted or str(a.get("do", "")).lower() not in ("wait", "point", "move")
                if done:
                    return answer or say or "Done."
                # loop detection: same actions three times in a row
                sig = json.dumps(actions, sort_keys=True)
                recent = (recent + [sig])[-3:]
                if len(recent) == 3 and len(set(recent)) == 1 and actions:
                    results.append("You have repeated the same actions three times with no progress. "
                                   "Try something different or stop with done=true.")
                if actions and str(actions[-1].get("do", "")).lower() != "wait":
                    self._settle(loading=_loads(actions[-1]), before=shot.thumb)
                before = shot.thumb if acted else None
            except Replan:
                continue
        raise Stopped(f"I stopped after {self.cfg.max_steps} steps without finishing. "
                      "Say “continue” and I'll keep going.")

    def _take_steer(self) -> str:
        texts, self._steer = self._steer, []
        return " ".join(texts)

    def _show_only(self, actions: list[dict], shot) -> None:
        n = 0
        points = [a for a in actions if "x" in a and "y" in a]
        for a in actions:
            if "x" in a and "y" in a:
                x, y = shot.to_screen(_num(a["x"]), _num(a["y"]))
                n += 1
                text = f"{n}. {describe(a)}" if len(points) > 1 else describe(a)
                self.ui.fly(x, y, text)
                self.ui.mark(x, y, text)
                self._sleep(0.35)
            elif a.get("do") != "wait":
                n += 1
                self.ui.note(f"{n}. {describe(a)}")

    def _wait_for_user(self) -> bool:
        """Guide mode: wait until the user clicks or presses Enter, then let the screen settle."""
        self._user_enter.clear()
        while winput.left_button_down():
            self._sleep(0.03)
        end = time.monotonic() + GUIDE_WAIT_SECONDS
        while time.monotonic() < end:
            self._sleep(0.03)
            if self._user_enter.is_set() or winput.left_button_down():
                self.ui.clear_marks()
                self._settle(2.5)
                return True
        return False

    # ------------------------------------------------------------ actions
    def _is_risky(self, a: dict) -> bool:
        kind = str(a.get("do", "")).lower()
        if a.get("risky"):
            return True
        if kind == "click":
            label = str(a.get("label") or "").strip()
            return bool(RISKY_WORDS.search(label) or RISKY_COMMANDS.match(label)
                        or (_num(a.get("clicks"), 1) >= 2 and RUNS_CODE.search(label)))
        if kind == "drag":
            return bool(re.search(r"recycle bin|\btrash\b", str(a.get("label") or ""), re.I))
        if kind == "key":
            keys = _combo(str(a.get("keys") or ""))
            return (keys in RISKY_KEYS or bool(RISKY_WORDS.search(str(a.get("label") or "")))
                    or (keys in SUBMIT_KEYS and self._enter_sends())
                    or (keys in DELETE_KEYS and self._delete_removes_items()))
        if kind == "type":
            return "\n" in str(a.get("text", "")) and self._enter_sends()
        if kind == "open":
            return self._open_is_risky(str(a.get("target") or ""))
        return False

    @staticmethod
    def _open_is_risky(target: str) -> bool:
        """Known apps, folders, documents and web pages just open; programs and command lines ask first."""
        t = target.strip().strip('"').rstrip(". ")
        if not t or re.match(r"https?://", t, re.I) or SETTINGS_PAGE.match(t):
            return False
        if t.startswith(("\\\\", "//")):
            return True                  # someone else's computer
        if os.path.isabs(t) and os.path.exists(t):
            return bool(RUNS_CODE.search(t))
        if apps.resolve(t):
            return False
        # it would be typed into Start search, which also runs commands ("shutdown /s", "logoff")
        return bool(not PLAIN_NAME.match(t) or RUNS_CODE.search(t) or RISKY_WORDS.search(t)
                    or shutil.which(t.split()[0]))

    @staticmethod
    def _delete_removes_items() -> bool:
        return (screen.foreground_process() in DELETING_APPS
                or bool(DELETES_ITEMS.search(screen.foreground_title())))

    @staticmethod
    def _enter_sends() -> bool:
        return (screen.foreground_process() in SENDING_APPS
                or bool(SENDS_ON_ENTER.search(screen.foreground_title())))

    def _confirm_if_risky(self, a: dict, shot) -> str:
        """Ask first if needed. Returns "" to go ahead, or why the action no longer fits the screen."""
        if not self.cfg.confirm_risky or not self._is_risky(a):
            return ""
        what = describe(a, full=True)
        if time.monotonic() - self._approved.pop(what, -1e9) < APPROVAL_SECONDS:
            return ""                    # allowed a moment ago, but the screen had moved on
        self.executing = False
        window, spot = screen.foreground_window(), self._look_at_target(a, shot)
        heard = f"\nI heard: “{self._task[:90]}”" if self._spoken else ""    # a misheard word shows here
        ok = self.ui.confirm(f"Allow this? {what}{heard}")
        if self.stop_event.is_set():
            raise Stopped(self._stop_reason)
        if not ok:
            raise Stopped(f"You declined: {describe(a)}. I stopped there.")
        if str(a.get("do")).lower() == "open":
            return ""
        # Answering took the focus, which closes menus. Never click or type into whatever is there now.
        end = time.monotonic() + 1.0
        while window and screen.foreground_window() != window and time.monotonic() < end:
            self._sleep(0.05)
        self._sleep(0.15)
        if window and screen.foreground_window() != window:
            why = "another window is in front now"
        elif spot is not None and screen.changed_pixels(spot, self._look_at_target(a, shot)) > max(6, spot.width
                                                                                                * spot.height * 0.03):
            why = "that spot changed while asking (a menu may have closed)"
        else:
            return ""
        self._approved[what] = time.monotonic()
        return f"the user allowed it, but {why}. Get back to it and repeat the same action; it won't ask again"

    @staticmethod
    def _look_at_target(a: dict, shot):
        """A small grayscale patch of the screen around a click's target."""
        if shot is None or str(a.get("do")).lower() not in ("click", "drag"):
            return None
        x, y = shot.to_screen(_num(a.get("x")), _num(a.get("y")))
        view = screen.glance()
        cx = round((x - shot.left) * view.width / shot.width)
        cy = round((y - shot.top) * view.height / shot.height)
        return view.crop((max(0, cx - 30), max(0, cy - 8), min(view.width, cx + 30), min(view.height, cy + 8)))

    def _perform(self, a: dict, shot) -> str:
        kind = str(a.get("do", "")).lower()
        try:
            label = describe(a)
            stale = self._confirm_if_risky(a, shot)
            if stale:
                return f"failed {label}: {stale}"
            # The user is free to move the mouse while the model thinks; only movement from here on counts.
            self._expected_cursor = winput.cursor_pos()
            self._check()
            if kind in ("click", "move", "point", "scroll", "drag") and not a.get("here"):
                if shot is None:
                    return f"failed {label}: no screenshot"
                x, y = shot.to_screen(_num(a.get("x")), _num(a.get("y")))
                self.ui.fly(x, y, label)
                self._check()
            elif kind == "scroll":
                x, y = winput.cursor_pos()
            self._expected_cursor = winput.cursor_pos()
            self.executing = True
            self.ui.passthrough(True)
            if kind == "click":
                clicks = int(_num(a.get("clicks"), 1))
                winput.click(x, y, str(a.get("button") or "left").lower(), clicks)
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
                amt = int(_num(a.get("amount"), -5)) or -5
                self._expected_cursor = (x, y)
                winput.scroll(x, y, amt, bool(a.get("horizontal")), should_stop=self._interrupted)
                self._check()
                return f"scrolled {amt:+d} at {label}"
            if kind == "drag":
                x2, y2 = shot.to_screen(_num(a.get("x2")), _num(a.get("y2")))
                winput.drag(x, y, x2, y2)
                self._expected_cursor = (x2, y2)
                return f"dragged {label}"
            if kind == "type":
                return self._type(str(a.get("text") or ""))
            if kind == "key":
                keys = str(a.get("keys") or "")
                self.ui.status(f"Pressing {keys}", working=True)
                for _ in range(max(1, min(int(_num(a.get("times"), 1)), 30))):
                    self._check()
                    winput.press(keys)
                return f"pressed {keys}"
            if kind == "open":
                return self._open(str(a.get("target") or ""))
            if kind == "wait":
                self.executing = False
                self._wait(min(_num(a.get("seconds"), 1), 10))
                return "waited"
            return f"unknown action {kind!r} ignored"
        except (ValueError, TypeError) as e:
            return f"failed {kind or 'action'}: {e}"
        finally:
            self.executing = False
            self.ui.passthrough(False)

    def _wait(self, seconds: float) -> None:
        """The model's own "wait": over as soon as something new has appeared and come to rest."""
        end, first = time.monotonic() + seconds, screen.glance()
        last, appeared, quiet_since = first, False, time.monotonic()
        while time.monotonic() < end:
            self._sleep(0.1)
            now = screen.glance()
            if screen.changed_pixels(last, now) >= 40:
                quiet_since = time.monotonic()
            last = now
            appeared = appeared or screen.changed_pixels(first, now) > now.width * now.height * 0.02
            if appeared and time.monotonic() - quiet_since >= 0.5 and not self._page_is_empty(now):
                return

    def _type(self, text: str) -> str:
        shown = text.strip().replace("\n", " ")
        self.ui.status(f"Typing “{shown[:40]}{'…' if len(shown) > 40 else ''}”", working=True)
        # long texts go faster, so a paragraph doesn't take ten seconds
        delay = min(self.cfg.typing_delay_ms / 1000, 2.5 / max(len(text), 1))
        n = 0
        while n < len(text):
            n += winput.type_text(text[n:], delay, should_stop=self._interrupted)
            self._check()        # waits here if the user paused us, then types the rest
        return f"typed {n} characters"

    def _open(self, target: str) -> str:
        target = target.strip().strip('"')
        if not target:
            return "open failed: no target"
        self.ui.status(f"Opening {target}", working=True)
        if re.match(r"^https?://", target, re.I):
            webbrowser.open(target)
            self._wait_new_window(1.0)       # often a new tab in a window that is already there
            return f"opened {target} in the browser"
        if SETTINGS_PAGE.match(target) or (os.path.isabs(target) and os.path.exists(target)):
            apps.launch(target)
            self._wait_new_window()
            return f"opened {target}"
        found = apps.resolve(target)
        if found:
            kind, path = found
            try:
                if kind == "site":
                    webbrowser.open(path)
                else:
                    apps.launch(path)
                self._wait_new_window(1.0 if kind == "site" else 4.0)
                return f"opened {target}"
            except OSError as e:
                log.info("direct launch of %s failed: %s", target, e)
        winput.press("win")
        self._sleep(0.7)
        winput.type_text(target, 0.01)
        self._sleep(0.8)
        winput.press("enter")
        self._wait_new_window()
        return f"launched {target} via Start search"

    def _wait_new_window(self, most: float = 4.0) -> None:
        """Return soon after a different window comes to the front."""
        self.executing = False       # nothing is being injected, so the mouse is the user's
        first, end = screen.foreground_window(), time.monotonic() + most
        while time.monotonic() < end:
            self._sleep(0.05)
            if screen.foreground_window() not in (0, first):
                self._sleep(0.25)
                return


MODE_WORD = {"dry-run": "Dry run", "guide": "Guide"}


def _loads(a: dict) -> bool:
    """Does this action usually bring up a new page or window?"""
    kind = str(a.get("do", "")).lower()
    return (kind == "open" or (kind == "type" and str(a.get("text", "")).endswith("\n"))
            or (kind == "key" and _combo(str(a.get("keys") or "")) in LOADS_PAGE))


def _num(v, default: float = 0) -> float:
    """A number from the model, which sometimes sends "120" or null."""
    if v is None or v == "":
        return default
    return float(v)


def describe(a: dict, full: bool = False) -> str:
    """The action in words. `full` hides nothing, for when the user has to approve it."""
    kind = str(a.get("do", "")).lower()
    label = str(a.get("label") or "").strip()
    if kind == "type":
        t = str(a.get("text", ""))
        shown, most = t.strip().replace("\n", " ↵ " if full else " "), 600 if full else 40
        enter = " and press Enter" if t.endswith("\n") else ""
        return f"type “{shown[:most]}{'…' if len(shown) > most else ''}”{enter}"
    if kind == "key":
        times = f" {a['times']} times" if full and str(a.get("times") or 1) != "1" else ""
        return f"press {a.get('keys', '')}{times}"
    if kind == "open":
        return f"open {a.get('target', '')}"
    if kind == "scroll":
        try:
            down = _num(a.get("amount"), -5) < 0
        except (TypeError, ValueError):
            down = True
        return label or ("scroll down" if down else "scroll up")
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
