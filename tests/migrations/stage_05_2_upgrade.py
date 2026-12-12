"""Exercise stage upgrade/reversal on data, not just empty tables. Only an empty disposable CI DB."""

import os, sys
from pathlib import Path
from datetime import date, datetime, timezone
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import django

django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.core.management import call_command

if (
    os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or connection.settings_dict["NAME"] != "finora_test"
):
    raise SystemExit("Requires an explicitly marked disposable finora_test database.")
if connection.introspection.table_names():
    raise SystemExit("Refusing to reverse migrations on a nonempty schema.")
call_command("migrate", verbosity=0)


def reverse_new():
    for app, rev in [("finance", "zero"), ("ingestion", "zero"), ("accounts", "0002")]:
        call_command("migrate", app, rev, verbosity=0, interactive=False)


def old_apps():
    return (
        MigrationExecutor(connection)
        .loader.project_state([("accounts", "0002_tenant_integrity")])
        .apps
    )


reverse_new()
h = old_apps()
c = h.get_model("fx", "Currency").objects.create(
    code="KWD", minor_units=3, name="Kuwaiti Dinar", enabled=True
)
u = h.get_model("identity", "User").objects.create(
    email="upgrade-fixture@example.test", password="!"
)
o = h.get_model("organizations", "Organization").objects.create(
    name="Upgrade fixture",
    base_currency_id=c.pk,
    timezone="Asia/Bishkek",
    reporting_start=date(2020, 1, 1),
)
h.get_model("organizations", "OrganizationMembership").objects.create(
    organization=o, user=u, role="owner"
)
a = h.get_model("accounts", "FinancialAccount").objects.create(
    organization=o,
    currency=c,
    name="Existing cash",
    type="bank",
    source_kind="manual",
    opened_at=date(2020, 1, 1),
)
opening = h.get_model("accounts", "OpeningBalance").objects.create(
    organization=o,
    currency=c,
    account=a,
    amount=Decimal("1.234"),
    effective_on=date(2020, 1, 1),
    recorded_by=u,
)
snap = h.get_model("accounts", "AccountBalanceSnapshot").objects.create(
    organization=o,
    currency=c,
    account=a,
    amount=Decimal("9.876"),
    as_of=datetime(2024, 1, 1, tzinfo=timezone.utc),
)


def preserved(apps):
    assert apps.get_model("identity", "User").objects.filter(pk=u.pk).count() == 1
    assert (
        apps.get_model("organizations", "OrganizationMembership")
        .objects.filter(organization_id=o.pk, user_id=u.pk, role="owner")
        .count()
        == 1
    )
    assert apps.get_model("accounts", "OpeningBalance").objects.get(
        pk=opening.pk, account_id=a.pk
    ).amount == Decimal("1.234")
    assert apps.get_model("accounts", "AccountBalanceSnapshot").objects.get(
        pk=snap.pk, account_id=a.pk
    ).amount == Decimal("9.876")


def upgraded():
    call_command("migrate", verbosity=0, interactive=False)
    from django.apps import apps

    preserved(apps)
    assert (
        apps.get_model("accounts", "FinancialAccount")
        .objects.get(pk=a.pk)
        .opening_timezone
        == "Asia/Bishkek"
    )


upgraded()
reverse_new()
preserved(old_apps())
upgraded()
print(
    "Stage 05.1 identities, membership and native stocks survive upgrade, reversal and re-upgrade."
)
