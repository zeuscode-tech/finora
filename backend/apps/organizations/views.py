from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound
from apps.audit.models import AuditLog
from .models import Organization, OrganizationMembership, Invitation
from .services import membership, org_data, member_data, create_org, update_org, invite, accept_invite, mutate_member, revoke_invite, transfer_ownership

class Organizations(APIView):
    def get(self, request):
        return Response([org_data(o) for o in Organization.objects.filter(memberships__user=request.user, memberships__state="active", status="active").select_related("base_currency")])
    def post(self, request):
        obj=create_org(request.user, request.data, request.request_id)
        return Response(org_data(obj), status=201)

class OrganizationDetail(APIView):
    def get(self, request, org_id): return Response(org_data(membership(request.user,org_id).organization))
    def patch(self, request, org_id): return Response(org_data(update_org(request.user,org_id,request.data,request.request_id)))

class Members(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        return Response([member_data(m) for m in OrganizationMembership.objects.filter(organization_id=org_id).select_related("user")])

class MemberDetail(APIView):
    def patch(self, request, org_id, member_id):
        m=mutate_member(request.user,org_id,member_id,role=request.data.get("role"),revoke=bool(request.data.get("revoke")),request_id=request.request_id)
        return Response(member_data(m))

class Invitations(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        return Response([{"id":str(i.id),"email":i.email,"role":i.role,"expires_at":i.expires_at,"accepted":bool(i.accepted_at),"revoked":bool(i.revoked_at)} for i in Invitation.objects.filter(organization_id=org_id)])
    def post(self, request, org_id):
        obj=invite(request.user,org_id,str(request.data.get("email","")),request.data.get("role"),request.request_id)
        return Response({"id":str(obj.id),"expires_at":obj.expires_at},status=201)

class InvitationDetail(APIView):
    def delete(self, request, org_id, invitation_id):
        revoke_invite(request.user,org_id,invitation_id,request.request_id)
        return Response(status=204)

class InvitationAccept(APIView):
    def post(self, request):
        obj=accept_invite(request.user,str(request.data.get("token","")),request.request_id)
        return Response(member_data(obj))

class OwnershipTransfer(APIView):
    def post(self, request, org_id):
        obj=transfer_ownership(request.user,org_id,request.data.get("member_id"),request.data.get("password"),request.request_id)
        return Response(member_data(obj))

class AuditEvents(APIView):
    def get(self, request, org_id):
        membership(request.user,org_id,owner=True)
        q=AuditLog.objects.filter(organization_id=org_id).order_by("-occurred_at")[:100]
        return Response([{"id":str(x.id),"action":x.action,"subject_type":x.subject_type,"subject_id":str(x.subject_id),"occurred_at":x.occurred_at,"request_id":str(x.request_id),"event_hash":x.event_hash} for x in q])

class MyMembership(APIView):
    def get(self, request, org_id):
        return Response(member_data(membership(request.user, org_id)))

class Settings(APIView):
    def get(self, request, org_id):
        return Response(org_data(membership(request.user, org_id).organization))
    def patch(self, request, org_id):
        return Response(org_data(update_org(request.user,org_id,request.data,request.request_id)))
