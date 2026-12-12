from rest_framework.response import Response
from apps.accounts.views import PrivateView, with_revision
from apps.organizations.services import membership
from . import relationships as s


class Register(PrivateView):
    which = ""

    def get(self, r, org_id):
        return Response(s.listing(r.user, org_id, self.which, r))

    def post(self, r, org_id):
        return with_revision(
            s.create(
                r.user,
                org_id,
                self.which,
                r.data,
                r.headers.get("Idempotency-Key"),
                r.request_id,
            ),
            201,
        )


class LinkCorrection(PrivateView):
    which = ""

    def delete(self, r, org_id, pk):
        return with_revision(
            s.change(
                r.user,
                org_id,
                self.which,
                pk,
                r.data,
                r.headers.get("If-Match"),
                r.headers.get("Idempotency-Key"),
                r.request_id,
            )
        )


class LoanDetails(PrivateView):
    def get(self, r, org_id, pk):
        membership(r.user, org_id)
        return with_revision(s.info(s.lookup(org_id, "loans", pk)))

    def patch(self, r, org_id, pk):
        return with_revision(
            s.change(
                r.user,
                org_id,
                "loans",
                pk,
                r.data,
                r.headers.get("If-Match"),
                r.headers.get("Idempotency-Key"),
                r.request_id,
            )
        )
