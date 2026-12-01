"""Intruder alert: keep a photo and the sound when someone who is not the owner
tries to give a command.

It is triggered when the voice lock turns a voice down, and when face unlock
does not see the owner before a sensitive action. What is kept:

- the sound of what was said (a short clip), and
- one photo from the laptop camera, if the attempt was made at the laptop.

Both are encrypted and stay in the data folder on this laptop. They are
never sent to an AI service. They are shown on the Security screen of the
laptop and of every paired phone. Only the newest 30 are kept.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

KEEP = 30
QUIET_SECONDS = 20        # at most one alert in this many seconds
MAX_CLIP_SECONDS = 12


class Intruders:
    def __init__(self, core):
        self._core = core
        self._db = core.db
        self._folder = Path(core.folder) / "intruders"
        self._last = 0.0
        self._lock = threading.Lock()

    def enabled(self) -> bool:
        return bool(self._core.settings.get("intruder_alert"))

    # --- recording -------------------------------------------------------------

    def alert(self, kind: str, device: str, score: float = 0.0, audio: np.ndarray | None = None,
              photo: bytes | None = None, take_photo: bool = False) -> None:
        """Note an attempt, in the background, so the spoken reply is not held up.

        take_photo: take a picture with the laptop camera now (only for
        attempts made at the laptop itself).
        """
        if not self.enabled() or time.time() - self._last < QUIET_SECONDS:
            return
        self._last = time.time()
        threading.Thread(target=self._record, daemon=True, name="intruder-alert",
                         args=(kind, device, score, audio, photo, take_photo)).start()

    def _record(self, kind, device, score, audio, photo, take_photo) -> int:
        from ..audio.io import SAMPLE_RATE, to_wav

        if photo is None and take_photo and self._core.camera is not None:
            try:
                photo = self._core.camera.capture()
            except Exception:
                photo = None          # no camera, or not allowed: the sound is kept anyway
        clip = None
        if audio is not None and len(audio):
            clip = to_wav(np.asarray(audio, dtype=np.float32)[:MAX_CLIP_SECONDS * SAMPLE_RATE],
                          SAMPLE_RATE)
        cipher = self._db.cipher
        with self._lock:
            row = self._db.execute(
                "INSERT INTO intruders (ts, kind, device, score, has_photo, has_audio) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), kind, device, float(score), int(bool(photo)), int(bool(clip))))
            self._folder.mkdir(parents=True, exist_ok=True)
            if photo:
                (self._folder / f"{row}.photo").write_text(cipher.enc_bytes(photo))
            if clip:
                (self._folder / f"{row}.sound").write_text(cipher.enc_bytes(clip))
            self._forget_old()
        self._core.log.add("intruder_alert", {"kind": kind, "score": round(score, 2)}, "done",
                           "photo and sound kept" if photo and clip else
                           "sound kept" if clip else "photo kept" if photo else "noted",
                           device=device)
        self._core.events.publish("intruder", id=row, kind=kind, from_device=device,
                                  photo=bool(photo), sound=bool(clip))
        return row

    def _forget_old(self) -> None:
        rows = self._db.query("SELECT id FROM intruders ORDER BY id DESC LIMIT -1 OFFSET ?", (KEEP,))
        for old in rows:
            self._remove(old["id"])

    def _remove(self, alert_id: int) -> None:
        self._db.execute("DELETE FROM intruders WHERE id = ?", (int(alert_id),))
        for suffix in ("photo", "sound"):
            (self._folder / f"{int(alert_id)}.{suffix}").unlink(missing_ok=True)

    # --- reading ------------------------------------------------------------------

    def recent(self) -> list[dict]:
        return self._db.query("SELECT * FROM intruders ORDER BY id DESC LIMIT ?", (KEEP,))

    def _file(self, alert_id: int, suffix: str) -> bytes:
        path = self._folder / f"{int(alert_id)}.{suffix}"
        if not path.is_file():
            return b""
        return self._db.cipher.dec_bytes(path.read_text())

    def photo(self, alert_id: int) -> bytes:
        return self._file(alert_id, "photo")

    def sound(self, alert_id: int) -> bytes:
        return self._file(alert_id, "sound")

    def clear(self) -> None:
        for row in self._db.query("SELECT id FROM intruders"):
            self._remove(row["id"])
