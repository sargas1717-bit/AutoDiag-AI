from django.urls import path

from . import views

urlpatterns = [
    path('vehiculo/nuevo/', views.vehiculo_nueva, name='vehiculo_nueva'),
    path('vehiculo/decodificar-vin/', views.decodificar_vin_api, name='decodificar_vin_api'),
    path('api/dtc/', views.api_buscar_dtc, name='api_buscar_dtc'),
    path('api/obd-calc/', views.api_calcular_pid_obd, name='api_calcular_pid_obd'),
    path('api/obd-mode03/', views.api_decodificar_mode03, name='api_decodificar_mode03'),
    path('api/youtube-tutorial/', views.api_tutorial_youtube, name='api_tutorial_youtube'),
    path('orden/nueva/', views.orden_nueva, name='orden_nueva'),
    path('orden/<int:orden_id>/editar/', views.editar_orden, name='editar_orden'),
    path('orden/lista/', views.orden_lista, name='orden_lista'),
    path('orden/<int:orden_id>/', views.orden_detalle, name='orden_detalle'),
    path('orden/<int:orden_id>/estado/', views.cambiar_estado, name='cambiar_estado'),
    path('orden/<int:orden_id>/mecanico/', views.asignar_mecanico, name='asignar_mecanico'),
    path('orden/<int:orden_id>/item/', views.agregar_item, name='agregar_item'),
    path(
        'orden/<int:orden_id>/item/<int:item_id>/eliminar/',
        views.eliminar_item,
        name='eliminar_item',
    ),
    path(
        'orden/<int:orden_id>/item/<int:item_id>/aprobar/',
        views.aprobar_item,
        name='aprobar_item',
    ),
    path('orden/<int:orden_id>/evidencia/', views.agregar_evidencia, name='agregar_evidencia'),
    path(
        'orden/<int:orden_id>/evidencia/<int:evidencia_id>/editar/',
        views.editar_evidencia,
        name='editar_evidencia',
    ),
    path(
        'orden/<int:orden_id>/evidencia/<int:evidencia_id>/eliminar/',
        views.eliminar_evidencia,
        name='eliminar_evidencia',
    ),
    path('orden/<int:orden_id>/mensajes/', views.mensajes_orden, name='mensajes_orden'),
    path('orden/<int:orden_id>/mensajes/enviar/', views.enviar_mensaje_orden, name='enviar_mensaje_orden'),
    path('orden/<int:orden_id>/token/', views.regenerar_token, name='regenerar_token'),
    path(
        'orden/<int:orden_id>/recordatorio-aprobacion/',
        views.enviar_recordatorio_aprobacion,
        name='enviar_recordatorio_aprobacion',
    ),
    path(
        'orden/<int:orden_id>/hoja-trabajo/',
        views.guardar_hoja_trabajo,
        name='guardar_hoja_trabajo',
    ),
    path(
        'orden/<int:orden_id>/hoja-trabajo/aplicar-ia/',
        views.aplicar_acciones_hoja_trabajo,
        name='aplicar_acciones_hoja_trabajo',
    ),
    path(
        'orden/<int:orden_id>/hoja-trabajo/agregar-dtc/',
        views.agregar_dtc_hoja_trabajo,
        name='agregar_dtc_hoja_trabajo',
    ),
    path(
        'orden/<int:orden_id>/nhtsa/',
        views.consultar_nhtsa_orden,
        name='consultar_nhtsa_orden',
    ),
    path(
        'orden/<int:orden_id>/asistente-ia/',
        views.asistente_mecanico_ia,
        name='asistente_mecanico_ia',
    ),
    path(
        'orden/<int:orden_id>/asistente-ia/pdf/',
        views.exportar_chat_asistente_pdf,
        name='exportar_chat_asistente_pdf',
    ),
    path(
        'orden/<int:orden_id>/resumen-cierre/',
        views.generar_resumen_cierre,
        name='generar_resumen_cierre',
    ),
    path(
        'orden/<int:orden_id>/archivar-expediente/',
        views.archivar_expediente_orden,
        name='archivar_expediente_orden',
    ),
    path(
        'vehiculos/historial/',
        views.hoja_vida_vehiculos,
        name='hoja_vida_vehiculos',
    ),
    path('pdf/<int:orden_id>/', views.generar_pdf, name='generar_pdf'),
    path('pdf/<int:orden_id>/descargar/', views.descargar_pdf, name='descargar_pdf'),
    path('pdf/<int:orden_id>/expediente/', views.descargar_expediente_tecnico_pdf, name='descargar_expediente_tecnico_pdf'),
]
