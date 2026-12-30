"""Reading the JWT public key files and naming the keys: the RFC 7638 thumbprint, several
keys at once, and every kind of unusable file. Keys are generated here; the dev keys in
keys/ are never used."""

import base64
import logging
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.keys import JwtKeyError, key_id, load_public_keys

# The example key of RFC 7638, section 3.1, and the thumbprint the RFC gives for it.
RFC_N = (
    "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tSoc_BJECP"
    "ebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2Qvz"
    "qY368QQMicAtaSqzs8KJZgnYb9c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6We"
    "Zu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzKnqDKgw"
)
RFC_E = "AQAB"
RFC_THUMBPRINT = "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"


def b64url_to_int(value: str) -> int:
    return int.from_bytes(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)), "big")


def make_private_key(key_size: int = 2048) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=key_size)


def public_pem(private_key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def private_pem(private_key: rsa.RSAPrivateKey) -> bytes:
    return private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def write(path: Path, content: bytes) -> str:
    path.write_bytes(content)
    return str(path)


def assert_names_the_problem(error: JwtKeyError, path: Path | str) -> None:
    """The variable, the file and the way out: all a developer needs to fix it."""
    assert "JWT_PUBLIC_KEY_PATHS" in str(error)
    assert str(path) in str(error)
    assert "make jwt-keys" in str(error)


class TestKeyId:
    def test_thumbprint_of_the_rfc_example_key_matches_the_rfc(self):
        key = rsa.RSAPublicNumbers(b64url_to_int(RFC_E), b64url_to_int(RFC_N)).public_key()

        assert key_id(key) == RFC_THUMBPRINT


class TestLoadPublicKeys:
    def test_key_comes_back_under_its_kid(self, tmp_path):
        private_key = make_private_key()
        path = write(tmp_path / "jwt_public.pem", public_pem(private_key))

        keys = load_public_keys([path])

        assert keys == {key_id(private_key.public_key()): private_key.public_key()}

    def test_two_files_give_two_keys(self, tmp_path):
        old, new = make_private_key(), make_private_key()
        paths = [
            write(tmp_path / "old.pem", public_pem(old)),
            write(tmp_path / "new.pem", public_pem(new)),
        ]

        keys = load_public_keys(paths)

        assert list(keys) == [key_id(old.public_key()), key_id(new.public_key())]

    def test_loaded_kids_are_logged(self, tmp_path, caplog):
        caplog.set_level(logging.INFO, logger="app.keys")
        path = write(tmp_path / "jwt_public.pem", public_pem(make_private_key()))

        (kid,) = load_public_keys([path])

        assert caplog.messages == [f"Loaded JWT public keys: {kid}"]


class TestUnusableKeys:
    def test_no_paths_at_all_name_the_variable_and_the_fix(self):
        with pytest.raises(JwtKeyError, match=r"JWT_PUBLIC_KEY_PATHS is not set.*make jwt-keys"):
            load_public_keys([])

    def test_missing_file_is_refused(self, tmp_path):
        path = tmp_path / "missing.pem"

        with pytest.raises(JwtKeyError, match="No such file") as exc_info:
            load_public_keys([str(path)])

        assert_names_the_problem(exc_info.value, path)

    def test_directory_in_place_of_the_file_is_refused(self, tmp_path):
        # What Docker leaves behind when it mounts a file that does not exist.
        with pytest.raises(JwtKeyError, match="Is a directory") as exc_info:
            load_public_keys([str(tmp_path)])

        assert_names_the_problem(exc_info.value, tmp_path)

    @pytest.mark.parametrize(
        "content",
        [
            b"",
            b"SECRET garbage",
            b"\xff\xfe\x00",
            b"-----BEGIN PUBLIC KEY-----\nSECRET\n-----END PUBLIC KEY-----\n",
        ],
        ids=["empty", "text", "binary", "broken PEM"],
    )
    def test_file_that_is_not_a_key_is_refused(self, tmp_path, content):
        path = write(tmp_path / "jwt_public.pem", content)

        with pytest.raises(JwtKeyError, match="is not a PEM public key") as exc_info:
            load_public_keys([path])

        assert_names_the_problem(exc_info.value, path)
        assert "SECRET" not in str(exc_info.value)

    def test_private_key_is_refused_and_does_not_leak(self, tmp_path):
        pem = private_pem(make_private_key())
        path = write(tmp_path / "jwt_public.pem", pem)

        with pytest.raises(JwtKeyError, match="is not a PEM public key") as exc_info:
            load_public_keys([path])

        assert_names_the_problem(exc_info.value, path)
        assert not any(line in str(exc_info.value) for line in pem.decode().splitlines())
        # Nor is the parser's own error shown in the traceback that startup prints.
        assert exc_info.value.__suppress_context__

    @pytest.mark.parametrize("second", [public_pem, private_pem], ids=["public", "private"])
    def test_second_key_in_one_file_is_refused(self, tmp_path, second):
        # The parser reads the first block only: a second public key would be ignored
        # silently, and a private one must not be in this service at all.
        content = public_pem(make_private_key()) + second(make_private_key())
        path = write(tmp_path / "jwt_public.pem", content)

        with pytest.raises(JwtKeyError, match="holds more than one key") as exc_info:
            load_public_keys([path])

        assert_names_the_problem(exc_info.value, path)

    def test_key_that_is_not_rsa_is_refused(self, tmp_path):
        pem = public_pem(ec.generate_private_key(ec.SECP256R1()))
        path = write(tmp_path / "jwt_public.pem", pem)

        with pytest.raises(JwtKeyError, match="is not an RSA key") as exc_info:
            load_public_keys([path])

        assert_names_the_problem(exc_info.value, path)

    def test_key_shorter_than_2048_bits_is_refused(self, tmp_path):
        path = write(tmp_path / "jwt_public.pem", public_pem(make_private_key(1024)))

        with pytest.raises(JwtKeyError, match="has 1024 bits, at least 2048") as exc_info:
            load_public_keys([path])

        assert_names_the_problem(exc_info.value, path)

    def test_one_bad_file_is_not_hidden_by_a_good_one(self, tmp_path):
        good = write(tmp_path / "good.pem", public_pem(make_private_key()))
        bad = tmp_path / "missing.pem"

        with pytest.raises(JwtKeyError) as exc_info:
            load_public_keys([good, str(bad)])

        assert_names_the_problem(exc_info.value, bad)
