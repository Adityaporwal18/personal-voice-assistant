"""Paths and values read from the .env file.

Keys and model names live in ".env". Everything the user can change while the
app is running lives in the database (see settings.py).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# The project folder (the one that contains this package).
ROOT = Path(__file__).resolve().parent.parent

# Tests set this so they never read the real keys.
if not os.environ.get("ASSISTANT_SKIP_DOTENV"):
    load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    """Read one value from the environment (or .env)."""
    return os.environ.get(name, default).strip()


def data_dir() -> Path:
    """Folder for the database, notes, screenshots and other user data."""
    path = Path(env("ASSISTANT_DATA_DIR") or ROOT / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def models_dir() -> Path:
    """Folder for downloaded AI models (speech, voice, face)."""
    path = Path(env("ASSISTANT_MODELS_DIR") or ROOT / "models")
    path.mkdir(parents=True, exist_ok=True)
    return path


# Keep downloads from Hugging Face (speech and voice-lock models) inside the
# project's models folder instead of the home folder.
os.environ.setdefault("HF_HOME", str(Path(env("ASSISTANT_MODELS_DIR") or ROOT / "models") / "hf"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def port() -> int:
    return int(env("ASSISTANT_PORT", "8765"))


def phone_port() -> int:
    return int(env("ASSISTANT_PHONE_PORT", "8766"))
