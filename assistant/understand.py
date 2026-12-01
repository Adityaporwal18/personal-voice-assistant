"""Words the assistant should expect: app names, people, places, your own word list.

They are used in two places:
- as a hint for speech to text, so names are spelled right, and
- to repair names in the text afterwards ("crome" becomes "Chrome").
"""

from __future__ import annotations

import re
import time

# Apps most people talk to an assistant about. They come first in the hint,
# because the speech model only reads a limited number of words.
COMMON_APPS = ["Chrome", "Safari", "Notes", "Spotify", "WhatsApp", "YouTube", "Finder",
               "Calendar", "Mail", "Music", "Photos", "Maps", "Calculator", "Terminal",
               "Visual Studio Code", "Word", "Excel", "PowerPoint", "Zoom", "Slack", "Telegram"]
COMMON_SITES = ["YouTube", "Gmail", "Google", "WhatsApp", "Instagram", "Amazon", "Flipkart",
                "Netflix", "GitHub", "Wikipedia"]
# Helper apps nobody asks for by name.
BORING_APP = re.compile(r"(helper|uninstall|updater|installer|agent|daemon|setup|migration|"
                        r"utility|assistant$|service)", re.IGNORECASE)
NAME_IN_FACT = re.compile(r"\b[A-Z][a-zA-Z]{2,}\b")
NOT_NAMES = {"The", "My", "And", "For", "With", "This", "That", "Monday", "Tuesday", "Wednesday",
             "Thursday", "Friday", "Saturday", "Sunday", "January", "February", "March", "April",
             "May", "June", "July", "August", "September", "October", "November", "December"}
# The hint is kept short on purpose. A long list of English names makes
# Whisper write Hindi in English letters (measured with Groq's large model).
HINT_CHARS = 240

_cache: dict = {"at": 0.0, "key": None, "value": None, "core": None}


def split_list(text: str) -> list[str]:
    """ "Riya, Figma; Rajwada" -> ["Riya", "Figma", "Rajwada"]."""
    return [part.strip() for part in re.split(r"[,;\n]+", str(text or "")) if part.strip()]


def names_in_facts(facts: list[str]) -> list[str]:
    """Names inside the things the user asked the assistant to remember."""
    found: list[str] = []
    for fact in facts:
        for word in NAME_IN_FACT.findall(fact):
            if word not in NOT_NAMES and word not in found:
                found.append(word)
    return found


def app_names() -> list[str]:
    """Installed apps people would ask for, the common ones first."""
    from .actions import laptop

    try:
        installed = list(laptop.installed_apps().values())
    except Exception:
        installed = []
    pleasant = [name for name in installed if not BORING_APP.search(name) and len(name) <= 28]
    lower = {name.lower(): name for name in pleasant}
    first = []
    for common in COMMON_APPS:
        match = next((real for key, real in lower.items()
                      if key == common.lower() or key.endswith(" " + common.lower())), None)
        if match and match not in first:
            first.append(match)
    return first + sorted(name for name in pleasant if name not in first)


def vocabulary(core) -> dict[str, list[str]]:
    """Every list of expected words, by kind. Rebuilt at most once a minute."""
    settings = core.settings
    facts = [fact["text"] for fact in core.memory.facts()]
    key = (settings.name, settings.get("extra_words"), settings.get("contacts"),
           settings.get("home_city"), len(facts), facts[-1] if facts else "",
           len(core.corrections.all()))
    if _cache["key"] == key and time.time() - _cache["at"] < 60 and _cache["core"] is core:
        return _cache["value"]
    taught = [row["meant"] for row in core.corrections.all() if row["kind"] == "word"]
    words = {
        "name": [settings.name],
        "custom": split_list(settings.get("extra_words")) + taught,
        "contacts": split_list(settings.get("contacts")) + names_in_facts(facts),
        "places": [str(settings.get("home_city"))] if settings.get("home_city") else [],
        "apps": app_names(),
        "sites": list(COMMON_SITES),
    }
    _cache.update(at=time.time(), key=key, value=words, core=core)
    return words


def hint_words(core) -> str:
    """The hint given to speech to text with every request."""
    words = vocabulary(core)
    ordered: list[str] = []
    for kind in ("name", "custom", "contacts", "places", "apps", "sites"):
        for word in words[kind]:
            if word and word.lower() not in (w.lower() for w in ordered):
                ordered.append(word)
    hint = ""
    for word in ordered:
        if len(hint) + len(word) + 2 > HINT_CHARS:
            break
        hint += (", " if hint else "") + word
    return hint


# --- repairing names after speech to text ------------------------------------------------

# Everyday words that must never be "repaired" into a name, even when they
# look like one ("note" is not "Notes", "male" is not "Mail").
COMMON_WORDS = set("""
a about above after again all also always am an and any are as ask at back be because been
before being below between both but by call called can close code come could day did do does
done down each end even every few file files find first folder for from get give go good had
has have he help her here him his how i if in into is it its just know last later left let
like list little long look made mail make male mall many map maps may me mean message more
most much music must my name near need never new news next night no node nodes not note notes
now of off on once one only open or other our out over own page part photo photos place play
please put read right run safe said same save say screen search see send set she should show
side so some song soon start stop such take talk tell than that the their them then there
these they thing this those time timer to today too try turn two under up us use very voice
volume want was way we week well were what when where which while who why will with word
words work would write year yes yet you your
""".split())
REPAIR_AT = 0.8           # how alike two spellings must be (0 to 1)
REPAIR_SOUND_AT = 0.86    # how alike two "sounds like" keys must be


def _names_to_repair(core) -> dict[str, str]:
    """Every single word that can be a repair target: lower-case word -> the real spelling."""
    words = vocabulary(core)
    targets: dict[str, str] = {}
    for kind in ("custom", "contacts", "places", "sites", "name"):
        for item in words[kind]:
            for piece in item.split():
                if len(piece) >= 4:
                    targets.setdefault(piece.lower(), piece)
    for app in words["apps"]:
        pieces = app.split()
        # "Google Chrome" is asked for as "Chrome"; "Visual Studio Code" is not asked for as "Code".
        if len(pieces) <= 2 and len(pieces[-1]) >= 4:
            targets.setdefault(pieces[-1].lower(), pieces[-1])
    return {key: value for key, value in targets.items() if key not in COMMON_WORDS}


def fix_names(core, text: str) -> str:
    """Repair misheard names in a command: "open crome" becomes "open Chrome".

    Only a word that is not a normal word and is very close to exactly one
    known name is changed. Words in Hindi letters are compared by sound, so
    "क्रोम खोलो" becomes "Chrome खोलो".
    """
    import difflib

    from . import language

    targets = _names_to_repair(core)
    if not targets:
        return text
    is_word = getattr(core, "is_word", None)       # the wake model's dictionary, when loaded
    sound_keys = {language.sound_key(key): real for key, real in targets.items()}
    out = []
    for token in text.split():
        core_word = token.strip(".,!?।\"'()")
        lower = core_word.lower()
        hindi = bool(language.DEVANAGARI.search(core_word))
        fixed = None
        if len(core_word) >= 3 and lower not in COMMON_WORDS and lower not in targets:
            if hindi:
                key = language.sound_key(core_word)
                close = difflib.get_close_matches(key, list(sound_keys), n=2, cutoff=REPAIR_SOUND_AT)
                if len(close) == 1 or (len(close) == 2 and close[0] == key):
                    fixed = sound_keys[close[0]]
            elif len(core_word) >= 4 and lower not in language.HINGLISH_WORDS \
                    and not (is_word and is_word(lower)):
                close = difflib.get_close_matches(lower, list(targets), n=2, cutoff=REPAIR_AT)
                if len(close) == 1:
                    fixed = targets[close[0]]
        out.append(token.replace(core_word, fixed) if fixed else token)
    return " ".join(out)


# --- corrections the user taught: "no, I meant ..." -----------------------------------------

def _plain(text: str) -> str:
    """The same command written two ways gives the same key: letters only, English letters."""
    from . import language

    return " ".join(language.plain_words(language.romanize(text)))


class Corrections:
    """What the user corrected, kept for next time.

    Two kinds are saved:
    - a whole command:  heard "open crow"  ->  meant "open Chrome"
    - a single word:    heard "crow"       ->  meant "Chrome"
    """

    KEEP = 200

    def __init__(self, db):
        self._db = db

    def add(self, heard: str, meant: str, kind: str = "phrase") -> None:
        heard, meant = _plain(heard), " ".join(meant.split())
        if not heard or not meant or heard == _plain(meant):
            return
        for row in self.all():
            if row["heard"] == heard and row["kind"] == kind:
                self._db.execute("DELETE FROM corrections WHERE id = ?", (row["id"],))
        row = self._db.execute(
            "INSERT INTO corrections (ts, heard, meant, kind) VALUES (?, ?, ?, ?)",
            (time.time(), self._db.cipher.enc(heard), self._db.cipher.enc(meant), kind))
        self._db.execute("DELETE FROM corrections WHERE id <= ?", (row - self.KEEP,))

    def all(self) -> list[dict]:
        rows = self._db.query("SELECT * FROM corrections ORDER BY id DESC")
        for row in rows:
            row["heard"] = self._db.cipher.dec(row["heard"])
            row["meant"] = self._db.cipher.dec(row["meant"])
        return rows

    def remove(self, correction_id: int) -> None:
        self._db.execute("DELETE FROM corrections WHERE id = ?", (int(correction_id),))

    def apply(self, text: str) -> str:
        """Use what was learned: return the corrected command (or the text unchanged)."""
        rows = self.all()
        if not rows:
            return text
        key = _plain(text)
        for row in rows:
            if row["kind"] == "phrase" and row["heard"] == key:
                return row["meant"]
        words = {row["heard"]: row["meant"] for row in rows if row["kind"] == "word"}
        if not words:
            return text
        out = []
        for token in text.split():
            bare = token.strip(".,!?।\"'()")
            meant = words.get(_plain(bare))
            out.append(token.replace(bare, meant) if meant and bare else token)
        return " ".join(out)


def word_that_was_wrong(heard: str, meant_word: str) -> str | None:
    """ "open crow" + "Chrome" -> "crow": the word in the old command the user is correcting."""
    import difflib

    from . import language

    best, best_score = None, 0.0
    target = language.sound_key(meant_word)
    for token in heard.split():
        bare = token.strip(".,!?।\"'()")
        if len(bare) < 3:
            continue
        # (A normal word can be the wrong one too: "nodes" for "Notes".)
        score = max(difflib.SequenceMatcher(None, language.sound_key(bare), target).ratio(),
                    difflib.SequenceMatcher(None, bare.lower(), meant_word.lower()).ratio())
        if score > best_score:
            best, best_score = bare, score
    return best if best_score >= 0.5 else None


def improve(core, text: str) -> str:
    """Everything done to a command before the AI sees it: learned corrections, then name repair."""
    corrected = core.corrections.apply(text)
    return fix_names(core, corrected)
