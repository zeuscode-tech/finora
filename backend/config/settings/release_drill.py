"""Production-shaped settings for the disposable, private Stage 10 stack only."""
import base64 as _base64
import binascii as _binascii
import os as _os

from django.core.exceptions import ImproperlyConfigured as _ImproperlyConfigured

from .production import *  # noqa: F403

_ORIGIN = "https://staging.finora.test"
_PLACEHOLDERS = ("example", "change-me", "changeme", "replace", "password", "minioadmin")


def _require_secret(value, length, label):
    if not value or len(value) < length or len(set(value)) < 8 or any(
        word in value.casefold() for word in _PLACEHOLDERS
    ):
        raise _ImproperlyConfigured(f"Invalid isolated release credential: {label}")


if _os.getenv("FINORA_RELEASE_DRILL") != "1":
    raise _ImproperlyConfigured("The private release drill must be explicitly enabled.")
if set(ALLOWED_HOSTS) != {"api", "staging.finora.test"} or set(CSRF_TRUSTED_ORIGINS) != {_ORIGIN} or FRONTEND_ORIGIN != _ORIGIN:
    raise _ImproperlyConfigured("Unexpected host/origin in the isolated release drill.")
if DATABASES["default"]["HOST"] != "db" or CELERY_BROKER_URL != "redis://redis:6379/0":
    raise _ImproperlyConfigured("The release drill requires its own internal database and Redis.")
if _os.getenv("FINORA_STATEMENT_ENDPOINT", "http://storage:9000") != "http://storage:9000":
    raise _ImproperlyConfigured("The release drill requires its own internal object store.")
if FX_FIXTURE_MODE or any(_os.getenv(k) == "1" for k in (
    "FINORA_BANK_ISOLATED_TEST", "FINORA_BILLING_ISOLATED_TEST",
    "FINORA_ASSISTANT_ISOLATED_TEST", "FINORA_STATEMENT_DEV_BOOTSTRAP",
)):
    raise _ImproperlyConfigured("Development bootstrap and provider fixtures are not enabled in this profile.")

_require_secret(SECRET_KEY, 50, "Django")
_require_secret(DATABASES["default"]["PASSWORD"], 24, "PostgreSQL")
_require_secret(_os.getenv("FINORA_STATEMENT_ACCESS"), 16, "object access")
_require_secret(_os.getenv("FINORA_STATEMENT_SECRET"), 24, "object secret")
try:
    key = _base64.b64decode(_os.getenv("FINORA_STATEMENT_KEY", ""), validate=True)
except (_binascii.Error, ValueError):
    key = b""
if len(key) != 32 or len(set(key)) < 8:
    raise _ImproperlyConfigured("Missing or invalid isolated object encryption key.")
del key

# No SMTP delivery and no dependency on a developer mail catcher in this profile.
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
