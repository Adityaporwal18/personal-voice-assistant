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

# Speed. The assistant must wait 1.5 seconds of silence before it knows the
# command is over. That time is not wasted: after this much silence it starts
# the voice check, speech to text and the AI on what it has so far. If the
# user goes on talking, that work is thrown away.
AHEAD_AFTER = 0.3        # seconds of silence before starting ahead
PARTIAL_EVERY = 1.3      # seconds between live transcripts while the user speaks


class _Ahead:
    """Work started during the user's pause, for the recording made so far."""

    def __init__(self):
        self.cancelled = False
        self.done = threading.Event()
        self.ready = threading.Event()       # the transcript is there and the AI has been asked
        self.score: float | None = None      # the voice score, if a check was needed
        self.rejected = False                # the voice did not match: nothing more was done
        self.heard = None                    # the transcript
        self.thought = False                 # the AI was asked too
        self.took = 0.0

# Barge-in. A frame counts as "the user is speaking" when all three hold:
#   - the voice detector is sure it is speech,
#   - it is loud enough to be a person near the laptop, and
#   - it does not rise and fall like the sound the speakers are playing.
# Five of the last six frames must count: about 0.4 seconds of real speech.
#
# While the assistant speaks, the bar is higher than for a normal command
# (0.85 instead of 0.5), because the echo canceller now and then lets a
# little of the assistant's own voice through. With the earlier rule (0.75,
# three frames of four) that leftover stopped a 60 second reply near its end.
BARGE_SPEECH = 0.85
BARGE_LOUDNESS = 300.0
BARGE_ECHO = 0.6
BARGE_WINDOW = 6
BARGE_NEEDED = 5

# A short word. "Stop", "chup" or "bas" last only a quarter of a second, so
# the rule above does not catch them (measured: a lone "stop" was missed).
# They are judged by what was said instead: when a short, loud bit of speech
# ends, the speech model on this laptop reads the last second. If it is a
# stop word, the reply stops. Anything else is ignored, so a leftover of the
# assistant's own voice cannot stop it this way.
SHORT_SPEECH = 0.75      # a frame at least this sure, and BARGE_LOUDNESS loud, may be a word
SHORT_WINDOW = 5
SHORT_NEEDED = 3
SHORT_EVERY = 1.2        # at most one such check in this many seconds
STOP_HINT = "stop, quiet, chup, bas, ruk jao"


class VoiceLoop:
    """One spoken conversation partner: the laptop itself, or a phone.

    For the laptop, "mic" is the laptop microphone and "player" the laptop
    speakers. For a phone (remote=True) the sound comes and goes over the
    live connection (see server/talk.py), there is no wake phrase, and a tap
    in the app takes its place. Everything else is the same code: the
    waiting times, interrupting, the stop words, silent mode, the voice lock.
    """

    def __init__(self, core, transcriber, speaker, wake=None, mic=None, player=None,
                 responder: Responder | None = None, vad=None, device: str = LAPTOP,
                 local: bool = True, remote: bool = False):
        self.core = core
        self.device = device                # whose conversation this is
        self.local = local                  # the device is the laptop itself
        self.remote = remote                # the microphone is not the laptop's
        self.on_rest = None                 # called when the loop stops listening (see _run)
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
        self._mic_closed = False            # the microphone is closed because it is muted
        self._mic_retry_at = 0.0            # when to try opening a dead microphone again
        self._wake_errors: list[float] = [] # when the wake listener last crashed
        self.restarts = {"microphone": 0, "wake": 0}
        self._ahead: _Ahead | None = None   # work started during the pause that ended the command
        self._partial_busy = threading.Event()
        self._silence_wait = 0.0            # how long the pause was that ended the last recording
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
        # A reply that was cut off by an interruption: what was left to say, and
        # the words that were being spoken. If the interruption has no words in
        # it (or only the assistant's own), the reply is carried on.
        self._cut_rest = ""
        self._cut_words = ""
        self._interrupted = False           # the next recording is what interrupted a reply
        # The check for a short stop word said over a reply (see SHORT_SPEECH).
        self._short_hits: deque = deque(maxlen=SHORT_WINDOW)
        self._short_at = 0.0
        self._short_busy = threading.Event()
        self._short_stop = threading.Event()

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

    @property
    def state(self) -> str:
        """What the assistant is doing for this loop's device."""
        return self.core.state_of(self.device)

    def push_to_talk(self) -> None:
        """Start listening now, without the wake phrase."""
        if self.muted():
            return                     # the app shows that the microphone is muted
        if self.state in ("thinking", "speaking"):
            self.responder.stop()
        elif self.state == "idle" and not self.remote:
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
                else:
                    self._cut_rest = self._cut_words = ""
                    self._interrupted = False
                if audio is None and trigger == "wake":
                    # It woke up and nobody spoke: a false wake.
                    self.core.wake_log.mark_false_wake()
            except Exception as exc:   # keep the loop alive whatever happens
                self.core.events.publish("error", message=f"Voice loop: {exc}")
                self._note("voice_loop", "failed", f"an error was caught and the loop went on: {exc}")
                time.sleep(0.5)
            finally:
                self.core.set_state("idle", self.device)
                if self._follow_up <= 0 and self.on_rest is not None and self._running:
                    self.on_rest()        # nothing more is listened for until the next trigger

    # --- staying alive -----------------------------------------------------------

    def muted(self) -> bool:
        # "Muted" is about the laptop microphone. A phone closes its own.
        return not self.remote and bool(self.core.settings.get("mic_muted"))

    def _follow_mute(self) -> bool:
        """Close the microphone while it is muted, and open it again after. True while muted.

        Closing it (not just ignoring its sound) makes the orange microphone
        dot of macOS go away, so "muted" can be trusted.
        """
        closer = getattr(self.mic, "close_stream", None)
        if self.muted():
            if not self._mic_closed:
                self._mic_closed = True
                if closer:
                    before = getattr(self.mic, "stuck", 0)
                    closer()
                    if getattr(self.mic, "stuck", 0) > before:
                        self._note("microphone", "failed", "macOS did not close the microphone "
                                   "in time. It is not listened to, but its light may stay on "
                                   "until the assistant is restarted.")
            return True
        if self._mic_closed:
            self._mic_closed = False
            self._open_mic("unmuted")
        return False

    def _open_mic(self, why: str) -> bool:
        try:
            if hasattr(self.mic, "restart"):
                self.mic.restart()
            else:
                self.mic.start()
            return True
        except Exception as exc:
            self._note("microphone", "failed", f"could not open the microphone ({why}): {exc}")
            return False

    def _note(self, part: str, status: str, detail: str) -> None:
        """Write a line about the microphone or wake listener in the log, and tell the app."""
        self.core.log.add(part, {}, status, detail[:200], device=self.device)
        self.core.events.publish("health", part=part, status=status, detail=detail[:200])

    def _check_mic(self) -> None:
        """The microphone gave no sound for three seconds: open it again."""
        alive = getattr(self.mic, "alive", None)
        if alive is None or alive() or time.time() < self._mic_retry_at:
            return
        self._mic_retry_at = time.time() + 5.0        # at most one try every five seconds
        if self._open_mic("it stopped giving sound"):
            self.restarts["microphone"] += 1
            self._note("microphone", "done", "the microphone had stopped and was restarted")

    def _hear_wake(self, frame: np.ndarray, stop_only: bool = False) -> str | None:
        """Give a frame to the wake listener. If it crashes, set it up again and go on."""
        try:
            return self.wake.feed(frame, stop_only) if stop_only else self.wake.feed(frame)
        except Exception as exc:
            now = time.time()
            self._wake_errors = [t for t in self._wake_errors if now - t < 60] + [now]
            if len(self._wake_errors) > 3:
                # It keeps crashing: stop using it. Push-to-talk still works.
                self._note("wake", "failed", f"the wake listener keeps failing and is off: {exc}")
                self.wake = None
                return None
            try:
                self.wake.set_name(self.core.settings.name,
                                   str(self.core.settings.get("wake_sounds_like")))
                self.restarts["wake"] += 1
                self._note("wake", "done", f"the wake listener crashed and was restarted: {exc}")
            except Exception as again:
                self._note("wake", "failed", f"the wake listener could not be restarted: {again}")
                self.wake = None
            return None

    def _wait_for_trigger(self) -> str | None:
        """Block until the wake phrase is heard or push-to-talk is pressed.

        Returns "wake", "talk", or "follow" when the assistant should simply
        keep listening (after its own reply, or after an interruption).
        """
        if self._follow_up > 0 and not self.muted():
            return "follow"
        self._follow_up = 0.0
        quiet_frames = 0
        while self._running:
            if self._follow_mute():
                # Muted: nothing is heard, not even the wake phrase or the button.
                self._talk.clear()
                time.sleep(0.2)
                continue
            if self._talk.is_set():
                self._talk.clear()
                return "talk"
            frame = self.mic.read(timeout=0.2)
            if frame is None:
                self._check_mic()
                continue
            if self._capture is not None:
                self._fill_capture(frame)
                continue
            if time.time() < self.meter_until:
                self._show_level(frame)
            # A microphone that macOS has not allowed gives pure zeros.
            self._zero_frames = self._zero_frames + 1 if not frame.any() else 0
            if (self._zero_frames > 60) != self.silent and not self.remote:
                self.silent = self._zero_frames > 60
                self.core.events.publish("microphone", silent=self.silent)
            # A reply to a typed command is being spoken: the user may interrupt it.
            if self._speaking_here() and self._barged_in(frame):
                self.responder.stop()
                self._follow_up = QUESTION_WAIT
                return "follow"
            if self._take_short_stop():
                self.responder.stop()          # "stop" was said over it: just be quiet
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
                heard = self._hear_wake(frame)
                if heard == "stop" and self.state != "idle":
                    self.responder.stop()      # a typed command's reply is being spoken
                elif heard == "wake" and time.time() < self.wake_test_until:
                    self._beep(WAKE_SOUND)                       # a test: only show it
                elif heard == "wake" and self.state == "idle":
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
            self.core.events.publish("wake", device=self.device)
            if settings.get("sound_wake"):
                # The wake sound plays while recording has already begun, so a command
                # spoken right after the wake phrase is not cut off at the start.
                threading.Thread(target=self._beep, args=(WAKE_SOUND,), daemon=True,
                                 name="wake-sound").start()
        self.core.set_state("listening", self.device)
        # What the user is looking at right now ("close this", "save this").
        threading.Thread(target=self.core.screen.note, daemon=True, name="front-app").start()
        self._talk.clear()
        self._cancel_listen.clear()
        # The Silero voice detector decides where speech starts and ends. Without
        # it, loudness is used.
        fresh = getattr(self.vad, "clone", None)
        near = self._near_level()

        def new_endpointer(first_words=None, ignore: float = 0.0) -> Endpointer:
            return Endpointer(
                fresh() if fresh else EnergyVad(self._noise),
                silence_after=float(settings.get("end_silence_s")),
                start_timeout=follow_up or float(settings.get("listen_start_s")),
                ignore_first=ignore, before=first_words, near_level=near)

        endpointer = new_endpointer(before, 0.0 if before or not settings.get("sound_wake")
                                    else 0.35)
        last_level = last_partial = 0.0
        ahead: _Ahead | None = None
        self._ahead = None
        held = False
        last_sound = time.time()
        while self._running:
            frame = self.mic.read(timeout=0.5)
            if frame is None:
                self._check_mic()
                if self.muted():
                    return None                # muted in the middle of a command
                if self.remote and (time.time() - last_sound > 4.0
                                    or self._cancel_listen.is_set()):
                    return None                # the phone's microphone or connection went away
                continue
            last_sound = time.time()
            if self._other_voice():
                # The assistant is speaking (the reply to a typed command, or
                # a reminder). The waiting time stands still until it has
                # finished, and its voice is not taken for a command.
                held = True
                continue
            if held:
                held = False
                self._settle()
                self.mic.drain()
                if not endpointer.started:
                    endpointer = new_endpointer()     # the waiting time starts again
                self.core.set_state("listening", self.device)
                continue
            now = time.time()
            if now - last_level > 0.08 and not self.remote:    # the orb moves with the voice
                last_level = now
                self.core.events.publish(
                    "level", level=min(1.0, loudness(frame) / 4000.0))
            result = endpointer.feed(frame)
            if result == "timeout" or self._cancel_listen.is_set():
                if ahead is not None:
                    ahead.cancelled = True
                if not follow_up:
                    self._idle_sound()         # nobody spoke (only if switched on in Settings)
                return None
            if result == "done" or self._talk.is_set():
                self._talk.clear()
                break
            if not endpointer.started:
                continue
            if endpointer.silence == 0.0:
                if ahead is not None:
                    ahead.cancelled, ahead = True, None       # the user went on talking
                if settings.get("live_transcript") and now - last_partial > PARTIAL_EVERY:
                    last_partial = now
                    self._show_partial(endpointer.audio())
            elif (ahead is None and endpointer.silence >= AHEAD_AFTER
                  and endpointer.speech_seconds >= 0.3 and settings.get("think_ahead")):
                ahead = self._start_ahead(endpointer.audio())
        self._ahead = ahead
        self._silence_wait = endpointer.silence
        # Remember how loud the user's voice was, for the next recording.
        level = endpointer.user_level()
        if level:
            self._user_level, self._user_level_at = level, time.time()
        return to_float(endpointer.audio())

    def _other_voice(self) -> bool:
        """True while the assistant speaks on the laptop for another reason than this command."""
        if self.state in ("thinking", "speaking"):
            return True
        return bool(getattr(self.player, "voice_playing", False))

    def _settle(self) -> None:
        """Wait until the last sound has really left the speakers."""
        settle = getattr(self.player, "settle", None)
        if settle:
            settle()

    def _beep(self, sound: list[float]) -> None:
        """Play one of the short sounds. It is marked as "not the voice"."""
        try:
            self.player.play(tone(sound), 24000, voice=False)
        except TypeError:
            self.player.play(tone(sound), 24000)

    def _idle_sound(self) -> None:
        """The soft "I stopped listening" sound. Off unless the user switched it on."""
        if self.core.settings.get("sound_idle"):
            self._beep(DONE_SOUND)

    def _show_partial(self, pcm: np.ndarray) -> None:
        """Show the words so far on the Home screen, while the user is still speaking.

        The laptop's own speech model does this, in the background, and only
        if the last one has finished. The final text may differ.
        """
        if self._partial_busy.is_set() or not hasattr(self.transcriber, "ready"):
            return
        self._partial_busy.set()

        def work() -> None:
            try:
                heard = self.transcriber.transcribe(
                    to_float(pcm), understand.hint_words(self.core), local_only=True,
                    likely=self.core.reply_lang(self.device))
                if heard[0] and self.state == "listening":
                    self.core.events.publish("partial", text=heard[0], device=self.device)
            except Exception:
                pass                       # a live preview must never break the recording
            finally:
                self._partial_busy.clear()

        threading.Thread(target=work, daemon=True, name="live-transcript").start()

    def _start_ahead(self, pcm: np.ndarray) -> _Ahead:
        """The user has paused. Start on what was said so far (see AHEAD_AFTER above).

        Order: voice check, speech to text, then the AI's choice. Nothing is
        run and nothing is saved here. A voice that does not match stops the
        work before any speech leaves the laptop.
        """
        ahead = _Ahead()
        core = self.core

        def work() -> None:
            started = time.time()
            try:
                audio = to_float(pcm)
                security = core.security
                if security.pin_needed(self.device):
                    ahead.rejected = True
                    return
                if security.voice_check_needed(audio, self.device):
                    ahead.score = security.voice.score(audio)
                    if ahead.score < float(core.settings.get("voice_threshold")):
                        ahead.rejected = True
                        return
                if ahead.cancelled:
                    return
                ahead.heard = self._hear(audio)
                text = ahead.heard[0]
                live = None
                if text and not ahead.cancelled:
                    stt = ahead.heard.public() if hasattr(ahead.heard, "public") else None
                    live = core.brain.begin_ahead(
                        text, Source(device=self.device, local=self.local, heard=stt))
                # From here on the recording's end need not wait for this work:
                # the AI's answer is handed over while it is still being written.
                ahead.ready.set()
                if live is not None:
                    ahead.thought = core.brain.run_ahead(live)
                    # If the AI's answer is plain words, make the sound of its
                    # first sentence now too. It is then ready the moment the
                    # recording ends.
                    words = core.brain.ahead_text(text, self.device)
                    if words and not ahead.cancelled and not core.settings.get("silent_mode"):
                        first: list[str] = []
                        splitter = language.SentenceSplitter(first.append)
                        splitter.feed(words)
                        splitter.flush()
                        if first:
                            self.speaker.synth(first[0])
            except Exception:
                ahead.heard = None         # the normal path will do the work again
            finally:
                ahead.took = time.time() - started
                ahead.ready.set()
                ahead.done.set()

        threading.Thread(target=work, daemon=True, name="think-ahead").start()
        return ahead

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
        core.set_state("thinking", self.device)
        started = time.time()
        source = Source(device=self.device, local=self.local)
        # If this recording is what interrupted a reply: what was left to say.
        cut_rest, self._cut_rest = self._cut_rest, ""
        cut_words, self._cut_words = self._cut_words, ""
        interrupted, self._interrupted = self._interrupted, False
        # Work that was started during the pause (voice score, transcript, AI choice).
        ahead, self._ahead = self._ahead, None
        if ahead is not None and not ahead.cancelled:
            ahead.ready.wait(timeout=12)
        else:
            ahead = None

        # Voice check: a stranger's voice stops here.
        allowed, score = core.security.voice_allowed(
            audio, source.device, count=addressed, score=ahead.score if ahead else None)
        if not allowed:
            locked = core.security.pin_needed(source.device)
            core.log.add("voice_check", {"score": round(score, 2)}, "blocked",
                         "three failed voice checks: PIN needed" if locked
                         else "voice not recognised", device=source.device)
            if addressed:
                # Keep the sound and a photo of whoever tried (see security/intruders.py).
                core.intruders.alert("voice", self.device, score, audio, take_photo=self.local)
                core.events.publish("rejected", score=round(score, 2), device=self.device,
                                    pin_needed=locked)
                lang = core.reply_lang(self.device)
                self._speak_fixed(prompts.phrase(lang, "voice_locked" if locked
                                                 else "not_verified"))
            return

        checked = time.time()
        try:
            heard = (ahead.heard if ahead is not None and ahead.heard is not None
                     else self._hear(audio))
        except Exception as exc:
            # Speech to text failed (both the cloud and the laptop model): say so.
            self._note("speech_to_text", "failed", str(exc))
            if addressed:
                self._speak_fixed(prompts.phrase(core.reply_lang(self.device), "not_heard"))
            return
        text = heard[0]
        if cut_rest and (not text or language.own_words(text, cut_words)):
            # The "interruption" had no words in it, or only the assistant's own
            # (a cough, a noise, a little of its own voice in the microphone).
            # Carry on with the reply, from the sentence that was cut.
            core.log.add("barge_in", {"heard": text[:80]}, "done",
                         "nothing was said: the reply was carried on", device=self.device)
            self._carry_on(cut_rest, source)
            return
        if not text:
            if addressed:
                self._idle_sound()
            return
        if interrupted and self._meant_stop(audio, text):
            # A short word said over the reply, and it was a stop word. (Such a
            # short sound is easily misheard: see _meant_stop.)
            core.log.add("stop_word", {"heard": text[:40]}, "done",
                         "said while the assistant was speaking", device=self.device)
            self.responder.stop()
            core.events.publish("stopped", device=self.device)
            return
        # Which engine heard it, and how sure it was (shown on the Activity screen).
        source.heard = heard.public() if hasattr(heard, "public") else None
        if language.is_stop_command(text, core.settings.name):
            # "Stop", "chup", "bas": the voice is already off. Nothing else to do,
            # unless a question is waiting, which the brain then cancels.
            self.responder.stop()
            if core.brain.pending() is None:
                core.events.publish("stopped", device=self.device)
                return
        core.events.publish("heard", text=text, device=source.device, stt=source.heard)

        # How long each step took, counted from the moment the recording ended.
        # (Steps done during the pause show up as almost zero.)
        early = bool(ahead is not None and ahead.heard is not None)
        timing = {"wait_for_silence": round(self._silence_wait, 2),
                  "started_in_pause": early}
        if early:
            # Voice check, speech to text and the AI began during the pause.
            # This is how much longer they needed after the recording ended.
            timing["early_work"] = round(time.time() - started, 2)
        else:
            timing["voice_check"] = round(checked - started, 2)
            timing["speech_to_text"] = round(time.time() - checked, 2)
        self._forget_barge()
        reply = self.responder.respond(text, source, self.player.play, timing, started,
                                       poll=self._poll_while_busy, settle=self._settle)
        if self._interruption is not None:
            # Something was heard over the reply: listen to it now. What was
            # left to say is kept, in case it turns out to be nothing.
            self._cut_rest = self.responder.unsaid
            self._cut_words = self.responder.cut_words
            self._interrupted = True
            self._follow_up = QUESTION_WAIT
            return
        self._after_reply(reply)

    def _after_reply(self, reply) -> None:
        """A reply has been spoken to its end: start the waiting time for a follow-up.

        The waiting time must not start while the voice is still coming out
        of the speakers, so this first waits for the last sound and then
        throws away what the microphone picked up of it.
        """
        core = self.core
        self.mic.drain()                      # forget the echo of our own voice
        if reply is None or reply.stopped or self.responder.was_stopped:
            return
        # Keep listening for a moment, so a follow-up needs no wake phrase.
        self._follow_up = float(core.settings.get("followup_s"))
        self._asked = bool(reply.expects_answer)
        if reply.pending or reply.expects_answer:
            # A question is waiting: always listen for the answer.
            self._follow_up = max(self._follow_up, QUESTION_WAIT)

    def _carry_on(self, rest: str, source: Source) -> None:
        """Say the rest of a reply that was cut off for nothing."""
        self._forget_barge()
        self.responder.say(rest, source, self.player.play, poll=self._poll_while_busy,
                           settle=self._settle)
        if self._interruption is not None:
            # Interrupted again: listen. A reply is carried on only once.
            self._interrupted = True
            self._follow_up = QUESTION_WAIT
            return
        self.mic.drain()
        if not self.responder.was_stopped:
            self._follow_up = float(self.core.settings.get("followup_s"))

    def _meant_stop(self, audio: np.ndarray, text: str) -> bool:
        """Was the short thing said over a reply a stop word?

        One short word is the hardest thing for speech to text. It often
        guesses the wrong language and writes something like "znab" for
        "stop" (seen with a clean recording). So for a recording of under
        three seconds: a word that sounds almost like a stop word counts, and
        if that fails the recording is read once more in the language the
        user has been speaking, with the stop words as a hint.
        """
        name = self.core.settings.name
        if language.is_stop_command(text, name):
            return False                      # the normal path below handles a clear "stop"
        if len(audio) > 3 * 16000:
            return False
        if language.sounds_like_stop(text, name):
            return True
        lang = self.core.reply_lang(self.device)
        for hint in (STOP_HINT, ""):          # the hint helps one speech model and misleads another
            try:
                again = self.transcriber.transcribe(audio, hint, language=lang)
            except Exception:
                return False                  # a pretend or older speech model: leave it
            if again[0] and language.sounds_like_stop(again[0], name):
                return True
        return False

    def _hear(self, audio: np.ndarray):
        """Speech to text, with the expected words and the user's usual language as hints."""
        core = self.core
        try:
            return self.transcriber.transcribe(audio, understand.hint_words(core),
                                               likely=core.reply_lang(self.device))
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
        if self.wake is not None and self._hear_wake(frame, stop_only=True) == "stop":
            return True
        if self._speaking_here() and self._barged_in(frame):
            return True
        return self._take_short_stop()

    def _forget_barge(self) -> None:
        """A new reply starts: forget what was heard during the one before."""
        self._barge_hits.clear()
        self._short_hits.clear()
        self._recent.clear()
        self._short_stop.clear()

    def _take_short_stop(self) -> bool:
        """True (once) when a stop word was heard over the reply."""
        if not self._short_stop.is_set():
            return False
        self._short_stop.clear()
        return True

    def _maybe_short_word(self, speech: float, level: float) -> None:
        """Notice a short, loud bit of speech that has just ended, and have it read."""
        hits = self._short_hits
        hits.append(speech >= SHORT_SPEECH and level >= BARGE_LOUDNESS)
        ended = len(hits) >= 2 and not hits[-1] and not hits[-2]
        if sum(hits) < SHORT_NEEDED or not (ended or all(hits)):
            return
        now = time.time()
        if self._short_busy.is_set() or now - self._short_at < SHORT_EVERY:
            return
        if not hasattr(self.transcriber, "ready"):
            return                           # no speech model on this laptop
        self._short_at = now
        self._short_busy.set()
        hits.clear()
        pcm = np.concatenate(list(self._recent))

        def work() -> None:
            try:
                # The language is not guessed: for one short word the speech
                # model guesses wrong more often than not (it wrote a Hindi
                # word for a clear "stop"). It reads in the language the user
                # has been speaking, and if that gives no stop word, in the other.
                first = self.core.reply_lang(self.device)
                for lang in (first, "hi" if first == "en" else "en"):
                    heard = self.transcriber.transcribe(to_float(pcm), STOP_HINT,
                                                        language=lang, local_only=True)
                    text = heard[0]
                    if not self._speaking_here():
                        return
                    if text and language.sounds_like_stop(text, self.core.settings.name):
                        self.core.log.add("stop_word", {"heard": text[:40]}, "done",
                                          "said while the assistant was speaking",
                                          device=self.device)
                        self._short_stop.set()
                        return
            except Exception:
                pass                         # this check must never break the reply
            finally:
                self._short_busy.clear()

        threading.Thread(target=work, daemon=True, name="stop-word").start()

    def _speaking_here(self) -> bool:
        """True while a reply is being spoken on the laptop speakers."""
        return self.state == "speaking"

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
        level = loudness(frame)
        self._barge_hits.append(
            speech >= BARGE_SPEECH and level >= BARGE_LOUDNESS
            and self.mic.frontend.echo_likeness() < BARGE_ECHO)
        if sum(self._barge_hits) < BARGE_NEEDED:
            self._maybe_short_word(speech, level)
            return False
        # Keep the last moments of sound: they hold the user's first words.
        self._interruption = list(self._recent)[-(BARGE_WINDOW + 3):]
        self._barge_hits.clear()
        self._short_hits.clear()
        self._recent.clear()
        self.core.events.publish("interrupted", device=self.device)
        return True

    def _speak_fixed(self, text: str) -> None:
        self.core.set_state("speaking", self.device)
        self.core.events.publish("reply", text=text, provider="", actions=[], pending=None,
                                 ui=None, lang=language.voice_lang(text), device=self.device,
                                 heard="", timing={}, stopped=False)
        if not self.core.settings.get("silent_mode"):
            samples, rate = self.speaker.synth(text)
            if len(samples):
                self.player.play(samples, rate)
                self._settle()
        self.mic.drain()


def len_frame() -> int:
    from .io import FRAME

    return FRAME
