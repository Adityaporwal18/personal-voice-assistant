"""Vision: one photo (from the camera or the screen) plus a question goes to the AI.

The AI call for a picture has no tools. Words inside a picture (a sign, a web
page, a sticky note) can therefore never start an action.
"""

from __future__ import annotations

import cv2
import numpy as np

from .. import prompts
from ..actions.registry import ActionError
from ..providers.router import NoProviderError
from ..types import Source

# What the AI is asked for each kind of look.
MODES = {
    "describe": "Describe what you see in this picture.",
    "read": ("Read out the text in this picture. If there is a lot of text, read the main "
             "part and say that there is more."),
    "identify": "Say what the main object in this picture is, and one useful thing about it.",
    "screen": ("This is a picture of the user's laptop screen. Explain what is on it. If "
               "there is an error message, say what it means and what to do about it."),
}

MAX_SIDE = 1568      # larger pictures are shrunk; this is plenty for reading text


def prepare_image(data: bytes) -> bytes:
    """Check a picture, shrink it if needed and return it as JPEG bytes."""
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("That file is not a picture I can read.")
    return encode_jpeg(image)


def encode_jpeg(image: np.ndarray) -> bytes:
    height, width = image.shape[:2]
    scale = MAX_SIDE / max(height, width)
    if scale < 1:
        image = cv2.resize(image, (round(width * scale), round(height * scale)),
                           interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("The picture could not be prepared.")
    return encoded.tobytes()


def ask_about_image(core, jpeg: bytes, question: str, mode: str, source: Source,
                    on_text=None) -> str:
    """Send one picture and a question to the AI. Returns the spoken answer."""
    task = MODES[mode]
    if question:
        task += f"\n\nThe user asked: {question}"
    try:
        answer = core.router.describe_image(prompts.VISION_SYSTEM, task, jpeg, on_text)
    except NoProviderError as exc:
        raise ActionError("No AI service that can look at pictures is available right "
                          "now.") from exc
    return answer or "I could not make out anything in that picture."
