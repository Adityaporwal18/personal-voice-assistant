"""Finds the start and the end of a spoken command.

A voice detector gives every microphone frame a number from 0 (no speech) to
1 (speech). The Endpointer turns those numbers into "the user started" and
"the user has finished", using the waiting times from Settings.
"""

from __future__ import annotations

import numpy as np

from .io import FRAME, SAMPLE_RATE, loudness

FRAME_SECONDS = FRAME / SAMPLE_RATE


class EnergyVad:
    """The simple detector: speech is anything clearly louder than the room.

    It is the backup for when the Silero model is not downloaded.
    """

    def __init__(self, noise: float = 150.0):
        self.threshold = max(noise * 3.0, 350.0)

    def feed(self, frame: np.ndarray) -> float:
        return 1.0 if loudness(frame) > self.threshold else 0.0

    def reset(self) -> None:
        pass


class Endpointer:
    """Collects one spoken command.

    start_timeout:  how long to wait for the first word
    silence_after:  how long a pause must be before the command counts as finished
    """

    START = 0.5      # a frame at or above this is speech
    KEEP = 0.35      # once speaking, a frame at or above this still counts

    def __init__(self, vad=None, silence_after: float = 1.5, max_seconds: float = 30.0,
                 start_timeout: float = 8.0, ignore_first: float = 0.0,
                 before: list[np.ndarray] | None = None):
        self.vad = vad or EnergyVad()
        self.silence_after = silence_after
        self.max_seconds = max_seconds
        self.start_timeout = start_timeout
        # The wake sound plays at the start. It must not count as speech.
        self.ignore_first = ignore_first
        # Sound from just before recording began (the first word of an interruption).
        self.frames: list[np.ndarray] = list(before or [])
        self._speech_run = 0
        self._started = bool(before)
        self._silence = 0.0
        self._elapsed = 0.0
        self.speech_seconds = 0.0     # how much of the recording was speech

    @property
    def started(self) -> bool:
        return self._started

    @property
    def silence(self) -> float:
        """Seconds of quiet since the last speech."""
        return self._silence

    def feed(self, frame: np.ndarray) -> str:
        """Add one frame. Returns "wait", "speech", "done" or "timeout"."""
        self.frames.append(frame)
        self._elapsed += FRAME_SECONDS
        level = self.vad.feed(frame) if self._elapsed > self.ignore_first else 0.0

        if not self._started:
            self._speech_run = self._speech_run + 1 if level >= self.START else 0
            if self._speech_run >= 2:        # two speech frames in a row: the user began
                self._started = True
                self.speech_seconds += 2 * FRAME_SECONDS
                return "speech"
            if self._elapsed > self.start_timeout:
                return "timeout"
            # Keep only half a second from before the speech starts.
            self.frames = self.frames[-6:]
            return "wait"

        if level >= self.KEEP:
            self._silence = 0.0
            self.speech_seconds += FRAME_SECONDS
        else:
            self._silence += FRAME_SECONDS
        if self._silence >= self.silence_after or self._elapsed >= self.max_seconds:
            return "done"
        return "speech"

    def audio(self) -> np.ndarray:
        """Everything recorded, as 16-bit samples."""
        if not self.frames:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self.frames)
