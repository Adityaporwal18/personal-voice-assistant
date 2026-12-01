"""Fake AI services for tests. They follow a script instead of calling the internet."""

from __future__ import annotations

from assistant.providers.base import Decision, Provider, ProviderError, ToolCall


class FakeProvider(Provider):
    """A provider that replies from a script.

    decide: a function (user_text) -> Decision, or a fixed Decision
    reply:  the text returned by answer() and describe_image()
    fail:   a ProviderError kind ("quota", "auth", ...) to fail every call
    """

    def __init__(self, name: str, *, paid=False, local=False, decide=None,
                 reply="ok", fail: str | None = None, configured=True,
                 partial_before_fail: str = ""):
        self.name = name
        self.label = name.title()
        self.paid = paid
        self.local = local
        self._decide = decide
        self._reply = reply
        self._fail = fail
        self._configured = configured
        self._partial = partial_before_fail
        self.log: list[tuple] = []   # every call made to this provider
        self.asked: list[dict] = []  # how each "pick an action" call was made

    def configured(self) -> bool:
        return self._configured

    def _maybe_fail(self, on_text):
        if self._fail:
            if self._partial and on_text:
                on_text(self._partial)
            raise ProviderError(f"{self.name} failed ({self._fail})", self._fail)

    def pick_action(self, system, messages, tools, on_text=None, must_call=False,
                    strict=False) -> Decision:
        self.log.append(("pick_action", system, messages, tools))
        self.asked.append({"must_call": must_call, "strict": strict,
                           "tools": [t["name"] for t in tools]})
        self._maybe_fail(on_text)
        user_text = messages[-1]["content"]
        if isinstance(self._decide, list):
            # A list is a script: one answer per call, the last one repeated.
            decision = self._decide.pop(0) if len(self._decide) > 1 else self._decide[0]
        else:
            decision = self._decide(user_text) if callable(self._decide) else self._decide
        decision = decision or Decision(text=self._reply)
        if decision.text and on_text:
            on_text(decision.text)
        return decision

    def answer(self, system, messages, on_text=None, hard=False) -> str:
        self.log.append(("answer", system, messages, hard))
        self._maybe_fail(on_text)
        if on_text:
            on_text(self._reply)
        return self._reply

    def describe_image(self, system, question, image_jpeg, on_text=None) -> str:
        self.log.append(("describe_image", system, question, image_jpeg))
        self._maybe_fail(on_text)
        if on_text:
            on_text(self._reply)
        return self._reply

    def count(self, kind: str) -> int:
        return sum(1 for entry in self.log if entry[0] == kind)


def call(action_name: str, /, **args) -> Decision:
    """Shortcut: a decision that asks for one action."""
    return Decision(calls=[ToolCall(action_name, args)])
