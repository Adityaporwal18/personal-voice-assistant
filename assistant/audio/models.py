"""Where the AI model files live, and how they are downloaded.

All models are free and run on the laptop. They are saved in the "models"
folder inside the project.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import httpx

from ..config import models_dir

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
OPENCV_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"
SILERO = "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/"

# name: (path inside the models folder, download address)
FILES = {
    # The voice model comes in two forms. The compact one (92 MB) is used: on
    # this project's M1 it makes a sentence in half the time (0.3 s against
    # 0.6 s), and speech to text understood both equally well. The full one
    # (325 MB) is used when KOKORO_MODEL=full is set in .env.
    "kokoro_model": ("kokoro/kokoro-v1.0.int8.onnx", KOKORO + "kokoro-v1.0.int8.onnx"),
    "kokoro_model_full": ("kokoro/kokoro-v1.0.onnx", KOKORO + "kokoro-v1.0.onnx"),
    "kokoro_voices": ("kokoro/voices-v1.0.bin", KOKORO + "voices-v1.0.bin"),
    # Tells speech from other sound (2 MB).
    "silero_vad": ("silero/silero_vad.onnx", SILERO + "silero_vad.onnx"),
    "face_detect": ("face/face_detection_yunet_2023mar.onnx",
                    OPENCV_ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx"),
    "face_recognise": ("face/face_recognition_sface_2021dec.onnx",
                       OPENCV_ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx"),
}

VOSK_NAME = "vosk-model-small-en-us-0.15"
VOSK_URL = f"https://alphacephei.com/vosk/models/{VOSK_NAME}.zip"


def path(name: str) -> Path:
    return models_dir() / FILES[name][0]


def kokoro_model() -> Path:
    """The voice model file to use (see FILES above)."""
    from ..config import env

    compact, full = path("kokoro_model"), path("kokoro_model_full")
    if env("KOKORO_MODEL").lower() == "full" and full.exists():
        return full
    return compact if compact.exists() or not full.exists() else full


def vosk_dir() -> Path:
    return models_dir() / "vosk" / VOSK_NAME


def whisper_dir() -> Path:
    return models_dir() / "whisper"


def hinglish_dir() -> Path:
    """A converted Hinglish speech model, if the user made one (see scripts/)."""
    return models_dir() / "whisper-hinglish"


def voicelock_dir() -> Path:
    return models_dir() / "voicelock"


def download(url: str, target: Path, on_progress=None) -> None:
    """Download one file. A ".part" file is used so a broken download is not kept."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    with httpx.stream("GET", url, follow_redirects=True,
                      timeout=httpx.Timeout(60.0, connect=15.0)) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        done = 0
        with open(part, "wb") as handle:
            for chunk in response.iter_bytes(1 << 20):
                handle.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    part.replace(target)


def ensure(name: str, on_progress=None) -> Path:
    target = path(name)
    if not target.exists():
        download(FILES[name][1], target, on_progress)
    return target


def ensure_vosk(on_progress=None) -> Path:
    folder = vosk_dir()
    if not folder.exists():
        archive = folder.parent / f"{VOSK_NAME}.zip"
        download(VOSK_URL, archive, on_progress)
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(folder.parent)
        archive.unlink()
    return folder


def whisper_ready() -> bool:
    return any(whisper_dir().rglob("model.bin")) if whisper_dir().exists() else False


def status() -> dict[str, bool]:
    """Which models are on disk."""
    return {
        "Speech (Whisper)": whisper_ready() or hinglish_dir().exists(),
        "Voice (Kokoro)": kokoro_model().exists() and path("kokoro_voices").exists(),
        "Wake phrase (Vosk)": vosk_dir().exists(),
        "Voice detector (Silero)": path("silero_vad").exists(),
        "Face unlock": path("face_detect").exists() and path("face_recognise").exists(),
        "Voice lock": any(voicelock_dir().rglob("*.ckpt")) if voicelock_dir().exists() else False,
    }
