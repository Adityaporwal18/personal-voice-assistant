"""Voice output with Kokoro.

One English voice and one Hindi voice. The voice is picked by the letters in
the reply: text with Devanagari letters is read by the Hindi voice.
"""

from __future__ import annotations

import queue
import re
import threading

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

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        """Turn one sentence into sound. Returns (samples, sample rate)."""
        text = clean(text)
        if not text or self._kokoro is None:
            return np.zeros(0, dtype=np.float32), 24000
        if language.voice_lang(text) == "hi":
            voice, lang = str(self._settings.get("voice_hi")), "hi"
        else:
            voice = str(self._settings.get("voice_en"))
            lang = "en-gb" if voice.startswith("b") else "en-us"
        speed = float(self._settings.get("voice_speed"))
        key = (text, voice, speed)
        with self._lock:
            if key in self._ready:
                return self._ready[key]
            phonemes = self._phonemes(text, lang)
            if not phonemes:
                return np.zeros(0, dtype=np.float32), 24000
            samples, rate = self._kokoro.create(
                phonemes, voice=voice, speed=speed, lang=lang, is_phonemes=True)
            samples = samples.astype(np.float32)
            if len(text) <= KEEP_UP_TO:
                if len(self._ready) >= KEEP_SENTENCES:
                    self._ready.pop(next(iter(self._ready)))      # forget the oldest
                self._ready[key] = (samples, rate)
        return samples, rate


class SpeechQueue:
    """Speaks sentences one after another, starting as soon as the first arrives.

    "play" is a function (samples, rate) that plays or sends the sound. On the
    laptop it is the speakers; for a phone it sends the sound to the phone.
    """

    def __init__(self, speaker: Speaker, play, on_sentence=None):
        self._speaker = speaker
        self._play = play
        self._on_sentence = on_sentence
        self._queue: queue.Queue = queue.Queue()
        self._cancelled = threading.Event()
        self.spoke = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def say(self, sentence: str) -> None:
        if not self._cancelled.is_set():
            self._queue.put(sentence)

    def close(self) -> None:
        """No more sentences will come."""
        self._queue.put(None)

    def cancel(self) -> None:
        """Stop now and forget what is still waiting."""
        self._cancelled.set()
        self._queue.put(None)

    def forget_waiting(self) -> None:
        """Drop sentences not yet spoken (used when a half reply is thrown away)."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def busy(self) -> bool:
        return self._thread.is_alive()

    def wait(self) -> None:
        self._thread.join()

    def _run(self) -> None:
        while True:
            sentence = self._queue.get()
            if sentence is None or self._cancelled.is_set():
                return
            try:
                samples, rate = self._speaker.synth(sentence)
            except Exception:
                continue   # one bad sentence must not stop the rest
            if self._cancelled.is_set():
                return
            if len(samples):
                if self._on_sentence:
                    self._on_sentence(sentence)
                self.spoke = True
                self._play(samples, rate)
