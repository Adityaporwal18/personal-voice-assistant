"""Speed: work that starts during the user's pause, live transcripts, stage times, warm models."""

import threading
import time

import numpy as np
import pytest

from assistant.audio.io import FRAME
from assistant.audio.loop import VoiceLoop
from assistant.providers.base import Decision
from assistant.runtime import Runtime
from assistant.server.app import create_app
from assistant.types import Source

from .fakes import call
from .helpers import FakeLaptop, make_core
from .test_server import browser
from .test_voice import FakeMic, FakePlayer, FakeSpeaker, loud, quiet


class SlowMic(FakeMic):
    """Gives one frame every few milliseconds, like a real microphone gives one every 80."""

    def read(self, timeout=0.5):
        time.sleep(0.004)
        return self.frames.pop(0) if self.frames else None


class CountingTranscriber:
    """Writes "open chrome" for a short clip and a longer sentence for a longer one."""

    def __init__(self):
        self.calls = []

    def ready(self):
        return True

    def transcribe(self, audio, hint_words="", language=None, local_only=False, likely=None):
        self.calls.append({"seconds": len(audio) / 16000, "local_only": local_only})
        return ("open chrome and take a screenshot" if len(audio) > 2.4 * 16000
                else "open chrome"), "en"


def speed_loop(data_dir, frames, decide=None, **settings):
    core, providers = make_core(data_dir, decide=decide or call("open_app", app="chrome"))
    for key, value in settings.items():
        core.settings.set(key, value)
    core.settings.set("live_transcript", settings.get("live_transcript", False))
    stt = CountingTranscriber()
    loop = VoiceLoop(core, stt, FakeSpeaker(), mic=SlowMic(frames), player=FakePlayer())
    loop._running = True
    events = []
    core.events.subscribe(events.append)
    return core, providers, loop, stt, events


def finals(stt):
    return [c for c in stt.calls if not c["local_only"]]


def test_work_starts_during_the_pause_and_is_used(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, providers, loop, stt, events = speed_loop(data_dir, quiet(2) + loud(8) + quiet(24))
    audio = loop._record()
    assert loop._ahead is not None                       # it began after 0.3 s of silence
    loop._handle(audio)
    assert laptop.did("open_app") == [("open_app", "Google Chrome")]
    # Speech to text and the AI were each asked exactly once: during the pause.
    assert len(finals(stt)) == 1 and finals(stt)[0]["seconds"] < len(audio) / 16000
    assert providers["claude"].count("pick_action") == 1
    reply = next(e for e in events if e["type"] == "reply")
    assert reply["timing"]["started_in_pause"] is True
    assert reply["timing"]["wait_for_silence"] == pytest.approx(1.5, abs=0.1)
    assert reply["timing"]["early_work"] < 0.3          # it was ready already
    # The action itself ran only after the recording had really ended.
    kinds = [e["type"] for e in events]
    assert kinds.index("action") > kinds.index("heard")


def test_nothing_runs_while_the_user_might_still_be_speaking(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, providers, loop, stt, _ = speed_loop(data_dir, quiet(2) + loud(8) + quiet(24))
    loop._record()
    loop._ahead.done.wait(2)
    assert providers["claude"].count("pick_action") == 1   # the AI was asked ...
    assert laptop.calls == []                              # ... but nothing was done
    assert core.memory.recent_turns() == [] and core.log.recent() == []


def test_work_is_thrown_away_when_the_user_goes_on_talking(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)

    def decide(text):
        if "screenshot" in text:
            return Decision(calls=[call("open_app", app="chrome").calls[0],
                                   call("take_screenshot").calls[0]])
        return call("open_app", app="chrome")

    # "open chrome" ... a pause of 0.8 s ... "and take a screenshot"
    frames = quiet(2) + loud(8) + quiet(10) + loud(14) + quiet(24)
    core, providers, loop, stt, events = speed_loop(data_dir, frames, decide=decide)
    audio = loop._record()
    loop._handle(audio)
    # The whole sentence was acted on, not the first half.
    assert laptop.did("open_app") and laptop.did("screenshot")
    heard = next(e for e in events if e["type"] == "heard")
    assert heard["text"] == "open chrome and take a screenshot"
    assert len(laptop.did("open_app")) == 1               # and the first half did not run twice


def test_a_strangers_voice_stops_the_early_work_before_speech_to_text(data_dir):
    from .test_security import FakeVoice

    core, providers, loop, stt, events = speed_loop(data_dir, quiet(2) + loud(30) + quiet(24))
    core.security.voice = FakeVoice(score=0.05)
    audio = loop._record()
    loop._handle(audio)
    assert stt.calls == []                                # nothing was transcribed, here or in the cloud
    assert providers["claude"].log == []
    assert any(e["type"] == "rejected" for e in events)


def test_early_work_can_be_switched_off(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, providers, loop, stt, events = speed_loop(data_dir, quiet(2) + loud(8) + quiet(24),
                                                    think_ahead=False)
    audio = loop._record()
    assert loop._ahead is None and stt.calls == []
    loop._handle(audio)
    reply = next(e for e in events if e["type"] == "reply")
    assert reply["timing"]["started_in_pause"] is False


def test_think_ahead_leaves_rules_and_waiting_questions_alone(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, providers = make_core(data_dir, decide=call("close_app", app="chrome"))
    source = Source()
    for said in ("stop", "mat bolo", "switch to free mode", "no, I meant Chrome"):
        assert core.brain.think_ahead(said, source) is False
    assert providers["claude"].log == []
    core.brain.handle("close chrome")                      # now a yes/no question is waiting
    assert core.brain.think_ahead("yes", source) is False
    assert providers["claude"].count("pick_action") == 1


def test_an_early_answer_for_other_words_is_not_used(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)

    def decide(text):
        return call("open_app", app="notes") if "notes" in text else call("open_app", app="chrome")

    core, providers = make_core(data_dir, decide=decide)
    assert core.brain.think_ahead("open chrome", Source()) is True
    core.brain.handle("open notes")
    assert laptop.did("open_app") == [("open_app", "Notes")]
    assert providers["claude"].count("pick_action") == 2


def test_an_early_text_answer_is_spoken(data_dir):
    core, providers = make_core(data_dir, decide=Decision(text="Paris is the capital."))
    core.brain.think_ahead("capital of France", Source())
    spoken = []
    reply = core.brain.handle("capital of France", on_text=spoken.append)
    assert reply.text == "Paris is the capital." and "".join(spoken) == reply.text
    assert providers["claude"].count("pick_action") == 1


def test_words_are_shown_while_the_user_is_still_speaking(data_dir):
    core, providers, loop, stt, events = speed_loop(
        data_dir, quiet(2) + loud(400) + quiet(24), live_transcript=True, think_ahead=False)
    loop._record()
    time.sleep(0.1)
    partial = [e for e in events if e["type"] == "partial"]
    assert partial and partial[0]["text"] in ("open chrome", "open chrome and take a screenshot")
    assert all(c["local_only"] for c in stt.calls)        # the preview never uses the cloud


def test_stage_times_are_kept_for_the_activity_screen(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, providers, loop, stt, events = speed_loop(data_dir, quiet(2) + loud(8) + quiet(24))
    loop._handle(loop._record())
    turns = browser(core, app=create_app(core)).get("/api/activity").json()["turns"]
    timing = turns[-1]["meta"]["timing"]
    assert turns[-1]["role"] == "assistant"
    for stage in ("wait_for_silence", "early_work", "first_text", "first_sound", "total",
                  "after_speech"):
        assert stage in timing, stage
    assert timing["after_speech"] == pytest.approx(
        timing["wait_for_silence"] + timing["first_sound"], abs=0.02)


# --- warm models -------------------------------------------------------------------------------

class Model:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def ready(self): return True
    def synth(self, text): self.log.append(("voice", text))
    def transcribe(self, audio, hint_words="", **options): self.log.append(("speech", options))
    def preload(self): self.log.append(("offline model",))


def test_every_model_is_run_once_at_start(data_dir):
    core, providers = make_core(data_dir)
    runtime = Runtime(core)
    log = []
    runtime.speaker = Model(log, "voice")
    runtime.transcriber = Model(log, "speech")
    providers["ollama"].preload = lambda: log.append(("offline model",))
    runtime.warm_up()
    assert ("voice", "Ready.") in log and ("voice", "ठीक है।") in log      # both voices
    assert ("speech", {"local_only": True}) in log
    assert runtime.status()["warm"] is True
    # In Auto mode with a cloud service ready, the offline model is not read into memory.
    assert ("offline model",) not in log


@pytest.mark.parametrize("mode, private, expected", [("offline", False, True), ("auto", True, True),
                                                     ("auto", False, False), ("free", False, False)])
def test_the_offline_model_is_preloaded_only_when_it_will_answer(data_dir, mode, private, expected):
    core, providers = make_core(data_dir, mode=mode)
    core.settings.set("private_mode", private)
    runtime = Runtime(core)
    log = []
    providers["ollama"].preload = lambda: log.append("offline model")
    runtime.warm_up()
    assert (log == ["offline model"]) is expected
    # In that case the model also reads its instructions once, ahead of the first command.
    assert (providers["ollama"].count("pick_action") == 1) is expected
    assert runtime.status()["offline_warm"] is expected


def test_a_model_that_fails_to_warm_up_does_not_stop_the_start(data_dir):
    core, _ = make_core(data_dir)
    runtime = Runtime(core)

    class Broken:
        def ready(self): return True
        def synth(self, text): raise RuntimeError("no sound device")

    runtime.speaker = Broken()
    runtime.warm_up()
    assert runtime.warm is True


def test_a_long_first_sentence_starts_with_a_short_part():
    from assistant import language

    parts = []
    splitter = language.SentenceSplitter(parts.append)
    splitter.feed("Battery is at 76 percent, on battery. The charger is not plugged in, by the way.")
    splitter.flush()
    assert parts == ["Battery is at 76 percent,", "on battery.",
                     "The charger is not plugged in, by the way."]     # only the first is split
    parts.clear()
    splitter = language.SentenceSplitter(parts.append)
    splitter.feed("Opened Google Chrome. ")
    splitter.feed("Yes, it is open.")
    splitter.flush()
    assert parts == ["Opened Google Chrome.", "Yes, it is open."]      # short ones stay whole


def test_a_sentence_spoken_before_is_ready_at_once(settings):
    from assistant.audio.tts import Speaker

    class Kokoro:
        made = 0
        class tokenizer:
            vocab = set("abcdefghijklmnopqrstuvwxyz .")
        def create(self, phonemes, voice, speed, lang, is_phonemes):
            Kokoro.made += 1
            return np.ones(2400, dtype=np.float32), 24000

    speaker = Speaker(settings)
    speaker._kokoro = Kokoro()
    speaker._phonemes = lambda text, lang: text.lower()
    first = speaker.synth("Opened Google Chrome.")
    again = speaker.synth("Opened Google Chrome.")
    assert Kokoro.made == 1 and again[0] is first[0]
    settings.set("voice_speed", 1.2)                       # another speed is another sound
    speaker.synth("Opened Google Chrome.")
    assert Kokoro.made == 2
    for n in range(80):                                    # the store does not grow without end
        speaker.synth(f"Sentence number {n}.")
    assert len(speaker._ready) <= 60


def test_the_first_sentence_of_an_early_answer_is_made_during_the_pause(data_dir):
    core, providers, loop, stt, events = speed_loop(
        data_dir, quiet(2) + loud(8) + quiet(24),
        decide=Decision(text="Paris is the capital of France. It is on the Seine."))
    audio = loop._record()
    loop._ahead.done.wait(2)
    assert loop.speaker.said == ["Paris is the capital of France."]     # made, not yet played
    assert loop.player.played == [] or len(loop.player.played) <= 1     # (only the wake sound)
    loop._handle(audio)
    assert "It is on the Seine." in loop.speaker.said


def test_times_are_written_the_way_they_are_spoken():
    from datetime import datetime, timedelta

    from assistant.scheduler import describe_time, describe_time_hi

    today = datetime.now().replace(hour=18, minute=0, second=0, microsecond=0)
    assert describe_time(today.timestamp()) == "today at 6 PM"
    assert describe_time_hi(today.timestamp()) == "आज शाम 6 बजे"
    morning = (today + timedelta(days=1)).replace(hour=7, minute=30)
    assert describe_time(morning.timestamp()) == "tomorrow at 7:30 AM"
    assert describe_time_hi(morning.timestamp()) == "कल सुबह 7 बजकर 30 मिनट पर"
    assert describe_time(today.replace(hour=0, minute=5).timestamp()) == "today at 12:05 AM"
    assert describe_time_hi(today.replace(hour=22).timestamp()) == "आज रात 10 बजे"


def test_the_compact_voice_model_is_used_unless_the_full_one_is_asked_for(monkeypatch, tmp_path):
    from assistant.audio import models

    monkeypatch.setenv("ASSISTANT_MODELS_DIR", str(tmp_path))
    (tmp_path / "kokoro").mkdir()
    full = tmp_path / "kokoro" / "kokoro-v1.0.onnx"
    compact = tmp_path / "kokoro" / "kokoro-v1.0.int8.onnx"
    full.write_bytes(b"x")
    assert models.kokoro_model() == full                  # only the old download is there
    compact.write_bytes(b"x")
    assert models.kokoro_model() == compact
    monkeypatch.setenv("KOKORO_MODEL", "full")
    assert models.kokoro_model() == full
