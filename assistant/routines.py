"""Routines: a name plus a list of actions, made by the user in Settings.

"Start study mode" then runs those actions in order. Each step is one action
from the allowlist with its inputs. A routine can do nothing that a spoken
command could not do: every step goes through the safety gate when it runs,
and a step that needs a yes still asks.
"""

from __future__ import annotations

import difflib
import json
import re
import time

from . import blocklist
from .actions.registry import REGISTRY, ActionError, validate_args

MAX_STEPS = 8
MAX_ROUTINES = 30
NAME_PATTERN = re.compile(r"^[\w][\w '-]{1,39}$", re.UNICODE)
# A routine must not start another routine (no loops), and these make no sense in one.
NOT_IN_ROUTINES = {"run_routine", "set_silent_mode"}


class RoutineError(ValueError):
    """A routine could not be saved. The message is shown to the user."""


class Routines:
    def __init__(self, db):
        self._db = db

    def all(self) -> list[dict]:
        rows = self._db.query("SELECT * FROM routines ORDER BY name")
        for row in rows:
            row["steps"] = json.loads(self._db.cipher.dec(row["steps"]))
        return rows

    def names(self) -> list[str]:
        return [row["name"] for row in self._db.query("SELECT name FROM routines ORDER BY name")]

    def find(self, said: str) -> dict | None:
        """The routine the user means: "study mode", "start study mode", "studdy mode"."""
        wanted = _key(said)
        routines = self.all()
        by_key = {_key(r["name"]): r for r in routines}
        if wanted in by_key:
            return by_key[wanted]
        close = difflib.get_close_matches(wanted, list(by_key), n=1, cutoff=0.75)
        return by_key[close[0]] if close else None

    def check_steps(self, steps) -> list[dict]:
        """Check every step against the allowlist, its schema and the payment blocklist."""
        if not isinstance(steps, list) or not steps:
            raise RoutineError("A routine needs at least one step.")
        if len(steps) > MAX_STEPS:
            raise RoutineError(f"A routine can have at most {MAX_STEPS} steps.")
        clean = []
        for number, step in enumerate(steps, start=1):
            name = str(step.get("action", "")) if isinstance(step, dict) else ""
            act = REGISTRY.get(name)
            if act is None or name in NOT_IN_ROUTINES:
                raise RoutineError(f"Step {number}: {name or 'that'} is not an action a routine "
                                   "can use.")
            args = step.get("args") or {}
            try:
                args = validate_args(act, args)
            except ActionError as exc:
                raise RoutineError(f"Step {number} ({name}): {exc}.") from exc
            reason = blocklist.check(name, args)
            if reason:
                raise RoutineError(f"Step {number} ({name}): {reason}")
            clean.append({"action": name, "args": args})
        return clean

    def save(self, name: str, steps) -> dict:
        name = " ".join(str(name).split())
        if not NAME_PATTERN.match(name):
            raise RoutineError("Give the routine a short name, for example: study mode.")
        steps = self.check_steps(steps)
        existing = next((r for r in self.all() if _key(r["name"]) == _key(name)), None)
        packed = self._db.cipher.enc(json.dumps(steps, ensure_ascii=False))
        if existing:
            self._db.execute("UPDATE routines SET name = ?, steps = ? WHERE id = ?",
                             (name, packed, existing["id"]))
            routine_id = existing["id"]
        else:
            if len(self.names()) >= MAX_ROUTINES:
                raise RoutineError(f"There can be at most {MAX_ROUTINES} routines.")
            routine_id = self._db.execute(
                "INSERT INTO routines (name, steps, created) VALUES (?, ?, ?)",
                (name, packed, time.time()))
        return {"id": routine_id, "name": name, "steps": steps}

    def delete(self, routine_id: int) -> None:
        self._db.execute("DELETE FROM routines WHERE id = ?", (int(routine_id),))


def _key(name: str) -> str:
    """ "Start Study Mode!" and "study mode" are the same routine."""
    words = re.findall(r"\w+", name.lower(), re.UNICODE)
    while words and words[0] in ("start", "run", "begin", "do", "the", "my", "shuru", "chalu",
                                 "शुरू", "चालू"):
        words = words[1:]
    while words and words[-1] in ("routine", "now", "please", "karo", "kar", "do", "करो", "shuru",
                                  "chalu", "start", "शुरू", "चालू", "kijiye", "dijiye"):
        words = words[:-1]
    return " ".join(words)
