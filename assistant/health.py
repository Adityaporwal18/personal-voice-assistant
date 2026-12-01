"""Health: is each part working? Shown as a panel in Settings, with a Test button.

"status()" only looks at what is already known and costs nothing.
"test()" really tries the part: it listens to the microphone for a moment,
takes one camera picture, opens a connection to the internet, or sends a
one-word request to an AI service.
"""

from __future__ import annotations

import socket
import time

import numpy as np

from .providers.base import ProviderError

PARTS = ["microphone", "camera", "internet"]


def _item(part: str, label: str, ok: bool | None, detail: str) -> dict:
    """ok: True (green), False (red) or None (not tested yet, grey)."""
    return {"part": part, "label": label, "ok": ok, "detail": detail}


def status(core, runtime) -> list[dict]:
    """The state of every part, from what is already known."""
    items = []
    loop = runtime.loop if runtime is not None else None
    problems = runtime.problems if runtime is not None else {}
    if loop is None:
        items.append(_item("microphone", "Microphone", False,
                           problems.get("microphone", "The microphone loop is not running.")))
    elif core.settings.get("mic_muted"):
        items.append(_item("microphone", "Microphone", None, "Muted by you."))
    elif loop.silent:
        items.append(_item("microphone", "Microphone", False,
                           "It gives only silence. Allow the microphone for your terminal app "
                           "in System Settings, Privacy and Security."))
    elif hasattr(loop.mic, "alive") and not loop.mic.alive():
        items.append(_item("microphone", "Microphone", False, "It has stopped giving sound."))
    else:
        restarts = loop.restarts["microphone"]
        items.append(_item("microphone", "Microphone", True,
                           "Listening." + (f" Restarted {restarts} times." if restarts else "")))

    camera = core.camera
    last = getattr(camera, "last_test", None) if camera is not None else None
    if camera is None:
        items.append(_item("camera", "Camera", False, problems.get("face", "Not loaded.")))
    elif last is None:
        items.append(_item("camera", "Camera", None, "Not tested yet. It is only switched on "
                                                      "for the moment a photo is taken."))
    else:
        items.append(_item("camera", "Camera", last["ok"], last["detail"]))

    online = core.router.is_online()
    items.append(_item("internet", "Internet", online,
                       "Connected." if online else "No connection. Only the offline AI works."))

    for row in core.router.status():
        if not row["configured"]:
            ok, detail = False, "Not set up (no key in .env, or the model is not downloaded)."
        elif row["resting"]:
            ok, detail = False, "Resting after an error: " + (row["last_error"] or "unknown")
        elif row["last_error"]:
            ok, detail = False, row["last_error"]
        else:
            ok, detail = True, "Ready." + ("" if row["in_mode"] else " Not used in this AI mode.")
        items.append(_item(row["name"], row["label"], ok, detail))
    return items


def test(core, runtime, part: str) -> dict:
    """Really try one part. Returns the same kind of line as status()."""
    started = time.time()
    if part == "microphone":
        loop = runtime.loop if runtime is not None else None
        if loop is None:
            return _item(part, "Microphone", False, "The microphone loop is not running.")
        if core.settings.get("mic_muted"):
            return _item(part, "Microphone", None, "Muted by you. Unmute it to test.")
        try:
            clip = loop.capture(1.0, timeout=4.0)
        except RuntimeError as exc:
            return _item(part, "Microphone", False, str(exc))
        level = float(np.sqrt(np.mean(clip ** 2))) if len(clip) else 0.0
        if not clip.any():
            return _item(part, "Microphone", False, "Only silence. macOS has not allowed the "
                                                    "microphone for your terminal app.")
        return _item(part, "Microphone", True,
                     f"Heard sound for one second (level {level * 100:.1f} of 100).")

    if part == "camera":
        camera = core.camera
        if camera is None:
            return _item(part, "Camera", False, "The camera is not loaded.")
        try:
            frame = camera.frame()
            result = {"ok": True, "detail": f"Took a {frame.shape[1]} by {frame.shape[0]} photo."}
        except Exception as exc:
            result = {"ok": False, "detail": str(exc)[:200]}
        camera.last_test = result
        return _item(part, "Camera", result["ok"], result["detail"])

    if part == "internet":
        try:
            socket.create_connection(("1.1.1.1", 443), timeout=3).close()
            return _item(part, "Internet", True,
                         f"Connected ({(time.time() - started) * 1000:.0f} ms).")
        except OSError as exc:
            return _item(part, "Internet", False, f"No connection: {exc}")

    provider = core.router.providers.get(part)
    if provider is None:
        raise KeyError(part)
    if not provider.configured():
        return _item(part, provider.label, False,
                     "Not set up (no key in .env, or the model is not downloaded).")
    try:
        answer = provider.answer("Reply with the single word: ready",
                                 [{"role": "user", "content": "Are you there?"}])
    except ProviderError as exc:
        return _item(part, provider.label, False, f"{exc.kind}: {exc}"[:200])
    core.router.clear_cooldowns()
    model = getattr(provider, "active_model", "") or getattr(provider, "model", "") \
        or getattr(provider, "fast_model", "")
    return _item(part, provider.label, True,
                 f"Answered \"{answer.strip()[:20]}\" in {time.time() - started:.1f} s ({model}).")
