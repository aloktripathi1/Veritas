"""SnapshotStore: content addressing, immutability, corruption detection; S3 against moto (no network)."""
import pytest

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")
mock_aws = moto.mock_aws

from veritas.storage import LocalSnapshotStore, S3SnapshotStore, SnapshotError, make_snapshot_store, sha256_hex  # noqa: E402


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path):
    if request.param == "local":
        yield LocalSnapshotStore(tmp_path)
        return
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="snaps")
        yield S3SnapshotStore("snaps", region="us-east-1")


def test_put_get_exists_roundtrip(store):
    h = store.put(b"hello brief")
    assert h == sha256_hex(b"hello brief") and store.exists(h) and store.get(h) == b"hello brief"
    assert store.put(b"hello brief") == h                       # idempotent
    assert not store.exists(sha256_hex(b"other"))


def test_missing_and_malformed_digests(store):
    with pytest.raises(SnapshotError):
        store.get(sha256_hex(b"nothing"))
    with pytest.raises(SnapshotError):
        store.get("../etc/passwd")


def test_local_store_detects_corruption(tmp_path):
    s = LocalSnapshotStore(tmp_path)
    h = s.put(b"abc")
    (tmp_path / h[:2] / h).write_bytes(b"tampered")
    with pytest.raises(SnapshotError, match="corrupt"):
        s.get(h)


def test_s3_store_detects_corruption():
    with mock_aws():
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket="snaps")
        s = S3SnapshotStore("snaps", region="us-east-1")
        h = s.put(b"abc")
        c.put_object(Bucket="snaps", Key=f"snapshots/sha256/{h[:2]}/{h}", Body=b"tampered")
        with pytest.raises(SnapshotError, match="corrupt"):
            s.get(h)


def test_endpoint_url_is_passed_through_to_the_client():
    s = S3SnapshotStore("b", endpoint_url="https://acct.r2.example.com", region="auto")
    assert s.client.meta.endpoint_url == "https://acct.r2.example.com"


def test_factory_returns_none_without_a_bucket():
    assert make_snapshot_store(None, None, "auto") is None
