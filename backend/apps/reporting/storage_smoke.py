"""Guarded, synthetic Compose-only proof for the report (not upload) namespace."""

import hashlib
import os
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

from apps.ingestion import storage


def main():
    if (
        os.environ.get("FINORA_STATEMENT_DEV_BOOTSTRAP") != "1"
        or os.environ.get("FINORA_STATEMENT_ENDPOINT", "http://storage:9000") != "http://storage:9000"
    ):
        raise SystemExit("Enable only the isolated local Compose storage profile.")
    import django

    django.setup()
    from . import objects

    key = objects.key(uuid4(), uuid4(), uuid4())
    data = b"section,path,field,currency,value,status,source_id,details_json\r\n"
    try:
        objects.put(key, data)
        assert objects.get(key, len(data), hashlib.sha256(data).hexdigest()) == data
        with storage.client().get_object(Bucket=storage.BUCKET, Key=key)["Body"] as f:
            sealed = f.read(len(data) + 93)
        assert sealed.startswith(b"F55\x01") and len(sealed) == len(data) + 92 and data not in sealed
        try:
            with urlopen("http://storage:9000/" + storage.BUCKET + "/" + key, timeout=5):
                raise AssertionError("Unsigned report was readable")
        except HTTPError as err:
            assert err.code == 403
        print("Report prefix: authenticated decryption/checksum and unsigned HTTP 403 verified.")
    finally:
        objects.delete(key)


if __name__ == "__main__":
    main()
