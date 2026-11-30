"""Fixed-window rate limiting backed by the Django cache (Redis in production)."""

import hashlib

from django.core.cache import cache
from django.http import HttpRequest


def _key(scope: str, identifier: str) -> str:
    digest = hashlib.sha256(identifier.encode()).hexdigest()[:32]
    return f"rl:{scope}:{digest}"


def hit(scope: str, identifier: str, *, limit: int, window_seconds: int) -> bool:
    """Record one hit. Returns True if the caller is still within ``limit``."""
    key = _key(scope, identifier)
    if cache.add(key, 1, timeout=window_seconds):
        count = 1
    else:
        try:
            count = cache.incr(key)
        except ValueError:  # expired between add() and incr()
            cache.set(key, 1, timeout=window_seconds)
            count = 1
    return count <= limit


def client_ip(request: HttpRequest) -> str:
    # REMOTE_ADDR only: the reverse proxy must set it correctly. Trusting
    # X-Forwarded-For blindly would let clients bypass limits.
    return str(request.META.get("REMOTE_ADDR", "unknown"))
