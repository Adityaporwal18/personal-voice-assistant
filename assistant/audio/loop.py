"""The voice loop on the laptop.

    wait for the wake phrase or push-to-talk
      -> record until the user stops speaking
      -> voice check (is this the owner?)
      -> speech to text
      -> brain (reply and actions)
      -> speak the reply, sentence by sentence, as it is written
      -> keep listening a few seconds for a follow-up

While the assistant is speaking, the microphone keeps listening. If the user
starts to talk, the voice stops at once and the assistant listens (this is
called "barge-in"). The echo canceller removes the assistant's own voice
from the microphone first, so it does not interrupt itself.
"""

from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np

from .. import language, prompts, understand
from ..types import Source
from .io import DONE_SOUND, WAKE_SOUND, Mic, Player, loudness, to_float, tone
from .respond import Responder
from .vad import Endpointer, EnergyVad

LAPTOP = "laptop"
QUESTION_WAIT = 8.0      # shortest wait for the answer to a "yes or no" question

# Barge-in. A frame counts as "the user is speaking" when all three hold:
#   - the voice detector is sure it is speech,
#   - it is loud enough to be a person near the laptop, and
#   - it does not rise and fall like the sound the speakers are playing.
# Three of the last four frames must count (about a quarter of a second).
# These numbers come from measurements on this laptop at full volume: what
# the echo canceller lets through of the assistant's own voice is quieter,
# shorter and follows the speakers, so it does not pass.
BARGE_SPEECH = 0.75
BARGE_LOUDNESS = 250.0
BARGE_ECHO = 0.6
BARGE_WINDOW = 4
BARGE_NEEDED = 3


class VoiceLoop:
    def __init__(self, core, transcriber, speaker, wake=None, mic=None, player=None,
                 responder: Responder | None = None, vad=None):
        self.core = core
        self.transcriber = transcriber
        self.speaker = speaker
        self.wake = wake                    # WakeListener, or None for push-to-talk only
        self.mic = mic or Mic()
        self.player = player or Player()
        self.vad = vad                      # SileroVad, or None to go by loudness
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
        # Barge-in: the last second of sound, and how long speech has lasted.
        # "Test wake word": until this time, wake-ups are only shown, not acted on.
        self.wake_test_until = 0.0
        # A request from another part of the app to record a short clip.
        self._capture: dict | None = None
        # How loud the user's own voice is (learned from the wake phrase and
        # from each command), and when that was last heard.
        self._asked = False                 # the last reply was a question to the user
        self._user_level = 0.0
        self._user_level_at = 0.0
        self._woke_by_voice = False
        # The live microphone meter in Settings is shown until this time.
        self.meter_until = 0.0
        self._meter_count = 0
        fresh = getattr(vad, "clone", None)
        self._meter_vad = fresh() if fresh else None
        if wake is not None:
            wake.on_heard = self._wake_heard
        self._recent: deque = deque(maxlen=12)
        self._barge_hits: deque = deque(maxlen=BARGE_WINDOW)
        self._interruption: list[np.ndarray] | None = None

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
            self._thread.join(timeout=1.5)
        self.mic.stop()

    def push_to_talk(self) -> None:
        """Start listening now, without the wake phrase."""
        if self.core.state in ("thinking", "speaking"):
            self.responder.stop()
        elif self.core.state == "idle":
            # Pressing the button right after a phrase was turned down means the
            # wake listener missed the user. Note it, so the level can be tuned.
            self.core.wake_log.mark_missed()
        self._talk.set()

    def capture(self, seconds: float, timeout: float = 8.0) -> np.ndarray:
        """Record a short clip through the loop's own microphone.

        Used for "Train my wake word" and for voice samples, so they get the
        same cleaned sound as real commands. The wake listener pauses while
        the clip is recorded.
        """
        request = {"frames": [], "needed": int(seconds * 16000 / len_frame()) + 1,
                   "done": threading.Event()}
        self._capture = request
        if not request["done"].wait(seconds + timeout):
            self._capture = None
            raise RuntimeError("The microphone is busy. Try again in a moment.")
        return to_float(np.concatenate(request["frames"]))

    def _wake_heard(self, info: dict) -> None:
        """The wake listener noticed something: keep it for tuning, and show it in a test."""
        self.core.wake_log.add(info)
        self.core.events.publish("wake_heard", heard=info["heard"], score=info["score"],
                                 decision=info["decision"], checked=info["checked"],
                                 test=time.time() < self.wake_test_until)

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
                # "Addressed" means the user clearly spoke to the assistant: with the
                # wake phrase, the button, an interruption, or to answer a question.
                addressed = (trigger != "follow" or self._interruption is not None
                             or self.core.brain.pending() is not None or self._asked)
                self._asked = False
                audio = self._record(follow_up=self._follow_up if trigger == "follow" else 0.0)
                self._follow_up = 0.0
                if audio is not None:
                    self._handle(audio, addressed)
                elif trigger == "wake":
                    # It woke up and nobody spoke: a false wake.
                    self.core.wake_log.mark_false_wake()
            except Exception as exc:   # keep the loop alive whatever happens
                self.core.events.publish("error", message=f"Voice loop: {exc}")
                time.sleep(0.5)
            finally:
                self.core.set_state("idle", LAPTOP)

    def _wait_for_trigger(self) -> str | None:
        """Block until the wake phrase is heard or push-to-talk is pressed.

        Returns "wake", "talk", or "follow" when the assistant should simply
        keep listening (after its own reply, or after an interruption).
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
            if self._capture is not None:
                self._fill_capture(frame)
                continue
            if time.time() < self.meter_until:
                self._show_level(frame)
            # A microphone that macOS has not allowed gives pure zeros.
            self._zero_frames = self._zero_frames + 1 if not frame.any() else 0
            if (self._zero_frames > 60) != self.silent:
                self.silent = self._zero_frames > 60
                self.core.events.publish("microphone", silent=self.silent)
            # A reply to a typed command is being spoken: the user may interrupt it.
            if self._speaking_here() and self._barged_in(frame):
                self.responder.stop()
                self._follow_up = QUESTION_WAIT
                return "follow"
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
                self.wake.threshold = float(self.core.settings.get("wake_threshold"))
                heard = self.wake.feed(frame)
                if heard == "stop" and self.core.state != "idle":
                    self.responder.stop()      # a typed command's reply is being spoken
                elif heard == "wake" and time.time() < self.wake_test_until:
                    self.player.play(tone(WAKE_SOUND), 24000)    # a test: only show it
                elif heard == "wake" and self.core.state == "idle":
                    self._woke_by_voice = True
                    if getattr(self.wake, "command_follows", False):
                        # The user went straight on with the command. Keep the
                        # last moments of sound, so its first word is not lost.
                        self._interruption = list(self._recent_wake(4))
                    return "wake"
        return None

    def _recent_wake(self, frames: int) -> list:
        ring = getattr(self.wake, "_ring", None)
        return list(ring)[-frames:] if ring else []

    def _show_level(self, frame: np.ndarray) -> None:
        """The live microphone meter in Settings: loudness, and "is this a voice"."""
        self._meter_count += 1
        if self._meter_count % 2:
            return
        speech = self._meter_vad.feed(frame) if self._meter_vad is not None else None
        self.core.events.publish(
            "mic_level", level=round(min(1.0, loudness(frame) / 6000.0), 3),
            speech=None if speech is None else round(speech, 2))

    def _fill_capture(self, frame: np.ndarray) -> None:
        request = self._capture
        request["frames"].append(frame)
        if len(request["frames"]) >= request["needed"]:
            self._capture = None
            if self.wake is not None:
                self.wake.reset()
            request["done"].set()

    def _record(self, follow_up: float = 0.0) -> np.ndarray | None:
        """Record one command. Returns float samples, or None if nobody spoke.

        follow_up: when above zero, this is the quiet listening right after a
        reply. It waits that many seconds, plays no sounds, and goes back to
        idle silently if the user says nothing more.
        """
        settings = self.core.settings
        # When the user interrupted, or went straight on after the wake phrase,
        # their first words are already recorded.
        before, self._interruption = self._interruption, None
        if not follow_up:
            self.core.events.publish("wake")
            # The wake sound plays while recording has already begun, so a command
            # spoken right after the wake phrase is not cut off at the start.
            threading.Thread(target=self.player.play, args=(tone(WAKE_SOUND), 24000),
                             daemon=True).start()
        self.core.set_state("listening", LAPTOP)
        self._talk.clear()
        self._cancel_listen.clear()
        # The Silero voice detector decides where speech starts and ends. Without
        # it, loudness is used.
        fresh = getattr(self.vad, "clone", None)
        endpointer = Endpointer(
            fresh() if fresh else EnergyVad(self._noise),
            silence_after=float(settings.get("end_silence_s")),
            start_timeout=follow_up or float(settings.get("listen_start_s")),
            ignore_first=0.0 if before else 0.35,
            before=before, near_level=self._near_level())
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
        # Remember how loud the user's voice was, for the next recording.
        level = endpointer.user_level()
        if level:
            self._user_level, self._user_level_at = level, time.time()
        return to_float(endpointer.audio())

    def _near_level(self) -> float | None:
        """How loud the user's voice is, if it was heard in the last few minutes.

        After the wake phrase it is taken from the phrase itself. The
        recorder then ignores voices that are much quieter (a video, people
        in the next room).
        """
        ring = getattr(self.wake, "_ring", None) if self.wake is not None else None
        if self._woke_by_voice and ring:
            self._woke_by_voice = False
            levels = sorted(loudness(frame) for frame in list(ring)[-12:])
            if levels and levels[-1] > 0:
                self._user_level = levels[int(len(levels) * 0.8)]
                self._user_level_at = time.time()
        if self._user_level and time.time() - self._user_level_at < 300:
            return self._user_level
        return None

    def _handle(self, audio: np.ndarray, addressed: bool = True) -> None:
        """Handle one recording.

        addressed: False for sound picked up while listening for a follow-up.
        If that turns out to be nothing (noise, or somebody else talking), the
        assistant stays quiet instead of answering.
        """
        core = self.core
        core.set_state("thinking", LAPTOP)
        started = time.time()
        source = Source(device=LAPTOP, local=True)

        # Voice check: a stranger's voice stops here.
        allowed, score = core.security.voice_allowed(audio, source.device, count=addressed)
        if not allowed:
            locked = core.security.pin_needed(source.device)
            core.log.add("voice_check", {"score": round(score, 2)}, "blocked",
                         "three failed voice checks: PIN needed" if locked
                         else "voice not recognised", device=source.device)
            if addressed:
                core.events.publish("rejected", score=round(score, 2), device=LAPTOP,
                                    pin_needed=locked)
                lang = core.reply_lang(LAPTOP)
                self._speak_fixed(prompts.phrase(lang, "voice_locked" if locked
                                                 else "not_verified"))
            return

        heard = self._hear(audio)
        text = heard[0]
        if not text:
            if addressed:
                self.player.play(tone(DONE_SOUND), 24000)
            return
        # Which engine heard it, and how sure it was (shown on the Activity screen).
        source.heard = heard.public() if hasattr(heard, "public") else None
        if language.is_stop_command(text, core.settings.name):
            # "Stop", "chup", "bas": the voice is already off. Nothing else to do,
            # unless a question is waiting, which the brain then cancels.
            self.responder.stop()
            if core.brain.pending() is None:
                core.events.publish("stopped", device=LAPTOP)
                return
        core.events.publish("heard", text=text, device=source.device, stt=source.heard)

        timing = {"speech_to_text": round(time.time() - started, 2)}
        self._barge_hits.clear()
        self._recent.clear()
        reply = self.responder.respond(text, source, self.player.play, timing, started,
                                       poll=self._poll_while_busy)
        if self._interruption is not None:
            # The user spoke over the reply: listen to them now.
            self._follow_up = QUESTION_WAIT
            return
        self.mic.drain()                      # forget the echo of our own voice
        if reply is None or reply.stopped or self.responder.was_stopped:
            return
        # Keep listening for a moment, so a follow-up needs no wake phrase.
        self._follow_up = float(core.settings.get("followup_s"))
        self._asked = bool(reply.expects_answer)
        if reply.pending or reply.expects_answer:
            # A question is waiting: always listen for the answer.
            self._follow_up = max(self._follow_up, QUESTION_WAIT)

    def _hear(self, audio: np.ndarray):
        """Speech to text, with the expected words and the user's usual language as hints."""
        core = self.core
        try:
            return self.transcriber.transcribe(audio, understand.hint_words(core),
                                               likely=core.reply_lang(LAPTOP))
        except TypeError:
            return self.transcriber.transcribe(audio, understand.hint_words(core))

    # --- while the assistant is thinking and speaking ---------------------------

    def _poll_while_busy(self) -> bool:
        """Called again and again while thinking and speaking.

        Returns True when the reply must stop: the user said "<name> stop",
        or started to talk over it.
        """
        frame = self.mic.read(timeout=0.1)
        if frame is None:
            return False
        if self.wake is not None and self.wake.feed(frame, stop_only=True) == "stop":
            return True
        return self._speaking_here() and self._barged_in(frame)

    def _speaking_here(self) -> bool:
        """True while a reply is being spoken on the laptop speakers."""
        return self.core.state == "speaking" and self.core.state_device == LAPTOP

    def can_barge_in(self) -> bool:
        """Barge-in needs the echo canceller. Without it the assistant would
        hear its own voice and interrupt itself."""
        frontend = getattr(self.mic, "frontend", None)
        return bool(self.vad is not None and frontend is not None
                    and getattr(frontend, "echo", False)
                    and self.core.settings.get("barge_in"))

    def _barged_in(self, frame: np.ndarray) -> bool:
        """True when the user has clearly started to speak over the assistant."""
        if not self.can_barge_in():
            return False
        self._recent.append(frame)
        speech = self.vad.feed(frame)
        self._barge_hits.append(
            speech >= BARGE_SPEECH and loudness(frame) >= BARGE_LOUDNESS
            and self.mic.frontend.echo_likeness() < BARGE_ECHO)
        if sum(self._barge_hits) < BARGE_NEEDED:
            return False
        # Keep the last moments of sound: they hold the user's first words.
        self._interruption = list(self._recent)[-(BARGE_WINDOW + 3):]
        self._barge_hits.clear()
        self._recent.clear()
        self.core.events.publish("interrupted", device=LAPTOP)
        return True

    def _speak_fixed(self, text: str) -> None:
        self.core.set_state("speaking", LAPTOP)
        self.core.events.publish("reply", text=text, provider="", actions=[], pending=None,
                                 ui=None, lang=language.voice_lang(text), device=LAPTOP,
                                 heard="", timing={}, stopped=False)
        if not self.core.settings.get("silent_mode"):
            samples, rate = self.speaker.synth(text)
            if len(samples):
                self.player.play(samples, rate)
        self.mic.drain()


def len_frame() -> int:
    from .io import FRAME

    return FRAME
