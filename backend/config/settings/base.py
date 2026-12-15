import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parents[2]

def required(name):
    value = os.getenv(name)
    if not value:
        raise ImproperlyConfigured(f"Missing required setting: {name}")
    return value

SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = [s for s in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if s]
CSRF_TRUSTED_ORIGINS = [s for s in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if s]
INSTALLED_APPS = ["django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "rest_framework", "apps.identity", "apps.organizations", "apps.audit", "apps.fx", "apps.billing", "apps.accounts", "apps.ingestion", "apps.finance", "apps.reporting"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware", "apps.identity.middleware.RequestIdMiddleware", "apps.identity.middleware.AbsoluteSessionMiddleware", "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware"]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [], "APP_DIRS": True, "OPTIONS": {"context_processors": ["django.template.context_processors.debug", "django.template.context_processors.request", "django.contrib.auth.context_processors.auth", "django.contrib.messages.context_processors.messages"]}}]
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": required("POSTGRES_DB"), "USER": required("POSTGRES_USER"), "PASSWORD": required("POSTGRES_PASSWORD"), "HOST": os.getenv("POSTGRES_HOST", "db"), "PORT": os.getenv("POSTGRES_PORT", "5432"), "CONN_MAX_AGE": 0}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": required("REDIS_URL")}}
AUTH_USER_MODEL = "identity.User"
AUTH_PASSWORD_VALIDATORS = [{"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"}, {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}}, {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"}, {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"}]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
STATIC_URL = "static/"
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = os.getenv("EMAIL_HOST", "mail")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "1025"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Finora <noreply@local.finora.test>")
FRONTEND_ORIGIN = required("FRONTEND_ORIGIN")
REST_FRAMEWORK = {"DEFAULT_AUTHENTICATION_CLASSES": ["api.v1.authentication.StrictSessionAuthentication"], "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"], "EXCEPTION_HANDLER": "api.v1.errors.handler"}
CELERY_BROKER_URL = required("REDIS_URL")
CELERY_RESULT_BACKEND = required("REDIS_URL")
LOGGING = {"version": 1, "disable_existing_loggers": False, "formatters": {"safe": {"format": "%(levelname)s %(name)s %(message)s"}}, "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "safe"}}, "root": {"handlers": ["console"], "level": "INFO"}}

# Opt-in explicitly labeled synthetic data in disposable demo/test databases only.
# Operational hint only: accessing it must not stall or invalidate new native postings.
CACHES["fx_availability"] = {**CACHES["default"], "OPTIONS": {"socket_connect_timeout": .2, "socket_timeout": .2, "retry_on_timeout": False}}
FX_FIXTURE_MODE = os.getenv("FINORA_FX_FIXTURES") == "1"

# Only scoped IDs reach Redis. Requeue the durable outbox, never statement data.
CELERY_BEAT_SCHEDULE={"dispatch_statement_outbox":{"task":"apps.ingestion.tasks.recover","schedule":60.0},"expire_statement_evidence":{"task":"apps.ingestion.tasks.purge","schedule":900.0}}
DATA_UPLOAD_MAX_NUMBER_FILES=1
FILE_UPLOAD_MAX_MEMORY_SIZE=262144

# Export rows are the durable outbox. Broker messages contain routing IDs only.
CELERY_BEAT_SCHEDULE.update({
    "dispatch_report_exports": {"task": "apps.reporting.tasks.recover", "schedule": 60.0},
    "expire_report_copies": {"task": "apps.reporting.tasks.purge", "schedule": 300.0},
})
