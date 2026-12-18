"""Symmetric encryption wrapper (Fernet) for OAuth tokens stored at rest."""

from __future__ import annotations

from cryptography.fernet import Fernet


class TokenCipher:
    """Encrypts and decrypts sensitive tokens using a 44-char Fernet key."""

    def __init__(self, encryption_key: str) -> None:
        self._fernet = Fernet(encryption_key.encode("ascii"))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
