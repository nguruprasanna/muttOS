"""Plans (server storage size per payment tier), storage choice, videos."""

from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.documents import services as docs
from apps.documents.models import FileStatus, StorageKind, StorageTarget
from apps.identity import services as membership
from apps.identity.roles import PlatformRole, Role
from apps.plans import services as plans
from apps.plans.models import MB, StoragePlan, TenantPlan
from tests.drive_helpers import connect_drive
from tests.factories import login, make_cms_tenant, make_user

PDF = b"%PDF-1.4 " + b"0" * 1000
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2000
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 2000


@pytest.fixture
def mutt(client, db):  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant("plan-mutt", name="Plan Mutt", owner_email="o@pm.example.test")
    login(client, owner)
    return tenant, owner


@pytest.fixture
def tiny_plan(db):  # type: ignore[no-untyped-def]
    return StoragePlan.objects.create(
        code="tiny", name="Tiny", storage_quota_bytes=3000, max_upload_bytes=2500, allow_video=False
    )


def test_default_plans_exist_and_one_is_default(db) -> None:  # type: ignore[no-untyped-def]
    codes = list(StoragePlan.objects.values_list("code", flat=True))
    assert codes == ["community", "basic", "pro"]
    assert plans.default_plan().code == "community"


def test_unassigned_and_lapsed_tenants_use_default_plan(mutt, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    platform_admin.platform_role = PlatformRole.PLATFORM_ADMIN
    assert plans.plan_for(tenant).code == "community"
    pro = StoragePlan.objects.get(code="pro")
    plans.assign_plan(
        actor=platform_admin,
        tenant=tenant,
        plan=pro,
        valid_until=timezone.localdate() + timedelta(days=30),
    )
    assert plans.plan_for(tenant).code == "pro"
    TenantPlan.objects.filter(tenant=tenant).update(
        valid_until=timezone.localdate() - timedelta(days=1)
    )
    assert plans.plan_for(tenant).code == "community"


def test_only_platform_admins_assign_plans(mutt) -> None:  # type: ignore[no-untyped-def]
    from django.core.exceptions import PermissionDenied

    tenant, owner = mutt
    with pytest.raises(PermissionDenied):
        plans.assign_plan(actor=owner, tenant=tenant, plan=StoragePlan.objects.get(code="pro"))


def test_server_quota_and_largest_file_enforced(mutt, tiny_plan, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    plans.assign_plan(actor=platform_admin, tenant=tenant, plan=tiny_plan)
    with pytest.raises(plans.FileTooLarge, match="largest file"):
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="big.pdf",
            content=b"%PDF-" + b"0" * 2600,
            mime_type="application/pdf",
        )
    docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=b"%PDF-" + b"0" * 2000,
        mime_type="application/pdf",
    )
    with pytest.raises(plans.QuotaError, match="storage is full"):
        docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name="b.pdf",
            content=b"%PDF-" + b"1" * 2000,
            mime_type="application/pdf",
        )
    assert plans.usage(tenant).used == 2005


def test_videos_follow_the_plan(client, mutt, tiny_plan, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    response = client.post(
        "/plan-mutt/manage/files/", {"folder": "sevas", "file": ContentFile(MP4, name="aarti.mp4")}
    )
    assert response.status_code == 302
    stored = docs.list_files(tenant)[0]
    assert stored.mime_type == "video/mp4" and stored.status == FileStatus.STORED
    tiny_plan.storage_quota_bytes = 10 * MB
    tiny_plan.max_upload_bytes = 10 * MB
    tiny_plan.save()
    plans.assign_plan(actor=platform_admin, tenant=tenant, plan=tiny_plan)  # no video
    response = client.post(
        "/plan-mutt/manage/files/",
        {"folder": "sevas", "file": ContentFile(WEBM, name="utsava.webm")},
    )
    assert "Videos are not included" in response.content.decode()


def test_fake_video_rejected(client, mutt) -> None:  # type: ignore[no-untyped-def]
    response = client.post(
        "/plan-mutt/manage/files/",
        {"folder": "sevas", "file": ContentFile(b"MZ\x90 exe" * 10, name="virus.mp4")},
    )
    assert "does not look like" in response.content.decode()


def test_drive_files_do_not_count_against_server_quota(
    client, mutt, tiny_plan, platform_admin
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    plans.assign_plan(actor=platform_admin, tenant=tenant, plan=tiny_plan)
    connect_drive(client, tenant)
    for i in range(3):
        stored = docs.store_file(
            tenant=tenant,
            folder_key="documents",
            name=f"{i}.pdf",
            content=b"%PDF-" + bytes([i]) * 2000,
            mime_type="application/pdf",
        )
        assert stored.backend == StorageKind.GDRIVE
    assert plans.server_usage_bytes(tenant) == 0


def test_storage_choice_server_even_with_drive_connected(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    assert docs.storage_target(tenant) == StorageTarget.SERVER
    connect_drive(client, tenant)
    assert docs.storage_target(tenant) == StorageTarget.GOOGLE_DRIVE  # connecting chooses Drive
    response = client.post("/plan-mutt/manage/files/storage/", {"target": "SERVER"}, follow=True)
    assert "New files will go to: Our server" in response.content.decode()
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="a.pdf",
        content=PDF,
        mime_type="application/pdf",
    )
    assert stored.backend == StorageKind.LOCAL
    client.post("/plan-mutt/manage/files/storage/", {"target": "GOOGLE_DRIVE"})
    stored = docs.store_file(
        tenant=tenant,
        folder_key="documents",
        name="b.pdf",
        content=PDF + b"b",
        mime_type="application/pdf",
    )
    assert stored.backend == StorageKind.GDRIVE
    client.post("/plan-mutt/manage/integrations/google/disconnect/")
    assert docs.storage_target(tenant) == StorageTarget.SERVER


def test_drive_choice_requires_connection_and_manage_capability(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    response = client.post(
        "/plan-mutt/manage/files/storage/", {"target": "GOOGLE_DRIVE"}, follow=True
    )
    assert "Connect Google Drive first" in response.content.decode()
    auditor = make_user("aud@pm.example.test")
    membership.grant_role(actor=owner, tenant=tenant, user=auditor, role=Role.AUDITOR)
    login(client, auditor)
    assert client.post("/plan-mutt/manage/files/storage/", {"target": "SERVER"}).status_code == 403


def test_website_media_counts_and_is_limited_in_wagtail(mutt, tiny_plan, platform_admin) -> None:  # type: ignore[no-untyped-def]
    from wagtail.documents.forms import get_document_form

    from apps.cms.forms import TenantDocumentForm
    from apps.cms.models import TenantDocument, TenantSite

    tenant, owner = mutt
    plans.assign_plan(actor=platform_admin, tenant=tenant, plan=tiny_plan)
    form_class = get_document_form(TenantDocument)
    assert issubclass(form_class, TenantDocumentForm)
    form = form_class(
        data={"title": "Too big"},
        user=owner,
        files={"file": SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * 2600)},
    )
    assert not form.is_valid() and "largest file" in str(form.errors["file"])
    site = TenantSite.objects.get(tenant=tenant)
    TenantDocument.objects.create(
        title="x",
        collection=site.collection,
        file_size=2500,
        file=ContentFile(b"%PDF-x", name="x.pdf"),
    )
    assert plans.server_usage_bytes(tenant) >= 2500


def test_platform_admin_edits_plans_and_assigns(client, mutt, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    basic = StoragePlan.objects.get(code="basic")
    login(client, platform_admin)
    assert client.get("/platform/plans/").status_code == 200
    client.post(
        f"/platform/plans/{basic.pk}/",
        {
            "name": "Basic",
            "price_rupees": 899,
            "storage_gb": 30,
            "max_upload_mb": 150,
            "allow_video": "on",
            "is_active": "on",
        },
    )
    basic.refresh_from_db()
    assert basic.monthly_price_paise == 89900 and basic.storage_quota_bytes == 30 * 1024**3
    client.post(f"/platform/tenants/{tenant.pk}/plan/", {"plan": basic.pk, "note": "UPI ref 123"})
    assert plans.plan_for(tenant).code == "basic"
    login(client, make_user("nobody@example.test"))
    assert client.get("/platform/plans/").status_code == 403


@pytest.mark.as_owner
def test_default_plans_recreated_only_when_none_exist(db) -> None:  # type: ignore[no-untyped-def]
    StoragePlan.objects.all().delete()
    assert plans.default_plan().code == "community"
    assert StoragePlan.objects.count() == 3
    StoragePlan.objects.filter(code="basic").update(name="Renamed by admin")
    plans.ensure_default_plans()
    assert StoragePlan.objects.get(code="basic").name == "Renamed by admin"
