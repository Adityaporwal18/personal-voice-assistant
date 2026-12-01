"""Voice lock: is this the owner's voice?

A SpeechBrain speaker model turns a piece of speech into a list of numbers
(a "voice print"). During enrolment the prints of five sample sentences are
averaged and saved, encrypted, on the laptop. Each command is then compared
with that saved print.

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
SECRET = "voice_print"


class VoiceLock:
    def __init__(self, db):
        self._db = db
        self._model = None
        self._print: np.ndarray | None = None
        self._lock = threading.Lock()

    def load(self) -> None:
        """Load the speaker model (downloads about 90 MB the first time)."""
        import torch
        from speechbrain.inference.speaker import EncoderClassifier

        torch.set_num_threads(2)
        self._model = EncoderClassifier.from_hparams(
            source=MODEL, savedir=str(models.voicelock_dir()), run_opts={"device": "cpu"})

    def enrolled(self) -> bool:
        return self._db is not None and self._db.get_secret(SECRET) is not None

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
        """Save the average voice print of the sample sentences."""
        mean = np.mean([self.embed(clip) for clip in clips], axis=0)
        mean = mean / (np.linalg.norm(mean) + 1e-9)
        self._print = mean
        self._db.put_secret(SECRET, json.dumps(mean.tolist()))

    def score(self, audio: np.ndarray) -> float:
        """How close this speech is to the saved print: about 0 (stranger) to 1 (same)."""
        if self._print is None:
            stored = self._db.get_secret(SECRET)
            if stored is None:
                return 0.0
            self._print = np.array(json.loads(stored), dtype=np.float32)
        return float(np.dot(self.embed(audio), self._print))

    def clear(self) -> None:
        self._print = None
        self._db.delete_secret(SECRET)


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
