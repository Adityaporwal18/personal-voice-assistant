"""Start everything: the Core, the voice parts and the web server.

Two doors are opened:
- http://localhost:PORT            for the laptop's own browser
- https://LAPTOP-IP:PHONE_PORT     for phones on the same Wi-Fi or on Tailscale

The phone door is bound only to the laptop's home-network and Tailscale
addresses. It is never bound to an address that faces the open internet.
"""

from __future__ import annotations

import os
import signal
import socket
import threading
import time
import webbrowser

import uvicorn

from ..config import phone_port, port
from ..core import Core
from ..runtime import Runtime
from . import net
from .app import create_app


class PhoneDoor:
    """The https listener for phones.

    It listens only on private addresses. When the laptop moves to another
    Wi-Fi (or Tailscale connects), it notices the new address and listens
    there instead.
    """

    def __init__(self, app, folder, on_change=None):
        self._app = app
        self._folder = folder
        self._on_change = on_change
        self._server: uvicorn.Server | None = None
        self._addresses: list[str] = []
        self._running = False

    def start(self) -> None:
        self._running = True
        threading.Thread(target=self._watch, daemon=True, name="phone-door").start()

    def stop(self) -> None:
        self._running = False
        if self._server is not None:
            self._server.should_exit = self._server.force_exit = True

    def _watch(self) -> None:
        while self._running:
            addresses = net.lan_addresses()
            if addresses != self._addresses:
                self._listen_on(addresses)
            time.sleep(10)

    def _listen_on(self, addresses: list[str]) -> None:
        if self._server is not None:
            self._server.should_exit = True
            time.sleep(1.0)                      # let the old listener close
        self._addresses = addresses
        self._server = None
        sockets = []
        for address in addresses:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((address, phone_port()))
                sockets.append(sock)
            except OSError:
                continue                         # the address went away again
        if not sockets:
            return
        cert, key = net.ensure_certificate(self._folder)
        self._server = uvicorn.Server(uvicorn.Config(
            self._app, ssl_certfile=str(cert), ssl_keyfile=str(key),
            log_level="warning", access_log=False, lifespan="off"))
        threading.Thread(target=self._server.run, kwargs={"sockets": sockets},
                         daemon=True, name="phone-server").start()
        if self._on_change:
            self._on_change(addresses)


class Shutdown:
    """Stops the app when Control+C is pressed.

    First Control+C: stop the microphone, the wake listener, the voice and
    the servers, then leave. If that takes more than three seconds, leave
    anyway. Second Control+C: leave at once.

    The web server's own Control+C handling is not used. It waits for every
    open request to finish, and a request stays open for as long as the
    assistant is speaking its reply, so the app looked frozen.
    """

    DEADLINE = 3.0

    def __init__(self, hard_exit=os._exit):
        self.requested = threading.Event()
        self._hard_exit = hard_exit
        self._stopping = False
        self._finished = threading.Event()

    def install(self) -> None:
        """Listen for Control+C (and for the system asking the app to end)."""
        signal.signal(signal.SIGINT, self.on_signal)
        signal.signal(signal.SIGTERM, self.on_signal)
        if hasattr(signal, "SIGHUP"):
            # Closing the Terminal window (after a double-click start) stops
            # the app cleanly too, instead of leaving its helpers running.
            signal.signal(signal.SIGHUP, self.on_signal)

    def on_signal(self, signum=None, frame=None) -> None:
        if self._stopping or self.requested.is_set():
            self._hard_exit(130)          # the second Control+C: leave now
            return
        self.requested.set()

    def run(self, steps: list) -> None:
        """Run the clean-up steps. A watchdog ends the app if they take too long."""
        self._stopping = True
        threading.Thread(target=self._watchdog, daemon=True, name="shutdown-watchdog").start()
        for label, step in steps:
            try:
                step()
            except Exception as exc:      # one stuck part must not block the others
                print(f"  ({label} did not stop cleanly: {exc})", flush=True)
        self._finished.set()

    def _watchdog(self) -> None:
        if not self._finished.wait(self.DEADLINE):
            print("  Stopping took too long. Leaving now.", flush=True)
            self._hard_exit(0)


def serve(voice: bool = True, open_browser: bool = True) -> int:
    core = Core()
    runtime = Runtime(core)
    core.runtime = runtime
    shutdown = Shutdown()
    core.quit = shutdown.requested.set      # the Quit button in Settings calls this
    app = create_app(core, runtime)

    core.scheduler.runtime = runtime      # lets reminders be spoken on the laptop
    core.scheduler.start()
    runtime.start(voice=voice)

    local_url = f"http://localhost:{port()}"
    print(f"\n  {core.settings.name} is starting.")
    print(f"  Laptop app:  {local_url}")

    door = None
    if core.settings.get("phone_access"):
        def show(addresses: list[str]) -> None:
            for address in addresses:
                print(f"  Phone link:  https://{address}:{phone_port()}  "
                      "(pair the phone on the Security screen first)", flush=True)

        door = PhoneDoor(app, core.folder, on_change=show)
        door.start()
    print("  Press Ctrl+C to stop.\n", flush=True)

    if open_browser:
        opener = threading.Timer(1.2, lambda: webbrowser.open(local_url))
        opener.daemon = True
        opener.start()

    # The web server runs in a background thread, so the main thread is free
    # to wait for Control+C.
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port(), log_level="warning", access_log=False,
        lifespan="off"))
    server_thread = threading.Thread(target=server.run, daemon=True, name="local-server")
    server_thread.start()
    shutdown.install()

    # Wait here. If the server could not start (the port is taken), leave too.
    while not shutdown.requested.wait(0.5):
        if not server_thread.is_alive():
            print(f"  The app could not start on port {port()}. Is it already running?",
                  flush=True)
            break

    print("\n  Stopping.", flush=True)

    def stop_servers() -> None:
        # Do not wait for open requests: a reply that is being spoken is one.
        server.should_exit = server.force_exit = True
        if door is not None:
            door.stop()

    shutdown.run([
        ("voice and microphone", runtime.stop),
        ("servers", stop_servers),
        ("reminders and database", core.close),
        ("local server", lambda: server_thread.join(timeout=1.0)),
    ])
    print("  Stopped.", flush=True)
    return 0
