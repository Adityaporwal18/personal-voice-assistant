"""What every AI service must offer.

Each service (Claude, Gemini, Groq, Ollama) is one file with the same three
functions:

- pick_action:    read a command and either reply or choose an action
- answer:         write a spoken reply (no actions possible)
- describe_image: answer a question about one photo (no actions possible)

Messages are plain dictionaries: {"role": "user" or "assistant", "content": "..."}.
Tools are plain dictionaries: {"name", "description", "parameters"} where
"parameters" is a JSON schema.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

# Called with each small piece of text as the reply is being written.
OnText = Callable[[str], None]


@dataclass
class ToolCall:
    """The AI asked for one action."""
    name: str
    args: dict


@dataclass
class Decision:
    """The result of pick_action."""
    text: str = ""                                   # words to speak, if any
    calls: list[ToolCall] = field(default_factory=list)
    hard: bool = False                               # needs the stronger model


class ProviderError(Exception):
    """A service could not answer. The router then tries the next one.

    kind is one of:
      auth     - key missing, wrong or removed
      quota    - credit used up or rate limit reached
      network  - no internet, or the service did not respond
      refusal  - the service declined the request
      error    - anything else
    """

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class Provider:
    name = "base"       # short id used in settings and logs
    label = "Base"      # name shown in the app
    paid = False        # True only for Claude
    local = False       # True only for Ollama (works with no internet)

    def configured(self) -> bool:
        """True when this service has what it needs (a key, or a local model)."""
        raise NotImplementedError

    def pick_action(self, system: str, messages: list[dict], tools: list[dict],
                    on_text: OnText | None = None) -> Decision:
        raise NotImplementedError

    def answer(self, system: str, messages: list[dict],
               on_text: OnText | None = None, hard: bool = False) -> str:
        raise NotImplementedError

    def describe_image(self, system: str, question: str, image_jpeg: bytes,
                       on_text: OnText | None = None) -> str:
        raise NotImplementedError
