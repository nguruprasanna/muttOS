"""One contract, three backends. Every StorageBackend must behave the same."""

import uuid

import boto3
import pytest
from moto import mock_aws

from apps.documents.backends.base import StorageNotFound
from apps.documents.backends.local import LocalStorageBackend
from apps.documents.backends.s3 import S3CompatibleStorageBackend
from apps.documents.services import drive_backend
from tests.drive_helpers import connect_drive
from tests.factories import login, make_cms_tenant

FOLDER = ("Finance", "2026-27", "Expenses")


@pytest.fixture
def local_backend(tmp_path):  # type: ignore[no-untyped-def]
    return LocalStorageBackend(tmp_path, uuid.uuid4())


@pytest.fixture
def s3_backend():  # type: ignore[no-untyped-def]
    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(
            Bucket="private-bucket", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
        )
        yield S3CompatibleStorageBackend(client, "private-bucket", uuid.uuid4())


@pytest.fixture
def drive(client, db):  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "drive-contract", name="Drive Contract", owner_email="o@dc.example.test"
    )
    login(client, owner)
    account = connect_drive(client, tenant)
    return drive_backend(tenant, account)


@pytest.fixture(params=["local", "s3", "gdrive"])
def backend(request):  # type: ignore[no-untyped-def]
    return request.getfixturevalue(
        {"local": "local_backend", "s3": "s3_backend", "gdrive": "drive"}[request.param]
    )


def test_put_get_metadata_roundtrip(backend) -> None:  # type: ignore[no-untyped-def]
    content = b"%PDF-1.4 receipt"
    stored = backend.put(FOLDER, "receipt 1.pdf", content, "application/pdf")
    assert stored.size == len(content) and stored.folder == FOLDER
    assert backend.get(stored.provider_file_id) == content
    meta = backend.metadata(stored.provider_file_id)
    assert meta.name == "receipt 1.pdf" and meta.size == len(content)
    assert meta.sha256 == stored.sha256
    assert meta.folder == FOLDER


def test_move_then_delete(backend) -> None:  # type: ignore[no-untyped-def]
    stored = backend.put(FOLDER, "a.pdf", b"%PDF-a", "application/pdf")
    moved = backend.move(stored.provider_file_id, ("Mutt Documents",))
    assert moved.folder == ("Mutt Documents",)
    assert backend.get(moved.provider_file_id) == b"%PDF-a"
    backend.delete(moved.provider_file_id)
    with pytest.raises(StorageNotFound):
        backend.get(moved.provider_file_id)
    backend.delete(moved.provider_file_id)  # idempotent


def test_missing_file_is_not_found(backend) -> None:  # type: ignore[no-untyped-def]
    stored = backend.put(FOLDER, "b.pdf", b"%PDF-b", "application/pdf")
    backend.delete(stored.provider_file_id)
    with pytest.raises(StorageNotFound):
        backend.metadata(stored.provider_file_id)


def test_unsafe_names_are_neutralised(backend) -> None:  # type: ignore[no-untyped-def]
    stored = backend.put(("../../etc",), "../../passwd", b"x", "text/plain")
    assert ".." not in stored.provider_file_id.split("/")
    assert backend.get(stored.provider_file_id) == b"x"


def test_health_check(backend) -> None:  # type: ignore[no-untyped-def]
    assert backend.health_check().ok


def test_large_file_uses_resumable_path_on_drive(drive) -> None:  # type: ignore[no-untyped-def]
    content = b"%PDF-" + b"0" * (6 * 1024 * 1024)
    stored = drive.put(FOLDER, "big.pdf", content, "application/pdf")
    assert drive.get(stored.provider_file_id) == content


def test_local_ids_cannot_escape_tenant_directory(local_backend) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(StorageNotFound):
        local_backend.get("../../../../etc/passwd")
