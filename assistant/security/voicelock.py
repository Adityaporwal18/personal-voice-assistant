"""Voice lock: is this the owner's voice?

A SpeechBrain speaker model turns a piece of speech into a list of numbers
(a "voice print"). The prints of the sample sentences are saved, encrypted, on
the laptop: five to begin with, and up to fifteen when more are added later
(close to the laptop, across the room, with a fan or music on). Each command
is then compared with them.

This is a filter, not a strong lock: a good recording of your voice can fool
it. That is why risky actions also ask for confirmation.
"""

from __future__ import annotations

import json
import threading

import numpy as np

from ..audio import models
from ..audio.io import SAMPLE_RATE

MODEL = "speechbrain/spkrec-ecapa-voxceleb"
SECRET = "voice_prints"          # every sample's print, so more can be added later
OLD_SECRET = "voice_print"       # version 1 kept only the average
MAX_SAMPLES = 15
FIRST_SAMPLES = 5


class VoiceLock:
    def __init__(self, db):
        self._db = db
        self._model = None
        self._prints: list[np.ndarray] | None = None
        self._lock = threading.Lock()

    def load(self) -> None:
        """Load the speaker model (downloads about 90 MB the first time)."""
        import torch
        from speechbrain.inference.speaker import EncoderClassifier

        torch.set_num_threads(2)
        self._model = EncoderClassifier.from_hparams(
            source=MODEL, savedir=str(models.voicelock_dir()), run_opts={"device": "cpu"})

    # --- the saved prints ----------------------------------------------------

    def _saved(self) -> list[np.ndarray]:
        if self._prints is None:
            stored = self._db.get_secret(SECRET) if self._db is not None else None
            if stored is not None:
                self._prints = [np.array(v, dtype=np.float32) for v in json.loads(stored)]
            else:
                old = self._db.get_secret(OLD_SECRET) if self._db is not None else None
                # A voice print from version 1: the average of five samples.
                self._prints = [np.array(json.loads(old), dtype=np.float32)] if old else []
        return self._prints

    def _save(self, prints: list[np.ndarray]) -> None:
        self._prints = prints
        self._db.put_secret(SECRET, json.dumps([p.tolist() for p in prints]))
        self._db.delete_secret(OLD_SECRET)

    def enrolled(self) -> bool:
        return self._db is not None and bool(self._saved())

    def count(self) -> int:
        """How many voice samples are saved."""
        return len(self._saved())

    def embed(self, audio: np.ndarray) -> np.ndarray:
        """Turn speech into a voice print of length 1."""
        import torch

        with self._lock:
            if self._model is None:
                self.load()
            audio = _trim_silence(audio)
            with torch.no_grad():
                vector = self._model.encode_batch(torch.from_numpy(audio).float().unsqueeze(0))
        vector = vector.squeeze().cpu().numpy().astype(np.float32)
        return vector / (np.linalg.norm(vector) + 1e-9)

    def enroll(self, clips: list[np.ndarray]) -> None:
        """Start over with these sample sentences."""
        self._save([self.embed(clip) for clip in clips][:MAX_SAMPLES])

    def add_sample(self, clip: np.ndarray) -> int:
        """Add one more sample (another distance, another noise level). Returns the count."""
        prints = list(self._saved())
        if len(prints) >= MAX_SAMPLES:
            raise ValueError(f"{MAX_SAMPLES} samples are saved already. Remove the voice print "
                             "to start over.")
        prints.append(self.embed(clip))
        self._save(prints)
        return len(prints)

    def score(self, audio: np.ndarray) -> float:
        """How close this speech is to the owner's voice: about 0 (stranger) to 1 (same).

        Two views are compared and the better one counts: the average of
        all samples, and the three samples that fit best. The second view
        is what makes extra samples useful: speech from across the room is
        close to the samples recorded across the room, even when it is far
        from the average.
        """
        prints = self._saved()
        if not prints:
            return 0.0
        vector = self.embed(audio)
        average = np.mean(prints, axis=0)
        average = average / (np.linalg.norm(average) + 1e-9)
        score = float(np.dot(vector, average))
        if len(prints) >= 3:
            closest = sorted((float(np.dot(vector, p)) for p in prints), reverse=True)[:3]
            score = max(score, sum(closest) / 3)
        return score

    def clear(self) -> None:
        self._prints = []
        self._db.delete_secret(SECRET)
        self._db.delete_secret(OLD_SECRET)


def _trim_silence(audio: np.ndarray) -> np.ndarray:
    """Cut the quiet start and end, so the print is made from speech only."""
    if len(audio) < SAMPLE_RATE // 2:
        return audio
    window = SAMPLE_RATE // 50                       # 20 ms
    usable = len(audio) // window * window
    levels = np.sqrt((audio[:usable].reshape(-1, window) ** 2).mean(axis=1))
    loud = np.nonzero(levels > max(levels.max() * 0.1, 0.005))[0]
    if len(loud) == 0:
        return audio
    start = max(0, loud[0] - 5) * window
    end = min(len(levels), loud[-1] + 6) * window
    return audio[start:end]
