"""No download endpoint: encrypted artifacts are authenticated, private, bounded."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .parser import FILE, Reject

BUCKET = os.getenv("FINORA_STATEMENT_BUCKET", "finora-statements")


def secret(name, path):
    value = os.getenv(name)
    if value:
        return value.strip()
    return Path(os.environ.get(name + "_FILE", path)).read_text().strip()


def master():
    raw = base64.b64decode(
        secret("FINORA_STATEMENT_KEY", "/run/finora-import/key"), validate=True
    )
    if len(raw) != 32:
        raise ValueError("Invalid private import key")
    return AESGCM(raw)


def seal(data, context):
    # A unique DEK per payload; bind wrapped key and ciphertext to org/batch or row.
    aad = context.encode("ascii")
    dek = AESGCM.generate_key(256)
    n1, n2 = os.urandom(12), os.urandom(12)
    return (
        b"F55\x01"
        + n1
        + master().encrypt(n1, dek, aad)
        + n2
        + AESGCM(dek).encrypt(n2, data, aad)
    )


def unseal(data, context):
    data = bytes(data)
    if not data.startswith(b"F55\x01"):
        raise ValueError("Invalid statement envelope")
    aad = context.encode("ascii")
    dek = master().decrypt(data[4:16], data[16:64], aad)
    return AESGCM(dek).decrypt(data[64:76], data[76:], aad)


def client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("FINORA_STATEMENT_ENDPOINT", "http://storage:9000"),
        region_name="us-east-1",
        aws_access_key_id=secret("FINORA_STATEMENT_ACCESS", "/run/finora-store/access"),
        aws_secret_access_key=secret(
            "FINORA_STATEMENT_SECRET", "/run/finora-store/secret"
        ),
        config=Config(
            signature_version="s3v4",
            connect_timeout=2,
            read_timeout=8,
            retries={"max_attempts": 1},
            s3={"addressing_style": "path"},
        ),
    )


def put(key, data):
    c = client()
    if os.getenv("FINORA_STATEMENT_DEV_BOOTSTRAP") == "1":
        try:
            c.head_bucket(Bucket=BUCKET)
        except ClientError as exc:
            if str(exc.response["Error"]["Code"]) not in (
                "404",
                "NoSuchBucket",
                "NotFound",
            ):
                raise
            try:
                c.create_bucket(Bucket=BUCKET)
            except ClientError as again:
                if again.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                    raise
    c.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=seal(data, key),
        ContentType="application/octet-stream",
    )


def get(key):
    obj = client().get_object(Bucket=BUCKET, Key=key)
    with obj["Body"] as f:
        data = f.read(FILE + 93)
    if len(data) > FILE + 92:
        raise Reject("file_size")
    return unseal(data, key)


def delete(key):
    client().delete_object(Bucket=BUCKET, Key=key)


def raw(values, ctx):
    return seal(
        json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode(), ctx
    )


def values(blob, ctx):
    return json.loads(unseal(blob, ctx))
