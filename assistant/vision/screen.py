"""A picture of the laptop screen, for "what does this error say?"."""

from __future__ import annotations

import time

from ..actions import laptop
from ..config import data_dir
from . import prepare_image


def capture_screen() -> bytes:
    """Take a screenshot and return it as JPEG bytes. The temporary file is removed."""
    path = data_dir() / f".screen-{int(time.time() * 1000)}.png"
    try:
        laptop.screenshot(path)
        return prepare_image(path.read_bytes())
    finally:
        path.unlink(missing_ok=True)
