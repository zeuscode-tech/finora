import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    base_currency = models.ForeignKey("fx.Currency", on_delete=models.PROTECT)
    timezone = models.CharField(max_length=64)
    reporting_start = models.DateField()
    status = models.CharField(max_length=24, default="active")
    data_revision = models.BigIntegerField(default=0)
    authorization_revision = models.BigIntegerField(default=0)
    deletion_requested_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

class OrganizationMembership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role = models.CharField(max_length=8, choices=[("owner", "Owner"), ("editor", "Editor"), ("viewer", "Viewer")])
    state = models.CharField(max_length=8, default="active", choices=[("active", "Active"), ("revoked", "Revoked")])
    joined_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "user"], name="unique_org_user"), models.CheckConstraint(condition=Q(role__in=["owner", "editor", "viewer"]), name="valid_member_role")]
        indexes = [models.Index(fields=["user", "state"])]

class Invitation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    email = models.EmailField()
    role = models.CharField(max_length=8, choices=[("editor", "Editor"), ("viewer", "Viewer")])
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "email"], condition=Q(accepted_at__isnull=True, revoked_at__isnull=True), name="unique_pending_invite")]
        indexes = [models.Index(fields=["organization", "expires_at"])]
