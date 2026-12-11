import atexit
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

os.environ.setdefault("DJANGO_SECRET_KEY", "test-secret-key")


def _write_test_jwt_keys():
    """A fresh RSA pair for this test run, in a directory that lives as long as it.

    Set unconditionally, not with setdefault: in the container these variables point
    at the dev keys, and tests must never sign with them.
    """
    keys_dir = tempfile.TemporaryDirectory(prefix="jwt-keys-")
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    for env_var, name, pem in (
        ("JWT_PRIVATE_KEY_PATH", "jwt_private.pem", private_pem),
        ("JWT_PUBLIC_KEY_PATH", "jwt_public.pem", public_pem),
    ):
        path = Path(keys_dir.name) / name
        path.write_bytes(pem)
        os.environ[env_var] = str(path)
    return keys_dir


TEST_JWT_KEYS_DIR = _write_test_jwt_keys()
atexit.register(TEST_JWT_KEYS_DIR.cleanup)

from .base import *  # noqa: E402, F403

# Fast and insecure on purpose: Argon2 on every user a test makes would slow the
# suite down. test_passwords.py checks the real hashers from base.py.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# In-process: the tests need no Redis, and conftest.py clears it around every test.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
