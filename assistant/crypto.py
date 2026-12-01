"""Encryption for stored data, plus PIN and token hashing.

Private text in the database (transcripts, memory, the action log, the voice
print and face data) is encrypted with one storage key. The key is kept in the
operating system keychain, or in a file inside the data folder if the keychain
cannot be used.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import env

KEYCHAIN_SERVICE = "personal-voice-assistant"
KEYCHAIN_USER = "storage-key"


def _key_from_keychain() -> bytes | None:
    """Read the storage key from the OS keychain. Create it the first time."""
    try:
        import keyring

        value = keyring.get_password(KEYCHAIN_SERVICE, KEYCHAIN_USER)
        if value is None:
            value = Fernet.generate_key().decode()
            keyring.set_password(KEYCHAIN_SERVICE, KEYCHAIN_USER, value)
        return value.encode()
    except Exception:
        # No keychain on this system, or access was refused.
        return None


def load_storage_key(folder: Path) -> bytes:
    """Return the key used to encrypt the database."""
    key_file = folder / "storage.key"
    if key_file.exists():
        return key_file.read_bytes().strip()
    if env("KEY_STORE", "keychain") == "keychain":
        key = _key_from_keychain()
        if key:
            return key
    key = Fernet.generate_key()
    key_file.write_bytes(key)
    os.chmod(key_file, 0o600)
    return key


class Cipher:
    """Encrypts and decrypts small pieces of text or bytes."""

    def __init__(self, key: bytes):
        self._fernet = Fernet(key)

    def enc(self, text: str) -> str:
        return self._fernet.encrypt(text.encode("utf-8")).decode("ascii")

    def dec(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return ""

    def enc_bytes(self, data: bytes) -> str:
        return self._fernet.encrypt(data).decode("ascii")

    def dec_bytes(self, token: str) -> bytes:
        try:
            return self._fernet.decrypt(token.encode("ascii"))
        except (InvalidToken, ValueError):
            return b""


# --- PIN ---------------------------------------------------------------

def hash_pin(pin: str) -> str:
    """Hash a PIN with a random salt. Only the hash is stored."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_pin(pin: str, stored: str) -> bool:
    try:
        salt_b64, digest_b64 = stored.split("$", 1)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except ValueError:
        return False
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest, expected)


# --- Tokens ------------------------------------------------------------

def new_token() -> str:
    """A long random secret for one device."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
