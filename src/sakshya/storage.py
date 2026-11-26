"""Content-addressed snapshot store. Objects are immutable and keyed by the SHA-256 of their bytes, so a citation that records a
hash always resolves to the exact bytes it was made against. `S3SnapshotStore` speaks the S3 API against any endpoint
(AWS S3, Cloudflare R2, MinIO) through `endpoint_url`; credentials come from the standard AWS_* environment variables."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Protocol


class SnapshotError(Exception):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SnapshotStore(Protocol):
    def put(self, data: bytes, content_type: str = "application/octet-stream") -> str: ...
    def get(self, digest: str) -> bytes: ...
    def exists(self, digest: str) -> bool: ...


def _check(digest: str) -> str:
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise SnapshotError(f"not a sha256 digest: {digest!r}")
    return digest


class LocalSnapshotStore:
    """Directory-backed store for development and tests. The deployed path uses S3 (see config.Settings.validate)."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, digest: str) -> Path:
        return self.root / _check(digest)[:2] / digest

    def put(self, data: bytes, content_type: str = "application/octet-stream") -> str:
        digest = sha256_hex(data)
        p = self._path(digest)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(p)
        return digest

    def get(self, digest: str) -> bytes:
        p = self._path(digest)
        if not p.exists():
            raise SnapshotError(f"snapshot {digest} not found")
        data = p.read_bytes()
        if sha256_hex(data) != digest:
            raise SnapshotError(f"snapshot {digest} is corrupt")
        return data

    def exists(self, digest: str) -> bool:
        return self._path(digest).exists()


class S3SnapshotStore:
    def __init__(self, bucket: str, endpoint_url: str | None = None, region: str = "auto", prefix: str = "snapshots/sha256/", client: Any = None):
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client("s3", endpoint_url=endpoint_url, region_name=region, config=Config(signature_version="s3v4", retries={"max_attempts": 4, "mode": "standard"},
                                                                                              s3={"addressing_style": "path"}))
        self.client, self.bucket, self.prefix = client, bucket, prefix

    def _key(self, digest: str) -> str:
        return f"{self.prefix}{_check(digest)[:2]}/{digest}"

    def put(self, data: bytes, content_type: str = "application/octet-stream") -> str:
        digest = sha256_hex(data)
        if not self.exists(digest):
            self.client.put_object(Bucket=self.bucket, Key=self._key(digest), Body=data, ContentType=content_type, Metadata={"sha256": digest})
        return digest

    def get(self, digest: str) -> bytes:
        try:
            data = self.client.get_object(Bucket=self.bucket, Key=self._key(digest))["Body"].read()
        except self.client.exceptions.NoSuchKey as e:
            raise SnapshotError(f"snapshot {digest} not found") from e
        if sha256_hex(data) != digest:
            raise SnapshotError(f"snapshot {digest} is corrupt")
        return data

    def exists(self, digest: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(digest))
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise


def make_snapshot_store(bucket: str | None, endpoint_url: str | None, region: str) -> SnapshotStore | None:
    return S3SnapshotStore(bucket, endpoint_url, region) if bucket else None
