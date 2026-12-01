"""The voice loop on the laptop.

    wait for the wake phrase or push-to-talk
      -> record until the user stops speaking
      -> voice check (is this the owner?)
      -> speech to text
      -> brain (reply and actions)
      -> speak the reply, sentence by sentence, as it is written

While the assistant is thinking or speaking, the microphone keeps listening
for the stop command only.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from .. import language, prompts
from ..types import Source
from .io import DONE_SOUND, WAKE_SOUND, Mic, Player, loudness, to_float, tone
from .tts import SpeechQueue
from .vad import Endpointer


class VoiceLoop:
    def __init__(self, core, transcriber, speaker, wake=None, mic=None, player=None):
        self.core = core
        self.transcriber = transcriber
        self.speaker = speaker
        self.wake = wake                    # WakeListener, or None for push-to-talk only
        self.mic = mic or Mic()
        self.player = player or Player()
        self.state = "idle"
        self._running = False
        self._thread: threading.Thread | None = None
        self._talk = threading.Event()      # push-to-talk was pressed
        self._stop_talking = threading.Event()
        self._follow_up = False             # listen again without the wake phrase
        self._noise = 150.0                 # how loud the quiet room is

    # --- control ------------------------------------------------------------

    def start(self) -> None:
        self._running = True
        self.mic.start()
        self._thread = threading.Thread(target=self._run, daemon=True, name="voice-loop")
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self.stop_speaking()
        if self._thread:
            self._thread.join(timeout=3)
        self.mic.stop()

    def push_to_talk(self) -> None:
        """Start listening now, without the wake phrase."""
        if self.state in ("thinking", "speaking"):
            self.stop_speaking()
        self._talk.set()

    def stop_speaking(self) -> None:
        """Cut the assistant off mid-sentence."""
        self._stop_talking.set()
        self.player.stop()

    # --- the loop -------------------------------------------------------------

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.core.events.publish("state", state=state)

    def _run(self) -> None:
        while self._running:
            try:
                if not self._wait_for_trigger():
                    continue
                audio = self._record()
                if audio is not None:
                    self._handle(audio)
            except Exception as exc:   # keep the loop alive whatever happens
                self.core.events.publish("error", message=f"Voice loop: {exc}")
                time.sleep(0.5)
            finally:
                self._set_state("idle")

    def _wait_for_trigger(self) -> bool:
        """Block until the wake phrase is heard or push-to-talk is pressed."""
        self._set_state("idle")
        if self._follow_up:
            self._follow_up = False
            return True
        quiet_frames = 0
        while self._running:
            if self._talk.is_set():
                self._talk.clear()
                return True
            frame = self.mic.read(timeout=0.2)
            if frame is None:
                continue
            # Track the room noise slowly, so the recorder knows what "quiet" is.
            level = loudness(frame)
            if level < self._noise * 2.5:
                self._noise = 0.95 * self._noise + 0.05 * max(level, 40.0)
                quiet_frames += 1
            else:
                quiet_frames = 0
            if self.wake and self.core.settings.get("wake_enabled"):
                # In a silent room the spotter is not run at all, to save battery.
                if quiet_frames > 12:
                    continue
                self.wake.sensitivity = float(self.core.settings.get("wake_sensitivity"))
                if self.wake.feed(frame) == "wake":
                    return True
        return False

    def _record(self) -> np.ndarray | None:
        """Record one command. Returns float samples, or None if nobody spoke."""
        self.core.events.publish("wake")
        # The wake sound plays while recording has already begun, so a command
        # spoken right after the wake phrase is not cut off at the start.
        threading.Thread(target=self.player.play, args=(tone(WAKE_SOUND), 24000),
                         daemon=True).start()
        self._set_state("listening")
        self._talk.clear()
        self._stop_talking.clear()
        endpointer = Endpointer(noise=self._noise, ignore_first=0.35)
        last_level = 0.0
        while self._running:
            frame = self.mic.read(timeout=0.5)
            if frame is None:
                continue
            now = time.time()
            if now - last_level > 0.08:        # the orb moves with the voice
                last_level = now
                self.core.events.publish(
                    "level", level=min(1.0, loudness(frame) / 4000.0))
            result = endpointer.feed(frame)
            if result == "timeout" or self._stop_talking.is_set():
                self.player.play(tone(DONE_SOUND), 24000)
                return None
            if result == "done" or self._talk.is_set():
                self._talk.clear()
                break
        return to_float(endpointer.audio())

    def _handle(self, audio: np.ndarray) -> None:
        core = self.core
        self._set_state("thinking")
        started = time.time()
        source = Source(device="laptop", local=True)

        # Voice check: a stranger's voice stops here.
        allowed, score = core.security.voice_allowed(audio, source.device)
        if not allowed:
            core.log.add("voice_check", {"score": round(score, 2)}, "blocked",
                         "voice not recognised", device=source.device)
            core.events.publish("rejected", score=round(score, 2))
            self._speak_fixed(prompts.phrase("en", "not_verified"))
            return

        text, _lang = self.transcriber.transcribe(audio, self._hint_words())
        heard_at = time.time()
        if not text:
            self.player.play(tone(DONE_SOUND), 24000)
            return
        core.events.publish("heard", text=text, device=source.device)

        timing = {"speech_to_text": round(heard_at - started, 2)}
        reply = self.respond(text, source, self._play_local, timing, started)
        if reply is not None and reply.pending:
            self._follow_up = True            # listen for the "yes" or "no" right away

    # --- shared by the laptop loop and by phone requests -------------------------

    def respond(self, text: str, source: Source, play, timing: dict | None = None,
                started: float | None = None, watch_mic: bool = True):
        """Ask the brain and speak its reply through "play" as it is written."""
        core = self.core
        timing = timing if timing is not None else {}
        started = started or time.time()
        self._stop_talking.clear()
        first_sound = {}

        def play_and_time(samples, rate) -> None:
            if "at" not in first_sound:
                first_sound["at"] = time.time()
                timing["first_sound"] = round(first_sound["at"] - started, 2)
                core.events.publish("timing", **timing)
            self._set_state("speaking")
            play(samples, rate)

        speech = SpeechQueue(self.speaker, play_and_time)
        splitter = language.SentenceSplitter(speech.say)
        cancelled = threading.Event()
        result = {}

        def on_text(piece: str) -> None:
            if not cancelled.is_set():
                core.events.publish("reply_part", text=piece, device=source.device)
                splitter.feed(piece)

        def on_reset() -> None:
            splitter.reset()
            speech.forget_waiting()
            core.events.publish("reply_reset", device=source.device)

        def work() -> None:
            try:
                result["reply"] = core.brain.handle(text, source, on_text, on_reset)
            except Exception as exc:
                core.events.publish("error", message=f"Brain: {exc}")
            finally:
                splitter.flush()
                speech.close()

        worker = threading.Thread(target=work, daemon=True)
        worker.start()

        # While thinking and speaking, listen only for the stop command.
        while worker.is_alive() or speech.busy():
            if self._stop_talking.is_set():
                break
            if watch_mic:
                frame = self.mic.read(timeout=0.1)
                if frame is not None and self.wake and self.wake.feed(frame, stop_only=True) == "stop":
                    self._stop_talking.set()
            else:
                time.sleep(0.05)
        if self._stop_talking.is_set():
            cancelled.set()
            speech.cancel()
            self.player.stop()
            core.events.publish("stopped", device=source.device)
        worker.join()
        speech.wait()
        if watch_mic:
            self.mic.drain()                  # forget the echo of our own voice

        reply = result.get("reply")
        if reply is not None:
            timing["total"] = round(time.time() - started, 2)
            core.events.publish("reply", **reply.public(), device=source.device,
                                heard=text, timing=timing)
        return reply

    # --- helpers ----------------------------------------------------------------

    def _play_local(self, samples, rate) -> None:
        self.player.play(samples, rate)

    def _speak_fixed(self, text: str) -> None:
        self._set_state("speaking")
        self.core.events.publish("reply", text=text, provider="", actions=[], pending=None,
                                 ui=None, lang="en", device="laptop", heard="", timing={})
        samples, rate = self.speaker.synth(text)
        if len(samples):
            self.player.play(samples, rate)
        self.mic.drain()

    def _hint_words(self) -> str:
        """Words the speech model should expect: the name, the city, common apps."""
        settings = self.core.settings
        words = [settings.name, "Chrome", "YouTube", "WhatsApp", "Spotify"]
        if settings.get("home_city"):
            words.append(str(settings.get("home_city")))
        return ", ".join(words)
