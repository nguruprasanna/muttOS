"""Liveness/readiness endpoints. Responses contain no tenant or personal data."""

import time

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.urls import path
from django.views.decorators.cache import never_cache

from .tasks import HEARTBEAT_KEY


def _check_database() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            return cursor.fetchone() == (1,)
    except Exception:
        return False


def _check_cache() -> bool:
    try:
        cache.set("health:probe", "1", timeout=10)
        return cache.get("health:probe") == "1"
    except Exception:
        return False


def _worker_heartbeat_age() -> float | None:
    try:
        last = cache.get(HEARTBEAT_KEY)
    except Exception:
        return None
    return None if last is None else time.time() - float(last)


@never_cache
def live(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


@never_cache
def ready(request: HttpRequest) -> JsonResponse:
    checks = {"database": _check_database(), "cache": _check_cache()}
    ok = all(checks.values())
    return JsonResponse(
        {"status": "ok" if ok else "fail", "checks": checks}, status=200 if ok else 503
    )


@never_cache
def worker(request: HttpRequest) -> JsonResponse:
    age = _worker_heartbeat_age()
    ok = age is not None and age <= settings.WORKER_HEARTBEAT_MAX_AGE_SECONDS
    return JsonResponse(
        {"status": "ok" if ok else "fail", "heartbeat_age_seconds": age},
        status=200 if ok else 503,
    )


urlpatterns = [
    path("live", live, name="health-live"),
    path("ready", ready, name="health-ready"),
    path("worker", worker, name="health-worker"),
]
