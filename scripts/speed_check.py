"""Measure the time from the end of your speech to the first sound of the reply.

    python scripts/speed_check.py                # Auto, Free only and Offline only
    python scripts/speed_check.py auto           # one mode

It runs the real pipeline: the real voice detector, real speech to text, the
real AI services and the real voice. Only two things are pretend: the
"microphone" plays computer-made speech into the app at normal speed (so the
room stays quiet and the result does not depend on who is talking), and the
laptop actions are not really carried out. The speakers stay silent: the
check notes the moment the first sound would start.

For every command it prints the stage times, counted from the moment the
recording ended, and the time from the last word to the first sound.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ["ASSISTANT_DATA_DIR"] = tempfile.mkdtemp(prefix="speed-")
os.environ["KEY_STORE"] = "file"

import numpy as np  # noqa: E402

from assistant.audio.io import FRAME, resample  # noqa: E402
from assistant.audio.loop import VoiceLoop  # noqa: E402
from assistant.audio.stt import Transcriber  # noqa: E402
from assistant.audio.tts import Speaker  # noqa: E402
from assistant.audio.vad import SileroVad  # noqa: E402
from assistant.core import Core  # noqa: E402
from pretend import PretendCamera, pretend_laptop  # noqa: E402

COMMANDS = [
    ("en", "Open Chrome."),
    ("en", "Set the volume to forty percent."),
    ("en", "How much battery is left?"),
    ("en", "What is the capital of France?"),
    ("hi", "क्रोम खोलो।"),
    ("hi", "दस मिनट का टाइमर लगाओ।"),
]


class SpeechMic:
    """Feeds prepared speech to the loop one frame every 80 ms, like a microphone."""

    frontend = None

    def __init__(self):
        self.frames: list[np.ndarray] = []
        self._next = 0.0

    def load(self, samples: np.ndarray) -> None:
        pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
        pcm = np.concatenate([np.zeros(FRAME * 4, np.int16), pcm, np.zeros(FRAME * 60, np.int16)])
        self.frames = [pcm[i:i + FRAME] for i in range(0, len(pcm) - FRAME + 1, FRAME)]
        self._next = time.time()

    def read(self, timeout: float = 0.5):
        if not self.frames:
            time.sleep(0.02)
            return None
        wait = self._next - time.time()
        if wait > 0:
            time.sleep(wait)
        self._next += FRAME / 16000
        return self.frames.pop(0)

    def start(self): pass
    def stop(self): pass
    def drain(self): self.frames = []


class SilentPlayer:
    """Plays nothing. It takes as long as real speakers would, so later sentences line up."""

    playing = False

    def play(self, samples, rate) -> bool:
        return True

    def stop(self): pass
    def close(self): pass


def main() -> int:
    pretend_laptop()
    modes = sys.argv[1:] or ["auto", "free", "offline"]
    core = Core()
    core.settings.set("home_city", "Kanpur")
    core.camera = PretendCamera()
    speaker = Speaker(core.settings)
    speaker.load()
    stt = Transcriber(core.recommended, core.settings, groq=core.router.providers.get("groq"),
                      allow_cloud=lambda: core.settings.effective_mode in ("auto", "free"))
    stt.load()
    vad = SileroVad()
    vad.load()
    for sentence in ("Ready.", "ठीक है।"):
        speaker.synth(sentence)                       # warm, as the app does at start
    clips = []
    for lang, text in COMMANDS:
        core.settings.set("voice_en", "bm_george")    # a voice that is not the assistant's own
        samples, rate = speaker.synth(text)
        clips.append((text, resample(samples, rate) * 0.6))
    core.settings.set("voice_en", "af_heart")

    mic = SpeechMic()
    loop = VoiceLoop(core, stt, speaker, mic=mic, player=SilentPlayer(), vad=vad)
    loop._running = True
    replies = []
    core.events.subscribe(lambda e: replies.append(e) if e["type"] == "reply" else None)

    for mode in modes:
        core.settings.set("ai_mode", mode)
        core.router.clear_cooldowns()
        ollama = core.router.providers.get("ollama")
        if mode == "offline" and ollama is not None:
            ollama.start_server()
            ollama.preload()
            took = core.brain.warm_offline()      # as the app does at start in this mode
            print(f"  (the offline model read its instructions once: {took:.0f} s, done at start)")
        ready = [r["label"] for r in core.router.status() if r["in_mode"] and r["configured"]]
        print(f"\n=== {mode.upper()} mode ({', '.join(ready) or 'no service ready'}) ===")
        print(f"  {'command':<30} {'heard by':<7} {'AI':<7} early  AI    sound | "
              "after last word")
        totals = []
        for text, samples in clips:
            core.memory.clear_turns()
            core.brain._pending = None
            replies.clear()
            mic.load(samples)
            audio = loop._record()
            if audio is None:
                print(f"  {text[:30]:<30} (nothing was recorded)")
                continue
            loop._handle(audio)
            loop._follow_up = 0.0
            if not replies:
                print(f"  {text[:30]:<30} (no reply)")
                continue
            reply = replies[-1]
            t = reply["timing"]
            engine = "groq" if stt.engine() == "groq" else "laptop"
            after = t.get("after_speech")
            totals.append(after or 0)
            print(f"  {text[:30]:<30} {engine:<7} {reply['provider'] or 'rule':<7} "
                  f"{t.get('early_work', t.get('speech_to_text', 0)):4.1f}   "
                  f"{t.get('first_text', 0):4.1f}  {t.get('first_sound', 0):4.1f}  | "
                  f"{after if after is not None else '?':>5} s"
                  f"{'  (started in the pause)' if t.get('started_in_pause') else ''}"
                  f"   -> {reply['text'][:40]!r}")
            time.sleep(0.5)
        if totals:
            print(f"  median: {sorted(totals)[len(totals) // 2]:.1f} s from the last word to the "
                  f"first sound (of which {core.settings.get('end_silence_s')} s is the pause "
                  "that ends a command)")
    core.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
