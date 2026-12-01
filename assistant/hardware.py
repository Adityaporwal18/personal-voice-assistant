"""Detect the laptop hardware and pick model sizes that fit it.

Rule from the plan: with 8 GB RAM and no GPU, use the small Whisper model.
With 16 GB RAM or a GPU, the larger Hinglish model can be used.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass

import psutil


@dataclass
class Hardware:
    os: str            # "macOS", "Windows" or "Linux"
    os_version: str
    cpu: str
    cores: int
    ram_gb: float
    gpu: str           # name of the GPU, or "" if none was found
    cuda: bool         # True when an NVIDIA GPU can run the speech model

    def as_dict(self) -> dict:
        return asdict(self)


def _run(argv: list[str]) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def detect() -> Hardware:
    system = platform.system()
    os_name = {"Darwin": "macOS", "Windows": "Windows"}.get(system, "Linux")
    version = platform.mac_ver()[0] if system == "Darwin" else platform.release()

    cpu = platform.processor() or platform.machine()
    if system == "Darwin":
        cpu = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or cpu

    gpu, cuda = "", False
    if shutil.which("nvidia-smi"):
        gpu = _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]).splitlines()[0:1]
        gpu = gpu[0] if gpu else ""
        cuda = bool(gpu)
    elif system == "Darwin" and platform.machine() == "arm64":
        gpu = "Apple Silicon GPU (Metal)"

    return Hardware(
        os=os_name,
        os_version=version,
        cpu=cpu,
        cores=psutil.cpu_count(logical=False) or psutil.cpu_count() or 1,
        ram_gb=round(psutil.virtual_memory().total / 2**30, 1),
        gpu=gpu,
        cuda=cuda,
    )


def recommend(hw: Hardware) -> dict:
    """Choose model sizes for this laptop."""
    roomy = hw.ram_gb >= 15 or hw.cuda
    # On Apple Silicon the speech model runs on the built-in GPU ("mps"). On
    # this project's M1 that was about three times faster than the CPU.
    apple_gpu = hw.gpu.startswith("Apple Silicon")
    return {
        # Whisper size used by faster-whisper.
        "stt_model": "medium" if roomy else "small",
        "stt_device": "cuda" if hw.cuda else "mps" if apple_gpu else "cpu",
        "stt_compute": "float16" if hw.cuda else "int8",
        # The Hinglish model is worth converting only on a roomy laptop.
        "hinglish_model": "shunyalabs/zero-stt-hinglish" if roomy else "",
        # Kokoro runs well on any modern laptop.
        "tts": "kokoro",
        "tier": "large" if roomy else "small",
    }
