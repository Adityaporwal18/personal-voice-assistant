"""Ask the brain and speak its reply as it is written.

Used by the laptop voice loop, by typed commands and by phone requests. The
only difference between them is the "play" function: laptop speakers, or
sending the sound to the phone.
"""

from __future__ import annotations

import threading
import time

from .. import language, prompts
from ..types import Reply, Source
from .tts import SpeechQueue


class Responder:
    def __init__(self, core, speaker):
        self.core = core
        self.speaker = speaker
        self._stop = threading.Event()
        self.on_stop = []          # extra things to do on stop, such as silencing the speakers
        self.was_stopped = False   # True when the last reply was cut off by the user
        # After a reply was cut off: the sentences that were not spoken to
        # their end, and the words that were being spoken at that moment.
        self.unsaid = ""
        self.cut_words = ""

    def stop(self) -> None:
        """Cut the current reply off mid-sentence."""
        self._stop.set()
        for callback in self.on_stop:
            callback()

    def respond(self, text: str, source: Source, play=None, timing: dict | None = None,
                started: float | None = None, poll=None, settle=None) -> Reply | None:
        """Handle one command.

        play:    function (samples, rate) that plays one sentence, or None for no voice
        poll:    function called while waiting; return True to stop (the voice
                 loop uses it to listen for the spoken stop command)
        settle:  function that waits until the last sound has really been heard
                 (on a phone that is later than the moment it was sent). The
                 reply counts as "being spoken" until it returns.
        """
        core = self.core
        timing = timing if timing is not None else {}
        started = started or time.time()
        self._stop.clear()
        core.set_state("thinking", source.device)

        def play_and_time(samples, rate):
            if "first_sound" not in timing:
                timing["first_sound"] = round(time.time() - started, 2)
            core.set_state("speaking", source.device)
            return play(samples, rate) if play else None

        sentences: list[str] = []      # every sentence given to the voice, in order

        def say(sentence: str) -> None:
            # In silent mode nothing is spoken. This is checked for every
            # sentence, so "you can talk" is itself answered aloud.
            if not core.settings.get("silent_mode"):
                sentences.append(sentence)
                speech.say(sentence)

        speech = (SpeechQueue(self.speaker, play_and_time, on_end=settle)
                  if play and self.speaker else None)
        splitter = language.SentenceSplitter(say) if speech else None
        cancelled = threading.Event()
        result: dict = {}

        def on_text(piece: str) -> None:
            if cancelled.is_set():
                # Cut off. The text is still collected (not spoken, not shown
                # again), so the reply can be carried on if the interruption
                # turns out to be nothing.
                if splitter:
                    splitter.feed(piece)
                return
            if "first_text" not in timing:
                timing["first_text"] = round(time.time() - started, 2)
            core.events.publish("reply_part", text=piece, device=source.device)
            if splitter:
                splitter.feed(piece)

        def on_reset() -> None:
            if splitter:
                splitter.reset()
                speech.forget_waiting()
                sentences.clear()
            core.events.publish("reply_reset", device=source.device)

        def work() -> None:
            try:
                result["reply"] = core.brain.handle(text, source, on_text, on_reset)
            except Exception as exc:
                # Never leave the user with silence: say, in their language,
                # that it went wrong. The details go to the app and the log.
                core.events.publish("error", message=f"Something went wrong: {exc}")
                core.log.add("error", {}, "failed", str(exc)[:200], device=source.device)
                said = prompts.phrase(core.reply_lang(source.device), "failed")
                on_reset()
                on_text(said)
                result["reply"] = Reply(text=said, lang=language.voice_lang(said))
            finally:
                if speech:
                    splitter.flush()
                    speech.close()

        worker = threading.Thread(target=work, daemon=True)
        worker.start()

        # While thinking and speaking, only the stop command is listened for.
        while worker.is_alive() or (speech and speech.busy()):
            if self._stop.is_set():
                break
            if poll:
                if poll():
                    self.stop()
            else:
                time.sleep(0.03)

        stopped = self.was_stopped = self._stop.is_set()
        if stopped:
            cancelled.set()
            if speech:
                speech.cancel()
            core.events.publish("stopped", device=source.device)
        worker.join()
        if speech:
            speech.wait()
            if speech.pieces > 1:
                # The longest silence between two pieces of the voice. Shown on
                # the Activity screen: above 0.3 seconds it is heard as a break.
                timing["longest_pause"] = round(speech.longest_pause, 2)
            done = speech.sentences_heard()
            self.unsaid = " ".join(sentences[done:]) if stopped else ""
            self.cut_words = " ".join(sentences[max(0, done - 1):done + 1]) if stopped else ""
        else:
            self.unsaid = self.cut_words = ""

        reply = result.get("reply")
        if reply is not None and reply.stopped:
            # The user only said "stop": there is nothing to show or to say.
            core.events.publish("stopped", device=source.device)
        elif reply is not None:
            timing["total"] = round(time.time() - started, 2)
            if "wait_for_silence" in timing and "first_sound" in timing:
                # What the user feels: from their last word to the first sound.
                timing["after_speech"] = round(timing["wait_for_silence"] + timing["first_sound"], 2)
            # Kept with the reply, for the Activity screen.
            core.memory.set_meta(reply.turn_id, {"timing": timing})
            core.events.publish("reply", **reply.public(), device=source.device,
                                heard=text, timing=timing, stopped=stopped)
        core.set_state("idle", source.device)
        return reply

    def say(self, text: str, source: Source, play, poll=None, settle=None) -> bool:
        """Speak a text that is already written. Returns False when it was cut off.

        Used to carry on with a reply after an interruption that turned out
        to be nothing (a cough, a noise, or the assistant's own voice).
        """
        core = self.core
        self._stop.clear()
        self.unsaid = self.cut_words = ""
        if not play or not self.speaker or core.settings.get("silent_mode"):
            return True

        def play_here(samples, rate):
            core.set_state("speaking", source.device)
            return play(samples, rate)

        speech = SpeechQueue(self.speaker, play_here, on_end=settle)
        splitter = language.SentenceSplitter(speech.say)
        splitter.feed(text)
        splitter.flush()
        speech.close()
        while speech.busy():
            if self._stop.is_set():
                break
            if poll:
                if poll():
                    self.stop()
            else:
                time.sleep(0.03)
        stopped = self.was_stopped = self._stop.is_set()
        if stopped:
            speech.cancel()
            core.events.publish("stopped", device=source.device)
        speech.wait()
        core.set_state("idle", source.device)
        return not stopped
