"""Actions: apps and system (open, close, volume, brightness, lock, screenshot, battery)."""

from __future__ import annotations

import time

from ..config import data_dir
from . import laptop
from .registry import ActionError, ActionResult, action

GROUP = "Apps and system"


def _resolve_app(ctx, args: dict) -> dict:
    """Turn a spoken app name into the real name of an installed app."""
    matches = laptop.match_apps(args["app"])
    if not matches:
        raise ActionError(f"I could not find an app called {args['app']} on this laptop.")
    if len(matches) > 1:
        # Two apps are equally close to what was heard: ask instead of guessing.
        raise ActionError(f"Did you mean {matches[0]} or {matches[1]}?")
    return {**args, "app": matches[0]}


def _resolve_running_app(ctx, args: dict) -> dict:
    args = _resolve_app(ctx, args)
    if not laptop.app_is_running(args["app"]):
        raise ActionError(f"{args['app']} is not open.")
    return args


APP_PARAM = {"app": {"type": "string", "maxLength": 60,
                     "description": "The app's usual English name, such as Google Chrome, Notes or Spotify"}}


@action("open_app", GROUP,
        "Open an app on the laptop.",
        params=APP_PARAM, required=["app"],
        describe=lambda a: f"open the app {a['app']}",
        prepare=_resolve_app)
def open_app(ctx, app: str) -> ActionResult:
    laptop.open_app(app)
    return ActionResult(True, f"Opened {app}.", hi=f"{app} खोल दिया है।")


@action("close_app", GROUP,
        "Close (quit) an app that is open on the laptop. The user is asked to confirm first.",
        params=APP_PARAM, required=["app"],
        describe=lambda a: f"close the app {a['app']}",
        prepare=_resolve_running_app, confirm=True)
def close_app(ctx, app: str) -> ActionResult:
    laptop.quit_app(app)
    return ActionResult(True, f"Asked {app} to close.", hi=f"{app} बंद कर दिया है।")


@action("set_volume", GROUP,
        "Change the speaker volume. Give 'level' (0 to 100) to set it, or 'change' to step it "
        "up or down, or to mute or unmute.",
        params={
            "level": {"type": "integer", "minimum": 0, "maximum": 100,
                      "description": "New volume from 0 to 100"},
            "change": {"type": "string", "enum": ["up", "down", "mute", "unmute"]},
        },
        describe=lambda a: (f"set the volume to {a['level']}" if "level" in a
                            else f"turn the volume {a.get('change', '')}"))
def set_volume(ctx, level: int | None = None, change: str | None = None) -> ActionResult:
    if level is not None:
        laptop.set_muted(False)
        laptop.set_volume(level)
        return ActionResult(True, f"Volume set to {level} percent.", {"level": level},
                            hi=f"आवाज़ {level} प्रतिशत कर दी है।")
    if change == "mute":
        laptop.set_muted(True)
        return ActionResult(True, "Muted.", hi="आवाज़ बंद कर दी है।")
    if change == "unmute":
        laptop.set_muted(False)
        return ActionResult(True, "Unmuted.", hi="आवाज़ चालू कर दी है।")
    if change in ("up", "down"):
        new = max(0, min(100, laptop.get_volume() + (10 if change == "up" else -10)))
        laptop.set_muted(False)
        laptop.set_volume(new)
        return ActionResult(True, f"Volume is now {new} percent.", {"level": new},
                            hi=f"आवाज़ अब {new} प्रतिशत है।")
    raise ActionError("Say a volume level, or up, down, mute or unmute.")


@action("set_brightness", GROUP,
        "Change the screen brightness. Give 'level' (0 to 100) or 'change' (up or down).",
        params={
            "level": {"type": "integer", "minimum": 0, "maximum": 100,
                      "description": "New brightness from 0 to 100"},
            "change": {"type": "string", "enum": ["up", "down"]},
        },
        describe=lambda a: (f"set the brightness to {a['level']}" if "level" in a
                            else f"turn the brightness {a.get('change', '')}"))
def set_brightness(ctx, level: int | None = None, change: str | None = None) -> ActionResult:
    if level is None:
        if change not in ("up", "down"):
            raise ActionError("Say a brightness level, or up or down.")
        level = max(0, min(100, laptop.get_brightness() + (15 if change == "up" else -15)))
    laptop.set_brightness(level)
    return ActionResult(True, f"Brightness set to {level} percent.", {"level": level},
                        hi=f"स्क्रीन की रोशनी {level} प्रतिशत कर दी है।")


@action("lock_screen", GROUP,
        "Lock the laptop screen.",
        describe=lambda a: "lock the laptop screen",
        confirm_free=True)
def lock_screen(ctx) -> ActionResult:
    laptop.lock_screen()
    return ActionResult(True, "The laptop is locked.", hi="लैपटॉप लॉक कर दिया है।")


@action("take_screenshot", GROUP,
        "Save a picture of the laptop screen to the screenshots folder. To explain what is on "
        "the screen, use screen_explain instead.",
        describe=lambda a: "take a screenshot")
def take_screenshot(ctx) -> ActionResult:
    path = data_dir() / "screenshots" / f"Screenshot {time.strftime('%Y-%m-%d at %H.%M.%S')}.png"
    laptop.screenshot(path)
    return ActionResult(True, "Saved a screenshot in the screenshots folder.",
                        {"file": path.name}, ui={"screenshot": path.name},
                        hi="स्क्रीनशॉट ले लिया है। वह screenshots फ़ोल्डर में है।")


@action("battery_status", GROUP,
        "Tell the battery level and whether the laptop is charging.",
        describe=lambda a: "check the battery", readonly=True)
def battery_status(ctx) -> ActionResult:
    info = laptop.battery()
    state = "charging" if info["charging"] else "on battery"
    state_hi = "चार्ज हो रही है" if info["charging"] else "चार्जर नहीं लगा है"
    return ActionResult(True, f"Battery is at {info['percent']} percent, {state}.", info,
                        hi=f"बैटरी {info['percent']} प्रतिशत है, {state_hi}।")
