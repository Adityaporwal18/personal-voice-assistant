"""Small shared data types."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Source:
    """Where a command came from."""
    device: str = "laptop"       # device name written to the action log
    local: bool = True           # True when the command came from the laptop itself
    verified: bool = True        # voice lock passed, or the PIN was typed
    image: bytes | None = None   # a photo sent with the command (phone camera)
    heard: dict | None = None    # speech to text facts: engine, confidence, seconds


@dataclass
class Outcome:
    """What happened to one action the AI asked for."""
    action: str
    status: str                  # done | failed | blocked | asked | denied
    message: str
    data: object = None
    speak: str | None = None
    ui: dict | None = None
    hi: str | None = None        # the message as a ready Hindi sentence, if the action has one

    def public(self) -> dict:
        from . import cards

        shown = {"action": self.action, "status": self.status, "message": self.message}
        card = cards.build(self.action, self.status, self.message, self.data)
        if card:
            shown["card"] = card           # something to draw on the Home screen
        return shown


@dataclass
class Reply:
    """The assistant's answer to one command."""
    text: str = ""
    provider: str = ""                          # which AI service answered
    outcomes: list[Outcome] = field(default_factory=list)
    pending: dict | None = None                 # a question waiting for "yes" or "no"
    ui: dict | None = None
    lang: str = "en"
    stopped: bool = False                       # the command was only "stop" or "be quiet"
    turn_id: int = 0                            # where the reply is saved (for stage times)
    understood: str = ""                        # the command after corrections, if it changed
    expects_answer: bool = False                # the reply is a question: keep listening

    def public(self) -> dict:
        return {
            "text": self.text,
            "provider": self.provider,
            "actions": [o.public() for o in self.outcomes],
            "pending": self.pending,
            "ui": self.ui,
            "lang": self.lang,
            "understood": self.understood,
            "expects_answer": self.expects_answer,
        }
