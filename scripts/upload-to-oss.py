"""Upload release artifacts to an Aliyun OSS bucket for Tauri auto-updates."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import oss2


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} environment variable is required")
    return value


def upload_path(bucket: oss2.Bucket, local: Path, key: str, acl: str, flatten: bool) -> None:
    headers = {"x-oss-object-acl": acl} if acl else {}
    if local.is_file():
        try:
            bucket.put_object_from_file(key, str(local), headers=headers)
            print(f"uploaded {key} ({local.stat().st_size} bytes)")
        except oss2.exceptions.AccessDenied as exc:
            report_denied(bucket, key, exc)
        return
    for candidate in sorted(local.rglob("*")):
        if not candidate.is_file():
            continue
        if flatten:
            target_key = f"{key.rstrip('/')}/{candidate.name}"
        else:
            relative = candidate.relative_to(local).as_posix()
            target_key = f"{key.rstrip('/')}/{relative}"
        try:
            bucket.put_object_from_file(target_key, str(candidate), headers=headers)
            print(f"uploaded {target_key} ({candidate.stat().st_size} bytes)")
        except oss2.exceptions.AccessDenied as exc:
            report_denied(bucket, target_key, exc)


def report_denied(bucket: oss2.Bucket, key: str, exc: oss2.exceptions.AccessDenied) -> None:
    try:
        bucket_acl = bucket.get_bucket_acl().acl
    except Exception as acl_error:
        bucket_acl = f"<cannot read bucket ACL: {acl_error}>"
    raise SystemExit(
        f"AccessDenied uploading {key}: {exc.details.get('Message', str(exc))}\n"
        f"Bucket ACL: {bucket_acl}\n"
        "Check that the AccessKey identity has oss:PutObject permission on this bucket."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", required=True, type=Path, help="Local file or directory to upload")
    parser.add_argument("--bucket", default="", help="OSS bucket name (defaults to OSS_BUCKET env)")
    parser.add_argument("--prefix", required=True, help="OSS object key (file) or key prefix (directory)")
    parser.add_argument("--acl", default="", help="Object ACL (e.g. public-read). Empty inherits the bucket ACL")
    parser.add_argument("--flatten", action="store_true", help="Flatten directory uploads to file names only")
    args = parser.parse_args()

    if not args.local.exists():
        raise SystemExit(f"Local path does not exist: {args.local}")

    endpoint = require_env("OSS_ENDPOINT")
    access_key_id = require_env("OSS_ACCESS_KEY_ID")
    access_key_secret = require_env("OSS_ACCESS_KEY_SECRET")
    bucket_name = args.bucket or require_env("OSS_BUCKET")

    auth = oss2.Auth(access_key_id, access_key_secret)
    bucket = oss2.Bucket(auth, endpoint, bucket_name)
    upload_path(bucket, args.local, args.prefix, args.acl, args.flatten)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
