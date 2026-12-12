"""Short-lived public operational status. Never a quote, never overrides stored evidence."""

from datetime import date
from django.core.cache import cache
from django.utils import timezone
from redis.exceptions import RedisError
from .provider import SUPPORTED


def key(src, dst, day):
    return (
        f"fx:ecb:v1:{src}:{dst}:{day.isoformat()}"
        if src == "EUR" and dst in SUPPORTED and type(day) is date
        else None
    )


def note(src, dst, day, code):
    k = key(src, dst, day)
    if k is None:
        return
    try:
        if code is None:
            cache.delete(k)
        elif code in {
            "invalid_source",
            "provider_unavailable",
            "historical_rate_missing",
        }:
            cache.set(k, {"code": code, "checked_at": timezone.now().isoformat()}, 3600)
    except (RedisError, OSError):
        pass  # diagnostic availability must not block cash posting


def recent(src, dst, day):
    k = key(src, dst, day)
    if k is None:
        return None
    try:
        return cache.get(k)
    except (RedisError, OSError):
        return None
