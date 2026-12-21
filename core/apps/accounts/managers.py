"""Manager of the custom user model: email is the login, not a username."""

from django.contrib.auth.base_user import BaseUserManager

# The length of the email column (EmailField's own default). Checked once more after
# normalize_email: lower case can lengthen an address ("İ".lower() is two characters),
# so an email that fits as typed may not fit as stored.
EMAIL_MAX_LENGTH = 254


class UserManager(BaseUserManager):
    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        """The whole address in lower case, not only the domain as in Django.

        Strictly, the part before "@" may be case-sensitive, but no real mail
        provider treats it so, and people do not remember how they capitalised
        it. AbstractUser.clean() calls this too, so the admin forms normalise
        the same way.
        """
        return (email or "").strip().lower()

    def get_by_natural_key(self, email):
        # Used by authenticate() and the admin login: "Olena@Example.com" finds the
        # same account as "olena@example.com" (stored normalised, so this hits the
        # unique index instead of scanning with iexact).
        return self.get(**{self.model.USERNAME_FIELD: self.normalize_email(email)})

    def _create_user(self, email, password, **extra_fields):
        email = self.normalize_email(email)
        if not email:
            raise ValueError("The email must be set")
        # A clear error instead of the database's "value too long" DataError.
        if len(email) > EMAIL_MAX_LENGTH:
            raise ValueError(
                f"The email is longer than {EMAIL_MAX_LENGTH} characters in lower case"
            )
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        from .models import Role  # models imports this module

        extra_fields.setdefault("role", Role.PASSENGER)
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        # A clear error instead of the database constraint's IntegrityError.
        is_admin_flagged = extra_fields["is_staff"] or extra_fields["is_superuser"]
        if is_admin_flagged and extra_fields["role"] != Role.ADMIN:
            raise ValueError("Only a user with role=admin can be staff or a superuser")
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        """An admin who can enter the Django admin; `createsuperuser` calls this."""
        from .models import Role  # models imports this module

        extra_fields.setdefault("role", Role.ADMIN)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        # Refuse instead of silently fixing: a caller asking for a superuser driver
        # has a bug, and the database constraints would reject it anyway.
        if extra_fields["role"] != Role.ADMIN:
            raise ValueError("A superuser must have role=admin")
        if extra_fields["is_staff"] is not True:
            raise ValueError("A superuser must have is_staff=True")
        if extra_fields["is_superuser"] is not True:
            raise ValueError("A superuser must have is_superuser=True")
        return self._create_user(email, password, **extra_fields)
