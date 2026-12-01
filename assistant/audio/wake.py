"""The wake phrase: "Hey <name>", "Hi <name>", "Okay <name>", or the name alone.

Two stages:

1. A small offline keyword spotter (Vosk) listens all the time. It is limited
   to a handful of phrases, so it cannot understand or record anything else.
   Each time it hears a phrase, it gives a score from 0 to 1.
2. When the score is in the unsure range, the last two seconds of sound go
   through the speech model (Whisper), and the assistant wakes only if the
   name really is in the text.

Nothing leaves the laptop, and no other speech is processed until the wake
phrase is heard.

The spotter uses a normal English word list. A name made of words it knows
works straight away. For a name it does not know, give a "sounds like"
spelling made of common words (for example "saw tea" for "Saathi"). Without
one, the spotter only listens for "hey", "hi" and "okay", and stage 2 checks
the name every time, which is a little slower.
"""

from __future__ import annotations

import difflib
import json
import re
from collections import deque

import numpy as np

from . import models
from .io import SAMPLE_RATE, to_float

DEFAULT_NAME = "assistant"
GREETINGS = ("hey", "hi", "okay")
UNKNOWN = "[unk]"
KEEP_FRAMES = 25             # two seconds of sound, for stage 2
MAX_WAIT_FRAMES = 12         # decide at the latest about a second after the phrase first showed

# How the score is lowered for riskier matches.
MID_SENTENCE = 0.5           # there was speech before the phrase
NAME_ALONE = 0.85            # no "hey" in front of the name
GREETING_ONLY = 0.5          # only "hey" was heard: the name must be checked in stage 2
UNSURE_BAND = 0.45           # this far below "sure" is still worth a second look
DEFAULT_THRESHOLD = 0.8


class WakeListener:
    def __init__(self, name: str = DEFAULT_NAME, sensitivity: float = 0.5,
                 threshold: float = DEFAULT_THRESHOLD, sounds_like: str = "",
                 model=None, make_recognizer=None):
        self._model = model                      # tests pass a fake word list here
        self._make_recognizer = make_recognizer
        self._recognizer = None
        self._name = name
        self._sounds_like = sounds_like
        self.sensitivity = sensitivity
        self.threshold = threshold
        self.unknown_words: list[str] = []       # words of the name the spotter does not know
        self.needs_check = False                 # True when only stage 2 can tell the name
        self.spoken_names: list[str] = []        # the words the spotter listens for
        self._wake_phrases: dict[str, str] = {}  # phrase -> "greeting+name" | "name" | "greeting"
        self._stop_phrases: set[str] = set()
        self._candidate: dict | None = None      # a phrase that is being heard right now
        self.command_follows = False             # the user kept talking after the name
        self._ring: deque = deque(maxlen=KEEP_FRAMES)
        # Stage 2: a function (float samples) -> text. Set when the speech model is ready.
        self.verifier = None
        # Called with a dictionary for everything that was noticed (for the log
        # and for the "Test wake word" button).
        self.on_heard = None

    # --- setting up ----------------------------------------------------------------

    def load(self) -> None:
        import vosk

        vosk.SetLogLevel(-1)
        self._model = vosk.Model(str(models.vosk_dir()))
        self.set_name(self._name, self._sounds_like)

    def ready(self) -> bool:
        return self._recognizer is not None

    def knows(self, word: str) -> bool:
        return self._model.vosk_model_find_word(word) >= 0

    def check_words(self, text: str) -> list[str]:
        """The words in this text that the spotter does not know."""
        return [word for word in _words(text) if not self.knows(word)]

    def _new_recognizer(self, grammar: list[str]):
        if self._make_recognizer is not None:
            return self._make_recognizer(grammar)
        import vosk

        recognizer = vosk.KaldiRecognizer(self._model, SAMPLE_RATE, json.dumps(grammar))
        recognizer.SetWords(True)
        return recognizer

    def set_name(self, name: str, sounds_like: str = "") -> list[str]:
        """Use a new assistant name. Returns the words that cannot be recognised."""
        self._name, self._sounds_like = name, sounds_like
        words = _words(name)
        self.unknown_words = [w for w in words if not self.knows(w)]
        alike = _words(sounds_like)
        if self.unknown_words and alike and not self.check_words(sounds_like):
            spoken = [" ".join(alike)]           # the "sounds like" spelling stands in
        elif words and not self.unknown_words:
            spoken = [" ".join(words)]
        else:
            spoken = []                          # stage 2 must check the name
        self.spoken_names = spoken
        self.needs_check = not spoken

        phrases: dict[str, str] = {}
        for spoken_name in spoken:
            phrases[spoken_name] = "name"
            for greeting in GREETINGS:
                phrases[f"{greeting} {spoken_name}"] = "greeting+name"
        if self.unknown_words or not spoken:
            # The spotter cannot be trusted with this name (a "sounds like"
            # spelling is only a rough match). So "hey", "hi" and "okay" alone
            # also count as a first sign, and stage 2 then checks the name.
            for greeting in GREETINGS:
                phrases[greeting] = "greeting"
        if " ".join(words) != DEFAULT_NAME:
            # "Hey Assistant" always keeps working, whatever the name is.
            phrases[f"hey {DEFAULT_NAME}"] = "greeting+name"
        self._wake_phrases = phrases

        stop_names = set(spoken) | {DEFAULT_NAME}
        self._stop_phrases = {f"{n} stop" for n in stop_names} | {
            f"hey {n} stop" for n in stop_names}
        self._grammar = sorted(set(phrases) | self._stop_phrases) + [UNKNOWN]
        self._recognizer = self._new_recognizer(self._grammar)
        self._candidate = None
        self._ring.clear()
        return self.unknown_words

    @property
    def phrases(self) -> list[str]:
        """What the user can say, for the app to show."""
        name = self._name
        said = [f"Hey {name}", f"Hi {name}", f"Okay {name}"]
        if not self.needs_check:
            said.append(name)
        if name.lower() != DEFAULT_NAME:
            said.append("Hey Assistant")
        return said

    # --- levels ---------------------------------------------------------------------

    def sure_level(self) -> float:
        """A score at or above this wakes at once. The slider moves it up or down."""
        return min(1.01, max(0.2, self.threshold + (0.5 - self.sensitivity) * 0.6))

    def unsure_level(self) -> float:
        """A score between this and "sure" is checked again in stage 2."""
        return self.sure_level() - UNSURE_BAND

    # --- listening --------------------------------------------------------------------

    def feed(self, frame: np.ndarray, stop_only: bool = False) -> str | None:
        """Give one microphone frame. Returns "wake", "stop" or None.

        The spotter shows its guess while a word is still being spoken. So
        when a wake phrase shows up, the decision waits a moment: until the
        user pauses, or goes on with the command, or 0.64 s have passed.
        Only then is the spotter asked how sure it is.
        """
        if self._recognizer is None:
            return None
        self._ring.append(frame)
        ended = self._recognizer.AcceptWaveform(frame.tobytes())
        if ended:
            result = json.loads(self._recognizer.Result())
            tokens = result.get("text", "").split()
        else:
            result = None
            tokens = json.loads(self._recognizer.PartialResult()).get("partial", "").split()

        if " ".join(t for t in tokens if t != UNKNOWN) in self._stop_phrases:
            self.reset()
            return "stop"
        if stop_only or self._match(tokens) is None:
            self._candidate = None
            return None

        if result is None:
            # Still listening. Is it time to decide?
            level = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
            candidate = self._candidate or {"frames": 0, "peak": 0.0, "quiet": 0}
            candidate["frames"] += 1
            candidate["peak"] = max(candidate["peak"], level)
            # Two quiet frames in a row are a pause (one can be an "s" or a "t").
            candidate["quiet"] = candidate["quiet"] + 1 if level < 0.3 * candidate["peak"] else 0
            self._candidate = candidate
            went_on = tokens[-1] == UNKNOWN
            if not (went_on or candidate["quiet"] >= 2 or candidate["frames"] >= MAX_WAIT_FRAMES):
                return None
            result = json.loads(self._recognizer.FinalResult())
        waited = bool(self._candidate and self._candidate["frames"] >= 3)
        self.reset()
        info = self._decide(result, waited)
        self.command_follows = info["heard"].endswith(UNKNOWN)
        return "wake" if info["decision"] in ("wake", "verified") else None

    def _match(self, tokens: list[str]) -> tuple[int, int, str] | None:
        """Find a wake phrase in what was heard.

        Returns (where it starts, how many words, kind), or None. Words after
        the phrase are the start of the command and are ignored.
        """
        while tokens and tokens[-1] == UNKNOWN:
            tokens = tokens[:-1]
        for length in range(min(len(tokens), 4), 0, -1):
            kind = self._wake_phrases.get(" ".join(tokens[-length:]))
            if kind is not None:
                return len(tokens) - length, length, kind
        # A name the spotter does not know: a sentence that starts with "hey"
        # is enough for a first sign. Stage 2 then looks for the name.
        if self.unknown_words and tokens and tokens[0] in GREETINGS:
            return 0, 1, "greeting"
        return None

    def _score(self, final: dict) -> tuple[str, float, str]:
        """Score a finished piece of listening. Returns (text heard, score, kind)."""
        words = final.get("result") or []
        tokens = [w.get("word", "") for w in words] or final.get("text", "").split()
        heard = " ".join(tokens)
        match = self._match(list(tokens))
        if match is None:
            return heard, 0.0, ""
        start, length, kind = match
        confidences = [float(w.get("conf", 1.0)) for w in words[start:start + length]] or [1.0]
        score = min(confidences)
        if start > 0:
            score *= MID_SENTENCE
        if kind == "name":
            score *= NAME_ALONE
        elif kind == "greeting":
            score *= GREETING_ONLY
        return heard, round(score, 3), kind

    def _decide(self, final: dict, waited: bool = False) -> dict:
        """Wake, check again with the speech model, or ignore.

        waited: the phrase had been showing for a while. If the spotter then
        changes its mind, that is worth a second look too.
        """
        heard, score, kind = self._score(final)
        info = {"heard": heard, "score": score, "decision": "rejected", "checked": ""}
        sure = self.sure_level()
        # Stage 2 is always used when the name itself was not heard yet, and
        # when the user kept talking: a wake phrase in the middle of normal talk
        # ("the assistant manager called") looks exactly like that.
        must_check = (kind == "greeting" or (self.verifier is not None
                                             and heard.endswith(UNKNOWN)))
        if score >= sure and not must_check:
            info["decision"] = "wake"
        elif score >= self.unsure_level() or (must_check and score > 0) or (
                waited and score == 0):
            if self.verifier is None:
                # No speech model to ask: only accept a nearly sure match.
                if score >= sure - 0.15 and not must_check:
                    info["decision"] = "wake"
            else:
                try:
                    info["checked"] = self.verifier(_from_first_sound(self.recent_audio())) or ""
                except Exception:
                    info["checked"] = ""
                if said_name(info["checked"], self._name, self._sounds_like):
                    info["decision"] = "verified"
        if self.on_heard is not None:
            self.on_heard(info)
        return info

    def recent_audio(self) -> np.ndarray:
        """The last two seconds of sound, as float samples."""
        if not self._ring:
            return np.zeros(0, dtype=np.float32)
        return to_float(np.concatenate(list(self._ring)))

    def reset(self) -> None:
        """Forget what was heard so far (after the app played a sound, for example)."""
        if self._recognizer is not None:
            self._recognizer.Reset()
        self._candidate = None

    # --- training -----------------------------------------------------------------------

    def score_clip(self, audio: np.ndarray) -> dict:
        """Score one recording of the user saying the wake phrase (for "Train my wake word")."""
        pcm = audio if audio.dtype == np.int16 else (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        recognizer = self._new_recognizer(self._grammar)
        best = {"heard": "", "score": 0.0}
        step = 4000
        for start in range(0, len(pcm), step):
            if recognizer.AcceptWaveform(pcm[start:start + step].tobytes()):
                heard, score, _ = self._score(json.loads(recognizer.Result()))
                if score > best["score"]:
                    best = {"heard": heard, "score": score}
        heard, score, _ = self._score(json.loads(recognizer.FinalResult()))
        if score > best["score"] or not best["heard"]:
            best = {"heard": heard, "score": score}
        return best


def threshold_from_samples(scores: list[float]) -> tuple[float, int]:
    """Choose the "sure" level from the user's own recordings.

    Returns (threshold, how many recordings were not recognised at all). The
    level is set just under the user's weakest recognised try, so their
    normal way of saying the name wakes at once, and anything weaker gets
    the second check.
    """
    heard = [s for s in scores if s > 0]
    missed = len(scores) - len(heard)
    if not heard:
        return 0.5, missed
    return round(min(0.95, max(0.4, min(heard) - 0.05)), 2), missed


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


# A word like these before the name means the name was only mentioned.
MID_SENTENCE_WORDS = {
    "the", "a", "an", "my", "your", "our", "his", "her", "their", "this", "that", "to", "of",
    "with", "and", "for", "from", "about", "told", "ask", "asked", "call", "called", "is",
    "was", "i", "you", "we", "they", "he", "she", "it", "said", "like", "named", "name",
}


def _from_first_sound(audio: np.ndarray) -> np.ndarray:
    """Cut the quiet start off. The speech model invents words for silence."""
    window = SAMPLE_RATE // 50                       # 20 ms
    usable = len(audio) // window * window
    if usable == 0:
        return audio
    levels = np.sqrt((audio[:usable].reshape(-1, window) ** 2).mean(axis=1))
    loud = np.nonzero(levels > max(float(levels.max()) * 0.12, 0.004))[0]
    if len(loud) == 0:
        return audio
    return audio[max(0, int(loud[0]) - 8) * window:]


def _close(heard: str, wanted: str, at_least: float) -> bool:
    return difflib.SequenceMatcher(None, heard, wanted).ratio() >= at_least


def said_name(text: str, name: str, sounds_like: str = "") -> bool:
    """Stage 2: is the name at the start of what the speech model wrote?

    "Hey Orion, play music" and "Orion" count. "I told Orion about it" and
    "the Orion project" do not, because the sentence does not start with
    the name.
    """
    tokens = _words(text)
    greeted = False
    while tokens and tokens[0] in ("hey", "hi", "hello", "ok", "okay", "hay", "yo"):
        tokens, greeted = tokens[1:], True
    if not tokens:
        return False

    def name_at(position: int) -> bool:
        rest = tokens[position:]
        for wanted in (name, sounds_like):
            target = _words(wanted)
            if not target or not rest:
                continue
            joined = "".join(target)
            # The speech model may spell a name a little differently ("Oryon").
            if _close("".join(rest[:len(target)]), joined, 0.8):
                return True
            # Or write a one-word name as two words ("jar vis"), or two as one.
            for length in (len(target) - 1, len(target) + 1):
                if length > 0 and _close("".join(rest[:length]), joined, 0.92):
                    return True
        return False

    if name_at(0):
        return True
    # The speech model sometimes writes one stray word first. That is accepted,
    # unless the word shows that the name is in the middle of a sentence.
    if len(tokens) > 1 and tokens[0] not in MID_SENTENCE_WORDS and name_at(1):
        return True
    # "Hey Assistant" always works, but only with the greeting and the exact word.
    return greeted and tokens[0] == DEFAULT_NAME
