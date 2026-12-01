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


def test_a_stuck_step_cannot_keep_the_app_alive_and_later_steps_are_skipped():
    """Closing the microphone once hung inside macOS and the app ran on for good."""
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.DEADLINE = 0.2
    forever = threading.Event()
    done = []
    started = time.time()
    shutdown.run([("microphone", forever.wait), ("servers", lambda: done.append("servers"))])
    assert time.time() - started < 1.0 and exits.codes == [0]
    forever.set()


def test_stopping_works_when_the_terminal_window_is_gone(monkeypatch):
    """After the window is closed, printing raises an error. That must not stop the stop."""
    import builtins

    def broken_print(*args, **kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(builtins, "print", broken_print)
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.DEADLINE = 0.15

    def broken_step():
        raise RuntimeError("no device")

    done = []
    shutdown.run([("voice", broken_step), ("servers", lambda: done.append("servers"))])
    assert done == ["servers"] and exits.codes == []
    shutdown.run([("stuck", lambda: time.sleep(0.6))])       # the time limit still works
    assert exits.codes == [0]


def test_closing_the_window_sends_what_the_app_prints_to_nowhere(monkeypatch):
    import sys

    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    shutdown = Shutdown(hard_exit=Exits())
    shutdown.on_signal(signal.SIGHUP)
    assert shutdown.requested.is_set()
    assert sys.stdout.name == os.devnull and sys.stderr.name == os.devnull
    print("this goes nowhere and raises nothing")


class HangingStream:
    """A sound stream whose close never returns, like the one that hung inside macOS."""

    active = False

    def __init__(self):
        self.release = threading.Event()

    def abort(self):
        self.release.wait(5)

    def close(self):
        pass


def test_a_sound_device_that_hangs_on_close_does_not_hold_up_the_caller():
    from assistant.audio.io import Mic, Player, close_safely

    stream = HangingStream()
    started = time.time()
    assert close_safely(stream, wait=0.2) is False
    assert time.time() - started < 1.0
    stream.release.set()

    class Fine:
        active = False
        closed = False
        def abort(self): pass
        def close(self): Fine.closed = True

    assert close_safely(Fine()) is True and Fine.closed

    mic = Mic()
    mic._stream = Fine()
    mic.close_stream()
    assert mic._stream is None and mic.stuck == 0 and mic._closing is False
    player = Player()
    player._stream = Fine()
    player._close()
    assert player._stream is None and player.stuck == 0


def test_the_microphone_stream_is_asked_to_stop_itself_first():
    """The stream stops from its own audio thread, which cannot deadlock with a stopper."""
    from assistant.audio.io import Mic

    seen = {}

    class Stream:
        closed = False

        @property
        def active(self):
            seen["closing_flag_while_waiting"] = mic._closing
            return False

        def abort(self): pass
        def close(self): Stream.closed = True

    mic = Mic()
    mic._stream = Stream()
    mic.close_stream()
    assert seen["closing_flag_while_waiting"] is True and Stream.closed


def test_closing_the_window_twice_signalled_is_still_a_clean_stop():
    """The hang-up signal arrives twice when a Terminal window is closed."""
    exits = Exits()
    shutdown = Shutdown(hard_exit=exits)
    shutdown.on_signal(signal.SIGHUP)
    shutdown.on_signal(signal.SIGHUP)
    shutdown.on_signal(signal.SIGTERM)
    assert shutdown.requested.is_set() and exits.codes == []      # no "leave now"
    shutdown.on_signal(signal.SIGINT)                             # a real Control+C after that
    assert exits.codes == [130]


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


def test_a_stop_during_loading_starts_nothing_more(data_dir):
    """Stopped while the models were still loading: the loader must not go on and
    start the offline AI server (or the microphone) after the stop."""
    core, providers = make_core(data_dir)
    runtime = Runtime(core)
    log = []
    providers["ollama"].start_server = lambda: log.append("offline server started")
    providers["ollama"].stop_server = lambda: log.append("offline server stopped")
    runtime.stop()                                   # the stop comes first
    log.clear()
    runtime._load(voice=True)                        # the loader is still on its way
    assert log == [] and runtime.loop is None and runtime.speaker is None
    assert runtime.status()["warm"] is False


def test_an_offline_server_that_was_starting_during_the_stop_is_stopped(data_dir):
    core, providers = make_core(data_dir)
    runtime = Runtime(core)
    log = []

    def start_slowly():
        log.append("started")
        runtime.stopping = True                      # the stop arrives while it starts

    providers["ollama"].start_server = start_slowly
    providers["ollama"].stop_server = lambda: log.append("stopped")
    runtime._try = lambda part, work: work() if part == "offline_brain" else None
    runtime._load(voice=False)
    assert log == ["started", "stopped"]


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
