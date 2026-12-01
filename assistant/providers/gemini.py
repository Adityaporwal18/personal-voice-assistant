"""Gemini Flash: the first free backup (Google AI Studio free tier)."""

from __future__ import annotations

from ..config import env
from .openai_compat import OpenAICompatProvider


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
        self.model = env("GEMINI_MODEL", "gemini-3.8-flash")
        self.vision_model = env("GEMINI_VISION_MODEL") or self.model

    def api_key(self) -> str:
        return env("GEMINI_API_KEY") or env("GOOGLE_API_KEY")
