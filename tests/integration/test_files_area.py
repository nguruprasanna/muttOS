"""The Files area: platform storage by default, permissions, isolation."""

import pytest
from django.core.files.base import ContentFile

from apps.documents import services as docs
from apps.documents.models import FileStatus, StorageKind
from apps.identity import services as membership
from apps.identity.roles import Role
from tests.factories import login, make_cms_tenant, make_user

PDF = b"%PDF-1.4 sample"


@pytest.fixture
def two(db):  # type: ignore[no-untyped-def]
    a, owner_a = make_cms_tenant("files-a", name="Files A", owner_email="o@fa.example.test")
    b, owner_b = make_cms_tenant("files-b", name="Files B", owner_email="o@fb.example.test")
    return a, owner_a, b, owner_b


def test_upload_list_download_move_delete_on_platform_storage(client, two) -> None:  # type: ignore[no-untyped-def]
    a, owner_a, *_ = two
    login(client, owner_a)
    response = client.post(
        "/files-a/manage/files/",
        {"folder": "documents", "file": ContentFile(PDF, name="trust.pdf")},
    )
    assert response.status_code == 302
    stored = docs.list_files(a)[0]
    assert stored.backend == StorageKind.LOCAL and stored.status == FileStatus.STORED
    assert stored.folder_path == "Mutt Documents"
    page = client.get("/files-a/manage/files/").content.decode()
    assert "trust.pdf" in page and "platform storage" in page
    download = client.get(f"/files-a/manage/files/{stored.pk}/download/")
    assert download.content == PDF and "sandbox" in download["Content-Security-Policy"]
    client.post(f"/files-a/manage/files/{stored.pk}/move/", {"folder": "committees"})
    assert docs.get_file(a, stored.pk).folder_path == "Committees"
    assert client.get(f"/files-a/manage/files/{stored.pk}/download/").content == PDF
    client.post(f"/files-a/manage/files/{stored.pk}/delete/")
    assert docs.get_file(a, stored.pk) is None


def test_files_are_isolated_between_tenants(client, two) -> None:  # type: ignore[no-untyped-def]
    a, owner_a, b, owner_b = two
    stored = docs.store_file(
        tenant=b,
        folder_key="documents",
        name="secret.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    login(client, owner_a)
    assert client.get(f"/files-a/manage/files/{stored.pk}/download/").status_code == 404
    assert client.post(f"/files-a/manage/files/{stored.pk}/delete/").status_code == 404
    assert "secret.pdf" not in client.get("/files-a/manage/files/").content.decode()
    assert client.get(f"/files-b/manage/files/{stored.pk}/download/").status_code == 403


def test_view_only_roles_cannot_change_files(client, two) -> None:  # type: ignore[no-untyped-def]
    a, owner_a, *_ = two
    stored = docs.store_file(
        tenant=a, folder_key="documents", name="a.pdf", content=PDF, mime_type="application/pdf"
    )
    auditor = make_user("aud@fa.example.test")
    membership.grant_role(actor=owner_a, tenant=a, user=auditor, role=Role.AUDITOR)
    login(client, auditor)
    assert client.get(f"/files-a/manage/files/{stored.pk}/download/").status_code == 200
    assert client.post(f"/files-a/manage/files/{stored.pk}/delete/").status_code == 403
    assert (
        client.post(
            "/files-a/manage/files/",
            {"folder": "documents", "file": ContentFile(PDF, name="x.pdf")},
        ).status_code
        == 404
    )
    editor = make_user("ed@fa.example.test")
    membership.grant_role(actor=owner_a, tenant=a, user=editor, role=Role.CONTENT_EDITOR)
    login(client, editor)
    assert client.get("/files-a/manage/files/").status_code == 403


def test_invalid_upload_rejected(client, two) -> None:  # type: ignore[no-untyped-def]
    a, owner_a, *_ = two
    login(client, owner_a)
    response = client.post(
        "/files-a/manage/files/",
        {"folder": "documents", "file": ContentFile(b"MZ\x90 exe", name="x.pdf")},
    )
    assert response.status_code == 200 and "does not look like" in response.content.decode()
    assert docs.list_files(a) == []


def test_financial_year_folders() -> None:
    from datetime import date

    from apps.documents.folders import financial_year, resolve

    assert financial_year(date(2027, 3, 31)) == "2026-27"
    assert financial_year(date(2026, 4, 1)) == "2026-27"
    assert resolve("finance_expenses", date(2026, 11, 30)) == ("Finance", "2026-27", "Expenses")
