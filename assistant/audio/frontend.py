"""Cleans the microphone sound before anything else hears it.

Three things from the open WebRTC audio code (the same code browsers use for
calls), all running on the laptop:

- echo cancellation: removes the assistant's own voice, which the microphone
  picks up from the speakers. Without it, the assistant would hear itself
  and think the user was interrupting.
- noise suppression: lowers fans, traffic and keyboard noise.
- automatic gain: brings a quiet or far-away voice up to a normal level.

To cancel the echo, it must be told what the speakers are playing. The
Player calls played() with every small piece of sound just before it plays.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from .io import SAMPLE_RATE, resample

TEN_MS = SAMPLE_RATE // 100      # the audio code works on pieces of exactly 10 ms
MAX_WAITING = 300                # at most 3 seconds of played sound is kept waiting
SILENCE = bytes(TEN_MS * 2)
HISTORY = 120                    # loudness history: 1.2 seconds
MAX_LAG = 24                     # look for the echo up to 0.24 seconds later


def _level(piece) -> float:
    samples = np.frombuffer(piece, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples)))


class FrontEnd:
    """Cleans microphone sound, 10 ms at a time.

    The echo canceller must see the speaker sound and the microphone sound in
    step: one piece of each, again and again, also while nothing is playing.
    So played() only puts the speaker sound in a line, and process() takes
    one piece from that line (or silence) for every microphone piece. The
    line also stands in for the short wait inside the sound card.
    """

    def __init__(self, echo: bool = True, noise: bool = True, gain: bool = True):
        from livekit import rtc

        self._rtc = rtc
        self.echo, self.noise, self.gain = echo, noise, gain
        self._apm = rtc.AudioProcessingModule(
            echo_cancellation=True, noise_suppression=noise, high_pass_filter=True,
            auto_gain_control=gain)
        self._playing: deque = deque(maxlen=MAX_WAITING)
        self._played_rest = np.zeros(0, dtype=np.int16)
        # Loudness of the last 1.2 seconds, one number per 10 ms: what the
        # speakers played and what was left in the microphone after cleaning.
        self._played_level: deque = deque([0.0] * HISTORY, maxlen=HISTORY)
        self._heard_level: deque = deque([0.0] * HISTORY, maxlen=HISTORY)
        try:
            # Roughly the time from the microphone to this code.
            self._apm.set_stream_delay_ms(40)
        except Exception:
            pass

    def process(self, frame: np.ndarray) -> np.ndarray:
        """Clean microphone samples (16-bit, a multiple of 10 ms long)."""
        out = np.empty_like(frame)
        rtc = self._rtc
        for start in range(0, len(frame) - TEN_MS + 1, TEN_MS):
            try:
                played = self._playing.popleft() if self.echo else SILENCE
            except IndexError:
                played = SILENCE
            self._apm.process_reverse_stream(
                rtc.AudioFrame(bytearray(played), SAMPLE_RATE, 1, TEN_MS))
            audio = rtc.AudioFrame(bytearray(frame[start:start + TEN_MS].tobytes()),
                                   SAMPLE_RATE, 1, TEN_MS)
            self._apm.process_stream(audio)
            cleaned = np.frombuffer(audio.data, dtype=np.int16)
            out[start:start + TEN_MS] = cleaned
            self._played_level.append(0.0 if played is SILENCE else _level(played))
            self._heard_level.append(_level(cleaned))
        return out

    def echo_likeness(self, seconds: float = 0.5) -> float:
        """How much the cleaned sound still follows the speakers: 0 (not at all) to 1.

        The echo canceller sometimes lets a little of the assistant's own
        voice through. That leftover rises and falls exactly like the sound
        the speakers are playing, a moment later. A person talking over the
        assistant does not. So a high number here means "this is still us".
        """
        window = int(seconds * 100)
        heard = np.array(self._heard_level, dtype=np.float32)[-window:]
        played = np.array(self._played_level, dtype=np.float32)
        if heard.std() < 1.0 or played[-(window + MAX_LAG):].max() < 30.0:
            return 0.0           # nothing is playing, or nothing was heard
        heard = heard - heard.mean()
        best = 0.0
        for lag in range(0, MAX_LAG + 1, 2):       # the echo arrives 0 to 0.24 s later
            piece = played[len(played) - window - lag:len(played) - lag]
            piece = piece - piece.mean()
            scale = float(np.linalg.norm(piece) * np.linalg.norm(heard))
            if scale > 0:
                best = max(best, float(np.dot(piece, heard)) / scale)
        return best

    def played(self, samples: np.ndarray, rate: int) -> None:
        """Tell the echo canceller what the speakers are about to play."""
        if not self.echo or len(samples) == 0:
            return
        pcm = (np.clip(resample(np.asarray(samples).reshape(-1), rate), -1.0, 1.0)
               * 32767).astype(np.int16)
        if len(self._played_rest):
            pcm = np.concatenate([self._played_rest, pcm])
        usable = len(pcm) // TEN_MS * TEN_MS
        for start in range(0, usable, TEN_MS):
            self._playing.append(pcm[start:start + TEN_MS].tobytes())
        self._played_rest = pcm[usable:]
