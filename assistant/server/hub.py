"""Live connections to the app (WebSockets).

Every event from the assistant (state, transcript, actions) is pushed to the
connected apps. Spoken replies for a phone are pushed to that phone as sound.
"""

from __future__ import annotations

import asyncio
import json

from ..audio.io import to_wav


class Connection:
    def __init__(self, device: str, local: bool, socket, loop: asyncio.AbstractEventLoop):
        self.device = device
        self.local = local
        self.socket = socket
        self._loop = loop
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=400)

    def push(self, item) -> None:
        """Queue an event (dict) or sound (bytes). Safe to call from any thread."""
        try:
            self._loop.call_soon_threadsafe(self._put, item)
        except RuntimeError:
            pass   # the connection's loop has closed

    def _put(self, item) -> None:
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            pass   # a stuck app must not slow the assistant down

    async def pump(self) -> None:
        """Send queued items until the connection closes."""
        while True:
            item = await self._queue.get()
            if item is None:
                await self.socket.close()
                return
            if isinstance(item, bytes):
                await self.socket.send_bytes(item)
            else:
                await self.socket.send_text(json.dumps(item, ensure_ascii=False, default=str))


class Hub:
    def __init__(self, core):
        self._connections: list[Connection] = []
        self.talks: dict = {}            # device id -> its spoken conversation (see talk.py)
        core.events.subscribe(self.broadcast)

    def add(self, connection: Connection) -> None:
        self._connections.append(connection)

    def remove(self, connection: Connection) -> None:
        if connection in self._connections:
            self._connections.remove(connection)

    def broadcast(self, event: dict) -> None:
        for connection in list(self._connections):
            # Microphone level updates are frequent and only useful on the laptop.
            if event["type"] in ("level", "mic_level", "wake_heard") and not connection.local:
                continue
            connection.push(event)

    def send(self, device: str, item) -> None:
        """Send an event (dict) or sound (bytes) to every open app of one device."""
        for connection in list(self._connections):
            if connection.device == device:
                connection.push(item)

    def connected(self, device: str) -> bool:
        return any(c.device == device for c in self._connections)

    def devices_online(self) -> set[str]:
        return {c.device for c in self._connections}

    def sound_sender(self, device: str):
        """A "play" function that sends each spoken sentence to one device."""
        def play(samples, rate) -> None:
            data = to_wav(samples, rate)
            for connection in list(self._connections):
                if connection.device == device:
                    connection.push(data)
        return play

    def kick(self, device: str) -> None:
        """Close the connections of a device that was removed."""
        for connection in list(self._connections):
            if connection.device == device:
                connection.push(None)
