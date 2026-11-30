"""Any S3-compatible object store (AWS S3, MinIO, Cloudflare R2, Wasabi, …) – the
platform-managed storage for paid tenants and for mutts without Google Drive. Each
tenant is confined to the prefix tenants/<tenant_id>/; the bucket is private."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import quote, unquote

from botocore.exceptions import BotoCoreError, ClientError

from .base import (
    HealthStatus,
    StorageError,
    StorageNotFound,
    StorageTemporaryError,
    StoredObject,
    safe_name,
    sha256_hex,
)

_RETRYABLE = {
    "SlowDown",
    "Throttling",
    "ThrottlingException",
    "RequestTimeout",
    "InternalError",
    "ServiceUnavailable",
    "503",
    "500",
}


class S3CompatibleStorageBackend:
    kind = "S3"

    def __init__(self, client: Any, bucket: str, tenant_id: uuid.UUID) -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = f"tenants/{tenant_id}/"

    def _key(self, provider_file_id: str) -> str:
        key = self.prefix + provider_file_id
        if ".." in provider_file_id.split("/") or not key.startswith(self.prefix):
            raise StorageNotFound("File id outside tenant prefix")
        return key

    def _call(self, fn: Any, **kwargs: Any) -> Any:
        try:
            return fn(**kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("NoSuchKey", "404", "NotFound"):
                raise StorageNotFound(code) from exc
            if code in _RETRYABLE:
                raise StorageTemporaryError(code) from exc
            raise StorageError(code) from exc
        except BotoCoreError as exc:
            raise StorageTemporaryError(type(exc).__name__) from exc

    def put(
        self, folder: tuple[str, ...], name: str, content: bytes, mime_type: str
    ) -> StoredObject:
        segments = [safe_name(part) for part in folder]
        file_id = "/".join([*segments, f"{uuid.uuid4().hex}-{safe_name(name)}"])
        digest = sha256_hex(content)
        self._call(
            self.client.put_object,
            Bucket=self.bucket,
            Key=self._key(file_id),
            Body=content,
            ContentType=mime_type,
            Metadata={"sha256": digest, "name": quote(safe_name(name))},
        )
        return StoredObject(
            file_id, safe_name(name), len(content), digest, mime_type, tuple(folder)
        )

    def get(self, provider_file_id: str) -> bytes:
        response = self._call(
            self.client.get_object, Bucket=self.bucket, Key=self._key(provider_file_id)
        )
        return bytes(response["Body"].read())

    def delete(self, provider_file_id: str) -> None:
        self._call(self.client.delete_object, Bucket=self.bucket, Key=self._key(provider_file_id))

    def move(self, provider_file_id: str, folder: tuple[str, ...]) -> StoredObject:
        source_key = self._key(provider_file_id)
        self.metadata(provider_file_id)  # raises StorageNotFound
        new_id = "/".join([*(safe_name(p) for p in folder), provider_file_id.rsplit("/", 1)[-1]])
        self._call(
            self.client.copy_object,
            Bucket=self.bucket,
            Key=self._key(new_id),
            CopySource={"Bucket": self.bucket, "Key": source_key},
            MetadataDirective="COPY",
        )
        self._call(self.client.delete_object, Bucket=self.bucket, Key=source_key)
        return self.metadata(new_id)

    def metadata(self, provider_file_id: str) -> StoredObject:
        head = self._call(
            self.client.head_object, Bucket=self.bucket, Key=self._key(provider_file_id)
        )
        meta = head.get("Metadata", {})
        folder = tuple(provider_file_id.split("/")[:-1])
        return StoredObject(
            provider_file_id,
            unquote(meta.get("name", "file")),
            int(head["ContentLength"]),
            meta.get("sha256", ""),
            head.get("ContentType", "application/octet-stream"),
            folder,
        )

    def health_check(self) -> HealthStatus:
        try:
            self._call(self.client.head_bucket, Bucket=self.bucket)
        except StorageError as exc:
            return HealthStatus(False, exc.code)
        return HealthStatus(True, f"s3://{self.bucket}")


def make_s3_client() -> Any:
    import boto3
    from django.conf import settings

    return boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL or None,
        region_name=settings.S3_REGION,
        aws_access_key_id=settings.S3_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY or None,
    )
