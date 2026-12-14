"""Session and CSRF boundary for native period checks, not a balance adjustment."""

from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.accounts.views import PrivateView
from . import rec_coverage, rec_reads, reconciliation


def tagged(data, status=200):
    return Response(data, status=status, headers={"ETag": f'"{data["fingerprint"]}"'})


class ReconciliationView(PrivateView):
    parser_classes = (JSONParser,)
    query_fields = frozenset()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        # Authenticate first. Reject extras instead of ignoring e.g. a second account.
        params = request.query_params
        if params and (
            request.method not in {"GET", "HEAD"}
            or set(params) - self.query_fields
            or any(len(params.getlist(k)) != 1 for k in params)
        ):
            raise ValidationError("Unknown or repeated reconciliation parameter.")


SCOPE = {"account_id", "period_start", "period_end"}
PAGING = {"limit", "cursor"}


def save(request, org_id, operation, *target):
    return operation(
        request.user,
        org_id,
        *target,
        request.data,
        request.headers.get("Idempotency-Key"),
        request.request_id,
        request.headers.get("If-Match"),
    )


class Register(ReconciliationView):
    query_fields = PAGING | {"account_id", "from", "to_exclusive"}

    def get(self, request, org_id):
        return Response(rec_reads.listing(request.user, org_id, request.query_params))

    def post(self, request, org_id):
        return tagged(save(request, org_id, reconciliation.create), 201)


class Preview(ReconciliationView):
    query_fields = SCOPE

    def get(self, request, org_id):
        return tagged(
            reconciliation.preview(request.user, org_id, request.query_params)
        )


class Coverage(ReconciliationView):
    query_fields = SCOPE | PAGING

    def get(self, request, org_id):
        return tagged(rec_coverage.coverage(request.user, org_id, request.query_params))

    def post(self, request, org_id):
        return Response(save(request, org_id, rec_coverage.declare), status=201)


class Detail(ReconciliationView):
    def get(self, request, org_id, pk):
        return tagged(reconciliation.detail(request.user, org_id, pk))


class Evidence(ReconciliationView):
    query_fields = PAGING | {"kind"}

    def get(self, request, org_id, pk):
        return Response(
            rec_reads.evidence(request.user, org_id, pk, request.query_params)
        )


class Review(ReconciliationView):
    def post(self, request, org_id, pk):
        return tagged(save(request, org_id, reconciliation.review, pk), 201)
