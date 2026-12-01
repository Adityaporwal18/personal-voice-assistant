"""Check a long reply and a long chat for breaks in the voice, beeps and false interruptions.

    python scripts/long_reply_check.py long          one reply of about 80 seconds
    python scripts/long_reply_check.py chat          a chat of 10 turns
    python scripts/long_reply_check.py long 10       ... and a person speaks 10 seconds into the reply
    python scripts/long_reply_check.py long 10 stop  ... and that person only says "stop"

Real: the voice model, the speech queue, the Player and its sound-card stream
(played so quietly that it is not heard), the echo canceller, the voice
detector, the wake listener and the whole voice loop.
Pretend: the microphone (a made-up room echo of what the Player plays, plus a
computer-made voice for the "user"), speech to text, and the AI (a script).
The real microphone is never opened, and nothing is written outside
.cache/long_reply_check inside the project.
"""
import os, shutil, sys, time, threading, subprocess
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA = ROOT / ".cache" / "long_reply_check"
shutil.rmtree(DATA, ignore_errors=True)
DATA.mkdir(parents=True)
os.environ["ASSISTANT_DATA_DIR"] = str(DATA); os.environ["KEY_STORE"] = "file"
os.environ["ASSISTANT_SKIP_DOTENV"] = "1"
MODE = sys.argv[1] if len(sys.argv) > 1 else "long"
ECHO = 0.5                                    # how loud the room echo is
INTERRUPT = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0     # seconds into the reply: a person speaks
ONLY_STOP = len(sys.argv) > 3 and sys.argv[3] == "stop"
if ONLY_STOP: os.environ["SAYS"] = "stop"
import numpy as np
import sounddevice as sd
from assistant.core import Core
from assistant.audio import io as aio, loop as loop_module
from assistant.audio.io import Mic, Player
from assistant.audio.frontend import FrontEnd
from assistant.audio.vad import SileroVad
from assistant.audio.tts import Speaker
from assistant.audio.loop import VoiceLoop
from assistant.providers.base import Decision, Provider

GAIN = 0.004                       # what really reaches the speakers: almost nothing
T0 = time.time()
now = lambda: time.time() - T0
events, writes, tones = [], [], []
air = deque()                      # what the "speakers" played, as 16 kHz pieces

# --- the sound card, wrapped: measure every write, play it almost silently -------------
RealOut = sd.OutputStream
class Quiet:
    def __init__(self, **kw):
        self.real = RealOut(**kw)
    def start(self): self.real.start()
    def write(self, chunk):
        a = time.time(); under = self.real.write(np.ascontiguousarray(chunk * GAIN)); b = time.time()
        writes.append((a - T0, b - T0, len(chunk), bool(under)))
        air.append(aio.resample(np.asarray(chunk).reshape(-1), 24000, 16000))
        return under
    def abort(self): self.real.abort()
    def close(self): self.real.close()
    def stop(self): self.real.stop()
    @property
    def active(self): return self.real.active
    def __getattr__(self, name): return getattr(self.real, name)
sd.OutputStream = Quiet

real_tone = aio.tone
def logged_tone(freqs, *a, **k):
    tones.append((round(now(), 2), tuple(freqs), threading.current_thread().name))
    return real_tone(freqs, *a, **k)
loop_module.tone = logged_tone

# --- the microphone: a file, plus the room echo of our own voice -----------------------------
class FileMic(Mic):
    def __init__(self, frontend, echo=ECHO):
        super().__init__(frontend)
        rng = np.random.default_rng(3)
        ir = rng.normal(size=640) * np.exp(-np.arange(640) / 110.0)     # a small room, 40 ms
        ir[0] = 3.0
        self.ir = (ir / np.linalg.norm(ir)).astype(np.float32)
        self.tail = np.zeros(len(self.ir) - 1, dtype=np.float32)
        self.echo = echo
        self.say = None; self.pos = 0
        self.delay = deque([np.zeros(160, dtype=np.float32)] * 3)        # 30 ms in the air and the card
        self.rng = rng
    def start(self):
        self._stream = self            # "alive"
        self.last_frame_at = time.time()
        if not self._running:
            self._running = True
            threading.Thread(target=self._clean, daemon=True, name="microphone").start()
            threading.Thread(target=self._feed, daemon=True, name="file-mic").start()
    active = False
    def abort(self): pass
    def close(self): pass
    def speak(self, samples):
        self.say, self.pos = samples, 0
    def _feed(self):
        due = time.time()
        while self._running:
            due += 0.010
            wait = due - time.time()
            if wait > 0: time.sleep(wait)
            played = air.popleft() if air else np.zeros(160, dtype=np.float32)
            if len(played) != 160: played = np.resize(played, 160)
            self.delay.append(np.tanh(played * 2.2) / 2.2)                 # a small speaker distorts
            played = self.delay.popleft()
            full = np.convolve(played, self.ir)
            full[:len(self.tail)] += self.tail
            out, self.tail = full[:160], full[160:]
            piece = out * self.echo + self.rng.normal(0, 0.002, 160)        # plus room noise
            if self.say is not None:
                part = self.say[self.pos:self.pos + 160]; self.pos += 160
                if len(part) < 160: self.say = None; part = np.resize(part, 160) * 0
                piece = piece + part
            try: self._raw.put_nowait((np.clip(piece, -1, 1) * 32767).astype(np.int16))
            except Exception: pass

# --- the AI: a script that streams its text like a real service ---------------------------
LONG = ("The solar system formed about four and a half billion years ago from a huge cloud of gas and dust. "
        "At its centre is the Sun, which holds more than ninety nine percent of all the mass. "
        "Eight planets travel around it. "
        "The four inner planets, Mercury, Venus, Earth and Mars, are small and made of rock and metal. "
        "Beyond Mars lies the asteroid belt, a wide ring of rocky pieces left over from the early days. "
        "Then come the giants. "
        "Jupiter is the largest planet, with a storm called the Great Red Spot that has been blowing for hundreds of years. "
        "Saturn is famous for its bright rings, which are made of ice and rock, some pieces as small as dust and others as big as a house. "
        "Uranus and Neptune are colder still, and they are often called the ice giants. "
        "Past Neptune there is the Kuiper belt, the home of Pluto and many other small frozen worlds. "
        "Comets come from even further away and grow long tails when they get close to the Sun. "
        "Our own planet is the only place we know where life exists. "
        "It has liquid water, a protective atmosphere and a magnetic field that shields us from harmful radiation. "
        "The Moon, our closest neighbour, causes the tides and slowly moves away from us by a few centimetres every year. "
        "Scientists keep finding new moons, new dwarf planets and even planets around other stars, so there is still a great deal left to learn.")
SHORT = ["It is twenty four degrees and clear right now. The evening will be a little cooler, with light wind.",
         "Sure. The capital of Japan is Tokyo, a city of about fourteen million people.",
         "A kilometre is about zero point six two miles. So ten kilometres is a little over six miles.",
         "The Taj Mahal was finished in sixteen fifty three. It took about twenty years to build.",
         "Honey never spoils. Jars found in ancient tombs were still good to eat after three thousand years.",
         "Water boils at one hundred degrees Celsius at sea level. On a high mountain it boils at a lower temperature.",
         "There are seven continents. Asia is the largest, and Australia is the smallest.",
         "Light from the Sun takes about eight minutes to reach the Earth. From the Moon it takes just over a second.",
         "A leap year has three hundred and sixty six days. The extra day is the twenty ninth of February.",
         "Mount Everest is eight thousand eight hundred and forty nine metres high. It grows by a few millimetres each year."]
class Script(Provider):
    name = label = "claude"; paid = True; local = False
    def __init__(self): self.turn = 0
    def configured(self): return True
    def pick_action(self, system, messages, tools, on_text=None, must_call=False, strict=False):
        text = LONG if MODE == "long" else SHORT[self.turn % len(SHORT)]
        self.turn += 1
        self.sizes = getattr(self, "sizes", []) + [sum(len(str(m["content"])) for m in messages) + len(system)]
        time.sleep(0.45)                                  # time to the first word
        for start in range(0, len(text), 6):
            if on_text: on_text(text[start:start + 6])
            time.sleep(0.02)                              # about 300 letters a second
        return Decision(text=text)
    def answer(self, system, messages, on_text=None, hard=False):
        return self.pick_action(system, messages, [], on_text).text
class Heard:
    QUESTIONS = ["tell me about the solar system", "what is the capital of Japan", "how many miles is ten kilometres",
                 "when was the Taj Mahal built", "tell me a fun fact", "at what temperature does water boil",
                 "how many continents are there", "how long does sunlight take to reach us", "what is a leap year",
                 "how high is Mount Everest"]
    def __init__(self): self.calls = 0; self.log = []
    def ready(self): return True
    def transcribe(self, audio, hint="", local_only=False, likely=None):
        if local_only:
            # The check for a short stop word: the real speech model on this laptop.
            heard = real_stt.transcribe(audio, hint, local_only=True, likely=likely) if real_stt else ("", "en")
            short_checks.append((round(now(), 2), heard[0]))
            if os.environ.get("KEEP_CLIPS"):
                np.save(os.path.join(os.environ["KEEP_CLIPS"], f"clip{len(short_checks)}.npy"), audio)
            return heard
        level = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
        self.log.append((round(now(), 2), round(len(audio) / 16000, 2), round(level, 4), threading.current_thread().name))
        if level < 0.02:
            return ("", "en")                 # only the leftover of our own voice: no words in it
        self.calls += 1
        if os.environ.get("SAYS") and any(e[1] == "A PERSON STARTS TO SPEAK" for e in events):
            return (os.environ["SAYS"], "en")
        text = self.QUESTIONS[(self.calls - 1) % len(self.QUESTIONS)]
        return (text, "en")

short_checks = []
core = Core(providers=[Script()], online=lambda: True)
core.settings.set("ai_mode", "paid")
core.settings.set("live_transcript", False)
script = core.router.providers["claude"]
core.events.subscribe if False else None
speaker = Speaker(core.settings); speaker.load()
for s in ("Ready.",): speaker.synth(s)
real_stt = None
try:
    from assistant.audio.stt import Transcriber
    real_stt = Transcriber(core.recommended, core.settings, groq=None, allow_cloud=lambda: False)
    real_stt.load()
    real_stt.transcribe(np.full(16000, 0.01, dtype=np.float32), "", local_only=True)
except Exception as exc:
    print("no speech model on this laptop:", exc)
vad = SileroVad(); vad.load()
frontend = FrontEnd(echo=True, noise=True, gain=True)
wake = None
try:
    from assistant.audio.wake import WakeListener
    wake = WakeListener(core.settings.name, float(core.settings.get("wake_sensitivity")),
                        float(core.settings.get("wake_threshold")), str(core.settings.get("wake_sounds_like")))
    wake.load()
except Exception as exc:
    print("no wake listener:", exc)
mic = FileMic(frontend); player = Player(frontend); heard = Heard()
loop = VoiceLoop(core, heard, speaker, wake, mic=mic, player=player, vad=vad)
frames_seen = []          # (time, speech score, loudness) for every frame checked for an interruption
real_feed = vad.feed
def feed(frame):
    value = real_feed(frame)
    if core.state == "speaking":
        frames_seen.append((now(), value, aio.loudness(frame)))
    return value
vad.feed = feed

real_publish = core.events.publish
def publish(kind, **data):
    if kind in ("state", "interrupted", "stopped", "wake", "heard", "reply", "error", "rejected"):
        events.append((round(now(), 2), kind, data.get("state") or data.get("text", "")[:40] or data.get("message", "")))
    return real_publish(kind, **data)
core.events.publish = publish
def rss():
    return int(subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True).stdout or 0) // 1024

# The "user": another voice of the voice model, at the loudness of a person near the laptop.
core.settings.set("voice_en", "bm_george")
def user_says(text):
    samples, rate = speaker.synth(text)
    samples = aio.resample(samples, rate, 16000)
    return samples * (0.1 / max(float(np.sqrt(np.mean(samples ** 2))), 1e-6))
command = user_says("What is the weather like in Kanpur today?")
barge = user_says("Stop." if ONLY_STOP else "Wait, open Chrome instead.")
core.settings.set("voice_en", "af_heart")
loop.start(); time.sleep(1.5)
turns = 1 if MODE == "long" else 10
memory = [rss()]
for turn in range(turns):
    if turn == 0:
        while core.state != "idle": time.sleep(0.05)
    if core.state == "idle":
        loop.push_to_talk()                   # no follow-up window was open: press the button
    time.sleep(0.6); mic.speak(command)
    started = now(); spoke = False; spoke_at = None; interrupted = False
    while now() - started < (150 if MODE == "long" else 40):
        if core.state == "speaking":
            spoke = True; spoke_at = spoke_at or now()
            if INTERRUPT and not interrupted and now() - spoke_at > INTERRUPT:
                interrupted = True
                events.append((round(now(), 2), "A PERSON STARTS TO SPEAK", "stop" if ONLY_STOP else "a command"))
                mic.speak(barge)
        if INTERRUPT and interrupted and core.state != "speaking" and now() - spoke_at > INTERRUPT + 6: break
        if INTERRUPT: time.sleep(0.02); continue
        if spoke and core.state == "listening": break       # the follow-up window: the next question goes here
        if spoke and core.state == "idle": break
        time.sleep(0.05)
    memory.append(rss())
t_end = now(); time.sleep(9)                  # let the follow-up timer run out
latency = getattr(player._stream, "latency", None)
loop.stop()

# --- the report -------------------------------------------------------------------------------------
w = sorted(writes)
print(f"\n=== {MODE} ===")
print("events:"); last = None
for e in events:
    if e[1:] != last: print("  ", e)
    last = e[1:]
print("sounds (tones) played:", tones or "none")
print("speech-to-text calls:", heard.log)
print("short bits of speech read by the speech model (time, what it heard):", short_checks)
if w:
    gaps = [(round(w[i + 1][0] - w[i][1], 3), round(w[i][1], 2)) for i in range(len(w) - 1)]
    big = [g for g in gaps if g[0] > 0.1]
    spoken = sum(x[2] for x in w) / 24000
    print(f"sound written: {spoken:.1f} s in {len(w)} pieces, from {w[0][0]:.1f} s to {w[-1][1]:.1f} s")
    print(f"pauses longer than 0.1 s between pieces: {len(big)}; longer than 0.3 s: {sum(1 for g in big if g[0] > 0.3)}")
    print("   (seconds, at time):", big[:40])
    print("sound-card underruns reported:", sum(1 for x in w if x[3]))
    small = [g[0] for g in gaps if 0.02 < g[0] <= 0.1]
    print(f"short hiccups (20 to 100 ms late): {len(small)}")
def passing(th, loud, window, needed):
    hits = [v >= th and l >= loud for _, v, l in frames_seen]
    return sum(1 for i in range(len(hits)) if sum(hits[max(0, i - window + 1):i + 1]) >= needed)
print(f"frames checked while speaking: {len(frames_seen)}; they pass the old rule (0.75, 250, 3 of 4) at {passing(0.75, 250, 4, 3)} moments, "
      f"the new rule (0.85, 300, 5 of 6) at {passing(0.85, 300, 6, 5)} moments (before the echo-likeness check)")
print("sound card: output latency", latency, "| underruns counted by the Player:", player.underruns)
print("memory (MB) at start and after each turn:", memory)
print("letters sent to the AI per request:", getattr(script, "sizes", []))
inside = [g for g in gaps if g[0] > 0.3 and g[0] < 3.0] if w else []
print("\nRESULT:", "no break in the voice" if not inside else f"{len(inside)} breaks in the voice",
      "| beeps after the wake sound:", max(0, len(tones) - 1),
      "| interruptions:", sum(1 for e in events if e[1] == "interrupted"))
player.close()
