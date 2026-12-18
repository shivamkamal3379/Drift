from __future__ import annotations

import argparse
import os
import platform
import queue
import sys
import threading

from . import __version__
from .actions import Action
from .agent import Agent, Result
from .controller import PyAutoGuiController, os_name
from .providers import make_provider
from .screen import MssScreen

ICONS = {"thought": "·", "action": "▶", "warn": "!", "denied": "✗", "user": "»"}


def _print_event(kind: str, msg: str) -> None:
    print(f"  {ICONS.get(kind, '-')} {msg}", flush=True)


def _confirm(a: Action) -> bool:
    try:
        return input(f"  ? Allow {a.describe()}{' [risky]' if a.risky else ''}? [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _ask(q: str) -> str | None:
    try:
        return input(f"  ? {q}\n  > ").strip() or None
    except EOFError:
        return None


class _StdinFollowups:
    """Lets you type a follow-up while Drift is working; it is picked up before the next step."""

    def __init__(self) -> None:
        self.q: queue.Queue[str] = queue.Queue()
        self._started = False

    def start(self) -> None:
        if self._started or not sys.stdin.isatty():
            return
        self._started = True
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for line in sys.stdin:
            self.q.put(line)

    def poll(self) -> str | None:
        try:
            return self.q.get_nowait()
        except queue.Empty:
            return None


def _build(args: argparse.Namespace, followups: _StdinFollowups | None = None) -> Agent:
    provider = make_provider(args.provider, args.model, args.base_url)
    return Agent(
        provider, MssScreen(monitor=args.monitor), PyAutoGuiController(),
        max_steps=args.max_steps, confirm=args.confirm, dry_run=args.dry_run,
        on_event=_print_event, confirm_fn=_confirm, ask_fn=_ask,
        interrupt_fn=followups.poll if followups else None,
    )


def _report(r: Result) -> int:
    print(f"\n[{r.status}] {r.message}  ({r.steps} steps)")
    return 0 if r.status == "done" else 1


def cmd_run(args: argparse.Namespace) -> int:
    goal = " ".join(args.goal)
    print(f"Drift: {goal}\n(Abort: Ctrl+C, or slam the mouse into a screen corner)\n")
    return _report(_build(args).run(goal))


def cmd_chat(args: argparse.Namespace) -> int:
    print("Drift chat. Type a task. While it works, type a follow-up and press Enter to steer, or 'stop'.")
    print("Ctrl+C to quit.\n")
    followups = _StdinFollowups()
    agent = _build(args, followups)
    voice = None
    if args.voice:
        from .voice import Listener
        voice = Listener()
    while True:
        try:
            goal = voice.listen() if voice else input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not goal:
            continue
        if voice:
            print(f"you > {goal}")
        followups.start()
        try:
            _report(agent.run(goal))
        except KeyboardInterrupt:
            print("\n[stopped]")


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"drift {__version__} | python {platform.python_version()} | {os_name()}")
    for mod in ("mss", "PIL", "pyautogui", "pyperclip", "anthropic", "openai", "faster_whisper", "sounddevice"):
        try:
            __import__(mod)
            print(f"  ok       {mod}")
        except ImportError:
            print(f"  missing  {mod}" + ("" if mod in {"mss", "PIL", "pyautogui", "pyperclip"} else "  (optional)"))
        except Exception as e:  # e.g. pyautogui without a display
            print(f"  broken   {mod}: {e}")
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        print(f"  {'set    ' if os.environ.get(var) else 'not set'}  {var}")
    try:
        f = MssScreen().capture()
        print(f"  screen   {f.real_width}x{f.real_height} -> model sees {f.width}x{f.height}")
    except Exception as e:
        print(f"  screen   FAILED: {e}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="drift", description="Real-time computer-use agent.")
    p.add_argument("--version", action="version", version=f"drift {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--provider", default=os.environ.get("DRIFT_PROVIDER", "anthropic"),
                        choices=["anthropic", "openai", "ollama"])
    common.add_argument("--model", default=None, help="model name (default depends on provider)")
    common.add_argument("--base-url", default=None, help="OpenAI-compatible endpoint (openai/ollama)")
    common.add_argument("--max-steps", type=int, default=25)
    common.add_argument("--confirm", choices=["risky", "always", "never"], default="risky",
                        help="when to ask before acting (default: risky)")
    common.add_argument("--dry-run", action="store_true", help="plan and print actions without executing")
    common.add_argument("--monitor", type=int, default=1, help="monitor index (1 = primary)")

    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", parents=[common], help="run one task")
    r.add_argument("goal", nargs="+")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("chat", parents=[common], help="interactive session")
    c.add_argument("--voice", action="store_true", help="push-to-talk input (needs [voice] extra)")
    c.set_defaults(fn=cmd_chat)
    d = sub.add_parser("doctor", help="check your setup")
    d.set_defaults(fn=cmd_doctor)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        print("\n[stopped]")
        return 130
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
