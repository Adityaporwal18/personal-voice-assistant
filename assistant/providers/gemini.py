"""Gemini Flash: the first free backup (Google AI Studio free tier)."""

from __future__ import annotations

import time

from ..config import env
from .base import ProviderError
from .openai_compat import OpenAICompatProvider

# How long the backup model is used after the main one was overloaded.
BACKUP_SECONDS = 600


class GeminiProvider(OpenAICompatProvider):
    name = "gemini"
    label = "Gemini"
    base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    # Gemini's OpenAI-style endpoint has no strict mode. Given a schema where
    # every input is "required or null", it fills in every input instead of
    # leaving some out (seen in a live test). So the plain schema is sent, and
    # the app's own check enforces it.
    supports_strict = False

    def __init__(self, transport=None):
        super().__init__(transport)
        self.main_model = env("GEMINI_MODEL", "gemini-3.8-flash")
        # The newest free model is often "overloaded" (503) for hours. A
        # smaller, faster model then answers instead of giving up on Gemini.
        self.backup_model = env("GEMINI_BACKUP_MODEL", "gemini-3.5-flash-lite")
        self.model = self.main_model
        self.vision_model = env("GEMINI_VISION_MODEL") or self.main_model
        self._backup_until = 0.0

    def api_key(self) -> str:
        return env("GEMINI_API_KEY") or env("GOOGLE_API_KEY")

    @property
    def active_model(self) -> str:
        return self.backup_model if time.time() < self._backup_until else self.main_model

    def _chat(self, payload: dict, on_text):
        """Send the request. If the model is overloaded or gone, ask the backup model."""
        on_backup = time.time() < self._backup_until
        wanted = payload.get("model")
        if on_backup and wanted == self.main_model:
            payload = {**payload, "model": self.backup_model}
        try:
            return super()._chat(payload, on_text)
        except ProviderError as exc:
            # "did not answer in time": an overloaded model sometimes just hangs
            # instead of saying 503.
            busy = any(mark in str(exc) for mark in ("error 503", "error 404", "error 500",
                                                     "UNAVAILABLE", "overloaded",
                                                     "did not answer in time"))
            if not busy or not self.backup_model or payload.get("model") == self.backup_model:
                raise
            self._backup_until = time.time() + BACKUP_SECONDS
            return super()._chat({**payload, "model": self.backup_model}, on_text)
