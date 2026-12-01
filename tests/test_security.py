"""Voice lock, face unlock and PIN."""

import time
from pathlib import Path

import numpy as np
import pytest

from assistant.audio import models
from assistant.audio.io import resample
from assistant.security.voicelock import VoiceLock, _trim_silence
from assistant.server.app import create_app
from assistant.types import Source

from .fakes import call
from .helpers import FakeLaptop, make_core
from .test_server import browser, pair_phone

LONG = np.zeros(16000 * 3, dtype=np.float32)     # three seconds of speech
SHORT = np.zeros(8000, dtype=np.float32)         # half a second ("yes")


class FakeVoice:
    """Stands in for the speaker model. "score" is what the next check returns."""

    def __init__(self, enrolled=True, score=0.8):
        self._enrolled = enrolled
        self.next_score = score
        self.enrolled_with = None

    def enrolled(self):
        return self._enrolled

    def score(self, audio):
        return self.next_score

    def enroll(self, clips):
        self.enrolled_with = clips
        self._enrolled = True
        self.samples = len(clips)

    def count(self):
        return getattr(self, "samples", 5 if self._enrolled else 0)

    def add_sample(self, clip):
        if self.count() >= 15:
            raise ValueError("15 samples are saved already.")
        self.samples = self.count() + 1
        return self.samples

    def clear(self):
        self._enrolled = False
        self.samples = 0


class FakeFace:
    def __init__(self, enrolled=True, owner=True):
        self._enrolled = enrolled
        self.owner = owner
        self.samples = 0

    def enrolled(self):
        return self._enrolled

    def owner_in_front(self):
        return self.owner

    def add_sample(self):
        self.samples += 1
        self._enrolled = self.samples >= 3
        return self.samples

    def clear(self):
        self._enrolled, self.samples = False, 0


@pytest.fixture
def core(data_dir, monkeypatch, tmp_path):
    FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("forget_fact", about="college"))
    core.memory.add_fact("my college is IIT Kanpur")
    return core


# --- voice lock -----------------------------------------------------------------------

def test_no_voice_print_means_no_lock(core):
    assert core.security.voice_allowed(LONG, "laptop") == (True, 1.0)
    core.security.voice = FakeVoice(enrolled=False)
    assert core.security.voice_allowed(LONG, "laptop")[0] is True


def test_owner_passes_and_stranger_is_rejected(core):
    core.security.voice = FakeVoice(score=0.72)
    assert core.security.voice_allowed(LONG, "laptop") == (True, 0.72)
    core.security.voice.next_score = 0.12
    allowed, score = core.security.voice_allowed(LONG, "laptop")
    assert allowed is False and score == 0.12


def test_voice_lock_can_be_switched_off(core):
    core.security.voice = FakeVoice(score=0.05)
    core.settings.set("voice_lock", False)
    assert core.security.voice_allowed(LONG, "laptop")[0] is True


def test_pin_lets_you_in_when_the_voice_is_not_recognised(core):
    core.security.voice = FakeVoice(score=0.05)          # a cold, or a noisy room
    core.security.set_pin("4821")
    assert core.security.voice_allowed(LONG, "laptop")[0] is False
    assert core.security.try_pin("4821", "laptop")[0] is True
    assert core.security.voice_allowed(LONG, "laptop")[0] is True
    assert core.security.voice_allowed(LONG, "phone1")[0] is False    # other devices stay locked


def test_a_short_yes_only_counts_right_after_a_verified_command(core):
    voice = core.security.voice = FakeVoice(score=0.1)
    # "Yes" from nowhere, in a voice that does not match: rejected.
    assert core.security.voice_allowed(SHORT, "laptop")[0] is False
    voice.next_score = 0.8
    assert core.security.voice_allowed(LONG, "laptop")[0] is True     # the owner's command
    voice.next_score = 0.1                                            # short clips score low
    assert core.security.voice_allowed(SHORT, "laptop")[0] is True    # the owner's "yes"
    assert core.security.voice_allowed(LONG, "laptop")[0] is False    # a stranger's command
    core.security._voice_ok_at["laptop"] = time.time() - 120
    assert core.security.voice_allowed(SHORT, "laptop")[0] is False   # too long ago


def test_silence_is_trimmed_before_the_voice_print():
    speech = (np.sin(np.arange(16000) / 6) * 0.4).astype(np.float32)
    padded = np.concatenate([np.zeros(16000, np.float32), speech, np.zeros(24000, np.float32)])
    trimmed = _trim_silence(padded)
    assert 16000 <= len(trimmed) < 16000 + 8000


# --- face and PIN before sensitive actions --------------------------------------------------

def test_sensitive_action_runs_when_the_owner_is_seen(core):
    core.security.face = FakeFace(owner=True)
    core.brain.handle("forget my college")
    reply = core.brain.handle("yes")
    assert reply.outcomes[0].status == "done" and core.memory.facts() == []


def test_sensitive_action_is_blocked_when_the_face_does_not_match(core):
    core.security.face = FakeFace(owner=False)
    core.brain.handle("forget my college")
    reply = core.brain.handle("yes")
    assert reply.outcomes[0].status == "blocked" and len(core.memory.facts()) == 1
    assert reply.ui == {"need_pin": True}
    tried = next(row for row in core.log.recent() if row["action"] == "forget_fact")
    assert tried["status"] == "blocked"

    # The PIN is the way in when the face is not recognised.
    core.security.set_pin("4821")
    core.security.try_pin("4821", "laptop")
    core.brain.handle("forget my college")
    assert core.brain.handle("yes").outcomes[0].status == "done"


def test_face_unlock_can_be_switched_off(core):
    core.security.face = FakeFace(owner=False)
    core.settings.set("face_unlock", False)
    core.brain.handle("forget my college")
    assert core.brain.handle("yes").outcomes[0].status == "done"


def test_normal_actions_do_not_need_the_face(data_dir, monkeypatch, tmp_path):
    laptop = FakeLaptop(monkeypatch, tmp_path)
    core, _ = make_core(data_dir, decide=call("open_app", app="chrome"))
    core.security.face = FakeFace(owner=False)
    core.brain.handle("open chrome")
    assert len(laptop.did("open_app")) == 1


def test_identity_rules(core):
    security = core.security
    laptop, phone = Source(device="laptop", local=True), Source(device="p1", local=False)
    assert security.identity_problem(laptop) is None          # nothing enrolled yet
    assert security.identity_problem(phone) is None
    security.set_pin("4821")
    assert "PIN" in security.identity_problem(phone)          # a phone needs the PIN
    security.try_pin("4821", "p1")
    assert security.identity_problem(phone) is None
    security.lock("p1")
    assert security.identity_problem(phone) is not None


# --- enrolment from the Security screen ---------------------------------------------------------

def test_voice_enrolment_takes_five_samples(core, monkeypatch):
    from assistant.audio import io

    loud = (np.sin(np.arange(64000) / 6) * 0.3).astype(np.float32)
    monkeypatch.setattr(io, "record_clip", lambda seconds: loud)
    voice = core.security.voice = FakeVoice(enrolled=False)
    client = browser(core)
    assert client.post("/api/security/voice/finish").status_code == 400     # too early
    for expected in range(1, 6):
        assert client.post("/api/security/voice/sample").json()["count"] == expected
    result = client.post("/api/security/voice/finish").json()
    assert result["voice_enrolled"] is True and len(voice.enrolled_with) == 5
    assert client.delete("/api/security/voice").json()["voice_enrolled"] is False


def test_a_silent_voice_sample_is_refused(core, monkeypatch):
    from assistant.audio import io

    monkeypatch.setattr(io, "record_clip", lambda seconds: np.zeros(64000, np.float32))
    core.security.voice = FakeVoice(enrolled=False)
    reply = browser(core).post("/api/security/voice/sample")
    assert reply.status_code == 400 and "could not hear" in reply.json()["detail"]


def test_face_enrolment_takes_three_photos(core):
    core.security.face = FakeFace(enrolled=False)
    client = browser(core)
    counts = [client.post("/api/security/face/sample").json() for _ in range(3)]
    assert [c["count"] for c in counts] == [1, 2, 3]
    assert counts[-1]["face_enrolled"] is True
    assert client.delete("/api/security/face").json()["face_enrolled"] is False


def test_enrolment_is_not_possible_from_a_phone(core):
    from assistant.server.app import create_app

    core.security.voice, core.security.face = FakeVoice(False), FakeFace(False)
    phone, _ = pair_phone(core, create_app(core))
    assert phone.post("/api/security/voice/sample").status_code == 403
    assert phone.post("/api/security/face/sample").status_code == 403


# --- the real models (only when downloaded) ------------------------------------------------------

@pytest.mark.slow
@pytest.mark.skipif(not (models.status()["Voice lock"] and models.status()["Voice (Kokoro)"]),
                    reason="voice lock or voice model is not downloaded")
def test_real_voice_lock_tells_two_voices_apart(db, settings):
    from assistant.audio.tts import Speaker

    speaker = Speaker(settings)
    speaker.load()

    def say(text, voice):
        settings.set("voice_en", voice)
        samples, rate = speaker.synth(text)
        return resample(samples, rate)

    lock = VoiceLock(db)
    lock.enroll([say(text, "af_heart") for text in (
        "Hey Assistant, what is the weather today?", "Open Chrome and play my favourite song.",
        "Set a reminder for six in the evening.", "Please tell me the latest news headlines.",
        "Find my resume and open the documents folder.")])
    assert lock.enrolled()

    threshold = settings.get("voice_threshold")
    command = "Turn the volume down to thirty percent."
    assert lock.score(say(command, "af_heart")) > threshold          # the owner
    assert lock.score(say(command, "am_michael")) < threshold        # a friend
    assert lock.score(say(command, "bm_george")) < threshold

    # More samples can be added later, and the owner still passes.
    assert lock.count() == 5
    assert lock.add_sample(say("Remind me to drink water in ten minutes.", "af_heart")) == 6
    assert lock.score(say(command, "af_heart")) > threshold
    assert lock.score(say(command, "am_michael")) < threshold
    lock.clear()
    assert not lock.enrolled() and lock.count() == 0


FACES = Path(__file__).resolve().parent.parent / ".cache" / "faces"


@pytest.mark.slow
@pytest.mark.skipif(not (models.status()["Face unlock"] and (FACES / "lena.jpg").exists()),
                    reason="face models or sample photos are not downloaded")
def test_real_face_unlock_tells_two_people_apart(db):
    import cv2

    from assistant.security.facelock import FaceLock

    first, second = cv2.imread(str(FACES / "lena.jpg")), cv2.imread(str(FACES / "messi5.jpg"))

    def vary(image, bright, angle):
        height, width = image.shape[:2]
        turn = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
        turned = cv2.warpAffine(image, turn, (width, height), borderMode=cv2.BORDER_REFLECT)
        return cv2.convertScaleAbs(turned, alpha=1.0, beta=bright)

    lock = FaceLock(db, camera=None)
    for bright, angle in ((0, 0), (25, 4), (-20, -5)):
        lock.add_sample(vary(first, bright, angle))
    assert lock.enrolled()
    assert lock.matches(vary(first, 10, 7)) is True                 # the owner, a new photo
    assert lock.matches(second) is False                             # someone else
    assert lock.matches(np.full((480, 640, 3), 120, np.uint8)) is False   # nobody there
    with pytest.raises(ValueError):
        lock.add_sample(np.full((480, 640, 3), 120, np.uint8))


# --- voice lock accuracy: more samples, the score, and the PIN fallback ----------------------

def unit(*values):
    vector = np.array(values, dtype=np.float32)
    return vector / np.linalg.norm(vector)


class LockWithPrints(VoiceLock):
    """A VoiceLock whose "speaker model" reads the voice print straight from the clip."""

    def embed(self, audio):
        return unit(*audio[:3])


def clip(*values):
    return np.array(values, dtype=np.float32)


def test_more_voice_samples_can_be_added_up_to_fifteen(db):
    lock = LockWithPrints(db)
    lock.enroll([clip(1, 0.1 * n, 0) for n in range(5)])
    assert lock.enrolled() and lock.count() == 5
    for expected in range(6, 16):
        assert lock.add_sample(clip(1, 0, 0.1 * expected)) == expected
    with pytest.raises(ValueError):
        lock.add_sample(clip(1, 0, 0))
    # They are kept after a restart, and the store is encrypted.
    assert LockWithPrints(db).count() == 15
    raw = db.query("SELECT value FROM secrets WHERE key = 'voice_prints'")[0]["value"]
    assert "0.1" not in raw and "[" not in raw


def test_samples_from_another_place_help_that_place(db):
    """Speech from across the room is far from the average, but close to the samples
    that were recorded across the room."""
    lock = LockWithPrints(db)
    near = [clip(1, 0.02 * n, 0) for n in range(5)]
    lock.enroll(near)
    across_the_room = clip(0.55, 0.83, 0.05)
    before = lock.score(across_the_room)
    for n in range(3):
        lock.add_sample(clip(0.55, 0.83, 0.02 * n))
    after = lock.score(across_the_room)
    assert before < 0.65 < 0.95 < after
    stranger = clip(0, 0.1, 1)
    assert lock.score(stranger) < 0.2                      # more samples did not let a stranger in
    assert lock.score(clip(1, 0.03, 0)) > 0.95             # and speech at the laptop still passes


def test_a_voice_print_from_version_1_still_works(db):
    import json

    db.put_secret("voice_print", json.dumps(unit(1, 0, 0).tolist()))     # the old single average
    lock = LockWithPrints(db)
    assert lock.enrolled() and lock.count() == 1
    assert lock.score(clip(1, 0.05, 0)) > 0.9
    assert lock.add_sample(clip(1, 0.1, 0)) == 2
    assert db.get_secret("voice_print") is None and LockWithPrints(db).count() == 2


def test_three_failed_voice_checks_fall_back_to_the_pin(core):
    security = core.security
    security.voice = FakeVoice(score=0.1)
    security.set_pin("4821")
    for expected in (1, 2):
        assert security.voice_allowed(LONG, "laptop")[0] is False
        assert security.voice_fails("laptop") == expected and not security.pin_needed("laptop")
    assert security.voice_allowed(LONG, "laptop")[0] is False
    assert security.pin_needed("laptop")
    # From now on even the owner's voice is refused: only the PIN helps.
    security.voice.next_score = 0.9
    assert security.voice_allowed(LONG, "laptop")[0] is False
    assert security.status("laptop")["pin_needed"] is True
    assert security.voice_allowed(LONG, "phone1")[0] is True          # other devices are not affected
    assert security.try_pin("4821", "laptop")[0] is True
    assert not security.pin_needed("laptop") and security.voice_fails("laptop") == 0
    security.lock("laptop")                                           # the 10 minutes are over
    assert security.voice_allowed(LONG, "laptop")[0] is True          # the voice works again


def test_a_passed_check_starts_the_count_again(core):
    security = core.security
    voice = security.voice = FakeVoice(score=0.1)
    security.set_pin("4821")
    security.voice_allowed(LONG, "laptop")
    security.voice_allowed(LONG, "laptop")
    voice.next_score = 0.8
    assert security.voice_allowed(LONG, "laptop")[0] is True and security.voice_fails("laptop") == 0
    voice.next_score = 0.1
    security.voice_allowed(LONG, "laptop")
    assert not security.pin_needed("laptop")                          # 2 + 1 with a pass between


def test_without_a_pin_there_is_no_lock_out(core):
    security = core.security
    security.voice = FakeVoice(score=0.1)
    for _ in range(5):
        security.voice_allowed(LONG, "laptop")
    assert not security.pin_needed("laptop")                          # there would be no way back in
    security.voice.next_score = 0.9
    assert security.voice_allowed(LONG, "laptop")[0] is True


def test_overheard_speech_does_not_count_towards_the_three(core):
    security = core.security
    security.voice = FakeVoice(score=0.1)
    security.set_pin("4821")
    for _ in range(6):
        assert security.voice_allowed(LONG, "laptop", count=False)[0] is False
    assert security.voice_fails("laptop") == 0 and not security.pin_needed("laptop")


def test_the_loop_says_when_the_pin_is_needed(data_dir):
    from .test_voice import make_loop

    core, loop, events = make_loop(data_dir, heard="open chrome")
    core.security.voice = FakeVoice(score=0.1)
    core.security.set_pin("4821")
    for _ in range(3):
        loop._handle(LONG)
    assert loop.speaker.said[0].startswith("I did not recognise your voice")
    assert loop.speaker.said[2].startswith("Three voice checks in a row failed")
    rejected = [e for e in events if e["type"] == "rejected"]
    assert [e["pin_needed"] for e in rejected] == [False, False, True]
    assert core.log.recent()[0]["detail"] == "three failed voice checks: PIN needed"
    assert not any(e["type"] == "heard" for e in events)             # nothing was transcribed


def test_the_score_is_shown_and_the_threshold_can_be_changed(core, monkeypatch):
    from assistant.audio import io

    loud = (np.sin(np.arange(64000) / 6) * 0.3).astype(np.float32)
    monkeypatch.setattr(io, "record_clip", lambda seconds: loud)
    voice = core.security.voice = FakeVoice(score=0.41)
    client = browser(core)
    core.security.voice_allowed(LONG, "laptop")
    security = client.get("/api/state").json()["security"]
    assert security["voice_last"]["score"] == 0.41 and security["voice_last"]["allowed"] is True
    assert security["voice_threshold"] == 0.35 and security["voice_samples"] == 5
    assert security["voice_samples_max"] == 15 and security["voice_fails"] == 0

    assert client.put("/api/settings", json={"voice_threshold": 0.5}).status_code == 200
    test = client.post("/api/security/voice/test").json()
    assert test == {"score": 0.41, "threshold": 0.5, "passed": False}
    assert core.security.voice_fails("laptop") == 0                   # a test is not counted
    assert client.put("/api/settings", json={"voice_threshold": 0.99}).status_code == 400


def test_adding_a_voice_sample_from_the_security_screen(core, monkeypatch):
    from assistant.audio import io

    loud = (np.sin(np.arange(64000) / 6) * 0.3).astype(np.float32)
    monkeypatch.setattr(io, "record_clip", lambda seconds: loud)
    core.security.voice = FakeVoice(enrolled=False)
    client = browser(core)
    assert client.post("/api/security/voice/add").status_code == 409  # the first five come first
    core.security.voice = FakeVoice()
    reply = client.post("/api/security/voice/add").json()
    assert reply["count"] == 6 and reply["voice_samples"] == 6
    core.security.voice.samples = 15
    assert client.post("/api/security/voice/add").status_code == 400
    phone, _ = pair_phone(core)
    assert phone.post("/api/security/voice/add").status_code == 403
    assert phone.post("/api/security/voice/test").status_code == 403


def test_voice_samples_come_through_the_loops_microphone(core):
    """Samples are recorded on the same cleaned path as real commands."""
    from assistant.audio.respond import Responder

    loud = (np.sin(np.arange(64000) / 6) * 0.3).astype(np.float32)

    class Loop:
        captured = []
        def capture(self, seconds, timeout=8.0):
            self.captured.append(seconds)
            return loud

    class Runtime:
        loop = Loop()
        wake = transcriber = frontend = None
        def __init__(self): self.responder = Responder(core, None)
        def status(self): return {"loading": False}
        def laptop_play(self): return None

    core.security.voice = FakeVoice()
    client = browser(core, app=create_app(core, Runtime()))
    assert client.post("/api/security/voice/add").json()["count"] == 6
    assert client.post("/api/security/voice/test").json()["score"] == 0.8
    assert Runtime.loop.captured == [4.0, 3.0]
