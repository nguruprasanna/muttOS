"""Public tenant websites served from Wagtail."""

import pytest
from django.contrib.auth.models import Group
from wagtail.models import GroupPagePermission, Locale, Workflow

from apps.cms.models import (
    AboutPage,
    BlogIndexPage,
    BlogPage,
    TenantHomePage,
    TenantPageForm,
    TenantSite,
)
from apps.cms.provisioning import enable_language
from apps.identity import services as membership
from apps.identity.roles import Role
from apps.tenants import services as lifecycle
from tests.factories import login, make_cms_tenant, make_user


@pytest.fixture
def site(db):  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "gamma-site", name="Gamma Sample Mutt", owner_email="o@g.example.test", language="kn"
    )
    return tenant, owner, TenantSite.objects.get(tenant=tenant)


def _publish_post(site_obj, title="Sample news", slug="sample-news"):  # type: ignore[no-untyped-def]
    news = site_obj.home_page.get_children().type(BlogIndexPage).first().specific
    post = BlogPage(title=title, slug=slug, intro="Hello")
    news.add_child(instance=post)
    post.save_revision().publish()
    return post


def test_provisioning_builds_site_groups_and_workflow(site) -> None:  # type: ignore[no-untyped-def]
    tenant, owner, s = site
    assert s.languages == ["kn"] and s.home_page.locale.language_code == "kn"
    children = {c.slug: c.live for c in s.home_page.get_children()}
    assert children == {"events": True, "news": True, "photos": True, "about": False}
    assert GroupPagePermission.objects.filter(
        page=s.home_page, group=s.publishers_group, permission__codename="publish_page"
    ).exists()
    assert not GroupPagePermission.objects.filter(
        page=s.home_page, group=s.editors_group, permission__codename="publish_page"
    ).exists()
    assert Workflow.objects.filter(workflow_pages__page=s.home_page).exists()
    assert set(owner.groups.all()) == {s.editors_group, s.publishers_group}
    assert not Group.objects.filter(name__in=["Moderators", "Editors"]).exists()


def test_public_pages_served_under_tenant_path(client, site) -> None:  # type: ignore[no-untyped-def]
    _, _, s = site
    _publish_post(s)
    assert client.get("/gamma-site/").status_code == 200
    assert client.get("/gamma-site/news/").status_code == 200
    response = client.get("/gamma-site/news/sample-news/")
    assert response.status_code == 200 and b"Sample news" in response.content
    assert client.get("/gamma-site/about/").status_code == 404  # draft
    assert client.get("/gamma-site/does-not-exist/").status_code == 404


def test_page_urls_follow_tenant_address_in_both_modes(client, site) -> None:  # type: ignore[no-untyped-def]
    _, _, s = site
    post = _publish_post(s)
    assert post.url == "/gamma-site/news/sample-news/"
    response = client.get("/news/sample-news/", HTTP_HOST="gamma-site.testserver.local")
    assert response.status_code == 200
    assert b'href="/news/"' in response.content  # host-mode menu links


def test_unpublished_tenant_site_is_preview_only(client, db) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "draft-site", name="Draft Site", owner_email="o@d.example.test", publish=False
    )
    assert client.get("/draft-site/").status_code == 404
    assert client.get("/draft-site/events/").status_code == 404
    login(client, owner)
    response = client.get("/draft-site/")
    assert response.status_code == 200 and b"Preview" in response.content


def test_other_tenants_pages_unreachable_through_this_tenants_address(client, site) -> None:  # type: ignore[no-untyped-def]
    other, _ = make_cms_tenant("delta-site", name="Delta", owner_email="o@x.example.test")
    other_site = TenantSite.objects.get(tenant=other)
    _publish_post(other_site, title="Delta only", slug="delta-only")
    assert client.get("/delta-site/news/delta-only/").status_code == 200
    assert client.get("/gamma-site/news/delta-only/").status_code == 404
    assert (
        client.get("/news/delta-only/", HTTP_HOST="gamma-site.testserver.local").status_code == 404
    )


def test_platform_tree_is_never_served_globally(client, site) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/mutt-sites/").status_code == 404


def test_slug_change_moves_site_and_redirects(client, site) -> None:  # type: ignore[no-untyped-def]
    tenant, owner, s = site
    post = _publish_post(s)
    lifecycle.change_primary_slug(tenant, "gamma-new", actor=owner)
    post.refresh_from_db()
    assert BlogPage.objects.get(pk=post.pk).url == "/gamma-new/news/sample-news/"
    assert client.get("/gamma-new/news/sample-news/").status_code == 200
    response = client.get("/gamma-site/news/sample-news/")
    assert response.status_code == 301 and response.url == "/gamma-new/news/sample-news/"
    assert TenantHomePage.objects.get(pk=s.home_page.pk).slug == "gamma-new"


def test_second_language_is_draft_until_published(client, site) -> None:  # type: ignore[no-untyped-def]
    tenant, owner, s = site
    translated = enable_language(tenant, "en", actor=owner)
    assert translated.locale.language_code == "en" and not translated.live
    assert TenantSite.objects.get(pk=s.pk).languages == ["kn", "en"]
    assert client.get("/gamma-site/en/").status_code == 404
    translated.save_revision().publish()
    response = client.get("/gamma-site/en/")
    assert response.status_code == 200
    assert TenantHomePage.objects.get(pk=translated.pk).url == "/gamma-site/en/"
    home = client.get("/gamma-site/").content.decode()
    assert 'hreflang="en"' in home and 'href="/gamma-site/en/"' in home
    # Editors can work on the new language tree.
    assert owner.has_perm("wagtailadmin.access_admin")
    assert Locale.objects.filter(language_code="en").exists()


def test_enable_language_requires_publish_capability(site) -> None:  # type: ignore[no-untyped-def]
    from django.core.exceptions import PermissionDenied

    tenant, owner, _ = site
    editor = make_user("ed@g.example.test")
    membership.grant_role(actor=owner, tenant=tenant, user=editor, role=Role.CONTENT_EDITOR)
    with pytest.raises(PermissionDenied):
        enable_language(tenant, "en", actor=editor)


@pytest.mark.parametrize("slug", ["manage", "kn", "en"])
def test_reserved_child_slugs_rejected_under_home(site, slug) -> None:  # type: ignore[no-untyped-def]
    _, _, s = site
    form_class = AboutPage.get_edit_handler().get_form_class()
    assert issubclass(form_class, TenantPageForm)
    form = form_class(
        data={"title": "X", "slug": slug, "body-count": "0"},
        instance=AboutPage(),
        parent_page=s.home_page,
        for_user=None,
    )
    form.is_valid()
    assert "slug" in form.errors


def test_cms_access_follows_roles_and_suspension(site, platform_admin) -> None:  # type: ignore[no-untyped-def]
    tenant, owner, s = site
    editor = make_user("ed2@g.example.test")
    m = membership.grant_role(actor=owner, tenant=tenant, user=editor, role=Role.CONTENT_EDITOR)
    assert list(editor.groups.all()) == [s.editors_group]
    membership.revoke_role(actor=owner, tenant=tenant, membership=m)
    assert not editor.groups.exists()
    lifecycle.suspend(tenant, actor=platform_admin, reason="Dispute (test)")
    assert not owner.groups.exists()
    lifecycle.reinstate(tenant, actor=platform_admin, to_status="VERIFIED")
    assert set(owner.groups.all()) == {s.editors_group, s.publishers_group}


# --- Launch languages: English, Kannada, Tamil, Telugu ---------------------------------


def test_launch_languages_are_exactly_en_kn_ta_te(settings) -> None:  # type: ignore[no-untyped-def]
    assert [code for code, _name in settings.LANGUAGES] == ["en", "kn", "ta", "te"]
    assert settings.WAGTAIL_CONTENT_LANGUAGES == settings.LANGUAGES


@pytest.mark.parametrize("code", ["hi", "ml", "xx"])
def test_unsupported_languages_rejected_everywhere(client, db, code) -> None:  # type: ignore[no-untyped-def]
    from django.core.exceptions import ValidationError

    from apps.tenants.services import register_tenant

    user = make_user(f"u-{code}@example.test")
    with pytest.raises(ValidationError):
        register_tenant(
            registrant=user,
            name="X",
            slug=f"lang-{code}",
            locality="L",
            state="Goa",
            default_language=code,
        )
    login(client, user)
    response = client.post(
        "/register/",
        {
            "name": "X",
            "locality": "Lang Town",
            "state": "Goa",
            "default_language": code,
            "representative_name": "R",
        },
    )
    assert response.status_code == 200 and "default_language" in response.context["form"].errors


def test_removing_a_language_drops_only_empty_locales(site, settings) -> None:  # type: ignore[no-untyped-def]
    from apps.cms.provisioning import ensure_cms_bootstrap, remove_unconfigured_locales

    tenant, owner, s = site  # content in "kn"
    settings.LANGUAGES = [("en", "English"), ("ta", "Tamil")]
    settings.WAGTAIL_CONTENT_LANGUAGES = settings.LANGUAGES
    removed = remove_unconfigured_locales()
    assert "te" in removed  # empty container only → removed
    assert "kn" not in removed  # this mutt's site lives there → kept, content untouched
    assert Locale.objects.filter(language_code="kn").exists()
    assert TenantHomePage.objects.filter(pk=s.home_page.pk).exists()
    ensure_cms_bootstrap()  # idempotent with the reduced list
