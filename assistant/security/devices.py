"""Device tokens.

Every request to the server must carry a secret token. The laptop has one
main token. Each phone gets its own token when it is paired, and it can be
removed again from the Security screen.
"""

from __future__ import annotations

import hmac
import secrets
import time

from ..crypto import hash_token, new_token
from ..db import Database


class Devices:
    def __init__(self, db: Database):
        self._db = db

    def laptop_token(self) -> str:
        """The laptop's own token. Made on first use."""
        token = self._db.get_secret("laptop_token")
        if token is None:
            token = new_token()
            self._db.put_secret("laptop_token", token)
        return token

    def pair(self, name: str) -> tuple[str, str]:
        """Add a phone. Returns (device id, token). The token is shown only once."""
        device_id = secrets.token_hex(4)
        token = new_token()
        self._db.execute(
            "INSERT INTO devices (id, name, token_hash, created) VALUES (?, ?, ?, ?)",
            (device_id, name.strip()[:40] or "Phone", hash_token(token), time.time()),
        )
        return device_id, token

    def check(self, token: str) -> dict | None:
        """Return the device this token belongs to, or None."""
        if not token:
            return None
        if hmac.compare_digest(token, self.laptop_token()):
            return {"id": "laptop", "name": "Laptop"}
        hashed = hash_token(token)
        rows = self._db.query(
            "SELECT id, name FROM devices WHERE token_hash = ? AND revoked = 0", (hashed,))
        if not rows:
            return None
        self._db.execute("UPDATE devices SET last_seen = ? WHERE id = ?",
                         (time.time(), rows[0]["id"]))
        return rows[0]

    def list(self) -> list[dict]:
        return self._db.query(
            "SELECT id, name, created, last_seen FROM devices WHERE revoked = 0 ORDER BY created")

    def revoke(self, device_id: str) -> None:
        self._db.execute("UPDATE devices SET revoked = 1 WHERE id = ?", (device_id,))
