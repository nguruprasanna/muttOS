"""Validation for user-uploaded files that are NOT public website media (verification
evidence, receipts later). Checks extension, real file signature (magic bytes), size and
runs the configured malware scanner. Never trust the client's content type."""

import hashlib
import logging
from dataclasses import dataclass
from typing import IO, Protocol

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger("muttos.uploads")

_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "pdf": (b"%PDF-",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
}
_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}


@dataclass(frozen=True)
class ValidatedUpload:
    extension: str
    content_type: str
    size: int
    sha256: str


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
    allowed: tuple[str, ...] = ("pdf", "jpg", "jpeg", "png"),
    max_bytes: int | None = None,
) -> ValidatedUpload:
    limit = max_bytes or settings.PRIVATE_UPLOAD_MAX_BYTES
    name = (upload.name or "").lower()
    extension = name.rsplit(".", 1)[-1] if "." in name else ""
    if extension not in allowed:
        raise ValidationError(_("Please upload a PDF, JPG or PNG file."), code="file_type")
    if upload.size is None or upload.size > limit:
        raise ValidationError(
            _("The file is too large (maximum %(mb)s MB).") % {"mb": limit // (1024 * 1024)},
            code="file_size",
        )
    upload.seek(0)
    header = upload.read(16)
    if not any(header.startswith(sig) for sig in _SIGNATURES[extension]):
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
