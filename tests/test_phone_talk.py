"""A spoken conversation from a phone: one tap, then the same waiting times as on the laptop.

The "phone" here is a test browser on the home network with a paired token.
It sends recorded-style sound (made-up frames, never a real microphone) over
the live connection, exactly as the app does.
"""

import json
import queue
import threading
import time

import numpy as np
import pytest

from assistant.audio.respond import Responder
from assistant.providers.base import Decision
from assistant.server.app import create_app
from assistant.server.talk import PhoneMic, PhoneSpeaker

from .helpers import make_core
from .test_long_reply import SlowSpeaker
from .test_server import browser, pair_phone
from .test_voice import loud, quiet


class Vad:
    """Calls a frame speech when it is loud. clone() as the real detector has."""

    def feed(self, frame):
        return 0.95 if np.abs(frame).max() > 200 else 0.02

    def reset(self): pass

    def clone(self):
        return Vad()


class Heard:
    """Speech to text for tests: gives the next text from a list for each recording."""

    def __init__(self, texts):
        self.texts = list(texts)
        self.calls = 0

    def ready(self):
        return True

    def transcribe(self, audio, hint_words="", local_only=False, likely=None):
        if local_only:
            return ("", "en")
        self.calls += 1
        return (self.texts.pop(0) if len(self.texts) > 1 else self.texts[0], "en")


class Runtime:
    """The voice parts the server needs, without any real model or sound card."""

    def __init__(self, core, texts, per_letter=0.004):
        self.transcriber = Heard(texts)
        self.speaker = SlowSpeaker(share=0.0, per_letter=per_letter)
        self.vad = Vad()
        self.loop = None                       # the laptop's own microphone is not running
        self.responder = Responder(core, self.speaker)

    def laptop_play(self):
        return None

    def status(self):
        return {"loading": False}


class Phone:
    """The app on the phone: reads everything the server sends, with a time limit."""

    def __init__(self, socket, token):
        self.socket = socket
        self.inbox: queue.Queue = queue.Queue()
        self.seen = []
        self.sounds = 0
        self.number = 0                  # the number of the last piece of sound received
        socket.send_json({"token": token})
        threading.Thread(target=self._read, daemon=True).start()
        self.until(lambda e: e["type"] == "hello")

    def _read(self):
        try:
            while True:
                message = self.socket.receive()
                if message["type"] != "websocket.send":
                    break
                if message.get("text"):
                    self.inbox.put(json.loads(message["text"]))
                else:
                    self.inbox.put({"type": "sound", "size": len(message["bytes"])})
        except Exception:
            pass

    def until(self, wanted, timeout=8.0):
        """Read events until one fits. Returns the events read on the way."""
        got = []
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                event = self.inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            self.seen.append(event)
            got.append(event)
            if event["type"] == "sound":
                self.sounds += 1
            if event["type"] == "sound_next":
                self.number = event["n"]
            if wanted(event):
                return got
        raise AssertionError(f"not seen in {timeout} s. Events: {[e['type'] for e in got]}")

    def tap(self, on=True):
        self.socket.send_json({"type": "talk", "on": on})

    def say(self, frames):
        for frame in frames:
            self.socket.send_bytes(frame.tobytes())

    def played(self):
        self.socket.send_json({"type": "played", "count": self.number})

    def state(self, name, timeout=8.0):
        return self.until(lambda e: e["type"] == "state" and e["state"] == name, timeout)


def phone_app(data_dir, texts, reply="It is five o'clock.", per_letter=0.004, **settings):
    core, providers = make_core(data_dir, decide=Decision(text=reply))
    for key, value in settings.items():
        core.settings.set(key, value)
    runtime = Runtime(core, texts, per_letter)
    app = create_app(core, runtime)
    client, pairing = pair_phone(core, app)
    token = pairing["links"][0].split("#token=")[1]
    return core, runtime, client, token


COMMAND = quiet(3) + loud(8) + quiet(22)          # words, then 1.7 seconds of quiet


def test_one_tap_then_a_whole_conversation(data_dir):
    """Tap once. Ask, hear the answer, ask again without a tap, then say nothing:
    the conversation ends by itself and the app is told to close its microphone."""
    core, runtime, client, token = phone_app(data_dir, ["what is the time", "and tomorrow"])
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(COMMAND)
        events = phone.until(lambda e: e["type"] == "reply")
        kinds = [e["type"] for e in events]
        assert "heard" in kinds and "sound" in kinds and kinds.index("heard") < kinds.index("sound")
        assert next(e for e in events if e["type"] == "heard")["text"] == "what is the time"
        device = events[-1]["device"]
        assert device not in ("", "laptop")
        # The follow-up wait starts only when the phone has played the reply.
        phone.played()
        phone.state("listening")
        # No second tap: just speak.
        phone.say(COMMAND)
        events = phone.until(lambda e: e["type"] == "reply")
        assert next(e for e in events if e["type"] == "heard")["text"] == "and tomorrow"
        phone.played()
        phone.state("listening")
        # Nobody speaks for more than the six seconds: the conversation is over.
        phone.say(quiet(85))
        events = phone.until(lambda e: e["type"] == "conversation")
        assert events[-1] == {"type": "conversation", "on": False, "device": device}
        assert core.state_of(device) == "idle" and core.state == "idle"
    assert runtime.transcriber.calls >= 2


def test_the_waiting_times_are_the_ones_from_settings(data_dir):
    """Eight seconds to start, by default. With three in Settings it gives up after three."""
    core, runtime, client, token = phone_app(data_dir, ["hello"], listen_start_s=3.0)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(quiet(30))                         # 2.4 seconds: still waiting
        with pytest.raises(AssertionError):
            phone.until(lambda e: e["type"] == "conversation", timeout=0.6)
        phone.say(quiet(12))                         # 3.4 seconds in all
        phone.until(lambda e: e["type"] == "conversation" and e["on"] is False)
    assert runtime.transcriber.calls == 0            # nothing was said, nothing was sent on


def test_a_pause_shorter_than_the_end_silence_does_not_end_the_command(data_dir):
    core, runtime, client, token = phone_app(data_dir, ["open chrome and play music"])
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(quiet(3) + loud(6) + quiet(12) + loud(6) + quiet(22))     # a one second pause
        events = phone.until(lambda e: e["type"] == "reply")
    # One command, not two. (The pause started some work ahead, which was thrown away.)
    assert [e["type"] for e in events].count("heard") == 1


def test_speaking_over_the_reply_on_the_phone_stops_it(data_dir):
    reply = " ".join(f"This is sentence number {n}." for n in range(1, 40))
    core, runtime, client, token = phone_app(
        data_dir, ["tell me a story", "stop"], reply=reply, per_letter=0.03, think_ahead=False)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(COMMAND)
        phone.state("speaking")
        phone.until(lambda e: e["type"] == "sound")
        for frame in quiet(3) + loud(7):             # the user talks over it
            phone.say([frame])
            time.sleep(0.01)
        events = phone.until(lambda e: e["type"] == "interrupted")
        phone.until(lambda e: e["type"] == "stop_sound", timeout=3)
        assert phone.sounds < 39                     # the rest was never sent
        # What they said is listened to, without a tap. It was "stop": it goes quiet.
        phone.say(quiet(25))
        phone.until(lambda e: e["type"] == "stopped")
        phone.until(lambda e: e["type"] == "conversation" and e["on"] is False)


def test_silent_mode_on_the_phone_sends_text_and_no_sound(data_dir):
    core, runtime, client, token = phone_app(data_dir, ["what is the time"], silent_mode=True)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(COMMAND)
        events = phone.until(lambda e: e["type"] == "reply")
        assert events[-1]["text"] == "It is five o'clock." and phone.sounds == 0
        phone.state("listening")                     # and it still listens for a follow-up


def test_a_second_tap_ends_the_conversation(data_dir):
    core, runtime, client, token = phone_app(data_dir, ["hello"])
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(quiet(5))
        phone.tap(False)
        phone.say(quiet(3))
        phone.state("idle")
    assert runtime.transcriber.calls == 0


def test_a_lost_connection_ends_the_conversation_cleanly(data_dir):
    core, runtime, client, token = phone_app(data_dir, ["hello"])
    app_hub = client.app.state.hub
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        assert len(app_hub.talks) == 1
        talk = next(iter(app_hub.talks.values()))
    # The connection is gone: the voice loop of that phone has stopped, nothing is left over.
    deadline = time.time() + 5
    while app_hub.talks and time.time() < deadline:
        time.sleep(0.05)
    assert app_hub.talks == {} and not talk.loop._thread.is_alive()
    # And the phone can start again on a new connection.
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        phone.say(COMMAND)
        phone.until(lambda e: e["type"] == "reply")


def test_sound_is_only_taken_during_a_conversation_and_only_with_a_token(data_dir):
    core, runtime, client, token = phone_app(data_dir, ["hello"])
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.say(COMMAND)                           # no tap: nobody listens
        with pytest.raises(AssertionError):
            phone.until(lambda e: e["type"] in ("heard", "state"), timeout=0.7)
    assert runtime.transcriber.calls == 0
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        socket.send_json({"token": "not a token"})
        with pytest.raises(Exception):
            socket.receive_json()
            socket.send_bytes(COMMAND[0].tobytes())
            socket.receive_json()


def test_a_conversation_begun_while_the_models_load_gets_them_when_they_are_ready(data_dir):
    """Tapped too early: the voice detector was not loaded yet. The next tap must have it."""
    core, runtime, client, token = phone_app(data_dir, ["hello"])
    detector, voice = runtime.vad, runtime.speaker
    runtime.vad = runtime.speaker = None                     # still loading
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, token)
        phone.tap()
        phone.state("listening")
        talk = next(iter(client.app.state.hub.talks.values()))
        assert talk.loop.vad is None and not talk.loop.can_barge_in()
        phone.tap(False)
        runtime.vad, runtime.speaker = detector, voice       # loaded now
        phone.tap()
        deadline = time.time() + 3
        while talk.loop.vad is None and time.time() < deadline:
            time.sleep(0.02)
        assert talk.loop.vad is not None and talk.loop.can_barge_in()
        assert talk.loop.responder.speaker is voice


def test_the_laptop_page_uses_the_laptop_microphone_when_it_is_running(data_dir):
    core, _ = make_core(data_dir)
    runtime = Runtime(core, ["hello"])
    pressed = []

    class LaptopLoop:
        def push_to_talk(self): pressed.append(True)
        def stop_speaking(self): pass

    runtime.loop = LaptopLoop()
    app = create_app(core, runtime)
    client = browser(core, app=app)
    with client.websocket_connect("ws://localhost:8765/ws") as socket:
        phone = Phone(socket, core.security.devices.laptop_token())
        phone.tap()
        deadline = time.time() + 3
        while not pressed and time.time() < deadline:
            time.sleep(0.02)
    assert pressed and app.state.hub.talks == {}


# --- the two small parts --------------------------------------------------------------

def test_phone_sound_of_any_size_becomes_whole_frames():
    mic = PhoneMic()
    sound = np.arange(3000, dtype=np.int16).tobytes()
    mic.feed(sound[:1001])                           # an odd number of bytes: the last one waits
    mic.feed(sound[1000:])
    first, second = mic.read(0.1), mic.read(0.1)
    assert first is not None and len(first) == 1280 and first[5] == 5
    assert second is not None and second[0] == 1280 and mic.read(0.05) is None
    mic.feed(b"x" * (70 * 1024))                     # far too much at once: refused
    assert mic.read(0.05) is None


def test_the_phone_speaker_waits_for_the_phone_before_the_follow_up():
    sent = []
    speaker = PhoneSpeaker(sent.append)
    began = time.time()
    assert speaker.play(np.zeros(24000, dtype=np.float32), 24000) is True       # one second
    assert time.time() - began < 0.3                                           # sent ahead
    assert sent[0] == {"type": "sound_next", "n": 1} and isinstance(sent[1], bytes)
    assert speaker.voice_playing
    threading.Timer(0.3, lambda: speaker.heard(1)).start()
    speaker.settle()
    assert 0.25 < time.time() - began < 1.5 and not speaker.voice_playing
    # A beep is the app's own business, and "stop" tells the app to be quiet.
    assert speaker.play(np.zeros(100, dtype=np.float32), 24000, voice=False) is True
    assert len(sent) == 2
    speaker.stop()
    assert sent[-1] == {"type": "stop_sound"}
