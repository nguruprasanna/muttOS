from apps.audit.service import REDACTED, sanitize


def test_sensitive_keys_are_redacted() -> None:
    data = {
        "password": "x",
        "access_token": "x",
        "otp": "123456",
        "code": "123456",
        "complaint_text": "x",
        "body": "x",
        "bank_account_number": "x",
        "ifsc_code": "x",
        "pan": "ABCDE1234F",
        "aadhaar": "x",
        "message": "x",
    }
    assert all(v == REDACTED for v in sanitize(data).values())


def test_harmless_keys_survive_including_lookalikes() -> None:
    data = {
        "from": "DRAFT",
        "to": "SUBMITTED",
        "panchanga_source": "official",
        "company_type": "trust",
        "role": "AUDITOR",
        "status_code": 200,
    }
    out = sanitize(data)
    assert out["panchanga_source"] == "official"
    assert out["company_type"] == "trust"
    assert out["from"] == "DRAFT"


def test_nested_and_bounded() -> None:
    out = sanitize({"outer": {"secret": "x", "ok": "y" * 1000}, "items": list(range(100))})
    assert out["outer"]["secret"] == REDACTED
    assert len(out["outer"]["ok"]) < 400
    assert len(out["items"]) == 50
