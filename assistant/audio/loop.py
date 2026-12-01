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

from .. import prompts
from ..types import Source
from .io import DONE_SOUND, WAKE_SOUND, Mic, Player, loudness, to_float, tone
from .respond import Responder
from .vad import Endpointer, EnergyVad

LAPTOP = "laptop"
QUESTION_WAIT = 8.0      # shortest wait for the answer to a "yes or no" question


class VoiceLoop:
    def __init__(self, core, transcriber, speaker, wake=None, mic=None, player=None,
                 responder: Responder | None = None):
        self.core = core
        self.transcriber = transcriber
        self.speaker = speaker
        self.wake = wake                    # WakeListener, or None for push-to-talk only
        self.mic = mic or Mic()
        self.player = player or Player()
        self.responder = responder or Responder(core, speaker)
        self.responder.on_stop.append(self.player.stop)
        self._running = False
        self._thread: threading.Thread | None = None
        self._talk = threading.Event()      # push-to-talk was pressed
        self._cancel_listen = threading.Event()
        self._follow_up = 0.0               # seconds to listen again without the wake phrase
        self._noise = 150.0                 # how loud the quiet room is
        self._zero_frames = 0
        self.silent = False                 # True when the microphone gives only zeros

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
        if self.core.state in ("thinking", "speaking"):
            self.responder.stop()
        self._talk.set()

    def stop_speaking(self) -> None:
        """Cut the assistant off mid-sentence, or stop listening."""
        self._cancel_listen.set()
        self.responder.stop()

    # --- the loop -------------------------------------------------------------

    def _run(self) -> None:
        while self._running:
            try:
                trigger = self._wait_for_trigger()
                if trigger is None:
                    continue
                audio = self._record(follow_up=self._follow_up if trigger == "follow" else 0.0)
                self._follow_up = 0.0
                if audio is not None:
                    self._handle(audio)
            except Exception as exc:   # keep the loop alive whatever happens
                self.core.events.publish("error", message=f"Voice loop: {exc}")
                time.sleep(0.5)
            finally:
                self.core.set_state("idle", LAPTOP)

    def _wait_for_trigger(self) -> str | None:
        """Block until the wake phrase is heard or push-to-talk is pressed.

        Returns "wake", "talk", or "follow" when the assistant should simply
        keep listening after its own reply.
        """
        if self._follow_up > 0:
            return "follow"
        quiet_frames = 0
        while self._running:
            if self._talk.is_set():
                self._talk.clear()
                return "talk"
            frame = self.mic.read(timeout=0.2)
            if frame is None:
                continue
            # A microphone that macOS has not allowed gives pure zeros.
            self._zero_frames = self._zero_frames + 1 if not frame.any() else 0
            if (self._zero_frames > 60) != self.silent:
                self.silent = self._zero_frames > 60
                self.core.events.publish("microphone", silent=self.silent)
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
                heard = self.wake.feed(frame)
                if heard == "stop" and self.core.state != "idle":
                    self.responder.stop()      # a typed command's reply is being spoken
                elif heard == "wake" and self.core.state == "idle":
                    return "wake"
        return None

    def _record(self, follow_up: float = 0.0) -> np.ndarray | None:
        """Record one command. Returns float samples, or None if nobody spoke.

        follow_up: when above zero, this is the quiet listening right after a
        reply. It waits that many seconds, plays no sounds, and goes back to
        idle silently if the user says nothing more.
        """
        settings = self.core.settings
        if not follow_up:
            self.core.events.publish("wake")
            # The wake sound plays while recording has already begun, so a command
            # spoken right after the wake phrase is not cut off at the start.
            threading.Thread(target=self.player.play, args=(tone(WAKE_SOUND), 24000),
                             daemon=True).start()
        self.core.set_state("listening", LAPTOP)
        self._talk.clear()
        self._cancel_listen.clear()
        endpointer = Endpointer(
            EnergyVad(self._noise),
            silence_after=float(settings.get("end_silence_s")),
            start_timeout=follow_up or float(settings.get("listen_start_s")),
            ignore_first=0.35)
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
            if result == "timeout" or self._cancel_listen.is_set():
                if not follow_up:
                    # Nobody spoke: a soft sound says "I stopped listening".
                    self.player.play(tone(DONE_SOUND), 24000)
                return None
            if result == "done" or self._talk.is_set():
                self._talk.clear()
                break
        return to_float(endpointer.audio())

    def _handle(self, audio: np.ndarray) -> None:
        core = self.core
        core.set_state("thinking", LAPTOP)
        started = time.time()
        source = Source(device=LAPTOP, local=True)

        # Voice check: a stranger's voice stops here.
        allowed, score = core.security.voice_allowed(audio, source.device)
        if not allowed:
            core.log.add("voice_check", {"score": round(score, 2)}, "blocked",
                         "voice not recognised", device=source.device)
            core.events.publish("rejected", score=round(score, 2), device=LAPTOP)
            self._speak_fixed(prompts.phrase("en", "not_verified"))
            return

        text, _lang = self.transcriber.transcribe(audio, hint_words(core.settings))
        if not text:
            self.player.play(tone(DONE_SOUND), 24000)
            return
        core.events.publish("heard", text=text, device=source.device)

        timing = {"speech_to_text": round(time.time() - started, 2)}
        reply = self.responder.respond(text, source, self.player.play, timing, started,
                                       poll=self._poll_for_stop)
        self.mic.drain()                      # forget the echo of our own voice
        if reply is None or self.responder.was_stopped:
            return
        # Keep listening for a moment, so a follow-up needs no wake phrase.
        self._follow_up = float(core.settings.get("followup_s"))
        if reply.pending:
            # A "yes or no" question is waiting: always listen for the answer.
            self._follow_up = max(self._follow_up, QUESTION_WAIT)

    def _poll_for_stop(self) -> bool:
        """Called while thinking and speaking: True if "<name> stop" was heard."""
        frame = self.mic.read(timeout=0.1)
        if frame is None or self.wake is None:
            return False
        return self.wake.feed(frame, stop_only=True) == "stop"

    def _speak_fixed(self, text: str) -> None:
        self.core.set_state("speaking", LAPTOP)
        self.core.events.publish("reply", text=text, provider="", actions=[], pending=None,
                                 ui=None, lang="en", device=LAPTOP, heard="", timing={},
                                 stopped=False)
        samples, rate = self.speaker.synth(text)
        if len(samples):
            self.player.play(samples, rate)
        self.mic.drain()


def hint_words(settings) -> str:
    """Words the speech model should expect: the name, the city, common apps."""
    words = [settings.name, "Chrome", "YouTube", "WhatsApp", "Spotify"]
    if settings.get("home_city"):
        words.append(str(settings.get("home_city")))
    if settings.get("extra_words"):
        words.append(str(settings.get("extra_words")))
    return ", ".join(words)
