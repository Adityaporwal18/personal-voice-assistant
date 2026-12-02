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
    failed: bool = False                             # the AI kept saying "done" with no action


# JSON-schema words that the "strict" modes of the AI services do not accept.
# The limits they describe are still enforced by the app's own check
# (actions/registry.py), so nothing is lost by leaving them out here.
_NOT_IN_STRICT = ("minimum", "maximum", "minLength", "maxLength", "multiline")


def strict_schema(schema: dict, all_required: bool = False) -> dict:
    """A copy of a tool's input schema that a "strict" mode accepts.

    Strict mode makes the service itself guarantee that a tool call matches
    the schema: only known fields, right types, allowed values.

    all_required: the OpenAI style, where every field must be listed as
    required and an optional one is written as "this type, or null".
    """
    properties = {}
    for name, spec in schema.get("properties", {}).items():
        clean = {k: v for k, v in spec.items() if k not in _NOT_IN_STRICT}
        limits = []
        if "minimum" in spec or "maximum" in spec:
            limits.append(f"from {spec.get('minimum', '')} to {spec.get('maximum', '')}".strip())
        if limits:
            clean["description"] = (clean.get("description", "") + " (" + ", ".join(limits) + ")").strip()
        if all_required and name not in schema.get("required", []):
            clean["type"] = [clean.get("type", "string"), "null"]
            if "enum" in clean:
                clean["enum"] = [*clean["enum"], None]
        properties[name] = clean
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if all_required else list(schema.get("required", [])),
        "additionalProperties": False,
    }


class ProviderError(Exception):
    """A service could not answer. The router then tries the next one.

    kind is one of:
      auth     - key missing, wrong or removed
      quota    - credit used up or rate limit reached
      network  - no internet, or the service did not respond
      refusal  - the service declined the request
      error    - anything else
    """

    def __init__(self, message: str, kind: str = "error", retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        # Seconds the service asked us to wait before asking again, if it said so.
        self.retry_after = retry_after


class Provider:
    name = "base"       # short id used in settings and logs
    label = "Base"      # name shown in the app
    paid = False        # True only for Claude
    local = False       # True only for Ollama (works with no internet)

    def configured(self) -> bool:
        """True when this service has what it needs (a key, or a local model)."""
        raise NotImplementedError

    def pick_action(self, system: str, messages: list[dict], tools: list[dict],
                    on_text: OnText | None = None, must_call: bool = False,
                    strict: bool = False) -> Decision:
        """Reply in words, or choose tools.

        must_call: the reply must be a tool call (used for the one retry
                   after the AI said "done" without calling anything). A
                   service that cannot force this simply answers as usual.
        strict:    ask the service itself to guarantee that a tool call
                   matches the JSON schema, where the service can do that.
        """
        raise NotImplementedError

    def answer(self, system: str, messages: list[dict],
               on_text: OnText | None = None, hard: bool = False) -> str:
        raise NotImplementedError

    def describe_image(self, system: str, question: str, image_jpeg: bytes,
                       on_text: OnText | None = None) -> str:
        raise NotImplementedError
