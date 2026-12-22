"""Claude through the Claude Code CLI (`claude -p`): uses your Claude login, no API key.

The CLI runs headless with stream-json input, no tools, no MCP servers and no
settings, so it acts purely as a vision model. One process lives for one task,
so Claude remembers earlier steps.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

from .base import BrainError, Session

log = logging.getLogger("drift.claude")
CREATE_NO_WINDOW = 0x08000000


_job = None


def _die_with_drift(proc: subprocess.Popen) -> None:
    """Put the CLI in a job object that Windows closes with us, so a crash or a
    force-quit of Drift never leaves a Claude process running in the background."""
    global _job
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        if _job is None:
            _job = k.CreateJobObjectW(None, None)
            info = (ctypes.c_byte * (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112))()
            # JOBOBJECT_EXTENDED_LIMIT_INFORMATION.BasicLimitInformation.LimitFlags (offset 16)
            ctypes.c_uint32.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k.SetInformationJobObject(_job, 9, ctypes.byref(info), ctypes.sizeof(info))
        k.AssignProcessToJobObject(_job, int(proc._handle))
    except Exception:
        pass    # only a safety net


def find_claude(configured: str = "") -> str | None:
    if configured and Path(configured).exists():
        return configured
    found = shutil.which("claude")
    if found:
        return found
    for cand in (Path.home() / ".local/bin/claude.exe", Path.home() / "AppData/Roaming/npm/claude.cmd"):
        if cand.exists():
            return str(cand)
    return None


class ClaudeCliSession(Session):
    provider = "claude-cli"

    def __init__(self, exe: str | None, model: str, effort: str, system: str, work_dir: Path):
        if not exe:
            raise BrainError("Claude CLI not found. Install Claude Code and sign in (run `claude` "
                             "once in a terminal), or set its path in Settings.")
        work_dir.mkdir(parents=True, exist_ok=True)
        prompt_file = work_dir / "system_prompt.txt"
        prompt_file.write_text(system, encoding="utf-8")
        args = [exe, "-p",
                "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages",
                "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                "--no-session-persistence", "--disable-slash-commands",
                "--system-prompt-file", str(prompt_file)]
        if model:
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CLAUDECODE") and k != "CLAUDE_CODE_ENTRYPOINT"}
        self.model = model
        self.started = time.monotonic()
        self.cost = 0.0
        self._results: queue.Queue = queue.Queue()
        self._stderr: list[str] = []
        self._partial = ""
        self.proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(work_dir), env=env, creationflags=CREATE_NO_WINDOW,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
        _die_with_drift(self.proc)
        threading.Thread(target=self._read_out, daemon=True, name="claude-out").start()
        threading.Thread(target=self._read_err, daemon=True, name="claude-err").start()

    def _read_out(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = ev.get("type")
            if kind == "result":
                self._results.put(ev)
            elif kind == "stream_event":
                self._stream(ev.get("event") or {})
            elif kind == "system" and ev.get("subtype") != "init":
                log.info("claude: %s", {k: v for k, v in ev.items() if k in (
                    "subtype", "attempt", "error", "error_status", "retry_delay_ms", "status")})
        self._results.put(None)

    def _stream(self, event: dict) -> None:
        if event.get("type") == "message_start":
            self._partial = ""
        piece = (event.get("delta") or {}).get("text")
        if piece and self.on_partial:
            self._partial += piece
            try:
                self.on_partial(self._partial)
            except Exception:
                log.exception("partial reply")

    def _read_err(self) -> None:
        for line in self.proc.stderr:
            self._stderr.append(line.rstrip())
            del self._stderr[:-30]

    def alive(self) -> bool:
        return self.proc.poll() is None

    def ask(self, content, timeout=180.0, cancelled=None) -> str:
        if not self.alive():
            raise self._died()
        msg = {"type": "user", "message": {"role": "user", "content": content}}
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise self._died() from None
        deadline = time.monotonic() + timeout
        while True:
            if cancelled and cancelled():
                raise BrainError("cancelled")
            try:
                ev = self._results.get(timeout=0.2)
            except queue.Empty:
                if time.monotonic() > deadline:
                    raise BrainError(f"Claude did not answer within {int(timeout)} s", retryable=True) from None
                continue
            if ev is None:
                raise self._died()
            self.cost = max(self.cost, float(ev.get("total_cost_usd") or 0))   # a running total
            if (ev.get("duration_ms") or 0) > 6000:
                log.info("slow reply: %s", {k: ev.get(k) for k in ("duration_ms", "duration_api_ms", "ttft_ms", "usage")})
            if ev.get("is_error"):
                raise BrainError(f"Claude CLI error: {ev.get('result') or ev.get('subtype')}")
            return str(ev.get("result") or "")

    def _died(self) -> BrainError:
        time.sleep(0.2)
        tail = " | ".join(l for l in self._stderr[-5:] if l)
        hint = ""
        if any(w in tail.lower() for w in ("login", "auth", "credential")):
            hint = " Run `claude` once in a terminal to sign in."
        return BrainError(f"Claude CLI stopped (exit {self.proc.poll()}). {tail}{hint}".strip(),
                          retryable=not hint)

    def kill(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
