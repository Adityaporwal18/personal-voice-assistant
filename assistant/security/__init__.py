"""Security: PIN, voice lock, face unlock and paired devices."""

from __future__ import annotations

import re
import time

from ..crypto import hash_pin, verify_pin
from ..db import Database
from ..settings import Settings
from ..types import Source
from .devices import Devices

PIN_PATTERN = re.compile(r"^\d{4,6}$")
MAX_WRONG_PINS = 5
PIN_LOCK_SECONDS = 5 * 60
UNLOCK_SECONDS = 10 * 60
SHORT_SPEECH_SECONDS = 1.5      # shorter speech cannot be compared reliably
RECENT_SECONDS = 60             # how long a passed voice check covers a short answer
MAX_VOICE_FAILS = 3             # this many failed voice checks in a row ask for the PIN


class SecurityError(ValueError):
    pass


class Security:
    def __init__(self, db: Database, settings: Settings):
        self._db = db
        self._settings = settings
        self.devices = Devices(db)
        self.voice = None   # set by the app when the voice lock model is ready
        self.face = None    # set by the app when face unlock is ready
        self._unlocked_until: dict[str, float] = {}
        self._voice_ok_at: dict[str, float] = {}     # when each device last passed the voice check
        self._voice_fails: dict[str, int] = {}       # failed voice checks in a row, per device
        self._pin_needed: set[str] = set()           # devices that must type the PIN first
        self.last_voice: dict[str, dict] = {}        # the last voice check of each device
        self._wrong_pins = 0
        self._pin_locked_until = 0.0

    # --- PIN ---------------------------------------------------------------

    def has_pin(self) -> bool:
        return self._db.get_secret("pin") is not None

    def set_pin(self, pin: str) -> None:
        if not PIN_PATTERN.match(pin):
            raise SecurityError("The PIN must be 4 to 6 digits")
        self._db.put_secret("pin", hash_pin(pin))

    def clear_pin(self) -> None:
        self._db.delete_secret("pin")

    def try_pin(self, pin: str, device: str) -> tuple[bool, str]:
        """Check a typed PIN. A correct PIN unlocks the device for ten minutes."""
        now = time.time()
        if now < self._pin_locked_until:
            wait = int((self._pin_locked_until - now) // 60) + 1
            return False, f"Too many wrong tries. Try again in {wait} minutes."
        stored = self._db.get_secret("pin")
        if stored is None:
            return False, "No PIN is set yet."
        if verify_pin(pin, stored):
            self._wrong_pins = 0
            self._unlocked_until[device] = now + UNLOCK_SECONDS
            # The PIN also ends "three voice checks failed".
            self._pin_needed.discard(device)
            self._voice_fails[device] = 0
            return True, "Unlocked for 10 minutes."
        self._wrong_pins += 1
        if self._wrong_pins >= MAX_WRONG_PINS:
            self._wrong_pins = 0
            self._pin_locked_until = now + PIN_LOCK_SECONDS
            return False, "Too many wrong tries. The PIN is locked for 5 minutes."
        return False, "Wrong PIN."

    def is_unlocked(self, device: str) -> bool:
        return self._unlocked_until.get(device, 0) > time.time()

    def lock(self, device: str) -> None:
        self._unlocked_until.pop(device, None)

    # --- voice lock ----------------------------------------------------------

    def voice_lock_active(self) -> bool:
        """True when a voice print is saved and the lock is switched on."""
        return bool(self._settings.get("voice_lock") and self.voice and self.voice.enrolled())

    def voice_check_needed(self, audio, device: str) -> bool:
        """True when this speech must be compared with the saved voice."""
        if not self.voice_lock_active() or self.is_unlocked(device) or device in self._pin_needed:
            return False
        short = len(audio) < SHORT_SPEECH_SECONDS * 16000
        return not (short and time.time() - self._voice_ok_at.get(device, 0) < RECENT_SECONDS)

    def voice_allowed(self, audio, device: str, count: bool = True,
                      score: float | None = None) -> tuple[bool, float]:
        """Is this the owner's voice? A PIN-unlocked device is always allowed.

        Three failed checks in a row stop voice commands from that device
        until the PIN is typed (only if a PIN is set: otherwise there would
        be no way back in).

        count: False for sound that was only overheard (while listening for a
        follow-up). A failed check there does not count towards the three.
        score: the voice score, if it was already worked out during the pause.
        """
        if not self.voice_lock_active() or self.is_unlocked(device):
            return True, 1.0
        if device in self._pin_needed:
            return False, 0.0
        # One or two words ("yes", "haan") are too short to compare reliably.
        # They are accepted only right after a command that passed the check.
        short = len(audio) < SHORT_SPEECH_SECONDS * 16000
        if short and time.time() - self._voice_ok_at.get(device, 0) < RECENT_SECONDS:
            return True, 1.0
        if score is None:
            score = self.voice.score(audio)
        threshold = float(self._settings.get("voice_threshold"))
        allowed = score >= threshold
        self.last_voice[device] = {"score": round(score, 2), "allowed": allowed,
                                   "threshold": threshold, "at": time.time()}
        if allowed:
            self._voice_ok_at[device] = time.time()
            self._voice_fails[device] = 0
        elif count:
            self._voice_fails[device] = self._voice_fails.get(device, 0) + 1
            if self._voice_fails[device] >= MAX_VOICE_FAILS and self.has_pin():
                self._pin_needed.add(device)
        return allowed, score

    def pin_needed(self, device: str) -> bool:
        """True after three failed voice checks: only the PIN lets this device back in."""
        return device in self._pin_needed and not self.is_unlocked(device)

    def voice_fails(self, device: str) -> int:
        return self._voice_fails.get(device, 0)

    # --- face unlock -------------------------------------------------------

    def face_unlock_active(self) -> bool:
        return bool(self._settings.get("face_unlock") and self.face and self.face.enrolled())

    # --- check before a sensitive action -------------------------------------

    def identity_problem(self, source: Source) -> str | None:
        """Return a message if a sensitive action must not run for this source."""
        if self.is_unlocked(source.device):
            return None
        if source.local and self.face_unlock_active():
            if self.face.owner_in_front():
                return None
            return ("I could not see your face on the camera. "
                    "Type your PIN in the app, then ask again.")
        if not source.local and self.has_pin():
            return "Type your PIN in the app first, then ask again."
        return None

    def status(self, device: str = "laptop") -> dict:
        from .voicelock import MAX_SAMPLES

        last = self.last_voice.get(device)
        return {
            "pin_set": self.has_pin(),
            "voice_enrolled": bool(self.voice and self.voice.enrolled()),
            "voice_samples": self.voice.count() if self.voice else 0,
            "voice_samples_max": MAX_SAMPLES,
            "voice_threshold": float(self._settings.get("voice_threshold")),
            "voice_last": None if last is None else {
                "score": last["score"], "allowed": last["allowed"],
                "seconds_ago": round(time.time() - last["at"])},
            "voice_fails": self.voice_fails(device),
            "pin_needed": self.pin_needed(device),
            "face_enrolled": bool(self.face and self.face.enrolled()),
            "voice_lock": bool(self._settings.get("voice_lock")),
            "face_unlock": bool(self._settings.get("face_unlock")),
        }
