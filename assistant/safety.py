"""The safety gate. Every action the AI asks for passes through here.

Order of checks:
  1. Allowlist: the action name must be in the registry.
  2. The action must not be switched off in Settings.
  3. The speaker must be verified (voice lock or PIN).
  4. The input must match the action's schema.
  5. Payment blocklist: banking, UPI and wallet apps and sites are refused.
  6. Confirmation: risky actions wait for a "yes" from the user.
  7. Sensitive actions also need a face or PIN check before they run.

Everything is written to the action log, including what was refused.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import blocklist
from .actions import hindi
from .actions.registry import REGISTRY, Action, ActionError, validate_args
from .providers.base import ToolCall
from .types import Outcome, Source

NOT_ALLOWED = "That is not on my list of allowed actions, so I cannot do it."
ROUTINE = "routine"      # the "who picked this" label for the steps of a routine
RULE = "rule"            # picked by a fixed rule in code, not by a model


@dataclass
class ActionContext:
    """What an action function is given when it runs."""
    core: object                 # the Core: settings, database, scheduler, AI router
    source: Source
    on_text: object = None       # lets an action stream a spoken answer


@dataclass
class Verdict:
    status: str                  # allow | confirm | block | fail
    action: Action | None = None
    args: dict | None = None
    reason: str = ""
    what: str = ""               # "close the app Chrome", used in the question
    what_hi: str = ""            # the same in Hindi

    def said(self, lang: str) -> str:
        return self.what_hi if lang == "hi" and self.what_hi else self.what


class Gate:
    def __init__(self, core):
        self.core = core

    def check(self, call: ToolCall, source: Source, provider: str) -> Verdict:
        log = self.core.log
        raw_args = call.args if isinstance(call.args, dict) else {}
        name = str(call.name or "").strip()

        # 1. Allowlist. Accept a name that differs only in letter case.
        act = REGISTRY.get(name) or REGISTRY.get(name.lower())
        if act is None:
            log.add(name[:60] or "unknown", raw_args, "blocked", "not on the allowlist",
                    provider, source.device)
            return Verdict("block", reason=NOT_ALLOWED)

        def block(reason: str) -> Verdict:
            log.add(act.name, raw_args, "blocked", reason, provider, source.device)
            return Verdict("block", act, reason=reason)

        # 2. Switched off by the user.
        if act.name in self.core.settings.get("disabled_actions"):
            return block("That action is switched off in Settings.")

        # 3. Unknown speaker.
        if not source.verified:
            return block("I did not recognise your voice, so I cannot do that.")

        # 4. Input must match the schema.
        try:
            args = validate_args(act, call.args)
        except ActionError as exc:
            return block(f"The request was not valid: {exc}")

        # 5. Payment blocklist, before and after names are resolved.
        reason = blocklist.check(act.name, args)
        if reason:
            return block(reason)
        if act.prepare:
            try:
                args = act.prepare(ActionContext(self.core, source), args)
            except ActionError as exc:
                log.add(act.name, raw_args, "failed", str(exc), provider, source.device)
                return Verdict("fail", act, reason=str(exc))
            reason = blocklist.check(act.name, args)
            if reason:
                return block(reason)

        # 6. Confirmation. Free models pick the wrong action more often, so
        # more kinds of actions are read back when one of them chose it.
        what = act.describe(args)
        what_hi = hindi.describe(act.name, args) or what
        # (The steps of a routine were chosen by the user in Settings, not by a
        # model, so the extra read-back for free models does not apply to them.)
        if act.needs_confirm(args) or (act.confirm_free and provider not in ("claude", ROUTINE, RULE)):
            log.add(act.name, args, "asked", what, provider, source.device)
            return Verdict("confirm", act, args, what=what, what_hi=what_hi)

        return Verdict("allow", act, args, what=what, what_hi=what_hi)

    def run(self, act: Action, args: dict, source: Source, provider: str,
            on_text=None) -> Outcome:
        """Run an action that passed check() (and was confirmed, if needed)."""
        log = self.core.log

        # Defence in depth: check the list and the blocklist again right before running.
        if REGISTRY.get(act.name) is not act:
            log.add(act.name, args, "blocked", "not on the allowlist", provider, source.device)
            return Outcome(act.name, "blocked", NOT_ALLOWED)
        reason = blocklist.check(act.name, args)
        if reason:
            log.add(act.name, args, "blocked", reason, provider, source.device)
            return Outcome(act.name, "blocked", reason)

        # 7. Sensitive actions need a face or PIN check.
        if act.sensitive:
            problem = self.core.security.identity_problem(source)
            if problem:
                face = self.core.security.face
                if source.local and face is not None and self.core.security.face_unlock_active():
                    # The camera did not see the owner: keep the photo it took.
                    self.core.intruders.alert("face", source.device,
                                              photo=getattr(face, "last_photo", None))
                log.add(act.name, args, "blocked", problem, provider, source.device)
                return Outcome(act.name, "blocked", problem, ui={"need_pin": True})

        try:
            result = act.func(ActionContext(self.core, source, on_text), **args)
        except ActionError as exc:
            log.add(act.name, args, "failed", str(exc), provider, source.device)
            return Outcome(act.name, "failed", str(exc))
        except Exception as exc:  # a bug in an action must not crash the assistant
            log.add(act.name, args, "failed", f"error: {exc}", provider, source.device)
            return Outcome(act.name, "failed", "Something went wrong while doing that.")

        status = "done" if result.ok else "failed"
        log.add(act.name, args, status, result.message, provider, source.device)
        return Outcome(act.name, status, result.message, result.data, result.speak, result.ui,
                       result.hi)
