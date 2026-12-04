"""The brain: turns one command into a reply and, maybe, actions.

Steps for one command:
  1. Rules in code, with no AI: "stop", "no, I meant ...", a waiting "yes or
     no" question, "don't talk", "switch to free mode".
  2. Repair the text: corrections the user taught, and misheard names.
  3. Ask the AI service to reply or to pick actions from the allowlist.
     If it says "done" without picking an action, ask once more. If it still
     does not pick one, say honestly that it did not work.
  4. Send each picked action through the safety gate, in order. Run what is
     allowed. Stop and ask at a step that needs confirmation.
  5. Ask the AI for the spoken reply, this time with no tools available.

Step 5 has no tools on purpose. Action results can contain text from websites,
files or the camera, and that text must never be able to start an action.
"""

from __future__ import annotations

import re
import threading
import time

from . import language, prompts, understand
from .actions.registry import REGISTRY, ActionError, validate_args
from .providers.base import Decision, OnText, ToolCall
from .providers.router import NoProviderError
from .types import Outcome, Reply, Source

MODE_PHRASE = re.compile(r"(?<!\S)(auto|automatic|paid|free|offline|ऑटो|पेड|फ्री|फ़्री|ऑफलाइन|ऑफ़लाइन)"
                         r"\s+(only\s+)?(mode|मोड)(?!\S)")
PRIVATE_PHRASE = re.compile(r"(?<!\S)(private|प्राइवेट)\s+(mode|मोड)(?!\S)")
SWITCH_WORD = re.compile(r"(?<!\S)(switch|change|go to|go into|turn|enable|disable|start|stop|"
                         r"on|off|karo|kar|chalu|band|lagao|hatao|करो|कर|चालू|बंद|लगाओ|हटाओ|"
                         r"स्विच|ऑन|ऑफ)(?!\S)")
QUESTION_WORD = re.compile(r"(?<!\S)(what|how|why|which|when|explain|kya|kaise|kyun|kyu|क्या|"
                           r"कैसे|क्यों)(?!\S)")
MODE_NAMES = {"automatic": "auto", "ऑटो": "auto", "पेड": "paid", "फ्री": "free", "फ़्री": "free",
              "ऑफलाइन": "offline", "ऑफ़लाइन": "offline"}

# "No, I meant Chrome" / "nahi, mera matlab Chrome tha"
MEANT = re.compile(
    r"^(no|nope|nahi|nahin|nahi nahi|arre nahi|नहीं|नही)?[\s,.!]*"
    r"(i meant|i mean|i said|what i meant was|maine kaha|maine bola|mera matlab|मैंने कहा|"
    r"मैंने बोला|मेरा मतलब)[\s,:]+(?P<meant>.+?)[\s.!]*$", re.IGNORECASE)
MEANT_TAIL = re.compile(r"\s+(tha|thi|hai|था|थी|है)$", re.IGNORECASE)

PENDING_SECONDS = 45     # how long a "yes or no" question stays open
MAX_ACTIONS = 3          # most actions accepted from one command
LOW_CONFIDENCE = 0.45    # below this, speech to text was probably wrong
SUMMARISE_AFTER = 4      # older turns waiting before the summary is written again

# Two extra tools that are not laptop actions. They are handled here in the
# brain and never reach the safety gate.
ASK_USER = {
    "name": "ask_user",
    "description": (
        "Ask the user one short question instead of acting. Use it only when the command "
        "could mean two different actions and you cannot tell which, or when a needed "
        "detail is missing. Give the two (or three) choices in the user's language."),
    "parameters": {
        "type": "object",
        "properties": {
            "question": {"type": "string", "maxLength": 200,
                         "description": "The question, in the user's language"},
            "choice_1": {"type": "string", "maxLength": 80},
            "choice_2": {"type": "string", "maxLength": 80},
        },
        "required": ["question"],
        "additionalProperties": False,
    },
}
REPLY_IN_WORDS = {
    "name": "reply_in_words",
    "description": (
        "Answer in words, without doing anything on the laptop. Use it when no other tool "
        "fits: for a question, or to say that you cannot do something."),
    "parameters": {
        "type": "object",
        "properties": {"text": {"type": "string", "maxLength": 1200}},
        "required": ["text"],
        "additionalProperties": False,
    },
}
RETRY_CLAIM = (
    "You wrote that as if it was done, but you did not call a tool, so nothing has happened "
    "on the laptop. Call the right tool now. If no tool can do what the user asked, say so "
    "plainly instead.")
RETRY_INVALID = (
    "That tool call was not valid: {problem} Call the tool again with correct inputs, using "
    "only the inputs listed in its schema.")


class _Hold:
    """Holds back the start of a reply until it is clear that it is not a false "done".

    Text normally streams straight to the voice. But "Done, Chrome is open"
    with no action behind it must not be spoken. So the first sentence is
    looked at first: if it reads like "I did it", everything is kept until
    the brain has checked that an action really was picked.
    """

    def __init__(self, on_text: OnText | None):
        self._on_text = on_text
        self._buffer = ""
        self._decided = False      # the first sentence was judged
        self.holding = False       # it looked like a claim: keep everything

    def feed(self, piece: str) -> None:
        if self._decided and not self.holding:
            if self._on_text:
                self._on_text(piece)
            return
        self._buffer += piece
        if not self._decided and (language.SENTENCE_END.search(self._buffer)
                                  or len(self._buffer) > 100):
            self._decided = True
            self.holding = language.claims_action(self._buffer)
            if not self.holding:
                self.release()

    def release(self) -> None:
        """Let the kept text through."""
        self._decided, self.holding = True, False
        if self._buffer and self._on_text:
            self._on_text(self._buffer)
        self._buffer = ""

    def drop(self) -> None:
        self._buffer = ""
        self._decided, self.holding = False, False

    @property
    def spoke(self) -> bool:
        """True when some text already went out to the voice."""
        return self._decided and not self.holding


class _Live:
    """An AI answer that is being fetched during the user's pause.

    The text is kept piece by piece as it arrives. When the command turns out
    to be finished, follow() hands over what is there and then the rest as it
    comes. So a long answer starts to be spoken while it is still being
    written, exactly as when it is asked for in the normal way. (Before, the
    whole answer had to be there first: a 60 second reply started seconds late.)
    """

    def __init__(self, text: str, device: str, lang: str):
        self.text, self.device, self.lang = text, device, lang
        self.at = time.time()
        self.decision: Decision | None = None
        self.provider = ""
        self.finished = False
        self._events: list[tuple[str, str]] = []      # ("text", piece) or ("reset", "")
        self._changed = threading.Condition()

    def on_text(self, piece: str) -> None:
        with self._changed:
            self._events.append(("text", piece))
            self._changed.notify_all()

    def on_reset(self) -> None:
        with self._changed:
            self._events.append(("reset", ""))
            self._changed.notify_all()

    def finish(self, decision: Decision | None, provider: str) -> None:
        with self._changed:
            self.decision, self.provider, self.finished = decision, provider, True
            self._changed.notify_all()

    def follow(self, on_text, on_reset, timeout: float = 90.0) -> tuple[Decision | None, str]:
        """Pass on everything written so far, then the rest as it arrives."""
        sent = 0
        deadline = time.time() + timeout
        while True:
            with self._changed:
                while sent >= len(self._events) and not self.finished and time.time() < deadline:
                    self._changed.wait(0.2)
                new = self._events[sent:]
                sent = len(self._events)
                over = self.finished or time.time() >= deadline
            for kind, piece in new:
                if kind == "text" and on_text:
                    on_text(piece)
                elif kind == "reset" and on_reset:
                    on_reset()
            if over and not new:
                return (self.decision, self.provider) if self.finished else (None, "")


class Brain:
    def __init__(self, core):
        self.core = core
        self._lock = threading.Lock()        # one command at a time
        self._pending: dict | None = None    # the question waiting for "yes"
        self._last_said: dict[str, str] = {}  # the last command of each device, as heard
        # An AI answer asked for during the user's pause, kept for the moment
        # the command is confirmed as finished.
        self._ahead: _Live | None = None
        self._ahead_lock = threading.Lock()
        self._tidying = threading.Lock()     # one summary at a time

    # --- public --------------------------------------------------------------

    def handle(self, text: str, source: Source | None = None,
               on_text: OnText | None = None, on_reset=None) -> Reply:
        """Handle one command and return the reply."""
        source = source or Source()
        text = " ".join(str(text).split())
        if not text:
            return Reply()
        with self._lock:
            began = time.time()
            lang = language.detect(text)
            self.core.last_lang[source.device] = lang
            heard = text
            reply = self._stop_word(text, source, lang, on_text)
            if reply is None:
                meant = self._correction(text, source)
                if meant is not None:
                    # "No, I meant ...": the corrected command is handled now.
                    text = meant
                    lang = language.detect(text)
            if reply is None:
                reply = self._answer_pending(text, source, lang, on_text, on_reset)
            if reply is None and language.is_clear_command(text, self.core.settings.name):
                # "Clear": the answer cards on the Home screen go away. Nothing on
                # the laptop is touched, so this needs no action and no AI.
                reply = self._fixed(prompts.phrase(lang, "cleared"), on_text)
                reply.ui = {"clear_cards": True}
            if reply is None:
                reply = self._voice_switch(text, source, lang, on_text)
            if reply is None:
                reply = self._mode_switch(text, source, on_text)
            if reply is None:
                reply = self._routine_rule(text, source, lang, on_text, on_reset)
            if reply is None:
                understood = understand.improve(self.core, text)
                reply = self._think(understood, source, lang, on_text, on_reset)
                if understood != heard:
                    reply.understood = understood
                text = understood
            reply.lang = language.voice_lang(reply.text) if reply.text else lang
            if not reply.stopped:
                self._last_said[source.device] = text
            memory = self.core.memory
            meta = {"stt": source.heard} if source.heard else {}
            if reply.understood:
                meta["understood"] = reply.understood
            # The command is filed under the moment it arrived, so that the
            # actions it led to come after it on the Activity screen.
            memory.add_turn("user", heard, device=source.device, meta=meta or None, ts=began)
            reply.turn_id = memory.add_turn("assistant", reply.text, reply.provider,
                                            source.device)
            exchanges = int(self.core.settings.get("memory_turns"))
            if exchanges > 0 and len(memory.not_summarised(exchanges)) >= SUMMARISE_AFTER:
                threading.Thread(target=self._tidy_quietly, daemon=True,
                                 name="conversation-summary").start()
            return reply

    def _tidy_quietly(self) -> None:
        try:
            self.tidy_memory()
        except Exception:
            pass          # the summary is a help, never a reason to fail

    def think_ahead(self, text: str, source: Source) -> bool:
        """Ask the AI about a command that is probably finished (the user paused).

        Only the AI's choice is fetched. Nothing is run and nothing is saved:
        that happens in handle(), once the recording has really ended. If the
        user goes on talking, the answer is simply not used. Returns True
        when an answer was fetched.
        """
        live = self.begin_ahead(text, source)
        return self.run_ahead(live) if live is not None else False

    def begin_ahead(self, text: str, source: Source) -> _Live | None:
        """Step 1 of think_ahead: decide whether to ask, and note that an answer is on its way.

        Quick. After this, handle() for the same words will wait for that
        answer instead of asking a second time.
        """
        text = " ".join(str(text).split())
        if not text or not self.core.settings.get("think_ahead") or self._pending is not None:
            return None
        name = self.core.settings.name
        silent = bool(self.core.settings.get("silent_mode"))
        if (language.is_stop_command(text, name) or language.is_clear_command(text, name)
                or MEANT.match(text)
                or language.silent_request(text, silent) is not None
                or MODE_PHRASE.search(" ".join(language.plain_words(text)))
                or PRIVATE_PHRASE.search(" ".join(language.plain_words(text)))
                or self._routine_name(text)):
            return None               # a rule in code answers these at once anyway
        live = _Live(understand.improve(self.core, text), source.device, language.detect(text))
        with self._ahead_lock:
            self._ahead = live
        return live

    def run_ahead(self, live: _Live) -> bool:
        """Step 2 of think_ahead: ask the AI. The text is kept as it arrives."""
        decision, provider = None, ""
        try:
            system, messages = self._prompt(live.text)
            decision, provider = self._decide(system, messages, live.lang,
                                              live.on_text, live.on_reset)
        except NoProviderError:
            pass
        finally:
            live.finish(decision, provider)
            if decision is None:
                with self._ahead_lock:
                    if self._ahead is live:
                        self._ahead = None
        return decision is not None

    def ahead_text(self, text: str, device: str) -> str:
        """The plain-words answer fetched during the pause, if it is complete."""
        live = self._ahead
        if (live is not None and live.finished and live.device == device
                and live.decision is not None and not live.decision.calls
                and not live.decision.failed and not live.decision.hard):
            return live.decision.text
        return ""

    def warm_offline(self) -> float:
        """Let the offline AI model read its long instructions once, ahead of time.

        The model has to read the instructions and the whole action list
        before its first answer. On this laptop that takes about 25 seconds.
        After that it remembers them and answers in a few seconds. Returns
        how long the reading took.
        """
        provider = self.core.router.providers.get("ollama")
        if provider is None or not provider.configured():
            return 0.0
        started = time.time()
        system, messages = self._prompt("hello")
        try:
            provider.pick_action(system, messages, self._tools())
        except Exception:
            return 0.0
        return time.time() - started

    def _take_ahead(self, text: str, source: Source) -> _Live | None:
        """The answer asked for during the pause, if it is for exactly this command.

        It may still be on its way: follow() then hands it over as it arrives.
        """
        with self._ahead_lock:
            live, self._ahead = self._ahead, None
        if (live is not None and live.text == text and live.device == source.device
                and time.time() - live.at < 20):
            return live
        return None

    def _prompt(self, text: str) -> tuple[str, list[dict]]:
        core = self.core
        system = prompts.system_prompt(core.settings.name)
        exchanges = int(core.settings.get("memory_turns"))
        # The last few exchanges word for word, older ones as a short summary.
        history = core.memory.recent_messages(exchanges)
        earlier = core.memory.earlier(exchanges) if exchanges > 0 else ""
        return system, history + [{"role": "user", "content": self._context(earlier) + text}]

    def tidy_memory(self) -> bool:
        """Fold the older part of a long conversation into a short summary.

        Runs after a reply, in the background, once two or more exchanges
        have dropped out of the part that is sent word for word. The summary
        is written by the same AI service that answers. When only the offline
        model is in use it is not asked: the plain lines from
        Memory.earlier() are used instead, so a long chat does not slow the
        laptop down. Returns True when a new summary was saved.
        """
        core = self.core
        exchanges = int(core.settings.get("memory_turns"))
        if exchanges <= 0 or not self._tidying.acquire(blocking=False):
            return False
        try:
            waiting = core.memory.not_summarised(exchanges)
            chain = [p for p in core.router.chain() if p.configured()]
            if len(waiting) < SUMMARISE_AFTER or not chain or chain[0].local:
                return False
            summary = core.memory.summary()
            last_used = core.router.last_used
            try:
                text = core.router.answer(prompts.SUMMARY_SYSTEM, [{
                    "role": "user",
                    "content": prompts.summary_request(summary["text"] if summary else "",
                                                       waiting)}])
            except NoProviderError:
                return False
            finally:
                core.router.last_used = last_used     # "Answered by" stays the command's service
            text = " ".join(str(text).split())
            if not text:
                return False
            core.memory.set_summary(text, waiting[-1]["id"])
            return True
        finally:
            self._tidying.release()

    def confirm(self, yes: bool, source: Source | None = None,
                on_text: OnText | None = None) -> Reply:
        """Answer the waiting question from a button in the app."""
        return self.handle("yes" if yes else "no", source, on_text)

    def pending(self) -> dict | None:
        """The question that is waiting, for the app to show."""
        pending = self._pending
        if pending and time.time() - pending["at"] <= PENDING_SECONDS:
            return {"action": pending["steps"][0]["action"].name, "what": pending["what"],
                    "device": pending["device"], "kind": pending["kind"]}
        return None

    # --- rules in code: stop, corrections, yes/no, silent mode, AI mode ----------

    def _stop_word(self, text, source, lang, on_text) -> Reply | None:
        """ "Stop", "chup", "bas": nothing to do here except cancel a waiting question.

        The voice itself is stopped by the part that plays it. This rule only
        makes sure the word is never sent to the AI as if it were a command.
        """
        if not language.is_stop_command(text, self.core.settings.name):
            return None
        pending = self._pending
        if pending is not None and pending["device"] == source.device:
            self._cancel_pending("the user said stop")
            return self._fixed(prompts.phrase(lang, "cancelled"), on_text)
        return Reply(stopped=True)

    def _correction(self, text: str, source: Source) -> str | None:
        """ "No, I meant Chrome": learn the correction and return the command that was meant.

        A single word ("Chrome") replaces the word it sounds like in the last
        command. A whole sentence replaces the last command. Both are saved,
        so the same mishearing is put right by itself next time.
        """
        match = MEANT.match(text)
        previous = self._last_said.get(source.device, "")
        if not match or not previous:
            return None
        meant = MEANT_TAIL.sub("", match.group("meant").strip(" .,!?\"'"))
        if not meant:
            return None
        corrections = self.core.corrections
        if len(meant.split()) <= 2:
            wrong = understand.word_that_was_wrong(previous, meant)
            if wrong is None:
                return None
            corrections.add(wrong, meant, "word")
            command = " ".join(meant if token.strip(".,!?।\"'()") == wrong else token
                               for token in previous.split())
        else:
            corrections.add(previous, meant, "phrase")
            command = meant
        if self._pending is not None and self._pending["device"] == source.device:
            self._cancel_pending("the user corrected the command")
        self.core.log.add("correction", {"heard": previous, "meant": command}, "done",
                          "learned for next time", device=source.device)
        self.core.events.publish("learned", heard=previous, meant=command, device=source.device)
        return command

    def _cancel_pending(self, reason: str) -> None:
        pending, self._pending = self._pending, None
        if pending is None:
            return
        for step in pending["steps"]:
            self.core.log.add(step["action"].name, step["args"], "denied", reason,
                              pending["provider"], pending["device"])
        self.core.events.publish("action", action=pending["steps"][0]["action"].name,
                                 status="denied", message="Cancelled")

    def _answer_pending(self, text, source, lang, on_text, on_reset) -> Reply | None:
        pending = self._pending
        if pending is None:
            return None
        expired = time.time() - pending["at"] > PENDING_SECONDS
        if expired or pending["device"] != source.device:
            if expired:
                self._cancel_pending("no answer in time")
            return None

        answer = language.yes_or_no(text)
        if answer == "unclear" and not pending["asked_again"]:
            pending["asked_again"] = True
            pending["at"] = time.time()
            again = "did_you_mean_again" if pending["kind"] == "meant" else "confirm_again"
            return self._fixed(prompts.phrase(pending["lang"], again, what=pending["what"]),
                               on_text, pending=self.pending())

        if answer != "yes":
            self._cancel_pending("the user said no" if answer == "no" else "no clear yes")
            if answer != "no":
                return None   # not an answer at all: treat it as a new command
            key = "say_again" if pending["kind"] == "meant" else "cancelled"
            reply = self._fixed(prompts.phrase(lang, key), on_text)
            reply.expects_answer = pending["kind"] == "meant"
            return reply

        # Yes. Run exactly what the question named, then carry on with the rest.
        self._pending = None
        outcomes = list(pending["done"])
        rest = list(pending["rest"])
        plan = ""
        for step in pending["steps"]:
            outcome = self.core.gate.run(step["action"], step["args"], source,
                                         pending["provider"], on_text)
            self._publish(outcome)
            outcomes.append(outcome)
            if step["action"].name == "run_routine" and outcome.status == "done":
                steps = self._routine_steps(step["args"]["name"])
                plan = self._say_plan([call for call, _ in steps], pending["lang"], on_text)
                rest = steps + rest
        reply = self._run_steps(rest, pending["text"], source, pending["lang"],
                                pending["provider"], on_text, on_reset, outcomes,
                                (pending.get("said", "") + " " + plan).strip())
        if plan:
            reply.text = f"{plan} {reply.text}".strip()
        return reply

    def _voice_switch(self, text, source, lang, on_text) -> Reply | None:
        """ "Don't talk" and "you can talk" are understood here in code.

        Like the mode switches, the request still goes through the safety
        gate and the action log.
        """
        silent_now = bool(self.core.settings.get("silent_mode"))
        wanted = language.silent_request(text, silent_now)
        if wanted is None:
            return None
        outcome = self._run_now(ToolCall("set_silent_mode", {"on": wanted}), source, "rule",
                                on_text)
        said = (prompts.phrase(lang, "silent_on" if wanted else "silent_off")
                if outcome.status == "done" else outcome.message)
        if on_text:
            on_text(said)
        return Reply(text=said, provider="", outcomes=[outcome])

    def _mode_switch(self, text, source, on_text) -> Reply | None:
        """ "Switch to free mode" and "private mode on" are understood here in code.

        They must work even when the AI services of the current mode cannot
        answer (for example: Paid only mode after the credit has run out).
        The request still goes through the safety gate and the action log.
        """
        words = " ".join(language.plain_words(text))
        # A question about a mode ("what is free mode?") is not a switch.
        if len(words.split()) > 9 or QUESTION_WORD.search(words) or not SWITCH_WORD.search(words):
            return None
        call = None
        mode = MODE_PHRASE.search(words)
        if PRIVATE_PHRASE.search(words):
            off = bool(re.search(r"(?<!\S)(off|band|stop|disable|hatao|बंद|ऑफ|हटाओ)(?!\S)", words))
            call = ToolCall("set_private_mode", {"on": not off})
        elif mode:
            call = ToolCall("set_ai_mode", {"mode": MODE_NAMES.get(mode.group(1), mode.group(1))})
        if call is None:
            return None
        outcome = self._run_now(call, source, "rule", on_text)
        if on_text:
            on_text(outcome.message)
        return Reply(text=outcome.message, provider="", outcomes=[outcome])

    def _routine_name(self, text: str) -> str | None:
        """The routine this short command names exactly ("start study mode"), if any."""
        from .routines import _key

        if len(text.split()) > 7:
            return None
        wanted = _key(text)
        return next((name for name in self.core.routines.names() if _key(name) == wanted), None)

    def _routine_rule(self, text, source, lang, on_text, on_reset) -> Reply | None:
        """ "Start study mode" with the exact name of a routine is understood in code.

        So routines also work when no AI service can answer. The steps still
        go through the safety gate one by one.
        """
        name = self._routine_name(text)
        if name is None:
            return None
        from .safety import RULE

        return self._run_steps([(ToolCall("run_routine", {"name": name}), RULE)], text, source,
                               lang, "", on_text, on_reset, [], "")

    def _run_now(self, call: ToolCall, source, provider, on_text) -> Outcome:
        """Check and run one action picked by a rule (these never need a question)."""
        verdict = self.core.gate.check(call, source, provider)
        if verdict.status in ("allow", "confirm"):
            outcome = self.core.gate.run(verdict.action, verdict.args, source, provider, on_text)
        else:
            outcome = Outcome(call.name, "blocked" if verdict.status == "block" else "failed",
                              verdict.reason)
        self._publish(outcome)
        return outcome

    # --- asking the AI ---------------------------------------------------------

    def _context(self, earlier: str = "") -> str:
        settings, memory = self.core.settings, self.core.memory
        return prompts.context_block(str(settings.get("home_city")),
                                     [fact["text"] for fact in memory.facts()],
                                     front_app=self.core.screen.app(),
                                     routines=self.core.routines.names(), earlier=earlier)

    def _tools(self) -> list[dict]:
        disabled = set(self.core.settings.get("disabled_actions"))
        tools = [act.tool() for act in REGISTRY.values() if act.name not in disabled]
        return [*tools, ASK_USER]

    def _problem_with(self, decision: Decision) -> str:
        """What is wrong with the AI's answer, in words for the retry. "" when it is fine."""
        if decision.hard:
            return ""
        if not decision.calls:
            return RETRY_CLAIM if language.claims_action(decision.text) else ""
        for call in decision.calls[:MAX_ACTIONS]:
            act = REGISTRY.get(str(call.name)) or REGISTRY.get(str(call.name).lower())
            if act is None:
                continue          # internal tools, and unknown names (the gate refuses those)
            try:
                validate_args(act, call.args)
            except ActionError as exc:
                return RETRY_INVALID.format(problem=str(exc) + ".")
        return ""

    def _decide(self, system, messages, lang, on_text, on_reset) -> tuple[Decision | None, str]:
        """Ask the AI what to do. Returns (decision, service), or (None, "") if no service works.

        One retry: when the AI claims an action without picking one, or picks
        one with inputs that do not match the schema. The retry uses strict
        tool calls and, where the service can, forces a tool call.
        """
        router, tools = self.core.router, self._tools()
        always_strict = self.core.settings.get("strict_tools") == "always"
        hold = _Hold(on_text)

        def reset() -> None:
            hold.drop()
            if on_reset:
                on_reset()

        decision = router.pick_action(system, messages, tools, hold.feed, reset,
                                      strict=always_strict)
        provider = router.last_used
        problem = self._problem_with(decision)
        if not problem:
            hold.release()
            return decision, provider

        # Throw the first answer away and ask once more.
        if hold.spoke and on_reset:
            on_reset()
        hold.drop()
        said = decision.text or "(a tool call with wrong inputs)"
        again = [*messages, {"role": "assistant", "content": said},
                 {"role": "user", "content": problem}]
        second = router.pick_action(system, again, [*tools, REPLY_IN_WORDS], None, None,
                                    must_call=True, strict=True)
        provider = router.last_used
        words = next((c for c in second.calls if c.name == REPLY_IN_WORDS["name"]), None)
        if words is not None:
            second = Decision(text=str(words.args.get("text", "")).strip())
        if not second.calls and self._problem_with(second):
            # Still "done" with nothing behind it: be honest about it.
            # (A call with wrong inputs goes on to the safety gate, which
            # refuses it and writes the exact reason in the log.)
            self.core.log.add("no_action", {"said": said[:200]}, "failed",
                              "the AI said it was done but picked no action", provider)
            return Decision(text=prompts.phrase(lang, "did_not_work"), failed=True), provider
        if second.text and not second.calls and on_text:
            on_text(second.text)
        return second, provider

    def _think(self, text, source, lang, on_text, on_reset) -> Reply:
        core = self.core
        system, messages = self._prompt(text)
        try:
            decision, provider = None, ""
            live = self._take_ahead(text, source)
            if live is not None:
                # The AI was already asked during the pause: take that answer,
                # what is written so far at once and the rest as it arrives.
                decision, provider = live.follow(on_text, on_reset)
                if decision is not None:
                    core.router.last_used = provider
            if decision is None:
                decision, provider = self._decide(system, messages, lang, on_text, on_reset)
            if decision.hard and not decision.calls:
                # A hard question: let the stronger model write the answer.
                answer = core.router.answer(system, messages, on_text, on_reset, hard=True)
                return Reply(text=answer, provider=core.router.last_used)
        except NoProviderError:
            reply = self._fixed(prompts.phrase(lang, "no_ai"), on_text)
            reply.ui = {"problem": "no_ai"}        # the page shows that something is wrong
            return reply

        if decision.failed:
            if on_text:
                on_text(decision.text)
            return Reply(text=decision.text, provider=provider,
                         outcomes=[Outcome("no_action", "failed", decision.text)])
        ask = next((c for c in decision.calls if c.name == ASK_USER["name"]), None)
        if ask is not None:
            return self._ask_user(ask.args, lang, provider, on_text)
        if not decision.calls:
            return Reply(text=decision.text, provider=provider)

        calls = decision.calls[:MAX_ACTIONS]
        heard = source.heard or {}
        if float(heard.get("confidence", 1.0)) < LOW_CONFIDENCE:
            # Speech to text was not sure. Ask before doing anything that changes something.
            reply = self._did_you_mean(calls, text, source, lang, provider, on_text)
            if reply is not None:
                return reply
        return self._run_steps(calls, text, source, lang, provider, on_text, on_reset, [],
                               decision.text)

    def _ask_user(self, args: dict, lang, provider, on_text) -> Reply:
        """The AI could not tell which of two things was meant: ask, and listen for the answer."""
        question = " ".join(str(args.get("question", "")).split())
        choices = [str(args[key]).strip() for key in ("choice_1", "choice_2") if args.get(key)]
        if len(choices) == 2:
            text = prompts.phrase(lang, "which_one", first=choices[0], second=choices[1])
        else:
            text = question or prompts.phrase(lang, "say_again")
        if on_text:
            on_text(text)
        return Reply(text=text, provider=provider, expects_answer=True)

    # --- running the picked actions ----------------------------------------------

    def _reroute(self, call: ToolCall) -> ToolCall:
        """ "Open Gmail" asked as an app: Gmail is a website, so open the site."""
        from .actions import laptop, web

        if call.name == "open_app" and isinstance(call.args, dict):
            name = str(call.args.get("app", "")).strip()
            if name.lower() in web.SITES and laptop.find_app(name) is None:
                return ToolCall("open_site", {"site": name})
        return call

    def _did_you_mean(self, calls, text, source, lang, provider, on_text) -> Reply | None:
        """Low confidence: name what was understood and wait for a yes.

        Looking something up (weather, battery, a search) runs without
        asking, because a wrong guess there does no harm.
        """
        gate = self.core.gate
        steps, whats = [], []
        for call in calls:
            verdict = gate.check(self._reroute(call), source, provider)
            if verdict.status not in ("allow", "confirm"):
                return None       # something is refused anyway: the normal path explains it
            steps.append({"action": verdict.action, "args": verdict.args})
            whats.append(verdict.said(lang))
        if all(step["action"].changes_nothing(step["args"]) for step in steps):
            return None
        what = prompts.join_steps(lang, whats)
        self._pending = {
            "kind": "meant", "steps": steps, "rest": [], "done": [], "what": what, "said": "",
            "provider": provider, "device": source.device, "text": text, "lang": lang,
            "at": time.time(), "asked_again": False,
        }
        self.core.log.add("did_you_mean", {"heard": text}, "asked",
                          "not heard clearly: " + what, provider, source.device)
        reply = self._fixed(prompts.phrase(lang, "did_you_mean", what=what), on_text,
                            pending=self.pending())
        reply.provider = provider
        reply.outcomes = [Outcome(step["action"].name, "asked", what) for step in steps]
        return reply

    def _run_steps(self, calls, text, source, lang, provider, on_text, on_reset,
                   outcomes: list[Outcome], already_said: str) -> Reply:
        """Run the picked actions in order. Stop and ask at a step that needs a yes.

        Each entry of "calls" is a tool call, or (tool call, who picked it).
        Starting a routine puts the routine's own steps at the front of the line.
        """
        gate = self.core.gate
        queue = [item if isinstance(item, tuple) else (item, provider) for item in calls]
        # Several steps: say the plan in one line first, then do it.
        plan = ""
        if len(queue) > 1 and not outcomes:
            plan = self._say_plan([call for call, _ in queue], lang, on_text)
        while queue:
            call, who = queue.pop(0)
            call = self._reroute(call)
            verdict = gate.check(call, source, who)
            name = verdict.action.name if verdict.action else str(call.name)
            if verdict.status == "block":
                outcome = Outcome(name, "blocked", verdict.reason)
            elif verdict.status == "fail":
                outcome = Outcome(name, "failed", verdict.reason)
            elif verdict.status == "confirm":
                # Wait for the answer. The steps after this one wait with it.
                self._pending = {
                    "kind": "confirm", "steps": [{"action": verdict.action, "args": verdict.args}],
                    "rest": list(queue), "done": list(outcomes),
                    "what": verdict.said(lang), "provider": who, "device": source.device,
                    "text": text, "lang": lang, "at": time.time(), "asked_again": False,
                    "said": already_said,
                }
                asked = Outcome(name, "asked", verdict.what)
                self._publish(asked)
                question = prompts.phrase(lang, "confirm", what=verdict.said(lang))
                if on_text:
                    on_text(question)
                return Reply(text=(plan + " " + question).strip(), provider=provider,
                             outcomes=[*outcomes, asked], pending=self.pending())
            else:
                outcome = gate.run(verdict.action, verdict.args, source, who, on_text)
                if name == "run_routine" and outcome.status == "done":
                    steps = self._routine_steps(verdict.args["name"])
                    queue = steps + queue
                    plan = (plan + " " + self._say_plan([c for c, _ in steps], lang,
                                                        on_text)).strip()
            outcomes.append(outcome)
            self._publish(outcome)
        reply = self._reply_for(text, (already_said + " " + plan).strip(), outcomes, provider,
                                on_text, on_reset)
        if plan:
            reply.text = f"{plan} {reply.text}".strip()
        return reply

    def _routine_steps(self, name: str) -> list[tuple[ToolCall, str]]:
        """The steps of a routine, to be run one by one through the safety gate."""
        from .safety import ROUTINE

        routine = self.core.routines.find(name)
        if routine is None:
            return []
        return [(ToolCall(step["action"], dict(step["args"])), ROUTINE)
                for step in routine["steps"]]

    def _say_plan(self, calls: list[ToolCall], lang: str, on_text) -> str:
        plan = self._plan_line(calls, lang)
        if plan and on_text:
            on_text(plan + " ")
        return plan

    def _plan_line(self, calls: list[ToolCall], lang: str) -> str:
        """ "I will open the app Chrome, then take a screenshot." """
        from .actions import hindi

        whats = []
        for call in calls:
            call = self._reroute(call)
            act = REGISTRY.get(str(call.name)) or REGISTRY.get(str(call.name).lower())
            if act is None:
                continue
            try:
                args = validate_args(act, call.args)
                said = (hindi.describe(act.name, args) if lang == "hi" else None) \
                    or act.describe(args)
            except (ActionError, KeyError, TypeError):
                continue
            whats.append(said)
        if len(whats) < 2:
            return ""
        return prompts.phrase(lang, "plan", steps=prompts.join_steps(lang, whats))

    def _reply_for(self, user_text, already_said, outcomes, provider, on_text, on_reset) -> Reply:
        """Step 5: turn the results into a spoken reply. No tools are offered."""
        ui = next((o.ui for o in outcomes if o.ui), None)
        ready = [o.speak for o in outcomes if o.speak]
        if len(outcomes) == 1 and ready:
            # The action already produced the words (a camera answer).
            return Reply(text=ready[0], provider=self.core.router.last_used or provider,
                         outcomes=outcomes, ui=ui)

        # A plain action that worked has a ready sentence, in English and in
        # Hindi ("Opened Chrome." / "Chrome खोल दिया है।"). It is spoken at once.
        # Asking the AI to word it would add about a second and say the same.
        lang = language.detect(user_text)
        if outcomes and all(o.status == "done" and o.hi for o in outcomes):
            text = " ".join(o.hi if lang == "hi" else o.message for o in outcomes)
            if on_text:
                on_text(text)
            return Reply(text=text, provider=provider, outcomes=outcomes, ui=ui)

        # The small offline model needs several seconds for every reply. For
        # anything with nothing to report, its plain message is spoken instead.
        chosen = self.core.router.providers.get(provider)
        if chosen is not None and chosen.local and all(o.data is None for o in outcomes):
            text = " ".join((o.hi if lang == "hi" and o.hi else o.message) for o in outcomes)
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
