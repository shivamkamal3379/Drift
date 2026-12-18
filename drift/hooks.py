"""Global hotkeys (RegisterHotKey) and a low-level keyboard hook on one thread.

The hook never swallows input. It only watches for:
  * Esc pressed twice within ESC_WINDOW seconds by the user -> stop everything
  * any other key the user presses (not injected by us) -> takeover signal
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
LLKHF_INJECTED = 0x10
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
ESC_WINDOW = 0.8

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
         "win": MOD_WIN}


def parse_hotkey(spec: str) -> tuple[int, int]:
    from .winput import _vk_for
    mods, vk = 0, None
    for part in spec.lower().split("+"):
        part = part.strip()
        if part in _MODS:
            mods |= _MODS[part]
        else:
            vk, _ = _vk_for(part)
    if vk is None:
        raise ValueError(f"hotkey {spec!r} has no key")
    return mods | MOD_NOREPEAT, vk


class InputWatcher:
    def __init__(self, on_hotkey, on_esc_twice, on_user_key):
        self.on_hotkey = on_hotkey          # (name) -> None
        self.on_esc_twice = on_esc_twice    # () -> None
        self.on_user_key = on_user_key      # (vk) -> None
        self._hotkeys: dict[int, str] = {}
        self._wanted: list[tuple[str, str]] = []
        self._tid = 0
        self._last_esc = 0.0
        self._proc = HOOKPROC(self._hook)
        self._hook_handle = None
        self.registered: dict[str, str] = {}
        self.failed: list[str] = []
        self._ready = threading.Event()

    def start(self, hotkeys: list[tuple[str, str]]) -> None:
        """hotkeys: [(name, spec), ...]; spec like 'ctrl+space'."""
        self._wanted = hotkeys
        t = threading.Thread(target=self._run, name="input-watcher", daemon=True)
        t.start()
        self._ready.wait(3)

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def _hook(self, n_code, w_param, l_param):
        try:
            if n_code == 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (kb.flags & LLKHF_INJECTED):
                    if kb.vkCode == 0x1B:
                        now = time.monotonic()
                        if now - self._last_esc <= ESC_WINDOW:
                            self._last_esc = 0.0
                            self.on_esc_twice()
                        else:
                            self._last_esc = now
                    else:
                        self.on_user_key(kb.vkCode)
        except Exception:
            pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        for i, (name, spec) in enumerate(self._wanted, start=1):
            try:
                mods, vk = parse_hotkey(spec)
                if user32.RegisterHotKey(None, i, mods, vk):
                    self._hotkeys[i] = name
                    self.registered[name] = spec
                else:
                    self.failed.append(spec)
            except ValueError:
                self.failed.append(spec)
        self._hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc,
                                                     kernel32.GetModuleHandleW(None), 0)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in self._hotkeys:
                try:
                    self.on_hotkey(self._hotkeys[msg.wParam])
                except Exception:
                    pass
        if self._hook_handle:
            user32.UnhookWindowsHookEx(self._hook_handle)
        for i in self._hotkeys:
            user32.UnregisterHotKey(None, i)
