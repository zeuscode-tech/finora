import uuid
from django.contrib.auth import logout
from django.utils import timezone

class RequestIdMiddleware:
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        request.request_id = str(uuid.uuid4())
        response = self.get_response(request)
        response["X-Request-ID"] = request.request_id
        return response

class AbsoluteSessionMiddleware:
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        if request.user.is_authenticated:
            created = request.session.get("finora_created_at")
            if created is None:
                request.session["finora_created_at"] = timezone.now().timestamp()
            elif timezone.now().timestamp() - created > 7 * 86400:
                logout(request)
        return self.get_response(request)
