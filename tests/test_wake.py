"""The wake word: phrases, scoring, the second check, training, testing and the log."""

import json
import threading
import time

import numpy as np
import pytest

from assistant.audio import models
from assistant.audio.io import FRAME, resample
from assistant.audio.wake import WakeListener, said_name, threshold_from_samples
from assistant.server.app import create_app

from .helpers import make_core
from .test_server import browser, pair_phone
from .test_voice import FakeMic, FakePlayer, FakeSpeaker, FakeTranscriber, loud, quiet

KNOWN_WORDS = {"hey", "hi", "okay", "assistant", "orion", "stop", "saw", "tea", "blue", "moon"}


class FakeWords:
    """Stands in for the wake model's word list."""

    def vosk_model_find_word(self, word):
        return 1 if word in KNOWN_WORDS else -1


class FakeRecognizer:
    """A keyword spotter that follows a script: one partial text per frame."""

    def __init__(self, grammar):
        self.grammar = grammar
        self.partials: list[str] = []
        self.final = {"text": ""}
        self.resets = 0

    def AcceptWaveform(self, data):
        return False

    def PartialResult(self):
        return json.dumps({"partial": self.partials.pop(0) if self.partials else ""})

    def Result(self):
        return json.dumps(self.final)

    def FinalResult(self):
        return json.dumps(self.final)

    def Reset(self):
        self.resets += 1


def heard(*words) -> dict:
    """What the spotter says at the end: words with how sure it is of each."""
    result = [{"word": w, "conf": c} for w, c in words]
    return {"text": " ".join(w for w, _ in words), "result": result}


def listener(name="Orion", sounds_like="", **options) -> WakeListener:
    wake = WakeListener(name, sounds_like=sounds_like, model=FakeWords(),
                        make_recognizer=FakeRecognizer, **options)
    wake.set_name(name, sounds_like)
    return wake


def play(wake, partials, final, frames=None):
    """Feed frames while the fake spotter shows these partial texts."""
    wake._recognizer.partials = list(partials)
    wake._recognizer.final = final
    frames = frames or loud(len(partials) - 2) + quiet(2)       # speech, then a pause
    return [wake.feed(frame) for frame in frames[:len(partials)]]


# --- what can be said ----------------------------------------------------------------

def test_hey_hi_okay_and_the_name_alone_all_count():
    wake = listener("Orion")
    assert wake.unknown_words == [] and not wake.needs_check
    assert {"hey orion", "hi orion", "okay orion", "orion"} <= set(wake._wake_phrases)
    assert wake.phrases == ["Hey Orion", "Hi Orion", "Okay Orion", "Orion", "Hey Assistant"]
    assert "hey assistant" in wake._wake_phrases                # the default keeps working
    assert "assistant" not in wake._wake_phrases                # but not the bare word


def test_a_name_the_wake_model_does_not_know_is_reported():
    wake = listener("Saathi")
    assert wake.unknown_words == ["saathi"] and wake.needs_check
    assert "Saathi" not in wake.phrases                         # the name alone cannot work
    assert wake._wake_phrases["hey"] == "greeting"              # "hey" plus the second check
    assert wake.check_words("saw tea") == [] and wake.check_words("sathee") == ["sathee"]


def test_sounds_like_spelling_is_used_for_an_unknown_name():
    wake = listener("Saathi", sounds_like="saw tea")
    assert wake.unknown_words == ["saathi"] and not wake.needs_check
    assert wake.spoken_names == ["saw tea"] and "hey saw tea" in wake._wake_phrases
    # A "sounds like" made of unknown words is not used.
    assert listener("Saathi", sounds_like="sathee").needs_check


# --- the score -------------------------------------------------------------------------

def test_scores():
    wake = listener("Orion")
    assert wake._score(heard(("hey", 1.0), ("orion", 1.0)))[1] == 1.0
    assert wake._score(heard(("hey", 0.6), ("orion", 1.0)))[1] == 0.6          # the weakest word
    assert wake._score(heard(("orion", 1.0)))[1] == 0.85                       # the name alone
    assert wake._score(heard(("[unk]", 1.0), ("orion", 1.0)))[1] == 0.425      # mid-sentence
    assert wake._score(heard(("hey", 1.0), ("orion", 1.0), ("[unk]", 1.0)))[1] == 1.0
    assert wake._score(heard(("[unk]", 1.0)))[1] == 0.0
    assert listener("Saathi")._score(heard(("hey", 1.0), ("[unk]", 1.0)))[1] == 0.5


def test_the_slider_moves_the_sure_level():
    wake = listener("Orion", threshold=0.8)
    wake.sensitivity = 0.5
    assert wake.sure_level() == pytest.approx(0.8)
    wake.sensitivity = 1.0
    assert wake.sure_level() == pytest.approx(0.5)              # wakes more easily
    wake.sensitivity = 0.0
    assert wake.sure_level() > 1.0                              # everything is checked twice


# --- deciding ------------------------------------------------------------------------------

def test_a_clear_wake_phrase_wakes_at_once():
    wake = listener("Orion")
    wake.verifier = lambda audio: pytest.fail("no second check is needed")
    notes = []
    wake.on_heard = notes.append
    results = play(wake, ["hey", "hey orion", "hey orion", "hey orion", "hey orion"],
                   heard(("hey", 1.0), ("orion", 1.0)))
    assert results[-1] == "wake" and results[:-1] == [None] * 4   # it waited for the pause
    assert notes == [{"heard": "hey orion", "score": 1.0, "decision": "wake", "checked": ""}]


def test_an_unsure_match_is_checked_with_the_speech_model():
    wake = listener("Orion")
    asked = []
    wake.verifier = lambda audio: asked.append(len(audio)) or "Hey Orion."
    notes = []
    wake.on_heard = notes.append
    final = heard(("hey", 0.55), ("orion", 1.0))
    assert play(wake, ["hey orion"] * 4, final)[-1] == "wake"
    assert notes[0]["decision"] == "verified" and notes[0]["checked"] == "Hey Orion."
    assert asked and asked[0] <= 2 * 16000 + FRAME                # the last two seconds

    wake.verifier = lambda audio: "Hey, are you there?"           # the name is not in the text
    assert play(wake, ["hey orion"] * 4, final)[-1] is None
    assert notes[-1]["decision"] == "rejected"


def test_a_weak_match_is_ignored_without_a_second_check():
    wake = listener("Orion")
    wake.verifier = lambda audio: pytest.fail("too weak to be worth checking")
    assert play(wake, ["hey orion"] * 4, heard(("hey", 0.2), ("orion", 0.3)))[-1] is None


def test_a_wake_phrase_inside_a_sentence_is_checked_and_turned_down():
    """ "The Orion manager called": the spotter is sure, but the user kept talking."""
    wake = listener("Orion")
    wake.verifier = lambda audio: "The Orion manager called."
    final = heard(("hey", 1.0), ("orion", 1.0), ("[unk]", 1.0))
    results = play(wake, ["hey orion", "hey orion [unk]"], final, loud(2))
    assert results == [None, None]
    wake.verifier = lambda audio: "Hey Orion, what is the weather?"
    assert play(wake, ["hey orion", "hey orion [unk]"], final, loud(2)) == [None, "wake"]
    assert wake.command_follows                                   # the loop keeps the first words


def test_an_unknown_name_is_found_by_the_speech_model():
    wake = listener("Saathi")
    wake.verifier = lambda audio: "Hey Sathi!"
    final = heard(("hey", 1.0), ("[unk]", 1.0))
    assert play(wake, ["hey", "hey [unk]"], final, loud(2))[-1] == "wake"
    wake.verifier = lambda audio: "Hey, did you eat?"
    assert play(wake, ["hey", "hey [unk]"], final, loud(2))[-1] is None
    wake.verifier = None                                          # no speech model: never wake
    assert play(wake, ["hey", "hey [unk]"], final, loud(2))[-1] is None


def test_a_guess_that_goes_away_is_not_a_wake():
    wake = listener("Orion")
    notes = []
    wake.on_heard = notes.append
    results = play(wake, ["hey", "hey orion", "hey [unk]", "hey [unk]"], heard(), loud(4))
    assert results == [None] * 4 and notes == []


def test_stop_phrase():
    wake = listener("Orion")
    assert play(wake, ["orion", "orion stop"], heard(), loud(2), )[-1] == "stop"
    wake._recognizer.partials = ["hey orion"] * 4
    assert [wake.feed(f, stop_only=True) for f in loud(4)] == [None] * 4


@pytest.mark.parametrize("text, expected", [
    ("Hey Orion.", True), ("Orion, play music", True), ("hey oryon", True), ("Okay Orion!", True),
    ("Hi, Orion", True), ("Or ion", True), ("Crone. Orion open Chrome.", True),
    ("The Orion project is late.", False), ("I told Orion about it.", False),
    ("Hey, are you coming?", False), ("", False), ("Hey Assistant", True),
    ("assistance with this report", False), ("Assistant manager", False),
])
def test_is_the_name_at_the_start(text, expected):
    assert said_name(text, "Orion") is expected


def test_sounds_like_also_counts_in_the_second_check():
    assert said_name("Hey saw tea", "Saathi", "saw tea")
    assert said_name("Hey Sathi", "Saathi", "saw tea")


# --- training ----------------------------------------------------------------------------------

def test_the_level_comes_from_the_users_own_recordings():
    assert threshold_from_samples([1.0] * 10) == (0.95, 0)
    assert threshold_from_samples([1.0, 0.9, 0.7, 1.0, 0.85, 1.0, 1.0, 0.9, 1.0, 1.0]) == (0.65, 0)
    assert threshold_from_samples([0.3, 0.3, 1.0]) == (0.4, 0)           # never below 0.4
    assert threshold_from_samples([1.0, 0.0, 0.8, 0.0]) == (0.75, 2)     # two were not heard
    assert threshold_from_samples([0.0] * 10) == (0.5, 10)


class FakeLoop:
    wake_test_until = 0.0

    def __init__(self, clip):
        self.clip = clip
        self.captured = []

    def capture(self, seconds, timeout=8.0):
        self.captured.append(seconds)
        return self.clip


class WakeRuntime:
    """A runtime with a real WakeListener (fake spotter) and a fake microphone loop."""

    transcriber = None
    frontend = None

    def __init__(self, core, wake, clip=None):
        from assistant.audio.respond import Responder

        self.core, self.wake = core, wake
        self.loop = FakeLoop(np.full(40000, 0.2, dtype=np.float32) if clip is None else clip)
        self.responder = Responder(core, None)
        self.checked = "Hey Orion"

    def status(self): return {"loading": False}
    def laptop_play(self): return None
    def wake_check(self, audio): return self.checked
    def rename(self, name):
        return self.wake.set_name(name, str(self.core.settings.get("wake_sounds_like")))

    def wake_status(self):
        from assistant.runtime import Runtime

        return Runtime.wake_status(self)


@pytest.fixture
def app_with_wake(data_dir):
    core, _ = make_core(data_dir)
    core.settings.set("assistant_name", "Orion")
    wake = listener("Orion")
    runtime = WakeRuntime(core, wake)
    return core, runtime, create_app(core, runtime)


def test_train_my_wake_word_takes_ten_recordings(app_with_wake):
    core, runtime, app = app_with_wake
    laptop = browser(core, app=app)
    scores = [1.0, 0.9, 1.0, 0.8, 1.0, 1.0, 0.95, 1.0, 1.0, 1.0]
    for number, score in enumerate(scores, start=1):
        runtime.wake._make_recognizer = lambda grammar, s=score: _scripted(grammar, s)
        reply = laptop.post("/api/wake/train").json()
        assert reply["count"] == (number if number < 10 else 10) and reply["score"] == score
    assert reply["done"] and reply["threshold"] == 0.75 and reply["not_heard"] == 0
    assert core.settings.get("wake_threshold") == 0.75
    assert core.settings.get("wake_sensitivity") == 0.5
    assert runtime.loop.captured == [2.5] * 10
    assert core.log.recent()[0]["action"] == "wake_training"
    assert laptop.get("/api/wake").json()["training"]["count"] == 0     # ready for another round


def _scripted(grammar, score):
    recognizer = FakeRecognizer(grammar)
    recognizer.final = heard(("hey", score), ("orion", 1.0)) if score else heard(("[unk]", 1.0))
    return recognizer


def test_training_says_so_when_the_name_is_not_heard(app_with_wake):
    core, runtime, app = app_with_wake
    laptop = browser(core, app=app)
    runtime.wake.verifier = lambda audio: ""
    runtime.checked = "something else"
    runtime.wake._make_recognizer = lambda grammar: _scripted(grammar, 0.0)
    for _ in range(10):
        reply = laptop.post("/api/wake/train").json()
    assert reply["done"] and reply["not_heard"] == 10 and "sounds like" in reply["advice"]


def test_a_silent_training_recording_is_refused(app_with_wake):
    core, runtime, app = app_with_wake
    runtime.loop.clip = np.zeros(40000, dtype=np.float32)
    reply = browser(core, app=app).post("/api/wake/train")
    assert reply.status_code == 400 and "could not hear" in reply.json()["detail"]


def test_wake_training_and_test_are_laptop_only(app_with_wake):
    core, runtime, app = app_with_wake
    phone, _ = pair_phone(core, app)
    assert phone.post("/api/wake/train").status_code == 403
    assert phone.post("/api/wake/test", json={"seconds": 5}).status_code == 403
    assert phone.get("/api/wake").status_code == 200              # reading is fine


def test_saving_a_name_warns_about_unknown_words(app_with_wake):
    core, runtime, app = app_with_wake
    laptop = browser(core, app=app)
    reply = laptop.put("/api/settings", json={"assistant_name": "Saathi"}).json()
    assert reply["wake_unknown_words"] == ["saathi"] and reply["wake"]["needs_check"]
    assert "Saathi" not in reply["wake"]["phrases"]
    # A "sounds like" spelling must be made of words the wake model knows.
    bad = laptop.put("/api/settings", json={"wake_sounds_like": "sathee"})
    assert bad.status_code == 400 and "sathee" in bad.json()["detail"]
    good = laptop.put("/api/settings", json={"wake_sounds_like": "saw tea"}).json()
    assert not good["wake"]["needs_check"] and runtime.wake.spoken_names == ["saw tea"]
    assert laptop.put("/api/settings", json={"wake_sounds_like": "rm -rf /"}).status_code == 400


def test_wake_status_for_the_settings_screen(app_with_wake):
    core, runtime, app = app_with_wake
    core.wake_log.add({"heard": "hey orion", "score": 1.0, "decision": "wake", "checked": ""})
    info = browser(core, app=app).get("/api/wake").json()
    assert info["name"] == "Orion" and info["phrases"][0] == "Hey Orion"
    assert info["threshold"] == 0.8 and info["stats"]["wakes"] == 1
    assert info["recent"][0]["heard"] == "hey orion"


# --- the loop: test mode and the log of mistakes ---------------------------------------------

class ScriptedWake:
    """Says "wake" on the first loud frame and reports it like the real listener."""

    command_follows = False
    sensitivity = threshold = 0.5

    def __init__(self):
        self.on_heard = None

    def feed(self, frame, stop_only=False):
        if stop_only or np.abs(frame).max() < 1000:
            return None
        self.on_heard({"heard": "hey orion", "score": 1.0, "decision": "wake", "checked": ""})
        return "wake"

    def reset(self): pass


def wake_loop(data_dir, frames):
    from assistant.audio.loop import VoiceLoop

    core, _ = make_core(data_dir)
    loop = VoiceLoop(core, FakeTranscriber("open chrome"), FakeSpeaker(), wake=ScriptedWake(),
                     mic=FakeMic(frames), player=FakePlayer())
    loop._running = True
    events = []
    core.events.subscribe(events.append)
    return core, loop, events


def test_test_mode_shows_what_was_heard_without_waking(data_dir):
    core, loop, events = wake_loop(data_dir, quiet(3) + loud(1) + quiet(3))
    loop.wake_test_until = time.time() + 5
    threading.Timer(0.3, lambda: setattr(loop, "_running", False)).start()
    assert loop._wait_for_trigger() is None                       # it did not wake up
    shown = [e for e in events if e["type"] == "wake_heard"]
    assert shown and shown[0]["test"] and shown[0]["heard"] == "hey orion"
    assert shown[0]["decision"] == "wake"
    assert loop.player.played                                     # a sound says "that was heard"


def test_a_wake_with_no_command_is_logged_as_a_false_wake(data_dir):
    core, loop, _ = wake_loop(data_dir, quiet(2) + loud(1) + quiet(110))
    loop._running = True
    assert loop._wait_for_trigger() == "wake"
    assert loop._record() is None                                  # nobody spoke
    core.wake_log.mark_false_wake()                                # what the loop does next
    stats = core.wake_log.stats()
    assert stats["wakes"] == 1 and stats["false"] == 1


def test_the_loop_marks_a_false_wake_by_itself(data_dir):
    core, loop, _ = wake_loop(data_dir, quiet(2) + loud(1) + quiet(110))
    loop._running = True
    thread = threading.Thread(target=loop._run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and core.wake_log.stats()["false"] == 0:
        time.sleep(0.05)
    loop._running = False
    assert core.wake_log.stats()["false"] == 1


def test_button_right_after_a_turned_down_phrase_is_logged_as_missed(data_dir):
    core, loop, _ = wake_loop(data_dir, [])
    core.wake_log.add({"heard": "hey [unk]", "score": 0.4, "decision": "rejected",
                       "checked": "Hey Oreo"})
    loop.push_to_talk()
    stats = core.wake_log.stats()
    assert stats["missed"] == 1 and stats["turned_down"] == 1
    # A button press with nothing turned down before it is not a miss.
    core.wake_log.add({"heard": "hey orion", "score": 1.0, "decision": "wake", "checked": ""})
    loop.push_to_talk()
    assert core.wake_log.stats()["missed"] == 1


def test_wake_log_gives_advice(data_dir):
    core, _ = make_core(data_dir)
    for _ in range(6):
        core.wake_log.add({"heard": "hey orion", "score": 1.0, "decision": "wake", "checked": ""})
        core.wake_log.mark_false_wake()
    assert "slider down" in core.wake_log.stats()["advice"]


def test_wake_log_text_is_encrypted(data_dir):
    import sqlite3

    core, _ = make_core(data_dir)
    core.wake_log.add({"heard": "hey orion", "score": 1.0, "decision": "wake",
                       "checked": "Hey Orion play music"})
    raw = sqlite3.connect(data_dir / "assistant.db").execute(
        "SELECT heard, checked FROM wake_log").fetchone()
    assert "orion" not in raw[0] and "music" not in raw[1]


def test_capture_records_a_clip_through_the_loops_microphone(data_dir):
    core, loop, _ = wake_loop(data_dir, loud(40))
    thread = threading.Thread(target=loop._wait_for_trigger, daemon=True)
    result = {}
    grab = threading.Thread(target=lambda: result.update(clip=loop.capture(1.0)), daemon=True)
    grab.start()
    time.sleep(0.05)
    thread.start()
    grab.join(3)
    loop._running = False
    assert 1.0 <= len(result["clip"]) / 16000 <= 1.3 and result["clip"].dtype == np.float32


# --- the real models -----------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not (models.status()["Wake phrase (Vosk)"] and models.status()["Voice (Kokoro)"]
                         and models.status()["Speech (Whisper)"]),
                    reason="speech models are not downloaded")
def test_real_two_stage_wake(settings):
    from assistant import hardware
    from assistant.audio.stt import Transcriber
    from assistant.audio.tts import Speaker

    speaker = Speaker(settings)
    speaker.load()
    stt = Transcriber(hardware.recommend(hardware.detect()), settings)
    stt.load()
    wake = WakeListener("Orion")
    wake.load()
    wake.verifier = lambda audio: stt.transcribe(audio, "Hey Orion", language="en")[0]

    def hear(text):
        samples, rate = speaker.synth(text)
        audio = np.concatenate([np.zeros(8000, np.float32), resample(samples, rate) * 0.5,
                                np.zeros(14000, np.float32)])
        pcm = (audio * 32767).astype(np.int16)
        wake.reset()
        return any(wake.feed(pcm[i:i + FRAME]) == "wake"
                   for i in range(0, len(pcm) - FRAME + 1, FRAME))

    for said in ("Hey Orion.", "Hi Orion.", "Okay Orion.", "Orion.", "Hey Orion, what is the weather?"):
        assert hear(said), said
    for said in ("What time does the meeting start tomorrow?", "The Orion manager called about it.",
                 "Hey, are you coming to the party tonight?", "Okay, let us go and get some lunch."):
        assert not hear(said), said

    # A name the wake model does not know still works after "Hey".
    assert wake.set_name("Saathi") == ["saathi"]
    wake.verifier = lambda audio: stt.transcribe(audio, "Hey Saathi", language="en")[0]
    assert hear("Hey Saathi.") and not hear("Hey, how are you doing today?")
