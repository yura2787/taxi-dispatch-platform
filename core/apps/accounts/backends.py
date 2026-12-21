from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class EmailBackend(ModelBackend):
    """ModelBackend whose every failure costs one password hash.

    Django already hashes for an unknown email, but answers an account without a
    usable password (an admin can create one) at once, which tells it apart by the
    time. Here that account costs a hash too.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        if username is None:
            username = kwargs.get(user_model.USERNAME_FIELD)
        if username is None or password is None:
            return None
        try:
            user = user_model._default_manager.get_by_natural_key(username)
        except user_model.DoesNotExist:
            user = None
        if user is None or not user.has_usable_password():
            user_model().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None

    async def aauthenticate(self, request, username=None, password=None, **kwargs):
        # The same rules, not ModelBackend's own async copy of them.
        return await sync_to_async(self.authenticate)(request, username, password, **kwargs)
