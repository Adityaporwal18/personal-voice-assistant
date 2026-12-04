"""Microphone in, speakers out, and small helpers for sound data.

Inside the app, sound is always 16 000 samples per second, one channel.
"""

from __future__ import annotations

import io
import queue
import threading
import time
import wave

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280            # samples per microphone frame (80 ms)


def close_safely(stream, wait: float = 2.0) -> bool:
    """Close a sound stream without ever holding up the caller for long.

    Stopping a stream can hang inside macOS: the thread that stops it and the
    system's own audio thread each wait for a lock the other one holds (seen
    on this laptop, where it kept the whole app alive after its window was
    closed). So the closing is done in a helper thread, and if that has not
    finished in time it is left behind. Returns False when that happened.
    """
    def work() -> None:
        try:
            stream.abort()
            stream.close()
        except Exception:
            pass

    helper = threading.Thread(target=work, daemon=True, name="audio-close")
    helper.start()
    helper.join(wait)
    return not helper.is_alive()


class Mic:
    """Reads the laptop microphone as small frames of 16-bit samples.

    The sound arrives in pieces of 10 ms. A small thread cleans each piece
    (echo, noise, gain: see frontend.py) and joins them into frames of 80 ms.
    That thread never waits for the rest of the app, so the cleaning always
    runs in step with the real microphone.
    """

    PIECE = SAMPLE_RATE // 100       # 10 ms

    def __init__(self, frontend=None):
        self.frontend = frontend
        self._raw: queue.Queue = queue.Queue(maxsize=3000)
        self._queue: queue.Queue = queue.Queue(maxsize=400)
        self._stream = None
        self._thread: threading.Thread | None = None
        self._running = False
        self.last_frame_at = 0.0         # when the last frame arrived (to notice a dead microphone)
        self.restarts = 0
        self._closing = False            # ask the audio thread to stop the stream itself
        self.stuck = 0                   # how many times closing the microphone hung

    def start(self) -> None:
        import sounddevice as sd

        def on_audio(indata, frames, time_info, status) -> None:
            if self._closing:
                # Stopping from inside the audio thread is the safe way: no
                # other thread has to wait for it (see close_safely above).
                raise sd.CallbackStop
            try:
                self._raw.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass   # the cleaning thread has stopped: drop the sound

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                      blocksize=self.PIECE, callback=on_audio)
        self._stream.start()
        self.last_frame_at = time.time()
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._clean, daemon=True, name="microphone")
            self._thread.start()

    def _clean(self) -> None:
        """Clean each piece as it arrives and hand out whole frames."""
        parts: list[np.ndarray] = []
        count = 0
        while self._running:
            try:
                piece = self._raw.get(timeout=0.5)
            except queue.Empty:
                continue
            frontend = self.frontend
            if frontend is not None and len(piece) == self.PIECE:
                try:
                    piece = frontend.process(piece)
                except Exception:
                    self.frontend = None     # cleaning failed: carry on with the plain sound
            parts.append(piece)
            count += len(piece)
            if count >= FRAME:
                joined = np.concatenate(parts)
                parts, count = ([joined[FRAME:]], len(joined) - FRAME) if len(joined) > FRAME \
                    else ([], 0)
                self.last_frame_at = time.time()
                if self._queue.full():
                    try:
                        self._queue.get_nowait()   # nobody is reading: keep only the newest sound
                    except queue.Empty:
                        pass
                self._queue.put_nowait(joined[:FRAME])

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

    def alive(self, within: float = 3.0) -> bool:
        """False when the microphone has stopped giving sound."""
        return self._stream is not None and time.time() - self.last_frame_at < within

    def close_stream(self) -> None:
        """Close the microphone itself (its light in the menu bar goes off)."""
        stream, self._stream = self._stream, None
        if stream is None:
            return
        # First let the stream stop itself from its own audio thread ...
        self._closing = True
        deadline = time.time() + 0.4
        try:
            while stream.active and time.time() < deadline:
                time.sleep(0.02)
        except Exception:
            pass
        # ... then close it, with a time limit.
        if not close_safely(stream):
            self.stuck += 1
        self._closing = False

    def restart(self) -> None:
        """Open the microphone again after it stopped (unplugged, or the system took it)."""
        self.close_stream()
        self.restarts += 1
        self.start()

    def stop(self) -> None:
        self._running = False
        self.close_stream()


class Player:
    """Plays sound on the laptop speakers. stop() cuts it off mid-sentence.

    Every small piece is also shown to the echo canceller just before it
    plays, so the microphone can ignore the assistant's own voice. The
    speakers stay open for the whole conversation, as one stream of sound:
    opening and closing them between sentences is heard as a click, and the
    echo canceller works best when the path from speaker to microphone does
    not change.

    "open_stream" is only for tests: a function that returns a pretend sound
    card, so that a test can measure what would have been heard.
    """

    RATE = 24000             # the voice model's sample rate
    PIECE = RATE // 100      # 10 ms
    CLOSE_AFTER = 30.0       # seconds of silence before the speakers are released
    # How much sound the sound card holds ahead: its own "high" setting, which
    # is 0.06 seconds on this laptop. With "low" (0.04 s) the card ran empty
    # about once every five seconds while the laptop was busy making the next
    # sentence, and each time was a tiny break in the voice. With "high" that
    # did not happen once in an 80 second reply. The price: after "stop", the
    # voice goes on for at most that long.
    LATENCY = "high"
    LEVEL_EVERY = 8          # pieces between two "how loud" messages: 80 ms

    def __init__(self, frontend=None, open_stream=None):
        self.frontend = frontend
        self._open_stream = open_stream
        self.underruns = 0                   # times the sound card ran out of sound mid-piece
        self._stop = threading.Event()
        self._lock = threading.Lock()        # one sound at a time
        self._stream = None
        self._idle_since = 0.0
        self._closer: threading.Thread | None = None
        self.playing = False
        self.voice_playing = False           # True while speech (not a short beep) is playing
        self.stuck = 0                       # how many times closing the speakers hung
        # Called about 12 times a second while the voice plays, with how loud it
        # is (0 to 1): the person on the screen moves their mouth with it.
        self.on_level = None

    def _open(self):
        if self._stream is None:
            if self._open_stream is not None:
                self._stream = self._open_stream()
            else:
                import sounddevice as sd

                self._stream = sd.OutputStream(samplerate=self.RATE, channels=1,
                                               dtype="float32", latency=self.LATENCY)
            self._stream.start()
        if self._closer is None or not self._closer.is_alive():
            self._closer = threading.Thread(target=self._close_when_idle, daemon=True,
                                            name="speakers")
            self._closer.start()
        return self._stream

    def _close_when_idle(self) -> None:
        while True:
            time.sleep(1.0)
            with self._lock:
                if self._stream is None:
                    return
                if time.time() - self._idle_since > self.CLOSE_AFTER:
                    self._close()
                    return

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None and not close_safely(stream):
            self.stuck += 1

    def play(self, samples: np.ndarray, rate: int, voice: bool = True) -> bool:
        """Play and wait until done. Returns False if it was stopped early.

        voice: False for the short beeps, so that the listening code can tell
        "the assistant is talking" from "a beep is playing".
        """
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if rate != self.RATE:
            samples = resample(samples, rate, self.RATE)
        samples = samples.reshape(-1, 1)
        self._stop.clear()
        with self._lock:
            self.playing = True
            self.voice_playing = voice
            try:
                stream = self._open()
                every = self.PIECE * self.LEVEL_EVERY
                for start in range(0, len(samples), self.PIECE):
                    if voice and self.on_level is not None and start % every == 0:
                        self._tell_level(samples[start:start + every])
                    if self._stop.is_set():
                        # Nothing more is written. The speakers hold only a few
                        # hundredths of a second, so the voice stops at once.
                        # (They are not closed here: closing can hang inside
                        # macOS, and opening them again costs time.)
                        return False
                    chunk = samples[start:start + self.PIECE]
                    frontend = self.frontend
                    if frontend is not None:
                        try:
                            frontend.played(chunk, self.RATE)
                        except Exception:
                            self.frontend = None
                    if stream.write(chunk) and start:
                        self.underruns += 1
            finally:
                self.playing = self.voice_playing = False
                self._idle_since = time.time()
                if voice and self.on_level is not None:
                    self._tell_level(None)             # the mouth closes when the voice ends
        return True

    def _tell_level(self, piece) -> None:
        """Tell the listener how loud this piece of the voice is. Never stops the sound."""
        try:
            level = 0.0 if piece is None or not len(piece) else \
                min(1.0, float(np.sqrt(np.mean(np.square(piece)))) * 6.0)
            self.on_level(level)
        except Exception:
            self.on_level = None

    def stop(self) -> None:
        self._stop.set()

    def settle(self) -> None:
        """Wait until the last sound has really left the speakers.

        play() returns when the sound card has taken the last piece, which is
        a moment before it is heard. The waiting times that follow a reply
        must not start before the reply is over.
        """
        try:
            wait = float(self._stream.latency) if self._stream is not None else 0.0
        except Exception:
            wait = 0.0
        time.sleep(min(0.5, max(0.0, wait)) + 0.03)

    def close(self) -> None:
        """Stop and release the speakers (used when the app shuts down)."""
        self._stop.set()
        if self._lock.acquire(timeout=1.0):
            try:
                self._close()
            finally:
                self._lock.release()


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
