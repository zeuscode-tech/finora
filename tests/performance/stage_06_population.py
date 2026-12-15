"""Deterministic synthetic source rows, not the reporting code or its expected answers.
Only invoked AFTER the benchmark verifies the disposable empty local schema.
"""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts import services as accts
from apps.accounts.models import FinancialAccount
from apps.finance import obligations as ob, rec_coverage as cover, reconciliation as rec
from apps.finance.models import TransactionClassification as Component, Transfer
from apps.fx.models import ExchangeRate, ExchangeRateSnapshot as FX
from apps.identity.models import User
from apps.ingestion.models import Transaction as Posting, TransactionSource as Source
from apps.organizations.models import Organization, OrganizationMembership

START = datetime(2024, 4, 1, tzinfo=UTC)
PERIOD = {"from": "2024-04-01", "to_exclusive": "2024-05-01"}
CYCLES = 1000
SLOTS = (
    ("bank", 100, "operating_revenue"), ("bank", -40, "operating_expense"),
    ("bank", 12, "split"), ("bank", -10, "transfer"), ("till", 10, "transfer"),
    ("eur", 10, "operating_revenue"), ("eur", -2, "operating_expense"),
    ("eur", 4, "operating_revenue"), ("eur", -1, "operating_expense"),
    ("bank", 3, "nonoperating_cash"), ("bank", -3, "asset_purchase"),
    ("bank", 5, "operating_revenue"), ("bank", -2, "operating_expense"),
    ("bank", 30, "owner_equity"), ("bank", -5, "nonoperating_cash"),
    ("bank", 8, "operating_revenue"), ("bank", -3, "operating_expense"),
    ("bank", 11, "operating_revenue"), ("bank", -4, "operating_expense"),
    ("bank", 1, "operating_revenue"),
)


def digest(label):
    return sha256(label.encode("ascii")).hexdigest()


def ident(label):
    return uuid5(NAMESPACE_URL, "finora-synthetic-report-v1/" + label)


def add(rows):
    if rows:
        rows[0].__class__.objects.bulk_create(rows, batch_size=200)


def owner(label):
    u = User.objects.create_user(f"report-{label}@example.test", verified_at=timezone.now())
    o = Organization.objects.create(name="Synthetic " + label, base_currency_id="USD",
                                   timezone="UTC", reporting_start=date(2020, 1, 1))
    OrganizationMembership.objects.create(organization=o, user=u, role="owner")
    return u, o


def account(u, o, name, code, opening):
    a = accts.create(u, o.pk, {"name": name, "type": "bank", "currency": code,
        "opening_balance": opening, "opening_on": "2024-01-01"}, str(uuid4()), uuid4())
    return FinancialAccount.objects.get(pk=a["id"])


@transaction.atomic
def batch(u, o, accounts, quotes, start, length, neighbor=False):
    # Real append-only models, composite keys, valuation chain and transfer guards remain enabled.
    o.refresh_from_db()
    srcs, posts, parts, valuations, links = [], [], [], [], []
    for i in range(start, start + length):
        slot = i % 20
        name, n, kind = ("bank", 999, "operating_revenue") if neighbor else SLOTS[slot]
        a = accounts[name]
        code = a.currency_id
        value = Decimal(n)
        when = START + timedelta(seconds=i * 125)
        label = ("other-" if neighbor else "hot-") + str(i)
        src = Source(organization=o, account=a, currency_id=code, author=u, original_amount=value,
                     id=ident("source-" + label), event_id=ident("source-event-" + label),
                     fingerprint=digest("fact-" + label), payload_digest=digest("payload-" + label))
        srcs.append(src)
        p = Posting(organization=o, account=a, source=src, currency_id=code, amount=value,
                    id=ident("post-" + label), effective_at=when, description="Synthetic scale row")
        posts.append(p)
        split = [("operating_revenue", Decimal(10)), ("nonoperating_cash", Decimal(2))] if kind=="split" else [(kind, value)]
        for pos, (part_kind, part_amount) in enumerate(split, 1):
            parts.append(Component(organization=o, transaction=p, author=u, amount=part_amount,
                                   kind=part_kind, component_no=pos, revision=1))
        if code == "USD":
            valuation = dict(kind="identity", method="identity", rate=1, rate_on=when.date(), base_amount=value)
        elif slot in (5, 6):
            valuation = dict(kind="reference", method="direct_reference", rate=Decimal("1.10"),
                             reference=quotes[when.date()], rate_on=when.date(), base_amount=value*Decimal("1.10"))
        else:
            # Model the actual pinned fact at ingest. A reference available elsewhere in
            # the register never silently rewrites a frozen missing input.
            valuation = dict(kind="missing", method="missing", unavailable_reason="historical_rate_missing")
        valuations.append(FX(organization=o, transaction=p, source=src, original_amount=value,
            source_currency_id=code, target_currency_id="USD", source_units=2, target_units=2,
            effective_at=when, reporting_timezone="UTC", business_date=when.date(), revision=1,
            classification_revision=1, org_revision=o.data_revision+1, event_id=ident("fx-"+label),
            request_digest=digest("fx-"+label), policy="dated-flow-half-even-largest-remainder-v1", **valuation))
        if not neighbor and slot == 4:
            links.append(Transfer(organization=o, author=u, event_id=ident("transfer-"+label),
                                  payload_digest=digest("transfer-"+label),
                                  from_transaction=posts[-2], to_transaction=p))
    for rows in (srcs, posts, parts, valuations, links):
        add(rows)
    FinancialAccount.objects.filter(pk__in=[a.pk for a in accounts.values()]).update(revision=F("revision")+1)
    Organization.objects.filter(pk=o.pk).update(data_revision=F("data_revision")+1)


def attest(u, o, a, closing):
    q = {"account_id": str(a.pk), "period_start": PERIOD["from"], "period_end": PERIOD["to_exclusive"]}
    f = cover.coverage(u, o.pk, q)["fingerprint"]
    cover.declare(u, o.pk, q | {"reason":"Synthetic full-period review for benchmark",
        "source_reference":"Reviewed synthetic register", "source_type":"manual"}, str(uuid4()),uuid4(),f'"{f}"')
    f = rec.preview(u, o.pk, q)["fingerprint"]
    saved = rec.create(u, o.pk, q | {"observed_closing":closing, "boundary_claim":"before_exclusive_end",
        "reason":"Independent synthetic closing observation"},str(uuid4()),uuid4(),etag=f'"{f}"')
    assert saved["variance"] == "0.00"
    rec.review(u,o.pk,saved["id"],{"reason":"Reviewed independent synthetic closing."},
               str(uuid4()),uuid4(),etag='"'+saved["fingerprint"]+'"')


def create_obligations(u, o):
    for i in range(48):
        row = ob.create(u,o.pk,{"direction":"receivable","counterparty":"Synthetic counterparty",
            "currency":"USD","total_amount":"25.00","issued_on":"2024-03-01","due_on":"2024-04-30"},str(uuid4()),uuid4())
        if i % 2 == 0:
            x = ob.attach(u,o.pk,row["id"],{"transaction_id":str(ident(f"post-hot-{20*i}")),
                "classification_revision":1,"classification_component_no":1,"valuation_revision":1,
                "amount_native":"5.00","amount_obligation_currency":"5.00"},'"1"',str(uuid4()),uuid4())
            if i % 4 == 0:
                ob.release(u,o.pk,row["id"],x["settlement_id"],{
                    "reason":"Correcting synthetic allocation","classification_revision":1,"valuation_revision":1},
                    '"2"',str(uuid4()),uuid4())


def populate():
    u, o = owner("scale")
    v, z = owner("neighbor")
    accounts = {"bank":account(u,o,"Operating bank","USD","1000.00"),
                "till":account(u,o,"Clearing bank","USD","0.00"), "eur":account(u,o,"Euro bank","EUR","0.00")}
    batch(v,z,{"bank":account(v,z,"Other bank","USD","0.00")},{},0,64,True)
    days = { (START+timedelta(seconds=i*125)).date() for i in range(5,20000,20)}
    # Include the possible calendar boundary between the two valued postings.
    days |= { (START+timedelta(seconds=i*125)).date() for i in range(6,20000,20)}
    quotes = {d:ExchangeRate.objects.create(source_currency_id="EUR",target_currency_id="USD",
        effective_on=d,rate=Decimal("1.10"),provider="DEMO",source_revision="scale-v1",
        payload_digest=digest("quote-"+d.isoformat()),published_at=START) for d in days}
    for i in range(0,20000,500):
        batch(u,o,accounts,quotes,i,500)
    assert Posting.objects.filter(organization=o).count()==20000 and Posting.objects.filter(organization=z).count()==64
    assert Component.objects.filter(organization=o).count()==21000 and Transfer.objects.filter(organization=o).count()==1000
    assert FX.objects.filter(organization=o,kind="missing").count()==2000
    create_obligations(u,o)
    for k,closing in (("bank","104000.00"),("till","10000.00"),("eur","11000.00")):
        attest(u,o,accounts[k],closing)
    o.refresh_from_db()
    return u,o,accounts
