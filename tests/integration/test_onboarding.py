"""Registration, evidence, field onboarding and platform verification."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.audit.models import AuditEvent
from apps.identity.permissions import has_capability
from apps.identity.roles import Capability, PlatformRole, Role
from apps.onboarding import services
from apps.onboarding.models import FieldAssignment, TenantProfile, VerificationDocument
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant, TenantStatus
from tests.factories import login, make_user

PDF = b"%PDF-1.4\n% sample\n"


def pdf(name="doc.pdf", content=PDF):  # type: ignore[no-untyped-def]
    return SimpleUploadedFile(name, content, content_type="application/pdf")


@pytest.fixture
def volunteer(db):  # type: ignore[no-untyped-def]
    return make_user("vol@platform.example.test", platform_role=PlatformRole.FIELD_VOLUNTEER)


@pytest.fixture
def registered(client, db):  # type: ignore[no-untyped-def]
    user = make_user("founder@n.example.test")
    login(client, user)
    response = client.post(
        "/register/",
        {
            "name": "Nava Sample Mutt",
            "locality": "Nava Town",
            "state": "Karnataka",
            "slug": "",
            "default_language": "kn",
            "representative_name": "Founder",
            "contact_phone": "98450 11111",
        },
    )
    tenant = Tenant.objects.get(name="Nava Sample Mutt")
    assert response.status_code == 302 and response.url == f"/{tenant.primary_slug}/manage/"
    return tenant, user


def test_self_registration_creates_draft_site_profile_and_owner(registered) -> None:  # type: ignore[no-untyped-def]
    tenant, user = registered
    assert tenant.primary_slug == "nava-town" and tenant.status == TenantStatus.DRAFT
    assert has_capability(user, tenant, Capability.TENANT_MANAGE_MEMBERS)
    profile = services.get_profile(tenant)
    assert profile.contact_phone == "+919845011111" and profile.source == "SELF"
    assert tenant.cms_site.home_page.title == "Nava Sample Mutt"


def test_registration_requires_login(client, db) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/register/").status_code == 302


def test_auto_slug_avoids_collisions(client, registered) -> None:  # type: ignore[no-untyped-def]
    client.post(
        "/register/",
        {
            "name": "Second",
            "locality": "Nava Town",
            "state": "Karnataka",
            "default_language": "en",
            "representative_name": "X",
        },
    )
    assert Tenant.objects.filter(primary_slug="nava-town-2").exists()


def test_owner_uploads_and_downloads_evidence(client, registered) -> None:  # type: ignore[no-untyped-def]
    tenant, user = registered
    response = client.post(
        f"/{tenant.primary_slug}/manage/documents/",
        {"kind": "AFFILIATION_LETTER", "file": pdf(), "note": "x"},
    )
    assert response.status_code == 302
    document = services.list_documents(tenant)[0]
    assert document.size == len(PDF) and document.content_type == "application/pdf"
    response = client.get(f"/{tenant.primary_slug}/manage/documents/{document.pk}/")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == PDF
    assert response["Content-Disposition"].startswith("attachment")
    assert "sandbox" in response["Content-Security-Policy"]
    # Private files are never reachable under /media/.
    assert client.get(f"/media/{document.file.name}").status_code == 404


@pytest.mark.parametrize(
    ("name", "content", "msg"),
    [
        ("fake.pdf", b"MZ\x90\x00 not a pdf", "does not look like"),
        ("script.html", b"<script>", "PDF, JPG or PNG"),
        ("big.pdf", PDF + b"0" * (11 * 1024 * 1024), "too large"),
    ],
)
def test_bad_uploads_rejected(client, registered, name, content, msg) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = registered
    response = client.post(
        f"/{tenant.primary_slug}/manage/documents/", {"kind": "OTHER", "file": pdf(name, content)}
    )
    assert response.status_code == 200 and msg in response.content.decode()
    assert services.list_documents(tenant) == []


def test_evidence_isolated_from_other_tenants_and_lesser_roles(client, registered) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = registered
    doc = services.add_document(actor=owner, tenant=tenant, kind="PAN", upload=pdf())
    other_owner = make_user("other@n.example.test")
    other = services.register_self(
        user=other_owner,
        data={
            "name": "Other",
            "slug": "other-mutt",
            "locality": "O",
            "state": "Kerala",
            "default_language": "en",
            "representative_name": "O",
        },
    )
    login(client, other_owner)
    # Other tenant's owner, own tenant path with foreign document id → not found.
    assert client.get(f"/other-mutt/manage/documents/{doc.pk}/").status_code == 404
    assert client.get(f"/{tenant.primary_slug}/manage/documents/{doc.pk}/").status_code == 403
    editor = make_user("editor@n.example.test")
    from apps.identity.services import grant_role

    grant_role(actor=owner, tenant=tenant, user=editor, role=Role.CONTENT_EDITOR)
    login(client, editor)
    assert client.get(f"/{tenant.primary_slug}/manage/documents/{doc.pk}/").status_code == 403
    assert client.get(f"/{tenant.primary_slug}/manage/profile/").status_code == 403
    assert other.pk != tenant.pk


def test_profile_update_audits_field_names_not_values(client, registered) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = registered
    response = client.post(
        f"/{tenant.primary_slug}/manage/profile/",
        {
            "representative_name": "Founder",
            "contact_phone": "9845022222",
            "contact_email": "secret-person@example.test",
            "legal_entity_type": "PUBLIC_TRUST",
        },
    )
    assert response.status_code == 302
    with tenant_context(tenant):
        event = AuditEvent.objects.filter(action="onboarding.profile_updated").get()
    assert "contact_email" in event.safe_metadata["fields"]
    assert "secret-person" not in str(event.safe_metadata)


def test_field_volunteer_flow_and_handover(client, volunteer, platform_admin) -> None:  # type: ignore[no-untyped-def]
    login(client, volunteer)
    response = client.post(
        "/field/new/",
        {
            "name": "Field Sample Mutt",
            "locality": "Village",
            "state": "Karnataka",
            "slug": "field-sample",
            "default_language": "kn",
            "representative_name": "Archaka",
            "latitude": "12.300000",
            "longitude": "76.650000",
        },
    )
    tenant = Tenant.objects.get(primary_slug="field-sample")
    assert response.status_code == 302
    assert FieldAssignment.objects.get(tenant=tenant).volunteer == volunteer
    with tenant_context(tenant):
        assert str(TenantProfile.objects.get().latitude) == "12.300000"
    # No owner yet; the volunteer manages the draft.
    assert (
        client.post(
            f"/field/{tenant.pk}/", {"kind": "FIELD_PHOTO", "file": pdf("p.pdf")}
        ).status_code
        == 302
    )
    assert client.post(f"/field/{tenant.pk}/submit/").status_code == 302
    tenant.refresh_from_db()
    assert tenant.status == TenantStatus.SUBMITTED
    # After submission the volunteer can no longer change anything.
    assert client.post(f"/field/{tenant.pk}/", {"kind": "OTHER", "file": pdf()}).status_code == 403

    login(client, platform_admin)
    assert client.get(f"/platform/verification/{tenant.pk}/").status_code == 200
    client.post(f"/platform/verification/{tenant.pk}/action/", {"action": "start_review"})
    client.post(
        f"/platform/verification/{tenant.pk}/owner/",
        {"email": "rep@field.example.test", "name": "Rep"},
    )
    client.post(f"/platform/verification/{tenant.pk}/action/", {"action": "verify"})
    tenant.refresh_from_db()
    assert tenant.status == TenantStatus.VERIFIED
    from apps.identity.models import User

    rep = User.objects.get(email="rep@field.example.test")
    assert has_capability(rep, tenant, Capability.TENANT_MANAGE_PROFILE)
    with tenant_context(tenant):
        assert AuditEvent.objects.filter(action="verification.viewed").exists()


def test_other_volunteer_cannot_see_field_record(client, volunteer) -> None:  # type: ignore[no-untyped-def]
    tenant = services.register_by_field_volunteer(
        volunteer=volunteer,
        data={
            "name": "F",
            "slug": "f-mutt",
            "locality": "L",
            "state": "Goa",
            "default_language": "en",
            "representative_name": "R",
        },
    )
    other = make_user("vol2@platform.example.test", platform_role=PlatformRole.FIELD_VOLUNTEER)
    login(client, other)
    assert client.get(f"/field/{tenant.pk}/").status_code == 404
    assert client.post(f"/field/{tenant.pk}/submit/").status_code == 404


def test_owner_assignment_rules(volunteer, platform_admin, registered) -> None:  # type: ignore[no-untyped-def]
    from apps.identity.services import MembershipError

    tenant, _ = registered
    tenant.status = TenantStatus.UNDER_REVIEW
    tenant.save()
    with pytest.raises(MembershipError):  # self-registered mutt already has an owner
        services.assign_owner(actor=platform_admin, tenant=tenant, email="x@example.test")
    from django.core.exceptions import PermissionDenied

    with pytest.raises(PermissionDenied):
        services.assign_owner(actor=volunteer, tenant=tenant, email="x@example.test")


@pytest.mark.parametrize("path", ["/platform/verification/", "/field/"])
def test_platform_pages_need_platform_roles(client, registered, path) -> None:  # type: ignore[no-untyped-def]
    _, owner = registered
    assert client.get(path).status_code == 403


def test_reviewer_can_return_with_reason_shown_to_mutt(client, registered, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = registered
    client.post(f"/{tenant.primary_slug}/manage/submit/")
    login(client, platform_admin)
    client.post(
        f"/platform/verification/{tenant.pk}/action/",
        {"action": "return", "reason": "Please add the trust deed"},
    )
    login(client, owner)
    page = client.get(f"/{tenant.primary_slug}/manage/").content.decode()
    assert "Please add the trust deed" in page


def test_evidence_files_deleted_with_record(registered) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = registered
    doc = services.add_document(actor=owner, tenant=tenant, kind="PAN", upload=pdf())
    storage, name = doc.file.storage, doc.file.name
    assert storage.exists(name)
    with tenant_context(tenant):
        VerificationDocument.objects.get(pk=doc.pk).delete()
    assert not storage.exists(name)
