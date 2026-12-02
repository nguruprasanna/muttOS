"""The demo server's settings keep production's safety checks except the three
documented demo relaxations (docs/deploy-demo.md). Each import runs in a fresh
interpreter so module-level checks really execute."""

import os
import subprocess
import sys

import pytest

SAFE = {
    "DJANGO_SECRET_KEY": "x" * 60,
    "OTP_PROVIDER": "email",
    "FIELD_ENCRYPTION_KEYS": "k",
    "SOCIAL_LOGIN_MODE": "disabled",
    "EMAIL_HOST": "mailpit",
    "PAYMENTS_MOCK_ENABLED": "true",
    "GOOGLE_DRIVE_MODE": "fake",
}


def _import(module: str, **overrides: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, **SAFE, **overrides}
    return subprocess.run(  # noqa: S603 - fixed module names from this test only
        [sys.executable, "-c", f"import {module} as s; print(s.TENANT_HOST_ROUTING_ENABLED)"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_demo_allows_mailpit_test_gateway_and_drive_simulation() -> None:
    result = _import("config.settings.demo")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"  # path routing: one host name


def test_production_still_refuses_the_demo_relaxations() -> None:
    result = _import("config.settings.prod")
    assert result.returncode != 0
    assert "not allowed in production" in result.stderr or "real SMTP" in result.stderr


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"EMAIL_HOST": "smtp.example.com"}, "only to its own Mailpit"),
        ({"SOCIAL_LOGIN_MODE": "fake"}, "not allowed in production"),
        ({"OTP_PROVIDER": "mock"}, "OTP_PROVIDER=mock"),
        ({"DJANGO_SECRET_KEY": "short"}, "DJANGO_SECRET_KEY"),
    ],
)
def test_demo_refuses_unsafe_configuration(overrides: dict[str, str], message: str) -> None:
    result = _import("config.settings.demo", **overrides)
    assert result.returncode != 0 and message in result.stderr
