"""Disposable Compose private-storage smoke. Use only synthetic bytes; remove own object."""

import os
from uuid import uuid4
from urllib.request import urlopen
from urllib.error import HTTPError
from . import storage


def main():
    key = "quarantine/" + str(uuid4()) + "/" + str(uuid4()) + "/" + uuid4().hex
    value = b"Synthetic Finora integration check, not a bank file."
    storage.put(key, value)
    try:
        assert storage.get(key) == value
        with storage.client().get_object(Bucket=storage.BUCKET, Key=key)["Body"] as f:
            sealed = f.read()
        assert sealed.startswith(b"F55\x01") and value not in sealed
        url = (
            os.environ.get("FINORA_STATEMENT_ENDPOINT", "http://storage:9000").rstrip(
                "/"
            )
            + "/"
            + storage.BUCKET
            + "/"
            + key
        )
        try:
            with urlopen(url, timeout=5):
                raise AssertionError("Private object unexpectedly publicly readable")
        except HTTPError as err:
            assert err.code == 403, "Unsigned read must be forbidden"
        print("Authenticated encrypted object roundtrip and unsigned denial verified.")
    finally:
        storage.delete(key)


if __name__ == "__main__":
    main()
