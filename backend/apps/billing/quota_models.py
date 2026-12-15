"""Durable admissions for original posting quotas; no customer-ledger values live here."""
import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

class UsageWindow(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.PROTECT)
    metric = models.CharField(max_length=32)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    consumed = models.PositiveIntegerField(default=0)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization','metric','starts_at'],name='billing_usage_window_unique'),models.CheckConstraint(condition=Q(ends_at__gt=models.F('starts_at')),name='billing_usage_window_bounds')]
        indexes = [models.Index(fields=['organization','metric','starts_at'])]

class UsageEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.PROTECT)
    window = models.ForeignKey(UsageWindow, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    identity = models.UUIDField()
    metric = models.CharField(max_length=32)
    recorded_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization','metric','identity'],name='billing_usage_identity_unique')]
        indexes = [models.Index(fields=['organization','window','recorded_at'])]
