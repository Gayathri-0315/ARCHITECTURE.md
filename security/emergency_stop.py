"""Global emergency stop hotkey (architecture section 12).

Minimal and independent: this module imports nothing from voice/ or
intelligence/. It registers a system-wide hotkey with the Windows
``RegisterHotKey`` API on its own thread and, when pressed:

1. sets ``triggered`` (an Event any loop can poll),
2. runs every registered callback immediately on the hotkey thread, so
   components can abort playback, close streams or cancel generation without
   waiting for a poll,
3. on a second press within ``double_press_s`` sets ``exit_requested``.

Callbacks must be quick and must not raise; exceptions are logged and ignored.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0xA11D

_MODIFIERS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
_NAMED_KEYS = {"space": 0x20, "esc": 0x1B, "escape": 0x1B, "pause": 0x13, "tab": 0x09, "enter": 0x0D}
_NAMED_KEYS.update({f"f{i}": 0x6F + i for i in range(1, 13)})


class HotkeyError(RuntimeError):
    pass


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl+alt+q' -> (modifier mask, virtual-key code)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise HotkeyError(f"hotkey {spec!r} needs at least one modifier and a key")
    mods = 0
    for part in parts[:-1]:
        if part not in _MODIFIERS:
            raise HotkeyError(f"unknown modifier {part!r} in {spec!r}")
        mods |= _MODIFIERS[part]
    key = parts[-1]
    if key in _NAMED_KEYS:
        vk = _NAMED_KEYS[key]
    elif len(key) == 1 and (key.isalpha() or key.isdigit()):
        vk = ord(key.upper())
    else:
        raise HotkeyError(f"unknown key {key!r} in {spec!r}")
    return mods, vk


class EmergencyStop:
    def __init__(self, hotkey: str = "ctrl+alt+q", double_press_s: float = 2.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.hotkey = hotkey
        self.modifiers, self.vk = parse_hotkey(hotkey)
        self.double_press_s = double_press_s
        self._clock = clock
        self.triggered = threading.Event()
        self.exit_requested = threading.Event()
        self.ready = threading.Event()
        self.error: str | None = None
        self.press_count = 0
        self._last_press: float | None = None
        self._callbacks: list[Callable[[], None]] = []
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._lock = threading.Lock()

    # -- public API ----------------------------------------------------------
    def on_trigger(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def reset(self) -> None:
        """Clear ``triggered`` so the loop can resume after a single press."""
        self.triggered.clear()

    def start(self, timeout: float = 2.0) -> bool:
        """Start the listener thread. Returns True if the hotkey registered."""
        if sys.platform != "win32":
            self.error = "RegisterHotKey is Windows-only"
            self.ready.set()
            return False
        self._thread = threading.Thread(target=self._run, name="emergency-stop", daemon=True)
        self._thread.start()
        self.ready.wait(timeout)
        if self.error:
            log.error("emergency stop hotkey %s not registered: %s", self.hotkey, self.error)
            return False
        log.info("emergency stop armed: %s (press twice within %.0fs to exit)", self.hotkey, self.double_press_s)
        return True

    def stop(self) -> None:
        if self._thread and self._thread_id is not None and self._thread.is_alive():
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=2.0)
        self._thread = None

    # -- internals -----------------------------------------------------------
    def _handle_press(self) -> None:
        """Called on every hotkey press (any thread). Pure logic, unit tested."""
        now = self._clock()
        self.press_count += 1
        if self._last_press is not None and (now - self._last_press) <= self.double_press_s:
            self.exit_requested.set()
        self._last_press = now
        self.triggered.set()
        with self._lock:
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:  # never let one callback block the others
                log.exception("emergency stop callback failed")
        log.warning("EMERGENCY STOP pressed (%s)%s", self.hotkey,
                    " - exit requested" if self.exit_requested.is_set() else "")

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers | MOD_NOREPEAT, self.vk):
            code = kernel32.GetLastError()
            self.error = f"RegisterHotKey failed (error {code}); another program may own {self.hotkey}"
            self.ready.set()
            return
        self.ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self._handle_press()
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)
            log.info("emergency stop hotkey released")


def simulate_hotkey_press(spec: str) -> None:
    """Synthesize the key combination with keybd_event. Windows only, for tests."""
    mods, vk = parse_hotkey(spec)
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN = 0x11, 0x12, 0x10, 0x5B
    held = [m for flag, m in ((MOD_CONTROL, VK_CONTROL), (MOD_ALT, VK_MENU), (MOD_SHIFT, VK_SHIFT), (MOD_WIN, VK_LWIN)) if mods & flag]
    for k in held:
        user32.keybd_event(k, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    for k in reversed(held):
        user32.keybd_event(k, 0, KEYEVENTF_KEYUP, 0)
