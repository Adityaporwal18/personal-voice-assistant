"""The Study: the drawn room, the person's poses, and what the laptop tells the page for them."""

import re
from pathlib import Path

import numpy as np

from assistant.audio.io import Player

from .fakes import FakeProvider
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
