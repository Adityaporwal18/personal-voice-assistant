"""Voice output with Kokoro.

One English voice and one Hindi voice. The voice is picked by the letters in
the reply: text with Devanagari letters is read by the Hindi voice.
"""

from __future__ import annotations

import queue
import re
import threading
import time

import numpy as np

from .. import language
from . import models

# Things a voice should not read out.
MARKDOWN = re.compile(r"[*_`#>|~]+")
LINKS = re.compile(r"https?://\S+")
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")


KEEP_SENTENCES = 60      # how many spoken sentences are kept ready (about 15 MB)
KEEP_UP_TO = 120         # only short sentences are kept


def clean(text: str) -> str:
    text = LINKS.sub("link", text)
    text = MARKDOWN.sub("", text)
    text = EMOJI.sub("", text)
    return " ".join(text.split())


class Speaker:
    def __init__(self, settings):
        self._settings = settings
        self._kokoro = None
        self._backends: dict = {}     # one sound-spelling engine per language
        self._lock = threading.Lock()
        # Sentences that were spoken before, ready to play again at once.
        # Making a sentence takes about a third of the time it takes to say it,
        # and the same short replies come back often ("Opened Google Chrome.").
        self._ready: dict[tuple, tuple[np.ndarray, int]] = {}
        # Seconds needed to make one letter of speech, learned as it goes
        # (one number for the English voice, one for the Hindi voice).
        self._pace = {"en": 0.014, "hi": 0.03}

    def load(self) -> None:
        from kokoro_onnx import Kokoro

        self._kokoro = Kokoro(str(models.kokoro_model()), str(models.path("kokoro_voices")))

    def ready(self) -> bool:
        return self._kokoro is not None

    def voices(self) -> list[str]:
        return sorted(self._kokoro.get_voices()) if self._kokoro else []

    def _phonemes(self, text: str, lang: str) -> str:
        """Spell the text as sounds.

        The engine is kept between calls (making a new one costs most of a
        second). "remove-flags" matters for Hinglish: without it, an English
        word inside a Hindi sentence is read out wrongly.
        """
        if lang not in self._backends:
            from phonemizer.backend import EspeakBackend

            self._backends[lang] = EspeakBackend(
                lang, preserve_punctuation=True, with_stress=True,
                language_switch="remove-flags")
        phonemes = self._backends[lang].phonemize([text])[0]
        vocab = self._kokoro.tokenizer.vocab
        return "".join(ch for ch in phonemes if ch in vocab).strip()

    def _choice(self, text: str) -> tuple[str, str, float]:
        """The voice, the language and the speed for a text."""
        if language.voice_lang(text) == "hi":
            voice, lang = str(self._settings.get("voice_hi")), "hi"
        else:
            voice = str(self._settings.get("voice_en"))
            lang = "en-gb" if voice.startswith("b") else "en-us"
        return voice, lang, float(self._settings.get("voice_speed"))

    def cost(self, text: str) -> float:
        """About how many seconds making this text will take. Zero if it is kept ready."""
        text = clean(text)
        if not text or self._kokoro is None:
            return 0.0
        voice, lang, speed = self._choice(text)
        if (text, voice, speed) in self._ready:
            return 0.0
        return 0.06 + len(text) * self._pace["hi" if lang == "hi" else "en"]

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        """Turn one sentence into sound. Returns (samples, sample rate)."""
        text = clean(text)
        if not text or self._kokoro is None:
            return np.zeros(0, dtype=np.float32), 24000
        voice, lang, speed = self._choice(text)
        key = (text, voice, speed)
        with self._lock:
            if key in self._ready:
                return self._ready[key]
            started = time.time()
            phonemes = self._phonemes(text, lang)
            if not phonemes:
                return np.zeros(0, dtype=np.float32), 24000
            samples, rate = self._kokoro.create(
                phonemes, voice=voice, speed=speed, lang=lang, is_phonemes=True)
            samples = samples.astype(np.float32)
            # Remember how fast that went, to plan the next piece (see SpeechQueue).
            which = "hi" if lang == "hi" else "en"
            pace = (time.time() - started) / max(len(text), 12)
            self._pace[which] = min(0.08, max(0.004, 0.7 * self._pace[which] + 0.3 * pace))
            if len(text) <= KEEP_UP_TO:
                if len(self._ready) >= KEEP_SENTENCES:
                    self._ready.pop(next(iter(self._ready)))      # forget the oldest
                self._ready[key] = (samples, rate)
        return samples, rate


# --- speaking a whole reply without breaks ---------------------------------------------
#
# Making a sentence takes time (about a fifth of the time it takes to say it,
# more when the laptop is busy). If each sentence were made only after the one
# before it had finished playing, there would be a silence after every
# sentence. That was the "voice breaks" bug: pauses of half a second to two
# seconds, measured in a 60 second reply.
#
# So the SpeechQueue has two workers. One makes sound, ahead of time. The
# other plays what is ready, piece after piece, with nothing in between.

AHEAD_LIMIT = 12.0       # make at most this many seconds of speech ahead of the voice
LATE = 0.2               # a piece that is ready this much too late is not heard as a break
SMALLEST = 0.35          # never cut a piece that takes less than this long to make
EDGE_START = 0.03        # quiet kept at the start of a piece cut out of a sentence
EDGE_END = 0.07          # and at its end

# Where a sentence may be cut when it cannot be made in time: after a comma,
# semicolon or colon. If it has none: before a joining word.
HARD_CUT = re.compile(r"(?<=[,;:،])\s+|\s+[–—]\s+")
SOFT_CUT = re.compile(
    r"\s+(?=(?:and|but|or|which|that|because|while|so|with|from|when|"
    r"और|लेकिन|या|कि|जो|क्योंकि|तो|जब)\s)", re.IGNORECASE)


def cut_for_speed(text: str, fits, soft: bool = False) -> tuple[str, str]:
    """Cut a first part off a sentence: the longest part that "fits", else the shortest.

    fits(part) says whether that part can be made in time. Returns (first
    part, rest). The rest is empty when the sentence cannot be cut.
    """
    def places(pattern, least: int) -> list[tuple[int, int]]:
        return [(m.start(), m.end()) for m in pattern.finditer(text)
                if m.start() >= least and len(text) - m.end() >= least]

    cuts = places(HARD_CUT, 10) or (places(SOFT_CUT, 18) if soft else [])
    if not cuts:
        return text, ""
    best = cuts[0]
    for cut in cuts:
        if fits(text[:cut[0]]):
            best = cut
    return text[:best[0]].strip(), text[best[1]:].strip()


def trim_edges(samples: np.ndarray, rate: int, start: float = EDGE_START,
               end: float = EDGE_END) -> np.ndarray:
    """Shorten the quiet at both ends of a piece that was cut out of a sentence.

    The voice model puts a little silence around everything it makes. Inside
    a sentence that would be heard as a pause that does not belong there.
    """
    if len(samples) == 0:
        return samples
    loud = np.flatnonzero(np.abs(samples) > 0.01 * float(np.abs(samples).max() or 1.0))
    if len(loud) == 0:
        return samples
    first = max(0, int(loud[0]) - int(start * rate))
    last = min(len(samples), int(loud[-1]) + int(end * rate))
    return samples[first:last]


class SpeechQueue:
    """Speaks sentences one after another, starting as soon as the first is ready.

    "play" is a function (samples, rate) that plays or sends the sound. On the
    laptop it is the speakers; for a phone it sends the sound to the phone.

    Sound is made ahead of the voice (see the note above). When a long
    sentence could not be ready in time, it is cut at a comma and made in two
    parts, so the voice never has to wait in the middle of a reply.
    """

    def __init__(self, speaker: Speaker, play, on_sentence=None, on_end=None):
        self._speaker = speaker
        self._play = play
        self._on_sentence = on_sentence
        self._on_end = on_end                # called when the last sound has been played
        self._text: queue.Queue = queue.Queue()       # sentences waiting to be made
        self._sound: queue.Queue = queue.Queue()      # pieces of sound waiting to be played
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._round = 0              # goes up when a half reply is thrown away
        self._count = 0              # sentences given to say() in this round
        self._waiting = 0.0          # seconds of sound made and not yet started
        self._until = 0.0            # when the sound that is playing now ends
        self.spoke = False
        self.pieces = 0              # pieces of sound played
        self.longest_pause = 0.0     # the longest silence between two pieces, in seconds
        self.sentences_done = 0      # sentences spoken to their end
        self._ends: list[tuple[int, float]] = []     # (sentence, the moment its last piece ends)
        self._maker = threading.Thread(target=self._make, daemon=True, name="voice-maker")
        self._thread = threading.Thread(target=self._run, daemon=True, name="voice-player")
        self._maker.start()
        self._thread.start()

    def say(self, sentence: str) -> None:
        if not self._cancelled.is_set():
            with self._lock:
                index, self._count = self._count, self._count + 1
                self._text.put((self._round, index, sentence))

    def close(self) -> None:
        """No more sentences will come."""
        self._text.put(None)

    def cancel(self) -> None:
        """Stop now and forget what is still waiting."""
        self._cancelled.set()
        self._text.put(None)
        self._sound.put(None)

    def forget_waiting(self) -> None:
        """Drop sentences not yet spoken (used when a half reply is thrown away)."""
        with self._lock:
            self._round += 1
            self._count = 0
            self.sentences_done = 0
            self._ends = []

    def sentences_heard(self) -> int:
        """How many sentences have been heard to their end by now.

        For a phone this is worked out from the lengths of the sound that was
        sent, because sending is quicker than hearing.
        """
        now = time.time() + 0.05
        heard = 0
        for index, end in list(self._ends):
            if end <= now:
                heard = index + 1
        return heard

    def busy(self) -> bool:
        return self._thread.is_alive()

    def wait(self) -> None:
        self._thread.join()

    def ahead(self) -> float:
        """Seconds of sound that are made and not yet heard."""
        return self._waiting + max(0.0, self._until - time.time())

    # --- worker 1: make the sound, ahead of the voice -------------------------------------

    def _next_part(self, rest: str) -> tuple[str, str]:
        """How much of a sentence to make in one go.

        All of it, if that will be ready before the voice runs out of sound.
        Otherwise only a first part.
        """
        cost = getattr(self._speaker, "cost", None)
        if cost is None:
            return rest, ""
        late = cost(rest) - self.ahead()
        if late <= LATE:
            return rest, ""
        budget = max(self.ahead() + LATE, SMALLEST)
        return cut_for_speed(rest, lambda part: cost(part) <= budget, soft=late > 0.5)

    def _make(self) -> None:
        try:
            while True:
                item = self._text.get()
                if item is None or self._cancelled.is_set():
                    return
                round_, index, rest = item
                whole = True
                while rest and round_ == self._round and not self._cancelled.is_set():
                    part, rest = self._next_part(rest)
                    whole = whole and not rest
                    try:
                        samples, rate = self._speaker.synth(part)
                    except Exception:
                        continue   # one bad piece must not stop the rest
                    if not len(samples):
                        continue
                    if not whole:
                        # A part of a sentence: no long quiet where it joins the next part.
                        samples = trim_edges(samples, rate, end=EDGE_END if rest else 1.0)
                    seconds = len(samples) / rate
                    with self._lock:
                        self._waiting += seconds
                    self._sound.put((round_, index, not rest, part, samples, rate, seconds))
                    # Far enough ahead: wait for the voice to catch up.
                    while (self.ahead() > AHEAD_LIMIT and round_ == self._round
                           and not self._cancelled.is_set()):
                        time.sleep(0.05)
        finally:
            self._sound.put(None)

    # --- worker 2: play what is ready, with nothing in between ---------------------------------

    def _run(self) -> None:
        while True:
            item = self._sound.get()
            if item is None or self._cancelled.is_set():
                break
            round_, index, last, part, samples, rate, seconds = item
            with self._lock:
                self._waiting = max(0.0, self._waiting - seconds)
            if round_ != self._round:
                continue
            now = time.time()
            if self._until:
                self.longest_pause = max(self.longest_pause, now - self._until)
            # For a phone, "play" only sends the sound, so the end of the
            # playing is worked out from the lengths.
            self._until = max(now, self._until) + seconds
            if last:
                self._ends.append((index, self._until))
            if self._on_sentence:
                self._on_sentence(part)
            self.spoke = True
            self.pieces += 1
            if self._play(samples, rate) is False:
                # The speakers were told to stop (the user spoke, or pressed
                # Stop). Nothing more of this reply may start.
                self._cancelled.set()
                break
            if last and not self._cancelled.is_set() and round_ == self._round:
                self.sentences_done = index + 1
        if self._on_end and not self._cancelled.is_set():
            self._on_end()
