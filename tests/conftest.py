"""Shared test setup.

Tests never read the real .env, never call a real AI service and never touch
the real data folder.
"""

import os

# Must be set before the "assistant" package is imported.
os.environ["ASSISTANT_SKIP_DOTENV"] = "1"
os.environ["KEY_STORE"] = "file"
for _key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY",
             "GOOGLE_API_KEY", "GROQ_API_KEY"):
    os.environ.pop(_key, None)

import pytest
from cryptography.fernet import Fernet

from assistant.crypto import Cipher
from assistant.db import Database
from assistant.settings import Settings


@pytest.fixture(autouse=True)
def no_real_screen(monkeypatch):
    """Tests never ask the real Mac which app is in front, or read the real clipboard."""
    from assistant.actions import laptop

    monkeypatch.setattr(laptop, "active_app", lambda: "")
    monkeypatch.setattr(laptop, "window_title", lambda: "")
    monkeypatch.setattr(laptop, "clipboard_text", lambda: "")
    monkeypatch.setattr(laptop, "press_save", lambda: None)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("ASSISTANT_DATA_DIR", str(folder))
    return folder


@pytest.fixture
def db(data_dir):
    database = Database(data_dir / "assistant.db", Cipher(Fernet.generate_key()))
    yield database
    database.close()


@pytest.fixture
def settings(db):
    return Settings(db)
