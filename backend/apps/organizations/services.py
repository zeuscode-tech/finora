import hashlib
import secrets
from datetime import timedelta, date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction, IntegrityError
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, NotFound, ValidationError
from apps.audit.services import append
from .models import Organization, OrganizationMembership, Invitation
from apps.fx.models import Currency

ROLES = {"owner", "editor", "viewer"}

def reporting_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValidationError({"reporting_start": "Expected an ISO date (YYYY-MM-DD)."})

def locked_org(org_id):
    org = Organization.objects.select_for_update().filter(pk=org_id).first()
    if org is None:
        raise NotFound("Organization not found.")
    return org

def membership(user, org_id, *, owner=False):
    member = OrganizationMembership.objects.select_related("organization").filter(organization_id=org_id, user=user, state="active", organization__status="active").first()
    if not member: raise NotFound("Organization not found.")
    if owner and member.role != "owner": raise PermissionDenied("Owner required.")
    return member

def org_data(org):
    return {"id": str(org.id), "name": org.name, "base_currency": org.base_currency_id, "timezone": org.timezone, "reporting_start": org.reporting_start.isoformat(), "authorization_revision": org.authorization_revision, "data_revision": org.data_revision}

def member_data(m):
    return {"id": str(m.id), "user_id": str(m.user_id), "email": m.user.email, "role": m.role, "state": m.state}

def valid_timezone(name):
    try: ZoneInfo(name)
    except (ZoneInfoNotFoundError, TypeError, ValueError): raise ValidationError({"timezone": "Unknown IANA timezone."})

@transaction.atomic
def create_org(user, data, request_id):
    if not user.verified_at: raise PermissionDenied("Email verification required.")
    currency = Currency.objects.filter(pk=data.get("base_currency"), enabled=True).first()
    if not currency: raise ValidationError({"base_currency": "Unsupported currency."})
    valid_timezone(data.get("timezone"))
    if not data.get("name") or not data.get("reporting_start"): raise ValidationError("Name and reporting start required.")
    org = Organization.objects.create(name=data["name"], base_currency=currency, timezone=data["timezone"], reporting_start=reporting_date(data["reporting_start"]))
    OrganizationMembership.objects.create(organization=org, user=user, role="owner")
    append(organization=org, actor=user, action="organization.created", subject_type="organization", subject_id=org.id, request_id=request_id, after=org_data(org))
    return org

@transaction.atomic
def update_org(user, org_id, data, request_id):
    org = locked_org(org_id)
    membership(user, org_id, owner=True)
    before = org_data(org)
    if "timezone" in data: valid_timezone(data["timezone"]); org.timezone = data["timezone"]
    if "name" in data: org.name = data["name"]
    if "reporting_start" in data: org.reporting_start = reporting_date(data["reporting_start"])
    # Base-currency mutation is deliberately disabled pending the posting-lock implementation.
    if "base_currency" in data and data["base_currency"] != org.base_currency_id: raise ValidationError({"base_currency": "Cannot change in Stage 04."})
    org.save()
    append(organization=org, actor=user, action="organization.updated", subject_type="organization", subject_id=org.id, request_id=request_id, before=before, after=org_data(org))
    return org

@transaction.atomic
def invite(user, org_id, email, role, request_id):
    org = locked_org(org_id)
    membership(user, org_id, owner=True)
    email = email.strip().lower()
    if role not in ("editor", "viewer") or "@" not in email: raise ValidationError("Invalid invitation.")
    if OrganizationMembership.objects.filter(organization=org, user__email=email, state="active").exists(): raise ValidationError("Already a member.")
    # Expired pending invitations are revoked under the same org lock.
    Invitation.objects.filter(organization=org, email=email, accepted_at__isnull=True, revoked_at__isnull=True, expires_at__lte=timezone.now()).update(revoked_at=timezone.now())
    from apps.billing.quota import check_growth
    active_seats = OrganizationMembership.objects.filter(organization=org, state="active").count()
    pending = Invitation.objects.filter(organization=org, accepted_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now())
    if not pending.filter(email=email).exists():
        check_growth(org, "seats", active_seats + pending.count())
    raw = secrets.token_urlsafe(32)
    obj = Invitation.objects.create(organization=org, email=email, role=role, token_hash=hashlib.sha256(raw.encode()).hexdigest(), expires_at=timezone.now()+timedelta(hours=72), invited_by=user)
    append(organization=org, actor=user, action="invitation.created", subject_type="invitation", subject_id=obj.id, request_id=request_id, after={"role": role, "email_hash": hashlib.sha256(email.encode()).hexdigest()})
    transaction.on_commit(lambda: send_mail("Finora invitation", f"Open {settings.FRONTEND_ORIGIN}/invitation?token={raw}", settings.DEFAULT_FROM_EMAIL, [email]))
    return obj

@transaction.atomic
def accept_invite(user, raw, request_id):
    if not user.verified_at: raise PermissionDenied("Verify email first.")
    # Take the organization lock before the invitation row, matching the owner
    # revoke/invite paths. The initial read is only a routing hint; recheck all
    # invitation state after acquiring both locks.
    digest = hashlib.sha256(raw.encode()).hexdigest()
    candidate = Invitation.objects.filter(token_hash=digest).values("organization_id").first()
    if not candidate: raise ValidationError("Invalid or expired invitation.")
    org = locked_org(candidate["organization_id"])
    obj = Invitation.objects.select_for_update().filter(token_hash=digest, organization=org).first()
    if not obj or obj.accepted_at or obj.revoked_at or obj.expires_at <= timezone.now(): raise ValidationError("Invalid or expired invitation.")
    if obj.email.lower() != user.email.lower(): raise PermissionDenied("Invitation email mismatch.")
    if org.status != "active": raise PermissionDenied("Organization unavailable.")
    member, created = OrganizationMembership.objects.get_or_create(organization=org, user=user, defaults={"role": obj.role})
    if not created and member.state != "active":
        member.state, member.role, member.revoked_at = "active", obj.role, None
        member.save(update_fields=["state", "role", "revoked_at"])
    obj.accepted_at = timezone.now(); obj.save(update_fields=["accepted_at"])
    org.authorization_revision = F("authorization_revision")+1; org.save(update_fields=["authorization_revision"])
    append(organization=org, actor=user, action="invitation.accepted", subject_type="membership", subject_id=member.id, request_id=request_id, after=member_data(member))
    return member

@transaction.atomic
def mutate_member(user, org_id, member_id, *, role=None, revoke=False, request_id):
    org = locked_org(org_id)
    membership(user, org_id, owner=True)
    target = OrganizationMembership.objects.select_for_update().select_related("user").filter(organization=org, pk=member_id, state="active").first()
    if not target: raise NotFound("Member not found.")
    if role and role not in ("editor", "viewer"): raise ValidationError("Owner grant requires ownership transfer.")
    if target.role == "owner" and (revoke or role != "owner") and OrganizationMembership.objects.filter(organization=org, role="owner", state="active").count() <= 1: raise ValidationError("Last Owner cannot be removed.")
    before = member_data(target)
    if revoke: target.state = "revoked"; target.revoked_at = timezone.now()
    elif role: target.role = role
    else: raise ValidationError("No change requested.")
    target.save()
    org.authorization_revision = F("authorization_revision")+1; org.save(update_fields=["authorization_revision"])
    append(organization=org, actor=user, action="membership.revoked" if revoke else "membership.role_changed", subject_type="membership", subject_id=target.id, request_id=request_id, before=before, after=member_data(target))
    return target

@transaction.atomic
def revoke_invite(user, org_id, invitation_id, request_id):
    org = locked_org(org_id)
    membership(user, org_id, owner=True)
    obj = Invitation.objects.select_for_update().filter(pk=invitation_id, organization=org, accepted_at__isnull=True, revoked_at__isnull=True).first()
    if not obj: raise NotFound("Invitation not found.")
    obj.revoked_at=timezone.now(); obj.save(update_fields=["revoked_at"])
    append(organization=org, actor=user, action="invitation.revoked", subject_type="invitation", subject_id=obj.id, request_id=request_id)

@transaction.atomic
def transfer_ownership(user, org_id, target_id, password, request_id):
    from django.contrib.auth import authenticate
    org = locked_org(org_id)
    membership(user, org_id, owner=True)
    if authenticate(username=user.email, password=password) is None: raise PermissionDenied("Reauthentication failed.")
    target = OrganizationMembership.objects.select_for_update().filter(pk=target_id, organization=org, state="active").first()
    if not target: raise NotFound("Member not found.")
    target.role = "owner"; target.save(update_fields=["role"])
    org.authorization_revision = F("authorization_revision")+1; org.save(update_fields=["authorization_revision"])
    append(organization=org, actor=user, action="ownership.transferred", subject_type="membership", subject_id=target.id, request_id=request_id, after={"role": "owner"})
    return target
