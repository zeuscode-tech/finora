import uuid
from django.conf import settings
from django.db import models

class AuditLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", null=True, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=96)
    subject_type = models.CharField(max_length=64)
    subject_id = models.UUIDField()
    occurred_at = models.DateTimeField(auto_now_add=True)
    request_id = models.UUIDField()
    before_hash = models.CharField(max_length=64, blank=True)
    after_hash = models.CharField(max_length=64, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True)
    event_hash = models.CharField(max_length=64, unique=True)
    metadata = models.JSONField(default=dict)
    class Meta:
        indexes = [models.Index(fields=["organization", "occurred_at", "id"])]
