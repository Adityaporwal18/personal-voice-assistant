"""Chooses which AI service answers, and falls back when one fails.

Modes (set in Settings or by voice):
  auto     Claude first, then Gemini, then Groq, then Ollama
  paid     Claude only
  free     Gemini, then Groq, then Ollama (Claude is never called)
  offline  Ollama only (no internet is used)

Private mode forces "offline".
"""

from __future__ import annotations

import socket
import time
from typing import Callable

from .base import Decision, OnText, Provider, ProviderError

MODE_CHAINS: dict[str, list[str]] = {
    "auto": ["claude", "gemini", "groq", "ollama"],
    "paid": ["claude"],
    "free": ["gemini", "groq", "ollama"],
    "offline": ["ollama"],
}

# After a failure, skip that service for a while so every command is not slowed down.
COOLDOWN_SECONDS = {"auth": 600, "quota": 300, "network": 30, "error": 20, "refusal": 0}
# An online service that fails again right after its rest is asked less often:
# the rest grows 3 times with each failure in a row, up to 9 times. (Seen live:
# Gemini answered "high demand" for a long while, and asking it again every
# 20 seconds cost about 4 seconds of waiting each time.)
REPEAT_FACTOR = 3
MOST_REPEATS = 2


class NoProviderError(Exception):
    """No service in the current mode could answer."""

    def __init__(self, mode: str, problems: list[str]):
        self.mode = mode
        self.problems = problems
        super().__init__(f"No AI service could answer in {mode} mode: " + "; ".join(problems))


_online_cache = {"at": 0.0, "value": True}


def is_online() -> bool:
    """Quick check for an internet connection (answer kept for 20 seconds)."""
    if time.time() - _online_cache["at"] < 20:
        return _online_cache["value"]
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=1.5).close()
        value = True
    except OSError:
        value = False
    _online_cache.update(at=time.time(), value=value)
    return value


class Router:
    def __init__(self, providers: list[Provider], get_mode: Callable[[], str],
                 online: Callable[[], bool] = is_online):
        self.providers = {p.name: p for p in providers}
        self._get_mode = get_mode
        self._online = online
        self._cooldown_until: dict[str, float] = {}
        self._failures: dict[str, int] = {}     # failures in a row, per service
        self._last_error: dict[str, str] = {}
        self.last_used = ""   # name of the service that answered last

    def is_online(self) -> bool:
        return bool(self._online())

    @property
    def mode(self) -> str:
        mode = self._get_mode()
        return mode if mode in MODE_CHAINS else "auto"

    def chain(self) -> list[Provider]:
        return [self.providers[n] for n in MODE_CHAINS[self.mode] if n in self.providers]

    def status(self) -> list[dict]:
        """One line per service, for the Settings screen."""
        now = time.time()
        in_mode = set(MODE_CHAINS[self.mode])
        return [
            {
                "name": p.name,
                "label": p.label,
                "configured": p.configured(),
                "in_mode": p.name in in_mode,
                "resting": self._cooldown_until.get(p.name, 0) > now,
                "last_error": self._last_error.get(p.name, ""),
            }
            for p in self.providers.values()
        ]

    def _run(self, call: Callable[[Provider, OnText], object],
             on_text: OnText | None, on_reset: Callable[[], None] | None):
        problems: list[str] = []
        online = None
        for provider in self.chain():
            if not provider.configured():
                problems.append(f"{provider.label} is not set up")
                continue
            if self._cooldown_until.get(provider.name, 0) > time.time():
                problems.append(f"{provider.label} is resting after an error")
                continue
            if not provider.local:
                if online is None:
                    online = self._online()
                if not online:
                    problems.append(f"{provider.label} needs internet")
                    continue

            sent_text = False

            def forward(piece: str) -> None:
                nonlocal sent_text
                sent_text = True
                if on_text:
                    on_text(piece)

            try:
                result = call(provider, forward)
            except ProviderError as exc:
                self._last_error[provider.name] = str(exc)
                rest = COOLDOWN_SECONDS.get(exc.kind, 20)
                before = self._failures.get(provider.name, 0)
                self._failures[provider.name] = before + 1
                if exc.kind in ("error", "network") and not provider.local:
                    rest *= REPEAT_FACTOR ** min(before, MOST_REPEATS)
                wait = getattr(exc, "retry_after", None)
                if wait is not None:
                    # The service said when to come back. A per-minute limit
                    # clears in seconds, so do not rest it for five minutes.
                    rest = min(rest, max(2.0, wait + 0.5))
                self._cooldown_until[provider.name] = time.time() + rest
                problems.append(str(exc))
                if sent_text and on_reset:
                    on_reset()   # throw away the half reply before trying the next one
                continue
            self._last_error.pop(provider.name, None)
            self._failures.pop(provider.name, None)
            self.last_used = provider.name
            return result
        raise NoProviderError(self.mode, problems or ["no AI service is available"])

    def pick_action(self, system: str, messages: list[dict], tools: list[dict],
                    on_text: OnText | None = None,
                    on_reset: Callable[[], None] | None = None,
                    must_call: bool = False, strict: bool = False) -> Decision:
        def call(provider: Provider, forward: OnText) -> Decision:
            if not (must_call or strict):
                return provider.pick_action(system, messages, tools, forward)
            return provider.pick_action(system, messages, tools, forward,
                                        must_call=must_call, strict=strict)

        return self._run(call, on_text, on_reset)

    def answer(self, system: str, messages: list[dict], on_text: OnText | None = None,
               on_reset: Callable[[], None] | None = None, hard: bool = False) -> str:
        return self._run(lambda p, fwd: p.answer(system, messages, fwd, hard),
                         on_text, on_reset)

    def describe_image(self, system: str, question: str, image_jpeg: bytes,
                       on_text: OnText | None = None,
                       on_reset: Callable[[], None] | None = None) -> str:
        return self._run(lambda p, fwd: p.describe_image(system, question, image_jpeg, fwd),
                         on_text, on_reset)

    def clear_cooldowns(self) -> None:
        self._cooldown_until.clear()
        self._failures.clear()
