import boto3
import pytest
from moto import mock_aws

from vecten_shared.storage import open_store, split_prefix

BUCKET = "vecten-acme-prod-artifacts"


@pytest.fixture
def bucket(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        s3 = boto3.client("s3", region_name="eu-central-1")
        s3.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-central-1"}
        )
        yield s3


def _object(s3, key: str) -> bytes:
    return s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()


def test_s3_store_round_trips_under_its_prefix(bucket):
    store = open_store(f"s3://{BUCKET}/platform/")
    assert store.get("dbt/built_commit") is None
    store.put("dbt/built_commit", b"c1\n")
    assert _object(bucket, "platform/dbt/built_commit") == b"c1\n"
    assert store.get("dbt/built_commit") == b"c1\n"


@pytest.mark.parametrize(
    ("url", "key"),
    [
        (f"s3://{BUCKET}/platform", "platform/k"),
        (f"s3://{BUCKET}/platform/", "platform/k"),
        (f"s3://{BUCKET}", "k"),
        (f"s3://{BUCKET}/", "k"),
    ],
)
def test_s3_prefix_is_normalised(bucket, url, key):
    open_store(url).put("k", b"x")
    assert _object(bucket, key) == b"x"


def test_s3_store_raises_on_a_missing_bucket(bucket):
    with pytest.raises(Exception) as exc:
        open_store("s3://no-such-bucket-here/platform/").get("k")
    assert "NoSuchBucket" in repr(exc.value) or "NoSuchBucket" in str(exc.value)


@pytest.mark.parametrize("url", ["gs://b/platform/", "b/platform/", "", "https://b/"])
def test_unknown_scheme_names_both(url):
    with pytest.raises(ValueError) as exc:
        open_store(url)
    assert "s3://" in str(exc.value) and "az://" in str(exc.value)


@pytest.mark.parametrize(
    ("path", "prefix"),
    [("", ""), ("/", ""), ("platform", "platform/"), ("platform/", "platform/"), ("a/b", "a/b/")],
)
def test_split_prefix(path, prefix):
    assert split_prefix(path) == prefix
