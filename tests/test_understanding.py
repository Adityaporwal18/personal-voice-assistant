"""Understanding the command: name repair, both scripts, strict tool calls, honest "done",
"did you mean", and corrections the user teaches."""

import httpx
import pytest

from assistant import language, prompts, understand
from assistant.actions import REGISTRY, laptop
from assistant.providers.base import Decision, ToolCall, strict_schema
from assistant.providers.claude import ClaudeProvider
from assistant.providers.gemini import GeminiProvider
from assistant.providers.groq import GroqProvider
from assistant.server.app import create_app
from assistant.types import Source

from .fakes import FakeProvider, call
from .helpers import FakeLaptop, make_core
from .test_server import browser

MODES = ["auto", "free"]


@pytest.fixture
def world(monkeypatch, tmp_path):
    return FakeLaptop(monkeypatch, tmp_path)


def picker(providers, mode):
    return providers["claude" if mode == "auto" else "gemini"]


# --- fuzzy names -------------------------------------------------------------------------

@pytest.mark.parametrize("heard, expected", [
    ("open crome", "open Chrome"),
    ("open spotifi and play music", "open Spotify and play music"),
    ("crome khol do", "Chrome khol do"),
    ("क्रोम खोलो", "Chrome खोलो"),                    # Hindi letters, matched by sound
    ("स्पॉटिफाई बंद कर दो", "Spotify बंद कर दो"),
    ("call riyaa now", "call Riya now"),               # a person from the list in Settings
    ("open figmaa", "open Figma"),                     # the user's own word list
    ("open chrome", "open chrome"),                    # already right: untouched
    ("make a note about the mail", "make a note about the mail"),   # normal words stay
    ("what is the code for this", "what is the code for this"),
    ("kal ka mausam batao", "kal ka mausam batao"),
])
def test_misheard_names_are_repaired(data_dir, world, heard, expected):
    core, _ = make_core(data_dir)
    core.settings.set("contacts", "Riya, Aarav")
    core.settings.set("extra_words", "Figma")
    assert understand.fix_names(core, heard) == expected


def test_real_words_are_never_repaired_when_a_dictionary_is_loaded(data_dir, world):
    core, _ = make_core(data_dir)
    core.settings.set("extra_words", "Figma")
    assert understand.fix_names(core, "explain sigma rules") == "explain Figma rules"   # no dictionary
    core.is_word = lambda word: word in {"sigma", "explain", "rules"}                # the wake model's
    assert understand.fix_names(core, "explain sigma rules") == "explain sigma rules"


@pytest.mark.parametrize("mode", MODES)
def test_crome_opens_chrome(data_dir, world, mode):
    """The whole path: the misheard word is repaired before the AI sees it, and the app
    name the AI sends is matched loosely too."""
    core, providers = make_core(data_dir, mode=mode, decide=call("open_app", app="crome"))
    reply = core.brain.handle("open crome")
    assert world.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.understood == "open Chrome"
    assert "open Chrome" in picker(providers, mode).log[0][2][-1]["content"]


@pytest.mark.parametrize("said", ["crome", "krom", "Chrom", "क्रोम", "chrome"])
def test_app_names_are_matched_by_spelling_and_by_sound(world, said):
    assert laptop.match_apps(said) == ["Google Chrome"]


def test_two_equally_close_apps_ask_instead_of_guessing(data_dir, world):
    world.apps.update({"pages": "Pages", "paged": "Paged"})
    assert laptop.match_apps("pagez") == ["Pages", "Paged"]
    assert laptop.match_apps("pages") == ["Pages"]                 # an exact name is never a tie
    core, _ = make_core(data_dir, mode="offline", decide=call("open_app", app="pagez"))
    reply = core.brain.handle("open pagez")
    assert reply.text == "Did you mean Pages or Paged?" and world.did("open_app") == []


def test_misheard_file_names_are_found(data_dir, world, monkeypatch, tmp_path):
    resume = tmp_path / "Resume 2026.pdf"
    resume.write_text("x")
    monkeypatch.setattr(laptop, "fuzzy_files", lambda query, limit=8: [resume])
    core, _ = make_core(data_dir, decide=call("find_file", name="rezume"))
    reply = core.brain.handle("find my rezume")
    assert reply.outcomes[0].data[0]["name"] == "Resume 2026.pdf"


def test_gmail_asked_as_an_app_opens_the_website(data_dir, world):
    core, _ = make_core(data_dir, decide=call("open_app", app="Gmail"))
    reply = core.brain.handle("Gmail khol do")
    assert reply.outcomes[0].action == "open_site" and reply.outcomes[0].status == "done"
    assert world.did("open_url") == [("open_url", "https://mail.google.com")]


# --- Roman and Devanagari are the same command -------------------------------------------------

@pytest.mark.parametrize("hindi, roman", [
    ("क्रोम खोलो", "krom kholo"), ("आवाज़ कम करो", "aavaaz kam karo"),
    ("बंद कर दो", "band kar do"), ("कल सुबह 7 बजे", "kal subah 7 baje"),
    ("Chrome खोलो", "Chrome kholo"), ("plain english", "plain english"),
])
def test_hindi_letters_to_english_letters(hindi, roman):
    assert language.romanize(hindi) == roman


@pytest.mark.parametrize("roman, hindi", [
    ("switch to free mode", "फ्री मोड में स्विच करो"),
    ("private mode on karo", "प्राइवेट मोड चालू करो"),
    ("offline mode on", "ऑफलाइन मोड ऑन करो"),
])
def test_mode_switch_rules_work_in_both_scripts(data_dir, roman, hindi):
    for said in (roman, hindi):
        core, providers = make_core(data_dir)
        reply = core.brain.handle(said)
        assert reply.outcomes and reply.outcomes[0].status == "done", said
        assert all(p.log == [] for p in providers.values())       # understood in code, no AI


@pytest.mark.parametrize("roman, hindi", [("haan", "हाँ"), ("nahi", "नहीं")])
def test_yes_and_no_in_both_scripts(roman, hindi):
    assert language.yes_or_no(roman) == language.yes_or_no(hindi) != "unclear"


def test_corrections_match_whichever_script_the_command_arrives_in(data_dir, world):
    core, _ = make_core(data_dir)
    core.corrections.add("क्रोम खोलो", "open Google Chrome", "phrase")
    assert core.corrections.apply("krom kholo") == "open Google Chrome"
    assert core.corrections.apply("क्रोम खोलो!") == "open Google Chrome"


def test_the_prompt_has_hinglish_examples_in_both_scripts():
    system = prompts.system_prompt("Assistant")
    examples = [line for line in system.splitlines() if line.startswith('- "') and "->" in line]
    assert len(examples) >= 15
    assert sum(1 for line in examples if language.DEVANAGARI.search(line)) >= 4
    assert sum(1 for line in examples if not language.DEVANAGARI.search(line)) >= 8
    for name in ("open_app", "close_app", "set_volume", "open_site", "weather", "set_reminder",
                 "remember_fact", "camera_read_text", "find_file"):
        assert f"-> {name}(" in system and name in REGISTRY
    assert "Nothing happens on the laptop unless you call a tool" in system


def test_the_examples_in_the_prompt_are_not_the_test_commands():
    """The accuracy check would measure nothing if the AI were shown its test questions."""
    from pathlib import Path

    import yaml

    system = prompts.system_prompt("Assistant").lower()
    data = yaml.safe_load((Path(__file__).parent / "commands.yaml").read_text(encoding="utf-8"))
    for commands in data.values():
        for item in commands:
            assert item["say"].lower().rstrip("?.! ") not in system, item["say"]


# --- strict structured tool calls ----------------------------------------------------------------

def test_every_tool_has_a_closed_json_schema():
    for act in REGISTRY.values():
        schema = act.schema()
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])


def test_strict_schema_forms():
    schema = REGISTRY["set_volume"].schema()
    claude = strict_schema(schema)
    assert claude["additionalProperties"] is False and claude["required"] == []
    assert "minimum" not in claude["properties"]["level"]          # not accepted in strict mode
    assert "from 0 to 100" in claude["properties"]["level"]["description"]
    openai = strict_schema(schema, all_required=True)
    assert openai["required"] == ["level", "change"]
    assert openai["properties"]["level"]["type"] == ["integer", "null"]
    assert None in openai["properties"]["change"]["enum"]


def test_claude_strict_tools_stay_inside_the_api_limits():
    tools = [act.tool() for act in REGISTRY.values()]
    plain = ClaudeProvider.tool_params(tools)
    assert not any(tool.get("strict") for tool in plain)            # the fast default
    strict = [tool for tool in ClaudeProvider.tool_params(tools, strict=True) if tool.get("strict")]
    assert 15 <= len(strict) <= 20
    optional = sum(len(t["input_schema"]["properties"]) - len(t["input_schema"]["required"])
                   for t in strict)
    assert optional <= 24
    for tool in strict:
        assert tool["input_schema"]["additionalProperties"] is False
        assert "eager_input_streaming" not in tool
        for spec in tool["input_schema"]["properties"].values():
            assert not {"minimum", "maximum", "maxLength"} & set(spec)


def chat_reply(tool_call=None, text=""):
    delta = {"content": text} if text else {"tool_calls": [{"index": 0, "function": tool_call}]}
    import json
    return "data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\ndata: [DONE]\n\n"


def test_a_service_without_strict_mode_gets_the_plain_schema_from_then_on(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.read())
        seen.append(body)
        if body["tools"][0]["function"].get("strict"):
            return httpx.Response(400, json={"error": "strict is not supported for this model"})
        return httpx.Response(200, text=chat_reply({"name": "open_app",
                                                    "arguments": '{"app": "Chrome"}'}))

    groq = GroqProvider(transport=httpx.MockTransport(handler))
    tools = [REGISTRY["open_app"].tool()]
    decision = groq.pick_action("s", [{"role": "user", "content": "open chrome"}], tools,
                                strict=True)
    assert decision.calls[0].name == "open_app" and groq.strict_tools is False
    assert len(seen) == 2 and "strict" not in seen[1]["tools"][0]["function"]
    groq.pick_action("s", [{"role": "user", "content": "again"}], tools, strict=True)
    assert len(seen) == 3                                           # no second failed try


def test_strict_mode_nulls_are_removed(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    reply = chat_reply({"name": "set_volume", "arguments": '{"level": 30, "change": null}'})
    groq = GroqProvider(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=reply)))
    decision = groq.pick_action("s", [{"role": "user", "content": "volume 30"}],
                                [REGISTRY["set_volume"].tool()], strict=True)
    assert decision.calls[0].args == {"level": 30}


def test_gemini_is_sent_the_plain_schema(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = []

    def handler(request):
        import json
        seen.append(json.loads(request.read()))
        return httpx.Response(200, text=chat_reply(text="ok"))

    GeminiProvider(transport=httpx.MockTransport(handler)).pick_action(
        "s", [{"role": "user", "content": "hi"}], [REGISTRY["set_volume"].tool()], strict=True)
    function = seen[0]["tools"][0]["function"]
    assert "strict" not in function and function["parameters"]["required"] == []


def test_ollama_retry_is_held_to_a_json_schema():
    from assistant.providers.ollama import OllamaProvider
    import json

    seen = []

    def handler(request):
        if request.url.path.endswith("/api/show"):
            return httpx.Response(200, json={"capabilities": ["tools"]})
        seen.append(json.loads(request.read()))
        line = json.dumps({"message": {"content": '{"tool": "open_app", "input": {"app": "Chrome"}}'}})
        return httpx.Response(200, text=line + "\n")

    ollama = OllamaProvider(transport=httpx.MockTransport(handler))
    tools = [REGISTRY["open_app"].tool(), REGISTRY["lock_screen"].tool()]
    decision = ollama.pick_action("s", [{"role": "user", "content": "open chrome"}], tools,
                                  must_call=True)
    assert decision.calls[0].name == "open_app" and decision.calls[0].args == {"app": "Chrome"}
    assert seen[0]["format"]["properties"]["tool"]["enum"] == ["open_app", "lock_screen"]
    assert "tools" not in seen[0] and "open_app(app: string)" in seen[0]["messages"][0]["content"]


@pytest.mark.parametrize("mode", MODES)
def test_strict_always_setting(data_dir, world, mode):
    core, providers = make_core(data_dir, mode=mode, decide=call("open_app", app="chrome"))
    core.brain.handle("open chrome")
    assert picker(providers, mode).asked[0]["strict"] is False       # the default: fast
    core.settings.set("strict_tools", "always")
    core.brain.handle("open chrome")
    assert picker(providers, mode).asked[1]["strict"] is True


# --- "done" needs a tool result ------------------------------------------------------------------

@pytest.mark.parametrize("claim", ["Done, Chrome is open.", "I've opened Chrome for you.",
                                   "Opening Chrome now.", "क्रोम खोल दिया।", "Chrome khol diya hai."])
def test_claims_are_recognised(claim):
    assert language.claims_action(claim)


@pytest.mark.parametrize("answer", ["Paris is the capital of France.", "I cannot do payments.",
                                    "When should I remind you?", "Opening hours are nine to five.",
                                    "कैमरा पर क्या है?", "Sorry, I could not find that app."])
def test_answers_are_not_claims(answer):
    assert not language.claims_action(answer)


@pytest.mark.parametrize("mode", MODES)
def test_done_without_a_tool_call_is_retried_and_then_works(data_dir, world, mode):
    script = [Decision(text="Done, Chrome is open."), call("open_app", app="chrome")]
    core, providers = make_core(data_dir, mode=mode, decide=script, reply="Chrome is open.")
    spoken = []
    reply = core.brain.handle("open chrome", on_text=spoken.append)
    asked = picker(providers, mode).asked
    assert len(asked) == 2
    assert asked[1]["must_call"] and asked[1]["strict"]              # the retry is strict
    assert "reply_in_words" in asked[1]["tools"] and "reply_in_words" not in asked[0]["tools"]
    retry_messages = picker(providers, mode).log[1][2]
    assert "did not call a tool" in retry_messages[-1]["content"]
    assert world.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.outcomes[0].status == "done"
    assert "".join(spoken) == "Opened Google Chrome."                # the false "done" was never spoken


@pytest.mark.parametrize("mode", MODES)
def test_done_twice_without_a_tool_call_is_reported_honestly(data_dir, world, mode):
    core, providers = make_core(data_dir, mode=mode, decide=Decision(text="Done, Chrome is open."))
    spoken = []
    reply = core.brain.handle("open chrome", on_text=spoken.append)
    assert picker(providers, mode).count("pick_action") == 2          # one retry, not more
    assert reply.text == "Sorry, that did not work. Nothing was done."
    assert "".join(spoken) == reply.text                             # nothing false was spoken
    assert world.calls == [] and reply.outcomes[0].status == "failed"
    row = core.log.recent()[0]
    assert row["action"] == "no_action" and row["status"] == "failed"


def test_honest_failure_is_in_the_reply_language(data_dir, world):
    core, _ = make_core(data_dir, decide=Decision(text="क्रोम खोल दिया।"))
    assert core.brain.handle("क्रोम खोलो").text == "माफ़ कीजिए, यह नहीं हो पाया। कुछ भी नहीं किया गया।"


def test_the_retry_may_answer_in_words(data_dir, world):
    """Forced to pick a tool, the AI can still say plainly that it cannot do something."""
    script = [Decision(text="Done!"),
              Decision(calls=[ToolCall("reply_in_words", {"text": "I cannot order food."})])]
    core, _ = make_core(data_dir, decide=script)
    reply = core.brain.handle("order a pizza")
    assert reply.text == "I cannot order food." and reply.outcomes == []


def test_a_normal_answer_is_streamed_without_waiting(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Paris is the capital of France."))
    spoken = []
    reply = core.brain.handle("what is the capital of France", on_text=spoken.append)
    assert "".join(spoken) == reply.text and providers["claude"].count("pick_action") == 1


def test_wrong_inputs_are_asked_for_again_once(data_dir, world):
    script = [Decision(calls=[ToolCall("set_volume", {"level": 500})]),
              call("set_volume", level=50)]
    core, providers = make_core(data_dir, decide=script)
    reply = core.brain.handle("volume 50")
    assert world.volume == 50 and reply.outcomes[0].status == "done"
    assert "was not valid" in providers["claude"].log[1][2][-1]["content"]


# --- "did you mean ...?" ---------------------------------------------------------------------------

def unsure(confidence=0.3):
    return Source(heard={"engine": "local", "engine_label": "Whisper", "confidence": confidence,
                         "seconds": 1.0})


@pytest.mark.parametrize("mode", MODES)
def test_low_confidence_asks_before_acting(data_dir, world, mode):
    core, _ = make_core(data_dir, mode=mode, decide=call("open_app", app="chrome"))
    reply = core.brain.handle("open crow", unsure())
    assert reply.text.startswith("I am not sure I heard you right. Did you mean: open the app")
    assert world.calls == [] and reply.pending["kind"] == "meant"
    reply = core.brain.handle("yes", unsure())
    assert world.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.outcomes[0].status == "done"


def test_no_to_did_you_mean_asks_to_say_it_again(data_dir, world):
    core, _ = make_core(data_dir, decide=call("open_app", app="chrome"))
    core.brain.handle("open crow", unsure())
    reply = core.brain.handle("no", unsure())
    assert reply.text == "Okay. Please say it again." and reply.expects_answer
    assert world.calls == [] and core.brain.pending() is None


def test_clear_speech_acts_at_once(data_dir, world):
    core, _ = make_core(data_dir, decide=call("open_app", app="chrome"))
    reply = core.brain.handle("open chrome", unsure(0.9))
    assert reply.pending is None and world.did("open_app")


def test_low_confidence_still_answers_questions_and_lookups(data_dir, world):
    core, _ = make_core(data_dir, decide=call("battery_status"), reply="80 percent.")
    reply = core.brain.handle("battery", unsure())
    assert reply.pending is None and reply.outcomes[0].status == "done"     # looking up does no harm
    core, _ = make_core(data_dir, decide=Decision(text="Paris."))
    assert core.brain.handle("capital of France", unsure()).text == "Paris."


def test_did_you_mean_in_hindi(data_dir, world):
    core, _ = make_core(data_dir, decide=call("open_app", app="chrome"))
    reply = core.brain.handle("क्रोम खोलो", unsure())
    assert reply.text.startswith("मुझे ठीक से सुनाई नहीं दिया।") and reply.pending


def test_low_confidence_plan_is_named_as_a_whole(data_dir, world):
    two = Decision(calls=[ToolCall("open_app", {"app": "chrome"}), ToolCall("take_screenshot", {})])
    core, _ = make_core(data_dir, decide=two)
    reply = core.brain.handle("open crow and screenshot", unsure())
    assert "open the app Google Chrome, then take a screenshot" in reply.text
    core.brain.handle("yes", unsure())
    assert world.did("open_app") and world.did("screenshot")


@pytest.mark.parametrize("mode", MODES)
def test_two_equally_likely_actions_ask_which_one(data_dir, world, mode):
    ask = Decision(calls=[ToolCall("ask_user", {
        "question": "Which one?", "choice_1": "open the Notes app",
        "choice_2": "make a new note"})])
    core, providers = make_core(data_dir, mode=mode, decide=ask)
    reply = core.brain.handle("notes")
    assert reply.text == "Did you mean open the Notes app, or make a new note?"
    assert reply.expects_answer and world.calls == [] and reply.outcomes == []
    assert "ask_user" in picker(providers, mode).asked[0]["tools"]
    # The answer is a new command, and the AI sees the question it asked.
    core.brain.handle("the first one")
    history = picker(providers, mode).log[-1][2]
    assert any("Did you mean open the Notes app" in m["content"] for m in history)


def test_a_question_makes_the_microphone_listen_for_the_answer(data_dir, world):
    import numpy as np
    from .test_voice import make_loop

    ask = Decision(calls=[ToolCall("ask_user", {"question": "Which city?"})])
    core, loop, _ = make_loop(data_dir, heard="weather", decide=ask)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.speaker.said == ["Which city?"] and loop._follow_up >= 8.0


# --- "no, I meant ..." -------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_no_i_meant_fixes_the_word_and_remembers_it(data_dir, world, mode):
    def decide(text):
        return call("open_app", app="chrome") if "Chrome" in text else Decision(
            text="I could not find an app called crow.")

    core, providers = make_core(data_dir, mode=mode, decide=decide, reply="Chrome is open.")
    events = []
    core.events.subscribe(events.append)
    core.brain.handle("open crow")
    assert world.calls == []
    reply = core.brain.handle("no, I meant Chrome")
    assert world.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.understood == "open Chrome"
    learned = next(e for e in events if e["type"] == "learned")
    assert learned["heard"] == "open crow" and learned["meant"] == "open Chrome"
    assert core.corrections.all()[0]["heard"] == "crow"

    # Next time the same mishearing is put right before the AI sees it.
    world.calls.clear()
    reply = core.brain.handle("please open crow")
    assert world.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.understood == "please open Chrome"
    assert picker(providers, mode).log[-2][0] == "pick_action"


@pytest.mark.parametrize("said", ["no, I meant set a timer for ten minutes",
                                  "nahi, mera matlab set a timer for ten minutes tha",
                                  "नहीं, मेरा मतलब set a timer for ten minutes था",
                                  "I said set a timer for ten minutes"])
def test_a_whole_command_can_be_corrected(data_dir, world, said):
    def decide(text):
        return call("set_timer", minutes=10) if "timer" in text else call("weather", city="Tennessee")

    core, _ = make_core(data_dir, decide=decide)
    core.brain.handle("set a tyre for ten minutes")
    reply = core.brain.handle(said)
    assert reply.outcomes[0].action == "set_timer"
    assert core.corrections.apply("Set a tyre for ten minutes.") == "set a timer for ten minutes"


def test_a_correction_cancels_a_waiting_question(data_dir, world):
    def decide(text):
        return call("close_app", app="notes") if "Notes" in text else call("close_app", app="chrome")

    core, _ = make_core(data_dir, decide=decide)
    core.brain.handle("close nodes")
    assert core.brain.pending() is not None
    reply = core.brain.handle("no, I meant Notes")
    assert "Notes" in reply.pending["what"] and world.did("quit_app") == []
    core.brain.handle("yes")
    assert world.did("quit_app") == [("quit_app", "Notes")]


def test_corrections_can_be_listed_and_forgotten(data_dir, world):
    from .test_server import pair_phone

    core, _ = make_core(data_dir)
    core.corrections.add("crow", "Chrome", "word")
    app = create_app(core)
    laptop_browser = browser(core, app=app)
    rows = laptop_browser.get("/api/corrections").json()
    assert rows[0]["heard"] == "crow" and rows[0]["meant"] == "Chrome"
    phone, _ = pair_phone(core, app)
    assert phone.delete(f"/api/corrections/{rows[0]['id']}").status_code == 403
    assert laptop_browser.delete(f"/api/corrections/{rows[0]['id']}").json() == {"ok": True}
    assert core.corrections.all() == [] and core.corrections.apply("open crow") == "open crow"


def test_corrections_are_encrypted_and_feed_the_speech_hint(data_dir, world):
    import sqlite3

    core, _ = make_core(data_dir)
    core.corrections.add("crow", "Kubernetes", "word")
    raw = sqlite3.connect(data_dir / "assistant.db").execute(
        "SELECT heard, meant FROM corrections").fetchone()
    assert "crow" not in raw[0] and "Kubernetes" not in raw[1]
    assert "Kubernetes" in understand.hint_words(core)


def test_meant_without_an_earlier_command_is_a_normal_command(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="What do you mean?"))
    core.brain.handle("no, I meant Chrome")
    assert core.corrections.all() == [] and providers["claude"].count("pick_action") == 1


def test_a_tool_call_written_as_text_in_the_example_form_is_read():
    from assistant.providers.ollama import call_written_as_text

    tools = [REGISTRY[name].tool() for name in ("cancel_scheduled", "set_volume", "lock_screen")]
    found = call_written_as_text('cancel_scheduled(about="chai timer")', tools)
    assert found.name == "cancel_scheduled" and found.args == {"about": "chai timer"}
    found = call_written_as_text("set_volume(level=50, change='up')", tools)
    assert found.args == {"level": 50, "change": "up"}
    assert call_written_as_text("lock_screen()", tools).args == {}
    # Not a known tool, or not this form: left alone (and nothing is ever run as code).
    assert call_written_as_text('os.system("rm -rf /")', tools) is None
    assert call_written_as_text('delete_everything(path="/")', tools) is None
    assert call_written_as_text("The volume(level) is fine.", tools) is None
