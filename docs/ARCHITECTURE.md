# Architecture

Drift is one Python process with a few threads. Everything Windows-specific goes through `ctypes`, so there are no compiled dependencies of its own.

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
  apps.py          installed apps, known folders and sites by name ("vs code" -> Visual Studio Code)
  speech.py        microphone (winmm) and Whisper (ONNX Runtime): speech to text on this PC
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
   - **confirm** (`Agent._is_risky`): the island asks Allow/Deny when the model marks the action `risky`, its label reads like sending, deleting, paying or submitting, it is Shift+Delete, Alt+F4 or Win+L, it presses Enter in a chat, mail or terminal window, it presses Delete in File Explorer or mail, or it opens a program by path or runs a command. Asking takes the focus and closes menus, so after Allow, Drift checks that the same window is in front and the target still looks the same; if not, it goes back for another look and doesn't ask twice.
   - **fly:** the companion animates to the target and the agent thread waits for the animation.
   - **execute** through `winput`.
   While Drift acts, `ui.passthrough(True)` makes the island click-through, so a click under it reaches the app.
6. The agent waits until the screen stops changing (`_settle`, at most `settle_max` seconds). After opening a page or an app it also waits for that to appear, up to 4 s, so the model isn't asked about an empty page. If nothing changed at all, the model is told so. Then it repeats until `done`, `max_steps`, a stop or a takeover.

If a model session dies mid-task, `_ask` starts one new session with a recap and carries on.

## Talking to it mid-task

Opening the island while a task runs calls `Agent.pause()`; the agent thread holds in `_check()`, which it passes between and inside actions. Submitting calls `resume(text)`: `_check()` raises `Replan`, the queued actions are dropped, and the next step carries the new instruction. Leaving the box with Esc calls `resume()` and the task goes on where it was, even halfway through typing.

## Drawing

Both windows redraw only the area that changed and run their 60 fps timer only while something moves. The overlay is hidden when it has nothing to show. The island polls the cursor and is click-through (`WS_EX_TRANSPARENT`) unless the cursor is on the visible pill.

## Voice

`speech.Listener` records 16 kHz sound, tells speech from the room's noise by loudness, and runs Whisper small (int8) in ONNX Runtime. Three things keep it quick:

- Whisper normally processes 30 seconds whatever was said, because its position table is fixed in the file. `_any_length()` turns that table into an input when loading, so a short sentence takes about 0.2 s in the encoder instead of 1.6 s, with the same text.
- Recognition starts after 0.3 s of silence, before it is certain that the user is done. If they go on, the result is only a preview.
- A closed sentence is sent after `voice_pause` (0.8 s); after "open Chrome and" it waits twice as long.

**Live listening.** With `keep`, one `Listener` runs on from request to request with the microphone open; the island is then in the state `live` instead of `idle`, and `_said()` decides what happens with each sentence. At rest it starts a task, marked as overheard, so the model may answer `{"ignore": true}`. During a task it goes to `Agent.add()`, which the model sees at its next step without the current one being broken off; "stop" acts at once. Sound that goes on for 40 s without a breath is treated as music and becomes background noise.

The model is downloaded once to `~/.drift/models` from a fixed revision and checked against SHA-256 sums. It loads when the mouse reaches the island and is unloaded after 10 quiet minutes.

## Stopping

- **Esc twice** (user keystrokes only; injected events carry `LLKHF_INJECTED`) sets the stop event, kills the model process and cancels an open confirmation.
- **Keyboard takeover:** any user key while Drift is injecting input, except bare modifiers, media keys and Drift's own shortcuts.
- **Mouse takeover:** while Drift is acting, the cursor moves more than 40 px from where Drift last put it. You can move it freely while the model thinks.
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
3. Add a test in `tests/test_agent.py`, which runs the loop against a fake screen and a scripted model.
