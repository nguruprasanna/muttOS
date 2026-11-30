from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from wagtail import blocks
from wagtail.documents.blocks import DocumentChooserBlock
from wagtail.images.blocks import ImageChooserBlock

RICH_TEXT_FEATURES = ["h2", "h3", "bold", "italic", "ol", "ul", "link"]
VIDEO_TYPES = (".mp4", ".webm")


class CaptionedImageBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    caption = blocks.CharBlock(required=False, max_length=250)

    class Meta:
        icon = "image"
        template = "cms/blocks/captioned_image.html"


class VideoBlock(blocks.StructBlock):
    """A video uploaded as a document (MP4/WebM). Plays in the browser with controls;
    only loads data when the visitor presses play (good for mobile data)."""

    video = DocumentChooserBlock(help_text=_("Upload an MP4 or WebM video in Documents"))
    poster = ImageChooserBlock(required=False, label=_("Cover photo"))
    caption = blocks.CharBlock(required=False, max_length=250)

    class Meta:
        icon = "media"
        label = _("Video")
        template = "cms/blocks/video.html"

    def get_context(self, value: blocks.StructValue, parent_context: dict | None = None) -> dict:
        context = super().get_context(value, parent_context)
        name = value["video"].file.name.lower() if value.get("video") else ""
        context["mime"] = "video/webm" if name.endswith(".webm") else "video/mp4"
        return context

    def clean(self, value: blocks.StructValue) -> blocks.StructValue:
        result = super().clean(value)
        document = result.get("video")
        if document is not None and not document.file.name.lower().endswith(VIDEO_TYPES):
            raise blocks.StructBlockValidationError(
                block_errors={"video": ValidationError(_("Choose an MP4 or WebM video."))}
            )
        return result


class CardBlock(blocks.StructBlock):
    icon = blocks.CharBlock(required=False, max_length=4, help_text=_("An emoji, e.g. 🪔"))
    title = blocks.CharBlock(max_length=80)
    text = blocks.TextBlock(required=False, max_length=300)
    link = blocks.PageChooserBlock(required=False)


class HighlightsBlock(blocks.StructBlock):
    heading = blocks.CharBlock(required=False, max_length=120)
    cards = blocks.ListBlock(CardBlock(), min_num=1, max_num=6)

    class Meta:
        icon = "list-ul"
        label = _("Highlight cards")
        template = "cms/blocks/highlights.html"


class PhotoStripBlock(blocks.StructBlock):
    heading = blocks.CharBlock(required=False, max_length=120)
    photos = blocks.ListBlock(ImageChooserBlock(), min_num=1, max_num=8)

    class Meta:
        icon = "image"
        label = _("Row of photos")
        template = "cms/blocks/photo_strip.html"


class CallToActionBlock(blocks.StructBlock):
    title = blocks.CharBlock(max_length=120)
    text = blocks.TextBlock(required=False, max_length=300)
    button_label = blocks.CharBlock(max_length=40)
    page = blocks.PageChooserBlock(required=False)
    url = blocks.URLBlock(required=False, help_text=_("Use either a page or a web address"))

    class Meta:
        icon = "pick"
        label = _("Button banner")
        template = "cms/blocks/cta.html"

    def clean(self, value: blocks.StructValue) -> blocks.StructValue:
        result = super().clean(value)
        if not result.get("page") and not result.get("url"):
            raise blocks.StructBlockValidationError(
                block_errors={"page": ValidationError(_("Choose a page or enter a web address."))}
            )
        return result


class ContentBlock(blocks.StreamBlock):
    heading = blocks.CharBlock(form_classname="title", max_length=120, label=_("Heading"))
    paragraph = blocks.RichTextBlock(features=RICH_TEXT_FEATURES, label=_("Text"))
    image = CaptionedImageBlock(label=_("Photo"))
    video = VideoBlock()
    photo_strip = PhotoStripBlock()
    highlights = HighlightsBlock()
    call_to_action = CallToActionBlock()
    quote = blocks.BlockQuoteBlock(label=_("Quote / shloka"))


class TimingBlock(blocks.StructBlock):
    label = blocks.CharBlock(max_length=80, help_text=_("e.g. Morning darshan"))
    opens = blocks.TimeBlock()
    closes = blocks.TimeBlock()
    note = blocks.CharBlock(required=False, max_length=120)

    class Meta:
        icon = "time"
        template = "cms/blocks/timing.html"
