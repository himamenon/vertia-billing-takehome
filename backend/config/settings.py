"""
Design decisions worth flagging:

- AUTH_USER_MODEL: left as Django's default `auth.User`. That model is used ONLY for
  internal ops staff (who log in via Django admin/session or token auth to hit /ops/*
  and appear as `actor` on AuditLog rows). Customers are NOT Django users — a customer
  has no login; a customer's identity in the system is entirely their API key(s).
  This is deliberate: the brief's tenant model is API-key-based, not user-account-based,
  and adding a parallel customer-user system would be scope the brief doesn't ask for.

- REST_FRAMEWORK defaults to DENY: no DEFAULT_PERMISSION_CLASSES falls back to
  AllowAny, which is the wrong default for a billing system. We require an explicit
  permission on every view; IsAuthenticated is the floor.

- Tenant scoping does NOT live here or in individual views — see billing/authentication.py
  and billing/permissions.py: request.customer is attached by the authentication class
  itself, and a shared base viewset filters every queryset off of it. See DESIGN.md
  section 5 for why "scoped in every view" was rejected as too easy to forget.

- All secrets (DB creds, webhook signing secret, Django SECRET_KEY) come from the
  environment. Nothing sensitive is committed; .env.example documents the required
  keys with placeholder values only.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG", "false").lower() == "true"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",  # simple token auth for ops staff, no OAuth scope needed here
    "corsheaders",
    "django_filters",
    "billing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        # CONN_MAX_AGE=60: persistent-ish connections without a full pooler (pgbouncer
        # is the upgrade path at 10x — see DESIGN.md section 4, failure modes).
        "CONN_MAX_AGE": 60,
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"  # all timestamps in the system are UTC; windows/invoices truncate in UTC
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    # Deny by default. Customer endpoints override to [ApiKeyAuthentication] +
    # [IsAuthenticatedCustomer]; ops endpoints override to [TokenAuthentication] +
    # [IsOpsStaff]. Nothing is reachable without an explicit grant.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.CursorPagination",
    # Cursor pagination, not offset/limit: usage and invoice tables are
    # insert-heavy/append-only, so a cursor on a stable ordering (id or occurred_at)
    # avoids the "page 2 skips/duplicates a row because page 1 shifted" problem you
    # get with OFFSET on a table that's being written to concurrently.
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "EXCEPTION_HANDLER": "billing.exceptions.tenant_safe_exception_handler",
}

# Webhook signing secret for the mock payment processor — never hardcoded.
PAYMENT_WEBHOOK_SECRET = os.environ["PAYMENT_WEBHOOK_SECRET"]
CORS_ALLOWED_ORIGINS = os.environ.get(
    "CORS_ALLOWED_ORIGINS", "http://localhost:5173"
).split(",")
