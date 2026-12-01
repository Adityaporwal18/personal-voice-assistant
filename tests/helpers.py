"""Helpers shared by the tests: a Core with fake AI services and a fake laptop."""

from __future__ import annotations

from pathlib import Path

from assistant.actions import laptop
from assistant.core import Core

from .fakes import FakeProvider


class FakeLaptop:
    """Stands in for the real laptop. Records what the actions asked for."""

    def __init__(self, monkeypatch, tmp_path: Path):
        self.calls: list[tuple] = []
        self.volume = 40
        self.brightness = 60
        self.muted = False
        self.running = {"Google Chrome", "Notes"}
        self.apps = {"google chrome": "Google Chrome", "notes": "Notes", "spotify": "Spotify",
                     "safari": "Safari", "calculator": "Calculator"}
        self.files: list[Path] = []
        self.tmp = tmp_path

        def record(name):
            def fake(*args):
                self.calls.append((name, *args))
            return fake

        monkeypatch.setattr(laptop, "installed_apps", lambda: self.apps)
        monkeypatch.setattr(laptop, "open_app", record("open_app"))
        monkeypatch.setattr(laptop, "quit_app", record("quit_app"))
        monkeypatch.setattr(laptop, "app_is_running", lambda name: name in self.running)
        monkeypatch.setattr(laptop, "get_volume", lambda: self.volume)
        monkeypatch.setattr(laptop, "set_volume", self._set_volume)
        monkeypatch.setattr(laptop, "set_muted", self._set_muted)
        monkeypatch.setattr(laptop, "get_brightness", lambda: self.brightness)
        monkeypatch.setattr(laptop, "set_brightness", self._set_brightness)
        monkeypatch.setattr(laptop, "lock_screen", record("lock_screen"))
        monkeypatch.setattr(laptop, "screenshot", self._screenshot)
        monkeypatch.setattr(laptop, "battery",
                            lambda: {"percent": 80, "charging": True, "minutes_left": None})
        monkeypatch.setattr(laptop, "find_files", self._find_files)
        monkeypatch.setattr(laptop, "fuzzy_files", lambda query, limit=8: [])
        monkeypatch.setattr(laptop, "open_path", record("open_path"))
        monkeypatch.setattr(laptop, "open_url", record("open_url"))
        monkeypatch.setattr(laptop, "move_to_trash", record("move_to_trash"))
        monkeypatch.setattr(laptop, "notify", record("notify"))
        self.front_app = "Notes"
        self.title = "Shopping list"
        self.clipboard = ""
        monkeypatch.setattr(laptop, "active_app", lambda: self.front_app)
        monkeypatch.setattr(laptop, "window_title", lambda: self.title)
        monkeypatch.setattr(laptop, "clipboard_text", lambda: self.clipboard)
        monkeypatch.setattr(laptop, "press_save", record("press_save"))

    def _set_volume(self, level):
        self.volume = level
        self.calls.append(("set_volume", level))

    def _set_muted(self, muted):
        self.muted = muted
        self.calls.append(("set_muted", muted))

    def _set_brightness(self, level):
        self.brightness = level
        self.calls.append(("set_brightness", level))

    def _screenshot(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        self.calls.append(("screenshot", path))

    def _find_files(self, query, limit=8):
        return [p for p in self.files if query.lower() in p.name.lower()][:limit]

    def did(self, name: str) -> list[tuple]:
        return [call for call in self.calls if call[0] == name]


def make_core(data_dir: Path, mode: str = "auto", decide=None, reply: str = "Done.",
              **provider_overrides) -> tuple[Core, dict[str, FakeProvider]]:
    """A Core whose four AI services are fakes that follow the same script."""
    providers = {
        "claude": FakeProvider("claude", paid=True, decide=decide, reply=reply),
        "gemini": FakeProvider("gemini", decide=decide, reply=reply),
        "groq": FakeProvider("groq", decide=decide, reply=reply),
        "ollama": FakeProvider("ollama", local=True, decide=decide, reply=reply),
    }
    providers.update(provider_overrides)
    core = Core(providers=list(providers.values()), online=lambda: True, folder=data_dir)
    core.settings.set("ai_mode", mode)
    return core, providers
