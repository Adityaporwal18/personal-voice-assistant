"""First-time setup: download the models that run on the laptop.

    python -m assistant setup

It is safe to run again. Files that are already there are skipped.
"""

from __future__ import annotations

import sys


def _progress(label: str):
    state = {"last": -1}

    def show(done: int, total: int) -> None:
        percent = int(done * 100 / total) if total else 0
        if percent != state["last"] and percent % 10 == 0:
            state["last"] = percent
            print(f"  {label}: {percent}%", flush=True)

    return show


def run_setup() -> int:
    from . import hardware
    from .audio import models

    hw = hardware.detect()
    rec = hardware.recommend(hw)
    print(f"Laptop: {hw.os} {hw.os_version}, {hw.cpu}, {hw.ram_gb} GB RAM")
    print(f"Chosen speech model: Whisper {rec['stt_model']} ({rec['stt_compute']})\n")
    failed = []

    def step(label: str, work) -> None:
        print(f"{label} ...", flush=True)
        try:
            work()
            print("  ready")
        except Exception as exc:
            failed.append(label)
            print(f"  FAILED: {exc}")

    step("Voice (Kokoro, about 120 MB)", lambda: (
        models.ensure("kokoro_voices", _progress("voices")),
        models.ensure("kokoro_model", _progress("model"))))
    step("Wake phrase (Vosk, about 40 MB)", lambda: models.ensure_vosk(_progress("vosk")))
    step("Voice detector (Silero, 2 MB)", lambda: models.ensure("silero_vad"))
    step("Face unlock (about 40 MB)", lambda: (
        models.ensure("face_detect"), models.ensure("face_recognise", _progress("face"))))

    def whisper() -> None:
        from .audio.stt import Transcriber

        Transcriber(rec).load()

    step(f"Speech to text (Whisper {rec['stt_model']})", whisper)

    def voicelock() -> None:
        from .security.voicelock import VoiceLock

        VoiceLock(None).load()

    step("Voice lock (SpeechBrain, about 90 MB)", voicelock)

    def offline_brain() -> None:
        from .providers import OllamaProvider

        ollama = OllamaProvider()
        if not ollama.start_server():
            raise RuntimeError("Ollama is not installed. Get it from https://ollama.com")
        if ollama.configured():
            return
        last = {"status": ""}

        def show(update: dict) -> None:
            status = update.get("status", "")
            if update.get("total") and update.get("completed"):
                status += f" {int(update['completed'] * 100 / update['total'])}%"
            if status != last["status"] and (status.endswith("0%") or "%" not in status):
                last["status"] = status
                print(f"  {status}", flush=True)

        ollama.pull(ollama.model, show)
        if not ollama.configured():
            raise RuntimeError(f"Could not download {ollama.model}. Check OLLAMA_MODEL in .env")

    step("Offline brain (Ollama model, about 3 GB)", offline_brain)

    print()
    if failed:
        print("Not ready: " + ", ".join(failed))
        print("The assistant still starts. The parts above are switched off until they work.")
        return 1
    print("Everything is ready. Start the assistant with:  python -m assistant")
    return 0


if __name__ == "__main__":
    sys.exit(run_setup())
