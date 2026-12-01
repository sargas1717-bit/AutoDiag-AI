from .models import PerfilUsuario
from .permissions import (
    es_admin_jefe,
    es_admin_operativo,
    es_admin_sistema,
    es_cliente,
    es_tecnico,
    rol_de,
)


def rol_context(request):
    if not request.user.is_authenticated:
        return {}
    rol_actual = rol_de(request.user)
    return {
        'rol_actual': rol_actual,
        'rol_display': dict(PerfilUsuario.Rol.choices).get(rol_actual, ''),
        'es_admin_jefe': es_admin_jefe(request.user),
        'es_admin_sistema': es_admin_sistema(request.user),
        'es_admin_operativo': es_admin_operativo(request.user),
        'es_tecnico_actual': es_tecnico(request.user),
        'es_cliente_actual': es_cliente(request.user),
    }
