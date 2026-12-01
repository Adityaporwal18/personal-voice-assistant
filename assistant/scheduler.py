"""Reminders, alarms and timers.

They are saved in the database, so they survive a restart. A small background
thread checks once a second and announces whatever is due: a spoken line on
the laptop, a system notification, and a message in the app.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

KINDS = ("reminder", "alarm", "timer")
ALARM_SOUND = [880.0, 660.0, 880.0, 660.0, 880.0, 660.0]


class Scheduler:
    def __init__(self, core, runtime=None):
        self.core = core
        self.runtime = runtime        # set by the server, to speak on the laptop
        self._db = core.db
        self._running = False
        self._thread: threading.Thread | None = None

    # --- storage -----------------------------------------------------------------

    def add(self, kind: str, due: float, text: str) -> int:
        return self._db.execute(
            "INSERT INTO schedule (kind, due, text, status, created) VALUES (?, ?, ?, ?, ?)",
            (kind, float(due), self._db.cipher.enc(text), "pending", time.time()))

    def pending(self) -> list[dict]:
        rows = self._db.query(
            "SELECT id, kind, due, text FROM schedule WHERE status = 'pending' ORDER BY due")
        for row in rows:
            row["text"] = self._db.cipher.dec(row["text"])
            row["when"] = describe_time(row["due"])
        return rows

    def cancel(self, item_id: int) -> None:
        self._db.execute("UPDATE schedule SET status = 'cancelled' WHERE id = ?", (item_id,))

    # --- announcing ----------------------------------------------------------------

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._running = False

    def _run(self) -> None:
        while self._running:
            try:
                self.tick()
            except Exception as exc:
                self.core.events.publish("error", message=f"Scheduler: {exc}")
            time.sleep(1.0)

    def tick(self, now: float | None = None) -> list[dict]:
        """Announce everything that is due. Returns what was announced."""
        now = time.time() if now is None else now
        due = [item for item in self.pending() if item["due"] <= now]
        for item in due:
            self._db.execute("UPDATE schedule SET status = 'done' WHERE id = ?", (item["id"],))
            late = now - item["due"] > 300      # the laptop was off when it was due
            self._announce(item, late)
        return due

    def _announce(self, item: dict, late: bool) -> None:
        text = item["text"]
        if item["kind"] == "timer":
            line = f"Your {text} timer is done." if text else "Your timer is done."
        elif item["kind"] == "alarm":
            line = f"Alarm: {text}." if text else "This is your alarm."
        else:
            line = f"Reminder: {text}."
        if late:
            line = f"While I was off, this was due {describe_time(item['due'])}. {line}"
        self.core.log.add(item["kind"], {"text": text}, "done", "announced")
        self.core.events.publish("reminder", kind=item["kind"], text=line)
        from .actions import laptop

        laptop.notify(self.core.settings.name, line)
        threading.Thread(target=self._speak, args=(line, item["kind"] == "alarm"), daemon=True,
                         name="reminder-voice").start()

    def _speak(self, line: str, alarm: bool) -> None:
        runtime = self.runtime
        if runtime is None or runtime.speaker is None:
            return
        play = runtime.laptop_play()
        if play is None:
            return
        # Do not talk over a conversation: wait until the assistant is idle.
        for _ in range(60):
            if self.core.state == "idle":
                break
            time.sleep(0.5)
        try:
            from .audio.io import tone

            if alarm:
                play(tone(ALARM_SOUND, seconds=0.16), 24000)   # an alarm rings even in silent mode
            if self.core.settings.get("silent_mode"):
                return
            samples, rate = runtime.speaker.synth(line)
            if len(samples):
                play(samples, rate)
        except Exception:
            pass   # the reminder was still shown in the app and as a notification


def _clock(moment: datetime) -> tuple[int, int, str]:
    hour = moment.hour % 12 or 12
    return hour, moment.minute, "AM" if moment.hour < 12 else "PM"


def describe_time_hi(timestamp: float) -> str:
    """A time the way it is said in Hindi: "आज शाम 6 बजे", "कल सुबह 7 बजकर 30 मिनट पर"."""
    moment = datetime.fromtimestamp(timestamp)
    days = (moment.date() - datetime.now().date()).days
    day = {0: "आज", 1: "कल", -1: "कल"}.get(days, f"{moment.day} तारीख को")
    part = ("सुबह" if 4 <= moment.hour < 12 else "दोपहर" if moment.hour < 16
            else "शाम" if moment.hour < 20 else "रात")
    hour, minute, _ = _clock(moment)
    clock = f"{hour} बजे" if minute == 0 else f"{hour} बजकर {minute} मिनट पर"
    return f"{day} {part} {clock}"


def describe_time(timestamp: float) -> str:
    """A time the way a person would say it: "today at 6 PM", "tomorrow at 7:30 AM"."""
    moment = datetime.fromtimestamp(timestamp)
    days = (moment.date() - datetime.now().date()).days
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days, f"on {moment:%A %d %B}")
    hour, minute, half = _clock(moment)
    clock = f"{hour} {half}" if minute == 0 else f"{hour}:{minute:02d} {half}"
    return f"{day} at {clock}"
