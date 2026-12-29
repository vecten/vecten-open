import importlib.util
import sys
import traceback
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from vecten_shared.output import ExitCode, Failure
from vecten_shared.storage import open_store, split_prefix
from vecten_shared.storage.gcs import GcsStore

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


@pytest.mark.parametrize("url", ["ftp://b/platform/", "b/platform/", "", "https://b/"])
def test_an_unknown_scheme_names_every_known_one(url):
    with pytest.raises(ValueError) as exc:
        open_store(url)
    assert all(scheme in str(exc.value) for scheme in ("s3://", "az://", "gs://"))


@pytest.mark.parametrize(
    ("path", "prefix"),
    [("", ""), ("/", ""), ("platform", "platform/"), ("platform/", "platform/"), ("a/b", "a/b/")],
)
def test_split_prefix(path, prefix):
    assert split_prefix(path) == prefix


def _load_fakes():
    # Every package's test directory is a package named `tests`, so a relative import
    # resolves against whichever one pytest imported first; load the helper by path.
    name = "vecten_shared_tests_azure_fakes"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("azure_fakes.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


azure_fakes = _load_fakes()


@pytest.fixture
def azure(monkeypatch):
    fake = azure_fakes.FakeAzure().install(monkeypatch)
    fake.container("acct", "env")
    return fake


def test_blob_store_round_trips_under_its_prefix(azure):
    store = open_store("az://acct/env/platform/")
    assert store.get("dbt/built_commit") is None
    store.put("dbt/built_commit", b"c1\n")
    assert azure.container("acct", "env") == {"platform/dbt/built_commit": b"c1\n"}
    assert store.get("dbt/built_commit") == b"c1\n"
    method, url, auth = next(call for call in azure.calls if call[0] == "PUT")
    assert url == "https://acct.blob.core.windows.net/env/platform/dbt/built_commit"
    assert auth == f"Bearer {azure_fakes.TOKEN}"
    assert set(azure.credential.scopes) == {"https://storage.azure.com/.default"}


@pytest.mark.parametrize(("url", "name"), [("az://acct/env", "k"), ("az://acct/env/a/b", "a/b/k")])
def test_blob_prefix_is_normalised(azure, url, name):
    open_store(url).put("k", b"x")
    assert azure.container("acct", "env") == {name: b"x"}


def test_a_missing_container_raises(azure):
    from azure.core.exceptions import ResourceNotFoundError

    with pytest.raises(ResourceNotFoundError) as exc:
        open_store("az://acct/elsewhere/platform/").get("k")
    assert getattr(exc.value, "error_code", None) == "ContainerNotFound"


def test_any_other_blob_error_raises(azure):
    from azure.core.exceptions import HttpResponseError

    azure.fail = (403, "AuthorizationPermissionMismatch", "")
    with pytest.raises(HttpResponseError):
        open_store("az://acct/env/platform/").get("k")


@pytest.mark.parametrize("url", ["az://acct", "az://acct/", "az:///env", "az://"])
def test_an_az_url_without_account_or_container_is_refused(azure, url):
    with pytest.raises(ValueError) as exc:
        open_store(url)
    assert "az://<account>/<container>" in str(exc.value)
    assert azure.calls == []


def test_azure_reason_names_type_and_code_only():
    from azure.core.exceptions import HttpResponseError

    from vecten_shared.azure_clients import azure_reason

    exc = HttpResponseError(message="value s3cr3t was refused")
    # The storage SDK sets `error_code` at raise time; azure-core does not declare it.
    exc.error_code = "BadParameter"  # ty: ignore[missing-attribute]
    assert azure_reason(exc) == "HttpResponseError BadParameter"
    exc.error_code = "not a code: s3cr3t"  # ty: ignore[missing-attribute]
    assert azure_reason(exc) == "HttpResponseError"


def test_s3_put_file_uploads_the_file(bucket, tmp_path):
    src = tmp_path / "r.json"
    src.write_bytes(b'{"ok": true}')
    open_store(f"s3://{BUCKET}/platform/").put_file("dbt/r.json", src)
    assert _object(bucket, "platform/dbt/r.json") == b'{"ok": true}'


def test_blob_put_file_uploads_the_file(azure, tmp_path):
    src = tmp_path / "r.json"
    src.write_bytes(b'{"ok": true}')
    open_store("az://acct/env/platform/").put_file("dbt/r.json", src)
    assert azure.container("acct", "env") == {"platform/dbt/r.json": b'{"ok": true}'}


def _lock(holder: str):
    from vecten_shared.storage.azure import AzureBlobStore

    return AzureBlobStore("acct", "env", "").exclusive("locks/main", 60, {"holder": holder})


def test_a_blob_lock_is_held_by_one_holder_at_a_time(azure):
    first, second = _lock("ship a"), _lock("ship b")
    assert first.acquire()
    assert not second.acquire()
    assert second.holder() == {"holder": "ship a"}
    assert first.release()
    assert second.acquire()
    assert second.holder() == {"holder": "ship b"}
    assert second.release()
    assert azure.lease_ids == {}


def test_a_lease_lost_while_held_is_reported_on_release(azure):
    lock = _lock("ship a")
    assert lock.acquire()
    # Another holder broke the lease, so the release finds another lease ID on the blob.
    azure.lease_ids[("acct", "env", "locks/main")] = "someone-else"
    assert lock.release() is False


def test_a_lock_checked_while_held_says_so_and_one_lost_says_so_too(azure):
    lock = _lock("ship a")
    assert lock.acquire() and lock.check()
    del azure.lease_ids[("acct", "env", "locks/main")]
    assert lock.check() is False
    assert lock.release() is False


def _load_google_fakes():
    name = "vecten_shared_tests_google_fakes"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("google_fakes.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


google_fakes = _load_google_fakes()


@pytest.fixture
def google(monkeypatch):
    fake = google_fakes.FakeGoogle("acme-data-prod").install(monkeypatch)
    fake.buckets["env"] = {}
    return fake


def test_gcs_store_round_trips_under_its_prefix(google):
    store = open_store("gs://env/platform/")
    assert store.get("dbt/built_commit") is None
    store.put("dbt/built_commit", b"c1\n")
    assert google.buckets["env"] == {"platform/dbt/built_commit": b"c1\n"}
    assert store.get("dbt/built_commit") == b"c1\n"
    store.put("dbt/built_commit", b"")
    assert store.get("dbt/built_commit") == b""
    assert {auth for _, _, auth in google.calls} == {f"Bearer {google_fakes.TOKEN}"}


def test_gcs_delete_removes_one_object_and_forgives_an_absent_one(google):
    store = GcsStore("env", "prod/")
    store.put("a", b"1")
    store.put("b", b"2")
    store.delete("a")
    store.delete("a")
    assert google.buckets["env"] == {"prod/b": b"2"}
    with pytest.raises(Failure, match="HTTP 404 NotFound"):
        GcsStore("elsewhere", "prod/").delete("a")


@pytest.mark.parametrize(("url", "name"), [("gs://env", "k"), ("gs://env/a/b", "a/b/k")])
def test_gcs_prefix_is_normalised(google, url, name):
    open_store(url).put("k", b"x")
    assert google.buckets["env"] == {name: b"x"}


def test_a_missing_gcs_bucket_raises(google):
    store = open_store("gs://elsewhere/platform/")
    for run in (lambda: store.get("k"), lambda: store.put("k", b"x")):
        with pytest.raises(Failure, match="HTTP 404 NotFound"):
            run()


def test_a_gcs_error_names_its_type_and_status_only(google, tmp_path):
    src = tmp_path / "r.json"
    src.write_bytes(b"{}")
    google.fail = (403, "PERMISSION_DENIED", "s3cr3t")
    store = open_store("gs://env/platform/")
    runs = (
        lambda: store.get("k"),
        lambda: store.put("k", b"x"),
        lambda: store.put_file("k", src),
    )
    for run in runs:
        with pytest.raises(Failure) as exc:
            run()
        assert exc.value.code == ExitCode.TOOL_FAILED
        assert exc.value.message.endswith("load failed: HTTP 403 Forbidden")
        assert "s3cr3t" not in "".join(traceback.format_exception(exc.value))


def test_a_failed_gcs_sign_in_names_its_type_only(google, monkeypatch):
    from google.auth.exceptions import RefreshError

    def refuse(*args, **kwargs):
        raise RefreshError("no identity; s3cr3t")

    monkeypatch.setattr(google.credentials, "before_request", refuse)
    with pytest.raises(Failure) as exc:
        open_store("gs://env/platform/").put("k", b"x")
    assert exc.value.message == "Cloud Storage upload failed: RefreshError"


def test_a_missing_local_file_is_not_a_storage_failure(google, tmp_path):
    with pytest.raises(FileNotFoundError):
        open_store("gs://env/platform/").put_file("k", tmp_path / "absent")


@pytest.mark.parametrize("url", ["gs://", "gs:///env", "gs://Env/x", "gs://a?b/x", "gs://ab"])
def test_a_malformed_gs_url_is_refused_before_any_request(google, url):
    with pytest.raises(ValueError) as exc:
        open_store(url)
    assert "gs://<bucket>" in str(exc.value) and google.calls == []


def test_gcs_put_file_uploads_the_file(google, tmp_path):
    src = tmp_path / "r.json"
    src.write_bytes(b'{"ok": true}')
    open_store("gs://env/platform/").put_file("dbt/r.json", src)
    assert google.buckets["env"] == {"platform/dbt/r.json": b'{"ok": true}'}
