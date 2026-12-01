"""Groq: the second free backup. Also offers fast cloud speech to text."""

from __future__ import annotations

import httpx

from ..config import env
from .base import ProviderError
from .openai_compat import OpenAICompatProvider


class GroqProvider(OpenAICompatProvider):
    name = "groq"
    label = "Groq"
    base_url = "https://api.groq.com/openai/v1"

    def __init__(self, transport=None):
        super().__init__(transport)
        self.model = env("GROQ_MODEL", "openai/gpt-oss-120b")
        self.vision_model = env("GROQ_VISION_MODEL")
        self.stt_model = env("GROQ_STT_MODEL", "whisper-large-v3-turbo")

    def api_key(self) -> str:
        return env("GROQ_API_KEY")

    def transcribe(self, wav_bytes: bytes, language: str | None = None) -> str:
        """Backup speech to text, used when the local model cannot run."""
        data = {"model": self.stt_model, "response_format": "json"}
        if language:
            data["language"] = language
        try:
            with httpx.Client(timeout=httpx.Timeout(30.0, connect=4.0),
                              transport=self._transport) as client:
                response = client.post(
                    f"{self.base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self.api_key()}"},
                    data=data,
                    files={"file": ("speech.wav", wav_bytes, "audio/wav")},
                )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not reach Groq: {exc}", "network") from exc
        if response.status_code != 200:
            raise self._http_error(response.status_code, response.text[:300])
        return str(response.json().get("text", "")).strip()
