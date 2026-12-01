"""Commands with several steps: the plan is said first, steps run in order, risky ones ask."""

import pytest

from assistant.actions import REGISTRY, hindi
from assistant.providers.base import Decision, ToolCall

from .helpers import FakeLaptop, make_core

MODES = ["auto", "free"]


@pytest.fixture
def world(monkeypatch, tmp_path):
    return FakeLaptop(monkeypatch, tmp_path)


def steps(*calls):
    return Decision(calls=[ToolCall(name, args) for name, args in calls])


THREE = steps(("open_app", {"app": "chrome"}),
              ("web_search", {"query": "weather", "open_in_browser": True}),
              ("take_screenshot", {}))


@pytest.mark.parametrize("mode", MODES)
def test_three_actions_in_one_sentence(data_dir, world, mode):
    core, providers = make_core(data_dir, mode=mode, decide=THREE)
    spoken = []
    reply = core.brain.handle("open Chrome, search for the weather, and take a screenshot",
                              on_text=spoken.append)
    # All three ran, in the order they were said.
    assert [c[0] for c in world.calls] == ["open_app", "open_url", "screenshot"]
    assert [o.status for o in reply.outcomes] == ["done", "done", "done"]
    # The plan was said in one line before anything ran ...
    plan = ("Okay. I will open the app chrome, then search the web for weather, "
            "then take a screenshot.")
    assert spoken[0].strip() == plan
    # ... and the results after it, with no second AI call for the wording.
    assert reply.text == (plan + " Opened Google Chrome. Opened a web search for weather. "
                          "Saved a screenshot in the screenshots folder.")
    assert all(p.count("answer") == 0 for p in providers.values())
    assert [row["action"] for row in reversed(core.log.recent(3))] == [
        "open_app", "web_search", "take_screenshot"]


def test_the_plan_is_said_in_hindi_for_a_hindi_command(data_dir, world):
    core, _ = make_core(data_dir, decide=steps(("open_app", {"app": "chrome"}),
                                               ("take_screenshot", {})))
    reply = core.brain.handle("Chrome kholo aur ek screenshot le lo")
    assert reply.text.startswith("ठीक है, मैं यह करूँगी: chrome खोलना, फिर स्क्रीनशॉट लेना।")
    assert "Google Chrome खोल दिया है।" in reply.text and reply.lang == "hi"


def test_one_action_has_no_plan_line(data_dir, world):
    core, _ = make_core(data_dir, decide=steps(("open_app", {"app": "chrome"})))
    assert core.brain.handle("open chrome").text == "Opened Google Chrome."


def test_at_most_three_actions_run(data_dir, world):
    five = steps(*[("set_timer", {"minutes": n}) for n in range(1, 6)])
    core, _ = make_core(data_dir, decide=five)
    reply = core.brain.handle("set five timers")
    assert len(reply.outcomes) == 3 and len(core.scheduler.pending()) == 3


@pytest.mark.parametrize("mode", MODES)
def test_a_risky_step_in_the_middle_still_asks(data_dir, world, mode):
    plan = steps(("set_volume", {"level": 20}), ("close_app", {"app": "notes"}),
                 ("take_screenshot", {}))
    core, _ = make_core(data_dir, mode=mode, decide=plan)
    reply = core.brain.handle("volume 20, close notes and take a screenshot")
    # The first step ran. The second waits for a yes. The third waits behind it.
    assert world.volume == 20 and world.did("quit_app") == [] and world.did("screenshot") == []
    assert reply.pending["what"] == "close the app Notes"
    assert reply.text.endswith("Should I close the app Notes? Say yes or no.")
    assert [o.status for o in reply.outcomes] == ["done", "asked"]

    reply = core.brain.handle("yes")
    assert world.did("quit_app") == [("quit_app", "Notes")] and world.did("screenshot")
    assert [o.action for o in reply.outcomes] == ["set_volume", "close_app", "take_screenshot"]
    assert all(o.status == "done" for o in reply.outcomes)


def test_no_to_a_risky_step_stops_the_rest(data_dir, world):
    plan = steps(("close_app", {"app": "notes"}), ("lock_screen", {}))
    core, _ = make_core(data_dir, decide=plan)
    core.brain.handle("close notes and lock the laptop")
    reply = core.brain.handle("no")
    assert reply.text == "Okay, I will not do that."
    assert world.did("quit_app") == [] and world.did("lock_screen") == []
    newest = core.log.recent(1)[0]
    assert newest["action"] == "close_app" and newest["status"] == "denied"


def test_a_blocked_step_does_not_stop_the_others(data_dir, world):
    plan = steps(("open_app", {"app": "chrome"}), ("open_site", {"site": "paytm.com"}),
                 ("take_screenshot", {}))
    core, providers = make_core(data_dir, decide=plan, reply="Chrome is open, Paytm is not allowed.")
    reply = core.brain.handle("open chrome, open paytm and take a screenshot")
    assert [o.status for o in reply.outcomes] == ["done", "blocked", "done"]
    assert providers["claude"].count("answer") == 1        # a refusal is explained by the AI


def test_every_action_has_a_hindi_description():
    assert set(hindi.DESCRIBE) == set(REGISTRY)
    from .test_all_actions import CASES

    for name, args in CASES.items():
        said = hindi.describe(name, args)
        assert said and any("ऀ" <= ch <= "ॿ" for ch in said), name


def test_confirmation_question_is_in_hindi_for_a_hindi_command(data_dir, world):
    core, _ = make_core(data_dir, decide=steps(("close_app", {"app": "notes"})))
    reply = core.brain.handle("Notes band kar do")
    assert reply.text == "क्या मैं यह करूँ: Notes बंद करना? हाँ या ना बोलिए।"
    core.brain.handle("haan")
    assert world.did("quit_app") == [("quit_app", "Notes")]
