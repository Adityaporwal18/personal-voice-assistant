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
        subprocess.Popen(
            [binary, "serve"],
            env={**os.environ, "OLLAMA_MODELS": str(store), "OLLAMA_HOST": host},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            time.sleep(0.25)
            if self._server_up():
                self._checked_at = 0.0
                return True
        return False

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
            "options": {"temperature": 0.2},
        }
        if tools:
            payload["tools"] = tools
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
        text, calls = self._chat(
            self.model, [{"role": "system", "content": system}, *messages], tool_params, on_text)
        return Decision(text=text, calls=calls)

    def answer(self, system, messages, on_text=None, hard=False) -> str:
        text, _ = self._chat(
            self.model, [{"role": "system", "content": system}, *messages], None, on_text)
        return text

    def describe_image(self, system, question, image_jpeg, on_text=None) -> str:
        image = base64.standard_b64encode(image_jpeg).decode("ascii")
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": question, "images": [image]},
        ]
        text, _ = self._chat(self.vision_model, messages, None, on_text)
        return text
