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
           settings.get("home_city"), len(facts), facts[-1] if facts else "")
    if _cache["key"] == key and time.time() - _cache["at"] < 60 and _cache["core"] is core:
        return _cache["value"]
    words = {
        "name": [settings.name],
        "custom": split_list(settings.get("extra_words")),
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
