from rest_framework.authentication import SessionAuthentication

class StrictSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        # Enforce CSRF also for anonymous registration, login and recovery POSTs.
        self.enforce_csrf(request)
        return super().authenticate(request)
