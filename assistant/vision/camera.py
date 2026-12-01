"""The laptop camera.

The camera is opened only for the moment a photo is taken and closed again
right after, so its light is off the rest of the time.
"""

from __future__ import annotations

import threading

import cv2
import numpy as np

from ..actions.registry import ActionError
from . import encode_jpeg

NOT_ALLOWED = ("The camera could not be used. Allow camera access for your terminal app in "
               "System Settings, Privacy and Security, Camera.")


class Camera:
    def __init__(self, index: int = 0):
        self._index = index
        self._lock = threading.Lock()

    def frame(self) -> np.ndarray:
        """Take one picture and return it as an image array."""
        with self._lock:
            capture = cv2.VideoCapture(self._index)
            try:
                if not capture.isOpened():
                    raise ActionError(NOT_ALLOWED)
                image = None
                # The first frames are dark while the camera adjusts. Skip them.
                for _ in range(10):
                    ok, candidate = capture.read()
                    if ok and candidate is not None:
                        image = candidate
            finally:
                capture.release()
        if image is None or float(image.mean()) < 2.0:
            raise ActionError(NOT_ALLOWED)
        return image

    def close(self) -> None:
        """Make sure the camera is released (waits for a photo that is being taken)."""
        if self._lock.acquire(timeout=1.0):
            self._lock.release()

    def capture(self) -> bytes:
        """Take one photo and return it as JPEG bytes."""
        return encode_jpeg(self.frame())
