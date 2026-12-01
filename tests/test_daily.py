"""Reminders, alarms, timers, the to-do list, memory and spoken mode switches."""

import time
from datetime import datetime, timedelta

import pytest

from assistant.actions import daily
from assistant.providers.base import Decision, ToolCall

from .fakes import FakeProvider, call
from .helpers import FakeLaptop, make_core

MODES = ["auto", "free"]


@pytest.fixture(autouse=True)
def laptop(monkeypatch, tmp_path):
    return FakeLaptop(monkeypatch, tmp_path)


def run(core, text="do it"):
    reply = core.brain.handle(text)
    if reply.pending:
        reply = core.brain.handle("yes")
    return reply


def in_future(**delta) -> str:
    return (datetime.now() + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M")


# --- reminders, alarms, timers ----------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_set_reminder_at_a_time(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode,
                        decide=call("set_reminder", text="call mom", time=in_future(hours=2)))
    reply = run(core, "Remind me at 6 to call mom")
    assert reply.outcomes[0].status == "done"
    item = core.scheduler.pending()[0]
    assert item["kind"] == "reminder" and item["text"] == "call mom"
    assert 7000 < item["due"] - time.time() < 7300
    assert item["when"].startswith(("today at", "tomorrow at"))


@pytest.mark.parametrize("mode", MODES)
def test_set_reminder_in_minutes(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode,
                        decide=call("set_reminder", text="check the oven", in_minutes=20))
    run(core)
    assert 1190 < core.scheduler.pending()[0]["due"] - time.time() < 1210


def test_reminder_in_the_past_is_refused(data_dir):
    past = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    core, _ = make_core(data_dir, decide=call("set_reminder", text="x", time=past))
    reply = run(core)
    assert reply.outcomes[0].status == "failed" and core.scheduler.pending() == []


def test_free_models_read_a_reminder_back_first(data_dir):
    core, _ = make_core(data_dir, mode="free",
                        decide=call("set_reminder", text="call mom", in_minutes=5))
    reply = core.brain.handle("remind me to call mom in five minutes")
    assert reply.pending is not None and core.scheduler.pending() == []
    core.brain.handle("haan")
    assert len(core.scheduler.pending()) == 1


@pytest.mark.parametrize("mode", MODES)
def test_set_alarm(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode, decide=call("set_alarm", time="07:00", label="gym"))
    run(core)
    item = core.scheduler.pending()[0]
    due = datetime.fromtimestamp(item["due"])
    assert item["kind"] == "alarm" and (due.hour, due.minute) == (7, 0)
    assert 0 < item["due"] - time.time() <= 24 * 3600          # the next 7 o'clock


@pytest.mark.parametrize("mode", MODES)
def test_set_timer(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode, decide=call("set_timer", minutes=10, label="tea"))
    reply = run(core)
    assert "10 minutes" in reply.outcomes[0].message
    assert 595 < core.scheduler.pending()[0]["due"] - time.time() < 605

    core, _ = make_core(data_dir, mode=mode, decide=call("set_timer", minutes=1, seconds=30))
    assert "1 minute and 30 seconds" in run(core).outcomes[0].message

    core, _ = make_core(data_dir, mode=mode, decide=call("set_timer"))
    assert run(core).outcomes[0].status == "failed"


def test_alarm_for_an_earlier_time_today_means_tomorrow(data_dir):
    earlier = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    core, _ = make_core(data_dir, decide=call("set_alarm", time=earlier))
    assert run(core).outcomes[0].status == "done"
    assert 21 * 3600 < core.scheduler.pending()[0]["due"] - time.time() < 23 * 3600


def test_time_reading():
    assert daily.parse_time(in_future(days=2)) > time.time()
    with pytest.raises(daily.ActionError):
        daily.parse_time("next tuesday-ish")
    with pytest.raises(daily.ActionError):
        daily.parse_time(in_future(days=800))


def test_due_items_are_announced_once(data_dir, laptop):
    core, _ = make_core(data_dir)
    events = []
    core.events.subscribe(events.append)
    core.scheduler.add("reminder", time.time() - 1, "call mom")
    core.scheduler.add("timer", time.time() - 1, "tea")
    core.scheduler.add("alarm", time.time() + 3600, "gym")

    fired = core.scheduler.tick()
    assert sorted(item["kind"] for item in fired) == ["reminder", "timer"]
    spoken = [e["text"] for e in events if e["type"] == "reminder"]
    assert "Reminder: call mom." in spoken and "Your tea timer is done." in spoken
    assert len(laptop.did("notify")) == 2
    assert core.scheduler.tick() == []                          # nothing is announced twice
    assert [item["kind"] for item in core.scheduler.pending()] == ["alarm"]


def test_reminders_survive_a_restart_and_say_when_they_were_due(data_dir):
    core, _ = make_core(data_dir)
    core.scheduler.add("reminder", time.time() - 3600, "take medicine")
    core.close()

    core, _ = make_core(data_dir)                              # the laptop was off
    events = []
    core.events.subscribe(events.append)
    core.scheduler.tick()
    text = next(e["text"] for e in events if e["type"] == "reminder")
    assert "While I was off" in text and "take medicine" in text


@pytest.mark.parametrize("mode", MODES)
def test_list_and_cancel(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode, decide=call("list_scheduled"))
    assert run(core).outcomes[0].data == []
    core.scheduler.add("reminder", time.time() + 600, "call mom")
    core.scheduler.add("timer", time.time() + 60, "tea")
    listed = run(core).outcomes[0].data
    assert [item["kind"] for item in listed] == ["timer", "reminder"]

    core, _ = make_core(data_dir, mode=mode, decide=call("cancel_scheduled", about="call mom"))
    reply = core.brain.handle("cancel my reminder to call mom")
    assert reply.pending is not None and "reminder call mom" in reply.text
    assert len(core.scheduler.pending()) == 2                   # nothing cancelled before "yes"
    core.brain.handle("yes")
    assert [item["kind"] for item in core.scheduler.pending()] == ["timer"]


def test_cancel_needs_one_clear_match(data_dir):
    core, _ = make_core(data_dir, decide=call("cancel_scheduled", about="reminder"))
    core.scheduler.add("reminder", time.time() + 600, "call mom")
    core.scheduler.add("reminder", time.time() + 900, "buy milk")
    reply = core.brain.handle("cancel the reminder")
    assert reply.outcomes[0].status == "failed" and len(core.scheduler.pending()) == 2


def test_the_ai_cannot_set_a_hidden_field(data_dir):
    core, providers = make_core(
        data_dir, decide=Decision(calls=[ToolCall("cancel_scheduled", {"about": "x", "_id": 1})]))
    core.scheduler.add("reminder", time.time() + 600, "call mom")
    reply = core.brain.handle("cancel it")
    assert reply.outcomes[0].status == "blocked" and len(core.scheduler.pending()) == 1
    tool = next(t for t in providers["claude"].log[0][3] if t["name"] == "cancel_scheduled")
    assert "_id" not in tool["parameters"]["properties"]


# --- to-do list ----------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_todo_list(data_dir, mode):
    def todo(**args):
        core, _ = make_core(data_dir, mode=mode, decide=call("todo", **args))
        return run(core)

    todo(op="add", item="buy milk")
    todo(op="add", item="finish the physics assignment")
    assert todo(op="list").outcomes[0].data == ["buy milk", "finish the physics assignment"]
    todo(op="done", item="milk")
    assert todo(op="list").outcomes[0].data == ["finish the physics assignment"]
    todo(op="remove", item="physics")
    assert todo(op="list").outcomes[0].data == []
    assert todo(op="done", item="nothing like this").outcomes[0].status == "failed"


def test_todo_delete_asks_first_but_add_does_not(data_dir):
    core, _ = make_core(data_dir, decide=call("todo", op="add", item="buy milk"))
    assert core.brain.handle("add buy milk").pending is None

    core, _ = make_core(data_dir, decide=call("todo", op="remove", item="milk"))
    reply = core.brain.handle("remove milk from my list")
    assert reply.pending is not None and "delete buy milk" in reply.text
    core.brain.handle("no")
    core, _ = make_core(data_dir, decide=call("todo", op="list"))
    assert run(core).outcomes[0].data == ["buy milk"]            # still there

    core, _ = make_core(data_dir, decide=call("todo", op="clear"))
    assert core.brain.handle("clear my list").pending is not None


# --- memory -----------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_remembered_facts_reach_the_ai(data_dir, mode):
    core, _ = make_core(data_dir, mode=mode,
                        decide=call("remember_fact", fact="my college is IIT Kanpur"))
    run(core, "remember that my college is IIT Kanpur")
    assert [f["text"] for f in core.memory.facts()] == ["my college is IIT Kanpur"]

    core, providers = make_core(data_dir, mode=mode, decide=Decision(text="IIT Kanpur."))
    core.brain.handle("which college do I go to?")
    asked = providers["claude" if mode == "auto" else "gemini"].log[0][2][-1]["content"]
    assert "Things the user asked you to remember" in asked and "IIT Kanpur" in asked


def test_forgetting_a_fact_asks_first(data_dir):
    core, _ = make_core(data_dir, decide=call("forget_fact", about="college"))
    core.memory.add_fact("my college is IIT Kanpur")
    core.memory.add_fact("my sister's birthday is 4 May")
    reply = core.brain.handle("forget my college")
    assert "my college is IIT Kanpur" in reply.text and len(core.memory.facts()) == 2
    core.brain.handle("yes")
    assert [f["text"] for f in core.memory.facts()] == ["my sister's birthday is 4 May"]


def test_the_last_few_turns_are_sent_to_the_ai(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Paris."))
    core.brain.handle("What is the capital of France?")
    core.brain.handle("And how many people live there?")
    messages = providers["claude"].log[-1][2]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[0]["content"] == "What is the capital of France?"
    assert messages[1]["content"] == "Paris."

    core.settings.set("memory_turns", 0)
    core.brain.handle("one more thing")
    assert len(providers["claude"].log[-1][2]) == 1


def test_old_talk_is_not_sent_again(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Hello."))
    core.brain.handle("good morning")
    core.db.execute("UPDATE turns SET ts = ts - 3600")          # an hour passes
    core.brain.handle("what is the time")
    assert len(providers["claude"].log[-1][2]) == 1


def test_history_is_encrypted_and_private_to_the_laptop(data_dir):
    import sqlite3

    core, _ = make_core(data_dir, decide=Decision(text="Noted, your password hint is tiger."))
    core.brain.handle("my password hint is tiger")
    raw = " ".join(str(row) for row in sqlite3.connect(data_dir / "assistant.db").execute(
        "SELECT text FROM turns"))
    assert "tiger" not in raw


# --- switching mode by voice ---------------------------------------------------------------------

def test_the_ai_can_switch_mode(data_dir):
    core, _ = make_core(data_dir, decide=call("set_ai_mode", mode="offline"))
    core.brain.handle("please use only the laptop model from now on")
    assert core.settings.get("ai_mode") == "offline"


@pytest.mark.parametrize("said, mode", [
    ("switch to free mode", "free"), ("Switch to offline mode.", "offline"),
    ("free mode mein switch karo", "free"), ("go to paid only mode", "paid"),
    ("change to automatic mode", "auto"), ("offline mode chalu karo", "offline"),
])
def test_spoken_mode_switch_works_without_any_ai(data_dir, said, mode):
    dead = {name: FakeProvider(name, fail="quota", paid=name == "claude",
                               local=name == "ollama")
            for name in ("claude", "gemini", "groq", "ollama")}
    core, providers = make_core(data_dir, **dead)
    core.settings.set("ai_mode", "auto" if mode != "auto" else "paid")
    reply = core.brain.handle(said)
    assert core.settings.get("ai_mode") == mode
    assert reply.outcomes[0].status == "done" and reply.text
    assert all(p.log == [] for p in providers.values())          # no AI was needed
    assert core.log.recent()[0]["action"] == "set_ai_mode"       # still logged


def test_switching_to_free_stops_claude_at_once(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Hello."))
    assert core.brain.handle("hello").provider == "claude"
    core.brain.handle("switch to free mode")
    assert core.brain.handle("hello again").provider == "gemini"
    assert providers["claude"].count("pick_action") == 1         # only the first hello


@pytest.mark.parametrize("said", ["what is free mode?", "how do I use offline mode",
                                  "explain private mode", "I like the free mode a lot today"])
def test_talking_about_a_mode_does_not_switch_it(data_dir, said):
    core, providers = make_core(data_dir, decide=Decision(text="It is a setting."))
    core.brain.handle(said)
    assert core.settings.get("ai_mode") == "auto" and not core.settings.get("private_mode")
    assert providers["claude"].count("pick_action") == 1


def test_private_mode_by_voice_forces_offline(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Hello."))
    core.brain.handle("turn on private mode")
    assert core.settings.get("private_mode") is True and core.settings.effective_mode == "offline"
    assert core.brain.handle("hello").provider == "ollama"
    assert providers["claude"].log == [] and providers["gemini"].log == []
    core.brain.handle("private mode off")
    assert core.settings.get("private_mode") is False
    assert core.brain.handle("hello").provider == "claude"
