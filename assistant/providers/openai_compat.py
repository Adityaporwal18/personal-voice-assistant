"""Shared code for services that speak the "OpenAI chat" format.

Gemini and Groq both accept this format, so their files only set an address,
a key and model names.
"""

from __future__ import annotations

import base64
import json

import httpx

from .base import Decision, OnText, Provider, ProviderError, ToolCall


class OpenAICompatProvider(Provider):
    base_url = ""        # for example https://api.groq.com/openai/v1
    model = ""           # model for commands and replies
    vision_model = ""    # model for photos ("" = this service cannot see)

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport  # tests pass a fake transport here

    def api_key(self) -> str:
        raise NotImplementedError

    def configured(self) -> bool:
        return bool(self.api_key())

    # --- one streamed request ---------------------------------------------

    def _chat(self, payload: dict, on_text: OnText | None) -> tuple[str, list[ToolCall]]:
        """Send a chat request. Returns (text, tool calls)."""
        payload = {**payload, "stream": True}
        headers = {"Authorization": f"Bearer {self.api_key()}"}
        text_parts: list[str] = []
        slots: dict[int, dict] = {}   # tool calls arrive in pieces

        try:
            with httpx.Client(timeout=httpx.Timeout(40.0, connect=4.0),
                              transport=self._transport) as client:
                with client.stream("POST", f"{self.base_url}/chat/completions",
                                   json=payload, headers=headers) as response:
                    if response.status_code != 200:
                        body = response.read().decode("utf-8", "replace")[:300]
                        raise self._http_error(response.status_code, body)
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        self._read_chunk(json.loads(data), text_parts, slots, on_text)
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

    def _http_error(self, status: int, body: str) -> ProviderError:
        if status in (401, 403):
            return ProviderError(f"{self.label} key was not accepted", "auth")
        if status in (402, 429):
            return ProviderError(f"{self.label} free limit reached", "quota")
        return ProviderError(f"{self.label} error {status}: {body}", "error")

    # --- the three provider functions -------------------------------------

    @staticmethod
    def _with_system(system: str, messages: list[dict]) -> list[dict]:
        return [{"role": "system", "content": system}, *messages]

    def pick_action(self, system, messages, tools, on_text=None) -> Decision:
        payload = {
            "model": self.model,
            "messages": self._with_system(system, messages),
            "tools": [
                {"type": "function",
                 "function": {"name": t["name"], "description": t["description"],
                              "parameters": t["parameters"]}}
                for t in tools
            ],
            "tool_choice": "auto",
        }
        text, calls = self._chat(payload, on_text)
        return Decision(text=text, calls=calls)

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
