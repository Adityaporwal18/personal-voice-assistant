"""Start everything: the Core, the voice parts and the web server.

Two doors are opened:
- http://localhost:PORT            for the laptop's own browser
- https://LAPTOP-IP:PHONE_PORT     for phones on the same Wi-Fi or on Tailscale
"""

from __future__ import annotations

import threading
import webbrowser

import uvicorn

from ..config import phone_port, port
from ..core import Core
from ..runtime import Runtime
from . import net
from .app import create_app


def serve(voice: bool = True, open_browser: bool = True) -> int:
    core = Core()
    runtime = Runtime(core)
    core.runtime = runtime
    app = create_app(core, runtime)

    try:
        from ..scheduler import Scheduler

        core.scheduler = Scheduler(core, runtime)
        core.scheduler.start()
    except ImportError:
        pass

    runtime.start(voice=voice)

    local_url = f"http://localhost:{port()}"
    print(f"\n  {core.settings.name} is starting.")
    print(f"  Laptop app:  {local_url}")

    phone_server = None
    if core.settings.get("phone_access"):
        try:
            cert, key = net.ensure_certificate(core.folder)
            phone_server = uvicorn.Server(uvicorn.Config(
                app, host="0.0.0.0", port=phone_port(), ssl_certfile=str(cert),
                ssl_keyfile=str(key), log_level="warning", access_log=False))
            threading.Thread(target=phone_server.run, daemon=True, name="phone-server").start()
            for address in net.lan_addresses():
                print(f"  Phone link:  https://{address}:{phone_port()}  "
                      "(pair the phone on the Security screen first)")
        except Exception as exc:
            print(f"  Phone link is off: {exc}")
    print("  Press Ctrl+C to stop.\n")

    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(local_url)).start()

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port(), log_level="warning", access_log=False))
    try:
        server.run()
    finally:
        if phone_server is not None:
            phone_server.should_exit = True
        runtime.stop()
        core.close()
    return 0
