"""Start everything: the Core, the voice parts and the web server.

Two doors are opened:
- http://localhost:PORT            for the laptop's own browser
- https://LAPTOP-IP:PHONE_PORT     for phones on the same Wi-Fi or on Tailscale

The phone door is bound only to the laptop's home-network and Tailscale
addresses. It is never bound to an address that faces the open internet.
"""

from __future__ import annotations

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
            self._server.should_exit = True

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
            log_level="warning", access_log=False))
        threading.Thread(target=self._server.run, kwargs={"sockets": sockets},
                         daemon=True, name="phone-server").start()
        if self._on_change:
            self._on_change(addresses)


def serve(voice: bool = True, open_browser: bool = True) -> int:
    core = Core()
    runtime = Runtime(core)
    core.runtime = runtime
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
        threading.Timer(1.2, lambda: webbrowser.open(local_url)).start()

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port(), log_level="warning", access_log=False))
    try:
        server.run()
    finally:
        if door is not None:
            door.stop()
        runtime.stop()
        core.close()
    return 0
