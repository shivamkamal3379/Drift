# Contributing to Drift

Thanks for helping! Bug reports, model providers, new actions and docs are all welcome.

## Setup

```powershell
git clone https://github.com/shivamkamal3379/Drift
cd Drift
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m ruff check drift tests
```

Run the app with a console, so errors are visible:

```powershell
.\.venv\Scripts\python -m drift
```

Try a change safely from the terminal. Dry run touches nothing:

```powershell
.\.venv\Scripts\python -m drift --task "open the Settings app" --mode dry-run
```

The log is at `%USERPROFILE%\.drift\drift.log`.

## Guidelines

- Keep it dependency-light. Use `ctypes` for Windows APIs rather than adding packages.
- The Qt UI only runs on the main thread. Other threads use `UI.post()` / `UI.call()`.
- Safety first: new actions that can send, delete, pay or submit must go through `_confirm_if_risky`.
- Add unit tests for logic that needs no screen (parsing, mapping, providers).
- See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how the pieces fit.

## Reporting a bug

Include your Windows version, the provider and model, the mode, what you asked, and the last lines of the log. **Remove anything private from the log first**, because it contains the model's replies.

## Recording a demo

`scripts/record_demo.py` records a real-time MP4 of Drift doing a few tasks (it types each request into the island the way a user would). It needs Qt Multimedia: `.\.venv\Scripts\pip install PySide6-Addons`. Quit Drift from the tray first, then run `.\.venv\Scripts\python scripts\record_demo.py`, or pass your own requests as arguments. Videos go to `promo/`, which is git-ignored.
