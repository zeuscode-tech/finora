from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils.cache import patch_cache_control
from apps.organizations.views import page
from . import services


class PrivateView(APIView):
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        patch_cache_control(response, private=True, no_store=True)
        return response


def with_revision(data, status=200):
    return Response(data, status=status, headers={"ETag": f'"{data["revision"]}"'})


class Accounts(PrivateView):
    def get(self, request, org_id):
        rows, meta = services.account_list(request.user, org_id, request.query_params)
        result = page(request, rows, services.account_data)
        result["meta"].update(meta)
        return Response(result)

    def post(self, request, org_id):
        return with_revision(
            services.create(
                request.user,
                org_id,
                request.data,
                request.headers.get("Idempotency-Key"),
                request.request_id,
            ),
            201,
        )


class Account(PrivateView):
    def get(self, request, org_id, pk):
        return with_revision(
            services.detail(request.user, org_id, pk, request.query_params)
        )

    def patch(self, request, org_id, pk):
        return with_revision(
            services.edit(
                request.user,
                org_id,
                pk,
                request.data,
                request.headers.get("If-Match"),
                request.request_id,
            )
        )


class Snapshots(PrivateView):
    def get(self, request, org_id, pk):
        return Response(
            services.snapshot_list(request.user, org_id, pk, request.query_params)
        )

    def post(self, request, org_id, pk):
        return Response(
            services.record(
                request.user,
                org_id,
                pk,
                request.data,
                request.headers.get("Idempotency-Key"),
                request.request_id,
            ),
            status=201,
        )
