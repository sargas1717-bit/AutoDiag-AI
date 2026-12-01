from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class EmailOrUsernameBackend(ModelBackend):
    """Permite iniciar sesión con nombre de usuario o correo electrónico."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        UserModel = get_user_model()
        ident = (username or kwargs.get(UserModel.USERNAME_FIELD) or '').strip()
        if not ident or password is None:
            return None

        user = (
            UserModel._default_manager.filter(
                Q(username__iexact=ident) | Q(email__iexact=ident)
            )
            .order_by('pk')
            .first()
        )
        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
