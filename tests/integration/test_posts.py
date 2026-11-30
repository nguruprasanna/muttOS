"""News & events, design & colours, and the mutt admin experience (sign-in, sign-out, roles)."""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from apps.cms import posts
from apps.cms.models import BlogPage, EventPage, TenantSite
from apps.identity.otp import MockOTPProvider
from apps.identity.roles import PlatformRole, Role
from tests.factories import add_member, login, make_cms_tenant, make_user

NEWS = "/news-mutt/manage/news/"


def jpeg(name: str = "p.jpg") -> SimpleUploadedFile:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), (150, 60, 20)).save(buffer, "JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def mutt(db):  # type: ignore[no-untyped-def]
    return make_cms_tenant("news-mutt", name="News Mutt", owner_email="owner@news.example.test")


@pytest.fixture
def editor(mutt):  # type: ignore[no-untyped-def]
    user = make_user("editor@news.example.test")
    add_member(mutt[0], user, Role.CONTENT_EDITOR)
    return user


def post_news(client, **extra):  # type: ignore[no-untyped-def]
    data = {
        "action": "news",
        "news-title": "Aradhana Mahotsava concludes",
        "news-on": "2026-08-20",
        "news-summary": "Three days of pooja and annadhana.",
        "news-text": "Thank you to all devotees.\n\nSee you next year <b>!</b>",
        **extra,
    }
    return client.post(NEWS, data)


# --- News -----------------------------------------------------------------------------------


def test_owner_publishes_news_with_a_photo(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    assert client.get(NEWS).status_code == 200
    response = post_news(client, **{"news-photo": jpeg()})
    assert response.status_code == 302
    assert "News published on the website." in client.get(NEWS).content.decode()
    post = BlogPage.objects.get(title="Aradhana Mahotsava concludes")
    assert post.live and not post.has_unpublished_changes and post.feed_image is not None
    html = str(post.body[0].value)
    assert "<p>Thank you to all devotees.</p>" in html and "&lt;b&gt;" in html  # escaped
    page = client.get(post.url).content.decode()
    assert "Thank you to all devotees." in page
    assert "Aradhana Mahotsava concludes" in client.get("/news-mutt/").content.decode()


def test_news_needs_a_title_and_titles_get_unique_addresses(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    response = post_news(client, **{"news-title": ""})
    assert response.status_code == 200 and "This field is required" in response.content.decode()
    post_news(client)
    post_news(client)
    slugs = sorted(BlogPage.objects.values_list("slug", flat=True))
    assert slugs[-2:] == ["aradhana-mahotsava-concludes", "aradhana-mahotsava-concludes-2"]


def test_editor_writes_drafts_that_the_owner_publishes(client, mutt, editor) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, editor)
    post_news(client)
    post = BlogPage.objects.get(title="Aradhana Mahotsava concludes")
    assert not post.live
    page = client.get(NEWS).content.decode()
    assert "Saved as a draft" in page and "Draft" in page and 'value="publish"' not in page
    assert client.post(NEWS, {"action": "publish", "page": post.pk}).status_code == 403

    login(client, owner)
    assert 'value="publish"' in client.get(NEWS).content.decode()
    client.post(NEWS, {"action": "publish", "page": post.pk})
    post.refresh_from_db()
    assert post.live


def test_editor_may_delete_only_own_drafts(client, mutt, editor) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    posts.add_news(actor=owner, tenant=tenant, title="Live news", text="x")
    live = BlogPage.objects.get(title="Live news")
    login(client, editor)
    assert client.post(NEWS, {"action": "delete", "page": live.pk}).status_code == 403
    post_news(client)
    draft = BlogPage.objects.get(title="Aradhana Mahotsava concludes")
    client.post(NEWS, {"action": "delete", "page": draft.pk})
    assert not BlogPage.objects.filter(pk=draft.pk).exists()
    assert BlogPage.objects.filter(pk=live.pk).exists()


def test_cannot_publish_or_delete_another_mutts_pages(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    other, other_owner = make_cms_tenant(
        "other-news", name="Other", owner_email="o@other-news.example.test"
    )
    posts.add_news(actor=other_owner, tenant=other, title="Theirs", text="x")
    theirs = BlogPage.objects.get(title="Theirs")
    login(client, owner)
    client.post(NEWS, {"action": "delete", "page": theirs.pk})
    client.post(NEWS, {"action": "publish", "page": theirs.pk})
    assert BlogPage.objects.filter(pk=theirs.pk).exists()


# --- Events ---------------------------------------------------------------------------------


def test_owner_adds_a_whole_day_festival_and_a_timed_event(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    day = (timezone.localdate() + timedelta(days=12)).isoformat()
    client.post(
        NEWS,
        {
            "action": "event",
            "event-title": "Rathotsava",
            "event-day": day,
            "event-location": "Car street",
        },
    )
    client.post(
        NEWS,
        {
            "action": "event",
            "event-title": "Bhajan",
            "event-day": day,
            "event-starts_at": "18:30",
            "event-ends_at": "20:00",
        },
    )
    festival, bhajan = (
        EventPage.objects.get(title="Rathotsava"),
        EventPage.objects.get(title="Bhajan"),
    )
    assert festival.live and timezone.localtime(festival.start).hour == 0 and festival.end is None
    assert timezone.localtime(bhajan.start).strftime("%H:%M") == "18:30"
    home = client.get("/news-mutt/").content.decode()
    assert "Rathotsava" in home and "6:30 PM" in home and "12:00 AM" not in home


def test_event_end_must_be_after_start(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    response = client.post(
        NEWS,
        {
            "action": "event",
            "event-title": "Odd",
            "event-day": "2026-12-24",
            "event-starts_at": "18:00",
            "event-ends_at": "17:00",
        },
    )
    assert "end time must be after" in response.content.decode()
    assert not EventPage.objects.filter(title="Odd").exists()


@pytest.mark.parametrize("role", [Role.AUDITOR, Role.SEVA_OPERATOR])
def test_members_without_website_rights_cannot_write(client, mutt, role) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    member = make_user(f"{role.lower()}@news.example.test")
    add_member(tenant, member, role)
    login(client, member)
    assert client.get(NEWS).status_code == 403
    assert post_news(client).status_code == 403


# --- Design & colours -------------------------------------------------------------------------


def test_owner_switches_to_the_white_theme(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    page = client.get("/news-mutt/manage/design/").content.decode()
    assert page.count("<iframe") == 4 and "Pure white" in page
    preview = client.get("/news-mutt/manage/design/preview/?template=PARAMPARA&palette=WHITE")
    assert 'data-template="parampara" data-palette="white"' in preview.content.decode()
    assert "frame-ancestors 'self'" in preview["Content-Security-Policy"]

    client.post("/news-mutt/manage/design/", {"template": "SHANTI", "palette": "WHITE"})
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    assert (home.site_template, home.palette) == ("SHANTI", "WHITE")
    assert 'data-palette="white"' in client.get("/news-mutt/").content.decode()

    client.post("/news-mutt/manage/design/", {"template": "SHANTI", "palette": "NEON"})
    home.refresh_from_db()
    assert home.palette == "WHITE"


def test_editors_cannot_change_the_design(client, mutt, editor) -> None:  # type: ignore[no-untyped-def]
    login(client, editor)
    assert client.get("/news-mutt/manage/design/").status_code == 403
    assert client.get("/news-mutt/manage/design/preview/").status_code == 403
    assert (
        client.post(
            "/news-mutt/manage/design/", {"template": "SHANTI", "palette": "WHITE"}
        ).status_code
        == 403
    )


def test_white_palette_css_exists() -> None:
    from pathlib import Path

    css = Path("static/css/sites.css").read_text()
    assert '[data-palette="white"] {' in css
    assert 'body.site[data-palette="white"][data-template]' in css  # beats template paper colours


# --- Sign-in, sign-out and roles -------------------------------------------------------------


def test_email_code_sign_in_lands_the_owner_on_their_dashboard(
    client, mutt, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/accounts/login/", {"identifier": "owner@news.example.test"})
    response = client.post("/accounts/login/verify/", {"code": MockOTPProvider.outbox[-1][1]})
    assert response.url == "/news-mutt/manage/"


def test_email_code_sign_in_lands_the_team_in_the_studio(
    client, db, django_capture_on_commit_callbacks
) -> None:  # type: ignore[no-untyped-def]
    make_user("t@team.example.test", platform_role=PlatformRole.PLATFORM_TEAM)
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/accounts/login/", {"identifier": "t@team.example.test"})
    response = client.post("/accounts/login/verify/", {"code": MockOTPProvider.outbox[-1][1]})
    assert response.url == "/studio/"


def test_mutt_login_address_and_admin_bar(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    response = client.get("/news-mutt/login/")
    assert response.url == "/accounts/login/?next=%2Fnews-mutt%2Fmanage%2F"
    public = client.get("/news-mutt/").content.decode()
    assert "s-adminbar" not in public and "/news-mutt/login/" in public  # footer link

    login(client, owner)
    assert client.get("/news-mutt/login/").url == "/news-mutt/manage/"
    public = client.get("/news-mutt/").content.decode()
    assert "s-adminbar" in public and "Manage website" in public and "Sign out" in public


def test_console_shows_role_and_a_clear_sign_out(client, mutt, editor) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    page = client.get("/news-mutt/manage/").content.decode()
    assert "Your role: Owner" in page and 'class="side__signout"' in page
    assert "Design &amp; colours" in page or "Design & colours" in page
    assert "Google Drive" in page and "People with access" in page

    login(client, editor)
    page = client.get("/news-mutt/manage/").content.decode()
    assert "Your role: Website editor" in page and "saved as drafts" in page
    assert "Google Drive" not in page and "People with access" not in page
    assert "Design &amp; colours" not in page and "Design & colours" not in page
    assert "News &amp; events" in page or "News & events" in page
