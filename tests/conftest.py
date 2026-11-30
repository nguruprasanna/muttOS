"""Shared fixtures.

IMPORTANT: every test that uses the database runs as the restricted runtime role
(``SET LOCAL ROLE muttos_app``) unless marked ``@pytest.mark.as_owner``. This means the
whole suite exercises PostgreSQL Row-Level Security exactly as production does, not
just the dedicated isolation tests.
"""

import importlib.util
from collections.abc import Iterator

import pytest
from django.conf import settings
from django.db import connection

from apps.identity.otp import MockOTPProvider
from apps.identity.roles import PlatformRole, Role

from .factories import add_member, make_tenant, make_user

# Browser tests need Playwright, which only the `e2e` image installs (make test-e2e).
collect_ignore = [] if importlib.util.find_spec("playwright") else ["e2e"]


@pytest.fixture(autouse=True)
def _run_as_app_role(request: pytest.FixtureRequest) -> Iterator[None]:
    if "db" not in request.fixturenames or request.node.get_closest_marker("as_owner"):
        yield
        return
    request.getfixturevalue("db")
    with connection.cursor() as cursor:
        cursor.execute(f"SET LOCAL ROLE {connection.ops.quote_name(settings.DB_APP_ROLE)}")
    yield


@pytest.fixture(autouse=True)
def _clear_state() -> Iterator[None]:
    from django.core.cache import cache

    MockOTPProvider.outbox.clear()
    cache.clear()
    yield
    MockOTPProvider.outbox.clear()


@pytest.fixture(autouse=True)
def _isolated_file_storage(settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    settings.GOOGLE_DRIVE_FAKE_ROOT = tmp_path / "fake-google"


@pytest.fixture(autouse=True)
def _no_backoff_sleep(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from apps.integrations import google

    monkeypatch.setattr(google, "sleep", lambda _seconds: None)


@pytest.fixture
def tenant_a(db):  # type: ignore[no-untyped-def]
    return make_tenant("alpha-mutt", name="Alpha Sample Mutt")


@pytest.fixture
def tenant_b(db):  # type: ignore[no-untyped-def]
    return make_tenant("beta-mutt", name="Beta Sample Mutt")


@pytest.fixture
def owner_a(tenant_a):  # type: ignore[no-untyped-def]
    user = make_user("owner@alpha.example.test")
    add_member(tenant_a, user, Role.TENANT_OWNER)
    return user


@pytest.fixture
def owner_b(tenant_b):  # type: ignore[no-untyped-def]
    user = make_user("owner@beta.example.test")
    add_member(tenant_b, user, Role.TENANT_OWNER)
    return user


@pytest.fixture
def platform_admin(db):  # type: ignore[no-untyped-def]
    return make_user("admin@platform.example.test", platform_role=PlatformRole.PLATFORM_ADMIN)
