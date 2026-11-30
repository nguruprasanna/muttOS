"""Photos & videos for mutt websites: the admin screen, the public gallery, permissions."""

import io

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from PIL import Image

from apps.audit.models import AuditEvent
from apps.cms import media
from apps.cms.models import GalleryPage, TenantImage, TenantSite
from apps.identity.models import User
from apps.identity.roles import PlatformRole, Role
from apps.tenants.context import tenant_context
from tests.factories import add_member, login, make_cms_tenant, make_user


def jpeg(name: str = "photo.jpg", size: tuple[int, int] = (1200, 800)) -> SimpleUploadedFile:
    buffer = io.BytesIO()
    Image.new("RGB", size, (180, 80, 30)).save(buffer, "JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def mutt(db):  # type: ignore[no-untyped-def]
    return make_cms_tenant("media-mutt", name="Media Mutt", owner_email="owner@media.example.test")


def url(path: str = "") -> str:
    return f"/media-mutt/manage/media/{path}"


def live_gallery(tenant):  # type: ignore[no-untyped-def]
    return media.gallery_page(tenant).specific


# --- Uploading photos ---------------------------------------------------------------------


def test_owner_uploads_photos_and_they_go_live_as_thumbnails(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    page = client.get(url())
    assert page.status_code == 200 and "Choose photos" in page.content.decode()

    response = client.post(
        url(),
        {"action": "upload", "caption": "Aradhana", "photos": [jpeg("a.jpg"), jpeg("b.jpg")]},
    )
    assert response.status_code == 302
    assert "2 photo(s) added" in client.get(url()).content.decode()
    gallery = live_gallery(tenant)
    assert [g.caption for g in gallery.gallery_images.all()] == ["Aradhana", "Aradhana"]
    collection = TenantSite.objects.get(tenant=tenant).collection
    assert TenantImage.objects.filter(collection=collection).count() == 2
    with tenant_context(tenant):
        assert AuditEvent.objects.filter(action="website.photos_added").exists()

    html = client.get(gallery.url).content.decode()
    # Thumbnails in the grid; the large version only behind the link (opened in the viewer).
    assert html.count("fill-480x360-c80") == 2
    assert html.count('data-full="/media/') == 2 and "max-1600x1200" in html
    assert 'id="lightbox"' in html

    home = client.get("/media-mutt/").content.decode()
    assert "fill-480x360-c80" in home and "All photos & videos" in home


def test_fake_and_oversized_files_are_refused_and_nothing_is_saved(client, mutt, settings) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    fake = SimpleUploadedFile("evil.jpg", b"%PDF-1.4 not a photo", content_type="image/jpeg")
    client.post(url(), {"action": "upload", "photos": [jpeg(), fake]})
    page = client.get(url()).content.decode()
    assert "does not look like a real JPG" in page
    assert not live_gallery(tenant).gallery_images.exists()
    assert not TenantImage.objects.exists()


def test_photo_batches_are_limited(mutt, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    monkeypatch.setattr(media, "MAX_PHOTOS_PER_UPLOAD", 2)
    with pytest.raises(ValidationError, match="at most 2"):
        media.add_photos(actor=owner, tenant=tenant, uploads=[jpeg(), jpeg(), jpeg()])
    with pytest.raises(ValidationError, match="at least one"):
        media.add_photos(actor=owner, tenant=tenant, uploads=[])


def test_decompression_bombs_are_refused(mutt, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    monkeypatch.setattr(media, "MAX_PHOTO_PIXELS", 100 * 100)
    with pytest.raises(ValidationError, match="too large in pixels"):
        media.add_photos(actor=owner, tenant=tenant, uploads=[jpeg(size=(200, 200))])


def test_storage_quota_applies_to_photos(mutt, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from apps.plans import services as plans

    tenant, owner = mutt

    def full(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise plans.QuotaError("Server storage is full")

    monkeypatch.setattr(plans, "check_upload", full)
    with pytest.raises(ValidationError, match="storage is full"):
        media.add_photos(actor=owner, tenant=tenant, uploads=[jpeg()])


def test_caption_cover_and_remove(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    media.add_photos(actor=owner, tenant=tenant, uploads=[jpeg("one.jpg"), jpeg("two.jpg")])
    first, second = media.gallery_for(tenant).photos
    login(client, owner)

    client.post(url(), {"action": "caption", "image": first.image.pk, "caption": "Rathotsava"})
    assert media.gallery_for(tenant).photos[0].caption == "Rathotsava"

    client.post(url(), {"action": "cover", "image": second.image.pk})
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    assert home.hero_image_id == second.image.pk
    assert [p.is_cover for p in media.gallery_for(tenant).photos] == [False, True]

    client.post(url(), {"action": "remove", "image": first.image.pk})
    assert [p.image.pk for p in media.gallery_for(tenant).photos] == [second.image.pk]
    assert not TenantImage.objects.filter(pk=first.image.pk).exists()  # file deleted too
    client.post(url(), {"action": "remove", "image": second.image.pk})
    assert TenantImage.objects.filter(pk=second.image.pk).exists()  # still the cover


def test_cannot_touch_photos_of_another_mutt(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    other, other_owner = make_cms_tenant(
        "other-mutt", name="Other Mutt", owner_email="owner@other.example.test"
    )
    media.add_photos(actor=other_owner, tenant=other, uploads=[jpeg()])
    foreign = media.gallery_for(other).photos[0].image.pk
    login(client, owner)
    client.post(url(), {"action": "cover", "image": foreign})
    client.post(url(), {"action": "remove", "image": foreign})
    assert TenantImage.objects.filter(pk=foreign).exists()
    assert TenantSite.objects.get(tenant=tenant).home_page.specific.hero_image_id != foreign
    assert client.get("/other-mutt/manage/media/").status_code == 403


# --- YouTube ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "link",
    [
        "https://youtu.be/dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42",
        "youtube.com/watch?v=dQw4w9WgXcQ",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
        "dQw4w9WgXcQ",
    ],
)
def test_youtube_links_are_understood(link: str) -> None:
    assert media.parse_youtube(link) == "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "link",
    [
        "",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/channel/UC123",
        "javascript:alert(1)",
        "https://www.youtube.com/watch?v=dQw4w9WgXc<",
    ],
)
def test_other_links_are_refused(link: str) -> None:
    with pytest.raises(ValidationError):
        media.parse_youtube(link)


def test_videos_are_shown_with_a_click_to_play_player(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    client.post(
        url(), {"action": "video", "url": "https://youtu.be/dQw4w9WgXcQ", "title": "Utsava"}
    )
    client.post(url(), {"action": "video", "url": "https://youtu.be/dQw4w9WgXcQ"})
    assert "already in the gallery" in client.get(url()).content.decode()
    client.post(url(), {"action": "video", "url": "https://vimeo.com/123"})
    assert "Please paste a YouTube video link" in client.get(url()).content.decode()

    response = client.get(live_gallery(tenant).url)
    html = response.content.decode()
    assert 'data-youtube="dQw4w9WgXcQ"' in html and "i.ytimg.com/vi/dQw4w9WgXcQ" in html
    assert "<iframe" not in html  # nothing loads from YouTube until a visitor taps play
    csp = response["Content-Security-Policy"]
    assert "https://www.youtube-nocookie.com" in csp and "https://i.ytimg.com" in csp

    client.post(url(), {"action": "remove_video", "video": "dQw4w9WgXcQ"})
    assert not live_gallery(tenant).gallery_videos.exists()


# --- Who may do what ----------------------------------------------------------------------


def test_website_editor_saves_drafts_that_are_not_live(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    editor = make_user("editor@media.example.test")
    add_member(tenant, editor, Role.CONTENT_EDITOR)
    login(client, editor)
    client.post(url(), {"action": "upload", "photos": [jpeg()]})
    page = client.get(url()).content.decode()
    assert "Saved as a draft" in page and "waiting to be published" in page
    assert not GalleryPage.objects.get(pk=live_gallery(tenant).pk).gallery_images.exists()
    assert len(media.gallery_for(tenant).photos) == 1  # the editor sees their draft


@pytest.mark.parametrize("role", [Role.AUDITOR, Role.SEVA_OPERATOR, Role.FINANCE_OPERATOR])
def test_members_without_website_rights_are_refused(client, mutt, role) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    member = make_user(f"{role.lower()}@media.example.test")
    add_member(tenant, member, role)
    login(client, member)
    assert client.get(url()).status_code == 403
    assert client.post(url(), {"action": "upload", "photos": [jpeg()]}).status_code == 403
    assert not TenantImage.objects.exists()


def test_platform_team_manages_photos_for_any_mutt_but_field_volunteers_cannot(
    client, mutt
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    team = make_user("team@builder.example.test", platform_role=PlatformRole.PLATFORM_TEAM)
    login(client, team)
    client.post(url(), {"action": "upload", "photos": [jpeg()]})
    assert len(live_gallery(tenant).gallery_images.all()) == 1
    assert "Back to studio" in client.get(url()).content.decode()

    volunteer = make_user("field@builder.example.test", platform_role=PlatformRole.FIELD_VOLUNTEER)
    login(client, volunteer)
    assert client.get(url()).status_code == 403


def test_anonymous_visitors_are_sent_to_sign_in(client, mutt) -> None:  # type: ignore[no-untyped-def]
    response = client.get(url())
    assert response.status_code == 302 and "/accounts/login/" in response.url


# --- Sign-in routing ----------------------------------------------------------------------


def test_one_sign_in_sends_each_person_to_their_work(client, mutt) -> None:  # type: ignore[no-untyped-def]
    from django.test import RequestFactory

    from apps.identity.views import landing_url

    tenant, owner = mutt
    request = RequestFactory().get("/")
    team = make_user("t@team.example.test", platform_role=PlatformRole.PLATFORM_TEAM)
    volunteer = make_user("v@team.example.test", platform_role=PlatformRole.FIELD_VOLUNTEER)
    nobody = make_user("someone@example.test")
    assert landing_url(request, team) == "/studio/"
    assert landing_url(request, volunteer) == "/field/"
    assert landing_url(request, owner) == "/media-mutt/manage/"
    assert landing_url(request, nobody) in ("/", "http://testserver/")


def test_refusal_page_says_who_is_signed_in_and_offers_to_switch(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    response = client.get("/studio/")
    html = response.content.decode()
    assert response.status_code == 403
    assert "owner@media.example.test" in html and "Sign in with another account" in html
    assert "/media-mutt/manage/" in html  # where this person CAN go
    switched = client.post("/accounts/logout/", {"switch": "1"})
    assert switched.url == "/accounts/login/"
    assert "_auth_user_id" not in client.session


def test_grant_platform_role_command(db) -> None:  # type: ignore[no-untyped-def]
    call_command("grant_platform_role", "Lead@Example.test", "PLATFORM_ADMIN")
    user = User.objects.get(email="lead@example.test")
    assert user.platform_role == PlatformRole.PLATFORM_ADMIN
    call_command("grant_platform_role", "lead@example.test", "NONE")
    user.refresh_from_db()
    assert user.platform_role == ""
