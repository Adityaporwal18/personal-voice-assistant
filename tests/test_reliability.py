"""Reliability: restarts, the health panel, spoken failure messages, and the mute hotkey."""

import threading
import time

import httpx
import numpy as np
import pytest

from assistant import health
from assistant.audio.loop import VoiceLoop
from assistant.hotkey import HotkeyHelper
from assistant.providers.base import Decision, ProviderError
from assistant.providers.gemini import GeminiProvider
from assistant.runtime import Runtime
from assistant.server.app import create_app

from .fakes import FakeProvider, call
from .helpers import FakeLaptop, make_core
from .test_server import browser, pair_phone
from .test_vision import FakeCamera
from .test_voice import FakeMic, FakePlayer, FakeSpeaker, FakeTranscriber, loud, make_loop, quiet


def run_briefly(loop, seconds=0.3):
    threading.Timer(seconds, lambda: setattr(loop, "_running", False)).start()
    return loop._wait_for_trigger()


def logged(core, action):
    return [row for row in core.log.recent() if row["action"] == action]


# --- the microphone and the wake listener restart themselves --------------------------------

class DyingMic(FakeMic):
    """A microphone that stops giving sound, like one that was unplugged."""

    def __init__(self):
        super().__init__()
        self.restarted = 0
        self.dead = True

    def alive(self, within=3.0):
        return not self.dead

    def restart(self):
        self.restarted += 1
        self.dead = False
        self.frames = quiet(3)


def test_a_dead_microphone_is_restarted_and_noted_in_the_log(data_dir):
    mic = DyingMic()
    core, loop, events = make_loop(data_dir, mic=mic)
    run_briefly(loop)
    assert mic.restarted == 1 and loop.restarts["microphone"] == 1
    row = logged(core, "microphone")[0]
    assert row["status"] == "done" and "restarted" in row["detail"]
    assert any(e["type"] == "health" and e["part"] == "microphone" for e in events)


def test_a_microphone_that_cannot_be_reopened_is_tried_again_later_not_in_a_tight_loop(data_dir):
    class Broken(DyingMic):
        def restart(self):
            self.restarted += 1
            raise OSError("device not found")

    mic = Broken()
    core, loop, _ = make_loop(data_dir, mic=mic)
    run_briefly(loop, 0.4)
    assert mic.restarted == 1                                   # one try per five seconds
    assert logged(core, "microphone")[0]["status"] == "failed"


class CrashingWake:
    sensitivity = threshold = 0.5
    command_follows = False

    def __init__(self, crashes):
        self.crashes = crashes
        self.set_up = 0
        self.on_heard = None

    def feed(self, frame, stop_only=False):
        if self.crashes > 0:
            self.crashes -= 1
            raise RuntimeError("recognizer died")
        return "wake" if np.abs(frame).max() > 1000 else None

    def set_name(self, name, sounds_like=""):
        self.set_up += 1

    def reset(self): pass


def test_a_crashed_wake_listener_is_restarted_and_keeps_working(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(loud(1) + quiet(1) + loud(3)))
    loop.wake = CrashingWake(crashes=1)
    assert loop._wait_for_trigger() == "wake"                   # it woke after the restart
    assert loop.wake.set_up == 1 and loop.restarts["wake"] == 1
    assert "crashed and was restarted" in logged(core, "wake")[0]["detail"]


def test_a_wake_listener_that_keeps_crashing_is_switched_off(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(loud(12)))
    loop.wake = CrashingWake(crashes=99)
    run_briefly(loop)
    assert loop.wake is None                                    # push-to-talk still works
    assert logged(core, "wake")[0]["status"] == "failed"
    loop._running = True
    loop.push_to_talk()
    assert loop._wait_for_trigger() == "talk"


def test_an_error_in_the_loop_is_logged_and_the_loop_goes_on(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic())
    calls = []

    def trigger():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("something odd")
        loop._running = False

    loop._wait_for_trigger = trigger
    loop._run()
    assert len(calls) == 2 and "something odd" in logged(core, "voice_loop")[0]["detail"]


# --- a short clear message when something fails ------------------------------------------------

def test_a_crash_while_answering_is_spoken_in_the_users_language(data_dir):
    def explode(text):
        raise RuntimeError("boom")

    for said, expected in (("open chrome", "Sorry, something went wrong. Please try again."),
                           ("chrome khol do", "माफ़ कीजिए, कुछ गड़बड़ हो गई। फिर से कोशिश कीजिए।")):
        core, loop, events = make_loop(data_dir, heard=said, decide=explode)
        loop._handle(np.zeros(16000, dtype=np.float32))
        assert " ".join(loop.speaker.said) == expected            # spoken sentence by sentence
        assert next(e for e in events if e["type"] == "reply")["text"] == expected
        assert logged(core, "error")[0]["detail"] == "boom"


def test_no_ai_service_is_said_in_the_users_language(data_dir):
    broken = {name: FakeProvider(name, fail="network") for name in ("claude", "gemini", "groq",
                                                                    "ollama")}
    core, _ = make_core(data_dir, **broken)
    assert core.brain.handle("what time is it").text.startswith("I cannot reach any AI service")
    assert core.brain.handle("kya time hua hai batao").text.startswith("अभी कोई AI सेवा नहीं मिल रही")


def test_failed_speech_to_text_is_said_aloud(data_dir):
    class BrokenEars:
        def transcribe(self, audio, hint_words="", **options):
            raise RuntimeError("The speech model is not loaded.")

    core, loop, events = make_loop(data_dir)
    loop.transcriber = BrokenEars()
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.speaker.said == ["Sorry, I could not turn that into words. Please say it again."]
    assert logged(core, "speech_to_text")[0]["status"] == "failed"


# --- the health panel ---------------------------------------------------------------------------

class HealthRuntime:
    """A runtime with a fake loop, for the health tests."""

    wake = transcriber = frontend = hotkey = None
    problems: dict = {}

    def __init__(self, core, loop):
        from assistant.audio.respond import Responder

        self.loop = loop
        self.responder = Responder(core, None)

    def status(self): return {"loading": False}
    def laptop_play(self): return None


def health_app(data_dir, **providers):
    core, fakes = make_core(data_dir, **providers)
    core.camera = FakeCamera()
    core.camera.frame = lambda: np.zeros((480, 640, 3), dtype=np.uint8)
    loop = VoiceLoop(core, FakeTranscriber("x"), FakeSpeaker(), mic=FakeMic(), player=FakePlayer())
    loop.capture = lambda seconds, timeout=8.0: np.full(16000, 0.1, dtype=np.float32)
    runtime = HealthRuntime(core, loop)
    return core, fakes, runtime, create_app(core, runtime)


def test_health_panel_lists_mic_camera_internet_and_every_ai_service(data_dir):
    core, _, _, app = health_app(data_dir, groq=FakeProvider("groq", configured=False))
    data = browser(core, app=app).get("/api/health").json()
    items = {item["part"]: item for item in data["items"]}
    assert list(items) == ["microphone", "camera", "internet", "claude", "gemini", "groq", "ollama"]
    assert items["microphone"]["ok"] is True and items["internet"]["ok"] is True
    assert items["camera"]["ok"] is None                       # grey until it is tested
    assert items["claude"]["ok"] is True
    assert items["groq"]["ok"] is False and "Not set up" in items["groq"]["detail"]
    assert data["hotkey"]["label"] == "Control+Option+M"


def test_health_shows_a_service_that_is_failing(data_dir):
    core, _, _, app = health_app(data_dir, claude=FakeProvider("claude", paid=True, fail="quota"))
    core.brain.handle("hello")                                 # Claude fails, Gemini answers
    items = {i["part"]: i for i in browser(core, app=app).get("/api/health").json()["items"]}
    assert items["claude"]["ok"] is False and "quota" in items["claude"]["detail"]
    assert items["gemini"]["ok"] is True


@pytest.mark.parametrize("part, words", [("microphone", "Heard sound"), ("camera", "640 by 480"),
                                         ("internet", "Connected"), ("claude", "Answered"),
                                         ("ollama", "Answered")])
def test_the_test_button_really_tries_the_part(data_dir, part, words, monkeypatch):
    import socket

    class Open:
        def close(self): pass

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: Open())
    core, fakes, _, app = health_app(data_dir)
    result = browser(core, app=app).post("/api/health/test", json={"part": part}).json()
    assert result["ok"] is True and words in result["detail"]
    if part in fakes:
        assert fakes[part].count("answer") == 1                # a real one-word request was sent


def test_a_failed_test_is_red_and_says_why(data_dir):
    core, _, runtime, app = health_app(data_dir, gemini=FakeProvider("gemini", fail="auth"))
    laptop = browser(core, app=app)
    result = laptop.post("/api/health/test", json={"part": "gemini"}).json()
    assert result["ok"] is False and "auth" in result["detail"]
    runtime.loop.capture = lambda seconds, timeout=8.0: np.zeros(16000, dtype=np.float32)
    result = laptop.post("/api/health/test", json={"part": "microphone"}).json()
    assert result["ok"] is False and "Only silence" in result["detail"]
    core.camera.frame = lambda: (_ for _ in ()).throw(RuntimeError("The camera could not be used."))
    result = laptop.post("/api/health/test", json={"part": "camera"}).json()
    assert result["ok"] is False and "could not be used" in result["detail"]
    assert laptop.post("/api/health/test", json={"part": "toaster"}).status_code == 400


def test_a_phone_can_see_health_but_not_run_tests(data_dir):
    core, _, _, app = health_app(data_dir)
    phone, _ = pair_phone(core, app)
    assert phone.get("/api/health").status_code == 200
    assert phone.post("/api/health/test", json={"part": "camera"}).status_code == 403


# --- Gemini's backup model ---------------------------------------------------------------------

def test_gemini_uses_its_backup_model_when_the_main_one_is_overloaded(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        model = json.loads(request.read())["model"]
        asked.append(model)
        if model == "gemini-3.8-flash":
            return httpx.Response(503, json=[{"error": {"status": "UNAVAILABLE"}}])
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\n')

    gemini = GeminiProvider(transport=httpx.MockTransport(handler))
    assert gemini.answer("s", [{"role": "user", "content": "hi"}]) == "ok"
    assert asked == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert gemini.active_model == "gemini-3.5-flash-lite"
    gemini.answer("s", [{"role": "user", "content": "again"}])     # no second failed try
    assert asked[-1] == "gemini-3.5-flash-lite" and len(asked) == 3
    gemini._backup_until = 0                                        # ten minutes later
    gemini.answer("s", [{"role": "user", "content": "later"}])
    assert asked[3] == "gemini-3.8-flash"


def test_gemini_does_not_hide_a_wrong_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "bad")
    gemini = GeminiProvider(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})))
    with pytest.raises(ProviderError) as error:
        gemini.answer("s", [{"role": "user", "content": "hi"}])
    assert error.value.kind == "auth"


# --- muting the microphone, and the hotkey ------------------------------------------------------

class ClosableMic(FakeMic):
    def __init__(self, frames=()):
        super().__init__(frames)
        self.closed = 0
        self.opened = 0

    def close_stream(self): self.closed += 1
    def restart(self): self.opened += 1
    def alive(self, within=3.0): return True


def test_a_muted_microphone_hears_nothing_at_all(data_dir):
    from .test_wake import ScriptedWake

    mic = ClosableMic(loud(10))
    core, loop, _ = make_loop(data_dir, mic=mic)
    loop.wake = ScriptedWake()
    loop.wake.on_heard = lambda info: None
    core.settings.set("mic_muted", True)
    loop.push_to_talk()                                         # even the button does nothing
    assert run_briefly(loop) is None
    assert mic.closed == 1                                      # the microphone itself is closed
    assert len(mic.frames) == 10                                # and not one frame was read


def test_unmuting_opens_the_microphone_again(data_dir):
    mic = ClosableMic()
    core, loop, _ = make_loop(data_dir, mic=mic)
    core.settings.set("mic_muted", True)
    run_briefly(loop, 0.2)
    core.settings.set("mic_muted", False)
    loop._running = True
    mic.frames = quiet(2)
    run_briefly(loop, 0.2)
    assert (mic.closed, mic.opened) == (1, 1)


def test_the_hotkey_toggles_mute_and_the_app_shows_it(data_dir, monkeypatch, tmp_path):
    world = FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    runtime = Runtime(core)
    events = []
    core.events.subscribe(events.append)
    assert runtime.toggle_mute() is True                        # the first press mutes
    assert core.settings.get("mic_muted") is True
    assert events[-1]["type"] == "settings" and events[-1]["mic_muted"] is True
    assert world.did("notify")[-1][2] == "The microphone is muted."     # a system notification
    assert logged(core, "microphone")[0]["detail"] == "muted"
    assert runtime.toggle_mute() is False                       # the second press unmutes
    assert events[-1]["mic_muted"] is False
    assert world.did("notify")[-1][2] == "The microphone is on again."


def test_mute_from_the_app_and_in_the_state(data_dir):
    core, _ = make_core(data_dir)
    app = create_app(core)
    laptop = browser(core, app=app)
    assert laptop.get("/api/state").json()["mic_muted"] is False
    assert laptop.post("/api/mic/mute", json={"muted": True}).json() == {"muted": True}
    assert laptop.get("/api/state").json()["mic_muted"] is True
    items = {i["part"]: i for i in laptop.get("/api/health").json()["items"]}
    assert "microphone" in items
    phone, _ = pair_phone(core, app)
    assert phone.post("/api/mic/mute", json={"muted": False}).status_code == 403
    assert phone.put("/api/settings", json={"mic_muted": False}).status_code == 403


def test_hotkey_helper_reads_presses_from_the_helper_program(monkeypatch):
    import subprocess

    class FakeProcess:
        stdout = iter(["ready\n", "pressed\n", "pressed\n"])
        def poll(self): return None
        def terminate(self): FakeProcess.stopped = True

    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProcess())
    presses = []
    helper = HotkeyHelper(lambda: presses.append(1))
    helper.start()
    time.sleep(0.1)
    assert presses == [1, 1]
    helper.stop()
    assert FakeProcess.stopped


@pytest.mark.slow
@pytest.mark.skipif(__import__("sys").platform != "darwin", reason="the hotkey is for macOS")
def test_real_hotkey_helper_registers_with_macos():
    """macOS accepts the hotkey. (Pressing the keys is left to a person.)"""
    helper = HotkeyHelper(lambda: None)
    helper.start()
    deadline = time.time() + 5
    while time.time() < deadline and not helper.ready and not helper.problem:
        time.sleep(0.05)
    try:
        assert helper.ready and helper.problem == ""
    finally:
        helper.stop()
