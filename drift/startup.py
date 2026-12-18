"""Start Drift when Windows starts: a shortcut in the user's Startup folder."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000


def startup_shortcut() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Drift.lnk"


def is_enabled() -> bool:
    return startup_shortcut().exists()


def launcher() -> tuple[str, str, str]:
    """(target, arguments, working dir) that start Drift without a console window."""
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    root = Path(__file__).resolve().parents[1]
    return str(pyw if pyw.exists() else exe), "-m drift", str(root)


def set_enabled(on: bool) -> None:
    lnk = startup_shortcut()
    if not on:
        lnk.unlink(missing_ok=True)
        return
    target, args, wd = launcher()
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
          "$s.TargetPath=$env:TGT;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:WD;"
          "$s.Description='Drift';$s.Save()")
    env = {**os.environ, "LNK": str(lnk), "TGT": target, "ARGS": args, "WD": wd}
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                   capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW, check=False)
