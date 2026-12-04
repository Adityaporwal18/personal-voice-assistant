"""The Core: one object that holds every part of the assistant.

The terminal chat, the voice loop and the web server all build one Core and
share it.
"""

from __future__ import annotations

from pathlib import Path

from . import actions  # noqa: F401  (fills the action registry)
from . import hardware
from .actionlog import ActionLog
from .audio.wakelog import WakeLog
from .brain import Brain
from .config import data_dir
from .crypto import Cipher, load_storage_key
from .db import Database
from .events import EventBus
from .memory import Memory
from .providers import Router, default_providers, is_online
from .safety import Gate
from .routines import Routines
from .room import Room
from .scheduler import Scheduler
from .screen_context import ScreenContext
from .security import Security
from .security.intruders import Intruders
from .settings import Settings
from .understand import Corrections


class Core:
    def __init__(self, providers=None, online=None, folder: Path | None = None):
        folder = folder or data_dir()
        self.folder = folder
        self.cipher = Cipher(load_storage_key(folder))
        self.db = Database(folder / "assistant.db", self.cipher)
        self.settings = Settings(self.db)
        self.events = EventBus()

        # Detect the laptop once and pick model sizes that fit it.
        self.hardware = hardware.detect()
        self.recommended = hardware.recommend(self.hardware)

        self.router = Router(
            providers if providers is not None else default_providers(),
            lambda: self.settings.effective_mode,
            online or is_online,
        )
        self.log = ActionLog(self.db)
        self.wake_log = WakeLog(self.db)
        self.corrections = Corrections(self.db)   # what the user taught with "no, I meant ..."
        # A function "is this a normal English word?" (the wake model's word list,
        # set when it has loaded). Used so that real words are never "repaired".
        self.is_word = None
        self.memory = Memory(self.db)
        self.security = Security(self.db, self.settings)
        self.intruders = Intruders(self)
        self.gate = Gate(self)
        self.brain = Brain(self)

        # Routines the user made in Settings ("start study mode").
        self.routines = Routines(self.db)

        # The app in front of the user ("close this", "save this").
        self.screen = ScreenContext(self)

        # Reminders, alarms and timers. The checking thread starts with the server.
        self.scheduler = Scheduler(self)

        # What the room on the home screen shows from real data: the notes on
        # the pinboard and the weather in the window.
        self.room = Room(self)

        # Filled in later by the part that needs hardware.
        self.camera = None

        # Set by the server: a function that shuts the app down (the Quit button).
        self.quit = None

        # What the assistant is doing now, for each device that talks to it:
        # idle, listening, thinking or speaking. The laptop and a phone can
        # each be in a conversation of their own.
        self.states: dict[str, str] = {}

        # Language of the last command from each device ("en" or "hi").
        self.last_lang: dict[str, str] = {}

    def reply_lang(self, device: str = "laptop") -> str:
        """The language to answer in: the language of the last command."""
        if device not in self.last_lang:
            # After a restart, look at the last thing this device said.
            from . import language

            said = [t for t in self.memory.recent_turns(20)
                    if t["role"] == "user" and t["device"] == device]
            self.last_lang[device] = language.detect(said[-1]["text"]) if said else "en"
        return self.last_lang[device]

    @property
    def state(self) -> str:
        """What the assistant is doing on the laptop itself."""
        return self.states.get("laptop", "idle")

    def state_of(self, device: str) -> str:
        return self.states.get(device, "idle")

    @property
    def busy(self) -> bool:
        """True while any device is being listened to or answered."""
        return any(state != "idle" for state in self.states.values())

    def set_state(self, state: str, device: str = "laptop") -> None:
        if self.states.get(device, "idle") != state:
            self.states[device] = state
            self.events.publish("state", state=state, device=device)

    def close(self) -> None:
        self.scheduler.stop()
        self.db.close()
