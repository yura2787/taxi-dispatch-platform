"""Account use cases: the one place that decides what a new account consists of."""

from django.db import transaction

from apps.drivers.models import DriverProfile

from .models import PassengerProfile, Role, User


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
