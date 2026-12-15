"""Private operational lineage for read-only bank connections. No model here posts money."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Owned

P = models.PROTECT
MODES = ("synthetic_test", "plaid_sandbox")
CONNECTION_STATES = ("active", "degraded", "reconnect_required", "revoked")
ACTIVE_JOBS = ("queued", "running", "retry_wait")
JOB_STATES = (*ACTIVE_JOBS, "success", "failed", "blocked", "stale")
def unique(fields, name, **kwargs):
    return models.UniqueConstraint(fields=fields, name=name, **kwargs)
def check(condition, name):
    return models.CheckConstraint(condition=condition, name=name)
def anchor(name):
    return unique(("organization", "id"), name)
def owner_fk(**kwargs):
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, **kwargs)

class IntegrationConnection(Owned):
    provider_mode = models.CharField(max_length=24)
    authorized_by = owner_fk()
    item_digest = models.CharField(max_length=64)
    routing_digest = models.CharField(max_length=64,null=True)
    item_envelope = models.JSONField()
    state = models.CharField(max_length=24, default="active")
    generation = models.PositiveBigIntegerField(default=1)
    scope_revision = models.PositiveBigIntegerField(default=1)
    revision = models.PositiveBigIntegerField(default=1)
    delegated_sync = models.BooleanField(default=False)
    cursor_envelope = models.JSONField(null=True)
    cursor_digest = models.CharField(max_length=64, blank=True)
    last_attempt_at = models.DateTimeField(null=True)
    last_success_at = models.DateTimeField(null=True)
    provider_updated_at = models.DateTimeField(null=True)
    last_error = models.CharField(max_length=64, blank=True)
    remote_revocation = models.CharField(max_length=20, default="not_requested")
    consent_expires_at = models.DateTimeField(null=True)
    class Meta:
        constraints = [
            unique(("organization","provider_mode","item_digest"),"bank_item_org_identity"),
            anchor("bank_con_tenant_key"),
            check(Q(provider_mode__in=MODES,state__in=CONNECTION_STATES,generation__gte=1,scope_revision__gte=1,revision__gte=1),"bank_conn_valid"),
            check(Q(remote_revocation__in=("not_requested","pending","confirmed","unconfirmed")),"bank_remote_state"),
            check(~Q(state="revoked")|Q(cursor_envelope__isnull=True,cursor_digest=""),"bank_revoked_no_cursor"),
        ]
        indexes=[models.Index(fields=["provider_mode","routing_digest"],name="bank_verified_item_route")]

class ConnectionCredential(Owned):
    connection = models.OneToOneField(IntegrationConnection,on_delete=P)
    generation = models.PositiveBigIntegerField()
    envelope = models.JSONField()
    class Meta:
        constraints=[check(Q(generation__gte=1),"bank_credential_generation")]

class ExternalAccount(Owned):
    connection = models.ForeignKey(IntegrationConnection,on_delete=P)
    identity_digest = models.CharField(max_length=64)
    identity_envelope = models.JSONField()
    label = models.CharField(max_length=100)
    mask = models.CharField(max_length=4, blank=True)
    account_kind = models.CharField(max_length=40)
    currency = models.CharField(max_length=3, null=True)
    supported = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    financial_account = models.ForeignKey("accounts.FinancialAccount",null=True,on_delete=P)
    revision = models.PositiveBigIntegerField(default=1)
    class Meta:
        constraints=[
            anchor("bank_external_tenant_key"),
            unique(("organization","connection","id"),"bank_external_scope_key"),
            unique(("connection","identity_digest"),"bank_ext_identity"),
            unique(("organization","financial_account"),"bank_map_exclusive",condition=Q(financial_account__isnull=False)),
            check(Q(financial_account__isnull=True)|Q(supported=True,active=True,account_kind="depository",currency__isnull=False),"bank_map_eligible"),
        ]

class ConsentAttempt(Owned):
    actor=owner_fk()
    provider_mode=models.CharField(max_length=24)
    target_id=models.UUIDField(default=uuid.uuid4)
    reconnect=models.BooleanField(default=False)
    target_revision=models.PositiveBigIntegerField(null=True)
    target_generation=models.PositiveBigIntegerField(null=True)
    verify_attempts=models.PositiveSmallIntegerField(default=0)
    verify_lease=models.UUIDField(null=True)
    next_verify_at=models.DateTimeField(null=True)
    actor_revision=models.PositiveBigIntegerField()
    session_digest=models.CharField(max_length=64)
    start_key=models.UUIDField()
    start_intent=models.CharField(max_length=64)
    state_digest=models.CharField(max_length=64)
    link_envelope=models.JSONField(null=True)
    expires_at=models.DateTimeField()
    phase=models.CharField(max_length=16,default="starting")
    complete_key=models.UUIDField(null=True)
    complete_intent=models.CharField(max_length=64,blank=True)
    delegated_sync=models.BooleanField(default=False)
    class Meta:
        constraints=[
            unique(("organization","actor","start_key"),"bank_consent_start_key"),
            unique(("organization","actor","complete_key"),"bank_consent_complete_key",condition=Q(complete_key__isnull=False)),
            check(Q(provider_mode__in=MODES,phase__in=("starting","pending","verifying","exchanging","active","cancelled","expired","failed","ambiguous")),"bank_consent_state"),
        ]

class CleanupCredential(Owned):
    """Quarantined revocation only. Ordinary workers never read this table."""
    target_id=models.UUIDField()
    provider_mode=models.CharField(max_length=24)
    envelope=models.JSONField(null=True)
    deadline=models.DateTimeField()
    state=models.CharField(max_length=16,default="queued")
    attempts=models.PositiveSmallIntegerField(default=0)
    next_try_at=models.DateTimeField(default=timezone.now)
    lease_id=models.UUIDField(null=True)
    credential_context=models.CharField(max_length=16,default="revoke_only")
    disconnect=models.BooleanField(default=False)
    generation=models.PositiveBigIntegerField(null=True)
    class Meta:
        constraints=[
            check(Q(state__in=("escrow","queued","running"),envelope__isnull=False)|Q(state__in=("erased","confirmed","unconfirmed"),envelope__isnull=True),"bank_cleanup_erasure"),
            check(Q(provider_mode__in=MODES),"bank_cleanup_mode"),
        ]
        indexes=[models.Index(fields=["state","next_try_at"])]

class SyncJob(Owned):
    connection=models.ForeignKey(IntegrationConnection,on_delete=P)
    actor=owner_fk()
    request_key=models.UUIDField()
    origin=models.CharField(max_length=16)
    intent=models.JSONField(default=dict)
    intent_digest=models.CharField(max_length=64)
    generation=models.PositiveBigIntegerField()
    scope_revision=models.PositiveBigIntegerField()
    actor_revision=models.PositiveBigIntegerField()
    state=models.CharField(max_length=16,default="queued")
    attempts=models.PositiveSmallIntegerField(default=0)
    lease_id=models.UUIDField(null=True)
    lease_until=models.DateTimeField(null=True)
    next_try_at=models.DateTimeField(default=timezone.now)
    completed_at=models.DateTimeField(null=True)
    fetched=models.PositiveIntegerField(default=0)
    staged=models.PositiveIntegerField(default=0)
    new_facts=models.PositiveIntegerField(default=0)
    error_code=models.CharField(max_length=64,blank=True)
    class Meta:
        constraints=[
            unique(("organization","connection","id"),"bank_job_scope_key"),
            unique(("organization","actor","request_key"),"bank_sync_request_key"),
            unique(("connection",),"bank_one_live_job",condition=Q(state__in=ACTIVE_JOBS)),
            check(Q(origin__in=("manual","schedule","webhook"),state__in=JOB_STATES),"bank_job_state"),
            check(Q(state="running",lease_id__isnull=False,lease_until__isnull=False)|(~Q(state="running")&Q(lease_id__isnull=True,lease_until__isnull=True)),"bank_lease_shape"),
        ]
        indexes=[models.Index(fields=["state","next_try_at"]),models.Index(fields=["organization","connection","created_at","id"])]

class SyncRound(Owned):
    connection=models.ForeignKey(IntegrationConnection,on_delete=P)
    job=models.ForeignKey(SyncJob,on_delete=P)
    generation=models.PositiveBigIntegerField()
    attempt=models.PositiveSmallIntegerField()
    start_cursor_digest=models.CharField(max_length=64,blank=True)
    final_cursor_digest=models.CharField(max_length=64,blank=True)
    state=models.CharField(max_length=16,default="staging")
    page_count=models.PositiveIntegerField(default=0)
    event_count=models.PositiveIntegerField(default=0)
    byte_count=models.PositiveIntegerField(default=0)
    updated_status=models.CharField(max_length=64,blank=True)
    sealed_at=models.DateTimeField(null=True)
    class Meta:
        constraints=[
            unique(("organization","connection","id"),"bank_round_scope_key"),
            unique(("job","attempt"),"bank_job_attempt_once"),
            check(Q(state__in=("staging","sealed","abandoned")),"bank_round_state"),
        ]

class SyncPage(Owned):
    connection=models.ForeignKey(IntegrationConnection,on_delete=P)
    round=models.ForeignKey(SyncRound,on_delete=P)
    number=models.PositiveSmallIntegerField()
    digest=models.CharField(max_length=64)
    count=models.PositiveIntegerField()
    byte_count=models.PositiveIntegerField()
    cursor_digest=models.CharField(max_length=64)
    has_more=models.BooleanField()
    # Ciphertext is destroyed on seal/abandon or recovery expiry. Permanent digest remains.
    envelope=models.JSONField(null=True)
    class Meta:
        constraints=[unique(("round","number"),"bank_page_position"),check(Q(number__gte=1,count__lte=500),"bank_page_bound")]

class BankMutation(Owned):
    actor=owner_fk()
    request_key=models.UUIDField()
    operation=models.CharField(max_length=24)
    target_id=models.UUIDField()
    intent_digest=models.CharField(max_length=64)
    # Contains only authorized safe DTOs; never used for consent or credentials.
    result=models.JSONField()
    private_evidence=models.JSONField(default=dict)
    class Meta:
        constraints=[unique(("organization","actor","operation","request_key"),"bank_mutation_key")]

class WebhookReceipt(Owned):
    processed_at=models.DateTimeField(null=True)
    connection=models.ForeignKey(IntegrationConnection,on_delete=P)
    digest=models.CharField(max_length=64)
    generation=models.PositiveBigIntegerField()
    class Meta:
        constraints=[unique(("connection","generation","digest"),"bank_hint_receipt")]
        indexes=[models.Index(fields=["created_at"])]


# Register the independent Stage 07 model families with the same Django app.
# Import after Owned and the connection/round anchors exist to avoid a cycle.
from . import event_models as _event_models  # noqa: E402, F401
from . import rule_models as _rule_models  # noqa: E402, F401
