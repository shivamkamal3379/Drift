# Drift

An open-source, real-time computer-use agent. Tell it what you want, by typing or talking, and watch it operate your desktop. Inspired by the interaction style of OpenAI's Skydive for ChatGPT on Mac, but **Windows-first**, cross-platform, and **bring your own model**.

> Drift is an independent project. It is not affiliated with or endorsed by OpenAI.

```
> drift run "open Notepad and write a shopping list: milk, eggs, bread"
  · Open Notepad via the Start menu.
  ▶ key(win)
  ▶ type('notepad')
  ▶ key(enter)
  ▶ wait(1.5s)
  · Notepad is open, typing the list.
  ▶ type('Shopping list\nmilk\neggs\nbread')
[done] Wrote the shopping list in Notepad.  (2 steps)
```

## How it works

Every step Drift takes a screenshot, sends it to a vision model together with your goal and its action log, and receives a **batch** of actions (click, type, key chords, scroll, drag, wait). Batching several confident actions per model call is what makes it feel fast. Then it re-observes and repeats until the model says it is done.

- **Windows-first**: per-monitor DPI awareness (correct clicks on 125%/150% displays), Start-menu-aware prompting, clipboard paste for Unicode text.
- **Pluggable models**: Anthropic, OpenAI, or any OpenAI-compatible endpoint (Ollama, LM Studio, vLLM, OpenRouter). Plain-JSON action protocol, so no provider-specific tool-calling needed.
- **Steerable**: type a follow-up while it works and it is picked up before the next step. Type `stop` to cancel.
- **Safe by default**: the model flags irreversible actions as risky (sending, deleting, buying, posting) and you confirm each one. Mouse-in-corner fail-safe. Never types passwords or codes; it asks you. On-screen text is treated as data, not instructions.
- **Voice (experimental)**: local push-to-talk transcription with faster-whisper.

## Install

```bash
pip install "drift-agent[anthropic]"      # or [openai], or [all]
# until it is on PyPI:
pip install "git+https://github.com/<you>/drift.git#egg=drift-agent[anthropic]"
```

Python 3.10+. Set a key (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY`), then:

```bash
drift doctor                                   # check your setup
drift run "open the Calculator and compute 17*23"
drift chat                                     # interactive, steer mid-task
drift chat --voice                             # push-to-talk
drift run --dry-run "..."                      # print planned actions, execute nothing
```

### Choosing a model

```bash
drift run --provider anthropic --model claude-sonnet-4-5 "..."
drift run --provider openai --model gpt-4.1 "..."
drift run --provider ollama --model qwen2.5vl "..."          # fully local
drift run --provider openai --base-url https://openrouter.ai/api/v1 --model <id> "..."
```

Defaults can be set with `DRIFT_PROVIDER`, `DRIFT_MODEL`, `DRIFT_BASE_URL`. Accuracy depends heavily on the model's visual grounding; small local models will miss small targets.

### Confirmation modes

`--confirm risky` (default) asks only for actions the model flags as risky. `always` asks before every action. `never` runs unattended: use it only in a throwaway VM.

## Safety, honestly

Drift controls your real mouse and keyboard and sends screenshots of your **entire screen** to the model provider you choose. Close anything sensitive first, prefer a separate user account or VM for anything unattended, and read each confirmation prompt. Model-flagged "risky" is a best effort, not a guarantee. Prompt injection from web pages and documents is a real risk for every computer-use agent; Drift's prompt tells the model to ignore it, which reduces but does not eliminate the problem.

## Roadmap

- Streaming/partial-plan execution (start step one while the model is still planning)
- Always-on-top overlay showing the cursor target and live plan
- Global hotkey to stop, plus a wake hotkey for voice
- Accessibility-tree (UIA) grounding on Windows to complement pixels
- Per-app allow/deny lists; macOS and Linux polish
- PyPI release

## Development

```bash
pip install -e ".[dev]"
pytest -q
```

Tests use fake screen, controller and model, so they run headless on any OS. PRs welcome.

## License

MIT
