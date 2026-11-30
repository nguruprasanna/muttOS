"""Home page templates (layouts + colour themes) and the new content blocks."""

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from apps.cms.blocks import CallToActionBlock, VideoBlock
from apps.cms.models import HomeLayout, TenantDocument, TenantSite, Theme
from tests.factories import make_cms_tenant

MARKERS = {
    "CLASSIC": "hero",
    "FESTIVAL": 'class="banner"',
    "SIMPLE": "Design Mutt",
    "GALLERY": 'class="mosaic"',
}


@pytest.fixture
def home(db):  # type: ignore[no-untyped-def]
    tenant, _ = make_cms_tenant("design-mutt", name="Design Mutt", owner_email="o@dz.example.test")
    return TenantSite.objects.get(tenant=tenant).home_page.specific


@pytest.mark.parametrize("layout", list(HomeLayout.values))
@pytest.mark.parametrize("theme", list(Theme.values))
def test_every_layout_and_theme_renders(client, home, layout, theme) -> None:  # type: ignore[no-untyped-def]
    home.layout, home.theme = layout, theme
    home.save_revision().publish()
    response = client.get("/design-mutt/")
    html = response.content.decode()
    assert response.status_code == 200
    assert f"theme-{theme.lower()}" in html and f"layout-{layout.lower()}" in html
    if layout in ("FESTIVAL", "GALLERY", "SIMPLE"):
        assert MARKERS[layout] in html


def test_simple_layout_never_loads_the_big_photo(client, home) -> None:  # type: ignore[no-untyped-def]
    from apps.cms.models import TenantImage
    from tests.factories import tiny_png

    image = TenantImage.objects.create(
        title="h",
        collection=TenantSite.objects.get(home_page=home).collection,
        file=ContentFile(tiny_png(), name="h.png"),
        width=1,
        height=1,
    )
    home.hero_image, home.layout = image, HomeLayout.SIMPLE
    home.save_revision().publish()
    assert "hero__img" not in client.get("/design-mutt/").content.decode()


def test_video_block_accepts_only_videos(home) -> None:  # type: ignore[no-untyped-def]
    site = TenantSite.objects.get(home_page=home)
    pdf = TenantDocument.objects.create(
        title="p", collection=site.collection, file=ContentFile(b"%PDF-1", name="p.pdf")
    )
    video = TenantDocument.objects.create(
        title="v", collection=site.collection, file=ContentFile(b"\x1aE\xdf\xa3", name="v.webm")
    )
    block = VideoBlock()
    with pytest.raises(ValidationError):
        block.clean(block.to_python({"video": pdf.pk, "poster": None, "caption": ""}))
    value = block.clean(block.to_python({"video": video.pk, "poster": None, "caption": "Aarti"}))
    html = block.render(value)
    assert "<video" in html and 'type="video/webm"' in html and 'preload="none"' in html


def test_call_to_action_needs_a_target() -> None:
    block = CallToActionBlock()
    with pytest.raises(ValidationError):
        block.clean(
            block.to_python(
                {"title": "x", "text": "", "button_label": "Go", "page": None, "url": ""}
            )
        )


def test_design_tab_is_in_the_editor(home) -> None:  # type: ignore[no-untyped-def]
    tabs = [child.heading for child in home.get_edit_handler().children]
    assert "Design" in tabs
