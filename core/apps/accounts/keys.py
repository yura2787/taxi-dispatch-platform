"""The RSA key pair that signs JWTs: reading the PEM files and naming the key.

The private key exists only in Django; services that check tokens get the public
one alone. Both are files made by `make jwt-keys`, never environment variables.
"""

import base64
import hashlib
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.exceptions import ImproperlyConfigured

# Below this an RSA key can no longer be trusted to sign (NIST SP 800-57).
MIN_KEY_SIZE = 2048


def load_pem(env_var):
    """The contents of the PEM file whose path is in the environment variable ``env_var``.

    Fails at startup with what to do, instead of at the first login with a riddle.
    """
    path = os.environ.get(env_var)
    if not path:
        raise ImproperlyConfigured(f"{env_var} is not set: run `make jwt-keys`.")
    try:
        return Path(path).read_text(encoding="ascii")
    except OSError as exc:
        # A directory in place of the file is what Docker leaves when it mounts a
        # file that did not exist yet.
        reason = exc.strerror
    except UnicodeDecodeError:
        reason = "not a PEM file"
    raise ImproperlyConfigured(f"{env_var}={path} cannot be read ({reason}): run `make jwt-keys`.")


def key_id(public_pem):
    """The RFC 7638 thumbprint of the public key, used as the ``kid`` of tokens.

    The SHA-256 of the key's JWK with only its required members (e, kty, n), sorted
    and without spaces, in base64url without padding. A checker picks the key by it,
    so a new key can be added next to the old one without breaking issued tokens.
    """
    try:
        key = serialization.load_pem_public_key(public_pem.encode())
    except ValueError as exc:
        raise ImproperlyConfigured("The JWT public key is not a valid PEM public key.") from exc
    if not isinstance(key, rsa.RSAPublicKey):
        raise ImproperlyConfigured("The JWT public key must be an RSA key (RS256).")
    if key.key_size < MIN_KEY_SIZE:
        raise ImproperlyConfigured(f"The JWT key must have at least {MIN_KEY_SIZE} bits.")
    numbers = key.public_numbers()
    jwk = {"e": _b64url_uint(numbers.e), "kty": "RSA", "n": _b64url_uint(numbers.n)}
    canonical = json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode()
    return _b64url(hashlib.sha256(canonical).digest())


def _b64url_uint(value):
    # Big-endian bytes, as short as the number allows (RFC 7518, 6.3.1).
    return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
