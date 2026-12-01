"""Face unlock: is the owner in front of the laptop camera?

Uses two small free models that ship with the OpenCV project: one finds the
face in a photo, the other turns it into a list of numbers (a "face print").
A few photos are saved once, encrypted, on the laptop. Before a sensitive
action, one new photo is compared with them. No photo is stored: only the
numbers are kept.
"""

from __future__ import annotations

import json

import cv2
import numpy as np

from ..audio import models

SECRET = "face_prints"
SAMPLES_NEEDED = 3
MATCH = 0.363        # the similarity OpenCV recommends for "same person"
MAX_SAMPLES = 8


class FaceLock:
    def __init__(self, db, camera):
        self._db = db
        self._camera = camera
        self._detector = None
        self._recognizer = None
        self.last_photo: bytes | None = None    # the photo of the last check, as JPEG

    def load(self) -> None:
        self._detector = cv2.FaceDetectorYN.create(
            str(models.path("face_detect")), "", (320, 320), 0.8, 0.3, 5000)
        self._recognizer = cv2.FaceRecognizerSF.create(str(models.path("face_recognise")), "")

    def _saved(self) -> list[np.ndarray]:
        stored = self._db.get_secret(SECRET)
        return [np.array(v, dtype=np.float32) for v in json.loads(stored)] if stored else []

    def enrolled(self) -> bool:
        return len(self._saved()) >= SAMPLES_NEEDED

    def embed(self, image: np.ndarray) -> np.ndarray | None:
        """Find the largest face in a photo and return its print, or None if no face."""
        if self._detector is None:
            self.load()
        height, width = image.shape[:2]
        self._detector.setInputSize((width, height))
        _count, faces = self._detector.detect(image)
        if faces is None or len(faces) == 0:
            return None
        face = max(faces, key=lambda f: f[2] * f[3])          # the closest person
        aligned = self._recognizer.alignCrop(image, face)
        vector = self._recognizer.feature(aligned).flatten().astype(np.float32)
        return vector / (np.linalg.norm(vector) + 1e-9)

    def add_sample(self, image: np.ndarray | None = None) -> int:
        """Save one more face print. Uses the laptop camera if no photo is given."""
        if image is None:
            image = self._camera.frame()
        vector = self.embed(image)
        if vector is None:
            raise ValueError("I could not see a face. Look at the camera in good light "
                             "and try again.")
        saved = (self._saved() + [vector])[-MAX_SAMPLES:]
        self._db.put_secret(SECRET, json.dumps([v.tolist() for v in saved]))
        return len(saved)

    def matches(self, image: np.ndarray) -> bool:
        """True when the face in this photo is the enrolled owner."""
        saved = self._saved()
        vector = self.embed(image)
        if vector is None or not saved:
            return False
        return max(float(np.dot(vector, s)) for s in saved) >= MATCH

    def owner_in_front(self) -> bool:
        """Take one photo with the laptop camera and check it."""
        self.last_photo = None
        try:
            frame = self._camera.frame()
            ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            self.last_photo = encoded.tobytes() if ok else None
            return self.matches(frame)
        except Exception:
            return False      # no camera, or no permission: treat as "not seen"

    def clear(self) -> None:
        self._db.delete_secret(SECRET)
