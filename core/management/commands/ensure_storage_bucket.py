"""Create the private MinIO bucket if it does not exist (no-op for local disk storage)."""

import contextlib
from typing import Any

import boto3
from botocore.exceptions import ClientError
from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the private file-storage bucket in MinIO when FILE_STORAGE=minio."

    def handle(self, *args: Any, **options: Any) -> None:
        if settings.FILE_STORAGE != "minio":
            self.stdout.write("FILE_STORAGE is not 'minio': nothing to do.")
            return
        opts = settings.STORAGES["default"]["OPTIONS"]
        client = boto3.client(
            "s3",
            endpoint_url=opts["endpoint_url"],
            aws_access_key_id=opts["access_key"],
            aws_secret_access_key=opts["secret_key"],
            region_name=opts["region_name"],
        )
        bucket = opts["bucket_name"]
        try:
            client.head_bucket(Bucket=bucket)
            self.stdout.write(f"Bucket '{bucket}' already exists.")
        except ClientError:
            client.create_bucket(Bucket=bucket)
            self.stdout.write(f"Created bucket '{bucket}'.")
        # Buckets are private by default; make sure no public policy is attached.
        with contextlib.suppress(ClientError):
            client.delete_bucket_policy(Bucket=bucket)
