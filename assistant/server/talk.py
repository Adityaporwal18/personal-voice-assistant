"""A spoken conversation with a phone (or any browser), over the live connection.

The app sends its microphone sound here in small pieces. The same voice loop
that listens to the laptop microphone listens to them (audio/loop.py): it
waits for the first word, ends the command after a pause, answers, and keeps
listening for a follow-up, with the waiting times from Settings. The spoken
reply goes back to the app as sound. One tap in the app starts it; it ends
when nobody speaks any more, or with a second tap.

Sound only comes in over a connection that has shown a valid device token.
"""

from __future__ import annotations

import queue
import threading
import time

import numpy as np

from ..audio.io import FRAME, to_wav

MAX_SOUND_PIECE = 64 * 1024      # bytes: the biggest piece of microphone sound accepted at once


class PhoneEcho:
    """Stands in for the laptop's echo canceller.

    A phone's browser removes the phone's own voice from its microphone
    itself, so there is nothing to compare here.
    """

    echo = True

    def echo_likeness(self) -> float:
        return 0.0


class PhoneMic:
    """The microphone of a phone: 16-bit sound at 16 kHz, arriving in pieces of any size."""

    def __init__(self):
        self.frontend = PhoneEcho()
        self._queue: queue.Queue = queue.Queue(maxsize=400)      # half a minute at most
        self._rest = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def feed(self, data: bytes) -> None:
        usable = len(data) // 2 * 2
        if not usable or usable > MAX_SOUND_PIECE:
            return
        with self._lock:
            pcm = np.concatenate([self._rest, np.frombuffer(data[:usable], dtype="<i2")])
            while len(pcm) >= FRAME:
                if self._queue.full():
                    try:
                        self._queue.get_nowait()      # nobody is reading: keep the newest sound
                    except queue.Empty:
                        pass
                self._queue.put_nowait(pcm[:FRAME].copy())
                pcm = pcm[FRAME:]
            self._rest = pcm

    def read(self, timeout: float = 0.5):
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> None:
        with self._lock:
            self._rest = np.zeros(0, dtype=np.int16)
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return


class PhoneSpeaker:
    """Plays on the phone: each piece of the voice is sent over the live connection.

    Like a sound card, it takes sound a little ahead of the voice (one
    second) and no more, so the server knows roughly what the phone is
    playing. The phone also reports how many pieces it has finished.
    """

    AHEAD = 1.0

    def __init__(self, send):
        self._send = send
        self._stop = threading.Event()
        self._until = 0.0        # when the sound sent so far will have been played
        self._sent = 0           # pieces sent
        self._heard = 0          # pieces the phone says it has finished

    @property
    def voice_playing(self) -> bool:
        return self._heard < self._sent and time.time() < self._until + 2.0

    playing = voice_playing

    def play(self, samples, rate: int, voice: bool = True) -> bool:
        if not voice:
            return True          # short beeps are made by the app itself
        self._stop.clear()
        self._sent += 1
        # Each piece has a number, so the phone can say which ones it has played.
        self._send({"type": "sound_next", "n": self._sent})
        self._send(to_wav(np.asarray(samples, dtype=np.float32).reshape(-1), rate))
        now = time.time()
        self._until = max(now, self._until) + len(samples) / rate
        while time.time() < self._until - self.AHEAD:
            if self._stop.wait(0.02):
                return False
        return not self._stop.is_set()

    def heard(self, count) -> None:
        """The phone reports how many pieces of sound it has finished playing."""
        try:
            self._heard = max(self._heard, int(count))
        except (TypeError, ValueError):
            pass

    def settle(self) -> None:
        """Wait until the phone has played everything that was sent."""
        deadline = self._until + 2.0
        while time.time() < deadline and not self._stop.is_set():
            if self._heard >= self._sent:
                break
            time.sleep(0.02)

    def stop(self) -> None:
        self._stop.set()
        self._until = 0.0
        self._send({"type": "stop_sound"})


class Talk:
    """One device's spoken conversation."""

    def __init__(self, core, runtime, send, device: str, local: bool):
        from ..audio.loop import VoiceLoop
        from ..audio.respond import Responder

        self.device = device
        self._send = send
        self._runtime = runtime
        self.mic = PhoneMic()
        self.speaker = PhoneSpeaker(send)
        self.on = False
        responder = Responder(core, runtime.speaker)
        responder.on_stop.append(self.speaker.stop)
        vad = runtime.vad.clone() if getattr(runtime, "vad", None) is not None else None
        self.loop = VoiceLoop(core, runtime.transcriber, runtime.speaker, wake=None,
                              mic=self.mic, player=self.speaker, responder=responder, vad=vad,
                              device=device, local=local, remote=True)
        self.loop.responder.on_stop = [self.speaker.stop]
        self.loop.on_rest = self._rested
        self.loop.start()

    def _use_what_is_loaded(self) -> None:
        """Take the voice parts that have finished loading since this conversation was made.

        The app can be tapped while the models are still loading. Without
        this, a conversation begun then would never get the voice detector,
        and speaking over a reply could not interrupt it (seen in a test).
        """
        runtime, loop = self._runtime, self.loop
        if loop.vad is None and getattr(runtime, "vad", None) is not None:
            loop.vad = runtime.vad.clone()
        if runtime.transcriber is not None:
            loop.transcriber = runtime.transcriber
        if runtime.speaker is not None:
            loop.speaker = loop.responder.speaker = runtime.speaker

    def begin(self) -> None:
        """The user tapped: listen now."""
        self._use_what_is_loaded()
        self.on = True
        self.mic.drain()
        self.loop.push_to_talk()

    def end(self) -> None:
        """The user ended the conversation, or the app closed its microphone."""
        if self.on:
            self.on = False
            self.loop.stop_speaking()

    def stop_reply(self) -> None:
        self.loop.stop_speaking()

    def _rested(self) -> None:
        """Nobody spoke any more: tell the app, so it can close its microphone."""
        if self.on:
            self.on = False
            self._send({"type": "conversation", "on": False, "device": self.device})

    def close(self) -> None:
        self.on = False
        self.loop.stop()
