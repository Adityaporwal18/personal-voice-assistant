"""Long replies and long chats: the voice must not break, and no sound may play out of nowhere.

What went wrong before (measured in a 60 second reply):
- After almost every sentence there was a silence of 0.4 to 2 seconds,
  because each sentence was only made after the one before had been played.
- A little of the assistant's own voice in the microphone was taken for the
  user speaking. The reply was cut, and the "nobody spoke" sound followed.

No test here uses the real microphone or the real speakers. The sound goes to
a pretend sound card that takes it at the speed a real one does and notes
every moment it ran empty.
"""

import threading
import time

import numpy as np
import pytest

from assistant import language
from assistant.audio import loop as loop_module
from assistant.audio import models
from assistant.audio.io import FRAME, Player
from assistant.audio.loop import VoiceLoop
from assistant.audio.respond import Responder
from assistant.audio.tts import SpeechQueue, cut_for_speed, trim_edges
from assistant.audio.vad import Endpointer
from assistant.providers.base import Decision
from assistant.types import Source

from .fakes import FakeProvider
from .helpers import make_core
from .test_voice import (FakeFrontEnd, FakeMic, FakePlayer, FakeTranscriber, FakeVad,
                         SpeechEverywhere, barge_loop, loud, quiet, voice)

MINUTE = (
    "The solar system formed about four and a half billion years ago from a huge cloud of gas and dust. "
    "At its centre is the Sun, which holds more than ninety nine percent of all the mass. "
    "Eight planets travel around it. "
    "The four inner planets, Mercury, Venus, Earth and Mars, are small and made of rock and metal. "
    "Beyond Mars lies the asteroid belt, a wide ring of rocky pieces left over from the early days. "
    "Then come the giants. "
    "Jupiter is the largest planet, with a storm called the Great Red Spot that has been blowing for hundreds of years. "
    "Saturn is famous for its bright rings, which are made of ice and rock, some pieces as small as dust and others as big as a house. "
    "Uranus and Neptune are colder still, and they are often called the ice giants. "
    "Past Neptune there is the Kuiper belt, the home of Pluto and many other small frozen worlds. "
    "Comets come from even further away and grow long tails when they get close to the Sun. "
    "Our own planet is the only place we know where life exists. "
    "It has liquid water, a protective atmosphere and a magnetic field that shields us from harmful radiation. "
    "The Moon, our closest neighbour, causes the tides and slowly moves away from us by a few centimetres every year.")


class PretendCard:
    """A sound card for tests. Nothing is heard.

    Like a real one, it holds only a little sound ahead (here 0.06 seconds)
    and takes more only as fast as it plays. It notes every time it ran
    empty before more sound came: that is a break somebody would hear.
    """

    def __init__(self, rate=24000, holds=0.06):
        self.rate, self.latency = rate, holds
        self.until = 0.0            # the moment the sound it holds runs out
        self.gaps = []              # (seconds of silence, seconds of sound played before it)
        self.seconds = 0.0
        self.first = self.last = 0.0

    def start(self): pass
    def abort(self): pass
    def close(self): pass
    active = False

    def write(self, chunk):
        now = time.time()
        empty = bool(self.until) and now > self.until
        if empty:
            self.gaps.append((now - self.until, round(self.seconds, 2)))
        self.first = self.first or now
        self.until = max(now, self.until) + len(chunk) / self.rate
        self.seconds += len(chunk) / self.rate
        self.last = self.until
        wait = self.until - self.latency - time.time()
        if wait > 0:
            time.sleep(wait)
        return empty

    def longest_gap(self):
        return max((gap for gap, _ in self.gaps), default=0.0)


class SlowSpeaker:
    """A pretend voice model: making a sentence takes a share of the time it takes to say it."""

    def __init__(self, share=0.6, per_letter=0.03):
        self.share, self.per_letter = share, per_letter
        self.made = []              # (text, when the making began, when it ended)

    def cost(self, text):
        return self.share * len(text) * self.per_letter

    def synth(self, text):
        began = time.time()
        time.sleep(self.cost(text))
        self.made.append((text, began, time.time()))
        return np.full(int(len(text) * self.per_letter * 24000), 0.1, dtype=np.float32), 24000


class Streaming(FakeProvider):
    """An AI service that writes its answer a few letters at a time, like a real one."""

    def __init__(self, text, letters_a_second=300, first_word_after=0.3):
        super().__init__("claude", paid=True)
        self.text, self.pace, self.wait = text, letters_a_second, first_word_after

    def pick_action(self, system, messages, tools, on_text=None, must_call=False, strict=False):
        self.log.append(("pick_action", system, messages, tools))
        time.sleep(self.wait)
        for start in range(0, len(self.text), 6):
            if on_text:
                on_text(self.text[start:start + 6])
            time.sleep(6 / self.pace)
        return Decision(text=self.text)


class QuietRoom(FakeMic):
    """A microphone in a silent room: one quiet frame every 10 ms, for as long as asked."""

    frontend = None

    def read(self, timeout=0.5):
        time.sleep(0.01)
        return quiet(1)[0]


def spoken_loop(data_dir, monkeypatch, speaker, text, card=None):
    """The real voice loop, speech queue and Player, with a pretend sound card."""
    card = card or PretendCard()
    core, _ = make_core(data_dir, claude=Streaming(text))
    mic = QuietRoom()
    mic.frontend = FakeFrontEnd()
    loop = VoiceLoop(core, FakeTranscriber("tell me about the solar system"), speaker,
                     mic=mic, player=Player(open_stream=lambda: card), vad=FakeVad())
    loop._running = True
    tones = []
    real_tone = loop_module.tone
    monkeypatch.setattr(loop_module, "tone", lambda *a, **k: tones.append(a) or real_tone(*a, **k))
    return core, loop, card, tones


# --- the 60 second reply ---------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not models.status()["Voice (Kokoro)"], reason="the voice model is not downloaded")
def test_a_60_second_reply_has_no_break_and_no_timer_sound(data_dir, monkeypatch):
    """The whole path with the real voice model: a reply of about a minute, then the wait
    for a follow-up. Fails on a silence of more than 0.3 seconds inside the reply, and on
    any beep."""
    from assistant.audio.tts import Speaker

    core, loop, card, tones = spoken_loop(data_dir, monkeypatch, None, MINUTE)
    core.settings.set("sound_idle", True)         # even switched on, it must stay quiet here
    speaker = Speaker(core.settings)
    speaker.load()
    speaker.synth("Ready.")
    loop.speaker = loop.responder.speaker = speaker
    events = []
    core.events.subscribe(events.append)

    loop._handle(np.zeros(16000, dtype=np.float32))
    reply_ended = time.time()
    assert loop._wait_for_trigger() == "follow"
    assert loop._record(follow_up=loop._follow_up) is None        # the 6 seconds pass in silence

    assert card.seconds >= 55, f"only {card.seconds:.0f} seconds were spoken"
    assert card.longest_gap() <= 0.3, f"the voice broke: {sorted(card.gaps)[-3:]}"
    assert tones == [], "a beep was played"
    assert not loop.responder.was_stopped
    assert not any(e["type"] in ("interrupted", "stopped") for e in events)
    # The waiting time for a follow-up began only after the last sound had left the speakers.
    assert reply_ended >= card.last
    timing = next(e for e in events if e["type"] == "reply")["timing"]
    assert timing["longest_pause"] <= 0.3


def test_a_long_reply_has_no_break_between_sentences(data_dir, monkeypatch):
    """The same check in a few seconds, with a pretend voice model that needs 0.6 seconds
    to make one second of speech. Made one after the other, as before, that is a silence
    of half a second after every sentence."""
    text = " ".join(f"This is sentence number {n} of the answer." for n in range(1, 9))
    speaker = SlowSpeaker(share=0.6, per_letter=0.02)
    core, loop, card, tones = spoken_loop(data_dir, monkeypatch, speaker, text)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert card.seconds > 5.0
    assert card.longest_gap() <= 0.3, f"the voice broke: {card.gaps}"
    assert tones == []
    # The proof that sound is made ahead: sentence 3 was being made while sentence 1 or 2 played.
    assert speaker.made[2][2] < card.first + sum(len(m[0]) for m in speaker.made[:2]) * 0.02


def test_made_one_after_the_other_the_same_reply_would_break():
    """The check above really can fail: this is how the old code spoke."""
    card = PretendCard()
    player = Player(open_stream=lambda: card)
    speaker = SlowSpeaker(share=0.6, per_letter=0.02)
    for n in range(1, 5):
        samples, rate = speaker.synth(f"This is sentence number {n} of the answer.")
        player.play(samples, rate)
    assert card.longest_gap() > 0.3


# --- making speech ahead ----------------------------------------------------------------------

def test_a_long_sentence_is_cut_at_a_comma_when_it_cannot_be_ready_in_time():
    sentence = "The four inner planets, Mercury, Venus, Earth and Mars, are small and made of rock."
    first, rest = cut_for_speed(sentence, lambda part: len(part) < 30)
    assert first == "The four inner planets," and rest.startswith("Mercury, Venus")
    first, rest = cut_for_speed(sentence, lambda part: len(part) < 60)
    assert first == "The four inner planets, Mercury, Venus, Earth and Mars,"
    # Nothing fits: the shortest first part is taken. Numbers are never cut.
    assert cut_for_speed(sentence, lambda part: False)[0] == "The four inner planets,"
    assert cut_for_speed("It costs 1,000 rupees today.", lambda part: False) == (
        "It costs 1,000 rupees today.", "")
    # No comma: a joining word, but only when asked for.
    plain = "Jupiter is the largest planet with a storm that has been blowing for hundreds of years."
    assert cut_for_speed(plain, lambda part: False) == (plain, "")
    assert cut_for_speed(plain, lambda part: len(part) < 40, soft=True)[0] == \
        "Jupiter is the largest planet"
    assert cut_for_speed("मौसम आज साफ़ है, और तापमान चौबीस डिग्री है।", lambda part: False) == (
        "मौसम आज साफ़ है,", "और तापमान चौबीस डिग्री है।")


def test_the_quiet_at_the_edges_of_a_cut_piece_is_shortened():
    rate = 24000
    sound = np.concatenate([np.zeros(rate // 5), np.full(rate, 0.5), np.zeros(rate // 2)]).astype(np.float32)
    trimmed = trim_edges(sound, rate)
    assert 1.05 * rate < len(trimmed) < 1.15 * rate
    assert len(trim_edges(np.zeros(100, dtype=np.float32), rate)) == 100


def test_the_first_sound_does_not_wait_for_the_whole_first_sentence():
    """Nothing is playing yet, so a long first sentence goes out in two parts."""
    speaker = SlowSpeaker(share=0.3, per_letter=0.02)
    played = []
    speech = SpeechQueue(speaker, lambda samples, rate: played.append(time.time()))
    began = time.time()
    speech.say("The weather in Kanpur is clear today, with a high of twenty eight degrees and light wind.")
    speech.close()
    speech.wait()
    assert len(played) == 2 and played[0] - began < 0.35
    assert speaker.made[0][0] == "The weather in Kanpur is clear today,"


def test_a_sentence_that_is_ready_in_time_is_not_cut():
    """While enough sound is waiting, whole sentences are made: they sound better."""
    speaker = SlowSpeaker(share=0.2, per_letter=0.02)
    card = PretendCard()
    player = Player(open_stream=lambda: card)
    speech = SpeechQueue(speaker, player.play)
    speech.say("This first sentence is long enough to cover the next one.")
    speech.say("The second one has a comma, but it will be ready long before it is needed.")
    speech.close()
    speech.wait()
    assert [m[0] for m in speaker.made][1].startswith("The second one has a comma, but")
    assert speech.pieces == 2 and speech.sentences_done == 2 and speech.longest_pause < 0.2


def test_sound_sent_to_a_phone_is_not_chopped_into_small_pieces():
    """For a phone, "play" only sends. The queue works out from the lengths how far
    ahead it is, so it does not think the voice has run dry."""
    speaker = SlowSpeaker(share=0.2, per_letter=0.02)
    sent = []
    speech = SpeechQueue(speaker, lambda samples, rate: sent.append(len(samples)))
    for n in range(4):
        speech.say(f"Sentence {n} has a comma here, and then it goes on for a little while longer.")
    speech.close()
    speech.wait()
    assert len(sent) <= 5                 # the first one may be cut, the others not


def test_when_the_speakers_are_told_to_stop_nothing_more_starts():
    """The next piece is ready at once now, so "stop" must not let it slip out."""
    played = []

    def play(samples, rate):
        played.append(len(samples))
        return len(played) < 2            # the second piece is cut off by "stop"

    speech = SpeechQueue(SlowSpeaker(share=0.0), play)
    for n in range(6):
        speech.say(f"Sentence number {n}.")
    speech.close()
    speech.wait()
    assert len(played) == 2 and speech.sentences_done == 1


def test_a_half_reply_that_is_thrown_away_is_not_spoken():
    speaker = SlowSpeaker(share=0.5, per_letter=0.01)
    said = []
    speech = SpeechQueue(speaker, lambda samples, rate: time.sleep(0.05),
                         on_sentence=said.append)
    speech.say("Done, Chrome is open now.")
    speech.say("This part must never be heard.")
    speech.forget_waiting()
    speech.say("Sorry, that did not work.")
    speech.close()
    speech.wait()
    assert "This part must never be heard." not in said and said[-1] == "Sorry, that did not work."


def test_the_speakers_stay_open_after_stop(data_dir):
    """Closing them can hang inside macOS, and opening them again costs time."""
    card = PretendCard()
    closed = []
    card.close = lambda: closed.append(True)
    player = Player(open_stream=lambda: card)
    threading.Timer(0.1, player.stop).start()
    assert player.play(np.full(24000, 0.1, dtype=np.float32), 24000) is False
    assert card.seconds < 0.5 and not closed
    assert player.play(np.full(2400, 0.1, dtype=np.float32), 24000) is True     # and it plays again
    player.close()
    assert closed


# --- its own voice must not interrupt it --------------------------------------------------------

def test_a_quarter_second_of_sound_no_longer_interrupts(data_dir):
    """Three loud frames out of four stopped a reply before. Now about 0.4 seconds are needed."""
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(3) + quiet(1) + loud(1)
                                            + quiet(40), reply="One. Two. Three.")
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 3 and not player.stopped
    assert not any(e["type"] == "interrupted" for e in events)


def test_an_interruption_with_no_words_carries_the_reply_on_without_a_beep(data_dir):
    """A cough, a noise, or a little of its own voice: the reply goes on from the cut sentence."""
    reply = " ".join(f"This is sentence number {n}." for n in range(1, 13))
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(6) + quiet(3), reply=reply)
    core.settings.set("sound_idle", True)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert player.stopped and loop._cut_rest
    before = len(player.played)
    assert 0 < before < 12

    # Now the recording of the "interruption": nothing was said in it.
    loop.transcriber = FakeTranscriber("")
    loop.mic.frames = []
    listen = FakeMic(quiet(30))
    listen.frontend = loop.mic.frontend
    speaking_mic, loop.mic = loop.mic, listen
    audio = loop._record(follow_up=loop._follow_up)
    loop.mic = speaking_mic
    loop._handle(audio)
    said = loop.speaker.said
    assert said[-1] == "This is sentence number 12."          # it went on to the end
    assert len(player.played) >= 12                           # the cut sentence was said again
    assert all(length == 100 for length in player.played)     # only the voice: no beep
    assert loop._cut_rest == "" and loop._follow_up > 0


def test_hearing_its_own_words_is_not_a_command(data_dir):
    reply = "The Sun is a star at the centre of the solar system. " * 6
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(6) + quiet(3), reply=reply)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._cut_rest
    asked = core.router.providers["claude"].count("pick_action")
    loop.transcriber = FakeTranscriber("a star at the centre of the solar")
    loop.mic.frames = []
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert core.router.providers["claude"].count("pick_action") == asked      # the AI was not asked
    assert loop._cut_rest == ""


def test_a_real_interruption_is_handled_and_the_old_reply_is_dropped(data_dir):
    reply = " ".join(f"This is sentence number {n}." for n in range(1, 13))
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(6) + quiet(3), reply=reply)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._cut_rest
    loop.transcriber = FakeTranscriber("what time is it")
    loop.mic.frames = []
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert [e["text"] for e in events if e["type"] == "heard"][-1] == "what time is it"
    assert loop._cut_rest == ""


class ShortWords:
    """A speech model for the short-word check: it "hears" a fixed word."""

    def __init__(self, word):
        self.word = word
        self.asked = []

    def ready(self):
        return True

    def transcribe(self, audio, hint_words="", language=None, local_only=False, likely=None):
        if local_only:
            self.asked.append(language)
            return (self.word, "en")
        return ("tell me a story", "en")


def test_a_short_stop_word_said_over_the_reply_stops_it(data_dir):
    """ "Stop" lasts a quarter of a second: too short for the interruption rule. It is
    read by the speech model instead, and stops the reply without a beep or a follow-up."""
    reply = " ".join(f"This is sentence number {n}." for n in range(1, 25))
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(3) + quiet(60), reply=reply)
    loop.transcriber = ShortWords("Zdob")          # how "stop" comes out over the assistant's voice
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop.transcriber.asked and player.stopped and len(player.played) < 24
    assert not any(e["type"] == "interrupted" for e in events)
    assert any(e["type"] == "stopped" for e in events)
    assert loop._follow_up == 0 and loop._cut_rest == ""      # it just goes quiet


class Mishears:
    """Speech to text that guesses the wrong language for one short word, as the real one does."""

    def __init__(self, first, forced):
        self.first, self.forced, self.asked = first, forced, []

    def transcribe(self, audio, hint_words="", language=None, local_only=False, likely=None):
        self.asked.append(language)
        return (self.forced if language else self.first, "en")


@pytest.mark.parametrize("first, forced, stops", [
    ("ज़्नाब", "Stop.", True),          # misheard at first; read again in the user's language
    ("Zdob", "anything", True),          # sounds almost like "stop" already
    ("what time is it", "what time is it", False),      # a real question is a question
])
def test_a_misheard_stop_after_an_interruption_still_stops(data_dir, first, forced, stops):
    reply = " ".join(f"This is sentence number {n}." for n in range(1, 13))
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(6) + quiet(3), reply=reply)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert loop._interrupted
    asked = core.router.providers["claude"].count("pick_action")
    loop.transcriber = Mishears(first, forced)
    loop.mic.frames = []
    loop._follow_up = 0.0                       # as after the recording of the interruption
    events.clear()
    loop._handle(np.zeros(16000, dtype=np.float32))                 # one second: a short word
    went_to_the_ai = core.router.providers["claude"].count("pick_action") > asked
    assert went_to_the_ai is not stops
    assert any(e["type"] == "stopped" for e in events) is stops
    assert loop._follow_up == 0 or not stops


def test_a_short_sound_that_is_not_a_stop_word_changes_nothing(data_dir):
    core, loop, events, player = barge_loop(data_dir, quiet(3) + loud(3) + quiet(60),
                                            reply="One. Two. Three. Four.")
    loop.transcriber = ShortWords("hmm okay")
    loop._handle(np.zeros(16000, dtype=np.float32))
    # It was read in the user's language and then in the other one: never guessed.
    assert loop.transcriber.asked[:2] == ["en", "hi"]
    assert len(player.played) == 4 and not player.stopped


@pytest.mark.parametrize("heard, stop", [
    ("stop", True), ("Stop it", True), ("ZDOP", True), ("Zdob", True), ("ज़ोब", True),
    ("jub", True), ("chup", True), ("bas", True), ("quiet", True), ("ruk jao", True),
    ("Assistant stop please", True),
    ("bows", False), ("no", False), ("yes", False), ("hello", False), ("how are you?", False),
    ("open chrome", False), ("the", False), ("", False),
])
def test_words_that_sound_like_stop(heard, stop):
    assert language.sounds_like_stop(heard, "Assistant") is stop


@pytest.mark.parametrize("heard, own", [
    ("a star at the centre of the solar system", True),
    ("the sun is a star", True),
    ("stop", False),                       # one word is never judged: it may be a command
    ("open chrome and play music", False),
    ("what is the sun made of", False),
    ("", False),
])
def test_own_words(heard, own):
    spoken = "The Sun is a star at the centre of the solar system."
    assert language.own_words(heard, spoken) is own


# --- the waiting times ---------------------------------------------------------------------------

def test_the_wait_for_a_follow_up_starts_after_the_last_sound(data_dir):
    order = []

    class Speakers(FakePlayer):
        def settle(self):
            order.append("the last sound has left the speakers")

    class Mic(FakeMic):
        def drain(self):
            order.append("its echo is thrown away")

    core, _ = make_core(data_dir, reply="Chrome is open.")
    loop = VoiceLoop(core, FakeTranscriber("open chrome"), SlowSpeaker(share=0.0),
                     mic=Mic(), player=Speakers())
    loop._running = True
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert order == ["the last sound has left the speakers", "its echo is thrown away"]
    assert loop._follow_up == 6.0


def test_the_waiting_time_stands_still_while_the_assistant_speaks(data_dir):
    """A typed command is answered aloud while the microphone waits for a command.
    That voice is not a command, and the 8 seconds do not run out during it."""
    class Mic(FakeMic):
        def read(self, timeout=0.5):
            frame = super().read(timeout)
            if len(self.frames) == 150:
                core.set_state("speaking", "laptop")          # the typed command's reply begins
            if len(self.frames) == 30:
                core.set_state("idle", "laptop")              # and ends, 120 frames (9.6 s) later
            return frame

    mic = Mic(quiet(10) + loud(120) + quiet(5) + loud(8) + quiet(30))
    player = FakePlayer()
    core, _ = make_core(data_dir)
    loop = VoiceLoop(core, FakeTranscriber("open chrome"), SlowSpeaker(share=0.0), mic=mic,
                     player=player)
    loop._running = True
    audio = loop._record()
    # The 120 loud frames of the assistant's own voice are not in the recording,
    # and the user's command after it was still heard.
    assert audio is not None and len(audio) < 60 * FRAME


def test_the_waiting_time_does_not_run_out_while_somebody_is_speaking():
    """A voice is heard, but more quietly than the user's level: not a command yet, but
    also not "nobody spoke"."""
    endpointer = Endpointer(SpeechEverywhere(), start_timeout=2.0, near_level=4000.0)
    results = [endpointer.feed(f) for f in quiet(20) + voice(900, 20)]
    assert results[-1] == "wait" and "timeout" not in results       # 3.2 s: still waiting
    results = [endpointer.feed(f) for f in quiet(9)]
    assert results[-1] == "timeout"                                 # the voice stopped
    # A voice that never stops (a video) cannot keep it waiting for ever.
    endpointer = Endpointer(SpeechEverywhere(), start_timeout=2.0, near_level=4000.0)
    results = [endpointer.feed(f) for f in voice(900, 110)]
    assert results[-1] == "timeout"


def test_no_words_heard_makes_no_sound_unless_switched_on(data_dir):
    player = FakePlayer()
    core, _ = make_core(data_dir)
    loop = VoiceLoop(core, FakeTranscriber(""), SlowSpeaker(share=0.0), mic=FakeMic(),
                     player=player)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert player.played == []
    core.settings.set("sound_idle", True)
    loop._handle(np.zeros(16000, dtype=np.float32))
    assert len(player.played) == 1


# --- the reply's own record ------------------------------------------------------------------------

def test_a_cut_reply_knows_what_was_left_to_say(data_dir):
    core, _ = make_core(data_dir, reply="One is first. Two is second. Three is third. Four is last.")
    responder = Responder(core, SlowSpeaker(share=0.0))
    played = []

    def play(samples, rate):
        played.append(len(samples))
        if len(played) == 2:
            responder.stop()
            return False
        time.sleep(len(samples) / rate)          # speakers take as long as the sound lasts
        return True

    responder.respond("count", Source(device="laptop", local=True), play)
    assert responder.was_stopped
    assert responder.unsaid == "Two is second. Three is third. Four is last."
    assert "One is first." in responder.cut_words and "Two is second." in responder.cut_words
    # A reply that was not cut leaves nothing behind.
    responder.respond("count", Source(device="laptop", local=True), lambda s, r: True)
    assert responder.unsaid == "" and not responder.was_stopped


def test_for_a_phone_what_was_heard_is_worked_out_from_the_lengths(data_dir):
    """Sending sound to a phone takes no time, but hearing it does. A reply that is cut
    right after it was sent has not been heard at all."""
    core, _ = make_core(data_dir, reply="One is first. Two is second. Three is third.")
    responder = Responder(core, SlowSpeaker(share=0.0))
    sent = []

    def send(samples, rate):
        sent.append(len(samples))
        if len(sent) == 3:
            responder.stop()

    responder.respond("count", Source(device="phone-1", local=False), send)
    assert responder.unsaid == "One is first. Two is second. Three is third."


def test_the_longest_pause_is_kept_with_the_reply(data_dir):
    core, _ = make_core(data_dir, reply="One is first. Two is second. Three is third.")
    responder = Responder(core, SlowSpeaker(share=0.0))
    events = []
    core.events.subscribe(events.append)
    responder.respond("count", Source(device="laptop", local=True),
                      lambda samples, rate: time.sleep(0.02))
    timing = next(e for e in events if e["type"] == "reply")["timing"]
    assert 0 <= timing["longest_pause"] < 0.3


# --- an answer asked for during the pause is spoken while it is being written -----------------------

def test_an_answer_fetched_during_the_pause_is_handed_over_while_it_is_written(data_dir):
    text = "First sentence of a long answer. " + "And it goes on and on. " * 40
    provider = Streaming(text, letters_a_second=400, first_word_after=0.05)
    core, _ = make_core(data_dir, claude=provider)
    source = Source(device="laptop", local=True)
    live = core.brain.begin_ahead("tell me a story", source)
    assert live is not None
    worker = threading.Thread(target=core.brain.run_ahead, args=(live,), daemon=True)
    worker.start()
    time.sleep(0.3)                                   # the pause ends: the command is confirmed
    pieces = []
    began = time.time()
    first_piece_at = []

    def on_text(piece):
        if not pieces:
            first_piece_at.append(time.time() - began)
        pieces.append(piece)

    reply = core.brain.handle("tell me a story", source, on_text)
    assert first_piece_at[0] < 0.2                    # not after the whole answer (over 2 seconds)
    assert "".join(pieces) == text and reply.text == text
    assert provider.count("pick_action") == 1         # the AI was asked once, not twice


def test_an_answer_fetched_for_other_words_is_not_used(data_dir):
    core, providers = make_core(data_dir, reply="Fine.")
    source = Source(device="laptop", local=True)
    assert core.brain.think_ahead("what is the time", source)
    reply = core.brain.handle("what is the time in Tokyo", source)
    assert reply.text == "Fine." and providers["claude"].count("pick_action") == 2


# --- a long chat: the last 12 turns word for word, older ones as a summary -----------------------

def chat(core, exchanges):
    source = Source(device="laptop", local=True)
    for n in range(1, exchanges + 1):
        core.brain.handle(f"question number {n}", source)
        # The summary is written in the background. Wait for it after every exchange:
        # on a busy laptop it was sometimes late, and the next request was then larger.
        for worker in threading.enumerate():
            if worker.name == "conversation-summary":
                worker.join(5)


def last_request(provider):
    return next(entry for entry in reversed(provider.log) if entry[0] == "pick_action")


def test_the_ai_gets_the_last_twelve_turns_and_a_summary_of_the_rest(data_dir):
    core, providers = make_core(data_dir, reply="An answer.")
    claude = providers["claude"]
    claude._reply = "They talked about questions one to four."      # what the summary call returns
    chat(core, 10)
    core.brain.handle("and now the last question", Source(device="laptop", local=True))
    _, system, messages, _ = last_request(claude)
    # Twelve older turns word for word, then the new question.
    assert len(messages) == 13
    assert messages[0]["content"] == "question number 5"
    # The older ones are not sent word for word any more. Their summary is.
    assert "question number 2" not in str(messages[:-1])
    assert "Earlier in this conversation" in messages[-1]["content"]
    assert "They talked about questions one to four." in messages[-1]["content"]
    summary = core.memory.summary()
    assert summary and summary["upto"] > 0
    # The size of what is sent stays about the same however long the chat gets.
    sizes = [sum(len(str(m["content"])) for m in entry[2]) for entry in claude.log
             if entry[0] == "pick_action"]
    chat(core, 12)
    later = sum(len(str(m["content"])) for m in last_request(claude)[2])
    assert later < sizes[-1] * 1.3


def test_older_turns_the_summary_does_not_cover_yet_are_given_as_plain_lines(data_dir):
    core, providers = make_core(data_dir, reply="An answer.")
    chat(core, 7)                     # one exchange is older than the last six: no summary yet
    assert core.memory.summary() is None
    assert providers["claude"].count("answer") == 0
    earlier = core.memory.earlier(6)
    assert "The user said: question number 1" in earlier and "You said: An answer." in earlier


def test_the_offline_model_is_not_asked_for_a_summary(data_dir):
    core, providers = make_core(data_dir, mode="offline", reply="An answer.")
    chat(core, 12)
    assert providers["ollama"].count("answer") == 0 and core.memory.summary() is None
    # The AI still learns what was said before, from the plain lines.
    assert "question number 5" in core.memory.earlier(6)


def test_a_new_conversation_starts_without_the_old_summary(data_dir):
    core, providers = make_core(data_dir, reply="An answer.")
    providers["claude"]._reply = "Old notes."
    chat(core, 10)
    assert core.memory.summary()
    # 40 minutes of silence: everything so far is an older conversation.
    core.db.execute("UPDATE turns SET ts = ts - 2400")
    assert core.memory.conversation() == [] and core.memory.summary() is None
    core.brain.handle("hello again", Source(device="laptop", local=True))
    _, _, messages, _ = last_request(providers["claude"])
    assert len(messages) == 1 and "Earlier in this conversation" not in messages[0]["content"]


def test_answered_by_is_not_changed_by_the_summary(data_dir):
    core, providers = make_core(data_dir, reply="An answer.")
    chat(core, 9)
    core.router.last_used = "gemini"
    assert core.brain.tidy_memory() is False or core.router.last_used == "gemini"
