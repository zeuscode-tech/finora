from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError
import uuid
from apps.audit.models import AuditLog
from .models import Organization, OrganizationMembership, Invitation
from .services import membership, org_data, member_data, create_org, update_org, invite, accept_invite, mutate_member, revoke_invite, transfer_ownership

def page(request, queryset, serialize):
    try:
        limit = int(request.query_params.get("limit", 50))
        if not 1 <= limit <= 100: raise ValueError
        cursor = request.query_params.get("cursor")
        if cursor: queryset = queryset.filter(pk__gt=uuid.UUID(cursor))
    except (ValueError, TypeError):
        raise ValidationError({"cursor": "Invalid cursor or limit."})
    rows = list(queryset.order_by("pk")[:limit + 1])
    meta = {"next_cursor": str(rows[limit - 1].pk)} if len(rows) > limit else {}
    return {"items": [serialize(x) for x in rows[:limit]], "meta": meta}

def invitation_data(i):
    state = "accepted" if i.accepted_at else "revoked" if i.revoked_at else "expired" if i.expires_at <= timezone.now() else "pending"
    return {"id": str(i.id), "email": i.email, "role": i.role, "expires_at": i.expires_at, "state": state}

class Organizations(APIView):
    def get(self, request):
        return Response(page(request, Organization.objects.filter(memberships__user=request.user, memberships__state="active", status="active").select_related("base_currency"), org_data))
    def post(self, request):
        obj=create_org(request.user, request.data, request.request_id)
        return Response(org_data(obj), status=201)

class OrganizationDetail(APIView):
    def get(self, request, org_id): return Response(org_data(membership(request.user,org_id).organization))
    def patch(self, request, org_id): return Response(org_data(update_org(request.user,org_id,request.data,request.request_id)))

class Members(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        return Response(page(request, OrganizationMembership.objects.filter(organization_id=org_id).select_related("user"), member_data))

class MemberDetail(APIView):
    def patch(self, request, org_id, member_id):
        m=mutate_member(request.user,org_id,member_id,role=request.data.get("role"),revoke=bool(request.data.get("revoke")),request_id=request.request_id)
        return Response(member_data(m))

class Invitations(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        return Response(page(request, Invitation.objects.filter(organization_id=org_id), invitation_data))
    def post(self, request, org_id):
        obj=invite(request.user,org_id,str(request.data.get("email","")),request.data.get("role"),request.request_id)
        return Response(invitation_data(obj),status=201)

class InvitationDetail(APIView):
    def delete(self, request, org_id, invitation_id):
        revoke_invite(request.user,org_id,invitation_id,request.request_id)
        return Response(status=204)

class InvitationAccept(APIView):
    def post(self, request):
        obj=accept_invite(request.user,str(request.data.get("token","")),request.request_id)
        return Response(member_data(obj),status=201)

class OwnershipTransfer(APIView):
    def post(self, request, org_id):
        if request.data.get("confirmation") != "TRANSFER": raise ValidationError({"confirmation": "Enter TRANSFER to confirm."})
        obj=transfer_ownership(request.user,org_id,request.data.get("target_membership_id"),request.data.get("password"),request.request_id)
        return Response(member_data(obj))

class AuditEvents(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        q=AuditLog.objects.filter(organization_id=org_id)
        return Response(page(request,q,lambda x: {"id":str(x.id),"action":x.action,"subject_type":x.subject_type,"subject_id":str(x.subject_id),"occurred_at":x.occurred_at,"request_id":str(x.request_id),"event_hash":x.event_hash}))

class MyMembership(APIView):
    def get(self, request, org_id):
        return Response(member_data(membership(request.user, org_id)))

class Settings(APIView):
    def get(self, request, org_id):
        return Response(org_data(membership(request.user, org_id).organization))
    def patch(self, request, org_id):
        return Response(org_data(update_org(request.user,org_id,request.data,request.request_id)))
