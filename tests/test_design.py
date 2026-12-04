"""The look (the study): answer cards, "clear", and the rules the page must keep."""

import re
import time
from pathlib import Path

import pytest

from assistant import cards, language
from assistant.providers.base import Decision
from assistant.settings import SettingsError
from assistant.types import Outcome, Source

from .helpers import make_core

WEB = Path(__file__).resolve().parent.parent / "assistant" / "web"


# --- answer cards ---------------------------------------------------------------------------

def test_the_weather_becomes_a_card():
    data = {"place": "Kanpur, India",
            "now": {"temperature_c": 27.4, "feels_like_c": 28.1, "humidity_percent": 40,
                    "wind_kmh": 9.2, "sky": "mostly clear"},
            "days": [{"day": "today", "max_c": 30.2, "min_c": 18.0, "rain_chance_percent": 5,
                      "sky": "mostly clear"},
                     {"day": "tomorrow", "max_c": 31.0, "min_c": 19.0, "rain_chance_percent": 10,
                      "sky": "partly cloudy"}]}
    card = Outcome("weather", "done", "Weather for Kanpur, India.", data).public()["card"]
    assert card["kind"] == "weather" and card["place"] == "Kanpur, India"
    assert card["temp"] == 27 and card["sky"] == "mostly clear" and card["days"][1]["max"] == 31


def test_a_timer_card_knows_when_it_ends():
    card = cards.build("set_timer", "done", "Timer started for 5 minutes.", {"seconds": 300})
    assert card["kind"] == "timer" and card["seconds"] == 300
    assert 295 < card["ends"] - time.time() < 300.2


def test_battery_reminder_and_list_cards():
    assert cards.build("battery_status", "done", "", {"percent": 76, "charging": False,
                                                "minutes_left": 180}) == {
        "kind": "battery", "percent": 76, "charging": False, "minutes_left": 180}
    card = cards.build("set_reminder", "done", "", {"when": "today at 6 pm", "text": "call Mum"})
    assert card["kind"] == "list" and card["items"] == [{"text": "call Mum", "note": "today at 6 pm"}]
    card = cards.build("todo", "done", "9 open items.", [f"item {n}" for n in range(9)])
    assert len(card["items"]) == 6 and card["more"] == 3
    card = cards.build("list_scheduled", "done", "", [{"kind": "timer", "when": "in 5 minutes",
                                                       "text": ""}])
    assert card["items"][0]["text"] == "Timer"


def test_web_results_show_title_and_source_and_only_ordinary_links():
    results = [{"title": "Burj Khalifa", "link": "https://www.example.com/burj", "text": "828 m"},
               {"title": "Bad", "link": "javascript:alert(1)", "text": "x"},
               {"title": "Also bad", "link": "file:///etc/passwd", "text": "x"}]
    card = cards.build("web_search", "done", "Web results for burj khalifa.", results)
    assert card["kind"] == "web" and len(card["results"]) == 1
    assert card["results"][0] == {"title": "Burj Khalifa", "link": "https://www.example.com/burj",
                                  "source": "example.com", "text": "828 m"}
    assert cards.build("web_search", "done", "", [results[1]]) is None


def test_no_card_for_things_that_failed_or_have_nothing_to_show():
    assert cards.build("weather", "failed", "", {"now": {"temperature_c": 20}}) is None
    assert cards.build("open_app", "done", "Opened Chrome.", None) is None
    assert cards.build("weather", "done", "", {"now": "odd"}) is None
    assert cards.build("battery_status", "done", "", "odd") is None
    assert "card" not in Outcome("open_app", "done", "Opened Chrome.").public()


def test_long_texts_on_cards_are_cut():
    card = cards.build("todo", "done", "", ["x" * 500])
    assert len(card["items"][0]["text"]) <= 140


# --- "clear" ----------------------------------------------------------------------------------

@pytest.mark.parametrize("words, clear", [
    ("clear", True), ("Clear.", True), ("clear the screen", True), ("please clear the cards", True),
    ("saaf karo", True), ("साफ़ करो", True), ("Assistant, clear", True),
    ("clear my to-do list", False), ("clear the timer", False), ("what is clear sky", False),
])
def test_clear_words(words, clear):
    assert language.is_clear_command(words, "Assistant") is clear


def test_saying_clear_takes_the_cards_away_without_asking_the_ai(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="should not be asked"))
    reply = core.brain.handle("clear", Source(device="laptop", local=True))
    assert reply.ui == {"clear_cards": True} and reply.text == "Cleared."
    assert providers["claude"].count("pick_action") == 0
    assert core.brain.begin_ahead("clear", Source(device="laptop", local=True)) is None
    reply = core.brain.handle("साफ़ करो", Source(device="laptop", local=True))
    assert reply.ui == {"clear_cards": True} and reply.text == "साफ़ कर दिया।"


# --- the look ---------------------------------------------------------------------------------

def test_a_light_room_less_movement_and_no_colour_themes(data_dir):
    core, _ = make_core(data_dir)
    assert core.settings.get("light_theme") is False and core.settings.get("reduce_motion") is False
    core.settings.set("light_theme", True)
    core.settings.set("reduce_motion", True)
    core.settings.set("ui_sounds", False)
    with pytest.raises(SettingsError):                 # the Cyan, Amber and Violet themes are gone
        core.settings.set("accent", "cyan")


def test_every_card_is_for_an_action_that_exists():
    """A card for a wrong action name never shows (the battery card was missing for that reason)."""
    from assistant.actions.registry import REGISTRY

    source = (WEB.parent / "cards.py").read_text()
    named = set(re.findall(r'action == "([a-z_]+)"', source)) | set(
        name for group in re.findall(r"action in \(([^)]*)\)", source)
        for name in re.findall(r'"([a-z_]+)"', group))
    assert named and named <= set(REGISTRY), named - set(REGISTRY)


# --- the page ----------------------------------------------------------------------------------

def test_the_page_is_the_study():
    page = (WEB / "index.html").read_text()
    for piece in ('id="room"', 'id="scene-wide"', 'id="scene-narrow"', 'id="pinboard"', 'id="strip"',
                  'id="answer-cards"', 'id="bubble"', 'id="lamp-button"', 'id="radio-button"',
                  'id="set-reduce_motion"', 'id="set-light_theme"', 'href="scene.css"'):
        assert piece in page, piece
    for screen in ("home", "activity", "camera", "security", "settings"):
        assert f'id="screen-{screen}"' in page                   # all five screens are still there
    for gone in ('id="sphere"', "<canvas", "data-accent", "design.css"):
        assert gone not in page, gone


def test_the_room_has_every_thing_the_design_asks_for():
    scene = (WEB / "scene.js").read_text()
    assert 'viewBox="0 0 1280 800"' in scene
    for thing in ("sc-window", "sc-pinboard", "sc-clock", "sc-shelf", "sc-camera", "sc-padlock",
                  "sc-plant", "sc-lamp", "sc-papers", "sc-radio", "sc-mug", "sc-steam", "sc-desk",
                  "sc-drawer", "sc-person"):
        assert thing in scene, thing
    person = (WEB / "character.js").read_text()
    assert "ch-chair" in person and "ch-laptop" in person and "ch-headset" in person


def test_the_sphere_the_glass_look_and_the_themes_are_gone():
    for name in ("sphere.js", "orb.js", "design.css"):
        assert not (WEB / name).exists(), name
    styles = (WEB / "app.css").read_text() + (WEB / "scene.css").read_text()
    for gone in ("backdrop-filter", "data-accent", "--accent", "text-shadow", "box-shadow: var(--glow)"):
        assert gone not in styles, gone
    for rule in ('html[data-theme="light"]', "html.calm", "prefers-reduced-motion"):
        assert rule in styles, rule
    scripts = "".join((WEB / name).read_text() for name in ("app.js", "scene.js", "character.js"))
    assert "webgl" not in scripts.lower() and "getContext(" not in scripts.replace('getContext("2d")', "")


def test_the_fonts_come_with_the_app_and_not_from_the_internet():
    """The app also runs with no internet, and tells no font service that it was opened."""
    styles = (WEB / "app.css").read_text()
    assert '"Space Grotesk"' in styles and '"Inter"' in styles
    for name in ("inter-latin-wght-normal.woff2", "space-grotesk-latin-wght-normal.woff2"):
        assert (WEB / "fonts" / name).stat().st_size > 10_000 and f"fonts/{name}" in styles
    assert (WEB / "fonts" / "OFL-Inter.txt").exists() and (WEB / "fonts" / "OFL-SpaceGrotesk.txt").exists()
    everything = "".join(path.read_text() for path in WEB.iterdir() if path.suffix in (".html", ".css", ".js"))
    assert "googleapis" not in everything and "gstatic" not in everything


def test_card_texts_are_never_put_in_as_html():
    """Everything on a card goes through esc(), and links must be ordinary web links."""
    app = (WEB / "app.js").read_text()
    parts = app[app.index("function cardParts(card)"):app.index("function addCard(card)")]
    for inserted in re.findall(r"\$\{([^}]*)\}", parts):
        safe = (inserted.startswith(("esc(", "weatherIcon(", "Math.", "ICON."))
                or " ? " in inserted or ".map(" in inserted or inserted.startswith("(card."))
        assert safe, inserted
    assert "/^https?:\\/\\//i.test(result.link)" in parts and 'rel="noopener noreferrer"' in parts


def test_no_film_or_brand_names_in_the_design():
    text = " ".join((WEB / name).read_text().lower() for name in
                    ("index.html", "app.css", "scene.css", "scene.js", "character.js", "app.js"))
    for name in ("jarvis", "iron man", "stark", "hal 9000", "tron", "cortana", "siri", "alexa"):
        assert not re.search(rf"\b{name}\b", text), name
