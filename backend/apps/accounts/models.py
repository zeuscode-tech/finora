import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

TYPES = ("bank", "cash", "processor")
SOURCES = ("manual", "statement")
STATES = ("active", "archived")


class Owned(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class FinancialAccount(Owned):
    name = models.CharField(max_length=160)
    type = models.CharField(max_length=16)
    currency = models.ForeignKey("fx.Currency", on_delete=models.PROTECT)
    source_kind = models.CharField(max_length=16)
    state = models.CharField(max_length=16, default="active")
    opened_at = models.DateField()
    opening_timezone = models.CharField(max_length=64, default="UTC", editable=False)
    external_ref_hash = models.BinaryField(max_length=32, null=True, editable=False)
    revision = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(name=""), name="account_name_present"),
            models.CheckConstraint(
                condition=Q(type__in=TYPES, state__in=STATES, source_kind__in=SOURCES),
                name="account_valid_enums",
            ),
            models.UniqueConstraint(
                fields=["organization", "id"], name="account_tenant_key"
            ),
            models.UniqueConstraint(
                fields=["organization", "id", "currency"],
                name="account_tenant_currency_key",
            ),
            models.UniqueConstraint(
                fields=["organization", "id", "currency", "opened_at"],
                name="account_open_key",
            ),
            models.UniqueConstraint(
                fields=["organization", "external_ref_hash"],
                condition=Q(external_ref_hash__isnull=False),
                name="account_external_ref_key",
            ),
        ]
        indexes = [models.Index(fields=["organization", "state", "currency"])]


class OpeningBalance(Owned):
    account = models.OneToOneField(
        FinancialAccount, related_name="opening", on_delete=models.PROTECT
    )
    currency = models.ForeignKey("fx.Currency", on_delete=models.PROTECT)
    effective_on = models.DateField()
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        indexes = [models.Index(fields=["organization", "effective_on"])]


class AccountBalanceSnapshot(Owned):
    account = models.ForeignKey(
        FinancialAccount, related_name="observations", on_delete=models.PROTECT
    )
    currency = models.ForeignKey("fx.Currency", on_delete=models.PROTECT)
    as_of = models.DateTimeField()
    # A correction is a separately approved, append-only observation at the
    # same instant. Ordinary account writes are always the version-1 root.
    version = models.PositiveIntegerField(default=1, db_default=1, editable=False)
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    source_kind = models.CharField(max_length=16, default="manual")
    # Future ingestion migration replaces only this nullable reference, after validating provenance.
    source_record_id = models.UUIDField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "account", "as_of", "source_kind", "version"],
                name="observation_version_key",
            ),
            models.CheckConstraint(
                condition=Q(source_kind="manual", source_record_id__isnull=True),
                name="manual_observation_only",
            ),
        ]
        indexes = [models.Index(fields=["organization", "account", "-as_of"])]


class WriteReceipt(Owned):
    """24-hour actor+endpoint-scoped idempotency. Digests, not raw posted requests."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    endpoint = models.CharField(max_length=72)
    key_hash = models.CharField(max_length=64)
    payload_hash = models.CharField(max_length=64)
    response = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "actor", "endpoint", "key_hash"],
                name="account_receipt_key",
            )
        ]
