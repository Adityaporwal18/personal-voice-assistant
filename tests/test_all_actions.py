"""The final check: every action in the allowlist, in Auto mode and in Free only mode.

Each action is sent through the whole pipeline (AI choice, safety gate,
confirmation if asked, the action itself, the spoken reply). The table below
must name every action in the registry, so a new action cannot be added
without a test.
"""

import time
from pathlib import Path

import httpx
import pytest

from assistant.actions import REGISTRY, web
from assistant.vision import screen

from .fakes import call
from .helpers import FakeLaptop, make_core
from .test_actions import NEWS_FEED, WEATHER_PAGES
from .test_vision import FakeCamera, picture

# action name -> the input the AI sends for it
CASES = {
    # Apps and system
    "open_app": {"app": "chrome"},
    "close_app": {"app": "notes"},
    "set_volume": {"level": 35},
    "set_brightness": {"change": "up"},
    "lock_screen": {},
    "take_screenshot": {},
    "battery_status": {},
    # Web and info
    "web_search": {"query": "capital of France"},
    "open_site": {"site": "youtube"},
    "weather": {"city": "Kanpur"},
    "news_headlines": {},
    "youtube_play": {"query": "lofi beats"},
    # Files
    "find_file": {"name": "resume"},
    "open_folder": {"folder": "downloads"},
    "create_note": {"title": "Ideas", "text": "voice assistant"},
    "delete_file": {"name": "old-resume"},
    # Daily use
    "set_reminder": {"text": "call mom", "in_minutes": 30},
    "set_alarm": {"time": "07:00"},
    "set_timer": {"minutes": 5},
    "list_scheduled": {},
    "cancel_scheduled": {"about": "tea"},
    "todo": {"op": "add", "item": "buy milk"},
    # Camera and screen
    "camera_describe": {"question": "what is this"},
    "camera_read_text": {},
    "camera_identify": {},
    "screen_explain": {"question": "what does this error say"},
    # Assistant
    "remember_fact": {"fact": "my college is IIT Kanpur"},
    "forget_fact": {"about": "city"},
    "set_ai_mode": {"mode": "offline"},
    "set_private_mode": {"on": True},
    "set_silent_mode": {"on": True},
    "run_routine": {"name": "study mode"},
    "daily_briefing": {},
    "save_current": {},
    "active_window": {},
    "read_clipboard": {"task": "summarise"},
}

SECTION_4 = [  # the 23 actions of section 4 of the plan (WhatsApp is left out of version 1)
    "open_app", "close_app", "set_volume", "set_brightness", "lock_screen", "take_screenshot",
    "battery_status", "web_search", "open_site", "weather", "news_headlines", "youtube_play",
    "find_file", "open_folder", "create_note", "set_reminder", "set_alarm", "set_timer",
    "todo", "camera_describe", "camera_read_text", "camera_identify", "screen_explain",
]


def test_the_table_covers_every_action():
    assert set(CASES) == set(REGISTRY)
    assert len(SECTION_4) == 23 and set(SECTION_4) <= set(REGISTRY)
    assert "whatsapp" not in " ".join(REGISTRY)          # left out of version 1


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A fake laptop, fake web pages and a fake camera for the actions to use."""
    laptop = FakeLaptop(monkeypatch, tmp_path)
    laptop.clipboard = "Remember to buy milk before Friday."
    resume = Path.home() / "Documents" / "old-resume.pdf"
    laptop.files = [resume]
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda self: self == resume or real_is_file(self))
    monkeypatch.setattr(Path, "stat", _fake_stat(resume, Path.stat))

    pages = {**WEATHER_PAGES, "news.google.com": NEWS_FEED,
             "youtube.com/results": '"videoId":"dQw4w9WgXcQ"'}

    def fake_get(url, params=None):
        for part, body in pages.items():
            if part in url:
                kind = {"json": body} if isinstance(body, dict) else {"text": body}
                return httpx.Response(200, request=httpx.Request("GET", url), **kind)
        raise AssertionError(f"unexpected web request: {url}")

    monkeypatch.setattr(web, "http_get", fake_get)
    monkeypatch.setattr(web, "search_web", lambda q: [
        {"title": "Paris", "link": "https://example.com", "text": "Paris is the capital."}])
    monkeypatch.setattr(screen, "capture_screen", picture)
    return laptop


def _fake_stat(special: Path, real_stat):
    def stat(self, *args, **kwargs):
        if self == special:
            return real_stat(Path.home(), *args, **kwargs)
        return real_stat(self, *args, **kwargs)
    return stat


@pytest.mark.parametrize("mode", ["auto", "free"])
@pytest.mark.parametrize("name", sorted(CASES))
def test_action(data_dir, world, name, mode):
    core, providers = make_core(data_dir, mode=mode, decide=call(name, **CASES[name]),
                                reply="Done.")
    core.camera = FakeCamera()
    core.scheduler.add("timer", time.time() + 300, "tea")       # something to cancel
    core.memory.add_fact("my city is Kanpur")                    # something to forget
    core.routines.save("study mode", [{"action": "set_volume", "args": {"level": 20}}])

    # The words do not matter here: the fake AI picks the action from the table.
    reply = core.brain.handle(f"please do {name}")
    asked = reply.pending is not None
    if asked:
        reply = core.brain.handle("yes")

    outcome = reply.outcomes[0]
    assert outcome.action == name and outcome.status == "done", outcome.message
    assert reply.text                                            # something is spoken back

    # The right service answered, and Free only mode never touched the paid one.
    picked_by = providers["claude" if mode == "auto" else "gemini"]
    assert picked_by.count("pick_action") == 1
    if mode == "free":
        assert providers["claude"].log == []

    # Actions that must always ask did ask, in both modes.
    act = REGISTRY[name]
    if act.confirm is True:
        assert asked, f"{name} ran without asking"
    # Free models read more actions back before running them.
    if act.confirm_free:
        assert asked == (mode == "free")

    # Every action left a line in the action log.
    log = [row for row in core.log.recent() if row["action"] == name]
    assert log and log[0]["status"] == "done"
