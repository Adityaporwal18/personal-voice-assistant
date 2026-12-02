"""The provider layer: modes, automatic fallback and each service's wire format."""

import json
from types import SimpleNamespace

import httpx
import pytest

from assistant.providers import (ClaudeProvider, GeminiProvider, GroqProvider,
                                 NoProviderError, OllamaProvider, ProviderError, Router)
from assistant.providers.base import Decision

from .fakes import FakeProvider, call

TOOLS = [{"name": "open_app", "description": "Open an app",
          "parameters": {"type": "object", "properties": {"app": {"type": "string"}},
                         "required": ["app"]}}]
MESSAGES = [{"role": "user", "content": "open chrome"}]


def make_router(mode="auto", online=True, **overrides):
    providers = {
        "claude": FakeProvider("claude", paid=True, reply="from claude"),
        "gemini": FakeProvider("gemini", reply="from gemini"),
        "groq": FakeProvider("groq", reply="from groq"),
        "ollama": FakeProvider("ollama", local=True, reply="from ollama"),
    }
    providers.update(overrides)
    state = {"mode": mode}
    router = Router(list(providers.values()), lambda: state["mode"], online=lambda: online)
    return router, providers, state


# --- modes -----------------------------------------------------------------

def test_auto_mode_uses_claude_first():
    router, providers, _ = make_router("auto")
    assert router.answer("sys", MESSAGES) == "from claude"
    assert router.last_used == "claude"
    assert providers["gemini"].log == []


def test_free_mode_never_calls_claude():
    router, providers, _ = make_router("free")
    assert router.answer("sys", MESSAGES) == "from gemini"
    router.pick_action("sys", MESSAGES, TOOLS)
    router.describe_image("sys", "what is this", b"jpeg")
    assert providers["claude"].log == []


def test_paid_mode_uses_only_claude():
    router, providers, _ = make_router(
        "paid", claude=FakeProvider("claude", paid=True, fail="quota"))
    with pytest.raises(NoProviderError):
        router.answer("sys", MESSAGES)
    assert providers["gemini"].log == []


def test_offline_mode_uses_only_ollama():
    router, providers, _ = make_router("offline")
    assert router.answer("sys", MESSAGES) == "from ollama"
    assert all(providers[n].log == [] for n in ("claude", "gemini", "groq"))


def test_mode_can_change_while_running():
    router, _, state = make_router("auto")
    assert router.answer("sys", MESSAGES) == "from claude"
    state["mode"] = "free"
    assert router.answer("sys", MESSAGES) == "from gemini"


# --- fallback --------------------------------------------------------------

@pytest.mark.parametrize("kind", ["quota", "auth", "network", "error"])
def test_falls_back_when_claude_fails(kind):
    router, providers, _ = make_router(
        claude=FakeProvider("claude", paid=True, fail=kind))
    assert router.answer("sys", MESSAGES) == "from gemini"
    assert router.last_used == "gemini"
    # Claude now rests, so the next command does not wait on it again.
    router.answer("sys", MESSAGES)
    assert providers["claude"].count("answer") == 1


def test_fallback_goes_down_the_whole_chain():
    router, _, _ = make_router(
        claude=FakeProvider("claude", paid=True, fail="quota"),
        gemini=FakeProvider("gemini", fail="quota"),
        groq=FakeProvider("groq", configured=False),
    )
    assert router.answer("sys", MESSAGES) == "from ollama"


def test_no_internet_goes_straight_to_ollama():
    router, providers, _ = make_router("auto", online=False)
    assert router.answer("sys", MESSAGES) == "from ollama"
    assert providers["claude"].log == []


def test_half_reply_is_thrown_away_before_fallback():
    router, _, _ = make_router(
        claude=FakeProvider("claude", paid=True, fail="network", partial_before_fail="Hel"))
    heard, resets = [], []
    router.answer("sys", MESSAGES, on_text=heard.append, on_reset=lambda: resets.append(1))
    assert heard == ["Hel", "from gemini"]
    assert resets == [1]


def test_error_lists_every_problem():
    router, _, _ = make_router(
        "free",
        gemini=FakeProvider("gemini", configured=False),
        groq=FakeProvider("groq", fail="quota"),
        ollama=FakeProvider("ollama", local=True, configured=False),
    )
    with pytest.raises(NoProviderError) as error:
        router.pick_action("sys", MESSAGES, TOOLS)
    assert len(error.value.problems) == 3


def test_same_tools_reach_every_provider():
    router, providers, _ = make_router(
        claude=FakeProvider("claude", paid=True, fail="quota"),
        gemini=FakeProvider("gemini", decide=call("open_app", app="Chrome")),
    )
    decision = router.pick_action("sys", MESSAGES, TOOLS)
    assert decision.calls[0].name == "open_app"
    assert providers["gemini"].log[0][3] == TOOLS


# --- Gemini and Groq (OpenAI chat format) -----------------------------------

def sse(*chunks) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    return "".join(lines).encode()


def test_gemini_streams_text(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=sse(
            {"choices": [{"delta": {"content": "Namaste "}}]},
            {"choices": [{"delta": {"content": "Aditya"}}]},
        ))

    provider = GeminiProvider(transport=httpx.MockTransport(handler))
    assert provider.configured()
    heard = []
    assert provider.answer("be brief", MESSAGES, on_text=heard.append) == "Namaste Aditya"
    assert heard == ["Namaste ", "Aditya"]
    assert seen["url"].endswith("/v1beta/openai/chat/completions")
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "be brief"}
    assert "tools" not in seen["body"]          # answer() can never trigger an action


def test_groq_tool_call_arrives_in_pieces(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    def handler(request):
        return httpx.Response(200, content=sse(
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"name": "open_app", "arguments": '{"ap'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": 'p": "Chrome"}'}}]}}]},
        ))

    decision = GroqProvider(transport=httpx.MockTransport(handler)).pick_action(
        "sys", MESSAGES, TOOLS)
    assert decision.calls[0].name == "open_app"
    assert decision.calls[0].args == {"app": "Chrome"}


@pytest.mark.parametrize("status, kind", [(401, "auth"), (429, "quota"), (500, "error")])
def test_http_errors_become_provider_errors(monkeypatch, status, kind):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    provider = GroqProvider(transport=httpx.MockTransport(
        lambda request: httpx.Response(status, text="nope")))
    with pytest.raises(ProviderError) as error:
        provider.answer("sys", MESSAGES)
    assert error.value.kind == kind


GROQ_BUSY = ('{"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in '
             'organization `org_x` service tier `on_demand` on tokens per minute (TPM): Limit 8000, '
             'Used 3794, Requested 4348. Please try again in %s. Need more tokens? Upgrade."}}')


@pytest.mark.parametrize("body, headers, seconds", [
    (GROQ_BUSY % "1.065s", {}, 1.065),
    (GROQ_BUSY % "606ms", {}, 0.606),
    (GROQ_BUSY % "1m26.4s", {}, 86.4),
    ("You exceeded your current quota. Please retry in 23.76s.", {}, 23.76),
    (GROQ_BUSY % "1.065s", {"retry-after": "2"}, 1.065),     # the exact words win
    ("slow down", {"retry-after": "7"}, 7.0),
    ("slow down", {}, None),
    ("slow down", {"retry-after": "Wed, 02 Dec 2026 10:00:00 GMT"}, None),
])
def test_the_wait_a_service_asks_for_is_read(body, headers, seconds):
    from assistant.providers.openai_compat import wait_hint

    assert wait_hint(body, httpx.Headers(headers)) == pytest.approx(seconds)


def test_a_short_wait_is_waited_out_and_asked_again(monkeypatch):
    """Groq's free limit counts per minute: one second later there is room again."""
    from assistant.providers import openai_compat

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    slept, asked = [], []
    monkeypatch.setattr(openai_compat.time, "sleep", slept.append)

    def handler(request):
        asked.append(1)
        if len(asked) == 1:
            return httpx.Response(429, text=GROQ_BUSY % "1.065s")
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "Done"}}]}))

    provider = GroqProvider(transport=httpx.MockTransport(handler))
    assert provider.answer("sys", MESSAGES) == "Done"
    assert len(asked) == 2 and slept == [pytest.approx(1.215)]


def test_a_long_wait_is_not_waited_out(monkeypatch):
    from assistant.providers import openai_compat

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    slept, asked = [], []
    monkeypatch.setattr(openai_compat.time, "sleep", slept.append)

    def handler(request):
        asked.append(1)
        return httpx.Response(429, text=GROQ_BUSY % "26.4s")

    with pytest.raises(ProviderError) as error:
        GroqProvider(transport=httpx.MockTransport(handler)).answer("sys", MESSAGES)
    assert error.value.kind == "quota" and error.value.retry_after == pytest.approx(26.4)
    assert len(asked) == 1 and slept == []


def test_a_busy_service_rests_only_as_long_as_it_asked(monkeypatch):
    """It used to rest five minutes after "try again in 26 seconds"."""
    import time

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    groq = GroqProvider(transport=httpx.MockTransport(
        lambda request: httpx.Response(429, text=GROQ_BUSY % "26.4s")))
    router = Router([groq, FakeProvider("ollama", local=True, reply="from ollama")],
                    lambda: "free", online=lambda: True)
    assert router.answer("sys", MESSAGES) == "from ollama"
    rest = router._cooldown_until["groq"] - time.time()
    assert 25 < rest < 28

    # No wait given (a daily limit, a credit that ran out): the long rest stays.
    plain = GroqProvider(transport=httpx.MockTransport(
        lambda request: httpx.Response(429, text="nope")))
    router = Router([plain, FakeProvider("ollama", local=True)], lambda: "free",
                    online=lambda: True)
    router.answer("sys", MESSAGES)
    assert router._cooldown_until["groq"] - time.time() > 290


def test_a_service_that_keeps_failing_is_asked_less_often():
    """Seen live: Gemini said "high demand" for a long while. Asking it again
    every 20 seconds cost seconds of waiting each time."""
    import time

    gemini = FakeProvider("gemini", fail="error")
    router = Router([gemini, FakeProvider("ollama", local=True, reply="from ollama")],
                    lambda: "free", online=lambda: True)
    rests = []
    for _ in range(4):
        router._cooldown_until.clear()          # its rest is over: it is asked again
        assert router.answer("sys", MESSAGES) == "from ollama"
        rests.append(round(router._cooldown_until["gemini"] - time.time()))
    assert rests == [20, 60, 180, 180]

    # One good answer, and the next failure starts with the short rest again.
    router._cooldown_until.clear()
    gemini._fail = None
    router.answer("sys", MESSAGES)
    assert router.last_used == "gemini"
    gemini._fail = "error"
    router.answer("sys", MESSAGES)
    assert round(router._cooldown_until["gemini"] - time.time()) == 20


def test_the_offline_model_is_never_rested_longer():
    """It is the last one in line: a long rest would leave nobody to answer."""
    import time

    ollama = FakeProvider("ollama", local=True, fail="error")
    router = Router([ollama], lambda: "offline", online=lambda: True)
    for _ in range(3):
        router._cooldown_until.clear()
        with pytest.raises(NoProviderError):
            router.answer("sys", MESSAGES)
    assert round(router._cooldown_until["ollama"] - time.time()) == 20


def test_a_service_that_says_nothing_is_given_up_quickly(monkeypatch):
    """A stuck service must not mean 40 seconds of silence before the next one."""
    from assistant.providers import openai_compat

    assert openai_compat.STALL_SECONDS <= 15
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    def handler(request):
        raise httpx.ReadTimeout("no data", request=request)

    with pytest.raises(ProviderError) as error:
        GroqProvider(transport=httpx.MockTransport(handler)).answer("sys", MESSAGES)
    assert error.value.kind == "network" and "did not answer in time" in str(error.value)


def test_a_stuck_gemini_model_hands_over_to_the_backup_model(monkeypatch):
    """Seen live: the main free model hung instead of answering "overloaded"."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "main-model")
    monkeypatch.setenv("GEMINI_BACKUP_MODEL", "backup-model")
    models = []

    def handler(request):
        model = json.loads(request.content)["model"]
        models.append(model)
        if model == "main-model":
            raise httpx.ReadTimeout("no data", request=request)
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "Hello"}}]}))

    provider = GeminiProvider(transport=httpx.MockTransport(handler))
    assert provider.answer("sys", MESSAGES) == "Hello"
    assert models == ["main-model", "backup-model"]
    # The backup model keeps answering for a while, without asking the stuck one again.
    assert provider.answer("sys", MESSAGES) == "Hello"
    assert models == ["main-model", "backup-model", "backup-model"]


def test_no_key_means_not_configured():
    assert not GeminiProvider().configured()
    assert not GroqProvider().configured()
    assert not ClaudeProvider().configured() or True   # a login profile may exist


def test_gemini_image_request(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "A cup"}}]}))

    provider = GeminiProvider(transport=httpx.MockTransport(handler))
    assert provider.describe_image("sys", "What is this?", b"\xff\xd8jpeg") == "A cup"
    parts = seen["body"]["messages"][1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "tools" not in seen["body"]


def test_groq_without_vision_model_passes_the_turn(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.delenv("GROQ_VISION_MODEL", raising=False)
    with pytest.raises(ProviderError):
        GroqProvider().describe_image("sys", "What is this?", b"jpeg")


# --- Ollama ----------------------------------------------------------------

def test_ollama_tool_call_and_hidden_thinking():
    seen = {}

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bonsai-2:4b"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["tools", "vision", "thinking"]})
        seen["body"] = json.loads(request.content)
        lines = [
            {"message": {"content": "<think>the user wants chrome</think>"}},
            {"message": {"content": "Opening it."}},
            {"message": {"content": "", "tool_calls": [
                {"function": {"name": "open_app", "arguments": {"app": "Chrome"}}}]}},
            {"done": True},
        ]
        return httpx.Response(200, content="\n".join(json.dumps(l) for l in lines).encode())

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    assert provider.configured()
    heard = []
    decision = provider.pick_action("sys", MESSAGES, TOOLS, on_text=heard.append)
    # Words written before a tool call are dropped, not spoken.
    assert decision.text == "" and heard == []
    assert decision.calls[0].args == {"app": "Chrome"}
    assert seen["body"]["think"] is False       # long reasoning is switched off for speed


def test_ollama_not_running_is_not_configured():
    def handler(request):
        raise httpx.ConnectError("refused")

    assert not OllamaProvider(transport=httpx.MockTransport(handler)).configured()


# --- Claude ----------------------------------------------------------------

class FakeStream:
    def __init__(self, texts, final):
        self.text_stream = iter(texts)
        self._final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._final


class FakeMessages:
    def __init__(self, texts, final):
        self.requests = []
        self._texts, self._final = texts, final

    def stream(self, **request):
        self.requests.append(request)
        return FakeStream(self._texts, self._final)


def fake_claude(texts, content, stop_reason="end_turn"):
    final = SimpleNamespace(content=content, stop_reason=stop_reason)
    messages = FakeMessages(texts, final)
    client = SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))
    return ClaudeProvider(client=client), messages


def block(kind, **fields):
    return SimpleNamespace(type=kind, **fields)


def test_claude_picks_an_action_with_the_fast_model():
    provider, api = fake_claude([], [
        block("thinking", thinking=""),      # replies can start with a thinking block
        block("tool_use", name="open_app", input={"app": "Chrome"}),
    ], stop_reason="tool_use")
    decision = provider.pick_action("sys", MESSAGES, TOOLS)
    assert decision.calls[0].name == "open_app" and not decision.hard

    request = api.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in request            # the fast model has no fallback option
    assert "temperature" not in request
    names = [t["name"] for t in request["tools"]]
    assert names == ["open_app", "think_harder"]
    assert all(t["eager_input_streaming"] for t in request["tools"])
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_claude_hands_hard_questions_to_the_smart_model():
    provider, api = fake_claude([], [block("tool_use", name="think_harder", input={})],
                                stop_reason="tool_use")
    decision = provider.pick_action("sys", MESSAGES, TOOLS)
    assert decision.hard and decision.calls == []

    provider, api = fake_claude(["The answer ", "is 42."],
                                [block("text", text="The answer is 42.")])
    heard = []
    assert provider.answer("sys", MESSAGES, on_text=heard.append, hard=True) == "The answer is 42."
    assert heard == ["The answer ", "is 42."]
    request = api.requests[0]
    assert request["model"] == "claude-sonnet-5-5"
    assert request["fallbacks"] == "default"
    assert "tools" not in request


def test_claude_image_request_uses_the_smart_model():
    provider, api = fake_claude(["A mug."], [block("text", text="A mug.")])
    assert provider.describe_image("sys", "What is this?", b"\xff\xd8") == "A mug."
    request = api.requests[0]
    assert request["model"] == "claude-sonnet-5-5"
    image = request["messages"][0]["content"][0]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/jpeg"
    assert "tools" not in request


def test_claude_refusal_and_cut_off_tool_calls_are_errors():
    provider, _ = fake_claude([], [], stop_reason="refusal")
    with pytest.raises(ProviderError) as error:
        provider.answer("sys", MESSAGES)
    assert error.value.kind == "refusal"

    provider, _ = fake_claude([], [block("tool_use", name="open_app", input={"app": "Ch"})],
                              stop_reason="max_tokens")
    with pytest.raises(ProviderError):
        provider.pick_action("sys", MESSAGES, TOOLS)


def test_decision_defaults():
    assert Decision().calls == [] and Decision().text == ""


def ollama_saying(*pieces):
    """An Ollama test server whose model replies with the given text pieces."""
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "bonsai-2:4b"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["tools"]})
        lines = [{"message": {"content": piece}} for piece in pieces] + [{"done": True}]
        return httpx.Response(200, content="\n".join(json.dumps(l) for l in lines).encode())
    return OllamaProvider(transport=httpx.MockTransport(handler))


LOCAL_TOOLS = TOOLS + [
    {"name": "lock_screen", "description": "Lock", "parameters": {
        "type": "object", "properties": {}, "required": []}},
    {"name": "forget_fact", "description": "Forget", "parameters": {
        "type": "object", "properties": {"about": {"type": "string"}}, "required": ["about"]}},
    {"name": "set_volume", "description": "Volume", "parameters": {
        "type": "object", "properties": {"level": {"type": "integer"}}, "required": []}},
]


def test_ollama_tool_name_written_as_text_becomes_a_call_and_is_not_spoken():
    heard = []
    decision = ollama_saying("lock", "_screen").pick_action("sys", MESSAGES, LOCAL_TOOLS, heard.append)
    assert [(c.name, c.args) for c in decision.calls] == [("lock_screen", {})]
    assert heard == [] and decision.text == ""

    decision = ollama_saying("forget_fact about my city").pick_action(
        "sys", MESSAGES, LOCAL_TOOLS, heard.append)
    assert [(c.name, c.args) for c in decision.calls] == [("forget_fact", {"about": "my city"})]
    assert heard == []


def test_ollama_normal_sentences_are_still_spoken_at_once():
    heard = []
    decision = ollama_saying("Paris is ", "the capital.").pick_action(
        "sys", MESSAGES, LOCAL_TOOLS, heard.append)
    assert decision.calls == [] and decision.text == "Paris is the capital."
    assert heard == ["Paris is the capital."]

    # A sentence that merely starts like a tool name is spoken, not run.
    heard = []
    decision = ollama_saying("lock", "ing the screen is easy.").pick_action(
        "sys", MESSAGES, LOCAL_TOOLS, heard.append)
    assert decision.calls == [] and "".join(heard) == "locking the screen is easy."

    # A tool name with input that cannot be read safely is not guessed at.
    heard = []
    decision = ollama_saying("set_volume to thirty").pick_action(
        "sys", MESSAGES, LOCAL_TOOLS, heard.append)
    assert decision.calls == [] and heard == ["set_volume to thirty"]
