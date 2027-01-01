"""The RSA public keys that access tokens are checked with: reading the PEM files and
naming each key.

Only public keys belong here: they check a token but cannot make one. The private key
stays in Django (core), which signs the tokens. The files are made by `make jwt-keys`.
"""

import base64
import hashlib
import json
import logging
from collections.abc import Iterable
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

logger = logging.getLogger(__name__)

# Below this an RSA key can no longer be trusted to sign (NIST SP 800-57). Keep in sync
# with core/apps/accounts/keys.py.
MIN_KEY_SIZE = 2048

_ENV_VAR = "JWT_PUBLIC_KEY_PATHS"


class JwtKeyError(Exception):
    """The keys cannot be used. Says which file and what to do, never what is in it."""


def load_public_keys(paths: Iterable[str]) -> dict[str, RSAPublicKey]:
    """The keys of the PEM files at `paths`, by the kid that tokens name them with.

    Usually one; two while keys are being rotated. Raises JwtKeyError if there are none
    or any of them is unusable: better not to start than to refuse every token.
    """
    keys = {}
    for path in paths:
        key = _load_public_key(path)
        keys[key_id(key)] = key
    if not keys:
        raise JwtKeyError(f"{_ENV_VAR} is not set: run `make jwt-keys`.")
    # Not secret, and during a rotation they show which keys this process knows.
    logger.info("Loaded JWT public keys: %s", ", ".join(keys))
    return keys


def key_id(key: RSAPublicKey) -> str:
    """The RFC 7638 thumbprint of the key: the `kid` in the header of its tokens.

    The SHA-256 of the key's JWK with only its required members (e, kty, n), sorted and
    without spaces, in base64url without padding. Keep in sync with key_id() in
    core/apps/accounts/keys.py: the services share no code, and with another kid here
    every token would be refused.
    """
    numbers = key.public_numbers()
    jwk = {"e": _b64url_uint(numbers.e), "kty": "RSA", "n": _b64url_uint(numbers.n)}
    canonical = json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode()
    return _b64url(hashlib.sha256(canonical).digest())


def _load_public_key(path: str) -> RSAPublicKey:
    try:
        pem = Path(path).read_bytes()
    except OSError as exc:
        # A directory in place of the file is what Docker leaves when it mounts a file
        # that did not exist yet.
        raise _unusable(path, f"cannot be read ({exc.strerror})") from exc
    try:
        key = load_pem_public_key(pem)
    except (ValueError, UnsupportedAlgorithm):
        # A private key ends up here too. The cause is left out of the traceback: it
        # comes from parsing the contents.
        raise _unusable(path, "is not a PEM public key") from None
    # The parser stops after the first key. The rest would be ignored silently: a key that
    # tokens may already name, or a private key, which must not be in this service.
    if pem.count(b"-----BEGIN ") > 1:
        raise _unusable(path, "holds more than one key, only one public key is allowed")
    if not isinstance(key, RSAPublicKey):
        raise _unusable(path, "is not an RSA key (RS256)")
    if key.key_size < MIN_KEY_SIZE:
        raise _unusable(path, f"has {key.key_size} bits, at least {MIN_KEY_SIZE} are needed")
    return key


def _unusable(path: str, problem: str) -> JwtKeyError:
    return JwtKeyError(f"{_ENV_VAR}: {path} {problem}: run `make jwt-keys`.")


def _b64url_uint(value: int) -> str:
    # Big-endian bytes, as short as the number allows (RFC 7518, 6.3.1).
    return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
