"""E2E fixtures.

The live server thread connects as the RESTRICTED app role (like production web
processes), so RLS applies to every request the browser makes. Test setup in the main
thread runs as the owner role, like an administrator preparing data.
"""

import os
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from django.conf import settings
from django.db.backends.signals import connection_created

from apps.identity.otp import MockOTPProvider

# Playwright's sync API runs an event loop; Django must still allow ORM calls in tests.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")


def _server_threads_use_app_role(sender: Any, connection: Any, **kwargs: Any) -> None:
    if threading.current_thread() is threading.main_thread():
        return
    with connection.cursor() as cursor:
        cursor.execute(f"SET ROLE {connection.ops.quote_name(settings.DB_APP_ROLE)}")


connection_created.connect(_server_threads_use_app_role, dispatch_uid="e2e-app-role")


@pytest.fixture(autouse=True)
def _e2e_db(transactional_db: Any, settings: Any) -> Iterator[None]:
    settings.DEBUG = False
    yield


@pytest.fixture
def otp_login(live_server: Any) -> Any:
    def login(page: Any, email: str) -> None:
        page.goto(f"{live_server.url}/accounts/login/")
        page.get_by_label("Email address").fill(email)
        page.get_by_role("button", name="Email me a code").click()
        page.wait_for_url("**/accounts/login/verify/")
        code = MockOTPProvider.outbox[-1][1]
        page.get_by_label("6-digit code").fill(code)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_load_state()

    return login
