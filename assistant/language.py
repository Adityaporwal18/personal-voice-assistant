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
        self._first = True

    def _out(self, sentence: str) -> None:
        """Hand out one sentence. A long first sentence goes out in two parts.

        The voice needs about a third of a sentence's length to make it. So
        the first sound comes sooner when the first part is short: "Battery
        is at 76 percent," starts playing while "on battery." is being made.
        """
        if self._first:
            self._first = False
            cut = sentence.find(", ", 12)
            if len(sentence) > 34 and 0 < cut < len(sentence) - 8:
                self._on_sentence(sentence[:cut + 1])
                sentence = sentence[cut + 2:]
        self._on_sentence(sentence)

    def feed(self, piece: str) -> None:
        self._buffer += piece
        while True:
            match = SENTENCE_END.search(self._buffer)
            if not match:
                break
            sentence = self._buffer[:match.start()].strip()
            self._buffer = self._buffer[match.end():]
            if sentence:
                self._out(sentence)

    def flush(self) -> None:
        sentence = self._buffer.strip()
        self._buffer = ""
        if sentence:
            self._out(sentence)

    def reset(self) -> None:
        self._buffer = ""
        self._first = True


# --- Hindi letters to English letters -------------------------------------------

_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऋ": "ri", "ऑ": "o", "ऍ": "e"}
_SIGNS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o",
          "ौ": "au", "ृ": "ri", "ॉ": "o", "ॅ": "e"}
_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j",
    "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t",
    "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh",
    "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
}
_OTHER = {"ं": "n", "ँ": "n", "ः": "h", "।": ".", "॥": ".", "़": "", "ऽ": ""}
_DIGITS = {chr(0x966 + n): str(n) for n in range(10)}
_HALANT = "्"


def romanize(text: str) -> str:
    """Write Hindi letters in English letters: "क्रोम खोलो" becomes "krom kholo".

    It is a simple letter-by-letter rule, good enough to compare words. Used
    so that a command means the same whether speech to text wrote it in
    Devanagari or in English letters.
    """
    if not DEVANAGARI.search(text):
        return text
    out: list[str] = []
    length = len(text)
    for index, char in enumerate(text):
        following = text[index + 1] if index + 1 < length else ""
        if char in _CONSONANTS:
            # A dot below (nukta) changes the letter: ज + ़ is "z".
            base = _CONSONANTS.get(char + following, _CONSONANTS[char]) if following == "़" \
                else _CONSONANTS[char]
            out.append(base)
            after = text[index + 2] if following == "़" and index + 2 < length else following
            at_word_end = not after or not ("ऀ" <= after <= "ॿ")
            # Each consonant carries an "a", unless a vowel sign or a halant
            # follows, or the word ends there ("कम" is "kam", not "kama").
            if after not in _SIGNS and after != _HALANT and not at_word_end:
                out.append("a")
        elif char in _SIGNS:
            out.append(_SIGNS[char])
        elif char in _VOWELS:
            out.append(_VOWELS[char])
        elif char in _OTHER:
            out.append(_OTHER[char])
        elif char in _DIGITS:
            out.append(_DIGITS[char])
        elif char != _HALANT:
            out.append(char)
    return "".join(out)


def sound_key(word: str) -> str:
    """A rough "how it sounds" spelling, so "क्रोम", "krom", "crome" and "Chrome" look alike."""
    key = romanize(word).lower()
    key = re.sub(r"[^a-z0-9]", "", key)
    for old, new in (("chr", "kr"), ("ph", "f"), ("ck", "k"), ("qu", "kw"), ("q", "k"),
                     ("x", "ks"), ("z", "j"), ("w", "v"), ("ee", "i"), ("oo", "u"), ("aa", "a"),
                     ("ou", "u"), ("y", "i"), ("ai", "i"), ("th", "t"), ("dh", "d"), ("bh", "b"),
                     ("gh", "g"), ("kh", "k")):
        key = key.replace(old, new)
    key = key.replace("ch", "\x00")                      # keep "ch" as it is
    key = re.sub(r"c(?=[ei])", "s", key).replace("c", "k").replace("\x00", "ch")
    key = re.sub(r"(.)\1+", r"\1", key)                  # "tt" -> "t"
    return key[:1] + re.sub(r"e$", "", key[1:])           # a silent "e" at the end


# --- "done" without doing ------------------------------------------------------------

# How a reply starts when it says an action was carried out. If the AI wrote
# this without calling a tool, nothing really happened.
_CLAIM_EN = re.compile(
    r"^(ok(ay)?|sure|alright|got it|all right|yes|no problem)?[\s,.!-]*("
    r"done\b|all set\b|"
    r"(i|we)('ve| have| just|'m| am)? ?(now |just |already )?(open|clos|set|start|sav|add|creat|"
    r"delet|remov|turn|mut|unmut|lock|tak|took|play|remind|schedul|cancel|remember|not|increas|"
    r"decreas|rais|lower|switch|launch|search|put|made|chang|adjust|quit)(ed|ing|d|e|en)?\b|"
    r"(playing|launching|muting|locking) |"
    r"(timer|alarm|reminder|note|volume|brightness|screenshot) (is )?(now )?(set|started|saved|"
    r"added|created|taken)\b|"
    r"i('ll| will) remember\b|"
    r"(the |your |a )?[a-z ]{0,30}(timer|alarm|reminder|note|volume|brightness|screenshot|app|"
    r"screen|laptop|file|folder|list)( \w+)? (is|has been|was|are|have been) (now )?(set|started|"
    r"saved|created|taken|added|changed|opened|closed|locked|muted|deleted|removed|cancelled|"
    r"open|playing|at \d|up|down)\b|"
    r"(brightness|volume) (up|down|set|is now|to \d)|"
    r"(playing|opened|closed|locked|muted|saved|added|deleted) )", re.IGNORECASE)
_CLAIM_HI = re.compile(
    r"(कर दिया|कर दी|कर दिए|कर दूँगा|खोल दिया|खोल दी|बंद कर दिया|लगा दिया|लगा दी|हो गया|हो गई|"
    r"चला दिया|चला दी|ले लिया|ले ली|जोड़ दिया|हटा दिया|बना दिया|सेट कर|याद रख(ूँ|ूं|ू)?(गा|गी)|"
    r"याद रख लिया|कर रहा हूँ|कर रही हूँ|खोल रहा|खोल रही|चला रहा|चला रही|"
    r"kar diya|kar di\b|khol diya|band kar diya|laga diya|ho gaya|ho gayi|chala diya|le liya|"
    r"jod diya|hata diya|bana diya|set kar diya|yaad rakh(unga|ungi| liya| lunga)|"
    r"kar raha hoon|kar rahi hoon|khol raha|khol rahi)")
# "Opening Chrome", "Setting the timer": a doing-word followed by a name or "the".
# ("Opening hours are nine to five" is not a claim, so this one minds capital letters.)
_CLAIM_DOING = re.compile(
    r"^(Ok(ay)?[,.! ]+|Sure[,.! ]+|Alright[,.! ]+)?(Opening|Closing|Setting|Starting|Saving|"
    r"Adding|Creating|Deleting|Removing|Turning|Taking|Increasing|Decreasing|Switching|"
    r"Searching|Cancelling|Canceling|Adjusting|Changing|Quitting|Lowering|Raising) "
    r"(the |your |a |an |up\b|down\b|it\b|this\b|that\b|now\b|off\b|on\b|[A-Z0-9])")
_NOT_A_CLAIM = re.compile(r"\b(cannot|can't|can not|could not|couldn't|unable|not able|don't|"
                          r"do not|did not|didn't|sorry|नहीं कर|नहीं हो|nahi kar|nahi ho)\b",
                          re.IGNORECASE)


def claims_action(reply: str) -> bool:
    """True when the reply says something was done ("Done.", "I have opened Chrome",
    "क्रोम खोल दिया"). The brain uses this to catch a "done" with no action behind it."""
    first = SENTENCE_END.split(reply.strip(), maxsplit=1)[0][:160]
    if not first or _NOT_A_CLAIM.search(first):
        return False
    return bool(_CLAIM_EN.match(first) or _CLAIM_DOING.match(first) or _CLAIM_HI.search(first))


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


_SOFTER = str.maketrans({"z": "s", "d": "t", "b": "p", "g": "k", "v": "f"})


def _rough_sound(word: str) -> str:
    """A word as it sounds through a bad line: "zdob" and "stop" come out the same."""
    word = re.sub(r"[^a-z]", "", romanize(word).lower())
    word = word.replace("j", "ch").replace("oo", "u").replace("ee", "i").replace("aa", "a")
    return re.sub(r"(.)\1+", r"\1", word.translate(_SOFTER))


def _one_letter_apart(a: str, b: str) -> bool:
    """True when two words differ by at most one letter (changed, added or left out)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    for index in range(len(b)):
        if len(a) == len(b):
            if a[:index] + a[index + 1:] == b[:index] + b[index + 1:]:
                return True
        elif a == b[:index] + b[index + 1:]:
            return True
    return False


_STOP_SOUNDS = {_rough_sound(phrase) for phrase in STOP_PHRASES if " " not in phrase}


def sounds_like_stop(text: str, name: str = "") -> bool:
    """True for a stop command, and for one word that sounds almost like a stop word.

    Only used for a short word said while the assistant is speaking. The
    microphone sound is then mixed with what is left of the assistant's own
    voice, and the speech model often writes "zdob" or "znob" for "stop" and
    "jub" for "chup" (measured). A word of three letters must match exactly;
    a longer one may be one letter off.
    """
    if is_stop_command(text, name):
        return True
    skip = POLITE_WORDS | set(name.lower().split())
    words = [w for w in plain_words(text) if w not in skip]
    if len(words) != 1:
        return False
    heard = _rough_sound(words[0])
    if len(heard) < 3:
        return False
    return any(heard == stop or (len(stop) >= 4 and _one_letter_apart(heard, stop))
               for stop in _STOP_SOUNDS)


def own_words(heard: str, spoken: str) -> bool:
    """True when what the microphone heard is only what the assistant itself was saying.

    When a little of the assistant's own voice gets past the echo canceller
    and is taken for an interruption, speech to text writes down the
    assistant's own sentence (or a piece of it). That is not a command.
    One or two words are never judged this way: "stop" may well be a word
    of the sentence that was being spoken.
    """
    words = [w for w in plain_words(romanize(heard).lower()) if len(w) > 1]
    if len(words) < 3:
        return False
    said = set(plain_words(romanize(spoken).lower()))
    same = sum(1 for word in words if word in said)
    return same / len(words) >= 0.7


CLEAR_PHRASES = {
    "clear", "clear it", "clear the screen", "clear screen", "clear the cards", "clear cards",
    "clear all", "clear everything", "hide the cards", "hide cards", "saaf karo", "saaf kar do",
    "screen saaf karo", "hata do", "sab hata do", "साफ़ करो", "साफ करो", "साफ़ कर दो", "हटा दो",
    "सब हटा दो", "क्लियर", "क्लियर करो",
}


def is_clear_command(text: str, name: str = "") -> bool:
    """True when the whole sentence only means "take the cards off the screen"."""
    skip = POLITE_WORDS | set(name.lower().split())
    words = [w for w in plain_words(text) if w not in skip]
    return bool(words) and len(words) <= 4 and " ".join(words) in CLEAR_PHRASES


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
