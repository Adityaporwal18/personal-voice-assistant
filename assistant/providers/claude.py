"""Claude: the main brain, paid by the monthly API credit of the Claude plan.

- The fast model (Haiku) handles normal commands and short replies.
- The smart model (Sonnet) handles harder questions and photos.
"""

from __future__ import annotations

import base64
from pathlib import Path

from ..config import env
from .base import Decision, OnText, Provider, ProviderError, ToolCall, strict_schema

# Limits of strict tool use in the Claude API.
MAX_STRICT_TOOLS = 20
MAX_OPTIONAL_INPUTS = 24

# An extra tool only Claude gets. The fast model calls it to hand a hard
# question to the smart model. It is handled here and is not a laptop action.
THINK_HARDER = {
    "name": "think_harder",
    "description": (
        "Hand the question to a stronger model. Use this only when the user asks "
        "something that needs careful reasoning or a long exact answer, such as "
        "maths, code, or a detailed explanation. Never use it for laptop actions "
        "or simple facts."
    ),
    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
}

# Lets the API retry on another Claude model if a safety check declines a
# request on the smart model. The fast model has no such option.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeProvider(Provider):
    name = "claude"
    label = "Claude"
    paid = True

    def __init__(self, client=None):
        self.fast_model = env("CLAUDE_FAST_MODEL", "claude-haiku-5-5")
        self.smart_model = env("CLAUDE_SMART_MODEL", "claude-sonnet-5-5")
        self._client = client  # tests pass a fake client here

    def configured(self) -> bool:
        if self._client is not None:
            return True
        return bool(
            env("ANTHROPIC_API_KEY")
            or env("ANTHROPIC_AUTH_TOKEN")
            or (Path.home() / ".config" / "anthropic").exists()
        )

    def _get_client(self):
        if self._client is None:
            import anthropic

            # Short connect timeout so the fallback starts quickly when offline.
            self._client = anthropic.Anthropic(
                timeout=anthropic.Timeout(40.0, connect=4.0), max_retries=1
            )
        return self._client

    @staticmethod
    def _system(system: str) -> list[dict]:
        # The system prompt and tool list do not change between commands, so
        # they are cached. Cached input is cheaper and faster.
        return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    def _stream(self, on_text: OnText | None, beta: bool = False, **request):
        """Send one request, pass text on as it arrives, return the final message."""
        import anthropic

        client = self._get_client()
        api = client.beta.messages if beta else client.messages
        try:
            with api.stream(**request) as stream:
                for text in stream.text_stream:
                    if on_text and text:
                        on_text(text)
                final = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError(f"Claude key was not accepted: {exc.message}", "auth") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError(f"Claude access denied: {exc.message}", "auth") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError(f"Claude rate limit reached: {exc.message}", "quota") from exc
        except anthropic.APIStatusError as exc:
            message = str(getattr(exc, "message", exc))
            # 402, or "credit balance is too low", means the credit is used up.
            if exc.status_code == 402 or "credit" in message.lower() or "spend limit" in message.lower():
                raise ProviderError(f"Claude credit is used up: {message}", "quota") from exc
            raise ProviderError(f"Claude error {exc.status_code}: {message}", "error") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Could not reach Claude", "network") from exc
        except ValueError as exc:
            # The tool input could not be read as JSON.
            raise ProviderError(f"Claude sent a broken tool call: {exc}", "error") from exc

        if final.stop_reason == "refusal":
            raise ProviderError("Claude declined this request", "refusal")
        return final

    @staticmethod
    def _text(final) -> str:
        # A reply can start with "thinking" blocks, so read blocks by type.
        return "".join(b.text for b in final.content if b.type == "text").strip()

    def pick_action(self, system, messages, tools, on_text=None, must_call=False,
                    strict=False) -> Decision:
        # (A forced tool call is not used with Claude: it cannot be combined
        # with the model's thinking. The retry instruction is enough.)
        tool_params = self.tool_params(tools, strict or must_call)
        tool_params.append({**THINK_HARDER, "eager_input_streaming": True})

        final = self._stream(
            on_text,
            model=self.fast_model,
            max_tokens=4000,
            system=self._system(system),
            messages=messages,
            tools=tool_params,
            output_config={"effort": "low"},
        )

        tool_blocks = [b for b in final.content if b.type == "tool_use"]
        if tool_blocks and final.stop_reason == "max_tokens":
            # A cut-off tool input can look valid. Never run it.
            raise ProviderError("Claude's tool call was cut off", "error")

        decision = Decision(text=self._text(final))
        for block in tool_blocks:
            if block.name == "think_harder":
                decision.hard = True
            else:
                args = block.input if isinstance(block.input, dict) else {}
                decision.calls.append(ToolCall(block.name, args))
        return decision

    @staticmethod
    def tool_params(tools: list[dict], strict: bool = False) -> list[dict]:
        """The tool list in Claude's form.

        strict: Claude's own sampling is held to the JSON schema, so a tool
        call cannot have a wrong type or an unknown field. The API allows 20
        strict tools and 24 optional inputs per request, so the tools that
        take inputs go first. Tools with no inputs have nothing to get wrong.

        Strict mode was measured to add about one second to every command on
        this laptop's connection (median 1.9 s against 0.76 s). So by default
        it is used for the retry only. Either way, the safety gate checks
        every call against the same schema before it runs.
        """
        params, strict_count, optional_count = [], 0, 0
        for tool in tools:
            schema = tool["parameters"]
            properties = schema.get("properties", {})
            optional = len(properties) - len(schema.get("required", []))
            entry = {"name": tool["name"], "description": tool["description"]}
            if (strict and properties and strict_count < MAX_STRICT_TOOLS
                    and optional_count + optional <= MAX_OPTIONAL_INPUTS):
                strict_count += 1
                optional_count += optional
                entry.update(strict=True, input_schema=strict_schema(schema))
            else:
                # Not strict: the input streams as it is written and is checked
                # by the safety gate.
                entry.update(input_schema=schema, eager_input_streaming=True)
            params.append(entry)
        return params

    def answer(self, system, messages, on_text=None, hard=False) -> str:
        if hard:
            final = self._stream(
                on_text,
                beta=True,
                model=self.smart_model,
                max_tokens=8000,
                system=self._system(system),
                messages=messages,
                output_config={"effort": "medium"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        else:
            final = self._stream(
                on_text,
                model=self.fast_model,
                max_tokens=4000,
                system=self._system(system),
                messages=messages,
                output_config={"effort": "low"},
            )
        return self._text(final)

    def describe_image(self, system, question, image_jpeg, on_text=None) -> str:
        image = base64.standard_b64encode(image_jpeg).decode("ascii")
        final = self._stream(
            on_text,
            beta=True,
            model=self.smart_model,
            max_tokens=4000,
            system=self._system(system),
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image",
                     "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
                    {"type": "text", "text": question},
                ],
            }],
            output_config={"effort": "low"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        return self._text(final)
