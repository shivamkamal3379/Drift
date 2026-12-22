"""Global hotkeys (RegisterHotKey) and a low-level keyboard hook on one thread.

The hook never swallows input. It only watches for:
  * Esc pressed twice within ESC_WINDOW seconds by the user -> stop everything
  * any other key the user presses (not injected by us) -> takeover signal
    (bare modifiers, media keys and Drift's own hotkeys don't count)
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
# ctrl/shift/alt/win on their own, caps lock, and volume/media keys never mean "I'm taking over"
IGNORED_KEYS = {0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, *range(0xA0, 0xB8)}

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
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)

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
        self._combos: set[tuple[int, int]] = set()
        self._wanted: list[tuple[str, str | list[str]]] = []
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._last_esc = 0.0
        self._proc = HOOKPROC(self._hook)
        self._hook_handle = None
        self.registered: dict[str, str] = {}
        self.failed: list[str] = []
        self._ready = threading.Event()

    def start(self, hotkeys: list[tuple[str, str | list[str]]]) -> None:
        """hotkeys: [(name, spec or [spec, fallback, ...]), ...]; spec like 'ctrl+space'.

        The first spec no other app holds is used; see `registered` for the result."""
        self._wanted = hotkeys
        self._thread = threading.Thread(target=self._run, name="input-watcher", daemon=True)
        self._thread.start()
        self._ready.wait(3)

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            if self._thread and self._thread is not threading.current_thread():
                self._thread.join(2)     # hotkeys are free again once this returns
            self._tid = 0

    @staticmethod
    def _held_mods() -> int:
        def down(vk):
            return user32.GetAsyncKeyState(vk) & 0x8000
        return ((MOD_CONTROL if down(0x11) else 0) | (MOD_SHIFT if down(0x10) else 0)
                | (MOD_ALT if down(0x12) else 0) | (MOD_WIN if down(0x5B) or down(0x5C) else 0))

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
                    elif kb.vkCode not in IGNORED_KEYS and (self._held_mods(), kb.vkCode) not in self._combos:
                        self.on_user_key(kb.vkCode)
        except Exception:
            pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        for i, (name, specs) in enumerate(self._wanted, start=1):
            for spec in [specs] if isinstance(specs, str) else specs:
                try:
                    mods, vk = parse_hotkey(spec)
                except ValueError:
                    self.failed.append(spec)
                    continue
                if user32.RegisterHotKey(None, i, mods, vk):
                    self._hotkeys[i] = name
                    self._combos.add((mods & ~MOD_NOREPEAT, vk))
                    self.registered[name] = spec
                    break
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
