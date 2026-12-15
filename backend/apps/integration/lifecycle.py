"""Two-phase consent: release all financial locks for provider I/O, escrow returned grants before use."""
from datetime import timedelta
import hmac
import uuid

from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError, Throttled

from apps.accounts.models import FinancialAccount
from apps.organizations.services import locked_org
from .common import (adapter, mode, ctx, current_role, digest, uid, fields, check_etag, find_connection,
                     reason_text, audit, revise, receipt, connection_dto, account_dto, owner_revision, Conflict, Stale, Unavailable)
from .models import (ConsentAttempt, IntegrationConnection, ConnectionCredential, ExternalAccount, BankMutation,
                     CleanupCredential, SyncJob, ACTIVE_JOBS)
from .providers import ProviderError
from .providers.vault import lookup, seal, unseal


def item_digest(mode_name, value):
    # Cross-tenant candidate search is only a hint: ambiguous matches never route.
    return lookup(value,{"purpose":"webhook-item-routing","environment":mode_name})


def item_identity(connection):
    return unseal(connection.item_envelope,ctx(connection.organization_id,connection.provider_mode,connection.pk,"item"))


def external_identity(account):
    c=account.connection
    return unseal(account.identity_envelope,ctx(account.organization_id,c.provider_mode,account.pk,"external-account"))


def _cred_context(c):
    return ctx(c.organization_id,c.provider_mode,c.pk,"credential",generation=c.generation)


def access(c):
    try:
        row=ConnectionCredential.objects.get(organization_id=c.organization_id,connection=c,generation=c.generation)
        return unseal(row.envelope,_cred_context(c))
    except ConnectionCredential.DoesNotExist:
        raise Unavailable() from None


def _sid(user,org,session_key):
    if not isinstance(session_key,str) or not session_key:
        raise PermissionDenied("An active owner session is required.")
    authoritative=get_user_model().objects.only("pk","password").filter(pk=user.pk,is_active=True,verified_at__isnull=False).first()
    if not authoritative:raise PermissionDenied("Session is no longer current.")
    session=Session.objects.filter(session_key=session_key,expire_date__gt=timezone.now()).first()
    data=session.get_decoded() if session else {}
    if str(data.get(SESSION_KEY))!=str(user.pk) or not hmac.compare_digest(str(data.get(HASH_SESSION_KEY,"")),authoritative.get_session_auth_hash()):
        raise PermissionDenied("Session is no longer current.")
    grant=data.get("bank_owner_reauthentication") or {}
    if (not isinstance(grant,dict) or grant.get("organization_id")!=str(org.pk)
        or grant.get("actor_id")!=str(user.pk) or grant.get("authorization_revision")!=org.authorization_revision
        or type(grant.get("expires_at")) is not int or grant["expires_at"]<=int(timezone.now().timestamp())):
        raise PermissionDenied("A recent owner reauthentication is required.")
    return lookup(session_key,ctx(org.pk,mode(),user.pk,"consent-session"))


def _state(a):
    # Attempt UUID is random. Derivation permits exact replay by the initiating session
    # without persisting a bearer nonce in the database.
    return lookup(str(a.pk),ctx(a.organization_id,a.provider_mode,a.actor_id,"consent-state",session=a.session_digest))


def _state_hash(a,raw):
    return lookup(raw,ctx(a.organization_id,a.provider_mode,a.pk,"state-proof"))


def _pending_dto(a):
    if a.phase!="pending" or a.expires_at<=timezone.now():
        raise Conflict("Consent is not pending; start a new attempt if appropriate.")
    return {"id":str(a.pk),"state":_state(a),"link_token":unseal(a.link_envelope,ctx(a.organization_id,a.provider_mode,a.pk,"link")),
            "mode":a.provider_mode,"link_mode":"update" if _update(a) else "create","expires_at":a.expires_at}


def _update(a):
    return a.reconnect and a.provider_mode=="plaid_sandbox"


def _check_target(a,org):
    if a.reconnect:
        c=find_connection(org,a.target_id)
        if _update(a) and c.state=="revoked":
            raise Conflict("Removed provider items require new consent and explicit mapping.")
        if c.revision!=a.target_revision or c.state not in ("degraded","reconnect_required","revoked") or c.remote_revocation in ("pending","unconfirmed"):
            raise Stale("Connection changed; explicitly start a fresh consent attempt.")
        return c


def _bound(a,actor,org,session_key):
    current_role(actor,org,owner=True)
    if (a.provider_mode!=mode() or a.actor_id!=actor.pk or a.actor_revision!=org.authorization_revision
            or not hmac.compare_digest(a.session_digest,_sid(actor,org,session_key))):
        raise PermissionDenied("Consent scope is no longer current.")


def start(actor,org_id,data,key,session_key,etag=None,*,expected_auth_revision=None):
    fields(data,{"connection_id","delegated_sync"})
    delegated=data.get("delegated_sync",False)
    if type(delegated) is not bool: raise ValidationError("Invalid sync delegation.")
    k=uid(key)
    intent=digest({"body":data,"etag":etag})
    with transaction.atomic():
        org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision)
        name=mode()
        provider=adapter(name)
        sid=_sid(actor,org,session_key)
        old=ConsentAttempt.objects.filter(organization=org,actor=actor,start_key=k).first()
        if old:
            _bound(old,actor,org,session_key)
            if old.start_intent!=intent: raise Conflict("Consent request conflict.")
            return _pending_dto(old)
        if ConsentAttempt.objects.filter(organization=org,created_at__gt=timezone.now()-timedelta(minutes=5)).count()>=20:
            raise Throttled(300)
        reconnect="connection_id" in data
        target_id=uid(data["connection_id"]) if reconnect else uuid.uuid4()
        target=find_connection(org,target_id) if reconnect else None
        if target is None or target.state=="revoked":
            from apps.billing.quota import check_connection_growth
            check_connection_growth(org)
        if target:
            check_etag(target,etag)
            if ConsentAttempt.objects.filter(organization=org,target_id=target.pk,phase__in=("starting","pending","verifying","exchanging"),expires_at__gt=timezone.now()).exists():
                raise Conflict("Another consent attempt is open for this connection.")
        a=ConsentAttempt(organization=org,actor=actor,start_key=k,start_intent=intent,provider_mode=name,
                         target_id=target_id,reconnect=reconnect,target_revision=target.revision if target else None,target_generation=target.generation if target else None,
                         actor_revision=org.authorization_revision,delegated_sync=delegated,session_digest=sid,
                         expires_at=timezone.now()+timedelta(minutes=10))
        _check_target(a,org)
        old_token=None
        if _update(a):
            # A provider Link update may affect the existing grant before our callback.
            # Pause every normal fetch until the official result is verified and the scope reauthorized.
            old_token=access(target)
            from .sync import abandon_jobs
            abandon_jobs(target,"CONSENT_UPDATE_STARTED")
            target.state="reconnect_required";target.scope_revision+=1;target.revision+=1
            target.last_error="CONSENT_UPDATE_PENDING";target.save()
            a.target_revision=target.revision
        a.state_digest=_state_hash(a,_state(a));a.save(force_insert=True)
        audit(org,actor,"consent_started",a.pk)
    try:
        subject=lookup(str(a.target_id),ctx(org_id,name,a.target_id,"consent-subject"))
        issued=provider.start_update(subject,old_token) if _update(a) else provider.start_consent(subject)
    except ProviderError:
        ConsentAttempt.objects.filter(pk=a.pk,phase="starting").update(phase="failed")
        raise Unavailable() from None
    with transaction.atomic():
        org=locked_org(org_id)
        a=ConsentAttempt.objects.select_for_update().get(pk=a.pk,organization=org)
        _bound(a,actor,org,session_key);_check_target(a,org)
        if a.phase!="starting" or a.expires_at<=timezone.now(): raise Conflict("Consent attempt is no longer current.")
        a.expires_at=min(a.expires_at,issued.expires_at)
        a.link_envelope=seal(issued.link_token,ctx(org.pk,name,a.pk,"link"))
        a.phase="pending";a.save()
        return _pending_dto(a)


def accounts_from_provider(c,items,*,renewed=False):
    expiries={a.consent_expires_at for a in items if a.consent_expires_at}
    if len(expiries)>1:raise Conflict("Inconsistent provider consent expiry.")
    if expiries:
        expiry=parse_datetime(expiries.pop())
        if not expiry or timezone.is_naive(expiry) or expiry<=timezone.now():raise Conflict("Provider consent is not current.")
        if c.consent_expires_at!=expiry:
            c.consent_expires_at=expiry;c.save(update_fields=["consent_expires_at"])
    elif renewed and c.consent_expires_at is not None:
        c.consent_expires_at=None;c.save(update_fields=["consent_expires_at"])
    if len(items)>100: raise Conflict("The connection exceeds the supported account limit.")
    # Cap the lifetime identity catalogue too, not just the current response.
    existing={a.identity_digest:a for a in ExternalAccount.objects.filter(organization_id=c.organization_id,connection=c).order_by("id")[:257]}
    if len(existing)>256:raise Conflict("Provider account history exceeds supported bounds.")
    seen=set(); new_count=0
    for item in items:
        code=lookup(item.external_id,ctx(c.organization_id,c.provider_mode,c.pk,"account-scope"))
        if code in seen: raise Conflict("Duplicate provider account identity.")
        seen.add(code)
        a=existing.get(code)
        if a is None:
            new_count+=1
            if len(existing)+new_count>256:raise Conflict("Provider account history exceeds supported bounds.")
            a=ExternalAccount(organization_id=c.organization_id,connection=c,identity_digest=code)
            a.identity_envelope=seal(item.external_id,ctx(c.organization_id,c.provider_mode,a.pk,"external-account"))
        elif a.financial_account_id and (a.currency!=item.currency or not item.supported or item.kind!="depository"):
            # Never bind a new material identity or currency to an old mapping.
            raise Conflict("Mapped provider account became incompatible; resolve explicitly.")
        a.label=item.label[:100];a.mask=item.mask or "";a.account_kind=item.kind
        a.currency=item.currency;a.supported=item.supported;a.active=True;a.save()
    lost=ExternalAccount.objects.filter(connection=c,active=True).exclude(identity_digest__in=seen)
    if lost.filter(financial_account__isnull=False).exists():
        raise Conflict("A mapped account is no longer available; explicitly disable its mapping.")
    lost.update(active=False)


def _escrow(org_id,mode_name,target,token,*,disconnect=False,generation=None):
    row=CleanupCredential(organization_id=org_id,provider_mode=mode_name,target_id=target,
        deadline=timezone.now()+timedelta(hours=24),next_try_at=timezone.now()+timedelta(minutes=2),
        state="queued" if disconnect else "escrow",disconnect=disconnect,generation=generation)
    row.envelope=seal(token,ctx(org_id,mode_name,row.pk,"revoke-only"));row.save(force_insert=True)
    return row


def _queue_cleanup(row_id):
    # This row can only be picked up by the dedicated remote-revocation worker.
    CleanupCredential.objects.filter(pk=row_id,state="escrow").update(state="queued",next_try_at=timezone.now())
    from .tasks import dispatch_cleanup
    transaction.on_commit(lambda: dispatch_cleanup(row_id))



class ConsentPending(Conflict):
    default_code="bank_consent_pending"
    def __init__(self,wait=2):
        self.wait=max(1,min(int(wait),60))
        super().__init__("Provider evidence is not ready. Retry this exact consent confirmation after the indicated delay.")


def _clear_attempt(a,phase):
    a.phase=phase;a.verify_lease=None;a.next_verify_at=None;a.link_envelope=None;a.save()


def _defer_verification(a,fence,exc):
    # The verify phase is read-only. A transport failure AFTER an exchange never comes here.
    with transaction.atomic():
        locked_org(a.organization_id)
        row=ConsentAttempt.objects.select_for_update().get(pk=a.pk)
        if row.phase!="verifying" or row.verify_lease!=fence:
            raise Conflict("Superseded consent verification.")
        if exc.kind=="transient" and row.verify_attempts<5 and row.expires_at>timezone.now():
            wait=min(30,max(2**row.verify_attempts,int(exc.retry_after or 0)))
            row.phase="pending";row.verify_lease=None;row.next_verify_at=timezone.now()+timedelta(seconds=wait);row.save()
        else:
            _clear_attempt(row,"failed")
            wait=None
    if wait is not None:raise ConsentPending(wait) from None
    raise Conflict("The provider could not verify this consent. No new grant was accepted.") from None


def _current_verification(a,fence,actor,session_key):
    org=locked_org(a.organization_id)
    a=ConsentAttempt.objects.select_for_update().get(pk=a.pk,organization=org)
    if a.phase!="verifying" or a.verify_lease!=fence:
        raise Stale("Consent verification no longer owns this attempt.")
    _bound(a,actor,org,session_key)
    if a.expires_at<=timezone.now():raise Conflict("Consent expired during verification.")
    return org,a,_check_target(a,org)


def _finish_update(a,fence,actor,session_key,items):
    """Rebind the EXISTING, server-verified Item. Never attempt an exchange or an orphan revoke here."""
    try:
        with transaction.atomic():
            org,a,c=_current_verification(a,fence,actor,session_key)
            if not c or c.generation!=a.target_generation or c.state!="reconnect_required":
                raise Stale("Original consent generation changed.")
            from .sync import _cursor_ctx,_cursor_hash
            old_token=access(c)
            cursor=unseal(c.cursor_envelope,_cursor_ctx(c)) if c.cursor_envelope is not None else None
            c.generation+=1;c.scope_revision+=1;c.revision+=1;c.authorized_by=actor
            c.state="active";c.last_error="";c.remote_revocation="not_requested";c.delegated_sync=a.delegated_sync
            if cursor is not None:
                c.cursor_envelope=seal(cursor,_cursor_ctx(c));c.cursor_digest=_cursor_hash(c,cursor)
            c.save()
            cred=ConnectionCredential.objects.select_for_update().get(organization=org,connection=c,generation=a.target_generation)
            cred.generation=c.generation;cred.envelope=seal(old_token,_cred_context(c));cred.save()
            accounts_from_provider(c,items,renewed=True)
            a.target_revision=c.generation;_clear_attempt(a,"active")
            audit(org,actor,"same_item_update_verified",c.pk,after={"generation":c.generation,"cursor_rebound":cursor is not None})
            revise(org)
            return connection_dto(c)
    except Exception:
        # The existing item was already quarantined BEFORE Link was issued. Maintain that quarantine.
        # Do not remove its original item as if it were an unrelated newly issued orphan grant,
        # especially if a newer generation already completed independent owner authorization.
        with transaction.atomic():
            org=locked_org(a.organization_id)
            row=ConsentAttempt.objects.select_for_update().get(pk=a.pk,organization=org)
            if row.phase=="verifying" and row.verify_lease==fence:
                _clear_attempt(row,"failed")
                IntegrationConnection.objects.filter(organization=org,pk=row.target_id,
                    generation=row.target_generation,state="reconnect_required").update(last_error="UPDATE_REVIEW_REQUIRED")
                audit(org,None,"item_update_quarantined",row.target_id)
        raise


def complete(actor,org_id,data,key,session_key,*,expected_auth_revision=None):
    fields(data,{"attempt_id","state","public_token","link_session_id"},{"attempt_id","state"})
    k=uid(key)
    if not isinstance(data["state"],str) or len(data["state"])!=64:
        raise ValidationError("Invalid consent response.")
    with transaction.atomic():
        org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision)
        a=ConsentAttempt.objects.select_for_update().filter(organization=org,actor=actor,pk=uid(data["attempt_id"])).first()
        if not a:raise NotFound("Consent attempt not found.")
        update=_update(a)
        field="link_session_id" if update else "public_token"
        if set(data)!={"attempt_id","state",field} or not isinstance(data[field],str) or not 1<=len(data[field])<=4096:
            raise ValidationError("Invalid consent response for this Link mode.")
        _bound(a,actor,org,session_key)
        if not hmac.compare_digest(_state_hash(a,data["state"]),a.state_digest):
            raise PermissionDenied("Invalid consent state.")
        if ConsentAttempt.objects.filter(organization=org,actor=actor,complete_key=k).exclude(pk=a.pk).exists():
            raise Conflict("Consent completion key belongs to another attempt.")
        intent=lookup(data[field],ctx(org_id,a.provider_mode,a.pk,"complete-intent",state=a.state_digest,kind=field))
        if a.complete_key and (a.complete_key!=k or not hmac.compare_digest(a.complete_intent,intent)):
            raise Conflict("This single-use attempt has already been claimed.")
        if a.phase=="active":
            c=find_connection(org,a.target_id)
            if c.state=="revoked" or a.target_revision!=c.generation:raise Stale("The original consent grant is no longer current.")
            return connection_dto(c)
        now=timezone.now()
        if a.phase not in ("pending","verifying") or a.expires_at<=now:raise Conflict("Consent attempt expired or consumed.")
        if a.next_verify_at and a.next_verify_at>now:raise ConsentPending((a.next_verify_at-now).total_seconds())
        if a.verify_attempts>=5:raise Conflict("Consent verification attempts exhausted.")
        target=_check_target(a,org)
        provider=adapter(a.provider_mode)
        link=unseal(a.link_envelope,ctx(org.pk,a.provider_mode,a.pk,"link"))
        a.complete_key=k;a.complete_intent=intent
        verify=a.provider_mode=="plaid_sandbox"
        fence=None
        if verify:
            fence=uuid.uuid4()
            a.phase="verifying";a.verify_lease=fence;a.verify_attempts+=1;a.next_verify_at=now+timedelta(seconds=45)
            if update:
                old_token=access(target)
                expected_item=item_identity(target)
        else:
            a.phase="exchanging";a.link_envelope=None
        a.save()
    if verify:
        try:
            if update:
                items=provider.complete_update(link,data[field],old_token,expected_item)
            else:
                provider.verify_initial(link,data[field])
        except ProviderError as exc:
            _defer_verification(a,fence,exc)
        if update:return _finish_update(a,fence,actor,session_key,items)
        with transaction.atomic():
            _,a,_=_current_verification(a,fence,actor,session_key)
            # No path from this durable state back to verify/exchange after provider-side issue.
            _clear_attempt(a,"exchanging")
    try:
        grant=(provider.exchange_verified(data[field]) if verify else provider.complete_consent(link,data[field]))
    except ProviderError as exc:
        cleanup_token=getattr(exc,"cleanup_token",None)
        with transaction.atomic():
            locked_org(org_id)
            ConsentAttempt.objects.filter(pk=a.pk,phase="exchanging").update(phase="ambiguous" if exc.kind in ("ambiguous","transient") else "failed")
            if isinstance(cleanup_token,str) and cleanup_token:
                orphan=_escrow(org_id,a.provider_mode,a.target_id,cleanup_token)
                _queue_cleanup(orphan.pk)
        raise Conflict("Consent exchange did not yield a verified grant.") from None
    try:
        escrow=_escrow(org_id,a.provider_mode,a.target_id,grant.access_token)
    except Exception:
        # A newly ISSUED token is known in-process; storage/key failure must not silently
        # abandon it. No external call is made inside a database transaction, and this
        # path never handles an update-mode pre-existing credential.
        try:
            provider.revoke(grant.access_token)
            remote_removed=True
        except Exception:
            remote_removed=False
        try:
            with transaction.atomic():
                org=locked_org(org_id)
                ConsentAttempt.objects.filter(pk=a.pk,phase="exchanging").update(phase="failed" if remote_removed else "ambiguous")
                audit(org,None,"grant_escrow_failed",a.pk,after={"remote_removed":remote_removed})
            if not remote_removed:
                with transaction.atomic():
                    org=locked_org(org_id)
                    recovery=_escrow(org_id,a.provider_mode,a.target_id,grant.access_token)
                    _queue_cleanup(recovery.pk)
        except Exception:
            # If storage still cannot accept a record, the pre-exchange intent remains
            # visible as exchanging, then ambiguous on expiry. Never exchange it again.
            pass
        raise Unavailable() from None
    try:
        with transaction.atomic():
            org=locked_org(org_id);_bound(a,actor,org,session_key);_check_target(a,org)
            if a.expires_at<=timezone.now(): raise Conflict("Consent expired during exchange.")
        items=provider.list_accounts(grant.access_token)
        with transaction.atomic():
            org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision)
            a=ConsentAttempt.objects.select_for_update().get(pk=a.pk,organization=org)
            _bound(a,actor,org,session_key)
            if a.phase!="exchanging" or a.expires_at<=timezone.now(): raise Conflict("Consent is no longer current.")
            guard=CleanupCredential.objects.select_for_update().get(pk=escrow.pk)
            if guard.state!="escrow": raise Conflict("Remote cleanup has already started.")
            target=_check_target(a,org)
            if target is None or target.state=="revoked":
                from apps.billing.quota import check_connection_growth
                check_connection_growth(org)
            identifier=lookup(grant.item_id,ctx(org.pk,a.provider_mode,org.pk,"tenant-item-identity"))
            existing=IntegrationConnection.objects.filter(organization=org,provider_mode=a.provider_mode,item_digest=identifier).first()
            if target:
                if not existing or existing.pk!=target.pk: raise Conflict("Provider returned a different item; old scope is not reused.")
                c=target;c.generation+=1;c.scope_revision+=1;c.revision+=1
                c.cursor_envelope=None;c.cursor_digest="";c.last_success_at=None;c.provider_updated_at=None
            elif existing:
                raise Conflict("Item already represented; explicit reconnect is required.")
            else:
                c=IntegrationConnection(pk=a.target_id,organization=org,provider_mode=a.provider_mode,item_digest=identifier,routing_digest=item_digest(a.provider_mode,grant.item_id))
                c.item_envelope=seal(grant.item_id,ctx(org.pk,a.provider_mode,c.pk,"item"))
            c.authorized_by=actor;c.delegated_sync=a.delegated_sync;c.state="active";c.remote_revocation="not_requested";c.last_error="";c.save()
            ConnectionCredential.objects.update_or_create(connection=c,defaults={"organization":org,"generation":c.generation,"envelope":seal(grant.access_token,_cred_context(c))})
            accounts_from_provider(c,items,renewed=True)
            guard.envelope=None;guard.state="erased";guard.save()
            a.phase="active";a.target_revision=c.generation;a.save()
            audit(org,actor,"consent_completed",c.pk,after={"mode":c.provider_mode,"generation":c.generation});revise(org)
            return connection_dto(c)
    except Exception as exc:
        with transaction.atomic():
            locked_org(org_id)
            ConsentAttempt.objects.filter(pk=a.pk,phase="exchanging").update(phase="failed")
            _queue_cleanup(escrow.pk)
        if isinstance(exc,ProviderError): raise Unavailable() from None
        raise


@transaction.atomic
def cancel(actor,org_id,pk,key,session_key,*,expected_auth_revision=None):
    org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision)
    a=ConsentAttempt.objects.filter(pk=pk,organization=org,actor=actor).first()
    if not a: raise NotFound("Consent attempt not found.")
    _bound(a,actor,org,session_key)
    old,args=receipt(org,actor,a.pk,"consent_cancel",key,{})
    if old: return old.result
    if a.phase not in ("starting","pending"): raise Conflict("Consent is no longer pending.")
    a.link_envelope=None;a.phase="cancelled";a.save()
    result={"id":str(a.pk),"status":"cancelled"}
    BankMutation.objects.create(**args,result=result)
    audit(org,actor,"consent_cancelled",a.pk)
    return result


@transaction.atomic
def map_account(actor,org_id,pk,data,key,etag,*,expected_auth_revision=None):
    fields(data,{"external_account_id","financial_account_id","reason"},{"external_account_id","financial_account_id","reason"})
    org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision)
    c=find_connection(org,pk)
    if c.state not in ("active","degraded") and data["financial_account_id"] is not None: raise Conflict("Current consent required for a new mapping.")
    old,args=receipt(org,actor,c.pk,"mapping",key,{"data":data,"etag":etag})
    if old:return old.result
    check_etag(c,etag);reason=reason_text(data)
    a=ExternalAccount.objects.filter(organization=org,connection=c,pk=uid(data["external_account_id"])).first()
    if not a:raise NotFound("External account not found.")
    target=None
    if data["financial_account_id"] is not None:
        target=FinancialAccount.objects.select_related("currency").filter(organization=org,pk=uid(data["financial_account_id"])).first()
        if not target: raise NotFound("Financial account not found.")
        if not a.supported or not a.active or a.account_kind!="depository" or target.type!="bank" or target.state!="active" or target.currency_id!=a.currency or not target.currency.enabled:
            raise Conflict("Select an active, compatible native bank account.")
        if ExternalAccount.objects.filter(organization=org,financial_account=target).exclude(pk=a.pk).exists():
            raise Conflict("Financial account already mapped.")
        if a.financial_account_id and a.financial_account_id!=target.pk:
            raise Conflict("Disable the existing mapping explicitly before remapping.")
    previous=a.financial_account_id
    a.financial_account=target;a.revision+=1;a.save()
    c.scope_revision+=1;c.revision+=1;c.save()
    result=account_dto(a); BankMutation.objects.create(**args,result=result,private_evidence={
        "external_account_id":str(a.pk),"previous_account_id":str(previous) if previous else None,
        "new_account_id":str(target.pk) if target else None,"mapping_revision":a.revision,
        "scope_revision":c.scope_revision,"reason":reason})
    audit(org,actor,"mapping_updated",a.pk,after={"financial_account":str(a.financial_account_id),"revision":a.revision,"reason":reason})
    revise(org);return result


@transaction.atomic
def disconnect(actor,org_id,pk,data,key,etag,*,expected_auth_revision=None):
    fields(data,{"reason","confirm"},{"reason","confirm"})
    org=locked_org(org_id);current_role(actor,org,owner=True);owner_revision(org,expected_auth_revision);c=find_connection(org,pk)
    old,args=receipt(org,actor,c.pk,"disconnect",key,{"data":data,"etag":etag})
    if old: return connection_dto(c)
    check_etag(c,etag); reason=reason_text(data)
    if data.get("confirm") is not True: raise ValidationError("Explicit disconnect confirmation is required.")
    if c.state=="revoked": raise Conflict("Connection is already revoked.")
    new_gen=c.generation+1
    # Losing a wrapping key must never prevent immediate *local* revocation.
    # Prefer a purpose-separate cleanup box; keep only the old ciphertext on key outage.
    try:
        token=access(c)
        rev=_escrow(org.pk,c.provider_mode,c.pk,token,disconnect=True,generation=new_gen)
    except (Unavailable,ProviderError):
        envelope=ConnectionCredential.objects.filter(connection=c,organization=org).values_list("envelope",flat=True).first()
        rev=CleanupCredential.objects.create(organization=org,target_id=c.pk,provider_mode=c.provider_mode,
            envelope=envelope,credential_context="detached",state="queued" if envelope else "unconfirmed",disconnect=True,generation=new_gen,
            deadline=timezone.now()+timedelta(hours=24))
    rev.next_try_at=timezone.now();rev.save(update_fields=["next_try_at"])
    ConnectionCredential.objects.filter(connection=c).delete()
    c.generation=new_gen;c.revision+=1;c.scope_revision+=1;c.state="revoked";c.remote_revocation="pending" if rev.state=="queued" else "unconfirmed"
    c.cursor_envelope=None;c.cursor_digest="";c.delegated_sync=False;c.save()
    from .sync import abandon_jobs
    abandon_jobs(c,"CONNECTION_REVOKED")
    BankMutation.objects.create(**args,result={"id":str(c.pk)})
    audit(org,actor,"disconnect_local",c.pk,after={"reason":reason,"generation":new_gen,"remote":c.remote_revocation})
    revise(org)
    from .tasks import dispatch_cleanup
    if rev.state=="queued":transaction.on_commit(lambda:dispatch_cleanup(rev.pk))
    return connection_dto(c)
