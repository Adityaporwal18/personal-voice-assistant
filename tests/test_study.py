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
