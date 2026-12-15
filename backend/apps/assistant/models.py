"""Private Stage 08 receipts. Financial models never reference a conversation."""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.accounts.models import Owned

ACTIVE = ("queued", "processing")
TERMINAL = ("ready", "failed", "canceled", "expired")
MODES = ("deterministic", "synthetic", "external")


class GrantEpoch(models.Model):
    """One counter per member using this feature; DB triggers fence revocation."""
    membership = models.OneToOneField("organizations.OrganizationMembership", on_delete=models.PROTECT, primary_key=True)
    generation = models.PositiveBigIntegerField(default=1)


class ActorOwned(Owned):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        abstract = True


class AssistantThread(ActorOwned):
    membership = models.ForeignKey("organizations.OrganizationMembership", on_delete=models.PROTECT)
    generation = models.PositiveBigIntegerField()
    version = models.PositiveBigIntegerField(default=1)
    title_box = models.BinaryField(null=True)
    state = models.CharField(max_length=10, default="active")
    expires_at = models.DateTimeField()
    hidden_at = models.DateTimeField(null=True)
    turn_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["id", "organization", "actor"], name="as8_thread_anchor"),
            models.CheckConstraint(condition=Q(turn_count__lte=20, state__in=["active","deleted","expired"]), name="as8_thread_shape"),
        ]
        indexes = [models.Index(fields=["organization","actor","generation","-created_at","-id"]),
                   models.Index(fields=["state","expires_at"])]


class AssistantTurn(ActorOwned):
    thread = models.ForeignKey(AssistantThread, on_delete=models.PROTECT)
    parent = models.ForeignKey("self", on_delete=models.PROTECT, null=True)
    request_box = models.BinaryField(null=True)   # contains all question, scope, intent inputs
    answer_box = models.BinaryField(null=True)    # includes private source pointers
    answer_digest = models.CharField(max_length=64, blank=True)  # keyed blind digest
    state = models.CharField(max_length=12, default="queued")
    mode = models.CharField(max_length=16)
    version = models.PositiveBigIntegerField(default=1)
    expires_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True)
    purged_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=48, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["id","thread","organization","actor"], name="as8_turn_anchor"),
            models.CheckConstraint(condition=Q(state__in=ACTIVE+TERMINAL, mode__in=MODES), name="as8_turn_shape"),
            models.UniqueConstraint(fields=["actor"],condition=Q(state__in=ACTIVE),name="as8_one_active_actor"),
        ]
        indexes = [
            models.Index(fields=["organization","thread","actor","created_at","id"]),
            models.Index(fields=["organization","created_at"]), models.Index(fields=["actor","created_at"]),
            models.Index(fields=["expires_at"],condition=Q(purged_at__isnull=True),name="as8_to_purge"),
        ]


class AssistantJob(ActorOwned):
    thread = models.ForeignKey(AssistantThread, on_delete=models.PROTECT)
    turn = models.OneToOneField(AssistantTurn,on_delete=models.PROTECT)
    state = models.CharField(max_length=12,default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    lease = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    not_before = models.DateTimeField()
    external_reserved = models.BooleanField(default=False)
    reserved_tokens = models.PositiveBigIntegerField(default=0)
    reserved_microusd = models.PositiveBigIntegerField(default=0)
    input_tokens = models.PositiveBigIntegerField(null=True)
    output_tokens = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(state__in=ACTIVE+TERMINAL,attempts__lte=3),name="as8_job_shape"),
            models.CheckConstraint(condition=(Q(state="processing",lease__isnull=False,lease_until__isnull=False) |
                 (~Q(state="processing") & Q(lease__isnull=True,lease_until__isnull=True))),name="as8_job_lease"),
        ]
        indexes = [models.Index(fields=["state","not_before"]), models.Index(fields=["state","lease_until"])]


class AssistantReceipt(ActorOwned):
    operation = models.CharField(max_length=12)
    request_key = models.UUIDField()
    target = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    generation = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization","actor","operation","request_key"],name="as8_permanent_key"),
                       models.CheckConstraint(condition=Q(operation__in=["create","submit","delete","cancel"]), name="as8_operation")]


class ExternalDay(models.Model):
    """Hard single UTC-day global reservation. Missing actual usage never releases it."""
    day = models.DateField(primary_key=True)
    tokens = models.PositiveBigIntegerField(default=0)
    microusd = models.PositiveBigIntegerField(default=0)
