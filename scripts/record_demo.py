"""Record a real, unedited demo video of Drift working on this PC.

    .venv\\Scripts\\pip install PySide6-Addons     (Qt Multimedia, for the MP4 encoder)
    .venv\\Scripts\\python scripts\\record_demo.py                 # built-in demo tasks
    .venv\\Scripts\\python scripts\\record_demo.py "open paint" "..."   # your own tasks
    .venv\\Scripts\\python scripts\\record_demo.py --manual 60      # just record 60 s while you use it

It records the primary screen to promo/drift-demo-<time>.mp4 (H.264, native resolution),
starts Drift with the island visible to the recorder, types each request into the island
the way a user does (Ctrl+Space, type, Enter) and waits for Drift to finish. Nothing is
sped up or faked. Don't touch the mouse or keyboard while it runs: Drift stops when you do.
Quit any running Drift from its tray menu first.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ctypes import wintypes  # noqa: E402

from PySide6.QtCore import Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtMultimedia import (QMediaCaptureSession, QMediaFormat, QMediaRecorder,  # noqa: E402
                                  QVideoFrame, QVideoFrameInput)
from PySide6.QtWidgets import QApplication  # noqa: E402

from drift import winput  # noqa: E402
from drift.config import HISTORY_FILE  # noqa: E402

FPS = 30
HOTKEYS = ("ctrl+space", "ctrl+alt+space")   # Drift falls back to the second if the first is taken

DEMO_TASKS = [
    "Open Notepad and write: Drift is an open-source AI agent for Windows. "
    "You talk, it sees your screen and does the work.",
    "Open YouTube and search for lofi hip hop",
    "Open the Calculator and work out 1234 times 56",
]


def history_count() -> int:
    try:
        return len(HISTORY_FILE.read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def parent_pid(pid: int) -> int:
    """Parent process id (the venv's pythonw.exe is a launcher that starts the real Python)."""
    import subprocess as sp
    out = sp.run(["powershell", "-NoProfile", "-Command",
                  f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').ParentProcessId"],
                 capture_output=True, text=True, creationflags=0x08000000).stdout.strip()
    return int(out) if out.isdigit() else 0


def drift_running() -> bool:
    h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, "Local\\DriftDesktopAgent")
    if h:
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    return False


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE), ("pt", wintypes.POINT)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HANDLE), ("hbmColor", wintypes.HANDLE)]


class Grabber:
    """GDI screen grab of the primary monitor, real mouse cursor drawn in, as a QImage."""

    def __init__(self):
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        for f in (g.CreateCompatibleDC, g.CreateDIBSection, g.SelectObject, u.GetDC):
            f.restype = wintypes.HANDLE
        g.CreateCompatibleDC.argtypes = [wintypes.HANDLE]
        g.SelectObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        g.BitBlt.argtypes = [wintypes.HANDLE] + [ctypes.c_int] * 4 + [wintypes.HANDLE] + \
            [ctypes.c_int] * 2 + [wintypes.DWORD]
        u.DrawIconEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_int, wintypes.HANDLE] + \
            [ctypes.c_int] * 2 + [wintypes.UINT, wintypes.HANDLE, wintypes.UINT]
        u.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(ICONINFO)]
        g.DeleteObject.argtypes = [wintypes.HANDLE]
        self.u, self.g = u, g
        self.w = u.GetSystemMetrics(0) // 2 * 2
        self.h = u.GetSystemMetrics(1) // 2 * 2
        self.screen_dc = u.GetDC(None)
        self.dc = g.CreateCompatibleDC(self.screen_dc)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), self.w, -self.h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        g.CreateDIBSection.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        self.bmp = g.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        g.SelectObject(self.dc, self.bmp)
        self.hotspots: dict[int, tuple[int, int]] = {}

    def grab(self) -> QImage:
        SRCCOPY, CAPTUREBLT, DI_NORMAL = 0x00CC0020, 0x40000000, 0x0003
        self.g.BitBlt(self.dc, 0, 0, self.w, self.h, self.screen_dc, 0, 0, SRCCOPY | CAPTUREBLT)
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if self.u.GetCursorInfo(ctypes.byref(ci)) and ci.flags & 1 and ci.hCursor:
            hx, hy = self._hotspot(ci.hCursor)
            self.u.DrawIconEx(self.dc, ci.pt.x - hx, ci.pt.y - hy, ci.hCursor, 0, 0, 0, None, DI_NORMAL)
        buf = (ctypes.c_char * (self.w * self.h * 4)).from_address(self.bits.value)
        return QImage(bytes(buf), self.w, self.h, self.w * 4, QImage.Format.Format_RGB32)

    def _hotspot(self, hcur) -> tuple[int, int]:
        if hcur not in self.hotspots:
            ii = ICONINFO()
            if self.u.GetIconInfo(hcur, ctypes.byref(ii)):
                for b in (ii.hbmMask, ii.hbmColor):
                    if b:
                        self.g.DeleteObject(b)
                self.hotspots[hcur] = (ii.xHotspot, ii.yHotspot)
            else:
                self.hotspots[hcur] = (0, 0)
        return self.hotspots[hcur]


class Director:
    def __init__(self, app: QApplication, out: Path, tasks: list[str], manual: float):
        self.app, self.out, self.tasks, self.manual = app, out, list(tasks), manual
        self.proc: subprocess.Popen | None = None
        self.grabber = Grabber()
        self.session = QMediaCaptureSession()
        self.input = QVideoFrameInput()
        self.session.setVideoFrameInput(self.input)
        self.rec = QMediaRecorder()
        self.session.setRecorder(self.rec)
        fmt = QMediaFormat(QMediaFormat.FileFormat.MPEG4)
        fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
        self.rec.setMediaFormat(fmt)
        self.rec.setQuality(QMediaRecorder.Quality.VeryHighQuality)
        self.rec.setVideoFrameRate(FPS)
        self.rec.setOutputLocation(QUrl.fromLocalFile(str(out)))
        self.rec.errorOccurred.connect(lambda e, msg: print("recorder error:", msg, flush=True))
        self.rec.recorderStateChanged.connect(self._state)
        self.tick = QTimer()
        self.tick.setTimerType(Qt.TimerType.PreciseTimer)
        self.tick.setInterval(1000 // FPS)
        self.tick.timeout.connect(self._frame)
        self.frames = self.dropped = 0
        self.drift_pids: set[int] = set()
        self.started = 0.0

    def _state(self, st):
        if st == QMediaRecorder.RecorderState.StoppedState and self.started:
            print(f"saved {self.out}", flush=True)
            self.app.quit()

    def _frame(self):
        now = time.monotonic() - self.started
        frame = QVideoFrame(self.grabber.grab())
        frame.setStartTime(int(now * 1e6))
        frame.setEndTime(int((now + 1 / FPS) * 1e6))
        if self.input.sendVideoFrame(frame):
            self.frames += 1
        else:
            self.dropped += 1

    def begin(self):
        self.rec.record()
        self.started = time.monotonic()
        self.tick.start()
        print("recording...", flush=True)
        if self.manual:
            QTimer.singleShot(int(self.manual * 1000), self.finish)
            return
        env = {**os.environ, "DRIFT_SHOW_IN_RECORDINGS": "1"}
        pyw = Path(sys.executable).with_name("pythonw.exe")
        self.proc = subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-m", "drift"],
                                     cwd=str(ROOT), env=env)
        QTimer.singleShot(12000, self.next_task)     # island fades in, Claude warms up

    def next_task(self):
        if not self.tasks:
            QTimer.singleShot(3500, self.finish)
            return
        task = self.tasks.pop(0)
        print("task:", task, flush=True)
        self.before = history_count()
        self._open(task, list(HOTKEYS))

    def drift_focused(self) -> bool:
        """True only if the foreground window belongs to the Drift we started."""
        pid = window_pid(ctypes.windll.user32.GetForegroundWindow())
        if not pid or not self.proc:
            return False
        if pid in self.drift_pids:
            return True
        if pid == self.proc.pid or parent_pid(pid) == self.proc.pid:
            self.drift_pids.add(pid)
            return True
        return False

    def _open(self, task: str, hotkeys: list[str]):
        if not hotkeys:
            self.abort("Couldn't open Drift's text box (Ctrl+Space and Ctrl+Alt+Space both failed). "
                       "Nothing was typed.")
            return
        winput.press(hotkeys[0])
        QTimer.singleShot(1100, lambda: self._typed_if_focused(task, hotkeys))

    def _typed_if_focused(self, task: str, hotkeys: list[str]):
        if self.drift_focused():
            self._type(task, 0)
            return
        print(f"  {hotkeys[0]} didn't focus the island, trying the next shortcut", flush=True)
        self._open(task, hotkeys[1:])

    def _type(self, task: str, i: int):
        if i % 8 == 0 and not self.drift_focused():   # never type into anything else
            self.abort("Focus left Drift's island while typing. Stopped.")
            return
        if i < len(task):        # one character per tick: human pace, and frames keep flowing
            winput.type_text(task[i])
            QTimer.singleShot(38, lambda: self._type(task, i + 1))
            return
        QTimer.singleShot(700, self._send)

    def _send(self):
        if not self.drift_focused():
            self.abort("Focus left Drift's island before Enter. Stopped.")
            return
        winput.press("enter")
        self.deadline = time.monotonic() + 180
        QTimer.singleShot(1500, self._wait_done)

    def _wait_done(self):
        if history_count() > self.before or time.monotonic() > self.deadline:
            QTimer.singleShot(4000, self.next_task)    # let the answer show
        else:
            QTimer.singleShot(500, self._wait_done)

    def abort(self, why: str):
        print("STOPPED:", why, flush=True)
        self.tasks.clear()
        self.finish()

    def finish(self):
        self.tick.stop()
        secs = time.monotonic() - self.started
        print(f"stopping after {secs:.0f} s: {self.frames} frames ({self.frames / secs:.1f} fps), "
              f"{self.dropped} dropped", flush=True)
        self.rec.stop()
        if self.proc:
            self.proc.terminate()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tasks", nargs="*", help="requests to type into Drift (default: a built-in demo)")
    ap.add_argument("--manual", type=float, default=0, metavar="SECONDS",
                    help="only record the screen for this long; you drive Drift yourself")
    ap.add_argument("--out", default="", help="output .mp4 path")
    args = ap.parse_args()
    if not args.manual and drift_running():
        print("Drift is already running. Quit it from its tray menu, then run this again.")
        return 1
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    out = Path(args.out) if args.out else ROOT / "promo" / time.strftime("drift-demo-%Y%m%d-%H%M%S.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    d = Director(app, out.resolve(), args.tasks or DEMO_TASKS, args.manual)
    QTimer.singleShot(1500, d.begin)
    app.exec()
    if d.proc and not args.manual:
        subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")), "-m", "drift"], cwd=str(ROOT))
        print("restarted Drift normally (island hidden from screenshots again)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
