"""What the user is looking at: the app in front, and its window title.

This is what makes "close this", "save this" and "what is this error" work.

Two rules:
- The app's name goes to the AI with each command. It comes from macOS's own
  list of apps, not from a web page or a document.
- The window's title never goes to the AI call that can pick actions. A web
  page chooses its own title, so a title could be written to look like an
  instruction. It is shown to the user, and given to the picture and
  wording calls, which have no tools.
"""

from __future__ import annotations

import time

from .actions import laptop

FRESH_SECONDS = 20
# What people say for "the thing in front of me".
THIS_WORDS = {"this", "this app", "this one", "it", "current", "current app", "the current app",
              "this window", "yeh", "ye", "is", "isko", "ise", "yeh app", "यह", "ये", "इस",
              "इसे", "इसको", "यह ऐप"}


class ScreenContext:
    def __init__(self, core):
        self._core = core
        self._app = ""
        self._at = 0.0

    def enabled(self) -> bool:
        return bool(self._core.settings.get("share_active_app"))

    def note(self) -> str:
        """Look now and remember (called when the user starts a command)."""
        if not self.enabled():
            return ""
        self._app = laptop.active_app()
        self._at = time.time()
        return self._app

    def app(self) -> str:
        """The app in front when the current command started."""
        if not self.enabled():
            return ""
        if time.time() - self._at > FRESH_SECONDS:
            self.note()
        return self._app

    def title(self) -> str:
        """The title of the window in front, read only when something needs it."""
        return laptop.window_title() if self.enabled() else ""

    def is_this(self, name: str) -> bool:
        return name.lower().strip(" .") in THIS_WORDS
