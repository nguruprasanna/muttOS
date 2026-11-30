"""Platform storage on S3 (production setting), against an in-process S3 (moto)."""

import boto3
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from moto import mock_aws

from apps.documents import services as docs
from apps.documents.models import StorageKind
from apps.onboarding import services as onboarding
from tests.factories import login, make_cms_tenant

PDF = b"%PDF-1.4 s3"


@pytest.fixture
def s3(settings):  # type: ignore[no-untyped-def]
    with mock_aws():
        settings.PLATFORM_STORAGE = "s3"
        settings.S3_PRIVATE_BUCKET = "muttos-private"
        settings.S3_ACCESS_KEY_ID, settings.S3_SECRET_ACCESS_KEY = "test", "test"
        client = boto3.client("s3", region_name=settings.S3_REGION)
        client.create_bucket(
            Bucket="muttos-private",
            CreateBucketConfiguration={"LocationConstraint": settings.S3_REGION},
        )
        yield client


def test_tenant_files_go_to_private_bucket_under_tenant_prefix(s3, db) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = make_cms_tenant("s3-mutt", name="S3 Mutt", owner_email="o@s3.example.test")
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="deed.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    assert stored.backend == StorageKind.S3
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="muttos-private")["Contents"]]
    assert keys and all(k.startswith(f"tenants/{tenant.pk}/Mutt Documents/") for k in keys)
    assert docs.read_file(tenant=tenant, stored=stored) == PDF


def test_verification_evidence_on_s3_streams_through_authorizing_view(s3, client, db) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "s3-ev", name="S3 Evidence", owner_email="o@s3e.example.test", publish=False
    )
    document = onboarding.add_document(
        actor=owner,
        tenant=tenant,
        kind="PAN",
        upload=SimpleUploadedFile("pan.pdf", PDF, content_type="application/pdf"),
    )
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="muttos-private")["Contents"]]
    assert any(k.startswith("evidence/verification/") for k in keys)
    login(client, owner)
    response = client.get(f"/s3-ev/manage/documents/{document.pk}/")
    assert b"".join(response.streaming_content) == PDF
