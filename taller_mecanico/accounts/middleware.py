from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import PerfilUsuario, RegistroUsoHorario


class ActivityTrackingMiddleware:
    """Registra actividad reciente de usuarios y mapa de calor horario de uso."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        path = request.path or ''
        if path.startswith('/static/') or path.startswith('/media/'):
            return response

        ahora = timezone.localtime()
        try:
            registro, _ = RegistroUsoHorario.objects.get_or_create(
                fecha=ahora.date(),
                hora=ahora.hour,
                defaults={'conteo': 0},
            )
            RegistroUsoHorario.objects.filter(pk=registro.pk).update(
                conteo=F('conteo') + 1
            )

            user = getattr(request, 'user', None)
            if user and user.is_authenticated:
                limite = ahora - timedelta(seconds=60)
                PerfilUsuario.objects.filter(user=user).exclude(
                    ultima_actividad__gte=limite
                ).update(ultima_actividad=ahora)
        except Exception:
            # No interrumpir peticiones si la BD está ocupada o en migración
            pass

        return response
