"""Object storage for landing, archive, reports and gold exports.

`LocalStore` keeps files on disk; `S3Store` keeps them in S3 buckets (Floci). Both return a URI that is
stored in `platform.file_manifest.landing_path` so a file can always be re-read from where it landed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from botocore.exceptions import ClientError

from src.aws.clients import aws_client
from src.settings import Settings, workspace

if TYPE_CHECKING:
    from pathlib import Path

LOCAL_DIRS = {
    "landing": "data/landing",
    "archive": "data/archive",
    "reports": "data/reports",
    "gold_exports": "data/gold_exports",
}


class ObjectStore(Protocol):
    def put(self, area: str, key: str, data: bytes, content_type: str | None = None) -> str: ...
    def get(self, uri: str) -> bytes: ...
    def exists(self, area: str, key: str) -> bool: ...
    def uri(self, area: str, key: str) -> str: ...
    def list(self, area: str, prefix: str = "") -> list[str]: ...
    def delete(self, uri: str) -> None: ...


class LocalStore:
    def __init__(self, root: Path | None = None):
        self.root = root or workspace()

    def _path(self, area: str, key: str) -> Path:
        return self.root / LOCAL_DIRS[area] / key

    def uri(self, area: str, key: str) -> str:
        return f"{LOCAL_DIRS[area]}/{key}"

    def put(self, area: str, key: str, data: bytes, content_type: str | None = None) -> str:
        p = self._path(area, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return self.uri(area, key)

    def get(self, uri: str) -> bytes:
        return (self.root / uri).read_bytes()

    def exists(self, area: str, key: str) -> bool:
        return self._path(area, key).exists()

    def list(self, area: str, prefix: str = "") -> list[str]:
        base = self.root / LOCAL_DIRS[area]
        if not base.exists():
            return []
        return sorted(
            str(p.relative_to(base)).replace("\\", "/")
            for p in base.rglob("*")
            if p.is_file() and str(p.relative_to(base)).startswith(prefix)
        )

    def delete(self, uri: str) -> None:
        (self.root / uri).unlink(missing_ok=True)


class S3Store:
    def __init__(self, settings: Settings):
        self.s = settings
        self.client = aws_client(settings, "s3")

    def uri(self, area: str, key: str) -> str:
        return f"s3://{self.s.bucket(area)}/{key}"

    @staticmethod
    def _split(uri: str) -> tuple[str, str]:
        rest = uri[len("s3://") :]
        bucket, _, key = rest.partition("/")
        return bucket, key

    def put(self, area: str, key: str, data: bytes, content_type: str | None = None) -> str:
        extra = {"ContentType": content_type} if content_type else {}
        self.client.put_object(Bucket=self.s.bucket(area), Key=key, Body=data, **extra)
        return self.uri(area, key)

    def get(self, uri: str) -> bytes:
        bucket, key = self._split(uri)
        body: bytes = self.client.get_object(Bucket=bucket, Key=key)["Body"].read()
        return body

    def exists(self, area: str, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.s.bucket(area), Key=key)
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def list(self, area: str, prefix: str = "") -> list[str]:
        keys: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.s.bucket(area), Prefix=prefix):
            keys += [o["Key"] for o in page.get("Contents", [])]
        return sorted(keys)

    def delete(self, uri: str) -> None:
        bucket, key = self._split(uri)
        self.client.delete_object(Bucket=bucket, Key=key)


def make_store(settings: Settings) -> ObjectStore:
    return S3Store(settings) if settings.aws.enabled else LocalStore()


def read_uri(settings: Settings, uri: str) -> bytes:
    """Read a stored file whichever store wrote it."""
    if uri.startswith("s3://"):
        return S3Store(settings).get(uri)
    return LocalStore().get(uri)
