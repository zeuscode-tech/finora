"""Shared scoped guards. Never serialize a secret or a provider exception."""
from datetime import timedelta
import hashlib
import json
import os
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from apps.accounts.services import Conflict, Stale, fields
from apps.audit.services import append
from apps.organizations.services import membership
from .models import BankMutation, IntegrationConnection, MODES


class Unavailable(APIException):
    status_code = 503
    default_detail = "Bank integration unavailable."
    default_code = "bank_unavailable"


def uid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError,TypeError,AttributeError):
        raise ValidationError("A valid UUID is required.") from None


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",",":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def current_role(user,org,*,owner=False):
    if not user or not user.pk:
        raise PermissionDenied("Current membership required.")
    actor=get_user_model().objects.only("pk","verified_at","is_active").filter(pk=user.pk,is_active=True,verified_at__isnull=False).first()
    if not actor:
        raise PermissionDenied("Verified active member required.")
    return membership(actor,org.pk,owner=owner).role


def find_connection(org,pk):
    obj=IntegrationConnection.objects.filter(organization=org,pk=uid(pk)).first()
    if not obj:
        raise NotFound("Connection not found.")
    return obj


def mode():
    configured=getattr(settings,"BANK_MODE","disabled")
    return configured if configured==os.environ.get("FINORA_BANK_MODE","disabled") else "disabled"


def owner_revision(org, revision):
    if revision is not None and org.authorization_revision!=revision:
        raise Stale("Reauthenticate against the current organization permissions.")


def adapter(mode_name):
    from .providers import get_provider,ProviderError
    if mode()!=mode_name or mode_name not in MODES:
        raise Unavailable()
    try:
        return get_provider(mode_name)
    except ProviderError:
        raise Unavailable() from None


def ctx(org_id,mode_name,target,purpose,**kwargs):
    return {"organization":str(org_id),"environment":mode_name,
            "target":str(target),"purpose":purpose,**{k:str(v) for k,v in kwargs.items()}}


def check_etag(obj,etag):
    if etag!=f'"{obj.revision}"':
        raise Stale("Refresh this connection before retrying.")


def reason_text(data):
    reason=data.get("reason")
    if not isinstance(reason,str) or not 3<=len(reason.strip())<=300 or any(ord(ch)<32 for ch in reason):
        raise ValidationError({"reason":"A short reason is required."})
    return reason.strip()


def audit(org,actor,action,subject,*,after=None,request_id=None):
    append(organization=org,actor=actor,action="bank."+action,subject_type="bank_resource",subject_id=subject,request_id=request_id or uuid.uuid4(),after=after)


def revise(org):
    type(org).objects.filter(pk=org.pk).update(data_revision=F("data_revision")+1)


def receipt(org,actor,target,op,key,intent):
    k=uid(key)
    h=digest({"target":str(target),"intent":intent})
    old=BankMutation.objects.filter(organization=org,actor=actor,operation=op,request_key=k).first()
    if old and old.intent_digest!=h:
        raise Conflict("Idempotency key is already bound to another request.")
    return old,dict(organization=org,actor=actor,target_id=target,operation=op,request_key=k,intent_digest=h)


def connection_dto(c):
    return {"id":str(c.pk),"mode":c.provider_mode,"state":c.state,"generation":c.generation,"revision":c.revision,
            "etag":f'"{c.revision}"',"synthetic":c.provider_mode=="synthetic_test","delegated_sync":c.delegated_sync,
            "last_attempt_at":c.last_attempt_at,"last_success_at":c.last_success_at,"provider_updated_at":c.provider_updated_at,
            "last_error":c.last_error or None,"remote_revocation":c.remote_revocation,"consent_expires_at":c.consent_expires_at,
            "coverage":"unknown","scope":"transactions:read"}


def account_dto(a):
    return {"id":str(a.pk),"label":a.label,"mask":a.mask or None,"account_kind":a.account_kind,"currency":a.currency,
            "supported":a.supported,"active":a.active,"financial_account_id":str(a.financial_account_id) if a.financial_account_id else None,
            "revision":a.revision}


def job_dto(j):
    return {"id":str(j.pk),"state":j.state,"origin":j.origin,"attempts":j.attempts,"error_code":j.error_code or None,
            "fetched":j.fetched,"staged":j.staged,"new_facts":j.new_facts,"created_at":j.created_at,
            "completed_at":j.completed_at,"coverage":"unknown","generation":j.generation}


def page(request,qs,serialize,scope):
    try:
        if set(request.query_params)-{"limit","cursor"} or any(len(values)!=1 for _,values in request.query_params.lists()):
            raise ValueError
        limit=int(request.query_params.get("limit",50))
        if not 1<=limit<=100: raise ValueError
        binds=[str(request.user.pk),*[str(i) for i in scope]]
        total=qs.count()
        cursor=request.query_params.get("cursor")
        if cursor:
            payload=signing.loads(cursor,salt="bank-list-v1",max_age=timedelta(hours=1))
            if payload["scope"]!=binds: raise ValueError
            qs=qs.filter(pk__gt=uid(payload["last"]))
        rows=list(qs.order_by("pk")[:limit+1])
        next_cursor=signing.dumps({"scope":binds,"last":str(rows[limit-1].pk)},salt="bank-list-v1") if len(rows)>limit else None
        return {"items":[serialize(row) for row in rows[:limit]],"total":total,"next_cursor":next_cursor}
    except (ValueError, TypeError, KeyError, signing.BadSignature,OverflowError):
        raise ValidationError("Invalid cursor or limit.") from None
