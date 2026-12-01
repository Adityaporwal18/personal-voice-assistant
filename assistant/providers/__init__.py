"""The AI services and the router that picks between them.

To add a service later: write one file with a Provider class, then add it to
default_providers() below and to MODE_CHAINS in router.py.
"""

from __future__ import annotations

from .base import Decision, Provider, ProviderError, ToolCall
from .claude import ClaudeProvider
from .gemini import GeminiProvider
from .groq import GroqProvider
from .ollama import OllamaProvider
from .router import MODE_CHAINS, NoProviderError, Router, is_online


def default_providers() -> list[Provider]:
    return [ClaudeProvider(), GeminiProvider(), GroqProvider(), OllamaProvider()]


__all__ = [
    "Decision", "Provider", "ProviderError", "ToolCall", "Router", "NoProviderError",
    "MODE_CHAINS", "default_providers", "is_online",
    "ClaudeProvider", "GeminiProvider", "GroqProvider", "OllamaProvider",
]
