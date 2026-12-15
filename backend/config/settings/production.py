from .base import *
SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True

if BANK_MODE != "disabled":
    raise ImproperlyConfigured("Banking is disabled in Finora production settings.")

if ASSISTANT_MODE in {"synthetic", "external"}:
    raise ImproperlyConfigured("Synthetic and external assistant modes are unavailable in production.")
