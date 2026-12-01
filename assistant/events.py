"""A tiny message bus.

The voice loop, the brain and the scheduler publish events here ("state
changed", "the user said...", "action done"). The web server listens and
forwards them to the app in the browser.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

Listener = Callable[[dict], None]


class EventBus:
    def __init__(self):
        self._listeners: list[Listener] = []
        self._lock = threading.Lock()

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Add a listener. Returns a function that removes it again."""
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def publish(self, kind: str, /, **data) -> None:
        event = {"type": kind, "ts": time.time(), **data}
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                # One broken listener must not stop the others.
                pass
