"""Account use cases: the one place that decides what a new account consists of."""

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.drivers.models import DriverProfile

from .models import PassengerProfile, Role, User

logger = logging.getLogger(__name__)


@transaction.atomic
def register_passenger(*, email, password, first_name, last_name, phone):
    """A passenger with their profile, or nothing if either fails.

    The password is expected to be validated already (the API does it with the
    user's own data, so the similarity check sees the email and the name).
    """
    user = User.objects.create_user(
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        role=Role.PASSENGER,
    )
    PassengerProfile.objects.create(user=user)
    return user


@transaction.atomic
def register_driver(*, email, password, first_name, last_name, phone):
    """A driver with a pending profile, or nothing if either fails.

    The driver may log in at once (onboarding needs it); only an approved driver
    may go online. The password is expected to be validated already.
    """
    user = User.objects.create_user(
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        role=Role.DRIVER,
    )
    DriverProfile.objects.create(user=user)
    return user


@transaction.atomic
def change_password(user, new_password):
    """Sets the new password and revokes every refresh token of the user: whoever has
    one (a stolen phone, an old session) has to log in again, with the new password.

    Access tokens are not revoked: they expire within 15 minutes.
    """
    # The same lock as a refresh takes: a refresh running right now either commits
    # its new token before this reads them, or waits and then fails.
    locked = User.objects.select_for_update().get(pk=user.pk)
    locked.set_password(new_password)
    locked.save(update_fields=["password"])
    user.password = locked.password

    # A login that checked the old password just before this commit can still get a
    # token after it: it knew the password, so it is not worth a lock on every login.
    live = OutstandingToken.objects.filter(
        user=locked, expires_at__gt=timezone.now(), blacklistedtoken__isnull=True
    )
    # ignore_conflicts: a token blacklisted in between by a logout is fine as it is.
    revoked = BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in live], ignore_conflicts=True
    )
    # Who and how many, never the passwords.
    logger.info("Password changed: user_id=%s revoked_tokens=%s", locked.pk, len(revoked))
