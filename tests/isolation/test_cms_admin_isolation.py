"""Tenant isolation inside the Wagtail admin.

Wagtail is single-organisation by design, so every admin surface a mutt's staff can
reach is crawled here as tenant A's editor and must not reveal anything of tenant B –
not page titles (including drafts), images, documents, nor allow opening B's objects.
"""

import pytest
from django.core.files.base import ContentFile
from wagtail.models import Page

from apps.cms.models import BlogIndexPage, BlogPage, TenantDocument, TenantImage, TenantSite
from apps.identity import services as membership
from apps.identity.roles import Role
from tests.factories import login, make_cms_tenant, make_user, tiny_png

SECRET = "BETA-SECRET-MARKER"


@pytest.fixture
def world(db):  # type: ignore[no-untyped-def]
    a, owner_a = make_cms_tenant(
        "alpha-site", name="Alpha Site Mutt", owner_email="o@a.example.test"
    )
    b, owner_b = make_cms_tenant(
        "beta-site", name=f"Beta {SECRET} Mutt", owner_email="o@b.example.test"
    )
    site_b = TenantSite.objects.get(tenant=b)
    news_b = site_b.home_page.get_children().type(BlogIndexPage).first().specific
    draft = BlogPage(title=f"Draft {SECRET}", slug="secret-draft", live=False)
    news_b.add_child(instance=draft)
    draft.save_revision()
    image_b = TenantImage.objects.create(
        title=f"Image {SECRET}",
        collection=site_b.collection,
        file=ContentFile(tiny_png(), name="b.png"),
        width=1,
        height=1,
    )
    doc_b = TenantDocument.objects.create(
        title=f"Doc {SECRET}",
        collection=site_b.collection,
        file=ContentFile(b"%PDF-1.4 sample", name="b.pdf"),
    )
    editor_a = make_user("editor@a.example.test")
    membership.grant_role(actor=owner_a, tenant=a, user=editor_a, role=Role.CONTENT_EDITOR)
    return {
        "a": a,
        "b": b,
        "owner_a": owner_a,
        "editor_a": editor_a,
        "site_b": site_b,
        "draft_b": draft,
        "image_b": image_b,
        "doc_b": doc_b,
    }


def _assert_no_leak(client, url: str) -> None:  # type: ignore[no-untyped-def]
    response = client.get(url, follow=True)
    assert SECRET not in response.content.decode(errors="ignore"), url


@pytest.mark.parametrize("who", ["editor_a", "owner_a"])
def test_listing_and_search_surfaces_do_not_leak_other_tenant(client, world, who) -> None:  # type: ignore[no-untyped-def]
    login(client, world[who])
    platform_root = Page.objects.get(depth=2, slug="mutt-sites")
    urls = [
        # Search terms are words from tenant B's titles, never the marker itself
        # (search pages echo the query back).
        "/cms/",
        "/cms/pages/",
        f"/cms/pages/{platform_root.pk}/",
        "/cms/pages/search/?q=Beta",
        "/cms/pages/search/?q=Draft",
        "/cms/choose-page/",
        f"/cms/choose-page/{platform_root.pk}/",
        "/cms/choose-page/search/?q=Draft",
        "/cms/choose-page/search/?q=Beta",
        "/cms/images/",
        "/cms/images/?q=Image",
        "/cms/images/chooser/",
        "/cms/images/chooser/results/?q=Image",
        "/cms/documents/",
        "/cms/documents/?q=Doc",
        "/cms/documents/chooser/",
        "/cms/documents/chooser/results/?q=Doc",
        f"/cms/api/explorer/{platform_root.pk}/",
        "/cms/api/explorer/1/",
    ]
    for url in urls:
        _assert_no_leak(client, url)


@pytest.mark.parametrize("who", ["editor_a", "owner_a"])
def test_other_tenants_objects_cannot_be_opened(client, world, who) -> None:  # type: ignore[no-untyped-def]
    login(client, world[who])
    b_home, draft = world["site_b"].home_page, world["draft_b"]
    for url in [
        f"/cms/pages/{b_home.pk}/",
        f"/cms/pages/{b_home.pk}/edit/",
        f"/cms/pages/{draft.pk}/edit/",
        f"/cms/pages/{draft.pk}/view_draft/",
        f"/cms/pages/{draft.pk}/history/",
        f"/cms/pages/{draft.pk}/delete/",
        f"/cms/pages/{b_home.pk}/add_subpage/",
        f"/cms/pages/{draft.pk}/copy/",
        f"/cms/pages/{draft.pk}/move/",
        f"/cms/pages/{draft.pk}/unpublish/",
        f"/cms/images/{world['image_b'].pk}/",
        f"/cms/images/{world['image_b'].pk}/delete/",
        f"/cms/documents/edit/{world['doc_b'].pk}/",
        f"/cms/documents/delete/{world['doc_b'].pk}/",
        f"/cms/translation/submit/page/{b_home.pk}/",
        f"/cms/api/explorer/{b_home.pk}/",
    ]:
        response = client.get(url)
        assert response.status_code in (302, 403, 404), (url, response.status_code)
        assert SECRET not in response.content.decode(errors="ignore"), url


def test_editor_cannot_publish_or_edit_other_tenant_via_post(client, world) -> None:  # type: ignore[no-untyped-def]
    login(client, world["owner_a"])
    draft = world["draft_b"]
    response = client.post(
        f"/cms/pages/{draft.pk}/edit/", {"title": "hijacked", "slug": "x", "action-publish": "1"}
    )
    assert response.status_code in (302, 403, 404)
    draft.refresh_from_db()
    assert draft.title.startswith("Draft") and not draft.live


@pytest.mark.parametrize(
    "url",
    [
        "/cms/reports/site-history/",
        "/cms/reports/aging-pages/",
        "/cms/reports/locked/",
        "/cms/users/",
        "/cms/groups/",
        "/cms/sites/",
        "/cms/locales/",
        "/cms/collections/",
        "/cms/workflows/list/",
        "/cms/workflows/tasks/index/",
        "/cms/snippets/",
        "/cms/tag-autocomplete/?term=a",
        "/cms/failwhale/",
    ],
)
def test_global_admin_areas_are_denied_to_tenant_staff(client, world, url) -> None:  # type: ignore[no-untyped-def]
    login(client, world["owner_a"])
    assert client.get(url).status_code == 403


def test_password_login_is_never_available(client, db) -> None:  # type: ignore[no-untyped-def]
    response = client.get("/cms/login/")
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")
    assert client.get("/cms/password_reset/").status_code == 302


def test_own_site_is_fully_workable(client, world) -> None:  # type: ignore[no-untyped-def]
    login(client, world["editor_a"])
    home = TenantSite.objects.get(tenant=world["a"]).home_page
    assert client.get(f"/cms/pages/{home.pk}/").status_code == 200
    assert client.get(f"/cms/pages/{home.pk}/edit/").status_code == 200
    assert b"Alpha Site Mutt" in client.get("/cms/pages/", follow=True).content
    assert client.get("/cms/images/").status_code == 200
    assert client.get(f"/cms/api/explorer/{home.pk}/").status_code == 200


def test_staff_without_content_capability_get_no_admin(client, world) -> None:  # type: ignore[no-untyped-def]
    seva = make_user("seva@a.example.test")
    membership.grant_role(
        actor=world["owner_a"], tenant=world["a"], user=seva, role=Role.SEVA_OPERATOR
    )
    login(client, seva)
    response = client.get("/cms/")
    assert response.status_code in (302, 403)
    assert not seva.groups.exists()


def test_superuser_is_unrestricted(client, world) -> None:  # type: ignore[no-untyped-def]
    root = make_user("root@platform.example.test", is_superuser=True, is_staff=True)
    login(client, root)
    assert client.get("/cms/reports/site-history/").status_code == 200
    assert SECRET.encode() in client.get("/cms/pages/search/?q=Draft").content
