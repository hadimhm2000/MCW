"""Tests for the ensure_storage_bucket management command."""

from io import StringIO
from unittest import mock

from botocore.exceptions import ClientError
from django.core.management import call_command
from django.test import override_settings

MINIO_STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": "http://minio:9000",
            "access_key": "a",
            "secret_key": "b",
            "bucket_name": "karghahyar",
            "region_name": "us-east-1",
        },
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def test_noop_with_local_storage() -> None:
    out = StringIO()
    with override_settings(FILE_STORAGE="local"):
        call_command("ensure_storage_bucket", stdout=out)
    assert "nothing to do" in out.getvalue()


def test_creates_missing_bucket() -> None:
    client = mock.Mock()
    client.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadBucket")
    out = StringIO()
    with (
        override_settings(FILE_STORAGE="minio", STORAGES=MINIO_STORAGES),
        mock.patch("boto3.client", return_value=client),
    ):
        call_command("ensure_storage_bucket", stdout=out)
    client.create_bucket.assert_called_once_with(Bucket="karghahyar")
    assert "Created bucket" in out.getvalue()


def test_existing_bucket_is_kept() -> None:
    client = mock.Mock()
    out = StringIO()
    with (
        override_settings(FILE_STORAGE="minio", STORAGES=MINIO_STORAGES),
        mock.patch("boto3.client", return_value=client),
    ):
        call_command("ensure_storage_bucket", stdout=out)
    client.create_bucket.assert_not_called()
    assert "already exists" in out.getvalue()
