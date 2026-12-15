"""Actor-private service boundary. IDs/ETags/cursors are selectors, never grants."""
import hashlib
import hmac
import os
import re
import unicodedata
from datetime import timedelta, timezone as dtz
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, Throttled, ValidationError

from apps.accounts.services import Conflict, Stale, fields
from apps.audit.services import append
from apps.organizations.models import Organization, OrganizationMembership
from apps.organizations.services import locked_org
from apps.reporting.services import owned_snapshot

from . import privacy
from .models import ACTIVE, MODES, AssistantJob as Job, AssistantReceipt as Receipt, AssistantThread as Thread, AssistantTurn as Turn, GrantEpoch

TTL = timedelta(hours=24)
LIMITS = {"prompt_chars":2000,"turns_per_thread":20,"facts":50,"page":50,"active_per_actor":1,"active_per_org":4,
          "daily_actor":20,"daily_org":100,"retention_hours":24}


class Disabled(APIException):
    status_code, default_code, default_detail = 503, "assistant_disabled", "The assistant is disabled."


class Expired(APIException):
    status_code, default_code, default_detail = 410, "assistant_expired", "This temporary conversation or source has expired."


class Quota(Throttled):
    default_code = "assistant_quota"


def mode():
    configured = getattr(settings,"ASSISTANT_MODE","deterministic")
    runtime = os.getenv("FINORA_ASSISTANT_MODE","deterministic")
    if configured != runtime or configured not in MODES: return "disabled"
    if configured!="deterministic" and (os.getenv("FINORA_ASSISTANT_ISOLATED_TEST")!="1"
        or os.getenv("DJANGO_SETTINGS_MODULE","").endswith(".production")): return "disabled"
    return configured


def uid(x):
    try:
        if not isinstance(x,(str,UUID)): raise ValueError
        return UUID(str(x))
    except (ValueError,TypeError,AttributeError):
        raise ValidationError("A valid UUID is required.") from None


def auth(user,org_id,*,lock=False):
    """Org lock -> user lock (global actor quota/identity) -> private row; NEVER infer under these locks."""
    if not getattr(user,"pk",None): raise PermissionDenied("Verified identity required.")
    org = locked_org(org_id) if lock else Organization.objects.filter(pk=org_id).first()
    if not org or org.status!="active": raise NotFound()
    actors=get_user_model().objects
    if lock: actors=actors.select_for_update()
    actor=actors.filter(pk=user.pk,is_active=True,verified_at__isnull=False).first()
    if not actor: raise PermissionDenied("Verified identity required.")
    m=OrganizationMembership.objects.filter(organization=org,user=actor,state="active",role__in=("owner","editor","viewer")).first()
    if not m: raise NotFound()
    epoch=GrantEpoch.objects.filter(membership=m).values_list("generation",flat=True).first() or 1
    return org,actor,m,epoch


def guard_mode(expected=None):
    actual=mode()
    if actual=="disabled" or (expected is not None and actual!=expected): raise Disabled()
    return actual


def audit(org,actor,action,target):
    append(organization=org,actor=actor,action="assistant."+action,subject_type="assistant",subject_id=target,request_id=uuid4())


def _ctx(t,purpose):
    return privacy.context(t.organization_id,t.actor_id,t.thread_id if isinstance(t,Turn) else t.pk,
                           t.pk if isinstance(t,Turn) else None,purpose)


def _thread(scope,identifier,*,hidden=False):
    org,actor,m,ep=scope
    t=Thread.objects.filter(pk=uid(identifier),organization=org,actor=actor,membership=m,generation=ep).first()
    if not t or (t.state=="deleted" and not hidden): raise NotFound()
    if not hidden and (t.state=="expired" or t.expires_at<=timezone.now()): raise Expired()
    return t


def _turn(scope,t,turn_id,*,expired=False):
    v=Turn.objects.filter(pk=uid(turn_id),organization=scope[0],actor=scope[1],thread=t).first()
    if not v: raise NotFound()
    if not expired and (v.expires_at<=timezone.now() or v.purged_at or v.state=="expired"): raise Expired()
    return v


def _version(x,seen,*,optional=False):
    if x is None and optional:return
    if isinstance(x,str) and re.fullmatch(r'"[1-9]\d{0,18}"',x):x=int(x[1:-1])
    if type(x) is not int or x!=seen: raise Stale("Refresh the private resource and retry.")


def _receipt(scope,op,key,binding):
    org,actor,m,ep=scope
    key=uid(key)
    digest=privacy.blind(binding,privacy.context(org.pk,actor.pk,"",None,"request:"+op+":"+str(key)))
    old=Receipt.objects.filter(organization=org,actor=actor,operation=op,request_key=key).first()
    if old:
        if old.generation!=ep: raise NotFound()
        if not hmac.compare_digest(old.request_digest,digest): raise Conflict("Idempotency key already belongs to a different operation.")
    return old,{"organization":org,"actor":actor,"generation":ep,"operation":op,"request_key":key,"request_digest":digest}


def _text(value,n,*,multiline=False):
    if type(value) is not str or len(value)>n: raise ValidationError("Text is outside the permitted bounds.")
    value=unicodedata.normalize("NFC",value).strip()
    if not value or len(value)>n or any(unicodedata.category(c) in {"Cc","Cf","Cs"}
        and not (multiline and c in "\n\t") for c in value):
        raise ValidationError("Use bounded visible text.")
    return value


def _thread_dto(t):
    return {"id":str(t.pk),"version":t.version,"etag":f'"{t.version}"',"created_at":t.created_at,
            "expires_at":t.expires_at,"state":t.state,"title":privacy.unseal(t.title_box,_ctx(t,"title")),"turn_count":t.turn_count}


def current_matches(org,packet,stamps=None):
    if (packet.get("current_revision") not in (None,org.data_revision) or
        packet.get("acl_revision") not in (None,org.authorization_revision) or
        packet.get("org_updated_at") not in (None,org.updated_at.isoformat())): return False
    operational = packet.get("operational_source")
    if operational:
        from .evidence_banking import watermark
        kind, expected = operational
        if kind not in ("banking_status","rule_suggestion"):return False
        # This optional dictionary lives only for the current authenticated page,
        # never in process/shared cache; compute at most two operational stamps.
        if stamps is None:stamps={}
        if kind not in stamps:stamps[kind]=watermark(org,kind)
        if stamps[kind]!=expected:return False
    return True


def capabilities(*,user,org_id):
    from .intents import intent_catalog
    from apps.accounts.models import FinancialAccount
    org,actor,m,ep=auth(user,org_id)
    actual=mode()
    return {"enabled":actual!="disabled","mode":actual,"external_enabled":_external_configured(org.pk) if actual=="external" else False,
            "has_accounts":FinancialAccount.objects.filter(organization=org).exists(),"role":m.role,"limits":dict(LIMITS),"intents":intent_catalog() if actual!="disabled" else [],
            "policy_editable":False,"retention_hours":24}


def _external_configured(org_id):
    # Safe readiness only, not a credential probe or a network call. Dispatch
    # still requires credential validation, consent and a durable reservation.
    if not _external_at_org(org_id):return False
    from .provider import runtime_mode
    model=os.getenv("FINORA_ASSISTANT_OPENAI_MODEL","")
    capnames=("FINORA_ASSISTANT_GLOBAL_TOKEN_CAP","FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD",
              "FINORA_ASSISTANT_MAX_MICROUSD_PER_MILLION_TOKENS")
    return (runtime_mode()=="external" and bool(model) and model in
            {i.strip() for i in os.getenv("FINORA_ASSISTANT_OPENAI_MODEL_ALLOWLIST","").split(",")} and
            os.path.isfile(os.getenv("FINORA_ASSISTANT_OPENAI_KEY_FILE","")) and
            all(re.fullmatch(r"[1-9][0-9]{0,13}",os.getenv(n,"")) for n in capnames))


def _external_at_org(org_id):
    return mode()=="external" and os.getenv("FINORA_ASSISTANT_NETWORK_PERMITTED")=="1" and str(org_id) in {
        v.strip() for v in os.getenv("FINORA_ASSISTANT_SYNTHETIC_ORGS","").split(",")}


@transaction.atomic
def create_thread(*,user,org_id,title=None,idempotency_key):
    scope=auth(user,org_id,lock=True)
    guard_mode()
    title=_text("Private conversation" if title is None else title,80)
    receipt,kwargs=_receipt(scope,"create",idempotency_key,{"title":title})
    if receipt:return _thread_dto(_thread(scope,receipt.target)),True
    org,actor,m,ep=scope
    from apps.billing.quota import require_growth
    require_growth(org, "assistant.thread.create")
    # Bound idle dialog creation separately from the inference quota.
    today=timezone.now().astimezone(dtz.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    if (Thread.objects.filter(organization=org,actor=actor,generation=ep,state="active",expires_at__gt=timezone.now()).count()>=50 or
        Thread.objects.filter(actor=actor,created_at__gte=today).count()>=100 or
        Thread.objects.filter(organization=org,created_at__gte=today).count()>=500):
        raise Quota(detail="Private thread limit reached.")
    GrantEpoch.objects.get_or_create(membership=m)
    t=Thread(organization=org,actor=actor,membership=m,generation=ep,expires_at=timezone.now()+TTL)
    t.title_box=privacy.seal(title,_ctx(t,"title")); t.save(force_insert=True)
    Receipt.objects.create(target=t.pk,**kwargs);audit(org,actor,"thread_created",t.pk)
    return _thread_dto(t),False


def get_thread(*,user,org_id,thread_id):
    scope=auth(user,org_id);guard_mode()
    return _thread_dto(_thread(scope,thread_id))


def _read_still_authorized(scope):
    org,actor,m,ep=scope
    current=auth(actor,org.pk)
    if current[2].pk!=m.pk or current[3]!=ep:raise NotFound()
    guard_mode()
    return current


def _page(qs,scope_key,cursor,limit,fn,*,descending,revision):
    if type(limit) not in (int,str) or not re.fullmatch(r'[1-9]\d?',str(limit)) or int(limit)>50:raise ValidationError("Page size must be 1 to 50.")
    limit=int(limit)
    marks=qs.aggregate(n=Count("pk"),latest=Max("created_at"),versions=Sum("version"))
    total=marks["n"]
    rev=[*revision,total,marks["versions"],marks["latest"].isoformat() if marks["latest"] else None]
    if cursor:
        try:
            if not isinstance(cursor,str) or len(cursor)>2048: raise ValueError
            p=signing.loads(cursor,salt="finora.assistant.page.v1",max_age=3600)
            if p["scope"]!=scope_key:raise ValueError
            if p.get("revision")!=rev:raise Stale("The private list changed; restart from its first page.")
            compare="lt" if descending else "gt"
            from datetime import datetime
            ts=datetime.fromisoformat(p["time"])
            qs=qs.filter(Q(**{"created_at__"+compare:ts})|Q(created_at=ts,**{"pk__"+compare:uid(p["id"])}))
        except signing.SignatureExpired:raise Expired() from None
        except (ValueError,TypeError,KeyError,signing.BadSignature):raise ValidationError("Invalid private page cursor.") from None
    prefix="-" if descending else ""
    rows=list(qs.order_by(prefix+"created_at",prefix+"pk")[:limit+1])
    next_cursor=None
    if len(rows)>limit:
        last=rows[limit-1]
        next_cursor=signing.dumps({"scope":scope_key,"revision":rev,"time":last.created_at.isoformat(),"id":str(last.pk)},salt="finora.assistant.page.v1")
    return {"items":[fn(row) for row in rows[:limit]],"total":total,"next_cursor":next_cursor}


def list_threads(*,user,org_id,cursor=None,limit=25):
    org,actor,m,ep=auth(user,org_id); guard_mode()
    qs=Thread.objects.filter(organization=org,actor=actor,generation=ep,membership=m,state="active",expires_at__gt=timezone.now())
    page=_page(qs,["threads",str(org.pk),str(actor.pk),ep],cursor,limit,_thread_dto,descending=True,
        revision=[org.data_revision,org.authorization_revision,mode()])
    _read_still_authorized((org,actor,m,ep))
    return page


def _normalize(body):
    from .evidence import normalize_scope
    from .intents import parse_prompt
    fields(body,("question","scope","guided_intent","parent_id","provider_disclosure"),("question","scope"))
    question=_text(body["question"],2000,multiline=True)
    guided=body.get("guided_intent")
    if guided is not None and (type(guided) is not str or len(guided)>80):raise ValidationError("Invalid guided intent.")
    parsed=parse_prompt(question,guided_intent=guided)
    selected=normalize_scope(body["scope"],intent=parsed.intent)
    parent=str(uid(body["parent_id"])) if body.get("parent_id") is not None else None
    disclosed=body.get("provider_disclosure",False)
    if type(disclosed) is not bool: raise ValidationError("Disclosure must be a boolean.")
    return {"question":question,"scope":selected,"guided_intent":guided,"parent_id":parent,"provider_disclosure":disclosed}


def _selectors(org,approved):
    from apps.accounts.models import FinancialAccount
    from apps.finance.models import TransactionCategory
    from apps.integration.rule_models import ClassificationSuggestion
    from apps.ingestion.models import Transaction
    ids=approved.get("account_id")
    if ids and FinancialAccount.objects.filter(organization=org,id__in=ids).count()!=len(ids):raise NotFound()
    for key,model in (("transaction_id",Transaction),("category_id",TransactionCategory),("suggestion_id",ClassificationSuggestion)):
        if approved.get(key) and not model.objects.filter(organization=org,pk=approved[key]).exists():raise NotFound()


def _request_deadline(scope,body):
    snap_id=body["scope"].get("snapshot_id")
    if snap_id:
        return owned_snapshot(scope[1],scope[0].pk,uid(snap_id),payload=False).expires_at
    return timezone.now()+TTL


def _quota(scope,t,now):
    org,actor,_,_=scope
    midnight=now.astimezone(dtz.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    if t.turn_count>=20: raise Quota(detail="This thread has reached its turn limit.")
    if (Turn.objects.filter(actor=actor,state__in=ACTIVE).exists() or
        Turn.objects.filter(organization=org,state__in=ACTIVE).count()>=4):
        raise Quota(wait=5,detail="Another question is active. Retry after it finishes.")
    if (Turn.objects.filter(actor=actor,created_at__gte=midnight).count()>=20 or
        Turn.objects.filter(organization=org,created_at__gte=midnight).count()>=100):
        raise Quota(detail="Daily question limit reached.")


@transaction.atomic
def submit_turn(*,user,org_id,thread_id,body,idempotency_key,expected_version=None):
    from .tasks import dispatch
    scope=auth(user,org_id,lock=True);actual=guard_mode()
    org,actor,m,ep=scope; t=_thread(scope,thread_id)
    data=_normalize(body)
    receipt,kwargs=_receipt(scope,"submit",idempotency_key,{"thread":str(t.pk),"data":data})
    if receipt:
        v=_turn(scope,t,receipt.target)
        # No evidence scan inside the org lock. A replay returns the same operation
        # identity/state; the ordinary GET endpoint retrieves the authorized payload.
        return _turn_dto(scope,v,content=False),True
    _version(expected_version,t.version,optional=True)
    _selectors(org,data["scope"])
    parent=_turn(scope,t,data["parent_id"]) if data["parent_id"] else None
    expiry=min(t.expires_at,_request_deadline(scope,data));now=timezone.now()
    from apps.billing.quota import require_growth
    require_growth(org, "assistant.question.submit", now=now)
    _quota(scope,t,now)
    if actual=="external":
        # Trusted synthetic workspace + explicit local guided picker only. No original prompt
        # ever reaches a provider; B independently revalidates the actual template on dispatch.
        from .intents import intent_catalog
        guide={i["id"]:i["prompt"] for i in intent_catalog()}
        if not _external_at_org(org.pk) or not data["provider_disclosure"] or guide.get(data["guided_intent"])!=data["question"]:
            raise PermissionDenied("External mode is restricted to designated synthetic fixtures with disclosure.")
    v=Turn(organization=org,actor=actor,thread=t,parent=parent,mode=actual,expires_at=expiry)
    v.request_box=privacy.seal(data,_ctx(v,"request"));v.save(force_insert=True)
    j=Job.objects.create(organization=org,actor=actor,thread=t,turn=v,not_before=now)
    t.turn_count+=1;t.version+=1;t.save(update_fields=["turn_count","version"])
    Receipt.objects.create(target=v.pk,**kwargs);audit(org,actor,"turn_queued",v.pk)
    transaction.on_commit(lambda:dispatch(org.pk,j.pk))
    return _turn_dto(scope,v,content=False),False


def _turn_dto(scope,v,*,content,include_answer=True,stamps=None):
    req=privacy.unseal(v.request_box,_ctx(v,"request"))
    dto={"id":str(v.pk),"thread_id":str(v.thread_id),"parent_id":str(v.parent_id) if v.parent_id else None,
         "version":v.version,"etag":f'"{v.version}"',"state":v.state,"mode":v.mode,"created_at":v.created_at,
         "expires_at":v.expires_at,"finished_at":v.finished_at,"error_code":v.error_code or None,
         "question":req["question"],"scope":req["scope"],"answer":None}
    if content and v.state=="ready" and include_answer:
        packet=privacy.unseal(v.answer_box,_ctx(v,"answer"))
        if not hmac.compare_digest(privacy.blind(packet,_ctx(v,"answer_digest")),v.answer_digest): raise privacy.VaultError()
        if req["scope"].get("snapshot_id"):
            _request_deadline(scope,req)
        # All "current" facts are explicitly pinned to an observed revision. Once the
        # ledger changes do not redisplay old values as a fresh answer, or auto-refresh.
        if not current_matches(scope[0],packet,stamps):
            dto["error_code"]="REPORT_EVIDENCE_CHANGED"
        else:
            dto["answer"]=packet["public"]
    return dto


def get_turn(*,user,org_id,thread_id,turn_id):
    scope=auth(user,org_id);guard_mode()
    t=_thread(scope,thread_id);v=_turn(scope,t,turn_id)
    dto=_turn_dto(scope,v,content=True)
    latest=_read_still_authorized(scope);_turn(latest,_thread(latest,thread_id),turn_id)
    if dto["answer"] and (scope[0].data_revision,scope[0].authorization_revision)!=(latest[0].data_revision,latest[0].authorization_revision):
        raise Stale("The scope changed; read the turn again.")
    return dto


def list_turns(*,user,org_id,thread_id,cursor=None,limit=25):
    scope=auth(user,org_id);guard_mode()
    t=_thread(scope,thread_id)
    qs=Turn.objects.filter(thread=t,organization=scope[0],actor=scope[1],expires_at__gt=timezone.now(),purged_at__isnull=True)
    stamps={}
    page=_page(qs,["turns",str(scope[0].pk),str(scope[1].pk),scope[3],str(t.pk)],cursor,limit,lambda v:_turn_dto(scope,v,content=True,stamps=stamps),descending=False,
        revision=[scope[0].data_revision,scope[0].authorization_revision,mode(),t.version])
    current=_read_still_authorized(scope);_thread(current,thread_id)
    if (scope[0].data_revision,scope[0].authorization_revision)!=(current[0].data_revision,current[0].authorization_revision):
        raise Stale("The scope changed; read the private list again.")
    return page


def get_turn_evidence(*,user,org_id,thread_id,turn_id,handle=None):
    from .evidence import validate_sources
    scope=auth(user,org_id);guard_mode()
    t=_thread(scope,thread_id); v=_turn(scope,t,turn_id)
    if v.state!="ready":raise Conflict("Evidence is available only for a completed answer.")
    packet=privacy.unseal(v.answer_box,_ctx(v,"answer"))
    refs=packet["references"]
    if handle is not None:
        if type(handle) is not str or len(handle)>64 or handle not in refs:raise NotFound()
        refs={handle:refs[handle]}
    if not current_matches(scope[0],packet):raise Stale("The source changed; review it again.")
    # Validate all private group selectors, not client URLs/IDs, against current access.
    sources=validate_sources(scope[1],scope[0].pk,list(refs.values())) if refs else []
    items=[{"handle":key,**src} for key,src in zip(refs,sources,strict=True)]
    # A source scan is outside the org lock. Final check fences deletion during the scan.
    scope=auth(user,org_id);guard_mode();_turn(scope,_thread(scope,thread_id),turn_id)
    return {"items":items,"total":len(items)}


def _end(v,j,state,code,now):
    v.state=state;v.error_code=code;v.finished_at=now;v.version+=1
    v.save(update_fields=["state","error_code","finished_at","version"])
    j.state=state;j.lease=None;j.lease_until=None;j.save(update_fields=["state","lease","lease_until"])


@transaction.atomic
def cancel_turn(*,user,org_id,thread_id,turn_id,idempotency_key,expected_version):
    scope=auth(user,org_id,lock=True)
    t=_thread(scope,thread_id);v=_turn(scope,t,turn_id)
    receipt,kwargs=_receipt(scope,"cancel",idempotency_key,{"thread":str(t.pk),"turn":str(v.pk),"version":str(expected_version)})
    if not receipt:
        _version(expected_version,v.version)
        if v.state not in ACTIVE:raise Conflict("This turn is no longer cancelable.")
        j=Job.objects.get(organization=scope[0],turn=v)
        _end(v,j,"canceled","CANCELED",timezone.now());Receipt.objects.create(target=v.pk,**kwargs);audit(scope[0],scope[1],"turn_canceled",v.pk)
    return _turn_dto(scope,v,content=False)


@transaction.atomic
def delete_thread(*,user,org_id,thread_id,idempotency_key,expected_version):
    scope=auth(user,org_id,lock=True);t=_thread(scope,thread_id,hidden=True)
    receipt,kwargs=_receipt(scope,"delete",idempotency_key,{"thread":str(t.pk),"version":str(expected_version)})
    if receipt:return
    if t.state!="active":raise NotFound()
    _version(expected_version,t.version)
    t.state="deleted";t.title_box=None;t.hidden_at=timezone.now();t.version+=1
    t.save(update_fields=["state","title_box","hidden_at","version"])
    for v in Turn.objects.filter(thread=t,state__in=ACTIVE):
        _end(v,Job.objects.get(turn=v),"canceled","THREAD_DELETED",t.hidden_at)
    Receipt.objects.create(target=t.pk,**kwargs);audit(scope[0],scope[1],"thread_deleted",t.pk)
    # Reads are already blocked, including stale results. Beat drains physical bytes
    # in bounded batches even if Redis is unavailable at deletion time.
