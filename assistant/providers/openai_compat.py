"""Shared code for services that speak the "OpenAI chat" format.

Gemini and Groq both accept this format, so their files only set an address,
a key and model names.
"""

from __future__ import annotations

import base64
import json
import re
import time

import httpx

from .base import Decision, OnText, Provider, ProviderError, ToolCall, strict_schema

# No piece of an answer for this long means the service is stuck. A normal
# answer starts within a second or two, so waiting longer only delays the
# next service in line. (It was 40 seconds: a stuck Gemini meant 40 seconds
# of silence.)
STALL_SECONDS = 12.0
# A "too many requests" answer that clears within this time is waited out and
# asked again, instead of giving up on the service.
SHORT_WAIT = 2.5

_WAIT_PHRASE = re.compile(r"(?:try again|retry) in\s+([0-9hms.]+)", re.IGNORECASE)
_WAIT_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_WAIT_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}


def wait_hint(body: str, headers=None) -> float | None:
    """How long a service asks us to wait after "too many requests".

    Read from the Retry-After header, or from words such as "Please try again
    in 1.065s" (Groq) and "Please retry in 23.7s" (Gemini). None if not said.
    """
    # The words are exact ("1.065s"); the header is rounded up to whole seconds.
    found = _WAIT_PHRASE.search(body or "")
    parts = _WAIT_PART.findall(found.group(1).rstrip(".")) if found else []
    if parts:
        return sum(float(number) * _WAIT_UNITS[unit] for number, unit in parts)
    if headers is not None:
        try:
            return max(0.0, float((headers.get("retry-after") or "").strip()))
        except ValueError:
            pass
    return None


class OpenAICompatProvider(Provider):
    supports_strict = True   # set to False for a service known not to have a strict mode
    base_url = ""        # for example https://api.groq.com/openai/v1
    model = ""           # model for commands and replies
    vision_model = ""    # model for photos ("" = this service cannot see)

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport  # tests pass a fake transport here
        # Does this service accept "strict" tool schemas and a forced tool
        # call? Tried once; if it says no, the plain form is used from then on.
        self.strict_tools = self.supports_strict
        self.can_force = True

    def api_key(self) -> str:
        raise NotImplementedError

    def configured(self) -> bool:
        return bool(self.api_key())

    # --- one streamed request ---------------------------------------------

    def _chat(self, payload: dict, on_text: OnText | None) -> tuple[str, list[ToolCall]]:
        """Send a chat request. Returns (text, tool calls).

        "Too many requests, try again in a second" is waited out once: the
        free limits count per minute, and a second later there is room again.
        """
        try:
            return self._chat_once(payload, on_text)
        except ProviderError as exc:
            wait = exc.retry_after
            if exc.kind != "quota" or wait is None or wait > SHORT_WAIT:
                raise
            time.sleep(wait + 0.15)
            return self._chat_once(payload, on_text)

    def _chat_once(self, payload: dict, on_text: OnText | None) -> tuple[str, list[ToolCall]]:
        payload = {**payload, "stream": True}
        headers = {"Authorization": f"Bearer {self.api_key()}"}
        text_parts: list[str] = []
        slots: dict[int, dict] = {}   # tool calls arrive in pieces

        try:
            with httpx.Client(timeout=httpx.Timeout(STALL_SECONDS, connect=4.0),
                              transport=self._transport) as client:
                with client.stream("POST", f"{self.base_url}/chat/completions",
                                   json=payload, headers=headers) as response:
                    if response.status_code != 200:
                        body = response.read().decode("utf-8", "replace")
                        raise self._http_error(response.status_code, body[:300],
                                               wait_hint(body[:2000], response.headers))
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        self._read_chunk(json.loads(data), text_parts, slots, on_text)
        except httpx.ReadTimeout as exc:
            raise ProviderError(f"{self.label} did not answer in time", "network") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not reach {self.label}: {exc}", "network") from exc
        except json.JSONDecodeError as exc:
            raise ProviderError(f"{self.label} sent a broken reply", "error") from exc

        calls = []
        for index in sorted(slots):
            slot = slots[index]
            try:
                args = json.loads(slot["args"] or "{}")
            except json.JSONDecodeError as exc:
                raise ProviderError(f"{self.label} sent a broken tool call", "error") from exc
            if slot["name"]:
                calls.append(ToolCall(slot["name"], args if isinstance(args, dict) else {}))
        return "".join(text_parts).strip(), calls

    @staticmethod
    def _read_chunk(chunk: dict, text_parts: list[str], slots: dict[int, dict],
                    on_text: OnText | None) -> None:
        choices = chunk.get("choices") or []
        if not choices:
            return
        delta = choices[0].get("delta") or {}
        piece = delta.get("content")
        if piece:
            text_parts.append(piece)
            if on_text:
                on_text(piece)
        for call in delta.get("tool_calls") or []:
            function = call.get("function") or {}
            index = call.get("index")
            if index is None:
                # Some services leave the index out. A name starts a new call.
                index = len(slots) if function.get("name") else max(len(slots) - 1, 0)
            slot = slots.setdefault(index, {"name": "", "args": ""})
            if function.get("name"):
                slot["name"] = function["name"]
            if function.get("arguments"):
                slot["args"] += function["arguments"]

    def _http_error(self, status: int, body: str, wait: float | None = None) -> ProviderError:
        if status in (401, 403):
            return ProviderError(f"{self.label} key was not accepted", "auth")
        if status in (402, 429):
            return ProviderError(f"{self.label} free limit reached", "quota", retry_after=wait)
        return ProviderError(f"{self.label} error {status}: {body}", "error")

    # --- the three provider functions -------------------------------------

    @staticmethod
    def _with_system(system: str, messages: list[dict]) -> list[dict]:
        return [{"role": "system", "content": system}, *messages]

    def _tool_params(self, tools: list[dict], strict: bool) -> list[dict]:
        if not (strict and self.strict_tools):
            return [{"type": "function",
                     "function": {"name": t["name"], "description": t["description"],
                                  "parameters": t["parameters"]}} for t in tools]
        # Strict: the service itself guarantees that a call matches the schema.
        return [{"type": "function",
                 "function": {"name": t["name"], "description": t["description"], "strict": True,
                              "parameters": strict_schema(t["parameters"], all_required=True)}}
                for t in tools]

    def pick_action(self, system, messages, tools, on_text=None, must_call=False,
                    strict=False) -> Decision:
        strict = strict or must_call
        for _attempt in range(3):
            payload = {
                "model": self.model,
                "messages": self._with_system(system, messages),
                "tools": self._tool_params(tools, strict),
                "tool_choice": "required" if must_call and self.can_force else "auto",
            }
            try:
                text, calls = self._chat(payload, on_text)
            except ProviderError as exc:
                # A service that does not know "strict" or "required" answers
                # with a 400. Fall back to the plain form and ask again.
                if "error 400" not in str(exc) and "error 422" not in str(exc):
                    raise
                if strict and self.strict_tools:
                    self.strict_tools = False
                elif must_call and self.can_force:
                    self.can_force = False
                else:
                    raise
                continue
            for call in calls:
                # Strict mode writes "null" for an input that was left out.
                call.args = {k: v for k, v in call.args.items() if v is not None}
            return Decision(text=text, calls=calls)
        raise ProviderError(f"{self.label} did not accept the tool list", "error")

    def answer(self, system, messages, on_text=None, hard=False) -> str:
        payload = {"model": self.model, "messages": self._with_system(system, messages)}
        text, _ = self._chat(payload, on_text)
        return text

    def describe_image(self, system, question, image_jpeg, on_text=None) -> str:
        if not self.vision_model:
            raise ProviderError(f"{self.label} has no vision model set", "error")
        image = base64.standard_b64encode(image_jpeg).decode("ascii")
        payload = {
            "model": self.vision_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": [
                    {"type": "text", "text": question},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
                ]},
            ],
        }
        text, _ = self._chat(payload, on_text)
        return text
