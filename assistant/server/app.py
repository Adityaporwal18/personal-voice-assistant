"""The web server: the API used by the app, the live connection, and the app's files.

Rules enforced here:
- Only devices on the local network or Tailscale get an answer.
- Every API request must carry a device token.
- Things that change security (PIN, enrolment, pairing a phone) only work on
  the laptop itself.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import psutil
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from .. import __version__, language, prompts
from ..actions.control import publish_settings
from ..actions.registry import REGISTRY
from ..config import data_dir, env, phone_port
from ..providers import is_online
from ..routines import NOT_IN_ROUTINES
from ..security import SecurityError
from ..settings import SettingsError
from ..types import Source
from . import net
from .hub import Connection, Hub

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Settings a paired phone may change. Everything else needs the laptop.
PHONE_SETTINGS = {"ai_mode", "private_mode", "light_theme", "reduce_motion", "ui_sounds",
                  "scene_time",
                  "language", "voice_en", "voice_hi",
                  "voice_speed", "home_city", "extra_words", "camera_language", "silent_mode",
                  "contacts",
                  # the look of the person at the desk
                  "char_outfit", "char_outfit_colour", "char_skin", "char_hair",
                  "char_hair_colour", "char_face", "char_glasses", "char_beard", "char_cap"}
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "tailscale-user-login")
MAX_UPLOAD = 12 * 1024 * 1024
VOICE_SAMPLES_NEEDED = 5
FACE_SAMPLES_NEEDED = 3


@dataclass
class Client:
    """The device that sent a request."""
    device: str      # "laptop" or the id of a paired phone
    name: str
    local: bool      # True when the request came from the laptop itself


class CommandBody(BaseModel):
    text: str
    speak: bool = True


class ConfirmBody(BaseModel):
    yes: bool


class PinBody(BaseModel):
    pin: str
    current: str = ""


class DeviceBody(BaseModel):
    name: str = "Phone"


def create_app(core, runtime=None) -> FastAPI:
    app = FastAPI(title="Personal Voice Assistant", docs_url=None, redoc_url=None,
                  openapi_url=None)
    hub = Hub(core)
    app.state.hub = hub
    failed_tokens: dict[str, list[float]] = {}
    voice_samples: list = []      # voice samples collected during enrolment

    if runtime is not None:
        responder = runtime.responder
    else:
        from ..audio.respond import Responder

        responder = Responder(core, None)

    # --- who is asking ---------------------------------------------------------

    def is_local(headers, host: str | None) -> bool:
        """True only for the laptop's own browser, not for a proxy on the laptop."""
        return net.is_loopback(host) and not any(h in headers for h in PROXY_HEADERS)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = request.client.host if request.client else ""
        if not net.client_allowed(host) or not net.host_header_allowed(
                request.headers.get("host", "")):
            return JSONResponse({"detail": "This server only answers your own devices."},
                                status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith(
            "/api") else "no-cache"
        return response

    def too_many_failures(host: str) -> bool:
        recent = [t for t in failed_tokens.get(host, []) if time.time() - t < 300]
        failed_tokens[host] = recent
        return len(recent) >= 10

    def client(request: Request) -> Client:
        host = request.client.host if request.client else ""
        if too_many_failures(host):
            raise HTTPException(429, "Too many wrong tokens. Try again in a few minutes.")
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        device = core.security.devices.check(token)
        if device is None:
            failed_tokens.setdefault(host, []).append(time.time())
            raise HTTPException(401, "Missing or wrong device token.")
        local = device["id"] == "laptop" and is_local(request.headers, host)
        return Client(device["id"], device["name"], local)

    def laptop_only(who: Client = Depends(client)) -> Client:
        if not who.local:
            raise HTTPException(403, "This can only be done on the laptop itself.")
        return who

    def play_for(who: Client, speak: bool = True):
        """Where a spoken reply goes: laptop speakers, or the phone that asked."""
        if not speak:
            return None
        if who.local:
            return runtime.laptop_play() if runtime else None
        return hub.sound_sender(who.device) if hub.connected(who.device) else None

    # --- start-up and status ---------------------------------------------------------

    @app.get("/api/local-token")
    def local_token(request: Request):
        """The laptop's own browser gets its token here. Nobody else can."""
        host = request.client.host if request.client else ""
        if not is_local(request.headers, host):
            raise HTTPException(403, "Open the link from the Security screen on the laptop.")
        return {"token": core.security.devices.laptop_token()}

    @app.get("/api/state")
    def state(who: Client = Depends(client)):
        settings = core.settings
        return {
            "version": __version__,
            "name": settings.name,
            "wake_phrase": settings.wake_phrase,
            "mode": settings.get("ai_mode"),
            "effective_mode": settings.effective_mode,
            "private_mode": settings.get("private_mode"),
            "silent_mode": settings.get("silent_mode"),
            "mic_muted": settings.get("mic_muted"),
            "look": settings.look(),
            "character": settings.character(),
            "state": core.state_of(who.device),
            "device": {"id": who.device, "name": who.name, "local": who.local},
            # The waiting times of a conversation, for the app to show.
            "listening": {"start": settings.get("listen_start_s"),
                          "end": settings.get("end_silence_s"),
                          "follow_up": settings.get("followup_s")},
            "parts": runtime.status() if runtime else {"loading": False},
            "security": {**core.security.status(who.device),
                         "unlocked": core.security.is_unlocked(who.device)},
            "providers": core.router.status(),
            "last_provider": core.router.last_used,
            "hardware": core.hardware.as_dict(),
            "recommended": core.recommended,
            "pending": core.brain.pending(),
            "speech_to_text": speech_status(),
        }

    def speech_status() -> dict:
        """Which engine would hear the next command."""
        from ..audio.stt import ENGINE_LABELS

        transcriber = runtime.transcriber if runtime is not None else None
        if transcriber is None or not hasattr(transcriber, "engine"):
            return {"engine": "", "label": "not loaded", "cloud_error": ""}
        engine = transcriber.engine()
        return {"engine": engine, "label": ENGINE_LABELS[engine],
                "cloud_error": transcriber.cloud_error}

    @app.post("/api/quit")
    def quit_app(who: Client = Depends(laptop_only)):
        """The Quit button in Settings: stop the whole app, as Control+C does."""
        if core.quit is None:
            raise HTTPException(409, "The app was not started in a way that can be stopped from here.")
        core.log.add("quit", {}, "done", "stopped from Settings", device=who.device)
        core.events.publish("quit")
        # A short wait, so this answer and the event reach the page first.
        timer = threading.Timer(0.4, core.quit)
        timer.daemon = True
        timer.start()
        return {"ok": True}

    @app.get("/api/system")
    def system(who: Client = Depends(client)):
        battery = psutil.sensors_battery()
        return {
            "time": time.time(),
            "cpu": round(psutil.cpu_percent(interval=None)),
            "memory": round(psutil.virtual_memory().percent),
            "battery": None if battery is None else {
                "percent": round(battery.percent), "charging": bool(battery.power_plugged)},
            "online": is_online(),
            # The laptop's time zone (seconds east of UTC), so a phone can show the laptop's time.
            "zone": time.localtime().tm_gmtoff,
            "mode": core.settings.effective_mode,
            "last_provider": core.router.last_used,
        }

    # --- commands ----------------------------------------------------------------------

    @app.post("/api/command")
    def command(body: CommandBody, who: Client = Depends(client)):
        """A typed command."""
        text = body.text.strip()[:1000]
        if not text:
            raise HTTPException(400, "Type a command first.")
        if language.is_stop_command(text, core.settings.name) and core.brain.pending() is None:
            # "stop", "chup", "bas": silence the reply that is being spoken.
            stop_all(who.device)
            core.events.publish("stopped", device=who.device)
            return {"text": "", "stopped": True}
        core.events.publish("heard", text=text, device=who.device)
        reply = responder.respond(text, Source(device=who.device, local=who.local),
                                  play_for(who, body.speak))
        return reply.public() if reply else {"text": ""}

    @app.post("/api/audio")
    async def audio(request: Request, who: Client = Depends(client)):
        """A spoken command recorded in the browser (phone, or laptop without a mic loop)."""
        data = await request.body()
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(400, "The recording is empty or too long.")
        return await run_in_threadpool(handle_audio, who, data)

    def handle_audio(who: Client, data: bytes) -> dict:
        from .. import understand
        from ..audio.io import decode

        if runtime is None or runtime.transcriber is None:
            raise HTTPException(503, "Speech to text is still loading. Try again in a moment.")
        started = time.time()
        try:
            samples = decode(data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        allowed, score = core.security.voice_allowed(samples, who.device)
        if not allowed:
            locked = core.security.pin_needed(who.device)
            core.log.add("voice_check", {"score": round(score, 2)}, "blocked",
                         "three failed voice checks: PIN needed" if locked
                         else "voice not recognised", device=who.device)
            core.intruders.alert("voice", who.device, score, samples, take_photo=who.local)
            core.events.publish("rejected", score=round(score, 2), device=who.device,
                                pin_needed=locked)
            key = "voice_locked" if locked else "not_verified"
            return {"rejected": True, "heard": "", "pin_needed": locked,
                    "text": prompts.phrase(core.reply_lang(who.device), key)}
        try:
            heard = runtime.transcriber.transcribe(samples, understand.hint_words(core),
                                                   likely=core.reply_lang(who.device))
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        text = heard[0]
        if not text:
            return {"heard": "", "text": ""}
        stt = heard.public() if hasattr(heard, "public") else None
        core.events.publish("heard", text=text, device=who.device, stt=stt)
        timing = {"speech_to_text": round(time.time() - started, 2)}
        reply = responder.respond(text, Source(device=who.device, local=who.local, heard=stt),
                                  play_for(who), timing, started)
        return {"heard": text, **(reply.public() if reply else {"text": ""})}

    @app.post("/api/talk")
    def talk(who: Client = Depends(laptop_only)):
        """Push-to-talk using the laptop microphone."""
        if runtime is None or runtime.loop is None:
            raise HTTPException(409, "The laptop microphone is not running.")
        runtime.loop.push_to_talk()
        return {"ok": True}

    def stop_all(device: str = "") -> None:
        if runtime is not None and runtime.loop is not None:
            runtime.loop.stop_speaking()
        responder.stop()
        talk = hub.talks.get(device)
        if talk is not None:
            talk.stop_reply()             # the spoken conversation of the device that asked

    @app.post("/api/stop")
    def stop(who: Client = Depends(client)):
        stop_all(who.device)
        return {"ok": True}

    @app.post("/api/confirm")
    def confirm(body: ConfirmBody, who: Client = Depends(client)):
        """Answer a waiting "yes or no" question with a button."""
        reply = responder.respond("yes" if body.yes else "no",
                                  Source(device=who.device, local=who.local), play_for(who))
        return reply.public() if reply else {"text": ""}

    @app.post("/api/vision")
    async def vision(image: UploadFile = File(...), question: str = Form(""),
                     mode: str = Form("describe"), who: Client = Depends(client)):
        """A photo from the Camera screen, with a question about it."""
        data = await image.read()
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(400, "The photo is empty or too large.")
        return await run_in_threadpool(handle_vision, who, data, question[:500], mode)

    def handle_vision(who: Client, data: bytes, question: str, mode: str) -> dict:
        from ..actions.registry import ActionError
        from ..vision import MODES, answer_lang, ask_about_image, prepare_image

        if mode not in MODES:
            raise HTTPException(400, "Unknown camera mode.")
        try:
            jpeg = prepare_image(data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        source = Source(device=who.device, local=who.local)
        play = play_for(who)
        speech = None
        if play and responder.speaker and not core.settings.get("silent_mode"):
            from ..audio.tts import SpeechQueue

            speech = SpeechQueue(responder.speaker, play)
        action_name = {"describe": "camera_describe", "read": "camera_read_text",
                       "identify": "camera_identify"}.get(mode, "screen_explain")
        lang = answer_lang(core, question, who.device)
        if question.strip():
            core.last_lang[who.device] = language.detect(question)
        core.set_state("thinking", who.device)
        try:
            answer = ask_about_image(core, jpeg, question, mode, source, lang=lang)
            if speech:
                # The voice follows the letters: a Devanagari answer gets the Hindi voice.
                splitter = language.SentenceSplitter(speech.say)
                splitter.feed(answer)
                splitter.flush()
        except ActionError as exc:
            core.log.add(action_name, {"question": question}, "failed", str(exc),
                         device=who.device)
            raise HTTPException(503, str(exc)) from exc
        finally:
            if speech:
                speech.close()
            core.set_state("idle", who.device)
        provider = core.router.last_used
        # The question first, then what was done for it: Activity shows them on one sheet.
        core.memory.add_turn("user", question or f"(photo: {mode})", device=who.device)
        core.log.add(action_name, {"question": question}, "done", "answered from a photo",
                     provider, who.device)
        core.memory.add_turn("assistant", answer, provider, who.device)
        return {"text": answer, "provider": provider, "lang": lang}

    # --- activity, settings, actions --------------------------------------------------------

    @app.get("/api/activity")
    def activity(who: Client = Depends(client)):
        names = {"laptop": "Laptop", **{d["id"]: d["name"] for d in core.security.devices.list()}}
        return {"turns": core.memory.recent_turns(80), "actions": core.log.recent(150),
                "devices": names}

    @app.get("/api/board")
    def board(who: Client = Depends(client)):
        """What the room shows from real data: the notes on the pinboard, the weather in the window."""
        return {**core.room.notes(), "weather": core.room.weather()}

    @app.get("/api/settings")
    def get_settings(who: Client = Depends(client)):
        from ..settings import CHOICES

        return {"settings": core.settings.all(),
                "choices": {key: sorted(values) for key, values in CHOICES.items()}}

    @app.put("/api/settings")
    def put_settings(body: dict, who: Client = Depends(client)):
        for key in body:
            if not who.local and key not in PHONE_SETTINGS:
                raise HTTPException(403, f"'{key}' can only be changed on the laptop.")
        try:
            clean = {key: core.settings.check(key, value) for key, value in body.items()}
        except SettingsError as exc:
            raise HTTPException(400, str(exc)) from exc
        wake = runtime.wake if runtime is not None else None
        if clean.get("wake_sounds_like") and wake is not None:
            # The "sounds like" spelling only helps if the wake model knows its words.
            strange = wake.check_words(clean["wake_sounds_like"])
            if strange:
                raise HTTPException(400, "The wake model does not know: " + ", ".join(strange)
                                    + ". Use common English words, for example: saw tea.")
        for key, value in clean.items():
            core.settings.set(key, value)
        unknown: list[str] = []
        if ("assistant_name" in clean or "wake_sounds_like" in clean) and runtime is not None:
            unknown = runtime.rename(core.settings.name)
        if "ai_mode" in clean or "private_mode" in clean:
            core.router.clear_cooldowns()
        if "mic_muted" in clean and runtime is not None and hasattr(runtime, "set_muted"):
            runtime.set_muted(clean["mic_muted"])
        if runtime is not None and {"echo_cancellation", "noise_suppression",
                                    "auto_gain"} & set(clean):
            runtime.apply_audio_settings()
        publish_settings(core)
        return {"settings": core.settings.all(), "wake_unknown_words": unknown,
                "wake": runtime.wake_status() if runtime is not None else None}

    @app.post("/api/mic/mute")
    def mic_mute(body: dict, who: Client = Depends(laptop_only)):
        """Mute or unmute the laptop microphone (the same as the hotkey)."""
        wanted = bool(body.get("muted"))
        if runtime is not None and hasattr(runtime, "set_muted"):
            runtime.set_muted(wanted)
        else:
            core.settings.set("mic_muted", wanted)
            publish_settings(core)
        return {"muted": wanted}

    @app.get("/api/health")
    def health_status(who: Client = Depends(client)):
        from .. import health

        return {"items": health.status(core, runtime),
                "hotkey": {"label": "Control+Option+M",
                           "ready": bool(runtime and getattr(runtime, "hotkey", None)
                                         and runtime.hotkey.ready)}}

    @app.post("/api/health/test")
    def health_test(body: dict, who: Client = Depends(laptop_only)):
        """Really try one part: the microphone, the camera, the internet or an AI service."""
        from .. import health

        try:
            return health.test(core, runtime, str(body.get("part", "")))
        except KeyError as exc:
            raise HTTPException(400, "There is no such part to test.") from exc

    @app.post("/api/mic/meter")
    def mic_meter(body: dict, who: Client = Depends(laptop_only)):
        """Show the live microphone level in Settings for the next seconds."""
        if runtime is None or runtime.loop is None:
            raise HTTPException(409, "The laptop microphone is not running.")
        seconds = min(60.0, max(0.0, float(body.get("seconds", 20))))
        runtime.loop.meter_until = time.time() + seconds
        return {"seconds": seconds}

    # --- the wake word: status, test and training -------------------------------------------

    wake_samples: list[dict] = []     # recordings made for "Train my wake word"
    WAKE_SAMPLES_NEEDED = 10

    def wake_parts():
        """The wake listener and the microphone loop, or an error the app can show."""
        if runtime is None or runtime.wake is None or not runtime.wake.ready():
            raise HTTPException(503, "The wake listener is not ready. Run: python -m assistant setup")
        if runtime.loop is None:
            raise HTTPException(409, "The laptop microphone is not running.")
        return runtime.wake, runtime.loop

    @app.get("/api/wake")
    def wake_info(who: Client = Depends(client)):
        status = runtime.wake_status() if runtime is not None else {"ready": False}
        return {**status, "name": core.settings.name,
                "sounds_like": core.settings.get("wake_sounds_like"),
                "threshold": core.settings.get("wake_threshold"),
                "sensitivity": core.settings.get("wake_sensitivity"),
                "stats": core.wake_log.stats(),
                "recent": [{"ts": row["ts"], "heard": row["heard"], "score": row["score"],
                            "decision": row["decision"], "checked": row["checked"],
                            "outcome": row["outcome"]} for row in core.wake_log.recent(20)],
                "training": {"count": len(wake_samples), "needed": WAKE_SAMPLES_NEEDED}}

    @app.post("/api/wake/test")
    def wake_test(body: dict, who: Client = Depends(laptop_only)):
        """For the next seconds, show what the wake listener hears instead of waking up."""
        _wake, loop = wake_parts()
        seconds = min(60.0, max(0.0, float(body.get("seconds", 20))))
        loop.wake_test_until = time.time() + seconds
        return {"seconds": seconds}

    @app.post("/api/wake/train")
    def wake_train(who: Client = Depends(laptop_only)):
        """Record the user saying the wake phrase once. Ten of these set the level."""
        from ..audio.wake import threshold_from_samples

        wake, loop = wake_parts()
        try:
            clip = loop.capture(2.5)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        if float(abs(clip).max()) < 0.01:
            raise HTTPException(400, "I could not hear you. Speak a little louder and try again.")
        result = wake.score_clip(clip)
        if wake.needs_check or result["score"] == 0:
            # The spotter cannot hear this name by itself: see what the speech model hears.
            checked = runtime.wake_check(clip) if wake.verifier is not None else ""
            from ..audio.wake import said_name

            result["checked"] = checked
            result["by_speech_model"] = said_name(checked, core.settings.name,
                                                  str(core.settings.get("wake_sounds_like")))
        wake_samples.append(result)
        answer = {"count": len(wake_samples), "needed": WAKE_SAMPLES_NEEDED, **result}
        if len(wake_samples) < WAKE_SAMPLES_NEEDED:
            return answer
        scores = [sample["score"] for sample in wake_samples]
        threshold, missed = threshold_from_samples(scores)
        rescued = sum(1 for s in wake_samples if s["score"] == 0 and s.get("by_speech_model"))
        wake_samples.clear()
        core.settings.set("wake_threshold", threshold)
        core.settings.set("wake_sensitivity", 0.5)
        core.log.add("wake_training", {"threshold": threshold, "not_heard": missed}, "done",
                     "wake level set from ten recordings", device=who.device)
        if missed - rescued >= 4:
            advice = ("The wake listener did not hear the name in several recordings. Try a "
                      "\"sounds like\" spelling, or a name made of common English words.")
        elif missed:
            advice = ("The keyword spotter missed some recordings, but the second check with "
                      "the speech model heard them. Waking will work, a little slower.")
        else:
            advice = "The wake listener heard you every time."
        return {**answer, "done": True, "threshold": threshold, "not_heard": missed,
                "advice": advice, "settings": core.settings.all()}

    @app.delete("/api/wake/train")
    def wake_train_reset(who: Client = Depends(laptop_only)):
        wake_samples.clear()
        return {"ok": True}

    @app.get("/api/routines")
    def routines(who: Client = Depends(client)):
        return [{"id": r["id"], "name": r["name"], "steps": r["steps"]}
                for r in core.routines.all()]

    @app.post("/api/routines")
    def save_routine(body: dict, who: Client = Depends(laptop_only)):
        """Make or change a routine. Every step is checked like a spoken command would be."""
        from ..routines import RoutineError

        try:
            saved = core.routines.save(body.get("name", ""), body.get("steps"))
        except RoutineError as exc:
            raise HTTPException(400, str(exc)) from exc
        core.log.add("routine_saved", {"name": saved["name"], "steps": len(saved["steps"])},
                     "done", "routine saved in Settings", device=who.device)
        return saved

    @app.delete("/api/routines/{routine_id}")
    def delete_routine(routine_id: int, who: Client = Depends(laptop_only)):
        core.routines.delete(routine_id)
        return {"ok": True}

    @app.get("/api/corrections")
    def corrections(who: Client = Depends(client)):
        """What the user taught with "no, I meant ..."."""
        return [{"id": row["id"], "heard": row["heard"], "meant": row["meant"],
                 "kind": row["kind"], "ts": row["ts"]} for row in core.corrections.all()]

    @app.delete("/api/corrections/{correction_id}")
    def forget_correction(correction_id: int, who: Client = Depends(laptop_only)):
        core.corrections.remove(correction_id)
        return {"ok": True}

    @app.get("/api/actions")
    def actions(who: Client = Depends(client)):
        disabled = set(core.settings.get("disabled_actions"))
        return [
            {"name": act.name, "group": act.group, "description": act.description,
             "enabled": act.name not in disabled,
             # The inputs, so the routine editor in Settings can ask for them.
             "inputs": [{"name": name, "type": spec.get("type", "string"),
                         "choices": spec.get("enum"), "required": name in act.required,
                         "minimum": spec.get("minimum"), "maximum": spec.get("maximum")}
                        for name, spec in act.params.items() if not name.startswith("_")],
             "in_routines": act.name not in NOT_IN_ROUTINES,
             "asks": ("for deleting" if callable(act.confirm) else "always" if act.confirm
                      else "with free models" if act.confirm_free else "never")}
            for act in REGISTRY.values()
        ]

    @app.get("/api/screenshots/{name}")
    def screenshot_file(name: str, who: Client = Depends(client)):
        folder = (data_dir() / "screenshots").resolve()
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise HTTPException(404, "No such screenshot.")
        return FileResponse(path)

    # --- security: PIN -----------------------------------------------------------------------

    @app.post("/api/security/pin")
    def set_pin(body: PinBody, who: Client = Depends(laptop_only)):
        security = core.security
        if security.has_pin():
            ok, message = security.try_pin(body.current, who.device)
            if not ok:
                raise HTTPException(403, message if body.current else "Type the current PIN too.")
        try:
            security.set_pin(body.pin)
        except SecurityError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/security/unlock")
    def unlock(body: PinBody, who: Client = Depends(client)):
        ok, message = core.security.try_pin(body.pin, who.device)
        return {"ok": ok, "message": message}

    @app.post("/api/security/lock")
    def lock(who: Client = Depends(client)):
        core.security.lock(who.device)
        return {"ok": True}

    # --- security: voice and face enrolment (laptop only) ----------------------------------------

    def record_voice(seconds: float):
        """Record the user's voice for the voice lock.

        The clip comes through the same microphone path as real commands
        (with the same cleaning), so samples and commands sound alike to the
        speaker model.
        """
        from ..audio.io import loudness, record_clip

        if core.security.voice is None:
            raise HTTPException(503, "The voice lock is not ready. Run: python -m assistant setup")
        try:
            if runtime is not None and runtime.loop is not None:
                clip = runtime.loop.capture(seconds)
            else:
                clip = record_clip(seconds)
        except Exception as exc:
            raise HTTPException(503, f"The microphone could not be used: {exc}") from exc
        if loudness((clip * 32768).astype("int16")) < 150:
            raise HTTPException(400, "I could not hear you. Speak a little louder and try again.")
        return clip

    @app.post("/api/security/voice/sample")
    def voice_sample(who: Client = Depends(laptop_only)):
        """Record one of the first five sample sentences."""
        voice_samples.append(record_voice(4.0))
        return {"count": len(voice_samples), "needed": VOICE_SAMPLES_NEEDED}

    @app.post("/api/security/voice/add")
    def voice_add(who: Client = Depends(laptop_only)):
        """Add one more sample to a saved voice print (up to 15)."""
        voice = core.security.voice
        if voice is None or not voice.enrolled():
            raise HTTPException(409, "Record the first five samples before adding more.")
        clip = record_voice(4.0)
        try:
            count = voice.add_sample(clip)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        core.log.add("voice_enrolment", {"samples": count}, "done", "voice sample added",
                     device=who.device)
        return {"count": count, **core.security.status(who.device)}

    @app.post("/api/security/voice/test")
    def voice_test(who: Client = Depends(laptop_only)):
        """Say something and see the match score. Nothing is saved or counted."""
        voice = core.security.voice
        if voice is None or not voice.enrolled():
            raise HTTPException(409, "No voice print is saved yet.")
        score = round(float(voice.score(record_voice(3.0))), 2)
        threshold = float(core.settings.get("voice_threshold"))
        return {"score": score, "threshold": threshold, "passed": score >= threshold}

    @app.post("/api/security/voice/finish")
    def voice_finish(who: Client = Depends(laptop_only)):
        if len(voice_samples) < VOICE_SAMPLES_NEEDED:
            raise HTTPException(400, f"Record {VOICE_SAMPLES_NEEDED} samples first.")
        core.security.voice.enroll(list(voice_samples))
        voice_samples.clear()
        core.log.add("voice_enrolment", {}, "done", "voice print saved", device=who.device)
        return {"ok": True, **core.security.status()}

    @app.delete("/api/security/voice")
    def voice_clear(who: Client = Depends(laptop_only)):
        voice_samples.clear()
        if core.security.voice is not None:
            core.security.voice.clear()
        return {"ok": True, **core.security.status()}

    @app.post("/api/security/face/sample")
    def face_sample(who: Client = Depends(laptop_only)):
        """Take one photo with the laptop camera and save the face in it."""
        from ..actions.registry import ActionError

        if core.security.face is None:
            raise HTTPException(503, "Face unlock is not ready. Run: python -m assistant setup")
        try:
            count = core.security.face.add_sample()
        except (ActionError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"count": count, "needed": FACE_SAMPLES_NEEDED, **core.security.status()}

    @app.delete("/api/security/face")
    def face_clear(who: Client = Depends(laptop_only)):
        if core.security.face is not None:
            core.security.face.clear()
        return {"ok": True, **core.security.status()}

    # --- security: intruder alerts ---------------------------------------------------------------

    @app.get("/api/security/intruders")
    def intruder_list(who: Client = Depends(client)):
        names = {"laptop": "Laptop", **{d["id"]: d["name"] for d in core.security.devices.list()}}
        return {"enabled": core.intruders.enabled(), "alerts": [
            {"id": row["id"], "ts": row["ts"], "kind": row["kind"],
             "from": names.get(row["device"], row["device"]), "score": row["score"],
             "photo": bool(row["has_photo"]), "sound": bool(row["has_audio"])}
            for row in core.intruders.recent()]}

    @app.get("/api/security/intruders/{alert_id}/{part}")
    def intruder_file(alert_id: int, part: str, who: Client = Depends(client)):
        from fastapi.responses import Response

        if part == "photo":
            data, kind = core.intruders.photo(alert_id), "image/jpeg"
        elif part == "sound":
            data, kind = core.intruders.sound(alert_id), "audio/wav"
        else:
            raise HTTPException(404, "No such file.")
        if not data:
            raise HTTPException(404, "Nothing was kept for this alert.")
        return Response(content=data, media_type=kind)

    @app.delete("/api/security/intruders")
    def intruder_clear(who: Client = Depends(laptop_only)):
        core.intruders.clear()
        return {"ok": True}

    # --- security: phones -------------------------------------------------------------------------

    @app.get("/api/security/devices")
    def devices(who: Client = Depends(client)):
        online = hub.devices_online()
        return {
            "devices": [{**d, "online": d["id"] in online} for d in core.security.devices.list()],
            "addresses": net.lan_addresses(),
            "phone_port": phone_port(),
            "phone_access": core.settings.get("phone_access"),
        }

    @app.post("/api/security/devices")
    def pair_device(body: DeviceBody, who: Client = Depends(laptop_only)):
        """Pair a phone. The link and QR code hold its token and are shown once."""
        import segno

        # A fixed address from .env (for example a Tailscale name) comes first.
        bases = [env("ASSISTANT_PHONE_URL").rstrip("/")] if env("ASSISTANT_PHONE_URL") else []
        bases += [f"https://{address}:{phone_port()}" for address in net.lan_addresses()]
        if not bases:
            raise HTTPException(409, "The laptop is not on a network.")
        device_id, token = core.security.devices.pair(body.name)
        links = [f"{base}/#token={token}" for base in bases]
        # The picture has no fixed size (only a viewBox), so the page can scale it
        # to any screen without cutting it off. Four white squares of border all
        # round are part of the QR standard: cameras need them.
        qr = segno.make(links[0], error="m").svg_inline(omitsize=True, border=4,
                                                        dark="#0b1016", light="#ffffff")
        core.log.add("pair_device", {"name": body.name}, "done", "phone paired",
                     device=who.device)
        return {"id": device_id, "name": body.name, "links": links, "qr": qr, "code": token}

    @app.delete("/api/security/devices/{device_id}")
    def remove_device(device_id: str, who: Client = Depends(laptop_only)):
        core.security.devices.revoke(device_id)
        hub.kick(device_id)
        return {"ok": True}

    # --- the live connection ----------------------------------------------------------------------

    @app.websocket("/ws")
    async def live(socket: WebSocket):
        host = socket.client.host if socket.client else ""
        host_header = socket.headers.get("host", "")
        origin = socket.headers.get("origin")
        if (not net.client_allowed(host) or not net.host_header_allowed(host_header)
                or (origin and urlparse(origin).netloc != host_header)):
            await socket.close(code=4403)
            return
        await socket.accept()
        try:
            # The first message must carry the device token.
            hello = await asyncio.wait_for(socket.receive_json(), timeout=8)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            await socket.close(code=4401)
            return
        device = core.security.devices.check(str(hello.get("token", "")))
        if device is None:
            await socket.close(code=4401)
            return
        local = device["id"] == "laptop" and is_local(socket.headers, host)
        connection = Connection(device["id"], local, socket, asyncio.get_running_loop())
        hub.add(connection)
        pump = asyncio.create_task(connection.pump())
        connection.push({"type": "hello", "device": device["id"],
                         "state": core.state_of(device["id"])})
        talk = None

        def start_talk():
            """This app wants a spoken conversation: give it a voice loop of its own."""
            from .talk import Talk

            old = hub.talks.pop(device["id"], None)
            if old is not None:
                old.close()               # one conversation per device
            new = Talk(core, runtime, connection.push, device["id"], local)
            hub.talks[device["id"]] = new
            return new

        try:
            while True:
                message = await socket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                sound = message.get("bytes")
                if sound is not None:
                    # Microphone sound from the app, during a conversation.
                    if talk is not None and talk.on:
                        talk.mic.feed(sound)
                    continue
                text = message.get("text") or ""
                if not text.startswith("{"):
                    continue                     # a keep-alive ping
                try:
                    note = json.loads(text)
                except ValueError:
                    continue
                kind = note.get("type") if isinstance(note, dict) else None
                if kind == "talk" and note.get("on"):
                    if local and runtime is not None and runtime.loop is not None:
                        runtime.loop.push_to_talk()      # the laptop's own microphone listens
                    elif runtime is None or runtime.transcriber is None:
                        connection.push({"type": "error", "message":
                                         "Speech to text is still loading. Try again in a moment."})
                        connection.push({"type": "conversation", "on": False,
                                         "device": device["id"]})
                    else:
                        if talk is None or hub.talks.get(device["id"]) is not talk:
                            talk = await run_in_threadpool(start_talk)
                        talk.begin()
                elif kind == "talk" and talk is not None:
                    talk.end()
                elif kind == "played" and talk is not None:
                    talk.speaker.heard(note.get("count"))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.remove(connection)
            pump.cancel()
            if talk is not None:
                if hub.talks.get(device["id"]) is talk:
                    hub.talks.pop(device["id"], None)
                await run_in_threadpool(talk.close)

    # The app itself (HTML, CSS, JavaScript). It holds no data, so it needs no token.
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app
