"""
Blob Assistant — At-rest encryption helper (Fernet AES-128-CBC + HMAC-SHA256).
"""

from __future__ import annotations

import logging
import os

from cryptography.fernet import Fernet, InvalidToken

from config.settings import settings

log = logging.getLogger("my_assistant.crypto")

ENV_KEY_NAME = "MY_ASSISTANT_MEMORY_KEY"


class FieldCipher:
    """Encrypts and decrypts text fields transparently when enabled."""

    def __init__(self, enabled: bool = True, key: str | None = None) -> None:
        self.enabled = enabled
        self._fernet: Fernet | None = None
        if enabled:
            self._fernet = self._init_fernet(key)

    def _init_fernet(self, explicit_key: str | None) -> Fernet:
        raw_key = explicit_key or os.environ.get(ENV_KEY_NAME, "").strip()
        if raw_key:
            try:
                return Fernet(raw_key.encode("utf-8"))
            except Exception as exc:
                log.error("Invalid %s: %s — generating a new key", ENV_KEY_NAME, exc)
        new_key = Fernet.generate_key().decode("utf-8")
        settings.save_env(ENV_KEY_NAME, new_key)
        log.info("Generated new encryption key and stored in ~/.my_assistant.env")
        return Fernet(new_key.encode("utf-8"))

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        if not self.enabled or self._fernet is None:
            return plaintext
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"enc:v1:{token}"

    def decrypt(self, stored: str) -> str:
        if not stored:
            return ""
        if not stored.startswith("enc:v1:"):
            return stored
        if self._fernet is None:
            return ""
        token = stored[len("enc:v1:"):].encode("ascii")
        try:
            return self._fernet.decrypt(token).decode("utf-8")
        except InvalidToken:
            log.warning("Failed to decrypt stored field (wrong key or corrupted data)")
            return "[şifreli veri çözülemedi]"
