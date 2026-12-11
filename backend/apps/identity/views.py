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
        if not email or "@" not in email: return Response({"email": ["Enter a valid email."]}, status=400)
        try: validate_password(password)
        except ValidationError as exc: return Response({"password": exc.messages}, status=400)
        if User.objects.filter(email=email).exists(): return Response({"email": ["Email unavailable."]}, status=400)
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
            if not user: return Response({"error": "invalid_or_expired"}, status=400)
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
            return Response({"error": "invalid_credentials"}, status=400)
        login(request, user)
        request.session["finora_created_at"] = timezone.now().timestamp()
        return Response({"id": str(user.id), "email": user.email, "verified": True})

class Logout(APIView):
    def post(self, request):
        logout(request)
        return Response({"status": "logged_out"})

class Me(APIView):
    def get(self, request):
        user = request.user
        return Response({"id": str(user.id), "email": user.email, "verified": bool(user.verified_at), "locale": user.locale})
    def patch(self, request):
        locale = str(request.data.get("locale", ""))
        if locale not in ("en", "ru"): return Response({"locale": ["Unsupported locale."]}, status=400)
        request.user.locale = locale
        request.user.save(update_fields=["locale"])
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
        password = request.data.get("password", "")
        try: validate_password(password)
        except ValidationError as exc: return Response({"password": exc.messages}, status=400)
        with transaction.atomic():
            user = consume_token(str(request.data.get("token", "")), IdentityToken.RESET)
            if not user: return Response({"error": "invalid_or_expired"}, status=400)
            user.set_password(password)
            user.save(update_fields=["password"])
            # Expire the current browser session cleanly before deleting other sessions.
            logout(request)
            revoke_user_sessions(user)
        return Response({"status": "password_reset"})
