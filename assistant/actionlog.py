"""The action log: every action the AI asked for, with the time and the result.

Status values:
  done     the action ran
  failed   it was allowed but did not work
  blocked  the safety gate refused it
  asked    the assistant is waiting for "yes" or "no"
  denied   the user said no, or did not answer in time
"""

from __future__ import annotations

import json
import time

from .db import Database


class ActionLog:
    def __init__(self, db: Database):
        self._db = db

    def add(self, action: str, args: dict, status: str, detail: str = "",
            provider: str = "", device: str = "") -> None:
        self._db.execute(
            "INSERT INTO action_log (ts, action, args, status, detail, provider, device) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (time.time(), action, self._db.cipher.enc(json.dumps(args, ensure_ascii=False)),
             status, self._db.cipher.enc(detail), provider, device),
        )

    def recent(self, limit: int = 100) -> list[dict]:
        rows = self._db.query(
            "SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (int(limit),))
        for row in rows:
            row["args"] = json.loads(self._db.cipher.dec(row["args"]) or "{}")
            row["detail"] = self._db.cipher.dec(row["detail"] or "")
        return rows
