"""The wake phrase: "Hey Assistant", or "Hey" plus the name you chose.

A small offline keyword spotter (Vosk) listens. It is limited to a handful of
phrases, so it cannot understand or record anything else. Nothing leaves the
laptop, and no other speech is processed until the wake phrase is heard.

Because it uses a normal English word list, any name made of common English
words works with no training. A name it does not know is reported, and the
default phrase "hey assistant" always keeps working.
"""

from __future__ import annotations

import json

import numpy as np

from . import models
from .io import SAMPLE_RATE

DEFAULT_NAME = "assistant"


class WakeListener:
    def __init__(self, name: str = DEFAULT_NAME, sensitivity: float = 0.5):
        self._model = None
        self._recognizer = None
        self._wake_phrases: set[str] = set()
        self._stop_phrases: set[str] = set()
        self._hits = 0
        self.unknown_words: list[str] = []   # words of the name Vosk does not know
        self.sensitivity = sensitivity
        self._name = name

    def load(self) -> None:
        import vosk

        vosk.SetLogLevel(-1)
        self._model = vosk.Model(str(models.vosk_dir()))
        self.set_name(self._name)

    def ready(self) -> bool:
        return self._recognizer is not None

    def set_name(self, name: str) -> list[str]:
        """Use a new assistant name. Returns the words that cannot be recognised."""
        import vosk

        self._name = name
        names = [DEFAULT_NAME]
        words = name.lower().split()
        self.unknown_words = [w for w in words if self._model.vosk_model_find_word(w) < 0]
        if words and not self.unknown_words and " ".join(words) != DEFAULT_NAME:
            names.append(" ".join(words))

        self._wake_phrases = {f"hey {n}" for n in names}
        self._stop_phrases = {f"{n} stop" for n in names} | {f"hey {n} stop" for n in names}
        grammar = sorted(self._wake_phrases | self._stop_phrases) + ["[unk]"]
        self._recognizer = vosk.KaldiRecognizer(self._model, SAMPLE_RATE, json.dumps(grammar))
        self._hits = 0
        return self.unknown_words

    def _frames_needed(self) -> int:
        # Higher sensitivity reacts sooner; lower sensitivity waits to be sure.
        return 1 + round((1.0 - self.sensitivity) * 4)

    def feed(self, frame: np.ndarray, stop_only: bool = False) -> str | None:
        """Give one microphone frame. Returns "wake", "stop" or None."""
        if self._recognizer is None:
            return None
        if self._recognizer.AcceptWaveform(frame.tobytes()):
            text = json.loads(self._recognizer.Result()).get("text", "")
            self._hits = 0
        else:
            text = json.loads(self._recognizer.PartialResult()).get("partial", "")
        text = text.replace("[unk]", " ").strip()
        text = " ".join(text.split())

        if text in self._stop_phrases:
            self._recognizer.Reset()
            self._hits = 0
            return "stop"
        if stop_only:
            return None
        if text in self._wake_phrases:
            self._hits += 1
            if self._hits >= self._frames_needed():
                self._recognizer.Reset()
                self._hits = 0
                return "wake"
        else:
            self._hits = 0
        return None
