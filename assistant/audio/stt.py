"""Speech to text.

Two engines:

- Groq's hosted Whisper "large" model, used when the laptop is online and the
  AI mode allows free cloud services. It is the more accurate one, above all
  for Hindi and Hinglish, and it answers in well under a second.
- Whisper "small" with faster-whisper, running on the laptop. It is used in
  private mode, in "Offline only" and "Paid only" mode, with no internet,
  with no Groq key, and whenever the cloud call fails or is slow.

The local model's own language guess is unreliable on short commands, and
Hinglish makes it worse. So the sound is encoded once and then written out
twice, as English and as Hindi, and the version the model is more sure about
is kept. When the guess is very clear, only that one language is written out.

Both engines are given a list of words to expect (the assistant's name, app
names, contacts, the user's own word list), which helps with names.
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from . import models
from .io import SAMPLE_RATE, to_wav

# Languages close to Hindi. If the model hears one of these, treat it as Hindi.
HINDI_FAMILY = ("hi", "ur", "mr", "ne", "pa", "gu", "bn", "sd")
HINDI_NAMES = ("hindi", "urdu", "marathi", "nepali", "punjabi", "gujarati", "bengali", "sindhi")

# Whisper sometimes "hears" these in silence. They are never real commands.
HALLUCINATIONS = {"thank you", "thanks for watching", "you", "bye", "thank you very much",
                  "subscribe", "धन्यवाद", "thanks", "thank you for watching", "gracias",
                  "thank you for watching!", "please subscribe", "thanks for watching!",
                  "the end", "so", "okay", "शुक्रिया", "देखने के लिए धन्यवाद"}
QUIET = 0.004          # a clip that never gets louder than this holds no speech
UNSURE = 0.62          # below this, the cloud engine is asked a second time, as Hindi

CLOUD = "groq"
LOCAL = "local"
ENGINE_LABELS = {CLOUD: "Groq Whisper large", LOCAL: "Whisper small on this laptop"}
CLOUD_REST_SECONDS = 60       # after a failed cloud call, use the laptop for a while


class Transcript(tuple):
    """The result of speech to text. Unpacks as (text, language).

    engine:      "groq" or "local"
    confidence:  0 to 1, how sure the model was
    seconds:     how long the transcription took
    """

    def __new__(cls, text: str, language: str, engine: str = LOCAL, confidence: float = 1.0,
                seconds: float = 0.0, fell_back: str = ""):
        self = super().__new__(cls, (text, language))
        self.text, self.language = text, language
        self.engine, self.confidence, self.seconds = engine, confidence, seconds
        self.fell_back = fell_back        # why the cloud was not used, if it was tried
        return self

    def public(self) -> dict:
        return {"engine": self.engine, "engine_label": ENGINE_LABELS.get(self.engine, self.engine),
                "confidence": round(self.confidence, 2), "seconds": round(self.seconds, 2)}


class Transcriber:
    def __init__(self, recommended: dict, settings=None, groq=None, allow_cloud=None):
        self._rec = recommended
        self._settings = settings
        self._groq = groq
        self._allow_cloud = allow_cloud or (lambda: False)
        self._model = None
        self._tokenizers: dict = {}
        self._lock = threading.Lock()
        self._cpu_only = False    # set when the GPU turned out not to work
        self._cloud_rest_until = 0.0
        self.cloud_error = ""     # the last reason the cloud engine failed
        self.custom = False       # True when a converted Hinglish model is in use

    def load(self) -> None:
        from faster_whisper import WhisperModel
        from faster_whisper.tokenizer import Tokenizer

        size = (self._settings.get("stt_model") if self._settings else "") or self._rec["stt_model"]
        source = size
        if models.hinglish_dir().exists():
            source, self.custom = str(models.hinglish_dir()), True
        device = "cpu" if self._cpu_only else self._rec["stt_device"]
        try:
            model = WhisperModel(source, device=device, compute_type=self._rec["stt_compute"],
                                 download_root=str(models.whisper_dir()))
        except Exception:
            if device == "cpu":
                raise
            # The GPU could not be used on this machine: run on the CPU instead.
            self._cpu_only = True
            model = WhisperModel(source, device="cpu", compute_type="int8",
                                 download_root=str(models.whisper_dir()))
        self._tokenizers = {
            lang: Tokenizer(model.hf_tokenizer, True, task="transcribe", language=lang)
            for lang in ("en", "hi")
        }
        self._model = model
        # The first run is slow while the GPU gets ready. Do it now, on a
        # second of quiet, so the user's first command is not the slow one.
        try:
            self._transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), "")
        except RuntimeError:
            pass

    def ready(self) -> bool:
        return self._model is not None

    # --- which engine ---------------------------------------------------------------

    def cloud_available(self) -> bool:
        """True when the next command would go to Groq's Whisper."""
        if self._groq is None or not self._groq.configured():
            return False
        if self._settings is not None and not self._settings.get("cloud_stt"):
            return False
        return bool(self._allow_cloud()) and time.time() >= self._cloud_rest_until

    def engine(self) -> str:
        return CLOUD if self.cloud_available() else LOCAL

    # --- speech to text ----------------------------------------------------------------

    def transcribe(self, audio: np.ndarray, hint_words: str = "",
                   language: str | None = None, local_only: bool = False,
                   likely: str | None = None) -> Transcript:
        """Turn 16 kHz float samples into text.

        language:    "en" or "hi" to skip the language guess
        local_only:  never send this sound to the cloud (the wake check uses this)
        likely:      the language of the user's last command ("en" or "hi")
        """
        started = time.time()
        if len(audio) < SAMPLE_RATE * 0.25 or float(np.abs(audio).max()) < QUIET:
            return Transcript("", "en")       # Whisper invents words for silence
        fell_back = ""
        if not local_only and self.cloud_available():
            try:
                return self._cloud(audio, hint_words, language, started, likely)
            except Exception as exc:
                # Any cloud problem: rest it for a minute and use the laptop.
                self.cloud_error = fell_back = str(exc)[:160]
                self._cloud_rest_until = time.time() + CLOUD_REST_SECONDS
        if self._model is None:
            raise RuntimeError("The speech model is not loaded. Run: python -m assistant setup")

        try:
            text, lang, confidence = self._transcribe(audio, hint_words, language)
        except RuntimeError:
            if self._cpu_only or self._rec["stt_device"] == "cpu":
                raise
            # The GPU failed in the middle of work: switch to the CPU for good.
            self._cpu_only = True
            self.load()
            text, lang, confidence = self._transcribe(audio, hint_words, language)
        return Transcript(text, lang, LOCAL, confidence, time.time() - started, fell_back)

    def _languages_to_try(self, encoded) -> list[str]:
        choice = self._settings.get("language") if self._settings else "auto"
        if choice in ("en", "hi"):
            return [choice]
        if self.custom:
            return ["hi"]
        probs = {token.strip("<|>"): prob
                 for token, prob in self._model.model.detect_language(encoded)[0]}
        english = probs.get("en", 0.0)
        hindi = sum(probs.get(code, 0.0) for code in HINDI_FAMILY)
        if english >= 0.95:
            return ["en"]
        if hindi >= 0.9:
            return ["hi"]
        return ["en", "hi"]

    def _transcribe(self, audio: np.ndarray, hint_words: str,
                    language: str | None = None) -> tuple[str, str, float]:
        """The local model. Returns (text, language, confidence)."""
        from faster_whisper.audio import pad_or_trim

        with self._lock:
            features = pad_or_trim(self._model.feature_extractor(audio))[None]
            encoded = self._model.encode(features)
            best_text, best_lang, best_score = "", "en", float("-inf")
            for lang in ([language] if language else self._languages_to_try(encoded)):
                tokenizer = self._tokenizers[lang]
                prompt = list(tokenizer.sot_sequence) + [tokenizer.no_timestamps]
                if hint_words:
                    # Expected words (app names, contacts, the city) help with spelling.
                    hint = tokenizer.encode(" " + hint_words.strip())[-120:]
                    prompt = [tokenizer.sot_prev, *hint, *prompt]
                result = self._model.model.generate(
                    encoded, [prompt], beam_size=1, max_length=len(prompt) + 160,
                    return_scores=True, return_no_speech_prob=True,
                    suppress_blank=True, repetition_penalty=1.1)[0]
                score = result.scores[0]
                if result.no_speech_prob > 0.6 and score < -1.0:
                    continue      # the model thinks nobody spoke
                if score > best_score:
                    text = tokenizer.decode(result.sequences_ids[0]).strip()
                    best_text, best_lang, best_score = text, lang, score

        confidence = math.exp(min(0.0, best_score)) if best_score > float("-inf") else 0.0
        if _hallucinated(best_text):
            return "", best_lang, 0.0
        return best_text, best_lang, round(confidence, 3)

    def _cloud(self, audio: np.ndarray, hint_words: str, language: str | None,
               started: float, likely: str | None = None) -> Transcript:
        """Groq's hosted Whisper large.

        Whisper often takes Hinglish for Urdu or Persian and writes it in the
        wrong letters. Telling it "Hindi" fixes that, and it still writes plain
        English correctly (checked on this laptop). So "Hindi" is given when
        the user's last command was Hindi, and asked for again whenever the
        first answer comes back in a language that is neither English nor Hindi.
        """
        choice = language or (self._settings.get("language") if self._settings else "auto")
        wanted = choice if choice in ("en", "hi") else ("hi" if likely == "hi" else None)
        wav = to_wav(audio, SAMPLE_RATE)
        heard = self._groq.transcribe(wav, language=wanted, prompt=hint_words)
        if wanted is None:
            known = heard["language"] in ("english", "en", "hindi", "hi")
            if not known or heard["confidence"] < UNSURE:
                # Not English or Hindi, or not sure: listen once more as Hindi and
                # keep whichever version the model is more sure about.
                # (With only the first few hint words: a long list of English
                # names pushes Whisper towards English letters.)
                few = ", ".join(hint_words.split(", ")[:6])
                again = self._groq.transcribe(wav, language="hi", prompt=few)
                if not known or again["confidence"] > heard["confidence"] + 0.05:
                    heard = again
        text = "" if _hallucinated(heard["text"]) else heard["text"]
        lang = "hi" if heard["language"] in HINDI_FAMILY + HINDI_NAMES else "en"
        self.cloud_error = ""
        return Transcript(text, lang, CLOUD, heard["confidence"], time.time() - started)


def _hallucinated(text: str) -> bool:
    return text.lower().strip(" .!?।") in HALLUCINATIONS
