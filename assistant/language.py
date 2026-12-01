"""Small language helpers for English, Hindi and Hinglish."""

from __future__ import annotations

import re

DEVANAGARI = re.compile(r"[ऀ-ॿ]")

# Common Hindi words written in English letters. Two of them in a sentence
# is a good sign that the user is speaking Hinglish.
HINGLISH_WORDS = {
    "hai", "hain", "kya", "kyu", "kyun", "kaise", "kaisa", "kitna", "kitne", "kab", "kahan",
    "karo", "kar", "karna", "kardo", "karde", "dedo", "nahi", "nahin", "haan", "mera",
    "meri", "mujhe", "aap", "khol", "kholo", "batao", "aaj", "kal", "abhi", "ka", "ki",
    "ke", "ko", "aur", "yeh", "woh", "bhi", "toh", "chalu", "chalao", "bajao", "dikhao",
    "dhundho", "dhundo", "likho", "sunao", "bolo", "raha", "rahi", "hoga", "thoda",
    "zyada", "awaaz", "yaad", "dilana", "lagao", "banao", "ruko",
}

# Words that carry no meaning in a yes/no answer.
FILLER_WORDS = {"please", "um", "uh", "oh", "arre", "well", "the", "प्लीज़", "प्लीज"}

SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|\n+")


def detect(text: str) -> str:
    """Return "hi" for Hindi or Hinglish text, otherwise "en"."""
    if DEVANAGARI.search(text):
        return "hi"
    words = re.findall(r"[a-z']+", text.lower())
    hits = sum(1 for word in words if word in HINGLISH_WORDS)
    return "hi" if hits >= 2 or (hits == 1 and len(words) <= 4) else "en"


def voice_lang(text: str) -> str:
    """Which voice should read this text: "hi" if it has Hindi letters."""
    return "hi" if DEVANAGARI.search(text) else "en"


class SentenceSplitter:
    """Collects streamed text and hands out whole sentences.

    The voice starts speaking the first sentence while the rest is still
    being written.
    """

    def __init__(self, on_sentence):
        self._on_sentence = on_sentence
        self._buffer = ""

    def feed(self, piece: str) -> None:
        self._buffer += piece
        while True:
            match = SENTENCE_END.search(self._buffer)
            if not match:
                break
            sentence = self._buffer[:match.start()].strip()
            self._buffer = self._buffer[match.end():]
            if sentence:
                self._on_sentence(sentence)

    def flush(self) -> None:
        sentence = self._buffer.strip()
        self._buffer = ""
        if sentence:
            self._on_sentence(sentence)

    def reset(self) -> None:
        self._buffer = ""


# --- yes / no ------------------------------------------------------------

YES_WORDS = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "do", "go",
    "haan", "han", "ha", "haa", "hanji", "haanji", "ji", "bilkul", "zaroor", "theek", "thik",
    "kar", "karo", "kardo",
    "हाँ", "हां", "हा", "जी", "बिल्कुल", "बिलकुल", "ज़रूर", "जरूर", "ठीक", "यस", "ओके",
    "कर", "करो",
}
NO_WORDS = {
    "no", "nope", "nah", "cancel", "stop", "dont", "don't", "not", "never", "nahi", "nahin",
    "nai", "na", "mat", "ruk", "ruko", "rehne", "rahne",
    "नहीं", "नही", "ना", "मत", "रुको", "रुक", "रहने", "नो", "कैंसिल",
}


def yes_or_no(text: str) -> str:
    """Read a confirmation answer. Returns "yes", "no" or "unclear".

    This is decided here in code, never by the AI. Anything that is not a
    clear yes counts as "no" or "unclear", so a risky action does not run by
    mistake.
    """
    words = [w for w in re.sub(r"[.,!?।\"]+", " ", text.lower()).split()
             if w not in FILLER_WORDS]
    if not words or len(words) > 6:
        return "unclear"
    if any(word in NO_WORDS for word in words):
        return "no"
    if words[0] in YES_WORDS:
        return "yes"
    return "unclear"
