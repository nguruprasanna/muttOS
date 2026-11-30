from django.utils.translation import gettext_lazy as _
from wagtail import blocks
from wagtail.images.blocks import ImageChooserBlock

RICH_TEXT_FEATURES = ["h2", "h3", "bold", "italic", "ol", "ul", "link"]


class CaptionedImageBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    caption = blocks.CharBlock(required=False, max_length=250)

    class Meta:
        icon = "image"
        template = "cms/blocks/captioned_image.html"


class ContentBlock(blocks.StreamBlock):
    heading = blocks.CharBlock(form_classname="title", max_length=120, label=_("Heading"))
    paragraph = blocks.RichTextBlock(features=RICH_TEXT_FEATURES, label=_("Text"))
    image = CaptionedImageBlock(label=_("Photo"))
    quote = blocks.BlockQuoteBlock(label=_("Quote / shloka"))


class TimingBlock(blocks.StructBlock):
    label = blocks.CharBlock(max_length=80, help_text=_("e.g. Morning darshan"))
    opens = blocks.TimeBlock()
    closes = blocks.TimeBlock()
    note = blocks.CharBlock(required=False, max_length=120)

    class Meta:
        icon = "time"
        template = "cms/blocks/timing.html"
