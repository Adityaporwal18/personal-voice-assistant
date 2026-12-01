"""Intruder alert: a photo and the sound are kept when a stranger tries a command."""

import sqlite3
import time

import numpy as np
import pytest

from assistant.server.app import create_app

from .fakes import call
from .helpers import FakeLaptop, make_core
from .test_security import FakeFace, FakeVoice
from .test_server import browser, pair_phone
from .test_vision import FakeCamera, picture
from .test_voice import make_loop

SPEECH = (np.sin(np.arange(48000) / 6.0) * 0.3).astype(np.float32)      # three seconds


def wait_for_alert(core, count=1, seconds=3.0):
    deadline = time.time() + seconds
    while time.time() < deadline and len(core.intruders.recent()) < count:
        time.sleep(0.02)
    return core.intruders.recent()


def test_a_strangers_voice_at_the_laptop_keeps_a_photo_and_the_sound(data_dir):
    core, loop, events = make_loop(data_dir, heard="open chrome")
    core.security.voice = FakeVoice(score=0.08)
    core.camera = FakeCamera()
    loop._handle(SPEECH)
    alerts = wait_for_alert(core)
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["kind"] == "voice" and alert["device"] == "laptop"
    assert alert["score"] == pytest.approx(0.08) and alert["has_photo"] and alert["has_audio"]
    assert core.intruders.photo(alert["id"])[:2] == b"\xff\xd8"            # a JPEG
    assert core.intruders.sound(alert["id"])[:4] == b"RIFF"                # a WAV
    assert core.camera.shots == 1
    # The apps are told (the phones too), and it is in the action log.
    time.sleep(0.05)
    shown = next(e for e in events if e["type"] == "intruder")
    assert shown["photo"] and shown["sound"] and shown["kind"] == "voice"
    assert any(row["action"] == "intruder_alert" for row in core.log.recent())
    # Nothing was transcribed or sent to any AI.
    assert not any(e["type"] == "heard" for e in events)
    assert all(p.log == [] for p in core.router.providers.values())


def test_the_owners_voice_raises_no_alert(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, loop, events = make_loop(data_dir, heard="open chrome",
                                   decide=call("open_app", app="chrome"))
    core.security.voice = FakeVoice(score=0.9)
    core.camera = FakeCamera()
    loop._handle(SPEECH)
    time.sleep(0.2)
    assert core.intruders.recent() == [] and core.camera.shots == 0


def test_overheard_speech_raises_no_alert(data_dir):
    """Someone talking in the room while the assistant waits for a follow-up is not an intruder."""
    core, loop, _ = make_loop(data_dir, heard="open chrome")
    core.security.voice = FakeVoice(score=0.08)
    core.camera = FakeCamera()
    loop._handle(SPEECH, addressed=False)
    time.sleep(0.2)
    assert core.intruders.recent() == [] and core.camera.shots == 0


def test_photo_and_sound_are_encrypted_on_disk(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    core.camera = FakeCamera()
    loop._handle(SPEECH)
    alert = wait_for_alert(core)[0]
    files = sorted((data_dir / "intruders").iterdir())
    assert [f.suffix for f in files] == [".photo", ".sound"]
    for file in files:
        raw = file.read_bytes()
        # Encrypted text starts with "gAAAA" and is made of letters and digits only, so
        # it cannot hold a sound file or a picture as it is. (Looking for the letters
        # "RIFF" anywhere in it fails by chance now and then: they are valid letters.)
        assert raw.startswith(b"gAAAA") and b"\xff\xd8" not in raw and b"WAVEfmt" not in raw
        assert not raw.startswith(b"RIFF")
    assert core.intruders.photo(alert["id"]) == picture()[:0] or len(core.intruders.photo(alert["id"])) > 500


def test_the_face_check_keeps_the_photo_it_took(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("forget_fact", about="college"))
    core.memory.add_fact("my college is IIT Kanpur")
    face = core.security.face = FakeFace(owner=False)
    face.last_photo = picture()                       # what the camera saw during the check
    core.brain.handle("forget my college")
    reply = core.brain.handle("yes")
    assert reply.outcomes[0].status == "blocked"
    alert = wait_for_alert(core)[0]
    assert alert["kind"] == "face" and alert["has_photo"] and not alert["has_audio"]
    assert core.intruders.photo(alert["id"]) == picture()


def test_alerts_are_shown_on_the_laptop_and_on_a_paired_phone(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    core.camera = FakeCamera()
    loop._handle(SPEECH)
    alert = wait_for_alert(core)[0]
    app = create_app(core)
    for device in (browser(core, app=app), pair_phone(core, app)[0]):
        listed = device.get("/api/security/intruders").json()
        assert listed["enabled"] and listed["alerts"][0]["id"] == alert["id"]
        assert listed["alerts"][0]["from"] == "Laptop" and listed["alerts"][0]["photo"]
        photo = device.get(f"/api/security/intruders/{alert['id']}/photo")
        assert photo.headers["content-type"] == "image/jpeg" and photo.content[:2] == b"\xff\xd8"
        sound = device.get(f"/api/security/intruders/{alert['id']}/sound")
        assert sound.headers["content-type"] == "audio/wav" and sound.content[:4] == b"RIFF"
    # Nobody without a token can see them.
    stranger = browser(core, token="", app=app)
    assert stranger.get("/api/security/intruders").status_code == 401
    assert stranger.get(f"/api/security/intruders/{alert['id']}/photo").status_code == 401


def test_live_alert_reaches_a_connected_phone(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    app = create_app(core)
    phone, pairing = pair_phone(core, app)
    token = pairing["code"]
    with phone.websocket_connect("wss://192.168.1.23:8766/ws") as socket:
        socket.send_json({"token": token})
        assert socket.receive_json()["type"] == "hello"
        loop._handle(SPEECH)
        seen = []
        for _ in range(12):
            event = socket.receive_json()
            seen.append(event["type"])
            if event["type"] == "intruder":
                assert event["kind"] == "voice" and event["sound"]
                break
        assert "intruder" in seen


def test_only_the_laptop_can_delete_alerts(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    loop._handle(SPEECH)
    wait_for_alert(core)
    app = create_app(core)
    phone, _ = pair_phone(core, app)
    assert phone.delete("/api/security/intruders").status_code == 403
    assert browser(core, app=app).delete("/api/security/intruders").json() == {"ok": True}
    assert core.intruders.recent() == [] and list((data_dir / "intruders").iterdir()) == []


def test_alerts_can_be_switched_off(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.settings.set("intruder_alert", False)
    core.security.voice = FakeVoice(score=0.05)
    core.camera = FakeCamera()
    loop._handle(SPEECH)
    time.sleep(0.2)
    assert core.intruders.recent() == [] and core.camera.shots == 0


def test_alerts_are_spaced_out_and_only_the_newest_are_kept(data_dir):
    core, loop, _ = make_loop(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    loop._handle(SPEECH)
    loop._handle(SPEECH)                               # a second try two seconds later
    assert len(wait_for_alert(core)) == 1
    for _ in range(35):
        core.intruders._record("voice", "laptop", 0.1, SPEECH[:8000], None, False)
    assert len(core.intruders.recent()) == 30
    assert len(list((data_dir / "intruders").iterdir())) == 30


def test_a_rejected_voice_on_a_phone_keeps_the_sound_but_takes_no_laptop_photo(data_dir):
    from assistant.audio.io import to_wav
    from .test_stt import LocalModel, Runtime

    core, _ = make_core(data_dir)
    core.security.voice = FakeVoice(score=0.05)
    core.camera = FakeCamera()
    app = create_app(core, Runtime(core, LocalModel(core.settings)))
    phone, _ = pair_phone(core, app)
    reply = phone.post("/api/audio", content=to_wav(SPEECH, 16000)).json()
    assert reply["rejected"] is True
    alert = wait_for_alert(core)[0]
    assert alert["has_audio"] and not alert["has_photo"] and core.camera.shots == 0
