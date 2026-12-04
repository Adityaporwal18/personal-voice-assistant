"""The Study: the drawn room, the person's poses, and what the laptop tells the page for them."""

import re
from pathlib import Path

import numpy as np

from assistant.audio.io import Player

from .fakes import FakeProvider, call
from .helpers import make_core
from .test_long_reply import PretendCard

WEB = Path(__file__).resolve().parent.parent / "assistant" / "web"


def styles() -> str:
    return (WEB / "scene.css").read_text()


# --- 2. the person shows the state ------------------------------------------------------------

def tone(seconds: float, loud: float, rate: int = 24000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (np.sin(2 * np.pi * 220 * t) * loud).astype(np.float32)


def test_the_laptop_says_how_loud_its_voice_is_while_it_speaks():
    """The mouth of the person follows these numbers."""
    levels = []
    player = Player(open_stream=PretendCard)
    player.on_level = levels.append
    assert player.play(tone(0.5, 0.2), 24000) is True
    assert 6 <= len(levels) <= 9                      # about every 80 ms, and once at the end
    assert all(0.0 <= level <= 1.0 for level in levels)
    assert max(levels) > 0.5 and levels[-1] == 0.0    # the mouth closes when the voice ends

    quiet = []
    player.on_level = quiet.append
    player.play(tone(0.3, 0.01), 24000)
    assert max(quiet) < 0.1 < max(levels)             # a quiet voice opens the mouth less


def test_a_beep_does_not_move_the_mouth_and_a_broken_listener_does_not_stop_the_voice():
    levels = []
    player = Player(open_stream=PretendCard)
    player.on_level = levels.append
    player.play(tone(0.2, 0.3), 24000, voice=False)
    assert levels == []

    def broken(level):
        raise RuntimeError("the page is gone")

    player.on_level = broken
    assert player.play(tone(0.2, 0.3), 24000) is True  # the sound still played to the end
    assert player.on_level is None


def test_the_voice_level_goes_to_the_page_as_a_level_event(data_dir):
    from assistant.runtime import Runtime

    core, _ = make_core(data_dir)
    seen = []
    core.events.subscribe(seen.append)
    Runtime._voice_level(type("R", (), {"core": core})(), 0.4567)
    assert [(e["type"], e["level"]) for e in seen if e["type"] == "level"] == [("level", 0.46)]
    script = (WEB / "app.js").read_text()
    assert 'store.serverState === "listening" || store.serverState === "speaking") scene.setLevel(event.level)' in script


def test_every_state_has_its_own_pose():
    css = styles()
    for state in ("idle", "listening", "thinking", "speaking"):
        assert f'.poses[data-state="{state}"] .ch-head' in css, state
    for pose in (".poses.is-blocked .ch-head", ".poses.is-blocked .sc-cone", ".poses.is-blocked .sc-bulb",
                 ".poses.pose-shh .ch-arm-shh", ".poses.is-silent .sc-mute-tag",
                 '.poses.is-puzzled[data-state="idle"] .ch-what', ".poses.pose-hold .ch-arm-hold",
                 '.poses[data-state="listening"] .ch-mic-glow', '.poses[data-state="listening"] .sc-cone',
                 '.poses[data-state="thinking"] .ch-arm-l', '.poses[data-state="speaking"] .sc-wave',
                 "@keyframes ch-blink", "@keyframes ch-shake", "@keyframes ch-type"):
        assert pose in css, pose
    # The mouth opens with the voice level, and moves by itself when no level arrives.
    talk = re.search(r'\.poses\[data-state="speaking"\] \.ch-mouth > \.ch-mouth-talk \{([^}]*)\}', css).group(1)
    assert "var(--level)" in talk
    assert '.poses.no-level[data-state="speaking"] .ch-mouth > .ch-mouth-talk { animation: ch-talk' in css
    # The head moves from one pose to the next instead of jumping.
    assert re.search(r"\.ch-head \{[^}]*transition: transform", css)


def test_the_person_has_every_part_the_poses_use():
    person = (WEB / "character.js").read_text()
    for part in ("ch-head", "ch-pupils", "ch-lid", "ch-brow-l", "ch-brow-r", "ch-mouth-smile",
                 "ch-mouth-talk", "ch-mouth-flat", "ch-mouth-puzzled", "ch-mic-glow", "ch-what",
                 "ch-arm-l", "ch-arm-r", "ch-arm-shh", "ch-arm-hold"):
        assert part in person, part
    scene = (WEB / "scene.js").read_text()
    for part in ("sc-cone", "sc-bulb", "sc-wave", "sc-mute-tag"):
        assert part in scene, part
    # Refused: red for two seconds.
    assert re.search(r'classList\.remove\("is-blocked"\);[^}]*\}, 2000\)', scene, re.S)


def test_the_states_come_from_the_events_the_sphere_used():
    script = (WEB / "app.js").read_text()
    assert "scene.setState(state)" in script and "scene.block()" in script
    assert "scene.setSilent(silent)" in script and "scene.setPuzzled(" in script
    for event in ('case "state":', 'case "level":', 'case "rejected":', 'case "error":', 'case "health":'):
        assert event in script, event
    assert "orb." not in script and "sphere" not in script.lower()


def test_when_no_ai_service_answers_the_reply_says_it_is_a_problem(data_dir):
    """The page then shows the puzzled look, and the words explain."""
    broken = {name: FakeProvider(name, fail="network") for name in ("claude", "gemini", "groq", "ollama")}
    core, _ = make_core(data_dir, **broken)
    reply = core.brain.handle("what time is it")
    assert reply.text.startswith("I cannot reach any AI service")
    assert reply.public()["ui"] == {"problem": "no_ai"}


# --- 3. customize the character -----------------------------------------------------------------

import json
import subprocess
import xml.etree.ElementTree as ET

import pytest

from assistant import settings as settings_module
from assistant.server.app import PHONE_SETTINGS, create_app
from assistant.settings import SettingsError

from .helpers import FakeLaptop
from .test_server import browser, pair_phone


def js_value(script: str, name: str):
    """A constant of the page's script, read as data."""
    text = re.search(rf"export const {name} = (\{{.*?\n\}});", script, re.S).group(1)
    text = re.sub(r"(\w+):", r'"\1":', text)                    # keys get quotes
    text = re.sub(r",(\s*[}\]])", r"\1", text)                  # no comma before a closing bracket
    return json.loads(text)


def test_the_look_of_the_person_is_a_set_of_checked_settings(data_dir):
    core, _ = make_core(data_dir)
    assert core.settings.character() == {
        "outfit": "sweater", "outfit_colour": "#F4A259", "skin": "#C68642", "hair": "short",
        "hair_colour": "#1B1B1B", "face": "round", "glasses": False, "beard": False, "cap": False}
    for key, value in (("char_outfit", "hoodie"), ("char_hair", "bun"), ("char_face", "square"),
                       ("char_outfit_colour", "#7755cc"), ("char_skin", "#f1c9a5"),
                       ("char_hair_colour", "#9aa3af"), ("char_glasses", True), ("char_cap", True)):
        core.settings.set(key, value)
    look = core.settings.character()
    assert look["outfit"] == "hoodie" and look["hair"] == "bun" and look["face"] == "square"
    assert look["outfit_colour"] == "#7755CC" and look["skin"] == "#F1C9A5"       # any colour, kept in capitals
    assert look["glasses"] is True and look["cap"] is True and look["beard"] is False
    for key, value in (("char_outfit", "armour"), ("char_hair", "mohawk"), ("char_face", "long"),
                       ("char_outfit_colour", "red"), ("char_outfit_colour", "#12345"),
                       ("char_skin", "url(javascript:1)"), ("char_hair_colour", "#00FF00"),
                       ("char_glasses", "yes"), ("char_cap", 1)):
        with pytest.raises(SettingsError):
            core.settings.set(key, value)
    assert core.settings.character() == look                    # a refused value changes nothing


def test_the_page_and_the_laptop_offer_the_same_choices():
    person = (WEB / "character.js").read_text()
    choices, presets = js_value(person, "CHOICES"), js_value(person, "PRESETS")
    assert len(choices["outfit"]) == 4 and len(choices["hair"]) == 5 and len(choices["face"]) == 3
    assert len(presets["outfit_colour"]) == 6 and len(presets["skin"]) == 6 and len(presets["hair_colour"]) == 5
    assert set(choices["outfit"]) == settings_module.CHOICES["char_outfit"]
    assert set(choices["hair"]) == settings_module.CHOICES["char_hair"]
    assert set(choices["face"]) == settings_module.CHOICES["char_face"]
    assert set(presets["hair_colour"]) == settings_module.CHOICES["char_hair_colour"]
    default = js_value(person, "DEFAULT_LOOK")
    assert default == {part: settings_module.DEFAULTS[f"char_{part}"] for part in settings_module.CHARACTER}
    for colour in presets["outfit_colour"] + presets["skin"] + presets["hair_colour"]:
        assert settings_module.COLOUR_PATTERN.match(colour), colour


def test_the_look_reaches_every_device_and_a_phone_may_change_it(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    app = create_app(core)
    laptop = browser(core, app=app)
    phone, _ = pair_phone(core, app)
    assert laptop.get("/api/state").json()["character"]["outfit"] == "sweater"
    assert {f"char_{part}" for part in settings_module.CHARACTER} <= PHONE_SETTINGS
    events = []
    core.events.subscribe(events.append)
    assert phone.put("/api/settings", json={"char_outfit": "tshirt", "char_beard": True}).status_code == 200
    assert laptop.get("/api/state").json()["character"]["outfit"] == "tshirt"
    assert phone.get("/api/state").json()["character"]["beard"] is True
    told = [e for e in events if e["type"] == "settings"][-1]
    assert told["character"]["outfit"] == "tshirt" and told["character"]["beard"] is True
    assert laptop.put("/api/settings", json={"char_skin": "blue"}).status_code == 400


def test_the_settings_screen_has_the_customize_panel():
    page = (WEB / "index.html").read_text()
    card = page[page.index('id="card-character"'):]
    card = card[:card.index("</article>")]
    assert "Customize character" in card and 'id="character-preview"' in card
    for outfit in ("sweater", "tshirt", "shirt", "hoodie"):
        assert f'data-value="{outfit}"' in card
    for hair in ("short", "long", "bun", "curly", "none"):
        assert f'data-value="{hair}"' in card
    for face in ("round", "oval", "square"):
        assert f'data-value="{face}"' in card
    for extra in ("glasses", "beard", "cap"):
        assert f'id="set-char_{extra}"' in card
    # A colour picker for the outfit and the skin; the hair has its five colours only.
    assert re.search(r'data-setting="char_outfit_colour"[^>]*data-picker', card)
    assert re.search(r'data-setting="char_skin"[^>]*data-picker', card)
    assert not re.search(r'data-setting="char_hair_colour"[^>]*data-picker', card)
    script = (WEB / "app.js").read_text()
    assert 'if (event.character) applyCharacter(event.character);' in script      # every open page follows
    assert "scene.setLook(store.character)" in script
    assert 'picker.addEventListener("input", () => choose(picker.value, false))' in script   # live preview


def test_every_combination_of_the_person_is_a_complete_drawing(tmp_path):
    """All 480 looks are drawn. Each must be whole: every part there, nothing left unfilled.

    (How they look is checked in a browser with assistant/web/characters.html.)
    """
    script = tmp_path / "draw.mjs"
    script.write_text(f'''
import {{ CHOICES, PRESETS, characterSvg, portraitSvg }} from {json.dumps(str(WEB / "character.js"))};
const out = [];
let n = 0;
for (const outfit of CHOICES.outfit) for (const hair of CHOICES.hair) for (const face of CHOICES.face)
  for (const glasses of [false, true]) for (const beard of [false, true]) for (const cap of [false, true]) {{
    const look = {{ outfit, hair, face, glasses, beard, cap,
      outfit_colour: PRESETS.outfit_colour[n % 6], skin: PRESETS.skin[n % 6], hair_colour: PRESETS.hair_colour[n % 5] }};
    out.push([look, portraitSvg(look, {{ uid: "t" + n }})]);
    n += 1;
  }}
out.push([{{ odd: true }}, portraitSvg({{ outfit: "armour", skin: "<script>", hair: 7 }})]);
console.log(JSON.stringify(out));
''')
    drawn = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True, check=True).stdout)
    assert len(drawn) == 481
    for look, svg in drawn:
        assert "NaN" not in svg and "undefined" not in svg and "<script" not in svg, look
        root = ET.fromstring(svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1))
        classes = " ".join(node.get("class", "") for node in root.iter())
        for part in ("ch-face", "ch-eyes", "ch-brows", "ch-mouth-smile", "ch-headset", "ch-torso",
                     "ch-arm-l", "ch-arm-r", "ch-laptop", "ch-chair"):
            assert part in classes, (look, part)
        if look.get("odd"):
            continue
        assert ("ch-glasses" in classes) == look["glasses"] and ("ch-cap" in classes) == look["cap"]
        assert ("ch-hood" in classes) == (look["outfit"] == "hoodie")
        # The sides of the cap end above the brows on every face shape.
        if look["cap"]:
            cap = next(node for node in root.iter() if node.get("class") == "ch-cap")
            path = next(iter(cap)).get("d")
            lowest = max(float(v) for v in re.findall(r"V(\d+(?:\.\d+)?)", path))
            assert lowest <= 394, (look, path)


def test_the_check_page_draws_every_combination_and_every_pose():
    page = (WEB / "characters.html").read_text()
    assert "for (const outfit of CHOICES.outfit) for (const hair of CHOICES.hair) for (const face of CHOICES.face)" in page
    for extras in ('["glasses"]', '["beard"]', '["cap"]', '["glasses", "beard", "cap"]'):
        assert extras in page
    for pose in ("is-blocked", "pose-shh", "is-puzzled", "pose-hold", "listening", "thinking", "speaking"):
        assert pose in page
    assert "elementsFromPoint" in page and "window.characterCheck" in page


# --- 4. the window follows real time -------------------------------------------------------------

import time

from assistant.room import WEATHER_FRESH


def scene_js(tmp_path, code: str):
    """Run a few lines with the room's script and return what they give back."""
    script = tmp_path / "scene_check.mjs"
    script.write_text(f"import {{ phaseAt, lookAt, weatherKind, TIMES }} from {json.dumps(str(WEB / 'scene.js'))};\n"
                      f"const result = (() => {{ {code} }})();\nconsole.log(JSON.stringify(result));\n")
    return json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True, check=True).stdout)


def test_the_time_of_day_follows_the_clock(tmp_path):
    hours = [0, 4.9, 5, 9.99, 10, 15.9, 16, 18.9, 19, 23.5]
    phases = scene_js(tmp_path, f"return {json.dumps(hours)}.map(phaseAt);")
    assert phases == ["night", "night", "morning", "morning", "day", "day", "sunset", "sunset", "night", "night"]
    assert scene_js(tmp_path, "return TIMES;") == ["morning", "day", "sunset", "night"]


def test_each_time_of_day_shows_what_the_brief_asks(tmp_path):
    seen = scene_js(tmp_path, "return [7.5, 13, 17.5, 23].map((h) => lookAt(h));")
    morning, day, sunset, night = seen
    # Morning: a low sun and birds.
    assert morning["birds"] == 1 and morning["sunShown"] == 1 and morning["sunY"] > 240 and morning["stars"] == 0
    # Day: a high sun and a cloud.
    assert day["cloud"] == 1 and day["birds"] == 0 and day["sunY"] < 160
    # Sunset: an orange lower sky, and the sun down at the hills (their tops are near 300).
    assert sunset["skyLow"] == "#F4A259" and sunset["sunY"] + 34 * sunset["sunScale"] > 296
    # Night: the moon and the stars, no sun, and the strongest lamp glow.
    assert night["stars"] == 1 and night["sunShown"] == 0
    assert night["glow"] > sunset["glow"] > day["glow"] >= morning["glow"]
    assert len({look["wall"] for look in seen}) == 4               # the wall changes too


def test_one_time_of_day_blends_slowly_into_the_next(tmp_path):
    """Minute by minute through a whole day: no colour and no sun ever jumps."""
    steps = scene_js(tmp_path, """
      const out = [];
      for (let minute = 0; minute <= 24 * 60; minute++) {
        const look = lookAt((minute / 60) % 24);
        out.push([look.wall, look.wallLight, look.skyTop, look.skyLow, look.hills, look.sunX, look.sunY, look.sunShown, look.stars, look.glow]);
      }
      return out;""")

    def far(a: str, b: str) -> int:
        return max(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) for i in (1, 3, 5))

    for before, after in zip(steps, steps[1:]):
        for k in range(5):
            assert far(before[k], after[k]) <= 12, (before, after)          # of 255, per minute
        if before[7] and after[7]:
            assert abs(before[5] - after[5]) < 2 and abs(before[6] - after[6]) < 2
        assert abs(before[8] - after[8]) < 0.06 and abs(before[9] - after[9]) < 0.02
    # Half an hour before a change the old colours are still whole; at the change they are half way.
    at = scene_js(tmp_path, "return [9.5, 10, 10.5].map((h) => lookAt(h).skyTop);")
    assert at[0] == "#BFDDF2" and at[2] == "#8CC4EE" and at[1] not in (at[0], at[2])


def test_the_words_of_the_weather_action_become_weather_in_the_window(tmp_path):
    from assistant.actions import web

    skies = sorted(set(web.WMO_SKY.values())) if hasattr(web, "WMO_SKY") else []
    words = ["clear sky", "mostly clear", "partly cloudy", "cloudy", "fog", "light drizzle", "heavy rain",
             "rain showers", "snow", "snow showers", "thunderstorm with hail", "", *skies]
    kinds = scene_js(tmp_path, f"return {json.dumps(words)}.map(weatherKind);")
    assert kinds[:12] == ["clear", "partly", "partly", "cloud", "fog", "rain", "rain", "rain", "snow",
                          "snow", "storm", ""]
    assert all(kind in ("clear", "partly", "cloud", "fog", "rain", "snow", "storm") for kind in kinds[12:])
    css = styles()
    for rule in ('[data-weather="rain"] .sc-rain', '[data-weather="snow"] .sc-snow', '[data-weather="fog"] .sc-fog',
                 '[data-weather="cloud"] .sc-overcast', '[data-weather="partly"] .sc-cloud'):
        assert rule in css, rule


def weather_event(core, place: str, sky: str) -> None:
    core.events.publish("action", action="weather", status="done", message=f"Weather for {place}.",
                        card={"kind": "weather", "place": place, "temp": 21, "sky": sky})


def test_the_window_shows_a_recent_weather_report_for_the_home_city(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    core.settings.set("home_city", "Kanpur")
    assert core.room.weather() is None                                  # nothing is known yet
    weather_event(core, "Kanpur, India", "light rain")
    assert core.room.weather()["sky"] == "light rain"
    weather_event(core, "London, United Kingdom", "fog")                # only asked about: not our window
    assert core.room.weather()["sky"] == "light rain"
    board = browser(core).get("/api/board").json()
    assert board["weather"]["sky"] == "light rain" and board["weather"]["place"] == "Kanpur, India"
    # After three hours the report is old, and the window shows the plain sky again.
    later = time.time() + WEATHER_FRESH + 60
    assert core.room.weather(now=later) is None
    assert browser(core, token="").get("/api/board").status_code == 401  # the board needs the token too


def test_the_room_can_be_kept_at_one_time_of_day(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    app = create_app(core)
    laptop = browser(core, app=app)
    assert laptop.get("/api/state").json()["look"]["scene_time"] == "auto"
    events = []
    core.events.subscribe(events.append)
    for choice in ("morning", "day", "sunset", "night", "auto"):
        assert laptop.put("/api/settings", json={"scene_time": choice}).status_code == 200
        assert laptop.get("/api/state").json()["look"]["scene_time"] == choice
        assert [e for e in events if e["type"] == "settings"][-1]["look"]["scene_time"] == choice
    assert laptop.put("/api/settings", json={"scene_time": "noon"}).status_code == 400
    phone, _ = pair_phone(core, app)
    assert phone.put("/api/settings", json={"scene_time": "night"}).status_code == 200
    page = (WEB / "index.html").read_text()
    look = page[page.index('id="card-look"'):]
    look = look[:look.index("</article>")]
    assert 'data-setting="scene_time"' in look
    for choice in ("auto", "morning", "day", "sunset", "night"):
        assert f'data-value="{choice}"' in look
    assert 'scene.setTimeMode(store.look.scene_time || "auto")' in (WEB / "app.js").read_text()


def test_the_wall_clock_shows_the_laptops_time(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    system = browser(core).get("/api/system").json()
    assert abs(system["time"] - time.time()) < 5
    assert system["zone"] == time.localtime().tm_gmtoff               # a phone shows the laptop's time
    script, css, scene = (WEB / "app.js").read_text(), styles(), (WEB / "scene.js").read_text()
    assert "scene.setClock(store.clockOffset, system.zone)" in script
    for hand in ("sc-hand-hour", "sc-hand-min", "sc-hand-sec"):
        assert hand in scene and hand in css
    assert re.search(r"\.sc-hand-sec \{[^}]*animation: sc-tick 60s linear infinite", css)   # the second hand moves
    assert "--hour-turn" in scene and "--minute-turn" in scene


# --- 5. the objects are the app --------------------------------------------------------------------

def test_the_pinboard_shows_real_notes(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    assert core.room.notes() == {"notes": [], "more": 0}                 # nothing is made up

    now = time.time()
    reminder = core.scheduler.add("reminder", now + 3600, "Call mom")
    core.routines.save("study mode", [{"action": "open_app", "args": {"app": "Notes"}},
                                      {"action": "set_volume", "args": {"level": 20}}])
    core.log.add("open_app", {"app": "chrome"}, "done", "", "gemini", "laptop")
    core.log.add("set_volume", {"level": 30}, "done", "", "gemini", "laptop")
    core.log.add("open_app", {"app": "Paytm"}, "blocked", "Payments, banking and UPI are blocked.", "gemini", "laptop")
    core.log.add("open_app", {"app": "chrome"}, "asked", "open chrome", "gemini", "laptop")   # a question is no note
    board = core.room.notes()
    by_kind = {note["kind"]: note for note in board["notes"]}
    assert set(by_kind) == {"reminder", "routine", "done", "refused"} and board["more"] == 0

    assert by_kind["reminder"]["title"] == "Call mom" and by_kind["reminder"]["label"] == "Reminder"
    assert by_kind["reminder"]["body"].startswith("today at") or by_kind["reminder"]["body"].startswith("tomorrow at")
    assert by_kind["routine"]["title"] == "study mode" and by_kind["routine"]["body"].startswith("2 steps")
    assert len(by_kind["routine"]["lines"]) == 2 and "Notes" in by_kind["routine"]["lines"][0]
    # Everything done today is one note with the number, and the newest three in words.
    assert by_kind["done"]["title"] == "2" and by_kind["done"]["count"] == 2
    assert "volume" in by_kind["done"]["body"] and len(by_kind["done"]["lines"]) == 2
    # A refused request says what was asked and why it was refused.
    assert "Paytm" in by_kind["refused"]["title"]
    assert by_kind["refused"]["body"] == "Payments, banking and UPI are blocked."
    for note in board["notes"]:
        assert note["id"] and note["label"] and note["title"] and note["lines"] and note["screen"] in ("activity", "settings")

    # Newest first.
    assert [note["at"] for note in board["notes"]] == sorted((note["at"] for note in board["notes"]), reverse=True)
    # A reminder that is cancelled (or has rung) leaves the board.
    core.scheduler.cancel(reminder)
    assert "reminder" not in {note["kind"] for note in core.room.notes()["notes"]}
    # A timer has no words of its own: its note says when it rings.
    core.scheduler.add("timer", now + 600, "")
    timer = next(note for note in core.room.notes()["notes"] if note["kind"] == "reminder")
    assert timer["label"] == "Timer" and timer["title"].startswith("Rings at ")


def test_the_pinboard_holds_six_notes_at_most_and_only_today(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    now = time.time()
    for n in range(9):
        core.scheduler.add("reminder", now + 600 * (n + 1), f"Reminder {n}")
        time.sleep(0.002)
    board = core.room.notes()
    assert len(board["notes"]) == 6 and board["more"] == 3
    assert board["notes"][0]["title"] == "Reminder 8"                      # the newest one is first
    # What was done or refused on another day is not on today's board.
    core.log.add("open_app", {"app": "chrome"}, "done", "", "gemini", "laptop")
    core.log.add("open_app", {"app": "Paytm"}, "blocked", "Payments are blocked.", "gemini", "laptop")
    core.db.execute("UPDATE action_log SET ts = ?", (now - 2 * 86400,))
    assert {note["kind"] for note in core.room.notes()["notes"]} == {"reminder"}
    # The page gets the same through the API.
    told = browser(core).get("/api/board").json()
    assert len(told["notes"]) == 6 and told["more"] == 3 and told["weather"] is None


def test_a_refused_request_is_pinned_when_the_safety_gate_refuses_it(data_dir, monkeypatch, tmp_path):
    """The note comes from the real gate, not from the page."""
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("open_app", app="Paytm"))
    reply = core.brain.handle("open paytm and pay 500 rupees")
    assert [outcome.status for outcome in reply.outcomes] == ["blocked"]
    refused = [note for note in core.room.notes()["notes"] if note["kind"] == "refused"]
    assert len(refused) == 1 and "Paytm" in refused[0]["title"]
    assert "blocked" in refused[0]["body"].lower()


def test_every_object_in_the_room_is_a_real_control_with_a_label_and_a_key():
    page = (WEB / "index.html").read_text()
    home = page[page.index('id="screen-home"'):page.index('id="screen-activity"')]
    links = {"papers": ("activity", "A"), "camera": ("camera", "C"), "padlock": ("security", "K"),
             "drawer": ("settings", "D")}
    for thing, (screen, key) in links.items():
        tag = re.search(rf'<a class="obj obj-{thing}"[^>]*>(.*?)</a>', home, re.S)
        assert tag, thing
        assert f'href="#{screen}"' in tag.group(0) and f'data-screen="{screen}"' in tag.group(0)
        assert "obj-label" in tag.group(1) and f"<kbd>{key}</kbd>" in tag.group(1), thing
    for thing, key, ident in (("radio", "R", "radio-button"), ("lamp", "L", "lamp-button")):
        tag = re.search(rf'<button[^>]*id="{ident}"[^>]*>(.*?)</button>', home, re.S)
        assert tag and f"obj-{thing}" in tag.group(0) and 'type="button"' in tag.group(0), thing
        assert "obj-label" in tag.group(1) and f"<kbd>{key}</kbd>" in tag.group(1), thing

    css = styles()
    assert ".obj:hover .obj-label, .obj:focus-visible .obj-label" in css and ".obj:focus-visible {" in css
    assert ".note:focus-visible" in css and ".note:hover" in css
    assert ".is-locked .sc-shackle" in css                                   # the padlock closes

    script = (WEB / "app.js").read_text()
    assert '$("radio-button").addEventListener("click", toggleSilent);' in script
    assert '$("lamp-button").addEventListener("click", talk);' in script
    assert "const locked = !!(security.voice_enrolled && security.voice_lock);" in script
    assert "scene.setLocked(locked);" in script
    # The keys: L and Space talk, R the radio, A C K D open a screen, H goes back. Never while typing.
    assert 'const SHORTCUT_SCREENS = { a: "activity", c: "camera", k: "security", d: "settings", h: "home" };' in script
    assert 'if (key === "l" && home)' in script and 'if (key === "r" && home)' in script
    assert 'if (typing || document.querySelector("dialog[open]")' in script


def test_notes_and_cards_are_drawn_from_text_only():
    script = (WEB / "app.js").read_text()
    board = script[script.index("function renderBoard(data)"):script.index("const NOTE_SCREENS")]
    for value in ("note.kind", "note.label", "note.title", "note.body"):
        assert f"${{esc({value})}}" in board, value
    assert "Number(data.more)" in board and 'class="note${fresh(note) ? " fresh" : ""}"' in board
    opened = script[script.index("function openNote(note)"):script.index('$("note-close")')]
    assert ".map((line) => `<p>${esc(line)}</p>`)" in opened and "textContent = note.label" in opened
    # Answer cards are papers the person holds up; "clear" takes them away.
    assert "scene.setHolding(any);" in script and "if (reply.ui?.clear_cards) clearCards();" in script
    css = styles()
    assert ".poses.pose-hold .ch-arm-hold" in css and "@keyframes note-drop" in css


# --- 6. the other four screens ------------------------------------------------------------------------

def all_styles() -> str:
    return (WEB / "app.css").read_text() + (WEB / "scene.css").read_text()


def screen(name: str) -> str:
    page = (WEB / "index.html").read_text()
    start = page.index(f'id="screen-{name}"')
    end = page.find('<section class="screen"', start)
    return page[start:end if end > 0 else len(page)]


def test_every_other_screen_leads_back_to_the_study():
    for name in ("activity", "camera", "security", "settings"):
        part = screen(name)
        back = re.search(r'<a class="back" href="#" data-screen="home">(.*?)</a>', part, re.S)
        assert back and "Back to the study" in back.group(1) and "<kbd>H</kbd>" in back.group(1), name
        assert part.index('class="back"') < part.index("<h1>"), name          # it is the first thing on the screen
    assert ".back:hover, .back:focus-visible" in all_styles()


def test_activity_is_a_desk_with_stamped_sheets():
    script = (WEB / "app.js").read_text()
    drawn = script[script.index("function renderActivity()"):script.index("function actionIcon(")]
    # The stamp says what became of the request: refused wins over failed, failed over done.
    assert 'const stamp = mark === "blocked" ? "Refused" : mark === "failed" ? "Failed"' in drawn
    assert ': statuses.includes("done") ? "Done" : statuses.includes("asked") ? "Asked" : "";' in drawn
    assert '<span class="stamp stamp-${stamp.toLowerCase()}">${stamp}</span>' in drawn
    assert '<li class="day"><span>${esc(day)}</span></li>' in drawn            # a tab where a day begins
    assert 'status === "blocked" || status === "denied"' in drawn              # refused by the gate, or by you
    css = all_styles()
    for rule in ("#screen-activity {", ".timeline::before", ".stamp {", ".stamp-refused", ".stamp-failed",
                 ".timeline li.day span"):
        assert rule in css, rule
    assert "background-color: var(--desk-top);" in css


def test_the_camera_screen_is_a_viewfinder_with_the_answer_on_a_slip():
    part = screen("camera")
    order = [part.index(piece) for piece in ('id="viewfinder"', 'id="camera-status"', 'id="camera-video"',
                                             'class="vf-marks"', 'id="camera-answer"', 'id="camera-modes"')]
    assert order == sorted(order)                       # the frame holds the picture, the slip comes under it
    assert 'class="camera-answer slip" id="camera-answer" hidden' in part
    assert 'id="camera-status" role="status"' in part   # the word on the camera is real text
    for kept in ('id="camera-start"', 'id="camera-file"', 'id="camera-form"', 'id="camera-capture"',
                 'id="camera-again"', 'data-setting="camera_language"', 'data-mode="identify"'):
        assert kept in part, kept
    script = (WEB / "app.js").read_text()
    assert 'const CAMERA_WORDS = { off: "Camera off", live: "Live", looking: "Looking", photo: "Photo" };' in script
    for call_ in ('cameraStatus("looking");', 'cameraStatus("photo");', 'cameraStatus(cameraStream ? "live" : "off");'):
        assert call_ in script, call_
    assert "answer.textContent = result ? result.text" in script             # never as HTML
    css = all_styles()
    for rule in (".viewfinder {", ".vf-marks i", ".slip {", ".slip::after", "html.calm .scan"):
        assert rule in css, rule


def test_security_is_a_wall_of_lockers_and_settings_a_drawer_of_folders():
    security = screen("security")
    for piece in ('id="card-voice"', 'id="card-face"', 'id="card-pin"', "Intruder alerts", "<h2>Devices</h2>",
                  'id="voice-tag"', 'id="face-tag"', 'id="pin-tag"', 'id="intruder-tag"'):
        assert piece in security, piece
    settings = screen("settings")
    # Every card is a locker or a folder: it needs its name on the door or the tab.
    for part in (security, settings):
        cards = re.findall(r'<article class="card[^"]*"[^>]*>\s*(<h2)?', part)
        assert len(cards) >= 6 and all(cards), cards
    assert 'id="card-character"' in settings and 'id="card-look"' in settings
    css = all_styles()
    for rule in ("#screen-security .card > h2::after", 'content: "No. " counter(locker);',
                 "#screen-security .card > h2 .tag.on", "#screen-settings {",
                 "#screen-settings .card > h2 {", "background: var(--drawer-in);"):
        assert rule in css, rule


def test_a_photo_question_and_its_answer_lie_on_one_sheet(data_dir, monkeypatch, tmp_path):
    """Activity pairs an action with the request before it: the question is written first."""
    from .test_vision import picture, seeing_core

    core, _ = seeing_core(data_dir, "auto", None, answer="A mug.")
    reply = browser(core).post("/api/vision", data={"mode": "describe"},
                               files={"image": ("photo.jpg", picture(), "image/jpeg")})
    assert reply.status_code == 200
    asked = next(turn for turn in core.memory.recent_turns() if turn["role"] == "user")
    done = core.log.recent()[0]
    assert asked["text"] == "(photo: describe)" and done["action"] == "camera_describe"
    assert asked["ts"] <= done["ts"]


# --- 7. the phone -------------------------------------------------------------------------------------

def narrow_rules() -> str:
    css = styles()
    start = css.index("@media not ((min-width: 960px) and (min-height: 560px)) {")
    return css[start:]


def test_a_narrow_screen_shows_the_person_the_lamp_the_window_and_a_row_of_notes():
    rules = narrow_rules()
    # The big room and its objects make way for the small one.
    assert ".scene-wide, .room > .obj { display: none; }" in rules
    assert ".scene-narrow { display: block; aspect-ratio: 440 / 324; }" in rules
    assert ".obj-lamp-narrow { display: block;" in rules                  # the lamp is still the talk button
    # The pinboard is one row that scrolls sideways.
    board = rules[rules.index("  .pinboard {"):rules.index("  .pinboard::-webkit-scrollbar")]
    assert "display: flex;" in board and "overflow-x: auto;" in board and "scroll-snap-type: x proximity;" in board
    assert ".pinboard li { flex: 0 0 156px;" in rules
    # The status line stays in view, and so does the reason for a refusal.
    assert "position: sticky; top: 0;" in rules[rules.index("  .strip {"):rules.index("  .strip-meter")]
    assert ".bubble.is-long { position: relative;" in rules
    assert '$("bubble").classList.toggle("is-long", pressing || !!bubble.text);' in (WEB / "app.js").read_text()
    # A phone on its side: the person next to the notes and the words.
    assert "@media (max-height: 559px) and (min-width: 600px) {" in rules

    # The small room really has the person, the lamp, the laptop and the window, and nothing else to tap.
    scene = (WEB / "scene.js").read_text()
    narrow = scene[scene.index("function narrowSvg"):]
    narrow = narrow[:narrow.index("\n}\n")]
    for thing in ("windowSvg(uid", "PARTS.lamp", "sc-person", "characterSvg(look", "PARTS.desk"):
        assert thing in narrow, thing
    for thing in ("PARTS.radio", "PARTS.camera", "PARTS.padlock", "PARTS.drawer", "PARTS.papers"):
        assert thing not in narrow, thing
    assert 'viewBox="340 290 440 324"' in narrow                           # a cut-out of the same room
    person = (WEB / "character.js").read_text()
    assert "ch-laptop" in person


def test_the_other_objects_are_in_the_bottom_bar_with_the_same_drawings():
    page = (WEB / "index.html").read_text()
    nav = page[page.index('<nav class="nav"'):page.index("</nav>")]
    for screen_name, icon, label in (("home", "lamp", "Study"), ("activity", "papers", "Activity"),
                                     ("camera", "camera", "Camera"), ("security", "padlock", "Security"),
                                     ("settings", "drawer", "Settings")):
        assert re.search(rf'<a class="nav-btn[^"]*" href="#[a-z]*" data-screen="{screen_name}">'
                         rf'<span class="nav-icon" data-icon="{icon}"></span><span>{label}</span></a>', nav), screen_name
    assert '<button type="button" class="nav-btn" id="nav-radio" aria-pressed="false">' in nav
    assert 'data-icon="radio"' in nav
    script = (WEB / "app.js").read_text()
    assert "holder.innerHTML = objectIcon(holder.dataset.icon);" in script
    assert '$("nav-radio").addEventListener("click", toggleSilent);' in script
    # objectIcon() draws each icon with the same function that draws the thing in the room.
    scene = (WEB / "scene.js").read_text()
    icons = scene[scene.index("const ICON_BOXES"):]
    icons = icons[:icons.index("\n}\n")]
    for name in ("lamp", "papers", "camera", "padlock", "drawer", "radio"):
        assert f"{name}: " in icons, name
    assert ": PARTS[name];" in icons and "PARTS.lamp.replace(" in icons


def test_the_phone_keeps_the_large_start_talking_button_and_the_conversation():
    page = (WEB / "index.html").read_text()
    button = page[page.index('id="talk-button"'):page.index('id="command-form"')]
    assert '<b id="talk-button-label">Start talking</b>' in button
    assert "One tap. Then just talk: I keep listening after each answer." in button
    script = (WEB / "app.js").read_text()
    for piece in ("async function startConversation()", "function endConversation(tellLaptop = true)",
                  "if (conversation.on) endConversation(); else await startConversation();",
                  'conversation.on ? "End conversation" : "Start talking"',
                  'if (conversation.on && store.serverState === "idle") return "listening";',
                  "conversation.mute.gain.value = 0;"):
        assert piece in script, piece
    css = styles()
    assert "min-height: 64px;" in css[css.index(".talk-button {"):css.index(".talk-button[hidden]")]


# --- 8. quality ---------------------------------------------------------------------------------------

def luminance(colour: str) -> float:
    def channel(value: int) -> float:
        part = value / 255
        return part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def contrast(text: str, behind: str) -> float:
    """How well a text colour can be read on a background: 1 (not at all) to 21."""
    one, two = luminance(text), luminance(behind)
    return (max(one, two) + 0.05) / (min(one, two) + 0.05)


def see_through(text: str, behind: str, opacity: float) -> str:
    """The colour a slightly see-through text really has on its background."""
    mixed = [round(int(text[i:i + 2], 16) * opacity + int(behind[i:i + 2], 16) * (1 - opacity)) for i in (1, 3, 5)]
    return "#" + "".join(f"{part:02X}" for part in mixed)


def colours(light: bool = False) -> dict:
    """The named colours of the page, for the dark room or the light one."""
    css = (WEB / "app.css").read_text()

    def block(start: str) -> str:
        begin = css.index(start)
        return css[begin:css.index("\n}", begin)]

    found = dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})\b", block(":root {")))
    if light:
        found.update(re.findall(r"--([a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})\b", block('html[data-theme="light"] {')))
    return found


def test_the_contrast_sum_is_right():
    assert round(contrast("#000000", "#FFFFFF"), 1) == 21.0 and contrast("#777777", "#777777") == 1.0
    assert 4.4 < contrast("#777777", "#FFFFFF") < 4.6                      # the well-known border case
    assert see_through("#FFFFFF", "#000000", 0.5) == "#808080"


def test_words_on_the_wall_can_be_read_at_every_minute_of_the_day(tmp_path):
    """The wall changes colour with the clock, and blends from one colour to the next.
    The words on it (the status line, the headings of Camera and Security) need 4.5 to 1 all day."""
    walls = scene_js(tmp_path, """
        const dark = new Set(), light = new Set();
        for (let minute = 0; minute < 1440; minute += 1) {
          const look = lookAt(minute / 60);
          dark.add(look.wall); light.add(look.wallLight);
        }
        return { dark: [...dark], light: [...light] };""")
    assert len(walls["dark"]) > 20 and len(walls["light"]) > 20           # the blends are in there too
    for room, light in (("dark", False), ("light", True)):
        named = colours(light)
        for wall in walls[room]:
            for text in ("on-wall", "on-wall-soft"):
                assert contrast(named[text], wall) >= 4.5, (room, text, wall)
            # The line under a heading is a little see-through.
            assert contrast(see_through(named["on-wall"], wall, 0.92), wall) >= 4.5, (room, wall)


def test_every_text_colour_can_be_read_on_its_background():
    for light in (False, True):
        named = colours(light)
        pairs = [
            # paper: cards, notes, sheets, the bubble
            ("ink", "paper"), ("ink", "paper-2"), ("ink", "paper-3"), ("ink", "yellow"),
            ("ink", "note-blue"), ("ink", "note-pink"),
            ("ink-soft", "paper"), ("ink-soft", "paper-2"), ("ink-soft", "paper-3"),
            ("ink-soft", "yellow"), ("ink-soft", "note-blue"), ("ink-soft", "note-pink"),
            # stamps, chips and labels
            ("red-dark", "paper"), ("red-dark", "paper-3"), ("red-dark", "note-pink"),
            ("green-dark", "paper"), ("green-dark", "paper-3"),
            ("amber-dark", "paper"), ("amber-dark", "paper-3"), ("navy", "paper"),
            # buttons and the bar at the bottom
            ("paper", "navy"),
            # the other screens
            ("on-desk", "desk-top"), ("on-desk-soft", "desk-top"),
            ("on-drawer", "drawer-in"), ("on-drawer-soft", "drawer-in"), ("paper", "locker"),
        ]
        for text, behind in pairs:
            assert contrast(named[text], named[behind]) >= 4.5, (light, text, behind)
        # Colours that are written out where they are used.
        for text, behind, where in ((named["paper"], "#6E4421", "the reply on the desk front"),
                                    ("#F3D9B8", "#6E4421", "what you said, on the desk front"),
                                    (named["paper"], "#2B2B2B", "the word on the camera"),
                                    (named["ink-soft"], "#F3E2B8", "a hint on a folder"),
                                    (named["ink"], "#F7C9C0", "End conversation")):
            assert contrast(text, behind) >= 4.5, where
    css = all_styles()
    assert 'html[data-theme="light"]' in css and "--locker: #4A6FA5;" in css
    # The number on a locker door is made by the style sheet: it needs the light colour too.
    number = css[css.index("#screen-security .card > h2::after {"):]
    assert "color: #FBF7EC;" in number[:number.index("}")]
    assert "color: #F3D9B8" in css or "#F3D9B8" in css


def test_reduce_motion_stops_all_movement_but_not_the_poses():
    css = all_styles()
    stop = "{ animation: none !important; transition: none !important; }"
    assert f"html.calm *, html.calm *::before, html.calm *::after {stop}" in css
    assert f"@media (prefers-reduced-motion: reduce) {{\n  *, *::before, *::after {stop}" in css
    script = (WEB / "app.js").read_text()
    assert 'const systemCalm = window.matchMedia("(prefers-reduced-motion: reduce)");' in script
    assert 'root.classList.toggle("calm", isCalm());' in script and "scene.setCalm(isCalm());" in script
    # What the assistant is doing is still shown: each state has its pose without any animation.
    for rule in ('html.calm .poses[data-state="speaking"] .sc-wave { opacity: 0.9; }',
                 'html.calm .poses[data-state="listening"] .ch-mic-glow { opacity: 0.8; transform: none; }',
                 "html.calm .sc-hand-sec { display: none; }", "html.calm .scan"):
        assert rule in css, rule
    for state in ("listening", "thinking", "speaking"):
        assert f'.poses[data-state="{state}"]' in css


def test_everything_that_moves_is_cheap_to_draw():
    """60 frames a second on a small laptop: movement only shifts, turns or fades a shape.
    Nothing that moves makes the browser lay the page out or paint it again, and there is no 3D."""
    for name in ("app.css", "scene.css"):
        css = (WEB / name).read_text()
        moves = re.findall(r"@keyframes\s+([\w-]+)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}", css)
        assert moves or name == "app.css"
        for move, steps in moves:
            changed = set(re.findall(r"([a-z-]+)\s*:", steps.replace("{", "{;")))
            assert changed <= {"transform", "opacity"}, (name, move, changed)
        for heavy in ("preserve-3d", "perspective", "translate3d", "rotate3d", "backdrop-filter", "filter: blur"):
            assert heavy not in css, (name, heavy)
    scripts = "".join((WEB / name).read_text() for name in ("app.js", "scene.js", "character.js")).lower()
    for heavy in ("webgl", "three.js", "requestanimationframe(function spin"):
        assert heavy not in scripts, heavy
    # The mouth and the microphone follow the voice through one style value, not by redrawing.
    scene = (WEB / "scene.js").read_text()
    assert 'this.setVar("--level", value.toFixed(2));' in scene


def test_every_word_in_the_room_is_real_text():
    """No words are drawn as shapes: a screen reader reads them, and they can be made larger."""
    for name in ("scene.js", "character.js"):
        drawing = (WEB / name).read_text()
        assert "<text" not in drawing and "<tspan" not in drawing, name
    scene = (WEB / "scene.js").read_text()
    for made in re.findall(r"<svg[^>]*>", scene):
        assert 'aria-hidden="true"' in made, made                          # the drawing is decoration
    page = (WEB / "index.html").read_text()
    home = page[page.index('id="screen-home"'):page.index('id="screen-activity"')]
    assert "<img" not in home and "<canvas" not in home
    for piece in ('id="state-line" aria-live="polite"', 'id="pinboard" aria-label="Pinboard"',
                  'id="transcript" aria-live="polite"', 'id="t-notice" role="status"',
                  'id="answer-cards" aria-label="Answers"', 'aria-label="Status"'):
        assert piece in home, piece
    # The picture of the person in Settings has a name, since it is the thing being chosen there.
    assert 'role="img" aria-label=' in (WEB / "character.js").read_text()


def test_there_is_a_light_and_a_dark_room(data_dir):
    core, _ = make_core(data_dir)
    assert core.settings.get("light_theme") is False                       # the dark room is the usual one
    core.settings.set("light_theme", True)
    assert core.settings.look()["light"] is True
    page = (WEB / "index.html").read_text()
    assert 'id="set-light_theme"' in page and "Light room" in page
    scene = (WEB / "scene.js").read_text()
    looks = json.loads(scene[scene.index("const LOOKS = ") + len("const LOOKS = "):scene.index("/* LOOKS-END */")].rstrip().rstrip(";"))
    for phase in ("morning", "day", "sunset", "night"):
        assert looks[phase]["wall"] != looks[phase]["wallLight"]
        assert luminance(looks[phase]["wallLight"]) > 0.35 > luminance(looks[phase]["wall"]), phase
