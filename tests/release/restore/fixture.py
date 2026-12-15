"""Executed in the production-shaped application image; only synthetic drill rows."""
import base64
from decimal import Decimal
import hashlib
import json
import os
import re
import uuid
from datetime import date, timedelta
import time
from unittest.mock import patch

import django
django.setup()

from cryptography.exceptions import InvalidTag
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from apps.accounts.models import FinancialAccount
from apps.accounts.services import create
from apps.billing.models import BillingInvoice, BillingProviderEvent, Plan, Subscription, SubscriptionEvent
from apps.finance.relationship_models import Transfer
from apps.finance.models import TransactionClassification
from apps.reporting import services as reports
from apps.reporting.models import ReportArtifact, ReportExportJob
from apps.organizations.services import mutate_member
from apps.ingestion import retention, storage
from apps.ingestion.models import ImportBatch, ImportOutcome, ImportRaw
from apps.organizations.models import Organization, OrganizationMembership

ACTION = os.environ["RESTORE_ACTION"]
KEY = "synthetic-stage10/statement.csv"
PAYLOAD = b"date,amount,description\n2024-04-02,10.00,synthetic restore fixture\n"
IMPORTED_CSV = b"date,description,amount,external_id\n2024-04-02,Synthetic retained statement,12.75,restore-import-001\n"
IMPORT_MAPPING = {"columns": {"date": 0, "description": 1, "amount": 2, "external_id": 3},
                  "timezone": "UTC", "assume_currency": True, "scheme": "synthetic-bank"}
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


def post(client, path, body, status, revision=None):
    headers = {"HTTP_IF_MATCH": f'"{revision}"'} if revision is not None else {}
    response = client.post(path, body, **headers, content_type="application/json", secure=True,
                           HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
                           HTTP_ORIGIN="https://staging.finora.test",
                           HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert response.status_code == status, (path.rsplit("/", 1)[-1], response.status_code)
    return response.json()


def capture(client, root):
    response = client.get(root + "cash-flow", {
        "from": "2024-04-01", "to_exclusive": "2024-05-01", "display": "native", "bucket": "month"
    }, secure=True)
    assert response.status_code == 200, response.status_code
    current = response.json()
    return post(client, root + "snapshots", {
        "type": current["report_type"], "query": current["query"],
        "report_token": current["report_token"], "expected_fingerprint": current["fingerprint"],
        "expected_data_revision": current["scope"]["data_revision"],
    }, 201)


def enqueue(client, root, snap, fmt):
    return post(client, root + "exports", {
        "type": snap["type"], "format": fmt, "snapshot_id": snap["id"],
        "expected_fingerprint": snap["fingerprint"], "expected_data_revision": snap["data_revision"],
        "acknowledge_incomplete": True,
    }, 202)


def await_export(job_id, deadline=90):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        job = ReportExportJob.objects.get(pk=job_id)
        if job.status == "ready":
            assert job.attempt == 1
            assert ReportArtifact.objects.filter(job=job).count() == 1
            return
        assert job.status in {"queued", "processing"}, job.status
        time.sleep(.5)
    raise RuntimeError("Durable export job did not reach ready.")


def inspect_report(client, root, snap_id, csv_id):
    result = client.get(root + "snapshots/" + snap_id, secure=True)
    assert result.status_code == 200, result.status_code
    snapshot = result.json()
    native = snapshot["projection"]["native"]["USD"]
    assert Decimal(native["closing"]) == Decimal("1290.00")
    assert Decimal(native["net"]) == Decimal("40.00")
    res = client.get(root + f"exports/{csv_id}/download", secure=True)
    assert res.status_code == 200, res.status_code
    data = b"".join(res.streaming_content)
    assert res["Content-Type"].startswith("text/csv") and len(data) > 20
    return {"fingerprint": snapshot["fingerprint"], "csv_sha256": hashlib.sha256(data).hexdigest(),
            "snapshot_expires_at": snapshot["expires_at"],
            "export_expires_at": ReportExportJob.objects.get(pk=csv_id).expires_at.isoformat()}


def reports_prefix():
    org = Organization.objects.get(name="Stage 10 restore alpha")
    return org, f"/api/v1/organizations/{org.id}/reports/"


def seed_linkage(org, owner):
    client = login(OWNER)
    prefix = f"/api/v1/organizations/{org.pk}"
    prior = FinancialAccount.objects.get(organization=org)
    second = post(client, prefix + "/accounts", {
        "name": "Till", "type": "cash", "currency": "USD", "opening_balance": "250.00",
        "opening_on": "2024-04-01",
    }, 201)
    def movement(account, amount, kind):
        root = prefix + "/transactions"
        row = post(client, root, {"account_id": str(account), "currency": "USD", "amount": amount,
                                  "effective_at": "2024-04-02T00:00:00Z",
                                  "description": "Synthetic restore evidence"}, 201)
        post(client, root + f"/{row['id']}/classifications", {
            "expected_revision": row["current_revision"],
            "allocations": [{"component_no": 1, "amount": amount, "kind": kind}],
            "reason": "Stage 10 synthetic restore oracle",
        }, 201, revision=row["revision"])
        return row["id"]
    out = movement(prior.pk, "-100.00", "transfer")
    incoming = movement(second["id"], "100.00", "transfer")
    movement(prior.pk, "40.00", "operating_revenue")
    post(client, prefix + "/transfers", {"from_transaction_id": out, "to_transaction_id": incoming}, 201)

    # Seed historical billing records only; production-shaped provider adapters,
    # custom endpoints, provider credentials and payment decisions stay disabled.
    plan = Plan.objects.filter(code="starter", active=True, catalog_digest__gt="").order_by("-version").first()
    assert plan is not None
    at = timezone.now().replace(microsecond=0) - timedelta(days=1)
    sub = Subscription.objects.create(organization=org, plan=plan, source_mode="legacy",
                                      status="active", revision=1)
    event_id = str(uuid.uuid4())
    BillingProviderEvent.objects.create(organization=org, provider="local_test",
        environment="local_test", merchant_namespace="restore-fixture", event_id=event_id,
        payload_digest=hashlib.sha256(event_id.encode()).hexdigest(), event_type="invoice.paid",
        occurred_at=at, status="applied")
    SubscriptionEvent.objects.create(organization=org, subscription=sub, request_identity=event_id,
        revision=1, before_digest="0" * 64, after_digest="1" * 64,
        source_evidence=event_id, reason="synthetic_restore_fixture", effective_at=at, actor=owner)
    BillingInvoice.objects.create(organization=org, subscription=sub, provider="local_test",
        external_invoice_id=str(uuid.uuid4()), currency="USD", subtotal_cents=2900, tax_cents=0,
        total_cents=2900, paid_cents=2900, status="simulated_paid", period_start=at,
        period_end=at + timedelta(days=30))


def inspect_domains(owner_client, other_client, org):
    from apps.ingestion.models import Transaction
    txs = Transaction.objects.filter(organization=org).order_by("id")
    assert sorted(t.amount for t in txs) == [Decimal("-100.00"), Decimal("40.00"), Decimal("100.00")]
    link = Transfer.objects.get(organization=org)
    assert link.state == "matched"
    assert link.from_transaction.amount == -link.to_transaction.amount == Decimal("-100.00")
    txn_payload = [(str(t.pk), str(t.source_id), t.amount.to_eng_string()) for t in txs]
    assert len({x[1] for x in txn_payload}) == 3
    allocations = TransactionClassification.objects.filter(organization=org).order_by(
        "transaction_id", "revision", "component_no"
    )
    assert allocations.count() == 6
    assert sorted(row.kind for row in allocations if row.revision == 2) == [
        "operating_revenue", "transfer", "transfer",
    ]
    allocation_payload = [(str(row.pk), str(row.transaction_id), row.revision,
                           row.component_no, row.kind, row.amount.to_eng_string()) for row in allocations]
    linkage_digest = hashlib.sha256(json.dumps([
        str(link.pk), str(link.from_transaction_id), str(link.to_transaction_id), txn_payload, allocation_payload,
    ], separators=(",", ":")).encode()).hexdigest()
    prefix = f"/api/v1/organizations/{org.pk}"
    result = owner_client.get(prefix + "/billing", secure=True)
    assert result.status_code == 200
    billing = result.json()
    assert billing["mode"] == "legacy_unmetered"
    assert billing["subscription"]["revision"] == 1
    assert len(billing["invoices"]) == 1
    inv = billing["invoices"][0]
    assert inv["simulated"] is True and inv["paid_cents"] == inv["total_cents"] == 2900
    eve = BillingProviderEvent.objects.get(organization=org)
    change = SubscriptionEvent.objects.get(organization=org)
    assert change.source_evidence == eve.event_id and change.revision == 1
    billing_digest = hashlib.sha256(json.dumps([
        inv, eve.payload_digest, change.before_digest, change.after_digest,
    ], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert other_client.get(prefix + "/billing", secure=True).status_code in {403, 404}
    return {"immutable_transfer_and_source_digest": linkage_digest,
            "billing_history_and_invoice_digest": billing_digest,
            "linked_movements": 3, "historical_allocations": 6, "simulated_billing_invoice_minor_units": 2900}


def statement_batch(client, root, expected_status, expected_action, timeout=90):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        result = client.get(root, secure=True)
        assert result.status_code == 200
        row = result.json()
        job = row.get("job") or {}
        assert job.get("phase") != "failed", row.get("error")
        if row["status"] == expected_status and job.get("action") == expected_action and job.get("phase") == "done":
            return row
        time.sleep(.5)
    raise AssertionError("Statement worker did not reach the expected state")


def create_statement():
    client = login(OTHER)
    org = Organization.objects.get(name="Stage 10 restore beta")
    account = FinancialAccount.objects.get(organization=org, name="Cash")
    root = f"/api/v1/organizations/{org.pk}/imports"
    response = client.post(root, {"account_id": str(account.pk),
        "file": SimpleUploadedFile("synthetic.csv", IMPORTED_CSV, content_type="text/csv")},
        secure=True, HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        HTTP_ORIGIN="https://staging.finora.test", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert response.status_code == 202, response.status_code
    root += "/" + response.json()["id"]
    row = statement_batch(client, root, "uploaded", "inspect")
    post(client, root + "/preview", {"inline_mapping": IMPORT_MAPPING}, 202, revision=row["revision"])
    row = statement_batch(client, root, "previewed", "preview")
    assert row["counts"]["ready"] == 1
    post(client, root + "/confirm", {
        "digest": row["digest"], "expected_rows": 1, "accept_errors": False,
    }, 202, revision=row["revision"])
    statement_batch(client, root, "completed", "post")
    return inspect_statement()


def inspect_statement(*, verify_retention=False):
    batch = ImportBatch.objects.select_related("organization").get()
    assert batch.organization.name == "Stage 10 restore beta"
    client = login(OTHER)
    root = f"/api/v1/organizations/{batch.organization_id}"
    batch_path = root + f"/imports/{batch.pk}"
    r = client.get(batch_path, secure=True)
    assert r.status_code == 200
    dto = r.json()
    assert dto["status"] == "completed"
    # The other workspace cannot retrieve even metadata for the imported statement.
    assert login(OWNER).get(batch_path, secure=True).status_code in {403, 404}
    preview = client.get(batch_path + "/preview", secure=True)
    assert preview.status_code == 200
    items = preview.json()["items"]
    assert len(items) == 1 and items[0]["outcome"] == "posted"
    outcome = ImportOutcome.objects.select_related("movement__source", "record").get(record__batch=batch)
    source = outcome.movement.source
    assert str(outcome.movement_id) == items[0]["transaction_id"]
    assert source.import_record_id == outcome.record_id and source.source_type == "statement"
    assert outcome.movement.amount == source.original_amount == Decimal("12.75")
    account_path = root + f"/accounts/{batch.account_id}"
    balance = client.get(account_path, secure=True)
    assert balance.status_code == 200 and Decimal(balance.json()["ledger_balance"]["amount"]) == Decimal("1012.75")
    raw = ImportRaw.objects.get(record=outcome.record)
    assert raw.ciphertext and not raw.purged_at
    cells = storage.values(raw.ciphertext, str(outcome.record_id))
    assert "restore-import-001" in cells and "12.75" in cells
    jobs = list(batch.jobs.order_by("created_at").values_list("verb", "phase", "attempt"))
    assert jobs == [("inspect", "done", 1), ("preview", "done", 1), ("post", "done", 1)]
    assert storage.get(batch.object_key) == IMPORTED_CSV
    encrypted = storage.client().get_object(Bucket=storage.BUCKET, Key=batch.object_key)["Body"].read()
    assert IMPORTED_CSV not in encrypted
    proof = {
        "statement_ciphertext_sha256": hashlib.sha256(encrypted).hexdigest(),
        "statement_db_raw_ciphertext_sha256": hashlib.sha256(bytes(raw.ciphertext)).hexdigest(),
        "statement_lineage_digest": hashlib.sha256(json.dumps([
            str(batch.pk), str(outcome.record_id), str(outcome.movement_id), str(source.pk), batch.sha256,
            preview.json()["digest"],
        ], separators=(",", ":")).encode()).hexdigest(),
        "statement_original_expires": dto["expires_at"],
        "statement_raw_expires": dto["raw_expires_at"],
        "statement_restored_account_balance": "1012.75",
        "statement_completed_worker_jobs": len(jobs),
    }
    if verify_retention:
        from botocore.exceptions import ClientError
        from types import SimpleNamespace
        deadline = max(batch.original_expires, batch.raw_expires) + timedelta(seconds=1)
        # Set only the retention service clock. Real worker clocks, original saved
        # deadlines, and unswept application/provider configuration stay unchanged.
        with patch.object(retention, "timezone", SimpleNamespace(now=lambda: deadline)):
            assert retention.sweep(dry=False)["originals"] == 1
            repeat = retention.sweep(dry=False)
            assert repeat["originals"] == repeat["raw_rows"] == 0
        batch.refresh_from_db()
        raw.refresh_from_db()
        assert batch.purged_at and raw.purged_at and raw.ciphertext is None
        try:
            storage.get(batch.object_key)
        except ClientError as exc:
            assert exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}
        else:
            raise AssertionError("Expired private statement remained retrievable")
        assert ImportOutcome.objects.get(record=outcome.record).movement_id == outcome.movement_id
        r = client.get(account_path, secure=True)
        assert r.status_code == 200 and Decimal(r.json()["ledger_balance"]["amount"]) == Decimal("1012.75")
    return proof


def inspect():
    owner = User.objects.get(email=OWNER)
    org = Organization.objects.get(name="Stage 10 restore alpha")
    account = FinancialAccount.objects.get(organization=org, name="Cash")
    owner_client = login(OWNER)
    uri = f"/api/v1/organizations/{org.id}/accounts/{account.id}"
    response = owner_client.get(uri, secure=True)
    assert response.status_code == 200
    dto = response.json()
    assert Decimal(dto["opening_balance"]["amount"]) == Decimal("1000.00")
    assert Decimal(dto["ledger_balance"]["amount"]) == Decimal("940.00")
    assert login(OTHER).get(uri, secure=True).status_code in {403, 404}
    other_client = login(OTHER)
    till = FinancialAccount.objects.get(organization=org, name="Till")
    till_read = owner_client.get(f"/api/v1/organizations/{org.id}/accounts/{till.id}", secure=True)
    assert till_read.status_code == 200 and Decimal(till_read.json()["ledger_balance"]["amount"]) == Decimal("350.00")
    domain_proof = inspect_domains(owner_client, other_client, org)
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
    return {**domain_proof, "account_id": str(account.id), "organization_id": str(org.id),
            "organization_count": Organization.objects.count(), "known_balance": "940.00",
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
    org, _ = reports_prefix()
    seed_linkage(org, User.objects.get(email=OWNER))
    storage.client().create_bucket(Bucket=storage.BUCKET)
    storage.put(KEY, PAYLOAD)
    output({**inspect(), "last_fixture_commit_at": timezone.now().isoformat()})
elif ACTION == "statement":
    output(create_statement())
elif ACTION == "capture":
    org, root = reports_prefix()
    client = login(OWNER)
    snap = capture(client, root)
    csv = enqueue(client, root, snap, "csv")
    await_export(csv["id"], 60)
    other = User.objects.get(email=OTHER)
    membership = OrganizationMembership.objects.create(organization=org, user=other, role="editor")
    outsider = login(OTHER)
    their_snap = capture(outsider, root)
    mutate_member(User.objects.get(email=OWNER), org.id, membership.id, revoke=True, request_id=uuid.uuid4())
    output({"snapshot": snap["id"], "csv": csv["id"], "report": inspect_report(client, root, snap["id"], csv["id"]),
            "revoked_snapshot": their_snap["id"]})
elif ACTION == "queue":
    known = json.load(__import__("sys").stdin)
    _, root = reports_prefix()
    client = login(OWNER)
    snap = client.get(root + "snapshots/" + known["snapshot"], secure=True).json()
    pending = enqueue(client, root, snap, "pdf")
    assert ReportExportJob.objects.get(pk=pending["id"]).status == "queued"
    known["pending_pdf"] = pending["id"]
    known["source_quiescent_watermark"] = timezone.now().isoformat()
    output(known)
elif ACTION == "export":
    listing = storage.client().list_objects_v2(Bucket=storage.BUCKET)
    assert not listing.get("IsTruncated") and listing.get("KeyCount") == 3
    records = {}
    for row in listing["Contents"]:
        key = row["Key"]
        raw = storage.client().get_object(Bucket=storage.BUCKET, Key=key)["Body"].read()
        records[key] = base64.b64encode(raw).decode()
    output(records)
elif ACTION == "restore":
    contents = json.load(__import__("sys").stdin)
    assert len(contents) == 3 and KEY in contents
    storage.client().create_bucket(Bucket=storage.BUCKET)
    for key, value in contents.items():
        assert key == KEY or re.fullmatch(r"(?:reports/[a-f0-9]{32}/[a-f0-9]{32}/[a-f0-9]{32}|quarantine/[a-f0-9-]{36}/[a-f0-9-]{36}/[a-f0-9]{32})", key)
        storage.client().put_object(Bucket=storage.BUCKET, Key=key, Body=base64.b64decode(value, validate=True))
elif ACTION == "verify":
    prior = json.load(__import__("sys").stdin)
    report = prior.pop("report_proof")
    statement = prior.pop("statement_proof")
    old = Client(HTTP_HOST="api")
    old.cookies["sessionid"] = prior.pop("session_cookie")
    assert old.get("/api/v1/auth/me", secure=True).status_code in {401, 403}
    restored = inspect()
    restored.pop("session_cookie")
    assert restored == prior, (sorted(prior), sorted(restored))
    _, root = reports_prefix()
    owner = login(OWNER)
    assert inspect_report(owner, root, report["snapshot"], report["csv"]) == report["report"]
    # The database fixes capture TTL at 24h. Exercise the restored read at
    # its stored deadline with a clock restricted to this report module.
    from types import SimpleNamespace
    from apps.reporting.models import ReportSnapshot
    expires_at = ReportSnapshot.objects.get(pk=report["snapshot"]).expires_at
    with patch.object(reports, "timezone", SimpleNamespace(now=lambda: expires_at + timedelta(seconds=1))):
        assert owner.get(root + "snapshots/" + report["snapshot"], secure=True).status_code == 410
    revoked_path = root + "snapshots/" + report["revoked_snapshot"]
    assert login(OTHER).get(revoked_path, secure=True).status_code in {403, 404}
    assert ReportExportJob.objects.get(pk=report["pending_pdf"]).status == "queued"
    assert inspect_statement(verify_retention=True) == statement
elif ACTION == "recover":
    report = json.load(__import__("sys").stdin)
    org, root = reports_prefix()
    from apps.reporting import tasks
    tasks.recover.delay()
    await_export(report["pending_pdf"])
    client = login(OWNER)
    pdf = client.get(root + f"exports/{report['pending_pdf']}/download", secure=True)
    assert pdf.status_code == 200
    data = b"".join(pdf.streaming_content)
    assert data.startswith(b"%PDF-")
    output({"restored_export_pdf_sha256": hashlib.sha256(data).hexdigest(),
            "restored_export_pdf_bytes": len(data), "restored_export_worker_attempts": 1})
else:
    raise RuntimeError("Unknown isolated restore action.")
