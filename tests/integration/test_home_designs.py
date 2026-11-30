"""The four website templates × five palettes, the site view-model, and content blocks."""

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from apps.cms.blocks import CallToActionBlock, VideoBlock
from apps.cms.models import Palette, SiteTemplate, TenantDocument, TenantSite
from tests.factories import make_cms_tenant

HERO_MARKER = {
    "DIVYA": "hero-divya",
    "UTSAVA": "hero-utsava",
    "SHANTI": "hero-shanti",
    "PARAMPARA": "hero-parampara",
}


@pytest.fixture
def home(db):  # type: ignore[no-untyped-def]
    tenant, _ = make_cms_tenant("design-mutt", name="Design Mutt", owner_email="o@dz.example.test")
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    home.hero_headline, home.welcome_title = "Welcome headline", "Welcome title"
    home.highlights = [
        ("card", {"icon": "🪔", "title": "Daily pooja", "text": "Every day.", "link": None})
    ]
    home.about_summary = "First paragraph.\n\nSecond paragraph."
    home.save_revision().publish()
    return home


@pytest.mark.parametrize("template", list(SiteTemplate.values))
@pytest.mark.parametrize("palette", list(Palette.values))
def test_every_template_and_palette_renders(client, home, template, palette) -> None:  # type: ignore[no-untyped-def]
    home.site_template, home.palette = template, palette
    home.save_revision().publish()
    html = client.get("/design-mutt/").content.decode()
    assert f'data-template="{template.lower()}"' in html
    assert f'data-palette="{palette.lower()}"' in html
    assert HERO_MARKER[template] in html
    assert "Welcome headline" in html and "Daily pooja" in html and "Second paragraph" in html


def test_section_order_is_respected(client, home) -> None:  # type: ignore[no-untyped-def]
    home.section_order = ["about", "highlights"]
    home.save_revision().publish()
    html = client.get("/design-mutt/").content.decode()
    assert html.index("First paragraph") < html.index("Daily pooja")
    assert "Darshan timings" not in html  # not in the order → not shown


def test_inner_pages_use_the_same_design(client, home) -> None:  # type: ignore[no-untyped-def]
    home.site_template = "PARAMPARA"
    home.save_revision().publish()
    html = client.get("/design-mutt/events/").content.decode()
    assert 'data-template="parampara"' in html and "s-pagehead" in html


def test_no_inline_styles_in_public_html(client, home) -> None:  # type: ignore[no-untyped-def]
    # Inline style attributes are blocked by our CSP, so templates must not rely on them.
    for template in SiteTemplate.values:
        home.site_template = template
        home.save_revision().publish()
        assert ' style="' not in client.get("/design-mutt/").content.decode()


def test_template_fonts_override_base(client) -> None:  # type: ignore[no-untyped-def]
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "static/css/sites.css").read_text()
    # body.site sets defaults; template rules must be at least as specific to win.
    for template in ("divya", "utsava", "shanti", "parampara"):
        assert f'body.site[data-template="{template}"] {{' in css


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
