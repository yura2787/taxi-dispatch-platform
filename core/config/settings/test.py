import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-secret-key")

from .base import *  # noqa: E402, F403

# Fast and insecure on purpose: Argon2 on every user a test makes would slow the
# suite down. test_passwords.py checks the real hashers from base.py.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
