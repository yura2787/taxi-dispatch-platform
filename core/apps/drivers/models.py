from django.conf import settings
from django.db import models


class DriverStatus(models.TextChoices):
    # Registered, documents not checked yet: may log in, may not go online.
    PENDING = "pending", "Pending"
    # The only status that may go online.
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    SUSPENDED = "suspended", "Suspended"


class DriverProfile(models.Model):
    """What a driver has beyond the account; exactly one per driver.

    Made together with the user by accounts.services.register_driver. Only the
    status for now: the car, documents and approval come with driver onboarding.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="driver_profile",
    )
    status = models.CharField(max_length=16, choices=DriverStatus, default=DriverStatus.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # Going online is allowed by status, so no stray value may get in, not
            # even through .update() or SQL, which skip the choices check.
            models.CheckConstraint(
                condition=models.Q(status__in=DriverStatus.values),
                name="drivers_driverprofile_status_valid",
            ),
        ]

    def __str__(self):
        return f"Driver profile of {self.user}"
