"""Every action, run through the whole pipeline (AI choice, gate, action, reply).

Each case runs twice: once in Auto mode (Claude answers) and once in Free only
mode (Gemini answers), because every feature must also work without the paid
service.
"""

from pathlib import Path

import httpx
import pytest

from assistant.actions import REGISTRY, web

from .fakes import call
from .helpers import FakeLaptop, make_core

MODES = ["auto", "free"]


@pytest.fixture
def laptop(monkeypatch, tmp_path):
    return FakeLaptop(monkeypatch, tmp_path)


def run(core, text: str):
    """Send a command. If the assistant asks "yes or no", answer yes."""
    reply = core.brain.handle(text)
    if reply.pending:
        reply = core.brain.handle("yes")
    return reply


def do(data_dir, mode, decision, text="do it"):
    core, providers = make_core(data_dir, mode=mode, decide=decision)
    reply = run(core, text)
    expected = "claude" if mode == "auto" else "gemini"
    assert reply.provider == expected
    if mode == "free":
        assert providers["claude"].log == []        # the paid service is never called
    return core, reply


# --- apps and system ---------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_open_app(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("open_app", app="chrome"), "Chrome khol do")
    assert laptop.did("open_app") == [("open_app", "Google Chrome")]
    assert reply.outcomes[0].status == "done"


@pytest.mark.parametrize("mode", MODES)
def test_open_app_that_is_not_installed(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("open_app", app="Photoshop"))
    assert reply.outcomes[0].status == "failed" and laptop.did("open_app") == []


@pytest.mark.parametrize("mode", MODES)
def test_close_app(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("close_app", app="notes"))
    assert laptop.did("quit_app") == [("quit_app", "Notes")]


@pytest.mark.parametrize("mode", MODES)
def test_set_volume(data_dir, laptop, mode):
    do(data_dir, mode, call("set_volume", level=70))
    assert laptop.volume == 70
    do(data_dir, mode, call("set_volume", change="down"))
    assert laptop.volume == 60
    do(data_dir, mode, call("set_volume", change="mute"))
    assert laptop.muted is True


@pytest.mark.parametrize("mode", MODES)
def test_set_brightness(data_dir, laptop, mode):
    do(data_dir, mode, call("set_brightness", level=30))
    assert laptop.brightness == 30
    do(data_dir, mode, call("set_brightness", change="up"))
    assert laptop.brightness == 45


@pytest.mark.parametrize("mode", MODES)
def test_lock_screen(data_dir, laptop, mode):
    do(data_dir, mode, call("lock_screen"), "laptop lock kar do")
    assert len(laptop.did("lock_screen")) == 1


@pytest.mark.parametrize("mode", MODES)
def test_take_screenshot(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("take_screenshot"))
    saved = laptop.did("screenshot")[0][1]
    assert saved.exists() and saved.parent == data_dir / "screenshots"


@pytest.mark.parametrize("mode", MODES)
def test_battery_status(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("battery_status"))
    assert reply.outcomes[0].data["percent"] == 80
    assert "80 percent" in reply.outcomes[0].message


# --- web and info --------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_web_search(data_dir, laptop, mode, monkeypatch):
    monkeypatch.setattr(web, "search_web", lambda q: [
        {"title": "Python", "link": "https://python.org", "text": "Python is a language"}])
    _, reply = do(data_dir, mode, call("web_search", query="what is python"))
    assert reply.outcomes[0].data[0]["title"] == "Python"
    assert laptop.did("open_url") == []

    _, reply = do(data_dir, mode, call("web_search", query="python", open_in_browser=True))
    assert "python" in laptop.did("open_url")[0][1]


@pytest.mark.parametrize("mode", MODES)
def test_open_site(data_dir, laptop, mode):
    do(data_dir, mode, call("open_site", site="YouTube"))
    assert laptop.did("open_url") == [("open_url", "https://www.youtube.com")]


def fake_web(monkeypatch, pages: dict):
    """Answer web requests from a table of {part of the address: reply}."""
    def fake_get(url, params=None):
        for part, body in pages.items():
            if part in url:
                if isinstance(body, (dict, list)):
                    return httpx.Response(200, json=body, request=httpx.Request("GET", url))
                return httpx.Response(200, text=body, request=httpx.Request("GET", url))
        raise AssertionError(f"unexpected web request: {url}")
    monkeypatch.setattr(web, "http_get", fake_get)


WEATHER_PAGES = {
    "geocoding-api": {"results": [{"name": "Kanpur", "country": "India",
                                   "latitude": 22.7, "longitude": 75.8}]},
    "api.open-meteo.com": {
        "current": {"temperature_2m": 24.5, "apparent_temperature": 25.0,
                    "relative_humidity_2m": 40, "weather_code": 1, "wind_speed_10m": 8.0},
        "daily": {"temperature_2m_max": [28, 29], "temperature_2m_min": [14, 15],
                  "precipitation_probability_max": [0, 10], "weather_code": [1, 3]},
    },
}


@pytest.mark.parametrize("mode", MODES)
def test_weather(data_dir, laptop, mode, monkeypatch):
    fake_web(monkeypatch, WEATHER_PAGES)
    _, reply = do(data_dir, mode, call("weather", city="Kanpur"), "Aaj ka weather kya hai?")
    data = reply.outcomes[0].data
    assert data["place"] == "Kanpur, India"
    assert data["now"]["temperature_c"] == 24.5 and data["now"]["sky"] == "mostly clear"
    assert data["days"][1]["day"] == "tomorrow"


@pytest.mark.parametrize("mode", MODES)
def test_weather_uses_home_city_or_asks(data_dir, laptop, mode, monkeypatch):
    fake_web(monkeypatch, WEATHER_PAGES)
    core, _ = make_core(data_dir, mode=mode, decide=call("weather"))
    assert run(core, "weather?").outcomes[0].status == "failed"      # no city known yet
    core.settings.set("home_city", "Kanpur")
    assert run(core, "weather?").outcomes[0].status == "done"


NEWS_FEED = """<?xml version="1.0"?><rss><channel>
<item><title>India wins the series - Sports Daily</title></item>
<item><title>Monsoon arrives early - Weather Desk</title></item>
</channel></rss>"""


@pytest.mark.parametrize("mode", MODES)
def test_news_headlines(data_dir, laptop, mode, monkeypatch):
    fake_web(monkeypatch, {"news.google.com": NEWS_FEED})
    _, reply = do(data_dir, mode, call("news_headlines"))
    assert reply.outcomes[0].data[0].startswith("India wins")
    _, reply = do(data_dir, mode, call("news_headlines", topic="cricket"))
    assert len(reply.outcomes[0].data) == 2


@pytest.mark.parametrize("mode", MODES)
def test_youtube_play(data_dir, laptop, mode, monkeypatch):
    fake_web(monkeypatch, {"youtube.com/results": 'x "videoId":"dQw4w9WgXcQ" y'})
    do(data_dir, mode, call("youtube_play", query="lofi beats"))
    assert laptop.did("open_url") == [("open_url", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")]


# --- files -----------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_find_file(data_dir, laptop, mode, tmp_path):
    resume = tmp_path / "Aditya Resume.pdf"
    resume.write_text("cv")
    laptop.files = [resume]
    _, reply = do(data_dir, mode, call("find_file", name="resume"), "Mera resume dhundho")
    assert reply.outcomes[0].data[0]["name"] == "Aditya Resume.pdf"
    assert laptop.did("open_path") == []

    do(data_dir, mode, call("find_file", name="resume", open=True))
    assert laptop.did("open_path") == [("open_path", resume)]

    _, reply = do(data_dir, mode, call("find_file", name="nothing-like-this"))
    assert reply.outcomes[0].data == []


@pytest.mark.parametrize("mode", MODES)
def test_open_folder(data_dir, laptop, mode):
    do(data_dir, mode, call("open_folder", folder="Downloads"))
    assert laptop.did("open_path") == [("open_path", Path.home() / "Downloads")]


@pytest.mark.parametrize("mode", MODES)
def test_open_folder_outside_home_is_refused(data_dir, laptop, mode):
    _, reply = do(data_dir, mode, call("open_folder", folder="/etc"))
    assert reply.outcomes[0].status == "failed" and laptop.did("open_path") == []


@pytest.mark.parametrize("mode", MODES)
def test_create_note(data_dir, laptop, mode):
    do(data_dir, mode, call("create_note", title="Shopping", text="milk\nbread"))
    notes = list((data_dir / "notes").glob("*.md"))
    assert len(notes) == 1
    assert notes[0].read_text() == "# Shopping\n\nmilk\nbread\n"


def test_every_action_has_a_description_and_schema():
    for act in REGISTRY.values():
        tool = act.tool()
        assert len(act.description) > 15, act.name
        assert tool["parameters"]["additionalProperties"] is False
        assert set(act.required) <= set(act.params), act.name
        assert act.describe({name: "x" for name in act.params})


def test_offline_mode_skips_the_rephrasing_step_for_plain_actions(data_dir, laptop, monkeypatch):
    # The offline model is slow, so a plain action is confirmed with a ready sentence.
    core, providers = make_core(data_dir, mode="offline", decide=call("open_app", app="chrome"))
    reply = core.brain.handle("open chrome")
    assert reply.text == "Opened Google Chrome." and reply.provider == "ollama"
    assert providers["ollama"].count("pick_action") == 1
    assert providers["ollama"].count("answer") == 0

    # An action that returns a list of things still gets a proper spoken answer.
    core, providers = make_core(data_dir, mode="offline", decide=call("news_headlines"),
                                reply="Here are the headlines.")
    fake_web(monkeypatch, {"news.google.com": NEWS_FEED})
    reply = core.brain.handle("news?")
    assert providers["ollama"].count("answer") == 1 and reply.text == "Here are the headlines."


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("said, decision, english, hindi", [
    ("open chrome", ("open_app", {"app": "chrome"}), "Opened Google Chrome.", "Google Chrome खोल दिया है।"),
    ("volume 40", ("set_volume", {"level": 40}), "Volume set to 40 percent.", "आवाज़ 40 प्रतिशत कर दी है।"),
    ("battery", ("battery_status", {}), "Battery is at 80 percent, charging.",
     "बैटरी 80 प्रतिशत है, चार्ज हो रही है।"),
    ("timer", ("set_timer", {"minutes": 5}), "Timer started for 5 minutes.",
     "5 मिनट का टाइमर शुरू कर दिया है।"),
    ("gmail", ("open_site", {"site": "Gmail"}), "Opened Gmail.", "Gmail खोल दिया है।"),
])
def test_a_plain_action_is_answered_at_once_in_the_users_language(
        data_dir, laptop, mode, said, decision, english, hindi):
    """No second AI call: the action's own sentence is spoken, in English or in Hindi."""
    name, args = decision
    for words, expected in ((said, english), (said + " कर दो", hindi)):
        core, providers = make_core(data_dir, mode=mode, decide=call(name, **args))
        reply = core.brain.handle(words)
        assert reply.text == expected
        assert all(p.count("answer") == 0 for p in providers.values())
        assert reply.lang == ("hi" if expected == hindi else "en")


def test_a_failed_action_is_still_explained_by_the_ai(data_dir, laptop):
    core, providers = make_core(data_dir, decide=call("open_app", app="photoshop"),
                                reply="Photoshop is not installed.")
    reply = core.brain.handle("open photoshop")
    assert providers["claude"].count("answer") == 1 and reply.text == "Photoshop is not installed."
