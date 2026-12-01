"""Stopping the app: Control+C, the Quit button, and what is released on the way out."""

import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from assistant.runtime import Runtime
from assistant.server.app import create_app
from assistant.server.run import Shutdown

from .helpers import make_core
from .test_server import browser, pair_phone

ROOT = Path(__file__).resolve().parent.parent


class Exits:
    """Stands in for os._exit and records how the app would have ended."""

    def __init__(self):
        self.codes = []

    def __call__(self, code):
        self.codes.append(code)


def test_first_control_c_asks_for_a_clean_stop():
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    assert not shutdown.requested.is_set()
    shutdown.on_signal(signal.SIGINT)
    assert shutdown.requested.is_set() and exits.codes == []     # nothing is killed yet


def test_second_control_c_leaves_at_once():
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.on_signal(signal.SIGINT)
    shutdown.on_signal(signal.SIGINT)
    assert exits.codes == [130]


def test_clean_stop_runs_every_step_even_if_one_fails():
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    done = []

    def broken():
        raise RuntimeError("stuck")

    shutdown.run([("microphone", lambda: done.append("mic")), ("voice", broken),
                  ("server", lambda: done.append("server"))])
    assert done == ["mic", "server"] and exits.codes == []
    # A Control+C during the clean stop is the "second" one.
    shutdown.on_signal(signal.SIGINT)
    assert exits.codes == [130]


def test_a_stop_that_takes_too_long_is_cut_short():
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.DEADLINE = 0.15
    started = time.time()
    shutdown.run([("something stuck", lambda: time.sleep(0.5))])
    assert exits.codes == [0]                    # the watchdog ended the app
    assert time.time() - started < 1.0


def test_a_quick_stop_is_not_cut_short():
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.DEADLINE = 0.15
    shutdown.run([("quick", lambda: None)])
    time.sleep(0.3)
    assert exits.codes == []


def test_the_deadline_is_three_seconds():
    assert Shutdown.DEADLINE == 3.0


def test_background_threads_are_daemon_threads():
    """A thread that is not a daemon thread would keep the app alive after Control+C."""
    problems = []
    for path in (ROOT / "assistant").rglob("*.py"):
        text = path.read_text()
        for match in re.finditer(r"threading\.Thread\(", text):
            call = text[match.start():text.index(".start()", match.start()) if ".start()" in
                        text[match.start():match.start() + 400] else match.start() + 400]
            if "daemon=True" not in call:
                problems.append(f"{path.name}: {call[:80]!r}")
        for match in re.finditer(r"(\w+) = threading\.Timer\(", text):
            if f"{match.group(1)}.daemon = True" not in text:
                problems.append(f"{path.name}: Timer {match.group(1)} is not a daemon")
        assert not re.search(r"threading\.Timer\([^\n]*\)\.start\(\)", text), path.name
    assert problems == []


class Part:
    """A fake microphone loop, player or camera that records being stopped."""

    def __init__(self, log, name):
        self.log, self.name = log, name

    def stop(self): self.log.append(f"{self.name} stopped")
    def close(self): self.log.append(f"{self.name} closed")


def test_stopping_releases_microphone_speakers_and_camera(data_dir):
    core, providers = make_core(data_dir)
    runtime = Runtime(core)
    log = []
    runtime.loop = Part(log, "loop")              # the loop owns the microphone
    runtime.player = Part(log, "speakers")
    core.camera = Part(log, "camera")
    runtime.responder.on_stop.append(lambda: log.append("voice cut off"))
    providers["ollama"].stop_server = lambda: log.append("offline server stopped")
    runtime.stop()
    assert log == ["voice cut off", "loop stopped", "speakers closed", "camera closed",
                   "offline server stopped"]


def test_the_loop_closes_the_microphone_when_it_stops(data_dir):
    from assistant.audio.loop import VoiceLoop

    class Mic:
        closed = False
        def start(self): pass
        def read(self, timeout=0.5): time.sleep(0.01)
        def stop(self): self.closed = True

    core, _ = make_core(data_dir)
    loop = VoiceLoop(core, None, None, mic=Mic(), player=Part([], "speakers"))
    loop.start()
    started = time.time()
    loop.stop()
    assert loop.mic.closed and not loop._thread.is_alive()
    assert time.time() - started < 2.0


def test_quit_button(data_dir):
    core, _ = make_core(data_dir)
    app = create_app(core)
    laptop = browser(core, app=app)
    assert laptop.post("/api/quit").status_code == 409        # not started by "python -m assistant"

    asked = threading.Event()
    core.quit = asked.set
    events = []
    core.events.subscribe(events.append)
    assert laptop.post("/api/quit").json() == {"ok": True}
    assert asked.wait(2.0)                                     # the app is told to stop
    assert any(e["type"] == "quit" for e in events)            # and the page is told too
    assert core.log.recent()[0]["action"] == "quit"


def test_a_phone_cannot_quit_the_app(data_dir):
    core, _ = make_core(data_dir)
    app = create_app(core)
    core.quit = lambda: pytest.fail("a phone must not be able to stop the laptop app")
    phone, _ = pair_phone(core, app)
    assert phone.post("/api/quit").status_code == 403
    assert browser(core, token="", app=app).post("/api/quit").status_code == 401
    time.sleep(0.6)


@pytest.mark.slow
def test_real_control_c_stops_the_real_app(tmp_path):
    """Start the real app, press Control+C, and time it. Then again with two presses."""
    env = {**os.environ, "ASSISTANT_DATA_DIR": str(tmp_path), "KEY_STORE": "file",
           "ASSISTANT_SKIP_DOTENV": "1", "ASSISTANT_PORT": "8795", "ASSISTANT_PHONE_PORT": "8796",
           "PYTHONUNBUFFERED": "1"}
    for presses in (1, 2):
        app = subprocess.Popen([sys.executable, "-m", "assistant", "--no-voice", "--no-browser"],
                               cwd=ROOT, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
        try:
            for line in app.stdout:
                if "Press Ctrl+C" in line:
                    break
            time.sleep(1.5)                       # the models are loading in the background
            started = time.time()
            for press in range(presses):
                app.send_signal(signal.SIGINT)
                time.sleep(0.25 if press + 1 < presses else 0)
            code = app.wait(timeout=6)
            assert time.time() - started < 3.5
            # One press stops cleanly (0). A second press during the stop leaves at
            # once (130), unless the clean stop had already finished.
            assert code == 0 or (presses == 2 and code == 130)
        finally:
            if app.poll() is None:
                app.kill()


def test_closing_the_terminal_window_is_a_clean_stop_too(monkeypatch):
    seen = {}
    monkeypatch.setattr(signal, "signal", lambda number, handler: seen.update({number: handler}))
    shutdown = Shutdown(hard_exit=Exits())
    shutdown.install()
    assert {signal.SIGINT, signal.SIGTERM, signal.SIGHUP} <= set(seen)


def test_the_double_click_starter_is_ready_to_use():
    starter = ROOT / "Start Assistant.command"
    assert starter.is_file() and os.access(starter, os.X_OK)        # macOS runs it on double-click
    assert subprocess.run(["bash", "-n", str(starter)]).returncode == 0
    text = starter.read_text()
    assert 'cd "$(dirname "$0")"' in text and "python -m assistant" in text
