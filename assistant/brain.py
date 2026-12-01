"""The brain: turns one command into a reply and, maybe, actions.

Steps for one command:
  1. If a "yes or no" question is waiting, read the answer (in code, not by AI).
  2. Ask the AI service to reply or to pick actions from the allowlist.
  3. Send each picked action through the safety gate.
  4. Run what was allowed, ask about what needs confirmation.
  5. Ask the AI for the spoken reply, this time with no tools available.

Step 5 has no tools on purpose. Action results can contain text from websites,
files or the camera, and that text must never be able to start an action.
"""

from __future__ import annotations

import re
import threading
import time

from . import language, prompts
from .actions.registry import REGISTRY
from .providers.base import OnText, ToolCall
from .providers.router import NoProviderError
from .types import Outcome, Reply, Source

MODE_PHRASE = re.compile(r"\b(auto|automatic|paid|free|offline)\s+(only\s+)?mode\b")
PRIVATE_PHRASE = re.compile(r"\bprivate\s+mode\b")
SWITCH_WORD = re.compile(r"\b(switch|change|go to|go into|turn|enable|disable|start|stop|"
                         r"on|off|karo|kar|chalu|band|lagao|hatao)\b")
QUESTION_WORD = re.compile(r"\b(what|how|why|which|when|explain|kya|kaise|kyun|kyu)\b")

PENDING_SECONDS = 45     # how long a "yes or no" question stays open
MAX_ACTIONS = 3          # most actions accepted from one command


class Brain:
    def __init__(self, core):
        self.core = core
        self._lock = threading.Lock()        # one command at a time
        self._pending: dict | None = None    # the action waiting for "yes"

    # --- public --------------------------------------------------------------

    def handle(self, text: str, source: Source | None = None,
               on_text: OnText | None = None, on_reset=None) -> Reply:
        """Handle one command and return the reply."""
        source = source or Source()
        text = " ".join(str(text).split())
        if not text:
            return Reply()
        with self._lock:
            lang = language.detect(text)
            self.core.last_lang[source.device] = lang
            reply = self._stop_word(text, source, lang, on_text)
            if reply is None:
                reply = self._answer_pending(text, source, lang, on_text, on_reset)
            if reply is None:
                reply = self._voice_switch(text, source, lang, on_text)
            if reply is None:
                reply = self._mode_switch(text, source, on_text)
            if reply is None:
                reply = self._think(text, source, lang, on_text, on_reset)
            reply.lang = language.voice_lang(reply.text) if reply.text else lang
            memory = self.core.memory
            memory.add_turn("user", text, device=source.device,
                            meta={"stt": source.heard} if source.heard else None)
            reply.turn_id = memory.add_turn("assistant", reply.text, reply.provider,
                                            source.device)
            return reply

    def confirm(self, yes: bool, source: Source | None = None,
                on_text: OnText | None = None) -> Reply:
        """Answer the waiting question from a button in the app."""
        return self.handle("yes" if yes else "no", source, on_text)

    def pending(self) -> dict | None:
        """The question that is waiting, for the app to show."""
        pending = self._pending
        if pending and time.time() - pending["at"] <= PENDING_SECONDS:
            return {"action": pending["action"].name, "what": pending["what"],
                    "device": pending["device"]}
        return None

    # --- step 1: a waiting yes/no question -----------------------------------

    def _answer_pending(self, text, source, lang, on_text, on_reset) -> Reply | None:
        pending = self._pending
        if pending is None:
            return None
        log = self.core.log
        expired = time.time() - pending["at"] > PENDING_SECONDS
        if expired or pending["device"] != source.device:
            if expired:
                self._pending = None
                log.add(pending["action"].name, pending["args"], "denied",
                        "no answer in time", pending["provider"], pending["device"])
            return None

        answer = language.yes_or_no(text)
        if answer == "unclear" and not pending["asked_again"]:
            pending["asked_again"] = True
            pending["at"] = time.time()
            return self._fixed(prompts.phrase(pending["lang"], "confirm_again",
                                              what=pending["what"]),
                               on_text, pending=self.pending())

        self._pending = None
        if answer != "yes":
            log.add(pending["action"].name, pending["args"], "denied",
                    "the user said no" if answer == "no" else "no clear yes",
                    pending["provider"], pending["device"])
            self.core.events.publish("action", action=pending["action"].name,
                                     status="denied", message="Cancelled")
            if answer == "no":
                return self._fixed(prompts.phrase(lang, "cancelled"), on_text)
            return None   # not an answer at all: treat it as a new command

        outcome = self.core.gate.run(pending["action"], pending["args"], source,
                                     pending["provider"], on_text)
        self._publish(outcome)
        return self._reply_for(pending["text"], "", [outcome], pending["provider"],
                               on_text, on_reset)

    # --- "stop", and silent mode ---------------------------------------------

    def _stop_word(self, text, source, lang, on_text) -> Reply | None:
        """ "Stop", "chup", "bas": nothing to do here except cancel a waiting question.

        The voice itself is stopped by the part that plays it. This rule only
        makes sure the word is never sent to the AI as if it were a command.
        """
        if not language.is_stop_command(text, self.core.settings.name):
            return None
        pending = self._pending
        if pending is not None and pending["device"] == source.device:
            self._pending = None
            self.core.log.add(pending["action"].name, pending["args"], "denied",
                              "the user said stop", pending["provider"], pending["device"])
            self.core.events.publish("action", action=pending["action"].name,
                                     status="denied", message="Cancelled")
            return self._fixed(prompts.phrase(lang, "cancelled"), on_text)
        return Reply(stopped=True)

    def _voice_switch(self, text, source, lang, on_text) -> Reply | None:
        """ "Don't talk" and "you can talk" are understood here in code.

        Like the mode switches, the request still goes through the safety
        gate and the action log.
        """
        silent_now = bool(self.core.settings.get("silent_mode"))
        wanted = language.silent_request(text, silent_now)
        if wanted is None:
            return None
        outcome = self._do(ToolCall("set_silent_mode", {"on": wanted}), text, source, lang,
                           "rule", on_text)
        self._publish(outcome)
        said = (prompts.phrase(lang, "silent_on" if wanted else "silent_off")
                if outcome.status == "done" else outcome.message)
        if on_text:
            on_text(said)
        return Reply(text=said, provider="", outcomes=[outcome])

    # --- spoken mode switches ------------------------------------------------

    def _mode_switch(self, text, source, on_text) -> Reply | None:
        """ "Switch to free mode" and "private mode on" are understood here in code.

        They must work even when the AI services of the current mode cannot
        answer (for example: Paid only mode after the credit has run out).
        The request still goes through the safety gate and the action log.
        """
        words = text.lower()
        # A question about a mode ("what is free mode?") is not a switch.
        if len(words.split()) > 9 or QUESTION_WORD.search(words) or not SWITCH_WORD.search(words):
            return None
        call = None
        mode = MODE_PHRASE.search(words)
        private = PRIVATE_PHRASE.search(words)
        if private:
            off = bool(re.search(r"\b(off|band|stop|disable|hatao)\b", words))
            call = ToolCall("set_private_mode", {"on": not off})
        elif mode:
            name = {"automatic": "auto"}.get(mode.group(1), mode.group(1))
            call = ToolCall("set_ai_mode", {"mode": name})
        if call is None:
            return None
        outcome = self._do(call, text, source, "en", "rule", on_text)
        self._publish(outcome)
        if on_text:
            on_text(outcome.message)
        return Reply(text=outcome.message, provider="", outcomes=[outcome])

    # --- steps 2 to 5 --------------------------------------------------------

    def _context(self) -> str:
        settings, memory = self.core.settings, self.core.memory
        return prompts.context_block(str(settings.get("home_city")),
                                     [fact["text"] for fact in memory.facts()])

    def _think(self, text, source, lang, on_text, on_reset) -> Reply:
        core = self.core
        system = prompts.system_prompt(core.settings.name)
        context = self._context()
        history = core.memory.recent_messages(int(core.settings.get("memory_turns")))
        messages = history + [{"role": "user", "content": context + text}]
        disabled = set(core.settings.get("disabled_actions"))
        tools = [act.tool() for act in REGISTRY.values() if act.name not in disabled]

        try:
            decision = core.router.pick_action(system, messages, tools, on_text, on_reset)
            provider = core.router.last_used
            if decision.hard and not decision.calls:
                # A hard question: let the stronger model write the answer.
                answer = core.router.answer(system, messages, on_text, on_reset, hard=True)
                return Reply(text=answer, provider=core.router.last_used)
        except NoProviderError:
            return self._fixed(prompts.phrase(lang, "no_ai"), on_text)

        if not decision.calls:
            return Reply(text=decision.text, provider=provider)

        outcomes: list[Outcome] = []
        question: Reply | None = None
        for call in decision.calls[:MAX_ACTIONS]:
            outcome = self._do(call, text, source, lang, provider, on_text)
            outcomes.append(outcome)
            self._publish(outcome)
            if outcome.status == "asked" and question is None:
                question = Reply(text=prompts.phrase(lang, "confirm", what=outcome.message),
                                 provider=provider, pending=self.pending())

        if question is not None:
            # A confirmation is waiting. Ask it and stop here.
            if on_text:
                on_text(question.text)
            question.outcomes = outcomes
            return question
        return self._reply_for(text, decision.text, outcomes, provider, on_text, on_reset)

    def _do(self, call: ToolCall, text, source, lang, provider, on_text) -> Outcome:
        """Send one requested action through the gate and run it if allowed."""
        gate = self.core.gate
        verdict = gate.check(call, source, provider)
        name = verdict.action.name if verdict.action else str(call.name)
        if verdict.status == "block":
            return Outcome(name, "blocked", verdict.reason)
        if verdict.status == "fail":
            return Outcome(name, "failed", verdict.reason)
        if verdict.status == "confirm":
            if self._pending is not None:
                self.core.log.add(name, verdict.args or {}, "denied",
                                  "another question was already waiting", provider,
                                  source.device)
                return Outcome(name, "blocked", prompts.phrase("en", "one_at_a_time"))
            self._pending = {
                "action": verdict.action, "args": verdict.args, "what": verdict.what,
                "provider": provider, "device": source.device, "text": text,
                "lang": lang, "at": time.time(), "asked_again": False,
            }
            return Outcome(name, "asked", verdict.what)
        return gate.run(verdict.action, verdict.args, source, provider, on_text)

    def _reply_for(self, user_text, already_said, outcomes, provider, on_text, on_reset) -> Reply:
        """Step 5: turn the results into a spoken reply. No tools are offered."""
        ui = next((o.ui for o in outcomes if o.ui), None)
        ready = [o.speak for o in outcomes if o.speak]
        if len(outcomes) == 1 and ready:
            # The action already produced the words (a camera answer).
            return Reply(text=ready[0], provider=self.core.router.last_used or provider,
                         outcomes=outcomes, ui=ui)

        # The small offline model needs several seconds for every reply. For a
        # plain action with nothing to report, the ready sentence is spoken
        # instead of asking it to rephrase.
        chosen = self.core.router.providers.get(provider)
        if chosen is not None and chosen.local and all(o.data is None for o in outcomes):
            text = " ".join(o.message for o in outcomes)
            if on_text:
                on_text(text)
            return Reply(text=text, provider=provider, outcomes=outcomes, ui=ui)

        system = prompts.system_prompt(self.core.settings.name)
        message = prompts.results_message(self._context(), user_text, already_said, outcomes)
        try:
            text = self.core.router.answer(system, [{"role": "user", "content": message}],
                                           on_text, on_reset)
            provider = self.core.router.last_used
        except NoProviderError:
            # No AI reachable for the wording: read the plain results instead.
            text = " ".join(o.message for o in outcomes)
            if on_text:
                on_text(text)
        return Reply(text=text, provider=provider, outcomes=outcomes, ui=ui)

    # --- helpers -------------------------------------------------------------

    @staticmethod
    def _fixed(text: str, on_text, pending=None) -> Reply:
        if on_text:
            on_text(text)
        return Reply(text=text, provider="", pending=pending)

    def _publish(self, outcome: Outcome) -> None:
        self.core.events.publish("action", **outcome.public(), ui=outcome.ui)
