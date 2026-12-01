"""Speech to text with faster-whisper, running on the laptop.

Whisper's own language guess is unreliable on short commands, and Hinglish
makes it worse. So the sound is encoded once and then written out twice, as
English and as Hindi, and the version the model is more sure about is kept.
When the guess is very clear, only that one language is written out.

Groq's free Whisper API is the backup when the local model cannot run. It is
never used in private or offline mode.
"""

from __future__ import annotations

import threading

import numpy as np

from . import models
from .io import SAMPLE_RATE, to_wav

# Languages close to Hindi. If the model hears one of these, treat it as Hindi.
HINDI_FAMILY = ("hi", "ur", "mr", "ne", "pa", "gu", "bn", "sd")

# Whisper sometimes "hears" these in silence. They are never real commands.
HALLUCINATIONS = {"thank you", "thanks for watching", "you", "bye", "thank you very much",
                  "subscribe", "धन्यवाद"}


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

    def transcribe(self, audio: np.ndarray, hint_words: str = "",
                   language: str | None = None) -> tuple[str, str]:
        """Turn 16 kHz float samples into text. Returns (text, language).

        language: "en" or "hi" to skip the language guess (the wake check
        always wants English letters).
        """
        if len(audio) < SAMPLE_RATE * 0.25:
            return "", "en"
        if self._model is None:
            return self._cloud(audio), "en"

        try:
            return self._transcribe(audio, hint_words, language)
        except RuntimeError:
            if self._cpu_only or self._rec["stt_device"] == "cpu":
                raise
            # The GPU failed in the middle of work: switch to the CPU for good.
            self._cpu_only = True
            self.load()
            return self._transcribe(audio, hint_words, language)

    def _transcribe(self, audio: np.ndarray, hint_words: str,
                    language: str | None = None) -> tuple[str, str]:
        from faster_whisper.audio import pad_or_trim

        with self._lock:
            features = pad_or_trim(self._model.feature_extractor(audio))[None]
            encoded = self._model.encode(features)
            best_text, best_lang, best_score = "", "en", float("-inf")
            for lang in ([language] if language else self._languages_to_try(encoded)):
                tokenizer = self._tokenizers[lang]
                prompt = list(tokenizer.sot_sequence) + [tokenizer.no_timestamps]
                if hint_words:
                    # A few expected words (app names, the city) help with spelling.
                    hint = tokenizer.encode(" " + hint_words.strip())[-60:]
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

        if best_text.lower().strip(" .!?।") in HALLUCINATIONS:
            return "", best_lang
        return best_text, best_lang

    def _cloud(self, audio: np.ndarray) -> str:
        if self._groq and self._groq.configured() and self._allow_cloud():
            return self._groq.transcribe(to_wav(audio, SAMPLE_RATE))
        raise RuntimeError("The speech model is not loaded. Run: python -m assistant setup")
