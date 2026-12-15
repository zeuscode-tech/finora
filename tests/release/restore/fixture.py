"""Executed in the production-shaped application image; only synthetic drill rows."""
import base64
from decimal import Decimal
import hashlib
import json
import os
import uuid
from datetime import date
from unittest.mock import patch

import django
django.setup()

from cryptography.exceptions import InvalidTag
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
from apps.accounts.models import FinancialAccount
from apps.accounts.services import create
from apps.finance.services import ledger
from apps.ingestion import storage
from apps.organizations.models import Organization, OrganizationMembership

ACTION = os.environ["RESTORE_ACTION"]
KEY = "synthetic-stage10/statement.csv"
PAYLOAD = b"date,amount,description\n2024-04-02,10.00,synthetic restore fixture\n"
OWNER = "owner@restore.finora.test"
OTHER = "other@restore.finora.test"
PASSWORD = os.environ["RESTORE_USER_PASSWORD"]
User = get_user_model()


def login(email):
    c = Client(enforce_csrf_checks=True, HTTP_HOST="api")
    assert c.get("/api/v1/auth/csrf", secure=True).status_code == 200
    response = c.post("/api/v1/auth/login", {"email": email, "password": PASSWORD},
                      content_type="application/json", secure=True,
                      HTTP_X_CSRFTOKEN=c.cookies["csrftoken"].value, HTTP_ORIGIN="https://staging.finora.test")
    assert response.status_code == 200
    return c


def inspect():
    owner = User.objects.get(email=OWNER)
    org = Organization.objects.get(name="Stage 10 restore alpha")
    account = FinancialAccount.objects.get(organization=org)
    owner_client = login(OWNER)
    uri = f"/api/v1/organizations/{org.id}/accounts/{account.id}"
    response = owner_client.get(uri, secure=True)
    assert response.status_code == 200
    dto = response.json()
    assert Decimal(dto["opening_balance"]["amount"]) == Decimal("1000.00")
    assert Decimal(dto["ledger_balance"]["amount"]) == Decimal("1000.00")
    assert login(OTHER).get(uri, secure=True).status_code in {403, 404}
    assert OrganizationMembership.objects.filter(user=owner, organization=org, role="owner", state="active").exists()
    assert storage.get(KEY) == PAYLOAD
    raw = storage.client().get_object(Bucket=storage.BUCKET, Key=KEY)["Body"].read()
    assert PAYLOAD not in raw
    with patch.dict(os.environ, {"FINORA_STATEMENT_KEY": base64.b64encode(os.urandom(32)).decode()}):
        try:
            storage.get(KEY)
        except InvalidTag:
            pass
        else:
            raise AssertionError("Invalid object key accepted")
    return {"account_id": str(account.id), "organization_id": str(org.id),
            "organization_count": Organization.objects.count(), "known_balance": "1000.00",
            "private_object_sha256": hashlib.sha256(raw).hexdigest(),
            "session_cookie": owner_client.cookies["sessionid"].value}


def output(payload):
    print(json.dumps(payload, separators=(",",":")))


if ACTION == "seed":
    assert not Organization.objects.exists()
    for email, name in [(OWNER, "Stage 10 restore alpha"), (OTHER, "Stage 10 restore beta")]:
        user = User.objects.create_user(email, PASSWORD, verified_at=timezone.now())
        org = Organization.objects.create(name=name, base_currency_id="USD",
                                          reporting_start=date(2024, 4, 1), timezone="UTC")
        OrganizationMembership.objects.create(user=user, organization=org, role="owner")
        create(user, org.id, {"name": "Cash", "type": "cash", "currency": "USD",
                             "opening_on": "2024-04-01", "opening_balance": "1000.00"},
               "restore-seed-" + name[-4:], uuid.uuid4())
    storage.client().create_bucket(Bucket=storage.BUCKET)
    storage.put(KEY, PAYLOAD)
    output({**inspect(), "last_fixture_commit_at": timezone.now().isoformat()})
elif ACTION == "export":
    listing = storage.client().list_objects_v2(Bucket=storage.BUCKET)
    assert not listing.get("IsTruncated") and listing.get("KeyCount") == 1
    raw = storage.client().get_object(Bucket=storage.BUCKET, Key=KEY)["Body"].read()
    output({KEY: base64.b64encode(raw).decode()})
elif ACTION == "restore":
    contents = json.load(__import__("sys").stdin)
    assert set(contents) == {KEY}
    storage.client().create_bucket(Bucket=storage.BUCKET)
    storage.client().put_object(Bucket=storage.BUCKET, Key=KEY,
                                Body=base64.b64decode(contents[KEY], validate=True))
elif ACTION == "verify":
    prior = json.load(__import__("sys").stdin)
    old = Client(HTTP_HOST="api")
    old.cookies["sessionid"] = prior.pop("session_cookie")
    assert old.get("/api/v1/auth/me", secure=True).status_code in {401, 403}
    restored = inspect()
    restored.pop("session_cookie")
    assert restored == prior, (sorted(prior), sorted(restored))
else:
    raise RuntimeError("Unknown isolated restore action.")
