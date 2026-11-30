"""Field-level encryption for secrets at rest (OAuth refresh/access tokens, later
payment-provider credentials).

* Fernet (AES-128-CBC + HMAC-SHA256) via `cryptography`.
* Keys come from FIELD_ENCRYPTION_KEYS (comma-separated, newest first) so keys can be
  rotated: new values are encrypted with the first key, old ones still decrypt.
* Every ciphertext is bound to a context (e.g. "tenant:<uuid>:google_refresh"). Copying a
  ciphertext into another tenant's row makes decryption fail instead of silently
  handing tenant A's Google token to tenant B.
"""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_SEPARATOR = "\x1f"


class DecryptionError(Exception):
    pass


@lru_cache(maxsize=4)
def _fernet(keys: str) -> MultiFernet:
    parts = [k.strip() for k in keys.split(",") if k.strip()]
    if not parts:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS is not configured")
    return MultiFernet([Fernet(k.encode()) for k in parts])


def encrypt(value: str, *, context: str) -> bytes:
    return _fernet(settings.FIELD_ENCRYPTION_KEYS).encrypt(f"{context}{_SEPARATOR}{value}".encode())


def decrypt(token: bytes, *, context: str) -> str:
    try:
        plain = _fernet(settings.FIELD_ENCRYPTION_KEYS).decrypt(bytes(token)).decode()
    except InvalidToken as exc:
        raise DecryptionError("Ciphertext could not be decrypted") from exc
    stored_context, _, value = plain.partition(_SEPARATOR)
    if stored_context != context:
        raise DecryptionError("Ciphertext belongs to a different context")
    return value


def generate_key() -> str:
    return Fernet.generate_key().decode()
