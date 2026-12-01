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
from assistant.audio.vad import Endpointer, EnergyVad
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
    endpointer = Endpointer(EnergyVad(50), silence_after=0.9)
    results = [endpointer.feed(f) for f in quiet(3) + loud(10) + quiet(12)]
    assert results[0] == "wait" and "speech" in results and results[-1] == "done"
    # The recording keeps the speech and a little quiet before it.
    assert 10 * FRAME <= len(endpointer.audio()) <= 30 * FRAME


def test_recording_gives_up_when_nobody_speaks():
    endpointer = Endpointer(EnergyVad(50), start_timeout=1.0)
    results = [endpointer.feed(f) for f in quiet(15)]
    assert results[-1] == "timeout"


def test_recording_has_a_maximum_length():
    endpointer = Endpointer(EnergyVad(50), max_seconds=2.0)
    results = [endpointer.feed(f) for f in loud(30)]
    assert "done" in results


def test_one_loud_click_does_not_start_recording():
    endpointer = Endpointer(EnergyVad(50), start_timeout=1.0)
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
    assert loop.speaker.said == ["Opened Google Chrome."]
    kinds = [e["type"] for e in events]
    assert kinds.index("heard") < kinds.index("action") < kinds.index("reply")
    reply = next(e for e in events if e["type"] == "reply")
    assert reply["text"] == "Opened Google Chrome." and reply["provider"] == "claude"
    assert {"speech_to_text", "first_sound", "total"} <= set(reply["timing"])


def test_recording_from_the_microphone(data_dir):
    mic = FakeMic(quiet(2) + loud(8) + quiet(22))
    core, loop, events = make_loop(data_dir, mic=mic)
    audio = loop._record()
    assert audio is not None and audio.dtype == np.float32 and len(audio) > 8 * FRAME
    assert any(e["type"] == "level" for e in events)
    assert any(e["type"] == "wake" for e in events)      # the app plays the wake sound


def test_silence_after_the_wake_phrase_goes_back_to_idle(data_dir):
    player = FakePlayer()
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(110)), player=player)
    assert loop._record() is None
    time.sleep(0.05)
    assert len(player.played) == 1               # the wake sound, and nothing after it


def test_the_idle_sound_plays_only_when_switched_on(data_dir):
    player = FakePlayer()
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(110)), player=player)
    core.settings.set("sound_idle", True)
    assert loop._record() is None
    time.sleep(0.05)
    assert len(player.played) == 2               # the wake sound, then the soft "I stopped" sound

    player = FakePlayer()
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(110)), player=player)
    core.settings.set("sound_wake", False)
    core.settings.set("sound_idle", False)
    assert loop._record() is None
    time.sleep(0.05)
    assert player.played == []                   # both sounds off: silence


# --- the three waiting times -----------------------------------------------------------

def seconds(frames) -> float:
    return len(frames) * FRAME / 16000


def test_it_waits_eight_seconds_for_the_first_word(data_dir):
    # The user starts speaking 7.5 seconds after the wake phrase: still heard.
    late = quiet(94) + loud(8) + quiet(22)
    assert 7.4 < seconds(quiet(94)) < 8.0
    core, loop, _ = make_loop(data_dir, mic=FakeMic(late))
    assert loop._record() is not None
    # After 8 seconds of nothing, it gives up.
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(102) + loud(8) + quiet(22)))
    assert loop._record() is None


def test_a_short_pause_does_not_end_the_command(data_dir):
    # Speech, a pause of 1.2 seconds, more speech, then a real stop.
    pause = quiet(15)
    assert 1.1 < seconds(pause) < 1.5
    mic = FakeMic(quiet(2) + loud(6) + pause + loud(6) + quiet(22))
    core, loop, _ = make_loop(data_dir, mic=mic)
    audio = loop._record()
    assert len(audio) >= (6 + 15 + 6) * FRAME     # both halves are in one recording
    assert len(mic.frames) <= 3                   # and it ended about 1.5 seconds after the last word


def test_the_waiting_times_come_from_settings(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(45) + loud(8) + quiet(30)))
    core.settings.set("listen_start_s", 3.0)
    assert loop._record() is None                 # 3.6 seconds of quiet is now too long

    mic = FakeMic(quiet(2) + loud(6) + quiet(10) + loud(6) + quiet(30))
    core, loop, _ = make_loop(data_dir, mic=mic)
    core.settings.set("end_silence_s", 0.6)
    audio = loop._record()
    assert len(audio) < (2 + 6 + 10) * FRAME      # the 0.8 second pause ended it


@pytest.mark.parametrize("key, bad", [("listen_start_s", 1.0), ("listen_start_s", 60),
                                      ("end_silence_s", 0.1), ("followup_s", -1),
                                      ("followup_s", 99)])
def test_waiting_times_have_limits(settings, key, bad):
    from assistant.settings import SettingsError

    with pytest.raises(SettingsError):
        settings.set(key, bad)


def test_after_a_reply_it_keeps_listening_for_a_follow_up(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    player = FakePlayer()
    mic = FakeMic()
    core, loop, events = make_loop(data_dir, heard="open chrome", mic=mic, player=player,
                                   decide=call("open_app", app="chrome"))
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._follow_up == 6.0
    assert loop._wait_for_trigger() == "follow"   # no wake phrase needed

    # The follow-up is spoken four seconds later: recorded, with no wake sound.
    events.clear()
    before = len(player.played)
    mic.frames = quiet(50) + loud(8) + quiet(22)
    assert loop._record(follow_up=loop._follow_up) is not None
    assert not any(e["type"] == "wake" for e in events) and len(player.played) == before


def test_follow_up_listening_ends_quietly(data_dir):
    player = FakePlayer()
    core, loop, events = make_loop(data_dir, mic=FakeMic(quiet(90)), player=player)
    assert loop._record(follow_up=6.0) is None    # six seconds of nothing
    assert player.played == []                    # no sound: the user did not ask for anything
    assert len(loop.mic.frames) > 10              # and it did not wait the full eight seconds


def test_follow_up_can_be_switched_off(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, loop, _ = make_loop(data_dir, heard="open chrome",
                              decide=call("open_app", app="chrome"))
    core.settings.set("followup_s", 0.0)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._follow_up == 0.0


def test_no_follow_up_after_the_reply_was_stopped(data_dir):
    long_reply = " ".join(f"This is sentence number {n}." for n in range(30))
    core, loop, _ = make_loop(data_dir, heard="tell me a story",
                              decide=Decision(text=long_reply),
                              player=FakePlayer(seconds_per_sound=0.05))
    threading.Timer(0.2, loop.stop_speaking).start()
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._follow_up == 0.0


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
    assert loop._follow_up >= 8.0                # no wake phrase needed for the yes/no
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


# --- wake phrase and push-to-talk ----------------------------------------------------

class FakeWake:
    """Says "wake" on the first loud frame, and "stop" when asked to listen for stop."""

    def __init__(self, stop_after_frames=None):
        self.sensitivity = 0.5
        self.fed = 0
        self._stop_after = stop_after_frames

    def feed(self, frame, stop_only=False):
        self.fed += 1
        if stop_only:
            return "stop" if self._stop_after is not None and self.fed >= self._stop_after else None
        return "wake" if np.abs(frame).max() > 1000 else None


def test_wake_phrase_starts_listening(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(5) + loud(1)))
    loop.wake = FakeWake()
    assert loop._wait_for_trigger() == "wake"


def test_wake_phrase_can_be_switched_off(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(3) + loud(3)))
    loop.wake = FakeWake()
    core.settings.set("wake_enabled", False)
    threading.Timer(0.15, lambda: setattr(loop, "_running", False)).start()
    assert loop._wait_for_trigger() is None and loop.wake.fed == 0


def test_push_to_talk_works_without_the_wake_phrase(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(50)))
    loop.push_to_talk()
    assert loop._wait_for_trigger() == "talk"


def test_silent_room_does_not_run_the_spotter(data_dir):
    core, loop, _ = make_loop(data_dir, mic=FakeMic(quiet(60)))
    loop.wake = FakeWake()
    loop._noise = 30.0
    threading.Timer(0.3, lambda: setattr(loop, "_running", False)).start()
    loop._wait_for_trigger()
    assert loop.wake.fed <= 13


def test_a_blocked_microphone_is_noticed(data_dir):
    zeros = [np.zeros(FRAME, dtype=np.int16) for _ in range(70)]
    core, loop, events = make_loop(data_dir, mic=FakeMic(zeros + quiet(3)))
    threading.Timer(0.4, lambda: setattr(loop, "_running", False)).start()
    loop._wait_for_trigger()
    states = [e["silent"] for e in events if e["type"] == "microphone"]
    assert states == [True, False]              # blocked, then sound came back


def test_saying_the_name_and_stop_cuts_the_reply_off(data_dir):
    long_reply = " ".join(f"This is sentence number {n}." for n in range(30))
    player = FakePlayer(seconds_per_sound=0.05)
    core, loop, events = make_loop(data_dir, heard="tell me a story",
                                   decide=Decision(text=long_reply), player=player,
                                   mic=FakeMic(quiet(200)))
    loop.wake = FakeWake(stop_after_frames=3)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) < 30
    assert any(e["type"] == "stopped" for e in events)


# --- the real models (only when downloaded) ----------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not (models.status()["Wake phrase (Vosk)"] and models.status()["Voice (Kokoro)"]),
                    reason="speech models are not downloaded")
def test_real_wake_phrase(settings):
    """The keyword spotter alone, with no speech model for a second check."""
    from assistant.audio.tts import Speaker
    from assistant.audio.wake import WakeListener

    speaker = Speaker(settings)
    speaker.load()
    wake = WakeListener("Assistant")
    wake.load()

    def hear(text, stop_only=False):
        samples, rate = speaker.synth(text)
        audio = np.concatenate([np.zeros(4800, np.float32), resample(samples, rate),
                                np.zeros(14000, np.float32)])
        pcm = (audio * 32767).astype(np.int16)
        wake.reset()
        found = [wake.feed(pcm[i:i + FRAME], stop_only) for i in range(0, len(pcm) - FRAME, FRAME)]
        return [f for f in found if f]

    assert hear("Hey assistant.") == ["wake"]
    assert hear("Open Chrome and play some music please.") == []
    assert hear("Assistant stop.", stop_only=True) == ["stop"]
    assert hear("The weather today is sunny.", stop_only=True) == []

    # A new name needs no training, and the default phrase keeps working.
    assert wake.set_name("Orion") == []
    assert hear("Hey Orion.") == ["wake"]
    assert hear("Hey assistant.") == ["wake"]
    assert wake.set_name("Xqzvbk") == ["xqzvbk"]         # not a word it knows
    assert hear("Hey assistant.") == ["wake"]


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


# --- be quiet when the user talks, or says so -------------------------------------------

class FakeFrontEnd:
    echo = True
    likeness = 0.0        # how much the microphone sound follows the speakers

    def echo_likeness(self):
        return self.likeness


class FakeVad:
    """Calls a frame speech when it is loud (the fake microphone has no real voices)."""

    def feed(self, frame):
        return 0.95 if np.abs(frame).max() > 200 else 0.02

    def reset(self): pass


class MicWhileSpeaking(FakeMic):
    """Gives its frames only while the assistant is speaking, one every 10 ms.

    (A real microphone gives sound at its own pace. A fake one that hands out
    everything at once would be empty before the reply has even started.)
    """

    core = None

    def read(self, timeout=0.5):
        time.sleep(0.01)
        if self.core is not None and self.core.state != "speaking":
            return None
        return self.frames.pop(0) if self.frames else None


def barge_loop(data_dir, mic_frames, reply=None, seconds_per_sound=0.05, **options):
    reply = reply or " ".join(f"This is sentence number {n}." for n in range(30))
    mic = MicWhileSpeaking(mic_frames)
    mic.frontend = FakeFrontEnd()
    player = FakePlayer(seconds_per_sound=seconds_per_sound)
    core, loop, events = make_loop(data_dir, heard="tell me a story", mic=mic, player=player,
                                   decide=Decision(text=reply), **options)
    mic.core = core
    loop.vad = FakeVad()
    return core, loop, events, player


def test_speaking_over_the_assistant_stops_it_at_once(data_dir):
    # The reply would take 1.5 seconds. The user starts to talk after about 0.2 seconds.
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(5) + quiet(3))
    started = time.time()
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert time.time() - started < 1.0 and player.stopped and len(player.played) < 30
    assert any(e["type"] == "interrupted" for e in events)
    # It now listens, and the user's first words are already in the recording.
    assert loop._follow_up > 0 and loop._wait_for_trigger() == "follow"
    loop.mic = FakeMic(loud(5) + quiet(25))
    audio = loop._record(follow_up=loop._follow_up)
    assert audio is not None and len(audio) >= (3 + 5) * FRAME
    assert loop._interruption is None


def test_leftover_echo_of_its_own_voice_does_not_interrupt(data_dir):
    """Sound that rises and falls like the speakers is the assistant itself."""
    core, loop, events, player = barge_loop(data_dir, quiet(2) + loud(30),
                                            reply="One. Two. Three.")
    loop.mic.frontend.likeness = 0.8
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped


def test_a_quiet_far_away_sound_does_not_interrupt(data_dir):
    faint = [(np.sin(np.arange(FRAME) / 5.0) * 300).astype(np.int16) for _ in range(30)]
    core, loop, events, player = barge_loop(data_dir, quiet(2) + faint,
                                            reply="One. Two. Three.")
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped


def test_one_noisy_frame_does_not_interrupt(data_dir):
    noise = quiet(3) + loud(1) + quiet(3) + loud(2) + quiet(40)     # a click, a cough
    core, loop, events, player = barge_loop(data_dir, noise, reply="One. Two. Three.")
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped
    assert not any(e["type"] == "interrupted" for e in events)


def test_no_barge_in_without_echo_cancellation(data_dir):
    """Without the echo canceller the assistant would hear itself, so it does not try."""
    core, loop, events, player = barge_loop(data_dir, quiet(2) + loud(30),
                                            reply="One. Two. Three.")
    loop.mic.frontend = None
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped

    core, loop, events, player = barge_loop(data_dir, quiet(2) + loud(30),
                                            reply="One. Two. Three.")
    core.settings.set("barge_in", False)                            # or when switched off
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped


def test_a_typed_commands_spoken_reply_can_be_interrupted_too(data_dir):
    core, loop, events, player = barge_loop(data_dir, quiet(2) + loud(5))
    core.set_state("speaking", "laptop")              # as while a typed command is answered
    assert loop._wait_for_trigger() == "follow" and player.stopped


def test_a_reply_playing_on_a_phone_is_not_interrupted_by_the_laptop_microphone(data_dir):
    core, loop, events, player = barge_loop(data_dir, quiet(2) + loud(6) + quiet(2))
    core.set_state("speaking", "phone-1")
    threading.Timer(0.3, lambda: setattr(loop, "_running", False)).start()
    assert loop._wait_for_trigger() is None and not player.stopped


@pytest.mark.parametrize("words", ["stop", "Stop.", "quiet", "be quiet", "chup", "Chup!", "bas",
                                   "bas karo", "ruk jao", "Ruk jao.", "चुप", "बस", "रुक जाओ",
                                   "Assistant stop", "hey assistant, stop please", "ruko"])
def test_stop_words(words):
    assert language.is_stop_command(words, "Assistant")


@pytest.mark.parametrize("words", ["stop the timer", "open chrome", "bas ek kaam karo aur batao",
                                   "quiet music chalao", "", "what does chup mean in hindi"])
def test_not_stop_words(words):
    assert not language.is_stop_command(words, "Assistant")


def test_a_spoken_stop_word_is_not_sent_to_the_ai(data_dir):
    core, loop, events = make_loop(data_dir, heard="chup")
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.speaker.said == [] and loop._follow_up == 0.0
    assert any(e["type"] == "stopped" for e in events)
    assert not any(e["type"] in ("heard", "reply") for e in events)
    assert core.memory.recent_turns() == []


def test_stop_word_cancels_a_waiting_question(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, loop, _ = make_loop(data_dir, heard="close chrome",
                              decide=call("close_app", app="chrome"))
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert core.brain.pending() is not None
    loop.transcriber.text = "bas"
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert core.brain.pending() is None and laptop.did("quit_app") == []


# --- silent mode ---------------------------------------------------------------------------

@pytest.mark.parametrize("words, expected", [
    ("don't talk", True), ("Do not talk.", True), ("silent mode", True), ("mat bolo", True),
    ("Mat bolo please", True), ("मत बोलो", True), ("silent mode on karo", True),
    ("you can talk", False), ("You can talk now.", False), ("silent mode off", False),
    ("ab bolo", False), ("bol sakte ho", False), ("अब बोलो", False),
    ("open chrome", None), ("what is silent mode and how does it work exactly please", None),
    ("bolo", None),          # a bare "bolo" only counts while silent (next test)
])
def test_silent_mode_phrases(words, expected):
    assert language.silent_request(words, silent_now=False) is expected


def test_bare_bolo_ends_silent_mode_only_when_silent():
    assert language.silent_request("bolo", silent_now=True) is False
    assert language.silent_request("बोलो", silent_now=True) is False
    assert language.silent_request("bolo", silent_now=False) is None


@pytest.mark.parametrize("mode", ["auto", "free"])
def test_silent_mode_by_voice(data_dir, mode):
    core, loop, events = make_loop(data_dir, heard="mat bolo")
    core.settings.set("ai_mode", mode)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert core.settings.get("silent_mode") is True
    assert loop.speaker.said == []                         # the answer itself is text only
    reply = next(e for e in events if e["type"] == "reply")
    assert "साइलेंट मोड" in reply["text"] and reply["actions"][0]["action"] == "set_silent_mode"
    assert any(e["type"] == "settings" and e["silent"] is True for e in events)
    assert core.log.recent()[0]["action"] == "set_silent_mode"      # it went through the gate

    # Other commands are now answered in text only.
    loop.transcriber.text = "what is the capital of France"
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.speaker.said == []

    # "You can talk" switches the voice back on, and that answer is spoken.
    loop.transcriber.text = "you can talk"
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert core.settings.get("silent_mode") is False
    assert loop.speaker.said == ["I am speaking again."]
    assert all(p.count("pick_action") == 1 for p in core.router.providers.values()
               if p.name == ("claude" if mode == "auto" else "gemini"))


def test_silent_mode_from_the_settings_switch(data_dir):
    from assistant.server.app import create_app
    from .test_server import browser

    core, loop, events = make_loop(data_dir)
    laptop = browser(core, app=create_app(core))
    assert laptop.put("/api/settings", json={"silent_mode": True}).status_code == 200
    assert laptop.get("/api/state").json()["silent_mode"] is True
    assert any(e["type"] == "settings" and e["silent"] is True for e in events)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.speaker.said == []


def test_typed_stop_word_stops_the_voice(data_dir):
    from assistant.server.app import create_app
    from .test_server import browser

    core, loop, events = make_loop(data_dir)
    laptop = browser(core, app=create_app(core))
    assert laptop.post("/api/command", json={"text": "chup"}).json() == {"text": "", "stopped": True}
    assert all(p.log == [] for p in core.router.providers.values())


# --- only a voice near the laptop counts ------------------------------------------------

def voice(amplitude, n=1):
    wave = (np.sin(np.arange(FRAME) / 5.0) * amplitude).astype(np.int16)
    return [wave.copy() for _ in range(n)]


class SpeechEverywhere:
    """A voice detector that calls every frame above a whisper "speech" (a video is playing)."""

    def feed(self, frame):
        return 0.9 if np.abs(frame).max() > 100 else 0.0

    def reset(self): pass


def test_a_video_in_the_room_does_not_keep_the_recording_going():
    """The user speaks, then stops. A quieter voice from a video goes on and on."""
    endpointer = Endpointer(SpeechEverywhere(), silence_after=1.5)
    frames = quiet(3) + voice(6000, 12) + voice(900, 60)       # the video is 15% as loud
    results = [endpointer.feed(f) for f in frames]
    assert "done" in results
    ended = results.index("done")
    assert 3 + 12 + 17 <= ended <= 3 + 12 + 21                 # about 1.5 seconds after the user
    assert endpointer.user_level() > 3000


def test_without_the_rule_it_would_have_run_on():
    endpointer = Endpointer(SpeechEverywhere(), silence_after=1.5)
    endpointer.NEAR = 0.0                                      # the rule switched off
    results = [endpointer.feed(f) for f in quiet(3) + voice(6000, 12) + voice(900, 60)]
    assert "done" not in results


def test_a_quieter_user_is_still_heard():
    """Speaking a bit more softly than before must not cut the user off."""
    endpointer = Endpointer(SpeechEverywhere(), silence_after=1.5, near_level=4000.0)
    results = [endpointer.feed(f) for f in quiet(2) + voice(2600, 10) + quiet(20)]
    assert results.count("speech") >= 10 and results[-1] == "done"


def test_a_far_voice_does_not_start_a_recording_when_the_users_level_is_known():
    endpointer = Endpointer(SpeechEverywhere(), start_timeout=2.0, near_level=4000.0)
    results = [endpointer.feed(f) for f in voice(900, 30) + quiet(10)]      # only the video
    assert "speech" not in results and results[-1] == "timeout"


def test_the_loop_remembers_how_loud_the_user_is(data_dir):
    mic = FakeMic(quiet(2) + loud(8) + quiet(22))
    core, loop, _ = make_loop(data_dir, mic=mic)
    assert loop._near_level() is None
    assert loop._record() is not None
    assert loop._near_level() > 3000                           # learned from that command
    loop._user_level_at -= 400                                 # six minutes later
    assert loop._near_level() is None                          # too old to trust
