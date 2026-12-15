from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied, ValidationError
from .checkout import _ConfirmationThrottle
from apps.organizations.services import membership
from .models import Plan


class PlanCatalog(APIView):
    def get(self, request):
        return Response({"items": [
            {"code": p.code, "version": p.version, "monthly_price_cents": p.monthly_price_cents,
             "currency": p.currency, "limits": p.limits}
            for p in Plan.objects.filter(active=True, catalog_digest__gt='').order_by("monthly_price_cents", "version", "code")
        ], "notice": "Illustrative test prices; no live offer or charge."})


class BillingDashboard(APIView):
    def get(self, request, org_id):
        member = membership(request.user, org_id)
        from .service import snapshot
        data = snapshot(member.organization, request.user)
        if member.role != "owner":
            data.pop("invoices", None)
        return Response(data)


class BillingChanges(APIView):
    throttle_classes = [_ConfirmationThrottle]

    def post(self, request, org_id):
        member = membership(request.user, org_id, owner=True)
        from .service import request_change
        allowed = {"plan_code", "cancel", "resume", "expected_revision", "password"}
        if not isinstance(request.data, dict) or set(request.data) - allowed:
            raise ValidationError("Unexpected billing fields.")
        for flag in ("cancel", "resume"):
            if type(request.data.get(flag, False)) is not bool:
                raise ValidationError({flag: "Expected a boolean."})
        if not request.user.verified_at:
            raise PermissionDenied("Email verification required.")
        password = request.data.get("password")
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            raise ValidationError({"password": "Expected your account password."})
        if not request.user.check_password(password):
            raise PermissionDenied("Password verification failed.")
        try:
            result = request_change(member.organization, request.user,
                plan_code=request.data.get("plan_code"), cancel=request.data.get("cancel", False),
                resume=request.data.get("resume", False),
                expected_revision=request.data.get("expected_revision"))
        except (ValueError, Plan.DoesNotExist) as exc:
            raise ValidationError({"billing": str(exc)}) from exc
        return Response(result)
