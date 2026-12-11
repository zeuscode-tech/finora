from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import ValidationError as ApiValidationError
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .models import User, IdentityToken
from .services import throttle, create_token, consume_token, send_token, revoke_user_sessions

class CSRF(APIView):
    permission_classes = [AllowAny]
    def get(self, request): return Response({"csrfToken": get_token(request)})

class Register(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        password = request.data.get("password", "")
        throttle(request, "register", identity=email)
        if not email or "@" not in email: raise ApiValidationError({"email": "Enter a valid email."})
        try: validate_password(password)
        except ValidationError as exc: raise ApiValidationError({"password": exc.messages})
        if User.objects.filter(email=email).exists(): raise ApiValidationError({"email": "Email unavailable."})
        with transaction.atomic():
            user = User.objects.create_user(email, password)
            raw = create_token(user, IdentityToken.VERIFY)
            transaction.on_commit(lambda: send_token(user, IdentityToken.VERIFY, raw))
        return Response({"status": "verification_required"}, status=201)

class Verify(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        throttle(request, "verify")
        with transaction.atomic():
            user = consume_token(str(request.data.get("token", "")), IdentityToken.VERIFY)
            if not user: raise ApiValidationError("Invalid or expired token.")
            user.verified_at = timezone.now()
            user.save(update_fields=["verified_at"])
        return Response({"status": "verified"})

class Resend(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        throttle(request, "resend", identity=email)
        user = User.objects.filter(email=email, verified_at__isnull=True).first()
        if user:
            raw = create_token(user, IdentityToken.VERIFY)
            send_token(user, IdentityToken.VERIFY, raw)
        return Response({"status": "if_eligible_email_sent"})

class Login(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        throttle(request, "login", identity=email)
        user = authenticate(request, username=email, password=request.data.get("password", ""))
        if user is None or user.verified_at is None:
            raise ApiValidationError("Invalid credentials.")
        login(request, user)
        request.session["finora_created_at"] = timezone.now().timestamp()
        return Response(profile_data(user))

class Logout(APIView):
    def post(self, request):
        logout(request)
        return Response({"status": "logged_out"})

def profile_data(user):
    return {"id": str(user.id), "email": user.email, "verified": bool(user.verified_at), "locale": user.locale, "timezone": user.timezone}

class Me(APIView):
    def get(self, request):
        return Response(profile_data(request.user))
    def patch(self, request):
        changed = []
        if "locale" in request.data:
            locale = str(request.data["locale"])
            if locale not in ("en", "ru"): raise ApiValidationError({"locale": "Unsupported locale."})
            request.user.locale = locale
            changed.append("locale")
        if "timezone" in request.data:
            zone = str(request.data["timezone"])
            try: ZoneInfo(zone)
            except (ZoneInfoNotFoundError, TypeError, ValueError): raise ApiValidationError({"timezone": "Unknown IANA timezone."})
            request.user.timezone = zone
            changed.append("timezone")
        if not changed: raise ApiValidationError("No profile changes supplied.")
        request.user.save(update_fields=changed)
        return self.get(request)

class PasswordRequest(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        throttle(request, "password_request", identity=email)
        user = User.objects.filter(email=email, is_active=True).first()
        if user:
            raw = create_token(user, IdentityToken.RESET)
            send_token(user, IdentityToken.RESET, raw)
        return Response({"status": "if_eligible_email_sent"})

class PasswordReset(APIView):
    permission_classes = [AllowAny]
    def post(self, request):
        throttle(request, "password_reset")
        password = request.data.get("new_password", "")
        try: validate_password(password)
        except ValidationError as exc: raise ApiValidationError({"new_password": exc.messages})
        with transaction.atomic():
            user = consume_token(str(request.data.get("token", "")), IdentityToken.RESET)
            if not user: raise ApiValidationError("Invalid or expired token.")
            user.set_password(password)
            user.save(update_fields=["password"])
            # Expire the current browser session cleanly before deleting other sessions.
            logout(request)
            revoke_user_sessions(user)
        return Response({"status": "password_reset"})
