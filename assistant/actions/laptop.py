"""The only place that talks to the operating system.

Every system command here is a fixed list of words written by the developer.
Values from the AI are passed as separate arguments (never joined into a
command line and never run through a shell), so the AI cannot run a command
of its own.

Version 1 supports macOS. On other systems these functions say so clearly.
"""

from __future__ import annotations

import ctypes
import difflib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil

from .registry import ActionError

IS_MAC = sys.platform == "darwin"


def run(argv: list[str], timeout: float = 10) -> str:
    """Run one fixed system command and return what it printed."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise ActionError(f"{argv[0]} is not available on this system") from exc
    except subprocess.TimeoutExpired as exc:
        raise ActionError("The system took too long to respond") from exc
    if done.returncode != 0:
        raise ActionError(done.stderr.strip()[:200] or f"{argv[0]} failed")
    return done.stdout.strip()


def require_mac() -> None:
    if not IS_MAC:
        raise ActionError("This action is not supported on this system yet")


def osascript(script_lines: list[str], *args: str) -> str:
    """Run a fixed AppleScript. Values go in as arguments, not into the script."""
    require_mac()
    argv = ["osascript"]
    for line in script_lines:
        argv += ["-e", line]
    return run(argv + list(args))


# --- apps ----------------------------------------------------------------

APP_FOLDERS = [
    "/Applications", "/Applications/Utilities", "/System/Applications",
    "/System/Applications/Utilities", "/System/Library/CoreServices",
    "/System/Library/CoreServices/Applications", "~/Applications",
]

# Common spoken names and the real app name.
APP_ALIASES = {
    "chrome": "Google Chrome", "browser": "Safari", "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code", "code": "Visual Studio Code", "word": "Microsoft Word",
    "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint", "teams": "Microsoft Teams",
    "edge": "Microsoft Edge", "settings": "System Settings",
    "system preferences": "System Settings", "files": "Finder", "file manager": "Finder",
    "camera": "Photo Booth", "zoom": "zoom.us", "calc": "Calculator",
}

_apps_cache: dict = {"at": 0.0, "apps": {}}


def installed_apps() -> dict[str, str]:
    """Installed apps as {lowercase name: real name}. Refreshed every minute."""
    if time.time() - _apps_cache["at"] < 60 and _apps_cache["apps"]:
        return _apps_cache["apps"]
    apps: dict[str, str] = {}
    for folder in APP_FOLDERS:
        path = Path(folder).expanduser()
        if path.is_dir():
            for entry in path.iterdir():
                if entry.suffix == ".app":
                    apps[entry.stem.lower()] = entry.stem
    _apps_cache.update(at=time.time(), apps=apps)
    return apps


def match_apps(name: str) -> list[str]:
    """Installed apps that fit a spoken name, the most likely first.

    More than one result means the name was misheard or misspelled and two
    apps are about equally close ("Did you mean Notes or Notion?").
    """
    from .. import language

    apps = installed_apps()
    key = language.romanize(name).lower().strip().removesuffix(".app").strip()
    if not key:
        return []
    if key in apps:
        return [apps[key]]
    alias = APP_ALIASES.get(key, "").lower()
    if alias in apps:
        return [apps[alias]]
    # "chrome" matches "google chrome"; the shortest match wins.
    partial = sorted((n for n in apps if n.startswith(key) or f" {key}" in n), key=len)
    if partial:
        return [apps[partial[0]]]

    # Misheard or misspelled: compare the spelling and the sound with every
    # app name and with every word of it ("crome", "krom", "क्रोम" -> Google Chrome).
    sound = language.sound_key(key)
    scored: list[tuple[float, str]] = []
    for lower, real in apps.items():
        pieces = [lower, *[p for p in lower.split() if len(p) >= 4]]
        spelling = max(difflib.SequenceMatcher(None, key, piece).ratio() for piece in pieces)
        sounding = max(difflib.SequenceMatcher(None, sound, language.sound_key(piece)).ratio()
                       for piece in pieces)
        score = max(spelling, sounding - 0.04)
        if score >= 0.78:
            scored.append((score, real))
    scored.sort(key=lambda item: (-item[0], len(item[1])))
    if not scored:
        return []
    best = scored[0][0]
    return [real for score, real in scored if best - score <= 0.03][:3]


def find_app(name: str) -> str | None:
    """Match a spoken app name to an installed app. None if nothing fits."""
    matches = match_apps(name)
    return matches[0] if matches else None


def open_app(real_name: str) -> None:
    require_mac()
    run(["open", "-a", real_name])


def app_is_running(real_name: str) -> bool:
    out = osascript(["on run argv", "return application (item 1 of argv) is running", "end run"],
                    real_name)
    return out == "true"


def quit_app(real_name: str) -> None:
    """Ask the app to quit. The app can still ask the user to save their work."""
    osascript(["on run argv", "tell application (item 1 of argv) to quit", "end run"], real_name)


# --- what is in front, and the clipboard ---------------------------------------

SAFE_NAME = re.compile(r"[^\w .+&()'-]", re.UNICODE)


def active_app() -> str:
    """The name of the app the user is looking at. "" if it cannot be found.

    "lsappinfo" is a small macOS tool that needs no permission and answers
    in a few hundredths of a second.
    """
    if not IS_MAC:
        return ""
    try:
        front = run(["lsappinfo", "front"], timeout=2)
        info = run(["lsappinfo", "info", "-only", "name", front], timeout=2)
    except ActionError:
        return ""
    name = info.split("=", 1)[-1].strip().strip('"') if "=" in info else ""
    return SAFE_NAME.sub("", name)[:40].strip()


def window_title() -> str:
    """The title of the window in front. "" when macOS has not allowed reading it.

    This needs the Accessibility permission for the terminal app. It is asked
    with a short time limit, so a missing permission never holds up a command.
    The title is text from outside (a web page chooses its own title), so it
    is only ever shown or given to an AI call that has no tools.
    """
    if not IS_MAC:
        return ""
    try:
        title = run(["osascript", "-e",
                     'tell application "System Events" to tell (first application process '
                     "whose frontmost is true) to get name of front window"], timeout=1.5)
    except ActionError:
        return ""
    return " ".join(title.split())[:120]


def clipboard_text() -> str:
    """The text that was last copied."""
    require_mac()
    return run(["pbpaste"], timeout=3)


def press_save() -> None:
    """Press Command+S in the app in front (needs the Accessibility permission)."""
    try:
        osascript(['tell application "System Events" to keystroke "s" using command down'])
    except ActionError as exc:
        raise ActionError(
            "I could not press Save. Allow Accessibility for your terminal app in System "
            "Settings, Privacy and Security, Accessibility.") from exc


# --- volume --------------------------------------------------------------

def get_volume() -> int:
    return int(osascript(["output volume of (get volume settings)"]) or 0)


def set_volume(level: int) -> None:
    level = max(0, min(100, int(level)))
    osascript([f"set volume output volume {level}"])


def set_muted(muted: bool) -> None:
    osascript([f"set volume output muted {'true' if muted else 'false'}"])


# --- screen brightness -----------------------------------------------------

def _display_services():
    require_mac()
    try:
        ds = ctypes.CDLL(
            "/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices")
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    except OSError as exc:
        raise ActionError("Brightness control is not available on this Mac") from exc
    cg.CGMainDisplayID.restype = ctypes.c_uint32
    ds.DisplayServicesGetBrightness.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_float)]
    ds.DisplayServicesGetBrightness.restype = ctypes.c_int
    ds.DisplayServicesSetBrightness.argtypes = [ctypes.c_uint32, ctypes.c_float]
    ds.DisplayServicesSetBrightness.restype = ctypes.c_int
    return ds, cg.CGMainDisplayID()


def get_brightness() -> int:
    ds, display = _display_services()
    value = ctypes.c_float(0)
    if ds.DisplayServicesGetBrightness(display, ctypes.byref(value)) != 0:
        raise ActionError("Could not read the screen brightness")
    return round(value.value * 100)


def set_brightness(level: int) -> None:
    ds, display = _display_services()
    level = max(0, min(100, int(level)))
    if ds.DisplayServicesSetBrightness(display, ctypes.c_float(level / 100)) != 0:
        raise ActionError("Could not change the screen brightness")


# --- lock, screenshot, battery ---------------------------------------------

def lock_screen() -> None:
    require_mac()
    try:
        login = ctypes.CDLL(
            "/System/Library/PrivateFrameworks/login.framework/Versions/Current/login")
        login.SACLockScreenImmediate()
    except (OSError, AttributeError):
        run(["pmset", "displaysleepnow"])


def screenshot(path: Path) -> None:
    """Save a picture of the main screen. Needs the Screen Recording permission."""
    require_mac()
    path.parent.mkdir(parents=True, exist_ok=True)
    run(["screencapture", "-x", "-m", str(path)], timeout=15)
    if not path.exists():
        raise ActionError("The screenshot was not saved. Allow Screen Recording in System Settings")


def battery() -> dict:
    info = psutil.sensors_battery()
    if info is None:
        raise ActionError("This computer has no battery")
    minutes = None
    if info.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
        minutes = int(info.secsleft // 60)
    return {"percent": round(info.percent), "charging": bool(info.power_plugged),
            "minutes_left": minutes}


# --- files and folders -----------------------------------------------------

SKIP_PARTS = ("/Library/", "/node_modules/", "/.venv/", "/site-packages/", "/.git/", "/.Trash/")
SEARCH_FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music"]


def find_files(query: str, limit: int = 8) -> list[Path]:
    """Find files in the home folder whose name contains the query. Newest first."""
    home = Path.home()
    found: list[Path] = []
    if IS_MAC:
        out = run(["mdfind", "-onlyin", str(home), "-name", query], timeout=15)
        found = [Path(line) for line in out.splitlines() if line]
    else:
        needle = query.lower()
        for folder in SEARCH_FOLDERS:
            for root, _dirs, files in os.walk(home / folder):
                found += [Path(root) / f for f in files if needle in f.lower()]
                if len(found) > 500:
                    break
    keep = []
    for path in found:
        text = str(path)
        if any(part in text for part in SKIP_PARTS) or path.name.startswith("."):
            continue
        if path.is_file():
            keep.append(path)
    keep.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return keep[:limit]


def fuzzy_files(query: str, limit: int = 8) -> list[Path]:
    """Files whose name is close to the query, for a misheard or misspelled name.

    Looks at the names in Desktop, Documents and Downloads (two folders
    deep). "rezume" finds "Resume 2026.pdf".
    """
    from .. import language

    wanted = language.romanize(query).lower().strip()
    if len(wanted) < 3:
        return []
    wanted_sound = language.sound_key(wanted)
    home = Path.home()
    scored: list[tuple[float, float, Path]] = []
    seen = 0
    for folder in ("Desktop", "Documents", "Downloads"):
        base = home / folder
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            depth = len(Path(root).relative_to(base).parts)
            dirs[:] = [d for d in dirs if not d.startswith(".")] if depth < 2 else []
            for file_name in files:
                seen += 1
                if file_name.startswith(".") or seen > 6000:
                    continue
                stem = Path(file_name).stem.lower()
                pieces = [stem, *[p for p in re.split(r"[\s_\-.()]+", stem) if len(p) >= 3]]
                score = max(max(difflib.SequenceMatcher(None, wanted, piece).ratio(),
                                difflib.SequenceMatcher(None, wanted_sound,
                                                        language.sound_key(piece)).ratio() - 0.04)
                            for piece in pieces)
                if score >= 0.72:
                    path = Path(root) / file_name
                    try:
                        scored.append((score, path.stat().st_mtime, path))
                    except OSError:
                        continue
    scored.sort(key=lambda item: (-round(item[0], 2), -item[1]))
    return [path for _score, _time, path in scored[:limit]]


def open_path(path: Path) -> None:
    """Open a file or folder with its default app."""
    if IS_MAC:
        run(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        run(["xdg-open", str(path)])


def open_url(url: str) -> None:
    """Open a web address in the default browser."""
    import webbrowser

    if not webbrowser.open(url):
        raise ActionError("Could not open the browser")


def move_to_trash(path: Path) -> None:
    """Move a file to the Trash, so it can still be put back."""
    require_mac()
    try:
        osascript(["on run argv",
                   'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)',
                   "end run"], str(path))
        return
    except ActionError:
        pass
    # Finder was not allowed: move the file into the Trash folder directly.
    trash = Path.home() / ".Trash"
    target = trash / path.name
    if target.exists():
        target = trash / f"{path.stem} {time.strftime('%H.%M.%S')}{path.suffix}"
    try:
        shutil.move(str(path), str(target))
    except OSError as exc:
        raise ActionError("Could not move the file to the Trash") from exc


def notify(title: str, text: str) -> None:
    """Show a system notification. Failing quietly is fine here."""
    if not IS_MAC:
        return
    try:
        osascript(["on run argv",
                   "display notification (item 2 of argv) with title (item 1 of argv)",
                   "end run"], title, text)
    except ActionError:
        pass
