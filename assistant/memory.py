"""Memory: the last few turns of the conversation, and facts to remember."""

from __future__ import annotations

import json
import time

from .db import Database

CONVERSATION_GAP = 30 * 60       # a silence this long starts a new conversation
SUMMARY_KEY = "conversation_summary"
SUMMARY_LETTERS = 700            # the summary is never longer than this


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

    def conversation(self, limit: int = 400) -> list[dict]:
        """The turns of the conversation that is going on now, oldest first.

        A silence of more than 30 minutes starts a new conversation.
        """
        turns = [t for t in self.recent_turns(limit) if t["text"]]
        if not turns or time.time() - turns[-1]["ts"] > CONVERSATION_GAP:
            return []
        start = len(turns) - 1
        while start > 0 and turns[start]["ts"] - turns[start - 1]["ts"] <= CONVERSATION_GAP:
            start -= 1
        return turns[start:]

    def _split(self, exchanges: int) -> tuple[list[dict], list[dict]]:
        """(older turns, the last few turns) of the conversation going on now."""
        turns = self.conversation()
        if exchanges <= 0:
            return turns, []
        recent = turns[-exchanges * 2:]
        while recent and recent[0]["role"] != "user":
            recent = recent[1:]
        return turns[:len(turns) - len(recent)], recent

    def recent_messages(self, exchanges: int) -> list[dict]:
        """The last few exchanges, word for word, in the form the AI services expect."""
        if exchanges <= 0:
            return []
        return [{"role": t["role"], "content": t["text"]} for t in self._split(exchanges)[1]]

    # --- the older part of a long conversation ---------------------------------
    #
    # Only the last few exchanges are sent word for word. In a long chat the
    # older ones are kept as a short summary, so the AI still knows what was
    # talked about without every message growing longer and longer.

    def summary(self) -> dict | None:
        """The summary of the older part of the conversation going on now, or None."""
        raw = self._db.get_secret(SUMMARY_KEY)
        turns = self.conversation()
        if not raw or not turns:
            return None
        summary = json.loads(raw)
        # A summary of an earlier conversation says nothing about this one.
        return summary if summary.get("upto", 0) >= turns[0]["id"] else None

    def set_summary(self, text: str, upto: int) -> None:
        self._db.put_secret(SUMMARY_KEY, json.dumps({"text": text[:SUMMARY_LETTERS],
                                                     "upto": int(upto)}))

    def not_summarised(self, exchanges: int) -> list[dict]:
        """Older turns of this conversation that the summary does not cover yet."""
        older = self._split(exchanges)[0]
        summary = self.summary()
        upto = summary["upto"] if summary else 0
        return [t for t in older if t["id"] > upto]

    def earlier(self, exchanges: int) -> str:
        """What was said before the last few exchanges, for the AI: the summary,
        plus a line for each older turn the summary does not cover yet."""
        summary = self.summary()
        lines = [summary["text"]] if summary and summary["text"] else []
        for turn in self.not_summarised(exchanges)[-8:]:
            who = "The user" if turn["role"] == "user" else "You"
            words = " ".join(turn["text"].split())
            lines.append(f"{who} said: {words[:160]}{'…' if len(words) > 160 else ''}")
        return "\n".join(lines)

    def clear_turns(self) -> None:
        self._db.execute("DELETE FROM turns")
        self._db.delete_secret(SUMMARY_KEY)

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
