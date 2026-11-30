import time

from celery import shared_task
from django.core.cache import cache

HEARTBEAT_KEY = "worker:heartbeat"


@shared_task(name="core.heartbeat", ignore_result=True)
def heartbeat() -> None:
    """Scheduled by Celery Beat; readiness checks use it to detect stalled workers."""
    cache.set(HEARTBEAT_KEY, time.time(), timeout=3600)
