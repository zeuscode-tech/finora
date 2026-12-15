"""Conservative, owner-authorized polling. No fetching or posting in the scheduler."""
from datetime import timedelta
import uuid

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from apps.accounts import services as base
from apps.finance.obligation_reads import authorized_org
from apps.organizations.models import OrganizationMembership
from apps.organizations.services import locked_org
from .common import current_role, mode, receipt as bank_receipt
from .providers import check_mode, ProviderError
from .models import BankMutation, IntegrationConnection, ExternalAccount
from .rule_models import BankSyncSchedule as Policy, INTERVALS
from .rules import _rev, _text, canon_key, key_hash

MAX_PER_TICK = 20


def _connection(org, pk):
    row = IntegrationConnection.objects.filter(organization=org, pk=pk).first()
    if row is None:
        raise NotFound("Connection not found.")
    return row


def _ineligible(org, conn, policy, now):
    # Conservatively require a fresh policy after account remapping, a reconnect or *any*
    # workspace membership change. Revoking and re-granting a role doesn't resurrect authority.
    if mode() != conn.provider_mode:
        return "provider_mode_disabled"
    try:
        check_mode(conn.provider_mode)
    except ProviderError:
        return "provider_mode_disabled"
    if conn.state not in ("active", "degraded") or (conn.consent_expires_at and conn.consent_expires_at <= now):
        return "connection_unavailable"
    if policy.generation != conn.generation or policy.scope_revision != conn.scope_revision:
        return "connection_scope_changed"
    if org.status != "active" or policy.authorization_revision != org.authorization_revision:
        return "workspace_authority_changed"
    if not OrganizationMembership.objects.filter(organization=org, user_id=policy.authorized_by_id, state="active", role="owner", user__is_active=True, user__verified_at__isnull=False).exists():
        return "owner_authorization_required"
    if conn.authorized_by_id != policy.authorized_by_id and not OrganizationMembership.objects.filter(organization=org, user_id=conn.authorized_by_id, state="active", role="owner", user__is_active=True, user__verified_at__isnull=False).exists():
        return "connection_owner_authorization_required"
    if not ExternalAccount.objects.filter(organization=org, connection=conn, active=True, supported=True, financial_account__state="active").exists():
        return "mapped_account_required"
    return ""


def _data(org, conn, policy):
    if not policy:
        return {"id": None, "connection_id": str(conn.pk), "revision": 0, "generation": conn.generation, "enabled": False, "interval_hours": 6, "next_due_at": None, "paused_reason": None, "last_checked_at": None, "last_dispatch": None}
    pause = _ineligible(org, conn, policy, timezone.now()) if policy.enabled else policy.paused_reason
    enabled = policy.enabled and not pause
    return {"id": str(policy.pk), "connection_id": str(conn.pk), "revision": policy.revision, "generation": policy.generation,
            "enabled": bool(enabled), "interval_hours": policy.interval_hours,
            "next_due_at": policy.next_due_at.isoformat() if enabled else None, "paused_reason": pause or None, "last_checked_at": policy.last_checked_at.isoformat() if policy.last_checked_at else None, "last_dispatch": policy.last_result or None}


def _next(policy, after):
    # A stable positive spreading window [0, 15m]. Do not catch up missed rounds.
    jitter = uuid.uuid5(policy.pk, after.isoformat()).int % 901
    return after + timedelta(hours=policy.interval_hours, seconds=jitter)


@transaction.atomic
def read(user, org_id, connection_id):
    org = authorized_org(user, org_id)
    current_role(user, org)
    conn = _connection(org, connection_id)
    return _data(org, conn, Policy.objects.filter(organization=org, connection=conn).first())


@transaction.atomic
def configure(user, org_id, connection_id, data, etag, key, rid, *, expected_authorization_revision=None):
    """The session-bound HTTP wrapper must verify recent reauthentication, including replay."""
    org = base.writer(user, org_id)
    current_role(user, org, owner=True)
    if expected_authorization_revision is not None and expected_authorization_revision != org.authorization_revision:
        raise PermissionDenied("Workspace authorization changed after reauthentication.")
    key = canon_key(key)
    conn = _connection(org, connection_id)
    base.fields(data, {"enabled", "interval_hours", "reason"}, {"enabled", "reason"})
    if type(data["enabled"]) is not bool or ("interval_hours" in data and (type(data["interval_hours"]) is not int or data["interval_hours"] not in INTERVALS)):
        raise ValidationError("Use a boolean enable flag and a supported interval of 6, 12 or 24 hours.")
    reason = _text(data["reason"], "reason", 300)
    previous, command = bank_receipt(org, user, conn.pk, "poll_policy", key, {"body": data, "etag": etag})
    digest = command["intent_digest"]
    if previous:
        # A previous successful configuration does not revive revoked or superseded policy.
        live = Policy.objects.filter(organization=org, connection=conn).first()
        if not live or live.revision != previous.result["revision"]:
            raise base.Stale("The saved polling policy has been superseded.")
        return _data(org, conn, live)
    def apply():
        policy = Policy.objects.filter(organization=org, connection=conn).first()
        if policy and policy.authorized_by_id == user.pk and policy.last_key_hash == key_hash(key):
            if policy.last_command_digest != digest:
                raise base.Conflict("The policy key was used for a different request.")
            return _data(org, conn, policy)
        _rev(etag, policy.revision if policy else 0)
        if not policy:
            policy = Policy(organization=org, connection=conn, revision=0)
        policy.revision += 1
        policy.generation, policy.scope_revision = conn.generation, conn.scope_revision
        policy.authorization_revision = org.authorization_revision
        policy.authorized_by = user
        policy.enabled, policy.interval_hours = data["enabled"], data.get("interval_hours", policy.interval_hours)
        policy.reason, policy.paused_reason = reason, ""
        policy.last_key_hash, policy.last_command_digest = key_hash(key), digest
        now = timezone.now()
        if policy.enabled:
            from apps.billing.quota import require_growth
            require_growth(org, "bank.schedule.enable", now=now)
            if _ineligible(org, conn, policy, now):
                raise base.Conflict("An active mapped connection with current authorization is required.")
            policy.next_due_at = _next(policy, now)
        else:
            policy.next_due_at = None
        policy.save()
        base.log(org, user, rid, "bank.poll.configured", policy, after={"revision": policy.revision, "enabled": policy.enabled, "interval_hours": policy.interval_hours, "digest": digest})
        BankMutation.objects.create(**command, result={"revision": policy.revision})
        return _data(org, conn, policy)
    return apply()


def validate_scheduled_job(org, conn, job):
    """Called by the sync worker at each authority boundary, under the org-first lock."""
    intent = job.intent
    if job.origin != "schedule" or not isinstance(intent, dict):
        raise PermissionDenied("Scheduled authority is unavailable.")
    policy = Policy.objects.filter(organization=org, connection=conn, enabled=True).first()
    if (not policy or str(policy.pk) != intent.get("policy_id") or policy.revision != intent.get("policy_revision")
            or job.request_key != uuid.uuid5(policy.pk, f"scheduled:{policy.revision}:{intent.get('scheduled_for')}")
            or job.organization_id != org.pk or job.connection_id != conn.pk
            or job.actor_id != policy.authorized_by_id or job.generation != policy.generation
            or job.scope_revision != policy.scope_revision or _ineligible(org, conn, policy, timezone.now())):
        raise PermissionDenied("Scheduled authority is unavailable.")


@transaction.atomic
def _dispatch_one(org_id, policy_id, now):
    org = locked_org(org_id)
    policy = Policy.objects.select_related("connection", "authorized_by").filter(organization=org, pk=policy_id, enabled=True, next_due_at__lte=now).first()
    if policy is None:
        return "not_due"
    conn = policy.connection
    if conn.organization_id != org.pk:
        raise PermissionDenied("Connection scope changed.")
    cause = _ineligible(org, conn, policy, now)
    if cause:
        policy.enabled, policy.next_due_at, policy.paused_reason = False, None, cause
        policy.revision += 1
        policy.last_checked_at, policy.last_result = now, "paused"
        policy.save(update_fields=["enabled", "next_due_at", "paused_reason", "revision", "last_checked_at", "last_result"])
        base.log(org, None, uuid.uuid4(), "bank.poll.paused", policy, after={"code": cause, "revision": policy.revision})
        return "paused"
    due = policy.next_due_at.isoformat()
    intent = {"policy_id": str(policy.pk), "policy_revision": policy.revision, "scheduled_for": due}
    request_key = uuid.uuid5(policy.pk, f"scheduled:{policy.revision}:{due}")
    from .sync import enqueue
    try:
        # An inner savepoint rolls back a rejected job while preserving the backoff decision.
        # enqueue is a DB/outbox operation; dispatch runs only after outer commit.
        with transaction.atomic():
            enqueue(org, conn, policy.authorized_by, request_key=request_key, origin="schedule", intent=intent)
        state = "queued"
    except APIException as exc:
        if exc.status_code not in (403, 404, 409, 412, 429, 503):
            raise
        # No immediate retry; no duplicate intent and no hidden success.
        state = "deferred"
    policy.next_due_at = _next(policy, now)
    policy.last_checked_at, policy.last_result = now, state
    policy.save(update_fields=["next_due_at", "last_checked_at", "last_result"])
    return state


def poll_due(*, limit=MAX_PER_TICK, now=None):
    if type(limit) is not int or not 1 <= limit <= MAX_PER_TICK:
        raise ValueError("Invalid polling tick limit.")
    now = timezone.now() if now is None else now
    if timezone.is_naive(now):
        raise ValueError("Timezone-aware tick required.")
    due = list(Policy.objects.filter(enabled=True, next_due_at__lte=now).order_by("next_due_at", "id").values_list("organization_id", "pk")[:limit])
    counts = {"queued": 0, "paused": 0, "deferred": 0, "not_due": 0}
    for org_id, policy_id in due:
        counts[_dispatch_one(org_id, policy_id, now)] += 1
    return counts
