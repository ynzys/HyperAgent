"""Small, dependency-light TOTP and Web MFA secret helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6
RECOVERY_CODE_COUNT = 10


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    normalized = "".join(str(secret).strip().upper().split())
    if not normalized:
        raise ValueError("TOTP secret is empty")
    return base64.b32decode(normalized + "=" * (-len(normalized) % 8), casefold=True)


def totp_code(secret: str, *, timestamp: float | None = None) -> str:
    counter = int((time.time() if timestamp is None else timestamp) // TOTP_PERIOD_SECONDS)
    digest = hmac.new(_decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % (10 ** TOTP_DIGITS):0{TOTP_DIGITS}d}"


def verify_totp_code(secret: str, code: str, *, timestamp: float | None = None) -> bool:
    normalized = "".join(str(code).strip().split())
    if len(normalized) != TOTP_DIGITS or not normalized.isdigit():
        return False
    current = time.time() if timestamp is None else timestamp
    for delta in (-1, 0, 1):
        if hmac.compare_digest(totp_code(secret, timestamp=current + delta * TOTP_PERIOD_SECONDS), normalized):
            return True
    return False


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    if count < 1 or count > 20:
        raise ValueError("Recovery code count is out of range")
    return [secrets.token_hex(5).upper() for _ in range(count)]


def recovery_code_digest(code: str) -> str:
    normalized = "".join(str(code).strip().upper().replace("-", "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class MfaSecretCipher:
    """Encrypt TOTP secrets with a key kept outside the Web SQLite directory."""

    def __init__(self, database_path: Path) -> None:
        data_dir = Path(database_path).parent
        self.key_path = data_dir.parent / f".{data_dir.name}-web-mfa.key"
        self._fernet = Fernet(self._load_or_create_key())

    def _load_or_create_key(self) -> bytes:
        try:
            value = self.key_path.read_bytes().strip()
            if not value:
                raise RuntimeError("Web MFA encryption key is unavailable")
            Fernet(value)
            return value
        except FileNotFoundError:
            value = Fernet.generate_key()
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                existing = self.key_path.read_bytes().strip()
                try:
                    Fernet(existing)
                except (ValueError, TypeError):
                    raise RuntimeError("Web MFA encryption key is unavailable") from None
                return existing
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(value)
                    handle.flush()
                    os.fsync(handle.fileno())
            except Exception:
                self.key_path.unlink(missing_ok=True)
                raise
            return value
        except (OSError, ValueError):
            raise RuntimeError("Web MFA encryption key is unavailable") from None

    def encrypt(self, secret: str) -> str:
        return self._fernet.encrypt(secret.encode("ascii")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("ascii")
        except (InvalidToken, UnicodeError, ValueError) as exc:
            raise ValueError("Web MFA secret cannot be decrypted") from exc


__all__ = [
    "MfaSecretCipher",
    "RECOVERY_CODE_COUNT",
    "TOTP_DIGITS",
    "TOTP_PERIOD_SECONDS",
    "generate_recovery_codes",
    "generate_totp_secret",
    "recovery_code_digest",
    "totp_code",
    "verify_totp_code",
]
