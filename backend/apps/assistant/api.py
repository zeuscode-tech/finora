"""Session-authenticated HTTP adapter for the private read-only assistant."""

import re
from uuid import UUID

from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.accounts.views import PrivateView
from apps.identity.services import throttle

from . import evidence, lifecycle


def match(request, *, required=True):
    raw = request.headers.get("If-Match")
    if raw is None and not required:
        return None
    if not isinstance(raw, str) or not re.fullmatch(r'"[1-9][0-9]{0,17}"', raw):
        raise ValidationError({"If-Match": "Provide the current quoted revision."})
    return int(raw[1:-1])


def command_key(request):
    key = request.headers.get("Idempotency-Key")
    try:
        if not isinstance(key, str) or str(UUID(key)) != key:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ValidationError({"Idempotency-Key": "Provide a canonical UUID."}) from None
    return key


def payload(request, allowed=None):
    data = request.data
    if not isinstance(data, dict) or (allowed is not None and set(data) - set(allowed)):
        raise ValidationError("Expected a JSON object with supported fields.")
    return data


def versioned(data, status=200):
    value = data.get("version")
    result = Response(data, status=status)
    if type(value) is int and value > 0:
        result["ETag"] = f'"{value}"'
    return result


class AssistantView(PrivateView):
    parser_classes = (JSONParser,)
    query_keys = frozenset()
    repeatable_query = frozenset()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not request.user.is_active or not request.user.verified_at:
            raise PermissionDenied("Verified account required.")
        query = request.query_params
        if request.method not in {"GET", "HEAD"} and query:
            raise ValidationError("Unexpected query parameters.")
        if set(query) - self.query_keys or any(len(values) != 1 for k, values in query.lists() if k not in self.repeatable_query):
            raise ValidationError("Unexpected or repeated assistant query parameters.")


class PagedView(AssistantView):
    query_keys = frozenset({"cursor", "limit"})

    def limits(self, request):
        cursor = request.query_params.get("cursor")
        raw = request.query_params.get("limit", "25")
        if not re.fullmatch(r"[1-9][0-9]?", raw) or int(raw) > 50:
            raise ValidationError({"limit": "Choose a page size from 1 to 50."})
        if cursor is not None and not 1 <= len(cursor) <= 4096:
            raise ValidationError({"cursor": "Invalid assistant continuation."})
        return {"cursor": cursor, "limit": int(raw)}


class Capabilities(AssistantView):
    def get(self, request, org_id):
        return Response(lifecycle.capabilities(user=request.user, org_id=org_id))


class Threads(PagedView):
    def get(self, request, org_id):
        return Response(lifecycle.list_threads(user=request.user, org_id=org_id, **self.limits(request)))

    def post(self, request, org_id):
        data = payload(request, {"title"})
        dto, replay = lifecycle.create_thread(
            user=request.user, org_id=org_id, title=data.get("title"), idempotency_key=command_key(request),
        )
        return versioned(dto, 200 if replay else 201)


class Thread(AssistantView):
    def get(self, request, org_id, thread_id):
        return versioned(lifecycle.get_thread(user=request.user, org_id=org_id, thread_id=thread_id))

    def delete(self, request, org_id, thread_id):
        payload(request, set())
        lifecycle.delete_thread(
            user=request.user, org_id=org_id, thread_id=thread_id,
            expected_version=match(request), idempotency_key=command_key(request),
        )
        return Response(status=204)


class Turns(PagedView):
    def get(self, request, org_id, thread_id):
        return Response(lifecycle.list_turns(user=request.user, org_id=org_id, thread_id=thread_id, **self.limits(request)))

    def post(self, request, org_id, thread_id):
        dto, replay = lifecycle.submit_turn(
            user=request.user, org_id=org_id, thread_id=thread_id, body=payload(request),
            idempotency_key=command_key(request), expected_version=match(request, required=False),
        )
        return versioned(dto, 200 if replay else 202)


class Turn(AssistantView):
    def get(self, request, org_id, thread_id, turn_id):
        return versioned(lifecycle.get_turn(user=request.user, org_id=org_id, thread_id=thread_id, turn_id=turn_id))


class Cancel(AssistantView):
    def post(self, request, org_id, thread_id, turn_id):
        payload(request, set())
        return versioned(lifecycle.cancel_turn(
            user=request.user, org_id=org_id, thread_id=thread_id, turn_id=turn_id,
            expected_version=match(request), idempotency_key=command_key(request),
        ))


class Evidence(AssistantView):
    query_keys = frozenset({"handle"})

    def get(self, request, org_id, thread_id, turn_id):
        handle = request.query_params.get("handle")
        if handle is not None and not 1 <= len(handle) <= 64:
            raise ValidationError({"handle": "Invalid assistant reference."})
        return Response(lifecycle.get_turn_evidence(
            user=request.user, org_id=org_id, thread_id=thread_id, turn_id=turn_id, handle=handle,
        ))


class Attention(AssistantView):
    query_keys = frozenset({"from", "to_exclusive", "account_id", "display", "as_of", "snapshot_id"})
    repeatable_query = frozenset({"account_id"})

    def get(self, request, org_id):
        lifecycle.auth(request.user, org_id)
        lifecycle.guard_mode()
        values = request.query_params
        scope = {k: values[k] for k in values if k != "account_id"}
        if "account_id" in values:
            scope["account_id"] = values.getlist("account_id")
        throttle(request, "assistant-attention", limit=15, window=60, identity=f"{org_id}:{request.user.pk}")
        return Response(evidence.attention(request.user, org_id, scope))
