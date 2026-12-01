"""A log of what the wake listener noticed, so its level can be tuned.

Every time the keyword spotter thought it heard the wake phrase, one line is
kept: what it heard, the score, and what was decided. Two kinds of mistakes
are marked afterwards:

- false wake:  the assistant woke up, but nobody gave a command
- missed wake: a phrase was turned down, and right after that the user had
               to press the button instead

The text is encrypted like the rest of the database, and only the last 500
lines are kept.
"""

from __future__ import annotations

import time

KEEP = 500
MISSED_WITHIN = 10.0     # seconds between a turned-down phrase and the button press


class WakeLog:
    def __init__(self, db):
        self._db = db

    def add(self, info: dict) -> int:
        row = self._db.execute(
            "INSERT INTO wake_log (ts, heard, score, decision, checked, outcome) "
            "VALUES (?, ?, ?, ?, ?, '')",
            (time.time(), self._db.cipher.enc(info.get("heard", "")),
             float(info.get("score", 0.0)), info.get("decision", ""),
             self._db.cipher.enc(info.get("checked", ""))))
        self._db.execute("DELETE FROM wake_log WHERE id <= ?", (row - KEEP,))
        return row

    def mark_false_wake(self) -> None:
        """The last wake-up was followed by silence."""
        self._db.execute(
            "UPDATE wake_log SET outcome = 'false' WHERE id = (SELECT id FROM wake_log "
            "WHERE decision IN ('wake', 'verified') ORDER BY id DESC LIMIT 1) AND ts > ?",
            (time.time() - 60,))

    def mark_missed(self) -> bool:
        """The user pressed the button right after a phrase was turned down."""
        rows = self._db.query(
            "SELECT id, decision FROM wake_log WHERE ts > ? ORDER BY id DESC LIMIT 1",
            (time.time() - MISSED_WITHIN,))
        if rows and rows[0]["decision"] == "rejected":
            self._db.execute("UPDATE wake_log SET outcome = 'missed' WHERE id = ?",
                             (rows[0]["id"],))
            return True
        return False

    def recent(self, limit: int = 30) -> list[dict]:
        rows = self._db.query("SELECT * FROM wake_log ORDER BY id DESC LIMIT ?", (int(limit),))
        for row in rows:
            row["heard"] = self._db.cipher.dec(row["heard"])
            row["checked"] = self._db.cipher.dec(row["checked"] or "")
        return rows

    def stats(self, days: int = 7) -> dict:
        """Counts for the last few days, with one line of advice."""
        rows = self._db.query("SELECT decision, outcome FROM wake_log WHERE ts > ?",
                              (time.time() - days * 86400,))
        wakes = sum(1 for r in rows if r["decision"] in ("wake", "verified"))
        false = sum(1 for r in rows if r["outcome"] == "false")
        missed = sum(1 for r in rows if r["outcome"] == "missed")
        turned_down = sum(1 for r in rows if r["decision"] == "rejected")
        advice = ""
        if wakes >= 5 and false / wakes > 0.3:
            advice = "It wakes up by mistake quite often. Move the sensitivity slider down."
        elif missed >= 3 and missed >= false:
            advice = ("It missed you several times. Move the sensitivity slider up, or "
                      "train the wake word again.")
        return {"days": days, "wakes": wakes, "false": false, "missed": missed,
                "turned_down": turned_down, "advice": advice}
