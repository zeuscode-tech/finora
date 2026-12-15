"""Provider callback, separate from session-authenticated billing routes."""
from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from .delivery import enqueue, local_secret
from .provider import ProviderError
from .webhook import MAX_EVENT_BYTES


def _accept(request):
    secret = local_secret()
    if not secret:
        return JsonResponse({"error": "not_found"}, status=404)
    if request.content_type != "application/json":
        return JsonResponse({"error": "unsupported_media_type"}, status=415)
    try:
        length = int(request.META.get("CONTENT_LENGTH") or "0")
    except ValueError:
        return JsonResponse({"error": "invalid_delivery"}, status=400)
    if not 0 < length <= MAX_EVENT_BYTES:
        return JsonResponse({"error": "invalid_delivery_size"}, status=413)
    try:
        raw = request.read(MAX_EVENT_BYTES + 1)
        if len(raw) != length:
            raise ProviderError("Invalid delivery")
        enqueue(raw, timestamp=request.headers.get("X-Finora-Timestamp"),
                signature=request.headers.get("X-Finora-Signature"), secret=secret)
    except (ProviderError, RequestDataTooBig):
        return JsonResponse({"error": "invalid_delivery"}, status=400)
    return JsonResponse({"status": "accepted"}, status=202)


class LocalBillingWebhook(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request):
        return _accept(request)

local_webhook = LocalBillingWebhook.as_view()
