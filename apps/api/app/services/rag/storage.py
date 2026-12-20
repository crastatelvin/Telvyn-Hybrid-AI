"""Object storage for source documents.

Production uses any S3-compatible store (SeaweedFS in the compose stack) via
boto3 with path-style addressing. Local-disk storage exists for development and
tests only; production validation rejects it.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Protocol

from app.config import Settings
from app.errors import AppError, NotFoundError

logger = logging.getLogger(__name__)


def _safe_key(key: str) -> str:
    parts = [part for part in key.replace("\\", "/").split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise AppError(400, "invalid_object_key", "Invalid object key.")
    return "/".join(parts)


class ObjectStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None: ...

    async def get(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...

    async def exists(self, key: str) -> bool: ...

    async def list(self, prefix: str = "") -> list[dict[str, Any]]: ...


class LocalObjectStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / _safe_key(key)).resolve()
        if self.root not in path.parents and path != self.root:
            raise AppError(400, "invalid_object_key", "Invalid object key.")
        return path

    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        def write() -> None:
            path = self._path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(write)

    async def get(self, key: str) -> bytes:
        def read() -> bytes:
            path = self._path(key)
            if not path.is_file():
                raise NotFoundError("Stored object was not found.")
            return path.read_bytes()

        return await asyncio.to_thread(read)

    async def delete(self, key: str) -> None:
        def remove() -> None:
            path = self._path(key)
            if path.is_file():
                path.unlink()

        await asyncio.to_thread(remove)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(lambda: self._path(key).is_file())

    async def list(self, prefix: str = "") -> list[dict[str, Any]]:
        normalized = _safe_key(prefix) if prefix else ""

        def scan() -> list[dict[str, Any]]:
            if not self.root.exists():
                return []
            rows: list[dict[str, Any]] = []
            for path in self.root.rglob("*"):
                if not path.is_file():
                    continue
                key = path.relative_to(self.root).as_posix()
                if normalized and not key.startswith(normalized):
                    continue
                stat = path.stat()
                rows.append(
                    {"key": key, "size": stat.st_size, "last_modified": stat.st_mtime}
                )
            rows.sort(key=lambda row: row["key"])
            return rows

        return await asyncio.to_thread(scan)


class S3ObjectStorage:
    """S3-compatible storage. boto3 is synchronous, so calls run in a thread."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.bucket = settings.s3_bucket
        self._client = None
        self._bucket_ready = False

    def _boto_client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            endpoint = self.settings.s3_endpoint
            if endpoint and not self.settings.s3_use_ssl and endpoint.startswith("https://"):
                endpoint = endpoint.replace("https://", "http://", 1)
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint,
                aws_access_key_id=self.settings.s3_access_key or None,
                aws_secret_access_key=self.settings.s3_secret_key or None,
                region_name=self.settings.s3_region,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                ),
            )
        return self._client

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        client = self._boto_client()
        try:
            client.head_bucket(Bucket=self.bucket)
        except Exception:  # noqa: BLE001 - any head failure falls through to create
            kwargs: dict[str, object] = {"Bucket": self.bucket}
            if self.settings.s3_region != "us-east-1":
                kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self.settings.s3_region}
            client.create_bucket(**kwargs)  # type: ignore[arg-type]
        self._bucket_ready = True

    async def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        def upload() -> None:
            self._ensure_bucket()
            kwargs: dict[str, object] = {"Bucket": self.bucket, "Key": _safe_key(key), "Body": data}
            if content_type:
                kwargs["ContentType"] = content_type
            self._boto_client().put_object(**kwargs)  # type: ignore[arg-type]

        await asyncio.to_thread(upload)

    async def get(self, key: str) -> bytes:
        def download() -> bytes:
            from botocore.exceptions import ClientError

            try:
                response = self._boto_client().get_object(Bucket=self.bucket, Key=_safe_key(key))
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                    raise NotFoundError("Stored object was not found.") from exc
                raise
            return response["Body"].read()

        return await asyncio.to_thread(download)

    async def delete(self, key: str) -> None:
        def remove() -> None:
            self._boto_client().delete_object(Bucket=self.bucket, Key=_safe_key(key))

        await asyncio.to_thread(remove)

    async def exists(self, key: str) -> bool:
        def check() -> bool:
            from botocore.exceptions import ClientError

            try:
                self._boto_client().head_object(Bucket=self.bucket, Key=_safe_key(key))
                return True
            except ClientError:
                return False

        return await asyncio.to_thread(check)

    async def list(self, prefix: str = "") -> list[dict[str, Any]]:
        normalized = _safe_key(prefix) if prefix else ""

        def scan() -> list[dict[str, Any]]:
            client = self._boto_client()
            paginator = client.get_paginator("list_objects_v2")
            kwargs: dict[str, Any] = {"Bucket": self.bucket}
            if normalized:
                kwargs["Prefix"] = normalized
            rows: list[dict[str, Any]] = []
            for page in paginator.paginate(**kwargs):
                for item in page.get("Contents", []):
                    modified = item.get("LastModified")
                    rows.append(
                        {
                            "key": item["Key"],
                            "size": item.get("Size", 0),
                            "last_modified": modified.isoformat() if modified else None,
                        }
                    )
            return rows

        return await asyncio.to_thread(scan)


def get_storage(settings: Settings) -> ObjectStorage:
    backend = settings.storage_backend.lower()
    if backend == "local":
        return LocalObjectStorage(settings.local_storage_dir)
    if backend == "s3":
        return S3ObjectStorage(settings)
    # auto: S3 when credentials exist, local disk otherwise (development).
    if settings.s3_access_key and settings.s3_secret_key:
        return S3ObjectStorage(settings)
    return LocalObjectStorage(settings.local_storage_dir)
