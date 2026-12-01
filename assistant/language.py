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


# --- "stop" and "be quiet" ---------------------------------------------------

# Said alone, these stop the reply that is being spoken. Speech recognition
# writes the Hindi words in several ways, so the common spellings are listed.
STOP_PHRASES = {
    "stop", "stop it", "stop talking", "stop now", "ok stop", "okay stop", "quiet",
    "be quiet", "keep quiet", "shut up", "enough", "thats enough", "that is enough",
    "chup", "choop", "chupp", "chup raho", "chup ho jao", "chup karo", "bas", "bus", "buss",
    "bas karo", "bas kar", "bas bas", "ruk", "ruko", "ruk jao", "ruk ja", "rook jao",
    "ruk jaao", "rukh jao", "ruk jaiye",
    "चुप", "चुप रहो", "चुप हो जाओ", "चुप करो", "बस", "बस करो", "बस बस", "रुक", "रुको",
    "रुक जाओ", "रुक जा", "रुक जाइए", "स्टॉप", "शांत", "शांत रहो",
}
POLITE_WORDS = {"please", "now", "plz", "yaar", "ji", "प्लीज़", "प्लीज", "अब", "ab", "hey", "ok",
                "okay", "arre", "अरे"}


def plain_words(text: str) -> list[str]:
    """Lower-case words with the punctuation removed."""
    text = re.sub(r"['’]", "", text.lower())          # "don't" becomes "dont"
    return re.sub(r"[.,!?।\"]+", " ", text).split()


def is_stop_command(text: str, name: str = "") -> bool:
    """True when the whole sentence only means "stop talking".

    "Stop", "quiet", "chup", "bas" and "ruk jao" count, alone or with the
    assistant's name or a "please". "Stop the timer" does not.
    """
    skip = POLITE_WORDS | set(name.lower().split())
    words = [w for w in plain_words(text) if w not in skip]
    return bool(words) and len(words) <= 4 and " ".join(words) in STOP_PHRASES


# --- silent mode ---------------------------------------------------------------

# The edges are "(?<!\S)" and "(?!\S)" (start or end of a word), because the
# usual "\b" does not understand Hindi vowel signs.
SILENT_ON = re.compile(
    r"(?<!\S)(silent mode|silence mode|quiet mode|text only|mute yourself|go silent|be silent|"
    r"(do not|dont) (talk|speak)|stop speaking to me|"
    r"mat bolo|mat bol|bolna band|bolna mat|awaaz band karo apni|"
    r"मत बोलो|मत बोल|बोलना बंद|बोलना मत|साइलेंट मोड|साइलेंट)(?!\S)")
SILENT_OFF = re.compile(
    r"(?<!\S)(you can (talk|speak)|you may (talk|speak)|(talk|speak) again|start (talking|speaking)|"
    r"unmute yourself|voice (back )?on|(silent|silence|quiet) mode (off|band)|"
    r"bol sakte ho|bol sakti ho|ab bolo|phir se bolo|wapas bolo|bolna shuru|"
    r"बोल सकते हो|बोल सकती हो|अब बोलो|फिर से बोलो|वापस बोलो|बोलना शुरू|साइलेंट मोड (बंद|ऑफ))(?!\S)")
SPEAK_ALONE = {"bolo", "बोलो", "bol", "speak", "talk"}


def silent_request(text: str, silent_now: bool) -> bool | None:
    """Read "don't talk" (True) and "you can talk" (False). None for anything else."""
    words = plain_words(text)
    if not words or len(words) > 8:
        return None
    joined = " ".join(words)
    if SILENT_OFF.search(joined):
        return False
    if SILENT_ON.search(joined):
        return True
    # A bare "bolo" means "speak again" only while the assistant is silent.
    if silent_now and len(words) <= 2 and words[-1] in SPEAK_ALONE:
        return False
    return None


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
