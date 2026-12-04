"""Settings the user can change while the app is running.

They are stored in the database. Every setting has a default and a simple
check, so a wrong value from the app or the AI is refused.
"""

from __future__ import annotations

import json
import re

from .db import Database

DEFAULTS: dict[str, object] = {
    # The name the assistant answers to. The wake phrase is "hey <name>".
    "assistant_name": "Assistant",
    # Language of speech: auto, en (English) or hi (Hindi and Hinglish).
    "language": "auto",
    # Kokoro voices: one English and one Hindi.
    "voice_en": "af_heart",
    "voice_hi": "hf_alpha",
    "voice_speed": 1.0,
    # Which AI services may be used: auto, paid, free or offline.
    "ai_mode": "auto",
    # Private mode forces offline AI until it is switched off.
    "private_mode": False,
    # Wake phrase listening on the laptop.
    "wake_enabled": True,
    "wake_sensitivity": 0.5,
    # How the name sounds, written in common English words (only needed for a
    # name the wake model does not know).
    "wake_sounds_like": "",
    # The score at which the wake listener is sure. "Train my wake word" sets it.
    "wake_threshold": 0.8,
    # Silent mode: replies are shown as text and not spoken.
    "silent_mode": False,
    # Stop talking at once when the user starts to speak.
    "barge_in": True,
    # Short sounds on the laptop. The wake sound says "I am listening". The
    # idle sound said "I stopped listening, nobody spoke"; it is off unless
    # the user wants it, because a sound out of nowhere is confusing.
    "sound_wake": True,
    "sound_idle": False,
    # Cleaning of the microphone sound (see audio/frontend.py).
    "echo_cancellation": True,
    # Waiting times of the microphone, in seconds.
    "listen_start_s": 8.0,     # after the wake phrase, wait this long for the first word
    "end_silence_s": 1.5,      # a pause this long ends the command
    "followup_s": 6.0,         # after a reply, keep listening this long (0 = off)
    # Voice lock and face unlock (they only work after enrolment).
    "voice_lock": True,
    "voice_threshold": 0.35,
    "face_unlock": True,
    # Speech model size. Empty means "pick by hardware".
    "stt_model": "",
    # Default city for the weather.
    "home_city": "",
    # Words the speech model should expect: names, apps, places.
    "extra_words": "",
    # People you talk about (names), also for speech to text and name repair.
    "contacts": "",
    # Send speech to Groq's hosted Whisper when online (more accurate). Off:
    # speech to text always runs on the laptop.
    "cloud_stt": True,
    # Cleaning of the microphone sound.
    "noise_suppression": True,
    "auto_gain": True,
    # Language of camera and screen answers: auto follows the last command.
    "camera_language": "auto",
    # Look of the app (the study): a light or a dark room, less movement, and
    # the app's own soft sounds (wake, done, error).
    "light_theme": False,
    "reduce_motion": False,
    "ui_sounds": True,
    # The time of day in the room: auto follows the laptop's clock, or one
    # of morning, day, sunset and night to keep it there.
    "scene_time": "auto",
    # The person at the desk: outfit, colours, hair, face shape and extras.
    "char_outfit": "sweater",
    "char_outfit_colour": "#F4A259",
    "char_skin": "#C68642",
    "char_hair": "short",
    "char_hair_colour": "#1B1B1B",
    "char_face": "round",
    "char_glasses": False,
    "char_beard": False,
    "char_cap": False,
    # Let phones on the same Wi-Fi or Tailscale connect.
    "phone_access": True,
    # How many past exchanges the brain sees.
    "memory_turns": 6,
    # The microphone is switched off (by the hotkey, or the badge in the app).
    "mic_muted": False,
    # A system-wide hotkey, Control+Option+M, that mutes and unmutes the microphone.
    "mute_hotkey": True,
    # Keep a photo and the sound when a stranger's voice or face tries a command.
    "intruder_alert": True,
    # Tell the AI which app is in front, so "close this" and "save this" work.
    "share_active_app": True,
    # Speed: start speech to text and the AI while the user pauses, before it
    # is certain that the command is finished. The work is thrown away if the
    # user goes on talking.
    "think_ahead": True,
    # Show the words on the Home screen while the user is still speaking.
    "live_transcript": True,
    # Strict tool calls at the AI service: "retry" (only when a call had to be
    # asked for again; fast) or "always" (about one second slower with Claude).
    "strict_tools": "retry",
    # Names of actions the user switched off.
    "disabled_actions": [],
}

CHOICES: dict[str, set] = {
    "language": {"auto", "en", "hi"},
    "camera_language": {"auto", "en", "hi"},
    "strict_tools": {"retry", "always"},
    "ai_mode": {"auto", "paid", "free", "offline"},
    "voice_en": {"af_heart", "af_bella", "af_nicole", "am_michael", "am_fenrir", "bf_emma", "bm_george"},
    "voice_hi": {"hf_alpha", "hf_beta", "hm_omega", "hm_psi"},
    "scene_time": {"auto", "morning", "day", "sunset", "night"},
    "char_outfit": {"sweater", "tshirt", "shirt", "hoodie"},
    "char_hair": {"short", "long", "bun", "curly", "none"},
    "char_hair_colour": {"#1B1B1B", "#4A2F1B", "#8A3B1E", "#C9A45C", "#9AA3AF"},
    "char_face": {"round", "oval", "square"},
}

# Settings that hold a colour, written like #F4A259.
COLOURS = {"char_outfit_colour", "char_skin", "char_hair_colour"}
COLOUR_PATTERN = re.compile(r"^#[0-9A-F]{6}$")
# The settings that make up the look of the person, in the order the page uses.
CHARACTER = ("outfit", "outfit_colour", "skin", "hair", "hair_colour", "face",
             "glasses", "beard", "cap")

RANGES: dict[str, tuple[float, float]] = {
    "voice_speed": (0.6, 1.5),
    "wake_sensitivity": (0.0, 1.0),
    "wake_threshold": (0.3, 0.95),
    "listen_start_s": (3.0, 15.0),
    "end_silence_s": (0.6, 3.0),
    "followup_s": (0.0, 15.0),
    "voice_threshold": (0.05, 0.9),
    "memory_turns": (0, 20),
}

# Settings that hold a list of words may be longer than the others.
LONG_TEXT = {"extra_words": 600, "contacts": 600}

NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z ]{1,23}$")
SOUNDS_PATTERN = re.compile(r"^[A-Za-z][A-Za-z ]{0,39}$")


class SettingsError(ValueError):
    """Raised when a setting name or value is not allowed."""


class Settings:
    def __init__(self, db: Database):
        self._db = db
        self._cache: dict[str, object] = {}
        for row in db.query("SELECT key, value FROM settings"):
            if row["key"] in DEFAULTS:
                self._cache[row["key"]] = json.loads(row["value"])

    def get(self, key: str):
        if key not in DEFAULTS:
            raise SettingsError(f"Unknown setting: {key}")
        return self._cache.get(key, DEFAULTS[key])

    def all(self) -> dict[str, object]:
        return {key: self.get(key) for key in DEFAULTS}

    def set(self, key: str, value) -> None:
        value = self.check(key, value)
        self._cache[key] = value
        self._db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    def check(self, key: str, value):
        """Return the cleaned value, or raise SettingsError if it is not allowed."""
        if key not in DEFAULTS:
            raise SettingsError(f"Unknown setting: {key}")
        default = DEFAULTS[key]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise SettingsError(f"{key} must be true or false")
        elif isinstance(default, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise SettingsError(f"{key} must be a number")
            low, high = RANGES.get(key, (float("-inf"), float("inf")))
            if not low <= value <= high:
                raise SettingsError(f"{key} must be between {low} and {high}")
            value = int(value) if isinstance(default, int) else float(value)
        elif isinstance(default, list):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise SettingsError(f"{key} must be a list of names")
        else:
            if not isinstance(value, str) or len(value) > LONG_TEXT.get(key, 200):
                raise SettingsError(f"{key} must be short text")
            value = value.strip()
        if key in COLOURS:
            value = value.upper()
            if not COLOUR_PATTERN.match(value):
                raise SettingsError(f"{key} must be a colour like #F4A259")
        if key in CHOICES and value not in CHOICES[key]:
            raise SettingsError(f"{key} must be one of: {', '.join(sorted(CHOICES[key]))}")
        if key == "assistant_name" and not NAME_PATTERN.match(value):
            raise SettingsError("The name must be 2 to 24 letters (spaces allowed)")
        if key == "wake_sounds_like" and value and not SOUNDS_PATTERN.match(value):
            raise SettingsError("Use plain English words only, for example: saw tea")
        return value

    def look(self) -> dict[str, object]:
        """How the room is shown: light or dark, moving or still, sounds, and the time of day."""
        return {"light": bool(self.get("light_theme")), "calm": bool(self.get("reduce_motion")),
                "sounds": bool(self.get("ui_sounds")), "scene_time": str(self.get("scene_time"))}

    def character(self) -> dict[str, object]:
        """The look of the person at the desk, as the page draws it."""
        return {part: self.get(f"char_{part}") for part in CHARACTER}

    # Handy shortcuts used in several places.
    @property
    def name(self) -> str:
        return str(self.get("assistant_name"))

    @property
    def wake_phrase(self) -> str:
        return f"hey {self.name.lower()}"

    @property
    def effective_mode(self) -> str:
        """Private mode wins over the chosen AI mode."""
        return "offline" if self.get("private_mode") else str(self.get("ai_mode"))
