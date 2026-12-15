"""Short-lived authorization for sensitive owner actions in the current session."""

from datetime import timedelta

from django.contrib.auth import authenticate
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.utils.decorators import method_decorator
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.accounts.services import fields
from apps.accounts.views import PrivateView
from apps.identity.services import throttle
from apps.organizations.services import membership

WINDOW = timedelta(minutes=10)
SESSION_KEY = "bank_owner_reauthentication"


class RecentOwnerRequired(PermissionDenied):
    default_detail = "Reauthenticate to change your bank integration."
    default_code = "bank_reauthentication_required"


def owner_context(request, org_id):
    member = membership(request.user, org_id, owner=True)
    if not request.session.session_key or not request.user.is_active or not request.user.verified_at:
        raise RecentOwnerRequired()
    return {
        "actor_id": str(request.user.pk),
        "organization_id": str(org_id),
        "authorization_revision": member.organization.authorization_revision,
    }


def require_recent_owner(request, org_id):
    context = owner_context(request, org_id)
    grant = request.session.get(SESSION_KEY)
    if not isinstance(grant, dict):
        raise RecentOwnerRequired()
    try:
        valid = all(grant.get(k) == v for k, v in context.items())
        now = int(timezone.now().timestamp())
        expires = grant["expires_at"]
        valid = valid and type(expires) is int and now < expires <= now + int(WINDOW.total_seconds())
    except (KeyError, TypeError):
        valid = False
    if not valid:
        raise RecentOwnerRequired()
    return context["authorization_revision"]


@method_decorator(sensitive_post_parameters(), name="dispatch")
class BankReauthenticate(PrivateView):
    parser_classes = (JSONParser,)

    def post(self, request, org_id):
        context = owner_context(request, org_id)
        throttle(request, "bank-reauthenticate", limit=8, identity=str(request.user.pk))
        fields(request.data, {"password"}, {"password"})
        password = request.data["password"]
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            raise ValidationError({"password": "Enter your current Finora password."})
        result = authenticate(request=request._request, username=request.user.email, password=password)
        if result is None or result.pk != request.user.pk:
            request.session.pop(SESSION_KEY, None)
            raise RecentOwnerRequired("Reauthentication failed.")
        # Role changes while Argon2 is running never create a valid stale grant.
        if context != owner_context(request, org_id):
            raise RecentOwnerRequired()
        expires_at = timezone.now() + WINDOW
        request.session[SESSION_KEY] = {**context, "expires_at": int(expires_at.timestamp())}
        return Response({"expires_at": expires_at.isoformat()})
