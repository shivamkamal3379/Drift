# Architecture

Drift is one Python process with four threads. Everything Windows-specific goes through `ctypes`, so there are no compiled dependencies of its own.

```
drift/
  app.py           entry point: the island app (default), `--setup`, or a `--task` headless run
  setup_wizard.py  first-run window: Claude CLI, API key (written to .env) or local model, tested live
  envfile.py       loads .env (checkout folder, then ~/.drift) without overriding real env vars
  startup.py       Startup-folder shortcut so the island is there after sign-in
  island.py        Qt: the Dynamic-Island notch, click-through companion overlay, tray, settings
  agent.py         the loop: capture -> model -> parse -> confirm -> execute -> repeat
  prompts.py       system prompt and the per-mode notes
  screen.py        primary-display capture (mss), resizing, image <-> screen coordinate mapping
  winput.py        SendInput keyboard and mouse, key-combo parsing, Unicode typing
  hooks.py         RegisterHotKey + WH_KEYBOARD_LL on their own thread (Esc twice, takeover)
  win32ui.py       window styles: click-through, excluded from capture, focus handling
  instant.py       instant commands that need no model
  brain.py         hands out model sessions, keeps a Claude CLI process warm
  providers/       one file per model backend
    base.py          Session interface, BrainError
    claude_cli.py    `claude -p --input-format stream-json` (your Claude login)
    anthropic_api.py official `anthropic` SDK
    openai_compat.py OpenAI, OpenRouter, Ollama, LM Studio, vLLM ...
    gemini.py        Gemini generateContent REST
```

## Threads

| Thread | Job |
|---|---|
| main | Qt event loop. Every UI change goes through `UI.post()` / `UI.call()` (a queued signal) |
| input-watcher | `RegisterHotKey` for the hotkeys plus the low-level keyboard hook. It never swallows keys |
| agent | one task at a time (`Agent.start`) |

## One step of the loop

1. The island and overlay are excluded from capture with `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`.
2. `screen.capture()` grabs the primary display and resizes it with `resized_size()`. Any Claude model then accepts it **without resizing it again** (long edge ≤ 1568 px, ≤ 1568 visual tokens), so the coordinates it returns are pixels of the image Drift sent. `Shot.to_screen()` maps them back to physical screen pixels. The process is per-monitor DPI aware v2, so there are no DPI surprises.
3. The session gets an image block and a text block: the request, the mode, the foreground window title, the mouse position and the results of the previous actions.
4. The reply is a single JSON object, parsed leniently (`agent.parse_reply`):
   ```json
   {"say": "Opening Notepad", "actions": [{"do": "open", "target": "notepad"}], "done": false, "answer": ""}
   ```
5. Each action:
   - **confirm:** if it is marked `risky`, its label matches a risky word, or it is Shift+Delete or Alt+F4, the command bar asks Allow/Deny.
   - **fly:** the companion animates to the target and the agent thread waits for the animation.
   - **execute** through `winput`.
   While Drift acts, `ui.passthrough(True)` makes the island click-through, so a click under it reaches the app.
6. The agent waits `settle_seconds` and repeats until `done`, `max_steps`, a stop or a takeover.

## Stopping

- **Esc twice** (user keystrokes only; injected events carry `LLKHF_INJECTED`) sets the stop event, kills the model process and cancels an open confirmation.
- **Keyboard takeover:** any user key while Drift is injecting input.
- **Mouse takeover:** the cursor is more than 40 px from where Drift last put it.
- Held modifiers are released when a task ends, whatever the reason.

## Providers

A provider is one `Session` subclass:

```python
class MySession(Session):
    def ask(self, content, timeout=180.0, cancelled=None) -> str: ...
    def kill(self) -> None: ...
```

`content` is Anthropic-style blocks (`image` with base64 `source`, then `text`). `split_content()` turns them into `(images, text)` for other APIs. Register it in `providers/__init__.py` (`PROVIDERS` and `make_session`). Sessions keep the conversation for one task.

- **Anthropic:** history is append-only, because current Claude models check that history is not edited.
- **OpenAI-compatible and Gemini:** only the last three screenshots are kept, so small local models stay inside their context.

### Claude CLI details

```
claude -p --input-format stream-json --output-format stream-json --verbose
       --tools "" --strict-mcp-config --setting-sources "" --no-session-persistence
       --disable-slash-commands --system-prompt-file <file> --model opus --effort low
```

With no tools, no MCP servers and no settings, the CLI is a pure vision model. Each step is one JSON line on stdin, and the step ends at the `result` event on stdout. The CLI takes about 6 s to start, so `Brain.prewarm()` starts the next process when the bar opens and after each task.

## Adding an action

1. Describe it in `prompts.SYSTEM_PROMPT`.
2. Handle it in `Agent._perform` and `describe()`.
3. Add a test in `tests/test_core.py`.
