"""The heavy parts: speech, voice, wake phrase, camera and the locks.

They load in the background so the app opens at once. If one part cannot
load (a model is missing, the microphone is not allowed), the others still
work and the problem is shown in the app.
"""

from __future__ import annotations

import threading
import time

from .audio.respond import Responder

KEEP_WARM_SECONDS = 240


class Runtime:
    def __init__(self, core):
        self.core = core
        self.transcriber = None
        self.speaker = None
        self.wake = None
        self.player = None
        self.loop = None
        self.frontend = None       # cleans the microphone sound (echo, noise, gain)
        self.vad = None            # tells speech from other sound
        self.responder = Responder(core, None)
        self.problems: dict[str, str] = {}
        self.loaded = threading.Event()
        self.hotkey = None         # the helper for the system-wide mute hotkey
        self.stopping = False      # the app is shutting down: start nothing new
        self.warm = False          # True once every model has run once
        self.offline_warm = False  # True once the offline AI model has read its instructions
        self.warm_seconds = 0.0

    def start(self, voice: bool = True) -> None:
        threading.Thread(target=self._load, args=(voice,), daemon=True, name="runtime").start()

    def _try(self, part: str, work) -> None:
        if self.stopping:
            # The app was stopped while it was still loading. Without this
            # check, the loader went on and started the offline AI server
            # after the stop, and that server was left running.
            return
        try:
            work()
            self.problems.pop(part, None)
        except Exception as exc:
            self.problems[part] = str(exc)[:200]

    def _load(self, voice: bool) -> None:
        core = self.core

        def load_voice() -> None:
            from .audio.tts import Speaker

            speaker = Speaker(core.settings)
            speaker.load()
            self.speaker = self.responder.speaker = speaker

        def load_speech() -> None:
            from .audio.stt import Transcriber

            def cloud_allowed() -> bool:
                # Speech may go to Groq only in the modes that use free cloud
                # services. Private, Offline only and Paid only keep it on the laptop.
                return (core.settings.effective_mode in ("auto", "free")
                        and core.router.is_online())

            self.transcriber = Transcriber(
                core.recommended, core.settings, groq=core.router.providers.get("groq"),
                allow_cloud=cloud_allowed)
            self.transcriber.load()

        def load_wake() -> None:
            from .audio.wake import WakeListener

            wake = WakeListener(core.settings.name, float(core.settings.get("wake_sensitivity")),
                                float(core.settings.get("wake_threshold")),
                                str(core.settings.get("wake_sounds_like")))
            wake.load()
            # Stage 2 of the wake check: the speech model on this laptop reads
            # the last two seconds. This never uses a cloud service.
            if self.transcriber is not None and self.transcriber.ready():
                wake.verifier = self.wake_check
            self.wake = wake
            core.is_word = wake.knows         # a dictionary for the name repair

        def load_voice_lock() -> None:
            from .security.voicelock import VoiceLock

            lock = VoiceLock(core.db)
            core.security.voice = lock
            if lock.enrolled():
                lock.load()          # the model is only loaded when a voice print exists

        def load_face() -> None:
            from .security.facelock import FaceLock
            from .vision.camera import Camera

            core.camera = Camera()
            face = FaceLock(core.db, core.camera)
            face.load()
            core.security.face = face

        def load_frontend() -> None:
            from .audio.frontend import FrontEnd

            self.frontend = self.new_frontend()

        def load_vad() -> None:
            from .audio.vad import SileroVad

            vad = SileroVad()
            vad.load()
            self.vad = vad

        def load_offline_brain() -> None:
            ollama = core.router.providers.get("ollama")
            if ollama is not None and hasattr(ollama, "start_server"):
                ollama.start_server()
                if self.stopping:
                    ollama.stop_server()      # the stop came while it was starting

        self._try("voice", load_voice)
        self._try("speech", load_speech)
        self._try("wake", load_wake)
        self._try("voice_lock", load_voice_lock)
        self._try("face", load_face)
        self._try("offline_brain", load_offline_brain)
        self._try("echo_cancelling", load_frontend)
        self._try("voice_detector", load_vad)

        if voice:
            def start_loop() -> None:
                from .audio.io import Mic, Player
                from .audio.loop import VoiceLoop

                if self.player is None:
                    self.player = Player(self.frontend)
                else:
                    self.player.frontend = self.frontend
                self.player.on_level = self._voice_level
                self.loop = VoiceLoop(core, self.transcriber, self.speaker, self.wake,
                                      mic=Mic(self.frontend), player=self.player,
                                      responder=self.responder, vad=self.vad)
                self.loop.start()
                if self.stopping:
                    self.loop.stop()          # never leave the microphone on after a stop

            self._try("microphone", start_loop)

        if voice and core.settings.get("mute_hotkey"):
            self._try("mute_hotkey", self.start_hotkey)
        self.loaded.set()
        if self.stopping:
            return
        core.events.publish("status", **self.status())
        self.warm_up()
        core.events.publish("status", **self.status())
        threading.Thread(target=self._keep_warm, daemon=True, name="keep-warm").start()

    def warm_up(self) -> None:
        """Run every model once, so the first real command is not the slow one.

        A model that was only loaded is still slow on its first use: the
        voice model has to load its sound rules for each language, and the
        offline AI model has to be read into memory.
        """
        import numpy as np

        started = time.time()
        if self.speaker is not None and self.speaker.ready():
            for sentence in ("Ready.", "ठीक है।"):      # the English and the Hindi voice
                self._quietly(lambda s=sentence: self.speaker.synth(s))
        if self.transcriber is not None and self.transcriber.ready():
            self._quietly(lambda: self.transcriber.transcribe(
                np.full(16000, 0.01, dtype=np.float32), "", local_only=True))
        voice = self.core.security.voice
        if voice is not None and voice.enrolled():
            self._quietly(lambda: voice.embed(np.random.default_rng(0).normal(
                0, 0.05, 16000).astype(np.float32)))
        self.warm = True
        self.warm_seconds = round(time.time() - started, 1)
        if self.offline_first():
            # The offline model answers in this mode. Reading its instructions
            # once takes about half a minute, so it happens after the rest is
            # ready, and the app can already be used meanwhile.
            ollama = self.core.router.providers.get("ollama")
            if ollama is not None and hasattr(ollama, "preload"):
                self._quietly(ollama.preload)
            self._quietly(self.core.brain.warm_offline)
            self.offline_warm = True

    def offline_first(self) -> bool:
        """True when the offline AI model is the one that will answer.

        Only then is it read into memory at the start. On a laptop with 8 GB
        RAM it would otherwise take about 2 GB away from everything else,
        while Claude or Gemini answer anyway. As a backup it loads on first use.
        """
        router = self.core.router
        chain = [p for p in router.chain() if p.configured()]
        return bool(chain) and chain[0].local

    @staticmethod
    def _quietly(work) -> None:
        try:
            work()
        except Exception:
            pass          # warming up is a help, never a reason to fail

    def _keep_warm(self) -> None:
        """Every few minutes, touch the models so the system does not put them to sleep."""
        import numpy as np

        while True:
            time.sleep(KEEP_WARM_SECONDS)
            if self.core.busy:
                continue                      # a command is running: they are warm
            if self.transcriber is not None and self.transcriber.ready():
                self._quietly(lambda: self.transcriber.transcribe(
                    np.full(8000, 0.01, dtype=np.float32), "", local_only=True))
            if self.speaker is not None and self.speaker.ready():
                self._quietly(lambda: self.speaker.synth("ok"))
            if self.offline_first():
                ollama = self.core.router.providers.get("ollama")
                if ollama is not None and hasattr(ollama, "preload"):
                    self._quietly(ollama.preload)

    def status(self) -> dict:
        """What is ready, for the app."""
        return {
            "loading": not self.loaded.is_set(),
            "warm": self.warm,
            "offline_warm": self.offline_warm,
            "warm_seconds": self.warm_seconds,
            "voice": bool(self.speaker and self.speaker.ready()),
            "speech": bool(self.transcriber and self.transcriber.ready()),
            "wake": bool(self.wake and self.wake.ready()),
            "microphone": self.loop is not None,
            "microphone_silent": bool(self.loop and self.loop.silent),
            "camera": self.core.camera is not None,
            "barge_in": bool(self.loop and self.loop.can_barge_in()),
            "mute_hotkey": bool(self.hotkey and self.hotkey.ready),
            "restarts": dict(self.loop.restarts) if self.loop else {},
            "wake_unknown_words": list(self.wake.unknown_words) if self.wake else [],
            "problems": dict(self.problems),
        }

    def start_hotkey(self) -> None:
        from .hotkey import HotkeyHelper

        self.hotkey = HotkeyHelper(self.toggle_mute)
        self.hotkey.start()
        if self.hotkey.problem:
            raise RuntimeError(self.hotkey.problem)

    def toggle_mute(self) -> bool:
        return self.set_muted(not self.core.settings.get("mic_muted"))

    def set_muted(self, muted: bool) -> bool:
        """Mute or unmute the microphone, and make that visible and audible."""
        from .actions import laptop
        from .actions.control import publish_settings

        core = self.core
        core.settings.set("mic_muted", bool(muted))
        if muted and self.loop is not None:
            self.loop.stop_speaking()                 # also ends a recording in progress
        core.log.add("microphone", {"muted": bool(muted)}, "done",
                     "muted" if muted else "unmuted", device="laptop")
        publish_settings(core)
        lang = core.reply_lang("laptop")
        from . import prompts

        line = prompts.phrase(lang, "mic_muted" if muted else "mic_on")
        laptop.notify(core.settings.name, line)
        play = self.laptop_play()
        if play is not None:
            from .audio.io import DONE_SOUND, WAKE_SOUND, tone

            # A falling sound for "off", a rising one for "on".
            threading.Thread(target=play, args=(tone(DONE_SOUND if muted else WAKE_SOUND), 24000),
                             kwargs={"voice": False}, daemon=True, name="mute-sound").start()
        return bool(muted)

    def new_frontend(self):
        """The microphone cleaner, set up the way Settings says."""
        from .audio.frontend import FrontEnd

        settings = self.core.settings
        return FrontEnd(echo=bool(settings.get("echo_cancellation")),
                        noise=bool(settings.get("noise_suppression")),
                        gain=bool(settings.get("auto_gain")))

    def apply_audio_settings(self) -> None:
        """A cleaning switch was changed: build the cleaner again and put it in place."""
        try:
            self.frontend = self.new_frontend()
        except Exception as exc:
            self.problems["echo_cancelling"] = str(exc)[:200]
            return
        if self.player is not None:
            self.player.frontend = self.frontend
        if self.loop is not None:
            self.loop.mic.frontend = self.frontend

    def wake_check(self, audio) -> str:
        """What the local speech model hears in a short clip, in English letters."""
        name = self.core.settings.name
        return self.transcriber.transcribe(audio, f"Hey {name}", language="en",
                                           local_only=True)[0]

    def rename(self, name: str) -> list[str]:
        """Tell the wake phrase spotter about a new name (or a new "sounds like")."""
        if not self.wake:
            return []
        return self.wake.set_name(name, str(self.core.settings.get("wake_sounds_like")))

    def wake_status(self) -> dict:
        wake = self.wake
        return {
            "ready": bool(wake and wake.ready()),
            "phrases": wake.phrases if wake else [],
            "unknown_words": list(wake.unknown_words) if wake else [],
            "needs_check": bool(wake and wake.needs_check),
            "second_stage": bool(wake and wake.verifier is not None),
            "sure_level": round(wake.sure_level(), 2) if wake else None,
        }

    def _voice_level(self, level: float) -> None:
        """How loud the laptop's voice is right now: the person on the screen speaks with it."""
        self.core.events.publish("level", level=round(level, 2))

    def laptop_play(self):
        """The function that plays sound on the laptop speakers, or None."""
        if self.player is None and self.speaker is not None:
            try:
                from .audio.io import Player

                self.player = Player(self.frontend)
                self.player.on_level = self._voice_level
                self.responder.on_stop.append(self.player.stop)
            except Exception:
                return None
        return self.player.play if self.player else None

    def stop(self) -> None:
        """Stop the voice parts and release the microphone, speakers and camera."""
        self.stopping = True
        if self.hotkey is not None:
            self.hotkey.stop()
        self.responder.stop()                 # cut off a reply that is being spoken
        if self.loop:
            self.loop.stop()                  # ends the loop and closes the microphone
        if self.player is not None and hasattr(self.player, "close"):
            self.player.close()
        camera = self.core.camera
        if camera is not None and hasattr(camera, "close"):
            camera.close()
        ollama = self.core.router.providers.get("ollama")
        if ollama is not None and hasattr(ollama, "stop_server"):
            ollama.stop_server()              # only if this app started it
