"""Private session/CSRF adapters. Financial validation, locks and receipts live in obligations."""

from django.db import transaction
from rest_framework.response import Response

from apps.accounts.views import PrivateView, with_revision
from . import obligation_reads as reads
from . import obligations as writes


@transaction.atomic
def mutation(request, org_id, operation, status, *ids):
    # Return a newly authorized CURRENT projection on short and durable replay, not
    # a formerly authorized cached balance. Never lose the original settlement id.
    args = [request.user, org_id, *ids, request.data]
    if ids:
        args.append(request.headers.get("If-Match"))
    args.extend([request.headers.get("Idempotency-Key"), request.request_id])
    outcome = operation(*args)
    if outcome.get("settlement_id"):
        item, entry = reads.detail(
            request.user,
            org_id,
            outcome["id"],
            pin_settlement_id=outcome["settlement_id"],
        )
        return Response(
            {"obligation": item, "settlement": entry},
            status=status,
            headers={"ETag": f'"{item["revision"]}"'},
        )
    return with_revision(reads.detail(request.user, org_id, outcome["id"]), status)


class Obligations(PrivateView):
    def get(self, request, org_id):
        return Response(reads.listing(request.user, org_id, request.query_params))

    def post(self, request, org_id):
        return mutation(request, org_id, writes.create, 201)


class Obligation(PrivateView):
    def get(self, request, org_id, pk):
        item = reads.detail(request.user, org_id, pk, request.query_params)
        # A historical response is not a write precondition, even when revision matches today.
        if request.query_params:
            return Response(
                item, headers={"ETag": f'W/"historical:{item["revision"]}"'}
            )
        return with_revision(item)

    def patch(self, request, org_id, pk):
        return mutation(request, org_id, writes.change, 200, pk)


class Settlements(PrivateView):
    def post(self, request, org_id, pk):
        return mutation(request, org_id, writes.attach, 201, pk)


class Release(PrivateView):
    def post(self, request, org_id, pk, sid):
        return mutation(request, org_id, writes.release, 200, pk, sid)
