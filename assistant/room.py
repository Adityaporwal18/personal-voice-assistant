"""What the room on the home screen shows from real data.

- The pinboard: reminders that are waiting, saved routines, what was done
  today and what was refused today. At most six notes, newest first.
- The window: the weather, when the weather action reported it lately.

Nothing here does anything. It only reads what the assistant already keeps
(the schedule, the routines, the action log), so the notes are always true.
"""

from __future__ import annotations

import time
from datetime import datetime

from .actions.registry import REGISTRY

MAX_NOTES = 6
WEATHER_FRESH = 3 * 3600          # a weather report is shown in the window this long
REFUSED = ("blocked", "denied")
LABELS = {"reminder": "Reminder", "alarm": "Alarm", "timer": "Timer"}


def _short(text, limit: int = 90) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _clock(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp)
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


class Room:
    def __init__(self, core):
        self.core = core
        self._weather: dict | None = None
        core.events.subscribe(self._on_event)

    # --- the window --------------------------------------------------------------------

    def _on_event(self, event: dict) -> None:
        if event.get("type") != "action":
            return
        card = event.get("card") or {}
        if card.get("kind") == "weather" and card.get("sky") and self._is_home(card.get("place")):
            self._weather = {"sky": str(card["sky"]), "place": str(card.get("place") or ""),
                             "at": float(event.get("ts") or time.time())}

    def _is_home(self, place) -> bool:
        """The window looks out on the home city, not on a city that was only asked about."""
        home = str(self.core.settings.get("home_city") or "").strip().lower()
        place = str(place or "").strip().lower()
        if not home or not place:
            return True
        return home in place or place.split(",")[0].strip() in home

    def weather(self, now: float | None = None) -> dict | None:
        """The last weather report for the home city, while it is fresh."""
        now = time.time() if now is None else now
        if self._weather and now - self._weather["at"] <= WEATHER_FRESH:
            return {**self._weather, "until": self._weather["at"] + WEATHER_FRESH}
        return None

    # --- the pinboard ------------------------------------------------------------------

    def _what(self, row: dict) -> str:
        """An action from the log in a few words: "open Chrome"."""
        act = REGISTRY.get(row["action"])
        if act is not None:
            try:
                return _short(act.describe(row.get("args") or {}), 70)
            except Exception:
                pass
        return _short(str(row["action"]).replace("_", " "), 70)

    def notes(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        core = self.core
        notes: list[dict] = []

        # Reminders, alarms and timers that are waiting.
        created = {row["id"]: row["created"] for row in core.db.query(
            "SELECT id, created FROM schedule WHERE status = 'pending'")}
        for item in core.scheduler.pending():
            label = LABELS.get(item["kind"], "Reminder")
            # A timer or an alarm has no words of its own: its note shows when it rings.
            title = _short(item["text"], 60) or f"Rings at {_clock(item['due'])}"
            notes.append({
                "id": f"schedule-{item['id']}", "kind": "reminder", "label": label,
                "title": title, "body": item["when"],
                "lines": [f"{label}: {_short(item['text'], 200) or title}", f"Due {item['when']}."],
                "screen": "activity", "at": created.get(item["id"], item["due"]), "due": item["due"]})

        # Saved routines.
        for routine in core.routines.all():
            steps = routine.get("steps") or []
            lines = []
            for step in steps:
                act = REGISTRY.get(step.get("action", ""))
                try:
                    lines.append(_short(act.describe(step.get("args") or {}) if act else step.get("action"), 120))
                except Exception:
                    lines.append(_short(step.get("action"), 120))
            count = f"{len(steps)} step" + ("" if len(steps) == 1 else "s")
            notes.append({
                "id": f"routine-{routine['id']}", "kind": "routine", "label": "Routine",
                "title": _short(routine["name"], 40), "body": f'{count}. Say "{_short(routine["name"], 40)}".',
                "lines": [f"{n}. {line}" for n, line in enumerate(lines, 1)],
                "screen": "settings", "at": routine.get("created") or 0})

        # Today in the action log: one note for everything that was done, and
        # one for each request that was refused.
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today = [row for row in core.log.recent(300) if row["ts"] >= midnight]
        done = [row for row in today if row["status"] == "done" and row["action"] in REGISTRY]
        if done:
            newest = [self._what(row) for row in done[:3]]
            notes.append({
                "id": "done-today", "kind": "done", "label": "Done today",
                "title": str(len(done)), "body": _short("Last: " + ", ".join(newest), 110),
                "lines": [f"{_clock(row['ts'])} · {self._what(row)}" for row in done[:20]],
                "screen": "activity", "at": done[0]["ts"], "count": len(done)})
        for row in today:
            if row["status"] not in REFUSED:
                continue
            reason = _short(row.get("detail") or "Refused.", 160)
            reason = reason[0].upper() + reason[1:]
            notes.append({
                "id": f"refused-{row['id']}", "kind": "refused", "label": "Refused",
                "title": self._what(row), "body": reason,
                "lines": [f"Asked at {_clock(row['ts'])}: {self._what(row)}.", reason],
                "screen": "activity", "at": row["ts"]})

        notes.sort(key=lambda note: note["at"], reverse=True)
        return {"notes": notes[:MAX_NOTES], "more": max(0, len(notes) - MAX_NOTES)}
