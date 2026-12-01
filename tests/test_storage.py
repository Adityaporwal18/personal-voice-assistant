"""Settings, encryption, database and hardware detection."""

import sqlite3

import pytest

from assistant import crypto, hardware
from assistant.settings import DEFAULTS, Settings, SettingsError


def test_defaults_and_roundtrip(db):
    settings = Settings(db)
    assert settings.get("assistant_name") == "Assistant"
    assert settings.wake_phrase == "hey assistant"
    settings.set("assistant_name", "Orion")
    settings.set("ai_mode", "free")
    # A new Settings object reads the saved values back.
    again = Settings(db)
    assert again.name == "Orion"
    assert again.wake_phrase == "hey orion"
    assert again.get("ai_mode") == "free"
    assert set(again.all()) == set(DEFAULTS)


@pytest.mark.parametrize("key, value", [
    ("ai_mode", "expensive"),         # not one of the four modes
    ("assistant_name", "x"),          # too short
    ("assistant_name", "rm -rf /"),   # not letters
    ("voice_speed", 9),               # out of range
    ("private_mode", "yes"),          # must be true/false
    ("no_such_setting", 1),
])
def test_bad_values_are_refused(settings, key, value):
    with pytest.raises(SettingsError):
        settings.set(key, value)


def test_private_mode_forces_offline(settings):
    settings.set("ai_mode", "auto")
    assert settings.effective_mode == "auto"
    settings.set("private_mode", True)
    assert settings.effective_mode == "offline"


def test_private_text_is_encrypted_on_disk(db, data_dir):
    db.put_secret("voice_print", "my secret voice numbers")
    assert db.get_secret("voice_print") == "my secret voice numbers"
    raw = sqlite3.connect(data_dir / "assistant.db").execute(
        "SELECT value FROM secrets").fetchone()[0]
    assert "secret voice" not in raw


def test_storage_key_file_is_reused(data_dir):
    first = crypto.load_storage_key(data_dir)
    second = crypto.load_storage_key(data_dir)
    assert first == second
    assert (data_dir / "storage.key").exists()


def test_pin_hash():
    stored = crypto.hash_pin("4821")
    assert "4821" not in stored
    assert crypto.verify_pin("4821", stored)
    assert not crypto.verify_pin("0000", stored)
    assert not crypto.verify_pin("4821", "garbage")


def test_hardware_detect_and_recommend():
    hw = hardware.detect()
    assert hw.os in {"macOS", "Windows", "Linux"}
    assert hw.ram_gb > 0 and hw.cores >= 1

    small = hardware.recommend(hardware.Hardware("macOS", "26", "M1", 8, 8.0, "", False))
    assert small["stt_model"] == "small" and small["hinglish_model"] == ""
    assert small["stt_device"] == "cpu"
    large = hardware.recommend(hardware.Hardware("Linux", "6", "x", 8, 32.0, "RTX", True))
    assert large["stt_model"] == "medium" and large["stt_device"] == "cuda"
    mac = hardware.recommend(hardware.Hardware(
        "macOS", "26", "Apple M1", 8, 8.0, "Apple Silicon GPU (Metal)", False))
    assert mac["stt_model"] == "small" and mac["stt_device"] == "mps"
