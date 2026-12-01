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
        # The full "large" model: slower than "turbo" by a fraction of a second,
        # but better with Hindi and Hinglish.
        self.stt_model = env("GROQ_STT_MODEL", "whisper-large-v3")

    def api_key(self) -> str:
        return env("GROQ_API_KEY")

    def transcribe(self, wav_bytes: bytes, language: str | None = None,
                   prompt: str = "", timeout: float = 8.0) -> dict:
        """Speech to text with Groq's hosted Whisper.

        Returns {"text", "language", "confidence"}. "confidence" is between 0
        and 1 (how sure the model was, on average, of each word piece).
        """
        data = {"model": self.stt_model, "response_format": "verbose_json", "temperature": "0"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:800]       # Whisper reads at most about 220 word pieces
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=3.0),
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
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("Groq sent a broken reply", "error") from exc
        segments = body.get("segments") or []
        confidence, silent = 0.0, False
        if segments:
            import math

            average = sum(float(s.get("avg_logprob", -1.0)) for s in segments) / len(segments)
            confidence = round(math.exp(min(0.0, average)), 3)
            # Whisper invents a sentence for silence. It says so with these two numbers.
            silent = all(float(s.get("no_speech_prob", 0.0)) > 0.6
                         and float(s.get("avg_logprob", 0.0)) < -1.0 for s in segments)
        return {"text": "" if silent else str(body.get("text", "")).strip(),
                "language": str(body.get("language", "")).lower(), "confidence": confidence}
