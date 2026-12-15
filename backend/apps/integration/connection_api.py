"""Session + CSRF protected banking control plane. Only the verified webhook ingress is sessionless."""
from datetime import timedelta

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, ValidationError, Throttled
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.views import PrivateView
from apps.identity.services import throttle
from apps.organizations.services import locked_org, membership
from . import lifecycle, sync
from .common import adapter, account_dto, connection_dto, job_dto, page, find_connection, mode, uid, fields, check_etag, current_role, digest, Unavailable, Conflict
from .models import ExternalAccount, IntegrationConnection, MODES, SyncJob, WebhookReceipt
from .providers import ProviderError
from .reauth import require_recent_owner


class CoreView(PrivateView):
    parser_classes=(JSONParser,)
    allow_cursor=False
    def handle_exception(self, exc):
        if isinstance(exc, ProviderError):exc=Unavailable()
        return super().handle_exception(exc)

    def initial(self,request,*args,**kwargs):
        super().initial(request,*args,**kwargs)
        if "org_id" in kwargs:
            org=membership(request.user,kwargs["org_id"]).organization
            current_role(request.user,org)
        if request.query_params and not (self.allow_cursor and request.method in ("GET","HEAD")):
            raise ValidationError("Unexpected banking query parameters.")


class Capabilities(CoreView):
    def get(self,request,org_id):
        membership(request.user,org_id)
        name=mode();available=False
        reason="BANKING_DISABLED"
        if name in MODES:
            try:
                adapter(name).capabilities();available=True;reason=None
            except Unavailable:reason="PROVIDER_NOT_CONFIGURED"
        return Response({"mode":name if name in MODES else "disabled","available":available,"synthetic":name=="synthetic_test","reason":reason,
                         "scopes":["transactions:read"],"live_banking":False,"payments":False,"coverage":"unverified"})


class Connections(CoreView):
    allow_cursor=True
    def get(self,request,org_id):
        member=membership(request.user,org_id)
        return Response(page(request,IntegrationConnection.objects.filter(organization_id=org_id),connection_dto,
                             [org_id,"connections",member.organization.authorization_revision]))


class Connection(CoreView):
    def get(self,request,org_id,pk):
        org=membership(request.user,org_id).organization
        dto=connection_dto(find_connection(org,pk))
        return Response(dto,headers={"ETag":dto["etag"]})


class Start(CoreView):
    def post(self,request,org_id):
        auth_revision=require_recent_owner(request,org_id)
        return Response(lifecycle.start(request.user,org_id,request.data,request.headers.get("Idempotency-Key"),
                                       request.session.session_key,request.headers.get("If-Match"),expected_auth_revision=auth_revision),status=201)


class Complete(CoreView):
    def post(self,request,org_id):
        auth_revision=require_recent_owner(request,org_id)
        dto=lifecycle.complete(request.user,org_id,request.data,request.headers.get("Idempotency-Key"),request.session.session_key,expected_auth_revision=auth_revision)
        return Response(dto,status=201,headers={"ETag":dto["etag"]})


class Cancel(CoreView):
    def post(self,request,org_id,pk):
        auth_revision=require_recent_owner(request,org_id);fields(request.data,())
        return Response(lifecycle.cancel(request.user,org_id,pk,request.headers.get("Idempotency-Key"),request.session.session_key,expected_auth_revision=auth_revision))


class Accounts(CoreView):
    allow_cursor=True
    def get(self,request,org_id,pk):
        org=membership(request.user,org_id).organization;c=find_connection(org,pk)
        return Response(page(request,ExternalAccount.objects.filter(organization=org,connection=c),account_dto,[org_id,pk,"accounts",org.authorization_revision,c.scope_revision]))


class Mapping(CoreView):
    def post(self,request,org_id,pk):
        auth_revision=require_recent_owner(request,org_id)
        return Response(lifecycle.map_account(request.user,org_id,pk,request.data,request.headers.get("Idempotency-Key"),request.headers.get("If-Match"),expected_auth_revision=auth_revision))


class Disconnect(CoreView):
    def post(self,request,org_id,pk):
        auth_revision=require_recent_owner(request,org_id)
        dto=lifecycle.disconnect(request.user,org_id,pk,request.data,request.headers.get("Idempotency-Key"),request.headers.get("If-Match"),expected_auth_revision=auth_revision)
        return Response(dto,headers={"ETag":dto["etag"]})


class Sync(CoreView):
    @transaction.atomic
    def post(self,request,org_id,pk):
        fields(request.data,())
        org=locked_org(org_id);current_role(request.user,org);c=find_connection(org,pk)
        k=uid(request.headers.get("Idempotency-Key"));etag=request.headers.get("If-Match")
        # Replay must reauthorize before returning; ignore stale ETag only on the exact original intent.
        prior=SyncJob.objects.filter(organization=org,actor=request.user,request_key=k).exists()
        if not prior:check_etag(c,etag)
        obj=sync.enqueue(org,c,request.user,request_key=k,intent={"etag":etag})
        return Response(job_dto(obj),status=202)


class Jobs(CoreView):
    allow_cursor=True
    def get(self,request,org_id,pk):
        org=membership(request.user,org_id).organization;c=find_connection(org,pk)
        return Response(page(request,SyncJob.objects.filter(organization=org,connection=c),job_dto,[org_id,pk,"jobs",org.authorization_revision]))


class Job(CoreView):
    def get(self,request,org_id,pk,job_id):
        org=membership(request.user,org_id).organization;c=find_connection(org,pk)
        j=SyncJob.objects.filter(organization=org,connection=c,pk=job_id).first()
        if not j:raise NotFound("Sync not found.")
        return Response(job_dto(j))


class Webhook(CoreView):
    authentication_classes=()
    permission_classes=(AllowAny,)
    def post(self,request,mode):
        if mode not in MODES or mode!=lifecycle.mode(): raise NotFound()
        throttle(request,"bank-webhook",limit=60,window=60)
        try:
            length=int(request.META.get("CONTENT_LENGTH","0") or 0)
        except (ValueError,TypeError):raise ValidationError("Invalid webhook.")
        if length>64*1024:raise ValidationError("Webhook too large.")
        # Read at most limit+1 bytes even if Content-Length is absent/untrusted.
        body=request.stream.read(65537) if request.stream else b""
        if len(body)>65536 or not body: raise ValidationError("Invalid webhook size.")
        sig=request.headers.get("Plaid-Verification" if mode=="plaid_sandbox" else "X-Finora-Synthetic-Signature","")
        try:hint=adapter(mode).verify_webhook(body,sig)
        except ProviderError:raise ValidationError("Webhook authenticity or format not verified.") from None
        if not hint.item_id:return Response(status=202)
        h=lifecycle.item_digest(mode,hint.item_id)
        matches=list(IntegrationConnection.objects.filter(provider_mode=mode,routing_digest=h).values("pk","organization_id")[:2])
        # Same ID in multiple tenants is ambiguous; never infer the tenant from submitted JSON.
        if len(matches)!=1:return Response(status=202)
        with transaction.atomic():
            org=locked_org(matches[0]["organization_id"])
            c=find_connection(org,matches[0]["pk"])
            if c.state not in ("active","degraded"):return Response(status=202)
            if WebhookReceipt.objects.filter(connection=c,created_at__gte=timezone.now()-timedelta(minutes=1)).count()>=60:
                raise Throttled(60)
            row,new=WebhookReceipt.objects.get_or_create(connection=c,generation=c.generation,digest=hint.digest,defaults={"organization":org})
            if new:
                from .tasks import process_hint
                transaction.on_commit(lambda:process_hint(row.pk))
        return Response(status=202)
