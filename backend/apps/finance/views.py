from rest_framework.response import Response
from apps.accounts.views import PrivateView, with_revision
from apps.organizations.views import page
from . import services as s


class Transactions(PrivateView):
    def get(self, r, org_id):
        return Response(s.listing(r.user, org_id, r.query_params))

    def post(self, r, org_id):
        return with_revision(
            s.create(
                r.user, org_id, r.data, r.headers.get("Idempotency-Key"), r.request_id
            ),
            201,
        )


class Transaction(PrivateView):
    def get(self, r, org_id, pk):
        return with_revision(s.read(r.user, org_id, pk, r.query_params))


class Classify(PrivateView):
    def post(self, r, org_id, pk):
        result = s.classify(
            r.user,
            org_id,
            pk,
            r.data,
            r.headers.get("If-Match"),
            r.headers.get("Idempotency-Key"),
            r.request_id,
        )
        return Response(
            result,
            status=201,
            headers={"ETag": f'"{result["transaction"]["revision"]}"'},
        )


class Void(PrivateView):
    def post(self, r, org_id, pk):
        return with_revision(
            s.void(
                r.user,
                org_id,
                pk,
                r.data,
                r.headers.get("If-Match"),
                r.headers.get("Idempotency-Key"),
                r.request_id,
            ),
            201,
        )


class Categories(PrivateView):
    def get(self, r, org_id):
        return Response(
            page(r, s.categories(r.user, org_id, r.query_params), s.category_data)
        )

    def post(self, r, org_id):
        return with_revision(
            s.add_category(
                r.user, org_id, r.data, r.headers.get("Idempotency-Key"), r.request_id
            ),
            201,
        )


class Category(PrivateView):
    def patch(self, r, org_id, pk):
        return with_revision(
            s.edit_category(
                r.user, org_id, pk, r.data, r.headers.get("If-Match"), r.request_id
            )
        )
