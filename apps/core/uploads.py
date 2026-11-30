"""Validation for user-uploaded files that are NOT public website media (verification
evidence, receipts later). Checks extension, real file signature (magic bytes), size and
runs the configured malware scanner. Never trust the client's content type."""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import IO, Protocol

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger("muttos.uploads")


def _starts(*prefixes: bytes) -> Callable[[bytes], bool]:
    return lambda head: any(head.startswith(p) for p in prefixes)


def _iso_media(head: bytes) -> bool:  # MP4 / MOV / M4V: "ftyp" box at offset 4
    return head[4:8] == b"ftyp"


# Real file signatures (magic bytes). The extension alone is never trusted.
_SIGNATURES: dict[str, Callable[[bytes], bool]] = {
    "pdf": _starts(b"%PDF-"),
    "jpg": _starts(b"\xff\xd8\xff"),
    "jpeg": _starts(b"\xff\xd8\xff"),
    "png": _starts(b"\x89PNG\r\n\x1a\n"),
    "webp": lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP",
    "mp4": _iso_media,
    "mov": _iso_media,
    "webm": _starts(b"\x1a\x45\xdf\xa3"),
}
_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
}
VIDEO_EXTENSIONS = frozenset({"mp4", "mov", "webm"})
DOCUMENT_TYPES = ("pdf", "jpg", "jpeg", "png")
MEDIA_TYPES = ("pdf", "jpg", "jpeg", "png", "webp", "mp4", "mov", "webm")


@dataclass(frozen=True)
class ValidatedUpload:
    extension: str
    content_type: str
    size: int
    sha256: str

    @property
    def is_video(self) -> bool:
        return self.extension in VIDEO_EXTENSIONS


class MalwareScanner(Protocol):
    def scan(self, stream: IO[bytes]) -> None:
        """Raise ValidationError if the file is unsafe."""


class NoopMalwareScanner:
    """Default until a scanner (e.g. ClamAV sidecar) is deployed – see docs/security.md."""

    def scan(self, stream: IO[bytes]) -> None:
        return None


def get_scanner() -> MalwareScanner:
    if settings.MALWARE_SCANNER == "noop":
        return NoopMalwareScanner()
    raise RuntimeError(f"Unknown MALWARE_SCANNER {settings.MALWARE_SCANNER!r}")


def validate_upload(
    upload: UploadedFile,
    *,
    allowed: tuple[str, ...] = DOCUMENT_TYPES,
    max_bytes: int | None = None,
) -> ValidatedUpload:
    limit = max_bytes or settings.PRIVATE_UPLOAD_MAX_BYTES
    name = (upload.name or "").lower()
    extension = name.rsplit(".", 1)[-1] if "." in name else ""
    if extension not in allowed:
        kinds = ", ".join(sorted({e.upper().replace("JPEG", "JPG") for e in allowed}))
        raise ValidationError(
            _("Please upload one of these file types: %(kinds)s.") % {"kinds": kinds},
            code="file_type",
        )
    if upload.size is None or upload.size > limit:
        raise ValidationError(
            _("The file is too large (maximum %(mb)s MB).") % {"mb": limit // (1024 * 1024)},
            code="file_size",
        )
    upload.seek(0)
    header = upload.read(16)
    if not _SIGNATURES[extension](header):
        raise ValidationError(
            _("This file does not look like a real %(ext)s file.") % {"ext": extension.upper()},
            code="file_signature",
        )
    upload.seek(0)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    get_scanner().scan(upload)
    upload.seek(0)
    return ValidatedUpload(extension, _CONTENT_TYPES[extension], upload.size, digest.hexdigest())
