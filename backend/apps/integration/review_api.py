"""Authenticated banking review, scheduling and deterministic rules endpoints."""

from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.accounts.views import PrivateView
from apps.identity.services import throttle

from . import review, rules, scheduling
from .reauth import require_recent_owner


def keyed(request):
    key = request.headers.get("Idempotency-Key")
    if not isinstance(key, str) or not 16 <= len(key) <= 128 or not key.isascii() or not key.isprintable():
        raise ValidationError({"Idempotency-Key": "Provide a 16–128 character ASCII key."})
    return key, request.request_id


def condition(request):
    value = request.headers.get("If-Match")
    if not isinstance(value, str) or not 3 <= len(value) <= 130 or not value.startswith('"') or not value.endswith('"'):
        raise ValidationError({"If-Match": "Provide the exact resource ETag."})
    return value


def versioned(data, status=200):
    response = Response(data, status=status)
    etag = data.get("etag", data.get("revision"))
    if etag is not None:
        token = str(etag)
        response["ETag"] = token if token.startswith('"') and token.endswith('"') else f'"{token}"'
    return response


class BankingView(PrivateView):
    parser_classes = (JSONParser,)
    paged = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not request.user.verified_at or not request.user.is_active:
            raise PermissionDenied("Verified active account required.")
        if request.query_params and (not self.paged or request.method not in {"GET", "HEAD"}):
            raise ValidationError("Unexpected query parameters.")
        if request.method in {"POST", "PATCH"}:
            throttle(request, "banking-review-write", limit=60, window=60, identity=str(request.user.pk))
            if not isinstance(request.data, dict):
                raise ValidationError("Expected a JSON object.")


class Inbox(BankingView):
    paged = True

    def get(self, request, org_id, connection_id):
        return Response(review.inbox(request.user, org_id, connection_id, request.query_params))


class SourceDetail(BankingView):
    def get(self, request, org_id, connection_id, event_id):
        return versioned(review.detail(request.user, org_id, connection_id, event_id))


class SourceHistory(BankingView):
    paged = True

    def get(self, request, org_id, connection_id, event_id):
        return Response(review.history(request.user, org_id, connection_id, event_id, request.query_params))


class SourceDecision(BankingView):
    def post(self, request, org_id, connection_id, event_id):
        return versioned(review.decide(
            request.user, org_id, connection_id, event_id, request.data,
            condition(request), *keyed(request),
        ), status=201)


class Schedule(BankingView):
    def get(self, request, org_id, connection_id):
        return versioned(scheduling.read(request.user, org_id, connection_id))

    def patch(self, request, org_id, connection_id):
        auth_revision = require_recent_owner(request, org_id)
        return versioned(scheduling.configure(
            request.user, org_id, connection_id, request.data, condition(request), *keyed(request),
            expected_authorization_revision=auth_revision,
        ))


class RuleCollection(BankingView):
    paged = True

    def get(self, request, org_id):
        return Response(rules.list_rules(request.user, org_id, request.query_params))

    def post(self, request, org_id):
        return versioned(rules.create_rule(request.user, org_id, request.data, *keyed(request)), status=201)


class Rule(BankingView):
    def get(self, request, org_id, pk):
        return versioned(rules.get_rule(request.user, org_id, pk))

    def patch(self, request, org_id, pk):
        return versioned(rules.update_rule(
            request.user, org_id, pk, request.data, condition(request), *keyed(request),
        ))


class RuleVersions(BankingView):
    paged = True

    def get(self, request, org_id, pk):
        return Response(rules.list_versions(request.user, org_id, pk, request.query_params))


class Suggestions(BankingView):
    paged = True

    def get(self, request, org_id):
        return Response(rules.list_suggestions(request.user, org_id, request.query_params))


class SuggestionPreview(BankingView):
    def post(self, request, org_id):
        return versioned(rules.preview(
            request.user, org_id, request.data, condition(request), *keyed(request),
        ))


class Suggestion(BankingView):
    def get(self, request, org_id, pk):
        return versioned(rules.get_suggestion(request.user, org_id, pk))


class SuggestionDecision(BankingView):
    def post(self, request, org_id, pk):
        return versioned(rules.decide(
            request.user, org_id, pk, request.data, condition(request), *keyed(request),
        ))
