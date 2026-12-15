import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q


class Plan(models.Model):
    code = models.CharField(max_length=32)
    version = models.PositiveIntegerField(default=1)
    limits = models.JSONField(default=dict)
    active = models.BooleanField(default=True)
    currency = models.CharField(max_length=3, default='USD')
    monthly_price_cents = models.PositiveIntegerField(default=0)
    interval = models.CharField(max_length=16, default='month')
    policy_version = models.PositiveIntegerField(default=1)
    catalog_digest = models.CharField(max_length=64, blank=True)
    published_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['code', 'version'], name='unique_plan_version')]


class Subscription(models.Model):
    organization = models.OneToOneField('organizations.Organization', on_delete=models.PROTECT)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, default='trial')
    trial_ends_at = models.DateTimeField(null=True)
    trial_started_at = models.DateTimeField(null=True)
    source_mode = models.CharField(max_length=24, default='legacy')
    period_start = models.DateTimeField(null=True)
    period_end = models.DateTimeField(null=True)
    paid_through_at = models.DateTimeField(null=True)
    grace_ends_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=0)
    provider_state = models.CharField(max_length=24, default='unresolved')
    scheduled_cancel = models.BooleanField(default=False)
    scheduled_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.PROTECT, related_name='+')


class SubscriptionEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.PROTECT)
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT)
    request_identity = models.CharField(max_length=128)
    revision = models.PositiveBigIntegerField()
    before_digest = models.CharField(max_length=64)
    after_digest = models.CharField(max_length=64)
    source_evidence = models.CharField(max_length=128)
    reason = models.CharField(max_length=96)
    effective_at = models.DateTimeField()
    recorded_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['subscription', 'request_identity'], name='unique_subscription_request'), models.UniqueConstraint(fields=['subscription', 'revision'], name='unique_subscription_revision')]


class CheckoutIntent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    nonce = models.CharField(max_length=64, unique=True)
    idempotency_key = models.CharField(max_length=128)
    quoted_cents = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=24, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization', 'idempotency_key'], name='unique_checkout_identity')]


class BillingProviderEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', null=True, on_delete=models.PROTECT)
    provider = models.CharField(max_length=24)
    environment = models.CharField(max_length=24)
    merchant_namespace = models.CharField(max_length=64)
    event_id = models.CharField(max_length=128)
    payload_digest = models.CharField(max_length=64)
    event_type = models.CharField(max_length=64)
    external_customer_id = models.CharField(max_length=128, blank=True)
    external_subscription_id = models.CharField(max_length=128, blank=True)
    occurred_at = models.DateTimeField(null=True)
    received_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=24, default='pending')
    safe_reason = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'environment', 'merchant_namespace', 'event_id'], name='unique_billing_provider_event')]
        indexes = [models.Index(fields=['organization', 'received_at'])]


class BillingInvoice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.PROTECT)
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT)
    provider = models.CharField(max_length=24)
    external_invoice_id = models.CharField(max_length=128)
    currency = models.CharField(max_length=3)
    subtotal_cents = models.PositiveBigIntegerField(null=True)
    tax_cents = models.PositiveBigIntegerField(null=True)
    total_cents = models.PositiveBigIntegerField(null=True)
    paid_cents = models.PositiveBigIntegerField(null=True)
    status = models.CharField(max_length=24)
    period_start = models.DateTimeField(null=True)
    period_end = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'external_invoice_id'], name='unique_billing_invoice_identity')]


from .quota_models import *  # noqa: F401,F403


class BillingDelivery(models.Model):
    """Bounded signed synthetic evidence pending transactional application."""

    event_id = models.CharField(max_length=46, unique=True)
    digest = models.CharField(max_length=64)
    payload = models.JSONField()
    status = models.CharField(max_length=16, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    lease_token = models.UUIDField(null=True, editable=False)
    lease_until = models.DateTimeField(null=True)
    available_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["status", "available_at"], name="billing_delivery_ready")]
