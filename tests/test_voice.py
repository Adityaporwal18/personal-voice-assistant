"""The voice loop: recording, sentence streaming, speaking and the stop command.

These tests use a fake microphone and fake speakers. The last test is marked
"slow": it runs the real speech and voice models if they are downloaded.
"""

import threading
import time

import numpy as np
import pytest

from assistant import language
from assistant.audio import models
from assistant.audio.io import FRAME, decode, resample, to_wav
from assistant.audio.loop import VoiceLoop
from assistant.audio.tts import SpeechQueue, clean
from assistant.audio.vad import Endpointer
from assistant.providers.base import Decision

from .fakes import call
from .helpers import FakeLaptop, make_core


def quiet(n=1):
    return [np.full(FRAME, 20, dtype=np.int16) for _ in range(n)]


def loud(n=1):
    wave = (np.sin(np.arange(FRAME) / 5.0) * 6000).astype(np.int16)
    return [wave.copy() for _ in range(n)]


class FakeMic:
    def __init__(self, frames=()):
        self.frames = list(frames)

    def start(self): pass
    def stop(self): pass
    def drain(self): pass

    def read(self, timeout=0.5):
        if self.frames:
            return self.frames.pop(0)
        time.sleep(0.005)
        return None


class FakePlayer:
    def __init__(self, seconds_per_sound=0.0):
        self.played = []
        self.stopped = False
        self._delay = seconds_per_sound

    def play(self, samples, rate):
        self.played.append(len(samples))
        time.sleep(self._delay)
        return True

    def stop(self):
        self.stopped = True


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def synth(self, text):
        self.said.append(text)
        return np.ones(100, dtype=np.float32), 24000


class FakeTranscriber:
    def __init__(self, text):
        self.text = text

    def transcribe(self, audio, hint_words=""):
        return self.text, "en"


def make_loop(data_dir, heard="open chrome", decide=None, reply="Chrome is open.", mic=None,
              player=None):
    core, providers = make_core(data_dir, decide=decide, reply=reply)
    loop = VoiceLoop(core, FakeTranscriber(heard), FakeSpeaker(),
                     mic=mic or FakeMic(), player=player or FakePlayer())
    loop._running = True      # as if start() was called, but without the thread
    events = []
    core.events.subscribe(events.append)
    return core, loop, events


# --- finding the end of speech -------------------------------------------------

def test_recording_stops_after_a_pause():
    endpointer = Endpointer(noise=50)
    results = [endpointer.feed(f) for f in quiet(3) + loud(10) + quiet(12)]
    assert results[0] == "wait" and "speech" in results and results[-1] == "done"
    # The recording keeps the speech and a little quiet before it.
    assert 10 * FRAME <= len(endpointer.audio()) <= 30 * FRAME


def test_recording_gives_up_when_nobody_speaks():
    endpointer = Endpointer(noise=50, start_timeout=1.0)
    results = [endpointer.feed(f) for f in quiet(15)]
    assert results[-1] == "timeout"


def test_recording_has_a_maximum_length():
    endpointer = Endpointer(noise=50, max_seconds=2.0)
    results = [endpointer.feed(f) for f in loud(30)]
    assert "done" in results


def test_one_loud_click_does_not_start_recording():
    endpointer = Endpointer(noise=50, start_timeout=1.0)
    results = [endpointer.feed(f) for f in quiet(2) + loud(1) + quiet(12)]
    assert "speech" not in results


# --- sentences and text clean-up --------------------------------------------------

def test_sentences_are_handed_out_as_they_complete():
    sentences = []
    splitter = language.SentenceSplitter(sentences.append)
    for piece in ["Chrome is ", "open. The vol", "ume is 50", " percent"]:
        splitter.feed(piece)
    assert sentences == ["Chrome is open."]           # spoken before the reply is finished
    splitter.flush()
    assert sentences == ["Chrome is open.", "The volume is 50 percent"]


def test_hindi_sentences_split_on_the_danda():
    sentences = []
    splitter = language.SentenceSplitter(sentences.append)
    splitter.feed("क्रोम खुल गया है। और कुछ?")
    splitter.flush()
    assert sentences == ["क्रोम खुल गया है।", "और कुछ?"]


def test_voice_text_is_cleaned():
    assert clean("**Done!** See https://example.com/x `now` 😀") == "Done! See link now"


def test_language_helpers():
    assert language.detect("Chrome khol do") == "hi"
    assert language.detect("आज का weather क्या है") == "hi"
    assert language.detect("what do I need to do today") == "en"
    assert language.voice_lang("Chrome खोल दिया") == "hi"
    assert language.voice_lang("Chrome is open") == "en"


def test_speech_queue_speaks_in_order_and_can_be_cancelled():
    speaker, played = FakeSpeaker(), []
    speech = SpeechQueue(speaker, lambda samples, rate: played.append(len(samples)))
    speech.say("One.")
    speech.say("Two.")
    speech.close()
    speech.wait()
    assert speaker.said == ["One.", "Two."] and len(played) == 2

    slow = SpeechQueue(FakeSpeaker(), lambda samples, rate: time.sleep(0.05))
    for n in range(20):
        slow.say(f"Sentence {n}.")
    slow.cancel()
    slow.wait()
    assert len(slow._speaker.said) < 20


def test_wav_round_trip():
    samples = np.sin(np.arange(24000) / 10).astype(np.float32) * 0.5
    data = to_wav(samples, 24000)
    assert data[:4] == b"RIFF"
    back = decode(data)                         # decoded to 16 kHz
    assert abs(len(back) - 16000) < 400
    assert len(resample(samples, 24000)) == 16000


# --- the loop -----------------------------------------------------------------------

def test_a_spoken_command_runs_and_is_spoken_back(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, loop, events = make_loop(data_dir, heard="open chrome",
                                   decide=call("open_app", app="chrome"))
    loop._handle(np.zeros(16000, dtype=np.float32))

    assert laptop.did("open_app") == [("open_app", "Google Chrome")]
    assert loop.speaker.said == ["Chrome is open."]
    kinds = [e["type"] for e in events]
    assert kinds.index("heard") < kinds.index("action") < kinds.index("reply")
    reply = next(e for e in events if e["type"] == "reply")
    assert reply["text"] == "Chrome is open." and reply["provider"] == "claude"
    assert {"speech_to_text", "first_sound", "total"} <= set(reply["timing"])


def test_recording_from_the_microphone(data_dir):
    mic = FakeMic(quiet(2) + loud(8) + quiet(14))
    core, loop, events = make_loop(data_dir, mic=mic)
    audio = loop._record()
    assert audio is not None and audio.dtype == np.float32 and len(audio) > 8 * FRAME
    assert any(e["type"] == "level" for e in events)
    assert len(loop.player.played) == 1          # the wake sound


def test_silence_after_the_wake_phrase_goes_back_to_idle(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(80)))
    assert loop._record() is None


def test_empty_transcript_is_ignored(data_dir):
    core, loop, events = make_loop(data_dir, heard="")
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert not any(e["type"] in ("heard", "reply") for e in events)


def test_stop_cuts_the_reply_off(data_dir):
    long_reply = " ".join(f"This is sentence number {n}." for n in range(30))
    player = FakePlayer(seconds_per_sound=0.05)
    core, loop, events = make_loop(data_dir, heard="tell me a story",
                                   decide=Decision(text=long_reply), player=player)
    threading.Timer(0.2, loop.stop_speaking).start()
    started = time.time()
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert time.time() - started < 1.2           # 30 sentences would take 1.5 seconds
    assert len(player.played) < 30 and player.stopped
    assert any(e["type"] == "stopped" for e in events)


def test_a_question_makes_the_loop_listen_again(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, loop, _ = make_loop(data_dir, heard="close chrome",
                              decide=call("close_app", app="chrome"))
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._follow_up is True               # no wake phrase needed for the yes/no
    assert "yes or no" in " ".join(loop.speaker.said)


def test_a_strangers_voice_stops_before_speech_to_text(data_dir):
    core, loop, events = make_loop(data_dir, heard="open chrome",
                                   decide=call("open_app", app="chrome"))

    class StrangerVoice:
        def enrolled(self): return True
        def score(self, audio): return 0.05

    core.security.voice = StrangerVoice()
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert any(e["type"] == "rejected" for e in events)
    assert not any(e["type"] == "heard" for e in events)
    assert core.log.recent()[0]["status"] == "blocked"


# --- the real models (only when downloaded) ----------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not (models.status()["Speech (Whisper)"] and models.status()["Voice (Kokoro)"]),
                    reason="speech models are not downloaded")
def test_real_voice_round_trip(settings):
    from assistant import hardware
    from assistant.audio.stt import Transcriber
    from assistant.audio.tts import Speaker

    speaker = Speaker(settings)
    speaker.load()
    transcriber = Transcriber(hardware.recommend(hardware.detect()), settings)
    transcriber.load()

    samples, rate = speaker.synth("Open Chrome and set the volume to fifty.")
    assert len(samples) > rate                   # more than a second of sound
    text, lang = transcriber.transcribe(resample(samples, rate))
    assert lang == "en" and "chrome" in text.lower() and "volume" in text.lower()

    samples, rate = speaker.synth("मुझे छह बजे मम्मी को call करने की याद दिलाना।")
    text, lang = transcriber.transcribe(resample(samples, rate))
    assert lang == "hi" and "याद" in text

    assert transcriber.transcribe(np.zeros(32000, dtype=np.float32))[0] == ""
