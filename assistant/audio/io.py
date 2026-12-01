"""Microphone in, speakers out, and small helpers for sound data.

Inside the app, sound is always 16 000 samples per second, one channel.
"""

from __future__ import annotations

import io
import queue
import threading
import wave

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280            # samples per microphone frame (80 ms)


class Mic:
    """Reads the laptop microphone as small frames of 16-bit samples."""

    def __init__(self):
        self._queue: queue.Queue = queue.Queue(maxsize=400)
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd

        def on_audio(indata, frames, time_info, status) -> None:
            try:
                self._queue.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass   # nobody is reading right now: drop the frame

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                      blocksize=FRAME, callback=on_audio)
        self._stream.start()

    def read(self, timeout: float = 0.5) -> np.ndarray | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> None:
        """Throw away sound that is waiting, such as the assistant's own voice."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class Player:
    """Plays sound on the laptop speakers. stop() cuts it off mid-sentence."""

    def __init__(self):
        self._stop = threading.Event()

    def play(self, samples: np.ndarray, rate: int) -> bool:
        """Play and wait until done. Returns False if it was stopped early."""
        import sounddevice as sd

        self._stop.clear()
        samples = np.asarray(samples, dtype=np.float32).reshape(-1, 1)
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32") as out:
            for start in range(0, len(samples), 2048):
                if self._stop.is_set():
                    return False
                out.write(samples[start:start + 2048])
        return True

    def stop(self) -> None:
        self._stop.set()


def record_clip(seconds: float) -> np.ndarray:
    """Record a short clip from the microphone (used for voice enrolment)."""
    import sounddevice as sd

    clip = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1,
                  dtype="int16")
    sd.wait()
    return to_float(clip[:, 0])


def to_float(frames: np.ndarray) -> np.ndarray:
    """16-bit samples to floats between -1 and 1."""
    return frames.astype(np.float32) / 32768.0


def loudness(frame: np.ndarray) -> float:
    """Root-mean-square level of one 16-bit frame."""
    if len(frame) == 0:
        return 0.0
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


def to_wav(samples: np.ndarray, rate: int) -> bytes:
    """Float samples to the bytes of a WAV file."""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())
    return buffer.getvalue()


def decode(data: bytes) -> np.ndarray:
    """Any audio file (WAV, WebM, MP4 from a phone) to 16 kHz float samples."""
    import av

    chunks: list[np.ndarray] = []
    try:
        with av.open(io.BytesIO(data), mode="r") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                chunks += [out.to_ndarray().reshape(-1) for out in resampler.resample(frame)]
            chunks += [out.to_ndarray().reshape(-1) for out in resampler.resample(None)]
    except (av.FFmpegError, IndexError, ValueError) as exc:
        raise ValueError("That sound could not be read") from exc
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def resample(samples: np.ndarray, rate: int, new_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Simple resampling by straight-line interpolation (fine for speech)."""
    if rate == new_rate or len(samples) == 0:
        return samples.astype(np.float32)
    length = int(len(samples) * new_rate / rate)
    positions = np.linspace(0, len(samples) - 1, length)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def tone(frequencies: list[float], seconds: float = 0.09, rate: int = 24000) -> np.ndarray:
    """A short soft beep made of one or more notes played one after another."""
    parts = []
    for frequency in frequencies:
        t = np.arange(int(seconds * rate)) / rate
        fade = np.minimum(1.0, np.minimum(t, seconds - t) * 80)   # no clicks
        parts.append(0.18 * np.sin(2 * np.pi * frequency * t) * fade)
    return np.concatenate(parts).astype(np.float32)


WAKE_SOUND = [660.0, 880.0]      # played when the wake phrase is heard
DONE_SOUND = [520.0, 392.0]      # soft falling notes: listening ended with nothing heard
