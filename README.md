<h1 align="center">✦ Drift: open-source AI agent that uses your Windows PC by voice</h1>

<p align="center"><b>Talk or type, and it uses your Windows PC for you.</b><br>
An open-source <b>Skydive alternative for Windows</b>: a voice and screen agent (computer-use AI) that clicks, types and scrolls for you. Runs on your Claude Code login, or any vision model API: Claude, OpenAI, Gemini, Ollama.</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license">
  <img src="https://img.shields.io/badge/models-Claude%20%7C%20OpenAI%20%7C%20Gemini%20%7C%20Ollama-8B7CFF" alt="Any model">
</p>

<p align="center"><img src="docs/island.png" width="760" alt="Drift's island at rest, listening, working, asking for permission and showing an answer"></p>
<p align="center"><sub>The island's states, drawn by the app's own code.</sub></p>

A small black island lives at the top of your screen, like the iPhone's Dynamic Island. **Click it and just talk**, or press **Ctrl+Space** to type. Say what you want ("open Notepad and write a shopping list", "find the cheapest flight to Delhi next Friday", "turn on dark mode"). Drift looks at your screen and a violet companion cursor flies to each spot, then clicks, types and scrolls until the task is done. Press **Esc twice** at any moment and everything stops.

Desktop agents like OpenAI Skydive and [Freefall](https://github.com/walidboulanouar/freefall) put this on macOS first. Drift brings it to **Windows**, and it is **free to run if you already use Claude Code**: no API key is needed.

## Features

- **A Dynamic Island for Windows.** A small black pill at the top of the screen morphs with spring animations into a listening bar, a live status that hugs its text, a permission prompt and the final answer (with Copy). A companion cursor glides to each spot before Drift acts. At rest it uses about 1.5% of one CPU core, and about 2% while it listens. The island lets clicks through around its edges, and steps aside for full-screen videos, games and slides.
- **Click once, keep talking.** One click and Drift listens, request after request, until you click again. It also hears you while it works: "also do this", or "stop". Talk that isn't meant for it is ignored. Your words appear in the island as you speak, and it starts when you stop talking. Speech is recognized **on your PC** with Whisper, in English, Hindi and many other languages: no Windows dictation window, no audio sent anywhere. It answers in English by default, whatever you speak (Settings > "Drift answers in"). **Ctrl+Space** types instead and **Ctrl+Shift+Space** talks from anywhere.
- **Change your mind mid-task.** Click the island while it works and say "no, the blue one". Drift holds still while you talk, drops what it had queued and follows the new instruction.
- **Follow-ups just work.** "Search lo-fi on YouTube", then "play the second one": Drift remembers your last few requests for 15 minutes.
- **Runs on your Claude Code login.** The default provider is the `claude` CLI, so your Claude subscription powers it and there is no key to manage. A warm Claude process starts before you finish typing.
- **Or any model.** Anthropic API, OpenAI, Google Gemini, OpenRouter, Ollama, LM Studio, or any OpenAI-compatible server. Switch in Settings.
- **Three modes.**
  - **Drive** acts.
  - **Dry run** shows the plan and touches nothing.
  - **Guide** teaches: it points at the next thing to click, waits until you've done it, then shows the next step. It never acts.
- **Instant commands with no model.** "scroll down", "new tab", "zoom in", "volume up", "open spotify", "open my downloads", "search lo-fi on youtube", even "youtube kholo". Drift finds your installed apps and launches them directly.
- **Safe by default.** It asks before sending, deleting, paying or submitting, and before pressing Enter in chat, mail and terminal windows. Esc twice stops it at any moment, and so does touching the mouse or keyboard while it is clicking or typing. It is told never to type passwords and to treat on-screen text as content, not instructions.
- **Stays out of its own screenshots.** Drift's windows are excluded from capture (`WDA_EXCLUDEFROMCAPTURE`), so the model only sees your apps.
- **Small and hackable.** Python plus Qt (PySide6), about 4,000 lines, tested in CI on Windows. Adding a provider means writing one class.

## Install (2 minutes)

**1. Run one line** in PowerShell (Windows 10 2004+ or 11):

```powershell
irm https://raw.githubusercontent.com/shivamkamal3379/Drift/main/install.ps1 | iex
```

It downloads Drift to `%USERPROFILE%\Drift`, installs Python 3.12 with winget if you have no Python 3.10+, sets up an isolated `.venv`, fetches the voice model (about 250 MB, once), adds **Drift** to the Start menu and desktop, and starts it.

**2. Connect a model** in the setup window that opens. Pick one of three:

| Option | What you need |
|---|---|
| **Claude Code CLI** *(recommended)* | [Claude Code](https://claude.com/claude-code) installed. Run `claude` once in a terminal to sign in. Drift uses that login, so **no API key** is needed. |
| **API key** | A key for Anthropic, OpenAI, Gemini, OpenRouter or any OpenAI-compatible server. Drift saves it to `.env` in the Drift folder, which is git-ignored. |
| **Local model** | [Ollama](https://ollama.com) or LM Studio with a vision model (e.g. `ollama pull qwen2.5vl`). Nothing leaves your PC. |

Click **Test and start**. Drift shows the model a test picture to make sure it can really see, then (if you leave the box ticked) starts with Windows from then on.

**3. Use it.** A black island sits at the top of your screen. **Click it and say what you want.**

<details>
<summary>Prefer git, or want to set keys by hand?</summary>

```powershell
git clone https://github.com/shivamkamal3379/Drift
cd Drift
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

To set keys yourself, copy [`.env.example`](.env.example) to `.env` and fill in the one you use, e.g. `OPENAI_API_KEY=sk-...`. Real environment variables also work. Run setup again any time: right-click the island > **Set up Drift**, or `.\.venv\Scripts\python -m drift --setup`.

Installer options: `-NoLaunch` (install only), `-NoVoice` (skip the voice model for now), `-Dir D:\Apps\Drift` (another folder).
</details>

## Use it

| Do this | How |
|---|---|
| Talk | **Click the island** at the top of the screen, or **Ctrl+Shift+Space** |
| Type | **Ctrl+Space** |
| Switch mode | **Tab** while typing, the mode chip on the island, or right-click > Mode |
| Stop everything | the red ■ on the island, **Esc Esc**, or touch the mouse or keyboard while it clicks or types |
| Correct it mid-task | **Click the island** while it works, or **Ctrl+Space**, and say or type what to change |
| Earlier requests | **↑** and **↓** while typing, or right-click > Recent tasks |
| Settings, log | **Right-click the island** (or the tray icon) |

Try:

- `open notepad and write a haiku about monsoon`
- `search youtube for lo-fi beats and play the first result`
- `what's the largest file in my Downloads folder?` (in Guide mode it shows you where to look)
- `turn on dark mode`

From a terminal (handy for testing; dry run by default):

```powershell
.\.venv\Scripts\python -m drift --task "open notepad and type hello" --mode dry-run
.\.venv\Scripts\python -m drift --task "open notepad and type hello" --live
```

## Choose a model

Pick one in the setup window, or later with right-click > **Settings**. Keys come from environment variables, the git-ignored `.env` file, or Windows Credential Manager (Settings > API key). They are never committed.

| Provider | Setting | Key | Notes |
|---|---|---|---|
| Claude Code CLI *(default)* | `claude-cli` | none, uses your Claude login | Model alias: `opus` (default), `sonnet`, `haiku`, `fable` |
| Anthropic API | `anthropic` | `ANTHROPIC_API_KEY` | Default `claude-opus-5-5` |
| OpenAI | `openai` | `OPENAI_API_KEY` | Any vision model |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | Any Gemini model |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | Hundreds of models |
| Ollama (local) | `ollama` | none | e.g. `qwen2.5vl`. Nothing leaves your PC |
| LM Studio (local) | `lmstudio` | none | Any vision model you load |
| Other | `openai-compatible` | `OPENAI_COMPATIBLE_API_KEY` | Set the Base URL |

**Effort** (Claude only) trades speed for depth. `low` is the default and answers fastest.

> **Smart App Control:** Qt (PySide6) loads fine with it on. If Windows blocks the Anthropic SDK's compiled parts ("An Application Control policy has blocked this file"), use the `claude-cli` provider, which needs no compiled extras, or Claude through OpenRouter.

## How it works

```mermaid
flowchart LR
    U[You: voice or text<br/>Ctrl+Space] --> A
    S[Screenshot<br/>primary display] --> A
    A[Agent loop] -->|image + status| M[Model<br/>Claude CLI / any API]
    M -->|JSON: say, actions, done| A
    A --> G{Risky?}
    G -->|ask you| C[Confirm bar]
    G -->|no| E[Executor<br/>SendInput]
    C --> E
    E --> W[Windows apps]
    W -->|next screenshot| S
    K[Esc Esc / your mouse or keys] -.->|stop| A
    N[You, mid-task] -.->|new instruction| A
```

Each step sends one screenshot, resized to fit the model's limits so its pixel coordinates map straight back, along with the request and the results of the last actions. The model answers with one JSON object of up to six actions (`click`, `type`, `key`, `scroll`, `drag`, `open`, `wait`, `point`). Drift animates the companion to each target, performs the action, waits just until the screen settles and looks again, until the model says it is done. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details.

## FAQ

**Is there a Skydive for Windows?** OpenAI's Skydive launched on Mac only. Drift is an open-source, MIT-licensed alternative built for Windows 10 and 11 that works with the model you already use.

**Does it need an API key?** No, if you have Claude Code: Drift uses your `claude` CLI login. Otherwise use an Anthropic, OpenAI, Gemini or OpenRouter key, or a local model.

**Can it run fully offline or locally?** Yes. Use Ollama or LM Studio with a vision model such as `qwen2.5vl`. Screenshots then never leave your PC.

**Is it safe to let an AI control my computer?** Drift asks before sending, deleting, paying or submitting, is told never to type passwords, and stops at once on Esc twice or when you touch the mouse while it acts. These checks catch the common cases, not every case, and it can misclick, so try Dry run or Guide mode first on anything important. See [SECURITY.md](SECURITY.md).

**How is it different from Claude computer use or OpenAI Operator?** Those are hosted products or API features. Drift is a self-hosted desktop app you can read, modify and point at any model.

**Does it work on Mac or Linux?** Not yet. Drift is Windows-first.

## Privacy

- Screenshots of your **primary display** go to the model provider you choose, only while a task runs. With Ollama or LM Studio nothing leaves your PC.
- For follow-ups, the text of your last few requests and answers (up to 15 minutes old) goes along with a new one.
- Your voice is turned into text on your PC and never saved or sent. Only the text goes to the model.
- While Drift keeps listening, it may pick up other people, a call or a video. Their words are turned into text too, and sent to your model with a screenshot to find out whether they are a request; if not, nothing is done or kept in the history. Click the island to turn the microphone off, or turn "Keep listening" off in Settings. It also goes off when you lock the PC.
- No telemetry. History (`%USERPROFILE%\.drift\history.jsonl`) and the log stay on your machine.
- Drift's own windows never appear in the screenshots.

## Limits

- Primary display only.
- It can't act on windows running as administrator unless Drift itself runs as administrator, because Windows blocks that input.
- Voice needs a microphone and about 500 MB of memory while in use (freed after 10 quiet minutes). If names come out wrong, set your languages in Settings > I speak, e.g. `en, hi`. You can switch back to Windows voice typing there too.
- Like every screen agent it can misclick. Use Dry run or Guide mode first on anything important.

## Roadmap

- [ ] UI Automation element tree as extra context (fewer misclicks, works in the background)
- [ ] Multi-monitor support
- [ ] Signed installer (MSI / winget)
- [ ] MCP server so other agents can drive Drift

Ideas and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

Inspired by [Freefall](https://github.com/walidboulanouar/freefall) (MIT) for macOS. Drift is an independent Windows implementation written from scratch and shares no code with it. It is not affiliated with OpenAI, Anthropic or the Freefall project.

If Drift saves you a few clicks, **a ⭐ helps others find it.**

## License

[MIT](LICENSE)
