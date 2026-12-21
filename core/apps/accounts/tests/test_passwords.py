"""Passwords: Argon2 for new hashes, older hashes still work, weak passwords are refused."""

import pytest
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from config.settings import base
from factories import make_user

STRONG_PASSWORD = "Kv7-tq9!Lz"  # exactly 10 characters


@pytest.fixture
def real_hashers(settings):
    """The hashers of base.py instead of the fast MD5 one used by the other tests."""
    settings.PASSWORD_HASHERS = base.PASSWORD_HASHERS


class TestHashing:
    def test_argon2_is_the_hasher_for_new_passwords(self):
        assert base.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"

    def test_new_password_is_stored_as_an_argon2id_hash(self, real_hashers):
        # Fails if argon2-cffi is missing: Django needs it to hash with Argon2.
        assert make_password(STRONG_PASSWORD).startswith("argon2$argon2id$")

    @pytest.mark.django_db
    @pytest.mark.parametrize("old_hasher", ["pbkdf2_sha256", "pbkdf2_sha1"])
    def test_old_hash_still_logs_in_and_is_upgraded_to_argon2(self, real_hashers, old_hasher):
        user = make_user()
        user.password = make_password(STRONG_PASSWORD, hasher=old_hasher)
        user.save(update_fields=["password"])

        assert user.check_password(STRONG_PASSWORD)

        user.refresh_from_db()
        assert user.password.startswith("argon2$")

    @pytest.mark.django_db
    def test_wrong_password_neither_logs_in_nor_upgrades_an_old_hash(self, real_hashers):
        user = make_user()
        old_hash = make_password(STRONG_PASSWORD, hasher="pbkdf2_sha256")
        user.password = old_hash
        user.save(update_fields=["password"])

        assert not user.check_password("Wrong-pass-123")

        user.refresh_from_db()
        assert user.password == old_hash


def error_codes(password, user=None):
    with pytest.raises(ValidationError) as exc_info:
        validate_password(password, user)
    return {error.code for error in exc_info.value.error_list}


class TestStrength:
    def test_ten_characters_are_enough(self):
        validate_password(STRONG_PASSWORD)  # no ValidationError

    def test_nine_characters_are_too_short(self):
        assert "password_too_short" in error_codes(STRONG_PASSWORD[:9])

    def test_password_close_to_the_email_is_refused(self):
        user = User(email="olena.koval@example.com")

        assert "password_too_similar" in error_codes("olena.koval@example.co", user)

    def test_unrelated_password_passes_for_the_same_user(self):
        user = User(email="olena.koval@example.com")

        validate_password(STRONG_PASSWORD, user)  # no ValidationError

    def test_digits_only_are_refused(self):
        assert "password_entirely_numeric" in error_codes("4815162342")

    def test_common_password_is_refused(self):
        assert "password_too_common" in error_codes("password123")
