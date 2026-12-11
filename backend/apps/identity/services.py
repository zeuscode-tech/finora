import hashlib
import secrets
from datetime import timedelta
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.mail import send_mail
from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import Throttled, APIException
from .models import IdentityToken

class RateLimitUnavailable(APIException):
    status_code = 503
    default_detail = "Authentication temporarily unavailable."
    default_code = "rate_limit_unavailable"

def throttle(request, bucket, limit=6, window=300, identity=""):
    # Hash identifiers to avoid personal data in cache keys.
    ip = request.META.get("REMOTE_ADDR", "unknown")
    key = "rate:" + hashlib.sha256(f"{bucket}:{ip}:{identity.lower()}".encode()).hexdigest()
    try:
        if cache.add(key, 1, window): return
        if cache.incr(key) > limit: raise Throttled()
    except Throttled: raise
    except Exception as exc: raise RateLimitUnavailable() from exc

def create_token(user, purpose):
    raw = secrets.token_urlsafe(32)
    IdentityToken.objects.create(user=user, purpose=purpose, token_hash=hashlib.sha256(raw.encode()).hexdigest(), expires_at=timezone.now() + timedelta(minutes=30))
    return raw

def consume_token(raw, purpose):
    from django.db import transaction
    digest = hashlib.sha256(raw.encode()).hexdigest()
    token = IdentityToken.objects.select_for_update().select_related("user").filter(token_hash=digest, purpose=purpose).first()
    if not token or token.consumed_at or token.expires_at <= timezone.now(): return None
    token.consumed_at = timezone.now()
    token.save(update_fields=["consumed_at"])
    return token.user

def send_token(user, purpose, raw):
    path = "verify-email" if purpose == IdentityToken.VERIFY else "reset-password"
    send_mail("Finora account action", f"Open {settings.FRONTEND_ORIGIN}/{path}?token={raw}", settings.DEFAULT_FROM_EMAIL, [user.email])

def revoke_user_sessions(user):
    # DB-backed sessions are required; do not cache them without a revocation hook.
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.get_decoded().get("_auth_user_id") == str(user.pk): session.delete()
