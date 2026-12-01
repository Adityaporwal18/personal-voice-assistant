"""Ollama: the offline brain. It runs a small model on this laptop.

Used when there is no internet, in "Offline only" mode and in private mode.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import time

import httpx

from ..config import env, models_dir
from .base import Decision, OnText, Provider, ProviderError, ToolCall

THINK_TAGS = re.compile(r"<think>.*?</think>", re.DOTALL)

# Small offline models tend to say "done" without calling a tool. In tests on
# real commands this extra instruction took the right-action rate from 4 in 10
# to 9 in 10, at the same speed.
TOOL_NUDGE = (
    "\n\nImportant for you: you cannot do anything on the laptop, and you do not know "
    "current information, unless you call a tool. When the user asks for an action or for "
    "something a tool provides (apps, volume, brightness, weather, news, files, notes, "
    "reminders, timers, the to-do list, the camera, the screen), answer with a tool call "
    "only and write no text. Write text only for general knowledge and small talk."
)


def call_written_as_text(text: str, tools: list[dict]) -> ToolCall | None:
    """Read "lock_screen" or "forget_fact about my city" as the tool call it was meant to be.

    Only two simple shapes are accepted: a tool name alone, for a tool that
    needs no input, and a tool name followed by words, for a tool whose only
    required input is one piece of text. The result still goes through the
    safety gate like any other call.
    """
    words = text.strip().strip(".`'\"").split()
    if not words:
        return None
    tool = next((t for t in tools if t["name"] == words[0]), None)
    if tool is None:
        return None
    schema = tool["parameters"]
    required = schema.get("required", [])
    rest = " ".join(words[1:]).strip(" :=-")
    if not required and not rest:
        return ToolCall(tool["name"], {})
    if len(required) == 1 and rest and schema["properties"][required[0]].get("type") == "string":
        # "forget_fact about my city": drop a repeated field name at the start.
        if rest.lower().startswith(required[0].lower() + " "):
            rest = rest[len(required[0]) + 1:]
        return ToolCall(tool["name"], {required[0]: rest})
    return None


class OllamaProvider(Provider):
    name = "ollama"
    label = "Ollama (offline)"
    local = True

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self.url = env("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        self.model = env("OLLAMA_MODEL", "bonsai-2:4b")
        self.vision_model = env("OLLAMA_VISION_MODEL") or self.model
        self._transport = transport
        self._checked_at = 0.0
        self._ready = False
        self._abilities: dict[str, list[str]] = {}
        self._server = None          # the "ollama serve" process, if this app started it

    # --- is the local server up, and is the model there? ------------------

    def _client(self, timeout: float = 120.0) -> httpx.Client:
        return httpx.Client(timeout=httpx.Timeout(timeout, connect=1.5),
                            transport=self._transport)

    def installed_models(self) -> list[str]:
        try:
            with self._client(3.0) as client:
                tags = client.get(f"{self.url}/api/tags").json()
            return [m.get("name", "") for m in tags.get("models", [])]
        except (httpx.HTTPError, ValueError):
            return []

    def configured(self) -> bool:
        # Checking costs a small request, so remember the answer for a while.
        if time.time() - self._checked_at > 15:
            names = self.installed_models()
            wanted = self.model if ":" in self.model else f"{self.model}:latest"
            self._ready = wanted in names or self.model in names
            self._checked_at = time.time()
        return self._ready

    def abilities(self, model: str) -> list[str]:
        """What a model can do: "tools", "vision", "thinking". Asked once per model."""
        if model not in self._abilities:
            try:
                with self._client(5.0) as client:
                    info = client.post(f"{self.url}/api/show", json={"model": model}).json()
                self._abilities[model] = list(info.get("capabilities") or [])
            except (httpx.HTTPError, ValueError):
                return []
        return self._abilities[model]

    def start_server(self) -> bool:
        """Start "ollama serve" if it is installed but not running.

        Models are kept in the project's models folder so nothing is written
        elsewhere. Returns True when the server answers.
        """
        if self._server_up():
            return True
        binary = shutil.which("ollama")
        if not binary:
            return False
        store = models_dir() / "ollama"
        store.mkdir(parents=True, exist_ok=True)
        host = self.url.split("//", 1)[-1]
        self._server = subprocess.Popen(
            [binary, "serve"],
            env={**os.environ, "OLLAMA_MODELS": str(store), "OLLAMA_HOST": host,
                 # Two slots, so the long "pick an action" prompt and the short
                 # "write the reply" prompt each stay ready in memory.
                 "OLLAMA_NUM_PARALLEL": "2", "OLLAMA_KEEP_ALIVE": "30m"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            time.sleep(0.25)
            if self._server_up():
                self._checked_at = 0.0
                return True
        return False

    def stop_server(self) -> None:
        """Stop the Ollama server, but only if this app started it."""
        server, self._server = self._server, None
        if server is not None and server.poll() is None:
            server.terminate()

    def _server_up(self) -> bool:
        try:
            with self._client(1.5) as client:
                return client.get(f"{self.url}/api/version").status_code == 200
        except httpx.HTTPError:
            return False

    def pull(self, model: str, on_progress=None) -> None:
        """Download a model (used by "python -m assistant setup")."""
        with self._client(None) as client:
            with client.stream("POST", f"{self.url}/api/pull", json={"model": model}) as response:
                for line in response.iter_lines():
                    if line and on_progress:
                        on_progress(json.loads(line))
        self._checked_at = 0.0

    # --- one streamed request ---------------------------------------------

    def _chat(self, model: str, messages: list[dict], tools: list[dict] | None,
              on_text: OnText | None) -> tuple[str, list[ToolCall]]:
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": "30m",
            # The default window (4096) is too small for the instructions plus
            # the whole action list, and the end of the list would be cut off.
            "options": {"temperature": 0.2, "num_ctx": 8192},
        }
        if tools:
            payload["tools"] = tools
        if "thinking" in self.abilities(model):
            # Some small models reason at length before every reply. That
            # takes many seconds, which is too slow for a voice assistant.
            payload["think"] = False
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        in_think = False

        try:
            with self._client() as client:
                with client.stream("POST", f"{self.url}/api/chat", json=payload) as response:
                    if response.status_code != 200:
                        body = response.read().decode("utf-8", "replace")[:300]
                        raise ProviderError(f"Ollama error {response.status_code}: {body}")
                    for line in response.iter_lines():
                        if not line:
                            continue
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            raise ProviderError(f"Ollama error: {chunk['error']}")
                        message = chunk.get("message") or {}
                        piece = message.get("content") or ""
                        if piece:
                            text_parts.append(piece)
                            # Some models print their reasoning between
                            # <think> tags. Do not speak that part.
                            if "<think>" in piece:
                                in_think = True
                            if on_text and not in_think:
                                on_text(piece)
                            if "</think>" in piece:
                                in_think = False
                        for call in message.get("tool_calls") or []:
                            function = call.get("function") or {}
                            args = function.get("arguments") or {}
                            if isinstance(args, str):
                                args = json.loads(args or "{}")
                            if function.get("name"):
                                calls.append(ToolCall(function["name"], args))
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama is not running: {exc}", "network") from exc
        except json.JSONDecodeError as exc:
            raise ProviderError("Ollama sent a broken reply") from exc

        text = THINK_TAGS.sub("", "".join(text_parts)).strip()
        return text, calls

    # --- the three provider functions -------------------------------------

    def pick_action(self, system, messages, tools, on_text=None) -> Decision:
        tool_params = [
            {"type": "function",
             "function": {"name": t["name"], "description": t["description"],
                          "parameters": t["parameters"]}}
            for t in tools
        ]
        # Small models often write a few words before a tool call ("Hello! How
        # can I help?"), or write a tool's name as plain text instead of
        # calling it. So the text is held back until the model has finished:
        # it is spoken only when it turns out to be the whole answer.
        text, calls = self._chat(
            self.model, [{"role": "system", "content": system + TOOL_NUDGE}, *messages],
            tool_params, None)
        if calls:
            return Decision(calls=calls)
        recovered = call_written_as_text(text, tools)
        if recovered is not None:
            return Decision(calls=[recovered])
        if on_text and text:
            on_text(text)
        return Decision(text=text)

    def answer(self, system, messages, on_text=None, hard=False) -> str:
        text, _ = self._chat(
            self.model, [{"role": "system", "content": system}, *messages], None, on_text)
        return text

    def describe_image(self, system, question, image_jpeg, on_text=None) -> str:
        abilities = self.abilities(self.vision_model)
        if abilities and "vision" not in abilities:
            raise ProviderError(f"The offline model {self.vision_model} cannot look at pictures")
        image = base64.standard_b64encode(image_jpeg).decode("ascii")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": question, "images": [image]},
        ]
        text, _ = self._chat(self.vision_model, messages, None, on_text)
        return text
