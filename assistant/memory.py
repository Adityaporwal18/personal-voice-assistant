"""Memory: the last few turns of the conversation, and facts to remember."""

from __future__ import annotations

import json
import time

from .db import Database


class Memory:
    def __init__(self, db: Database):
        self._db = db

    # --- conversation ------------------------------------------------------

    def add_turn(self, role: str, text: str, provider: str = "", device: str = "",
                 meta: dict | None = None, ts: float | None = None) -> int:
        """Save one thing that was said. "meta" holds small facts about it, such
        as which speech engine heard it and how long each step took. "ts" is
        when it was said, if that was earlier than now."""
        if not text:
            return 0
        return self._db.execute(
            "INSERT INTO turns (ts, role, text, provider, device, meta) VALUES (?, ?, ?, ?, ?, ?)",
            (ts or time.time(), role, self._db.cipher.enc(text), provider, device,
             json.dumps(meta) if meta else None),
        )

    def set_meta(self, turn_id: int, meta: dict) -> None:
        if turn_id:
            self._db.execute("UPDATE turns SET meta = ? WHERE id = ?",
                             (json.dumps(meta), turn_id))

    def recent_turns(self, limit: int = 50) -> list[dict]:
        rows = self._db.query("SELECT * FROM turns ORDER BY id DESC LIMIT ?", (int(limit),))
        for row in rows:
            row["text"] = self._db.cipher.dec(row["text"])
            row["meta"] = json.loads(row["meta"]) if row.get("meta") else {}
        return list(reversed(rows))

    def recent_messages(self, exchanges: int) -> list[dict]:
        """The last few exchanges in the form the AI services expect."""
        if exchanges <= 0:
            return []
        # Only use turns from the last 30 minutes: older talk is a new conversation.
        cutoff = time.time() - 30 * 60
        turns = [t for t in self.recent_turns(exchanges * 2) if t["ts"] >= cutoff]
        while turns and turns[0]["role"] != "user":
            turns.pop(0)
        return [{"role": t["role"], "content": t["text"]} for t in turns if t["text"]]

    def clear_turns(self) -> None:
        self._db.execute("DELETE FROM turns")

    # --- facts ---------------------------------------------------------------

    def add_fact(self, text: str) -> int:
        return self._db.execute(
            "INSERT INTO facts (ts, text) VALUES (?, ?)", (time.time(), self._db.cipher.enc(text)))

    def facts(self) -> list[dict]:
        rows = self._db.query("SELECT * FROM facts ORDER BY id")
        for row in rows:
            row["text"] = self._db.cipher.dec(row["text"])
        return rows

    def find_facts(self, words: str) -> list[dict]:
        """Facts that contain every word given."""
        needles = [w for w in words.lower().split() if w]
        return [f for f in self.facts()
                if needles and all(n in f["text"].lower() for n in needles)]

    def delete_fact(self, fact_id: int) -> None:
        self._db.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
