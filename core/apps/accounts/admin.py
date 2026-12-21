"""Django admin for accounts: users with their role and read-only profiles.

Only users with role=admin and is_staff can enter here (enforced by the model and
the database); dispatchers work with the live map instead.
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.core.exceptions import ValidationError

from apps.drivers.models import DriverProfile

from .models import PassengerProfile, Role, User


class UniqueEmailMixin:
    """One readable error for an email taken in any letter case.

    Without it the form would also show the raw "Constraint ... is violated" of the
    case-insensitive constraint: forms check constraints before unique fields. A
    failed field is left out of the constraint check, so this message is the only one.
    """

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data["email"])
        if User.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("A user with this email already exists.", code="email_taken")
        return email


class UserCreateForm(UniqueEmailMixin, AdminUserCreationForm):
    # Passengers and drivers register through the API, which also makes their
    # profile; one made here would have none.
    ROLES = (Role.DISPATCHER, Role.ADMIN)

    # A fresh Meta: Django's points at auth.User and its username field.
    class Meta:
        model = User
        fields = ("email", "role", "first_name", "last_name", "phone", "is_staff")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [(role.value, role.label) for role in self.ROLES]
        self.fields["role"].initial = Role.DISPATCHER
        self.fields[
            "is_staff"
        ].help_text = "Needed to enter this site; allowed only for the admin role."


class UserEditForm(UniqueEmailMixin, UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"


class ReadOnlyInline(admin.StackedInline):
    """A profile shown on the user page: visible, never edited here.

    Profiles are made by the registration services; a driver's status changes
    with driver onboarding, together with its events.
    """

    can_delete = False
    extra = 0

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class PassengerProfileInline(ReadOnlyInline):
    model = PassengerProfile
    fields = readonly_fields = ("rating_avg", "rating_count", "default_payment_method")


class DriverProfileInline(ReadOnlyInline):
    model = DriverProfile
    fields = readonly_fields = ("status", "created_at", "updated_at")


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserEditForm
    add_form = UserCreateForm

    list_display = (
        "email",
        "first_name",
        "last_name",
        "role",
        "is_active",
        "is_staff",
        "date_joined",
    )
    list_filter = ("role", "is_active")
    search_fields = ("email", "phone")
    ordering = ("-date_joined",)

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "phone")}),
        (
            "Role and permissions",
            {
                "fields": (
                    "role",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "role",
                    "first_name",
                    "last_name",
                    "phone",
                    "is_staff",
                    "usable_password",
                    "password1",
                    "password2",
                ),
            },
        ),
    )

    # What makes someone all-powerful: only a superuser hands these out, otherwise
    # an admin allowed to change users could make themselves a superuser.
    SUPERUSER_ONLY_FIELDS = ("is_superuser", "groups", "user_permissions")

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        # The role is chosen once, at creation: another role is another account
        # (passengers and drivers have different profiles).
        readonly = ("role", "last_login", "date_joined")
        if not request.user.is_superuser:
            readonly += self.SUPERUSER_ONLY_FIELDS
        return readonly

    def has_change_permission(self, request, obj=None):
        # Only a superuser may touch a superuser (email, flags, password), so a
        # lesser admin cannot take over the account above them.
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_delete_permission(request, obj)

    def get_inlines(self, request, obj):
        # Only the profile the role has: an empty "Driver profile" box on a
        # passenger's page would suggest one is missing.
        if obj is None:
            return []
        if obj.role == Role.PASSENGER:
            return [PassengerProfileInline]
        if obj.role == Role.DRIVER:
            return [DriverProfileInline]
        return []
