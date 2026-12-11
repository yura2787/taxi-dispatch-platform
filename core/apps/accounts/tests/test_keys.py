"""Reading the JWT key files and naming the key with its RFC 7638 thumbprint."""

import base64
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from apps.accounts.keys import key_id, load_key_pair, load_pem

# The example key of RFC 7638, section 3.1, and the thumbprint the RFC gives for it.
RFC_N = (
    "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tSoc_BJECP"
    "ebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2Qvz"
    "qY368QQMicAtaSqzs8KJZgnYb9c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6We"
    "Zu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzKnqDKgw"
)
RFC_E = "AQAB"
RFC_THUMBPRINT = "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"


def b64url_to_int(value):
    return int.from_bytes(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)), "big")


def to_pem(public_key):
    return public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


class TestKeyId:
    def test_thumbprint_of_the_rfc_example_key_matches_the_rfc(self):
        public_key = rsa.RSAPublicNumbers(b64url_to_int(RFC_E), b64url_to_int(RFC_N)).public_key()

        assert key_id(to_pem(public_key)) == RFC_THUMBPRINT

    def test_different_keys_have_different_ids(self):
        first = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        second = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        assert key_id(to_pem(first.public_key())) != key_id(to_pem(second.public_key()))

    def test_rsa_key_shorter_than_2048_bits_is_refused(self):
        public_key = rsa.generate_private_key(public_exponent=65537, key_size=1024).public_key()

        with pytest.raises(ImproperlyConfigured, match="2048"):
            key_id(to_pem(public_key))

    def test_text_that_is_not_a_pem_key_is_refused(self):
        with pytest.raises(ImproperlyConfigured, match="not a valid PEM"):
            key_id("-----BEGIN PUBLIC KEY-----\ngarbage\n-----END PUBLIC KEY-----\n")

    def test_key_that_is_not_rsa_is_refused(self):
        public_key = ec.generate_private_key(ec.SECP256R1()).public_key()

        with pytest.raises(ImproperlyConfigured, match="RSA"):
            key_id(to_pem(public_key))


class TestLoadPem:
    def test_returns_the_contents_of_the_file_named_by_the_variable(self, tmp_path, monkeypatch):
        path = tmp_path / "jwt_public.pem"
        path.write_text("-----BEGIN PUBLIC KEY-----\n")
        monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(path))

        assert load_pem("JWT_PUBLIC_KEY_PATH") == "-----BEGIN PUBLIC KEY-----\n"

    @pytest.mark.parametrize("value", [None, ""])
    def test_unset_variable_names_the_variable_and_the_fix(self, monkeypatch, value):
        if value is None:
            monkeypatch.delenv("JWT_PUBLIC_KEY_PATH", raising=False)
        else:
            monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", value)

        with pytest.raises(ImproperlyConfigured, match=r"JWT_PUBLIC_KEY_PATH.*make jwt-keys"):
            load_pem("JWT_PUBLIC_KEY_PATH")

    def test_missing_file_names_the_variable_and_the_fix(self, tmp_path, monkeypatch):
        monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(tmp_path / "missing.pem"))

        with pytest.raises(ImproperlyConfigured, match=r"JWT_PUBLIC_KEY_PATH.*make jwt-keys"):
            load_pem("JWT_PUBLIC_KEY_PATH")

    def test_binary_file_is_refused(self, tmp_path, monkeypatch):
        path = tmp_path / "jwt_public.pem"
        path.write_bytes(b"\xff\xfe\x00")
        monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(path))

        with pytest.raises(ImproperlyConfigured, match=r"JWT_PUBLIC_KEY_PATH.*not a PEM file"):
            load_pem("JWT_PUBLIC_KEY_PATH")

    def test_directory_in_place_of_the_file_is_refused(self, tmp_path, monkeypatch):
        # What Docker leaves behind when it mounts a file that does not exist.
        monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(tmp_path))

        with pytest.raises(ImproperlyConfigured, match=r"JWT_PUBLIC_KEY_PATH.*make jwt-keys"):
            load_pem("JWT_PUBLIC_KEY_PATH")


def write_pair(tmp_path, monkeypatch, private_key, public_key, encryption=None):
    private_path, public_path = tmp_path / "private.pem", tmp_path / "public.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            encryption or serialization.NoEncryption(),
        )
    )
    public_path.write_text(to_pem(public_key))
    monkeypatch.setenv("JWT_PRIVATE_KEY_PATH", str(private_path))
    monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(public_path))


class TestLoadKeyPair:
    def test_matching_pair_comes_back_with_the_kid_of_its_public_key(self, tmp_path, monkeypatch):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        write_pair(tmp_path, monkeypatch, private_key, private_key.public_key())

        private_pem, public_pem, kid = load_key_pair()

        assert private_pem.startswith("-----BEGIN PRIVATE KEY-----")
        assert kid == key_id(public_pem) == key_id(to_pem(private_key.public_key()))

    def test_public_key_of_another_pair_is_refused(self, tmp_path, monkeypatch):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        write_pair(tmp_path, monkeypatch, private_key, other_key.public_key())

        with pytest.raises(ImproperlyConfigured, match="does not belong"):
            load_key_pair()

    def test_private_key_under_a_password_is_refused(self, tmp_path, monkeypatch):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        encryption = serialization.BestAvailableEncryption(b"password")
        write_pair(tmp_path, monkeypatch, private_key, private_key.public_key(), encryption)

        with pytest.raises(ImproperlyConfigured, match="unencrypted"):
            load_key_pair()


def test_tests_sign_with_a_fresh_pair_not_the_dev_keys():
    # config/settings/test.py points both variables at a new pair in its own temp
    # dir, whatever the container set them to.
    keys_dir = Path(settings.TEST_JWT_KEYS_DIR.name)
    assert Path(os.environ["JWT_PRIVATE_KEY_PATH"]).parent == keys_dir
    assert Path(os.environ["JWT_PUBLIC_KEY_PATH"]).parent == keys_dir

    private_pem = load_pem("JWT_PRIVATE_KEY_PATH")
    private_key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    assert key_id(to_pem(private_key.public_key())) == key_id(load_pem("JWT_PUBLIC_KEY_PATH"))
