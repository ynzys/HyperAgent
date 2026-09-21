"""Submit an Aliyun CDN cache refresh for URLs that were just changed or removed.

Deleting an object from the OSS bucket does not remove it from the CDN edge:
the edge keeps serving its cached copy until the entry expires. Anything that
deletes or overwrites a published object has to refresh it as well, or the old
bytes stay publicly downloadable.
"""

from __future__ import annotations

import argparse
import os


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        action="append",
        required=True,
        help="Absolute URL to refresh; repeat for multiple URLs",
    )
    args = parser.parse_args()

    access_key_id = os.environ.get("OSS_ACCESS_KEY_ID", "").strip()
    access_key_secret = os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip()
    region = os.environ.get("OSS_REGION", "").strip() or "cn-hangzhou"
    if not access_key_id or not access_key_secret:
        raise SystemExit("OSS_ACCESS_KEY_ID and OSS_ACCESS_KEY_SECRET are required")

    try:
        from aliyunsdkcdn.request.v20180510.RefreshObjectCachesRequest import (
            RefreshObjectCachesRequest,
        )
        from aliyunsdkcore.client import AcsClient
    except ImportError as error:
        raise SystemExit(f"aliyun-python-sdk-cdn is required: {error}")

    client = AcsClient(access_key_id, access_key_secret, region)
    request = RefreshObjectCachesRequest()
    request.set_ObjectType("File")
    request.set_ObjectPath(",".join(args.url))
    try:
        response = client.do_action_with_exception(request)
    except Exception as error:  # noqa: BLE001 - the provider message is the useful part
        message = str(error)
        if "Forbidden" in message or "403" in message:
            raise SystemExit(
                "CDN refresh was refused. The credentials in OSS_ACCESS_KEY_ID and "
                "OSS_ACCESS_KEY_SECRET need the cdn:RefreshObjectCaches permission on "
                "this account. Until that is granted, refresh the URL from the Aliyun "
                "CDN console instead - the object is already gone from the bucket, so "
                "the edge keeps serving it only until the entry expires.\n"
                f"Provider response: {message}"
            )
        raise
    print(response.decode("utf-8", "replace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
