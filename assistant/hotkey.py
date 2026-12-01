"""A system-wide hotkey: Control+Option+M mutes and unmutes the microphone.

macOS gives a program a global hotkey through an old but dependable system
call ("RegisterEventHotKey"). It needs no extra permission, but it needs a
small waiting loop of its own on the program's main thread. The assistant's
main thread is busy, so this file runs as a tiny helper program:

    python -m assistant.hotkey

Each time the keys are pressed it prints one line, "pressed". The assistant
starts the helper, reads those lines, and stops the helper when it quits.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading

KEY_M = 46                      # the M key
CONTROL, OPTION = 0x1000, 0x0800
HOTKEY_LABEL = "Control+Option+M"
_KEYBOARD_EVENTS = 0x6B657962   # 'keyb'
_HOTKEY_PRESSED = 5


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventType(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def register(on_press) -> tuple[bool, object]:
    """Register the hotkey in this process. Returns (worked, things to keep alive)."""
    if sys.platform != "darwin":
        return False, None
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
    carbon.InstallEventHandler.argtypes = [
        ctypes.c_void_p, _HANDLER, ctypes.c_uint32, ctypes.POINTER(_EventType),
        ctypes.c_void_p, ctypes.c_void_p]
    carbon.InstallEventHandler.restype = ctypes.c_int32
    carbon.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32, ctypes.c_uint32, _HotKeyID, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p)]
    carbon.RegisterEventHotKey.restype = ctypes.c_int32

    def handler(_call, _event, _data) -> int:
        on_press()
        return 0

    callback = _HANDLER(handler)
    target = carbon.GetApplicationEventTarget()
    kind = _EventType(_KEYBOARD_EVENTS, _HOTKEY_PRESSED)
    installed = carbon.InstallEventHandler(target, callback, 1, ctypes.byref(kind), None, None)
    reference = ctypes.c_void_p()
    registered = carbon.RegisterEventHotKey(KEY_M, CONTROL | OPTION, _HotKeyID(0x41535354, 1),
                                            target, 0, ctypes.byref(reference))
    return installed == 0 and registered == 0, (carbon, callback, reference)


def main() -> int:
    def pressed() -> None:
        print("pressed", flush=True)

    worked, keep = register(pressed)
    if not worked:
        print("failed", flush=True)
        return 1
    print("ready", flush=True)
    keep[0].RunApplicationEventLoop()       # waits here for key presses
    return 0


class HotkeyHelper:
    """Starts the helper program and calls "on_press" for every key press."""

    def __init__(self, on_press):
        self._on_press = on_press
        self._process: subprocess.Popen | None = None
        self.ready = False
        self.problem = ""

    def start(self) -> None:
        if sys.platform != "darwin":
            self.problem = "The mute hotkey works on macOS only."
            return
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-m", "assistant.hotkey"], stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True)
        except OSError as exc:
            self.problem = str(exc)
            return
        threading.Thread(target=self._read, daemon=True, name="mute-hotkey").start()

    def _read(self) -> None:
        for line in self._process.stdout:
            word = line.strip()
            if word == "ready":
                self.ready = True
            elif word == "failed":
                self.problem = f"macOS did not give out {HOTKEY_LABEL}. Another app may use it."
            elif word == "pressed":
                try:
                    self._on_press()
                except Exception:
                    pass
        self.ready = False

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()


if __name__ == "__main__":
    sys.exit(main())
