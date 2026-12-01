"""Voice lock, face unlock and PIN."""

import time
from pathlib import Path

import numpy as np
import pytest

from assistant.audio import models
from assistant.audio.io import resample
from assistant.security.voicelock import VoiceLock, _trim_silence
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

    def clear(self):
        self._enrolled = False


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
    assert core.log.recent()[0]["status"] == "blocked"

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
    lock.clear()
    assert not lock.enrolled()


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
