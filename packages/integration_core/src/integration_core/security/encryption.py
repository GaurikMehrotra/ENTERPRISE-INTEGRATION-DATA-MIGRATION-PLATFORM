"""Encryption-provider abstraction for credentials at rest."""

from __future__ import annotations

import base64
import hashlib
from typing import Protocol, runtime_checkable

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..errors import SecurityViolation


@runtime_checkable
class EncryptionProvider(Protocol):
    key_id: str

    def encrypt(self, plaintext: bytes, *, associated_data: bytes = b"") -> bytes: ...

    def decrypt(self, ciphertext: bytes, *, associated_data: bytes = b"") -> bytes: ...


class FernetEncryptionProvider:
    """AES-128-CBC + HMAC-SHA256 (Fernet) with key rotation via MultiFernet.

    ``keys[0]`` encrypts; every key can decrypt, so keys can be rotated by prepending a
    new key and re-encrypting at leisure (see :meth:`rotate`). Associated data (e.g. the
    tenant id + credential id) is bound by prefixing a hash inside the ciphertext, so a
    ciphertext copied to another tenant's row fails to decrypt.
    """

    def __init__(self, keys: list[str]) -> None:
        if not keys:
            raise ValueError("At least one encryption key is required")
        self._fernet = MultiFernet([Fernet(k.encode() if isinstance(k, str) else k) for k in keys])
        self.key_id = hashlib.sha256(keys[0].encode()).hexdigest()[:12]

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()

    @staticmethod
    def _ad(associated_data: bytes) -> bytes:
        return hashlib.sha256(associated_data).digest()

    def encrypt(self, plaintext: bytes, *, associated_data: bytes = b"") -> bytes:
        return self._fernet.encrypt(self._ad(associated_data) + plaintext)

    def decrypt(self, ciphertext: bytes, *, associated_data: bytes = b"") -> bytes:
        try:
            data = self._fernet.decrypt(ciphertext)
        except InvalidToken:
            raise SecurityViolation("Credential could not be decrypted") from None
        ad, body = data[:32], data[32:]
        if ad != self._ad(associated_data):
            raise SecurityViolation("Credential is bound to a different owner")
        return body

    def rotate(self, ciphertext: bytes) -> bytes:
        return self._fernet.rotate(ciphertext)


def derive_fernet_key(secret: str) -> str:
    """Derive a Fernet key from an arbitrary secret (development convenience only)."""
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()).decode()
