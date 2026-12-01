"""The heavy parts: speech, voice, wake phrase, camera and the locks.

They load in the background so the app opens at once. If one part cannot
load (a model is missing, the microphone is not allowed), the others still
work and the problem is shown in the app.
"""

from __future__ import annotations

import threading

from .audio.respond import Responder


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

    def start(self, voice: bool = True) -> None:
        threading.Thread(target=self._load, args=(voice,), daemon=True, name="runtime").start()

    def _try(self, part: str, work) -> None:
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

            self.transcriber = Transcriber(
                core.recommended, core.settings, groq=core.router.providers.get("groq"),
                allow_cloud=lambda: core.settings.effective_mode in ("auto", "free"))
            self.transcriber.load()

        def load_wake() -> None:
            from .audio.wake import WakeListener

            wake = WakeListener(core.settings.name, float(core.settings.get("wake_sensitivity")))
            wake.load()
            self.wake = wake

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

            self.frontend = FrontEnd(echo=bool(core.settings.get("echo_cancellation")),
                                     noise=False, gain=False)

        def load_vad() -> None:
            from .audio.vad import SileroVad

            vad = SileroVad()
            vad.load()
            self.vad = vad

        def load_offline_brain() -> None:
            ollama = core.router.providers.get("ollama")
            if ollama is not None and hasattr(ollama, "start_server"):
                ollama.start_server()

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
                self.loop = VoiceLoop(core, self.transcriber, self.speaker, self.wake,
                                      mic=Mic(self.frontend), player=self.player,
                                      responder=self.responder, vad=self.vad)
                self.loop.start()

            self._try("microphone", start_loop)

        self.loaded.set()
        core.events.publish("status", **self.status())

    def status(self) -> dict:
        """What is ready, for the app."""
        return {
            "loading": not self.loaded.is_set(),
            "voice": bool(self.speaker and self.speaker.ready()),
            "speech": bool(self.transcriber and self.transcriber.ready()),
            "wake": bool(self.wake and self.wake.ready()),
            "microphone": self.loop is not None,
            "microphone_silent": bool(self.loop and self.loop.silent),
            "camera": self.core.camera is not None,
            "barge_in": bool(self.loop and self.loop.can_barge_in()),
            "wake_unknown_words": list(self.wake.unknown_words) if self.wake else [],
            "problems": dict(self.problems),
        }

    def rename(self, name: str) -> list[str]:
        """Tell the wake phrase spotter about a new name."""
        return self.wake.set_name(name) if self.wake else []

    def laptop_play(self):
        """The function that plays sound on the laptop speakers, or None."""
        if self.player is None and self.speaker is not None:
            try:
                from .audio.io import Player

                self.player = Player(self.frontend)
                self.responder.on_stop.append(self.player.stop)
            except Exception:
                return None
        return self.player.play if self.player else None

    def stop(self) -> None:
        """Stop the voice parts and release the microphone, speakers and camera."""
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
