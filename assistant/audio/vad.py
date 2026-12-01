"""Finds the end of a spoken command from loudness alone.

Recording stops after a short silence, so the user never has to press a
second button.
"""

from __future__ import annotations

import numpy as np

from .io import FRAME, SAMPLE_RATE, loudness

FRAME_SECONDS = FRAME / SAMPLE_RATE


class Endpointer:
    def __init__(self, noise: float = 150.0, silence_after: float = 0.9,
                 max_seconds: float = 15.0, start_timeout: float = 5.0,
                 ignore_first: float = 0.0):
        # Speech must be clearly louder than the room.
        self.threshold = max(noise * 3.0, 350.0)
        self.silence_after = silence_after
        self.max_seconds = max_seconds
        self.start_timeout = start_timeout
        # The wake sound plays at the start. It must not count as speech.
        self.ignore_first = ignore_first
        self.frames: list[np.ndarray] = []
        self._loud_run = 0
        self._started = False
        self._silence = 0.0
        self._elapsed = 0.0

    def feed(self, frame: np.ndarray) -> str:
        """Add one frame. Returns "wait", "speech", "done" or "timeout"."""
        self.frames.append(frame)
        self._elapsed += FRAME_SECONDS
        loud = loudness(frame) > self.threshold and self._elapsed > self.ignore_first

        if not self._started:
            self._loud_run = self._loud_run + 1 if loud else 0
            if self._loud_run >= 2:          # two loud frames in a row: speech began
                self._started = True
            elif self._elapsed > self.start_timeout:
                return "timeout"
            else:
                # Keep only half a second from before the speech starts.
                self.frames = self.frames[-6:]
                return "wait"

        self._silence = 0.0 if loud else self._silence + FRAME_SECONDS
        if self._silence >= self.silence_after or self._elapsed >= self.max_seconds:
            return "done"
        return "speech"

    def audio(self) -> np.ndarray:
        """Everything recorded, as 16-bit samples."""
        if not self.frames:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self.frames)
