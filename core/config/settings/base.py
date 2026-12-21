import os
from datetime import timedelta
from pathlib import Path

from apps.accounts.keys import load_key_pair

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "rest_framework",
    # Refresh tokens that were rotated, logged out or revoked by a password change.
    "rest_framework_simplejwt.token_blacklist",
    "apps.accounts",
    "apps.drivers",
]

# Set together with the first migration of apps.accounts, before any other one is
# applied: foreign keys of admin, auth and every later app point at this table, so
# swapping the user model afterwards means moving those keys by hand.
AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

# One cache for every process: the rate limits of the auth endpoints count requests
# in it, and with a cache per gunicorn worker each would count on its own. DB 1 of
# the shared Redis, apart from the realtime state in DB 0. If Redis is down, the
# cache error goes up as a 500: authentication depends on Redis, as realtime does.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.environ.get("DJANGO_CACHE_URL", "redis://localhost:6379/1"),
        # Keys apart from realtime's even if both ever share one Redis DB.
        "KEY_PREFIX": "core",
        # redis-py waits forever by default: a hung Redis would hang every worker.
        # A quick error instead, the same 500 as a Redis that is down.
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }
}

# ModelBackend, but an account without a usable password costs a hash like any other
# failed login, so the time of the answer does not single it out.
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.EmailBackend"]

# The first hasher hashes new passwords; the rest only verify older hashes, and
# Django rehashes such a password with the first one at the next successful login.
# Argon2 is memory-hard, so guessing leaked hashes on GPUs costs far more than PBKDF2.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Our own code (apps.*) logs from INFO up to stderr, where `docker compose logs` reads
# it: why a token was refused, a password changed, a refresh token reused. Without a
# handler Python prints only warnings and above, so those INFO lines were lost.
# Django's own loggers keep their defaults; the format is realtime's.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "%(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "loggers": {
        # Propagates as usual: nothing above has a handler outside the tests, where
        # pytest's caplog listens at the root.
        "apps": {"handlers": ["console"], "level": "INFO"},
    },
}

# The JSON API (everything under /api/). Only the Django admin uses sessions, so the
# API needs no CSRF protection: it is authenticated by a header, not a cookie.
REST_FRAMEWORK = {
    # A Bearer access token; anything wrong with it is 401 token_invalid.
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.tokens.JWTAuthentication"],
    # Closed by default; public views (registration, login) say AllowAny themselves.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # JSON only: no browsable API with HTML forms, no form-encoded bodies.
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    # Every error as {"error": {"code", "message", "details"?}}.
    "EXCEPTION_HANDLER": "apps.accounts.exceptions.exception_handler",
    # Exactly one proxy (nginx) stands before Django and appends the real client IP
    # to X-Forwarded-For. Without this the first address counts, which the client
    # writes itself, and a new one each time would get round every IP limit.
    "NUM_PROXIES": 1,
    # Rates of the limits in apps/accounts/throttles.py; each view names its own.
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",  # guessing from one address
        # One account guessed from many addresses; softer than the IP limit, so a
        # stranger cannot keep the owner out of their account for long.
        "login_email": "20/hour",
        "register": "5/hour",  # mass registration, probing which emails exist
        "token_refresh": "30/min",
        "password_change": "5/hour",  # the old password guessed with a stolen token
    },
}

# JWTs signed with RS256. The private key (signing) exists only here; realtime gets
# the public key alone and checks tokens without a database or a shared secret. The
# files are read once at startup, so a missing or mismatched key fails right away.
_jwt_private_key, _jwt_public_key, JWT_KEY_ID = load_key_pair()

SIMPLE_JWT = {
    "ALGORITHM": "RS256",
    "SIGNING_KEY": _jwt_private_key,
    "VERIFYING_KEY": _jwt_public_key,
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    # Every refresh gives a new refresh token and blacklists the used one, so a stolen
    # refresh token stops working as soon as either side uses it.
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    # Checked by every reader: a token made for another service or by another issuer
    # is refused.
    "ISSUER": "rideflow-core",
    "AUDIENCE": "rideflow",
    "USER_ID_CLAIM": "user_id",
    "AUTH_HEADER_TYPES": ("Bearer",),
    # Our access token class: it puts the key's kid into the header.
    "AUTH_TOKEN_CLASSES": ("apps.accounts.tokens.AccessToken",),
    # Revocation goes through the blacklist; realtime could not check a password hash
    # claim anyway.
    "CHECK_REVOKE_TOKEN": False,
    # Django issues the tokens itself: no clock skew to allow for here.
    "LEEWAY": 0,
}
