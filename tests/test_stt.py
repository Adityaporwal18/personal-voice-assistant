"""Speech to text: which engine is used, the hint words, and what the app shows."""

import json

import httpx
import numpy as np
import pytest

from assistant import understand
from assistant.audio.stt import CLOUD, LOCAL, Transcriber, Transcript
from assistant.providers.base import ProviderError
from assistant.providers.groq import GroqProvider
from assistant.server.app import create_app

from .helpers import FakeLaptop, make_core
from .test_server import browser

SPEECH = (np.sin(np.arange(16000) / 6.0) * 0.3).astype(np.float32)     # one second of sound
REC = {"stt_model": "small", "stt_device": "cpu", "stt_compute": "int8"}


class FakeGroq:
    """Stands in for Groq's speech to text."""

    def __init__(self, answers=None, fail=None, has_key=True):
        self.answers = list(answers or [{"text": "open chrome", "language": "english",
                                         "confidence": 0.9}])
        self.fail = fail
        self.has_key = has_key
        self.calls = []

    def configured(self):
        return self.has_key

    def transcribe(self, wav, language=None, prompt="", timeout=8.0):
        self.calls.append({"language": language, "prompt": prompt, "bytes": len(wav)})
        if self.fail:
            raise self.fail
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class LocalModel(Transcriber):
    """A Transcriber whose laptop model is a fake that writes "local words"."""

    def __init__(self, settings, groq=None, allow_cloud=lambda: True):
        super().__init__(REC, settings, groq=groq, allow_cloud=allow_cloud)
        self._model = object()
        self.local_calls = 0

    def _transcribe(self, audio, hint_words, language=None):
        self.local_calls += 1
        return "local words", "en", 0.7


def test_online_speech_goes_to_groq_whisper_large(settings):
    groq = FakeGroq()
    stt = LocalModel(settings, groq)
    heard = stt.transcribe(SPEECH, "Assistant, Chrome")
    text, lang = heard                                    # it still unpacks as (text, language)
    assert (text, lang) == ("open chrome", "en")
    assert heard.engine == CLOUD and heard.confidence == 0.9 and stt.local_calls == 0
    assert groq.calls[0]["prompt"] == "Assistant, Chrome"  # the hint goes with every request
    assert heard.public()["engine_label"] == "Groq Whisper large"
    assert GroqProvider().stt_model == "whisper-large-v3"


@pytest.mark.parametrize("mode, private, expected", [
    ("auto", False, CLOUD), ("free", False, CLOUD),
    ("offline", False, LOCAL), ("paid", False, LOCAL),     # only Claude may be used in Paid only
    ("auto", True, LOCAL),                                 # private mode: nothing leaves the laptop
])
def test_which_engine_per_mode(data_dir, mode, private, expected):
    from assistant.runtime import Runtime

    core, _ = make_core(data_dir, mode=mode)
    core.settings.set("private_mode", private)
    groq = FakeGroq()
    allowed = lambda: core.settings.effective_mode in ("auto", "free") and core.router.is_online()
    stt = LocalModel(core.settings, groq, allowed)
    assert stt.transcribe(SPEECH).engine == expected
    assert bool(groq.calls) == (expected == CLOUD)
    assert stt.engine() == expected


def test_local_when_offline_or_no_key_or_switched_off(settings):
    assert LocalModel(settings, FakeGroq(), allow_cloud=lambda: False).transcribe(SPEECH).engine == LOCAL
    assert LocalModel(settings, FakeGroq(has_key=False)).transcribe(SPEECH).engine == LOCAL
    assert LocalModel(settings, None).transcribe(SPEECH).engine == LOCAL
    settings.set("cloud_stt", False)
    groq = FakeGroq()
    assert LocalModel(settings, groq).transcribe(SPEECH).engine == LOCAL and groq.calls == []


def test_a_cloud_error_falls_back_to_the_laptop_and_rests_the_cloud(settings):
    groq = FakeGroq(fail=ProviderError("Groq free limit reached", "quota"))
    stt = LocalModel(settings, groq)
    heard = stt.transcribe(SPEECH)
    assert heard.engine == LOCAL and heard.text == "local words"
    assert "free limit" in heard.fell_back and "free limit" in stt.cloud_error
    # For the next minute the cloud is not even tried.
    stt.transcribe(SPEECH)
    assert len(groq.calls) == 1 and stt.engine() == LOCAL
    stt._cloud_rest_until = 0
    groq.fail = None
    assert stt.transcribe(SPEECH).engine == CLOUD and stt.cloud_error == ""


def test_the_wake_check_never_uses_the_cloud(settings):
    groq = FakeGroq()
    stt = LocalModel(settings, groq)
    assert stt.transcribe(SPEECH, "Hey Orion", language="en", local_only=True).engine == LOCAL
    assert groq.calls == []


def test_hinglish_taken_for_another_language_is_heard_again_as_hindi(settings):
    groq = FakeGroq([{"text": "Spotify بند کردو", "language": "persian", "confidence": 0.8},
                     {"text": "Spotify बंद कर दो", "language": "hindi", "confidence": 0.94}])
    heard = LocalModel(settings, groq).transcribe(SPEECH, "Assistant, Chrome, Safari, Notes, Finder, Mail, Maps, Music")
    assert heard.text == "Spotify बंद कर दो" and heard.language == "hi"
    assert [call["language"] for call in groq.calls] == [None, "hi"]
    assert groq.calls[1]["prompt"] == "Assistant, Chrome, Safari, Notes, Finder, Mail"   # a short hint


def test_an_unsure_english_answer_is_kept_unless_hindi_is_clearly_better(settings):
    groq = FakeGroq([{"text": "play lo-fi", "language": "english", "confidence": 0.55},
                     {"text": "play lo-fi", "language": "hindi", "confidence": 0.57}])
    assert LocalModel(settings, groq).transcribe(SPEECH).language == "en"
    groq = FakeGroq([{"text": "band kerdo", "language": "english", "confidence": 0.5},
                     {"text": "बंद कर दो", "language": "hindi", "confidence": 0.9}])
    assert LocalModel(settings, groq).transcribe(SPEECH).text == "बंद कर दो"


def test_hindi_is_asked_for_when_the_last_command_was_hindi(settings):
    groq = FakeGroq([{"text": "क्रोम खोलो", "language": "hindi", "confidence": 0.9}])
    LocalModel(settings, groq).transcribe(SPEECH, likely="hi")
    assert groq.calls[0]["language"] == "hi"
    settings.set("language", "en")                         # the user's own choice wins
    LocalModel(settings, groq).transcribe(SPEECH, likely="hi")
    assert groq.calls[-1]["language"] == "en"


def test_silence_and_invented_sentences_give_no_text(settings):
    groq = FakeGroq([{"text": "Thank you for watching!", "language": "english", "confidence": 0.5}])
    stt = LocalModel(settings, groq)
    assert stt.transcribe(SPEECH).text == ""
    assert stt.transcribe(np.zeros(32000, dtype=np.float32)).text == ""     # not even sent
    assert len(groq.calls) == 2                     # (the unsure answer was asked for twice)


def test_groq_request_and_answer_format():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.read().decode("utf-8", "replace")
        return httpx.Response(200, json={
            "text": " Chrome खोलो ", "language": "Hindi",
            "segments": [{"avg_logprob": -0.105, "no_speech_prob": 0.02}]})

    groq = GroqProvider(transport=httpx.MockTransport(handler))
    heard = groq.transcribe(b"RIFFwav", language="hi", prompt="Assistant, Chrome")
    assert heard == {"text": "Chrome खोलो", "language": "hindi", "confidence": 0.9}
    assert seen["url"].endswith("/audio/transcriptions")
    for part in ("whisper-large-v3", "verbose_json", "Assistant, Chrome", 'name="language"'):
        assert part in seen["body"]


def test_groq_says_when_nobody_spoke():
    def handler(request):
        return httpx.Response(200, json={"text": " you", "language": "english", "segments": [
            {"avg_logprob": -1.4, "no_speech_prob": 0.9}]})

    assert GroqProvider(transport=httpx.MockTransport(handler)).transcribe(b"wav")["text"] == ""


# --- the hint words -----------------------------------------------------------------------

def test_hint_holds_name_custom_words_contacts_facts_and_apps(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir)
    core.settings.set("assistant_name", "Orion")
    core.settings.set("extra_words", "Figma, Rajwada")
    core.settings.set("contacts", "Riya, Aarav")
    core.settings.set("home_city", "Kanpur")
    core.memory.add_fact("My sister Meera lives in Pune")
    hint = understand.hint_words(core)
    words = hint.split(", ")
    assert words[:3] == ["Orion", "Figma", "Rajwada"]              # the user's own words come first
    for expected in ("Riya", "Aarav", "Meera", "Pune", "Kanpur", "Google Chrome", "Spotify"):
        assert expected in words, expected
    assert len(hint) <= understand.HINT_CHARS
    assert "My" not in words                                        # not every capital letter is a name


def test_hint_is_given_to_the_speech_model_with_every_command(data_dir, monkeypatch, tmp_path):
    from assistant.audio.loop import VoiceLoop
    from .test_voice import FakeMic, FakePlayer, FakeSpeaker

    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, reply="Done.")
    core.settings.set("extra_words", "Figma")
    groq = FakeGroq()
    loop = VoiceLoop(core, LocalModel(core.settings, groq), FakeSpeaker(), mic=FakeMic(),
                     player=FakePlayer())
    loop._running = True
    events = []
    core.events.subscribe(events.append)
    loop._handle(SPEECH)
    assert "Figma" in groq.calls[0]["prompt"] and "Assistant" in groq.calls[0]["prompt"]
    heard = next(e for e in events if e["type"] == "heard")
    assert heard["stt"]["engine"] == CLOUD


def test_long_word_lists_are_allowed_and_checked(settings):
    from assistant.settings import SettingsError

    settings.set("extra_words", ", ".join(f"word{n}" for n in range(60)))     # about 500 letters
    with pytest.raises(SettingsError):
        settings.set("contacts", "x" * 601)


# --- what the app shows -----------------------------------------------------------------------

class Runtime:
    """A runtime with a fake speech model, for the server tests."""

    loop = None
    wake = None
    frontend = None

    def __init__(self, core, stt):
        from assistant.audio.respond import Responder

        self.transcriber = stt
        self.responder = Responder(core, None)
        self.applied = 0

    def status(self): return {"loading": False}
    def laptop_play(self): return None
    def wake_status(self): return {"ready": False}
    def apply_audio_settings(self): self.applied += 1


def wav_bytes() -> bytes:
    from assistant.audio.io import to_wav

    return to_wav(SPEECH, 16000)


def test_activity_shows_which_engine_heard_each_command(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, reply="Done.")
    groq = FakeGroq()
    stt = LocalModel(core.settings, groq)
    laptop = browser(core, app=create_app(core, Runtime(core, stt)))
    assert laptop.get("/api/state").json()["speech_to_text"]["label"] == "Groq Whisper large"

    assert laptop.post("/api/audio", content=wav_bytes()).json()["heard"] == "open chrome"
    groq.fail = ProviderError("no internet", "network")
    assert laptop.post("/api/audio", content=wav_bytes()).json()["heard"] == "local words"

    said = [t for t in laptop.get("/api/activity").json()["turns"] if t["role"] == "user"]
    assert [t["meta"]["stt"]["engine"] for t in said] == [CLOUD, LOCAL]
    assert said[0]["meta"]["stt"]["engine_label"] == "Groq Whisper large"
    assert said[1]["meta"]["stt"]["engine_label"] == "Whisper small on this laptop"
    state = laptop.get("/api/state").json()["speech_to_text"]
    assert state["engine"] == LOCAL and "no internet" in state["cloud_error"]


def test_old_databases_get_the_new_column(data_dir):
    import sqlite3

    from cryptography.fernet import Fernet

    from assistant.crypto import Cipher
    from assistant.db import Database

    path = data_dir / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE turns (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                "role TEXT NOT NULL, text TEXT NOT NULL, provider TEXT, device TEXT)")
    old.commit()
    old.close()
    db = Database(path, Cipher(Fernet.generate_key()))
    assert "meta" in {row["name"] for row in db.query("PRAGMA table_info(turns)")}
    db.close()


def test_cleaning_switches_rebuild_the_microphone_cleaner(data_dir):
    core, _ = make_core(data_dir)
    runtime = Runtime(core, LocalModel(core.settings))
    laptop = browser(core, app=create_app(core, runtime))
    assert core.settings.get("noise_suppression") and core.settings.get("auto_gain")
    assert laptop.put("/api/settings", json={"noise_suppression": False}).status_code == 200
    assert laptop.put("/api/settings", json={"auto_gain": False}).status_code == 200
    assert laptop.put("/api/settings", json={"home_city": "Kanpur"}).status_code == 200
    assert runtime.applied == 2


def test_mic_meter(data_dir):
    import time

    from assistant.audio.loop import VoiceLoop
    from .test_voice import FakeMic, FakePlayer, FakeSpeaker, FakeVad, loud, quiet
    from .test_server import pair_phone

    core, _ = make_core(data_dir)

    class WithClone(FakeVad):
        def clone(self): return WithClone()

    loop = VoiceLoop(core, None, FakeSpeaker(), mic=FakeMic(quiet(4) + loud(4)),
                     player=FakePlayer(), vad=WithClone())
    loop._running = True
    runtime = Runtime(core, None)
    runtime.loop = loop
    app = create_app(core, runtime)
    assert browser(core, app=app).post("/api/mic/meter", json={"seconds": 5}).json() == {"seconds": 5.0}
    assert pair_phone(core, app)[0].post("/api/mic/meter", json={}).status_code == 403
    events = []
    core.events.subscribe(events.append)
    import threading
    threading.Timer(0.3, lambda: setattr(loop, "_running", False)).start()
    loop._wait_for_trigger()
    levels = [e for e in events if e["type"] == "mic_level"]
    assert len(levels) >= 3 and levels[0]["level"] < 0.05 and levels[-1]["level"] > 0.5
    assert levels[0]["speech"] < 0.5 <= levels[-1]["speech"]
