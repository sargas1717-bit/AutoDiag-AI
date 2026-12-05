import json
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from accounts.decorators import rol_requerido
from accounts.models import PerfilUsuario
from accounts.permissions import (
    es_admin_jefe,
    es_admin_operativo,
    es_cliente,
    es_tecnico,
    puede_editar_estado,
    puede_gestionar_diagnostico_ia,
    puede_ver_diagnostico_ia,
    puede_ver_orden,
    rol_de,
)
from diagnostico_ia.services import procesar_orden, proveedor_diagnostico
from store.models import (
    Factura,
    Order as StoreOrder,
    Pago,
    Product,
    WorkshopStock,
    WorkshopTaxConfiguration,
)

from .forms import (
    AsignarMecanicoForm,
    CambioEstadoForm,
    ClienteRapidoForm,
    EditarOrdenForm,
    EvidenciaSintomaForm,
    ItemPresupuestoForm,
    MensajeOrdenForm,
    OrdenFallaForm,
    VehiculoForm,
)
from .models import (
    ESTADO_CHOICES,
    Etiqueta,
    HistorialCambioOrden,
    HojaTrabajoTaller,
    OrdenFalla,
    Vehiculo,
)
from .pdf import (
    archivar_expediente_local,
    construir_pdf,
    construir_pdf_chat_asistente,
    construir_pdf_expediente_tecnico,
    nombre_archivo_pdf,
    nombre_archivo_pdf_chat,
    nombre_archivo_pdf_expediente,
)

logger = logging.getLogger(__name__)


def _actualizar_prediagnostico(
    request,
    orden,
    mensaje_exito,
    mensaje_guardado=None,
):
    try:
        procesar_orden(orden)
    except Exception as exc:
        logger.exception('Falló el prediagnóstico de la orden %s', orden.pk)
        messages.success(
            request,
            mensaje_guardado or 'Los cambios quedaron guardados en la orden.',
        )
        messages.warning(request, f'No se pudo completar el prediagnóstico: {exc}')
    else:
        messages.success(request, mensaje_exito)


def _puede_gestionar_evidencias(user, orden):
    es_tecnico_asignado = (
        es_tecnico(user) and orden.mecanico_asignado_id == user.id
    )
    return (
        es_admin_operativo(user)
        or es_tecnico_asignado
        or orden.cliente_id == user.id
    )


@login_required
def orden_lista(request):
    ordenes = OrdenFalla.objects.select_related(
        'cliente', 'mecanico_asignado', 'vehiculo', 'taller'
    ).prefetch_related('etiquetas')
    rol = rol_de(request.user)

    if rol == PerfilUsuario.Rol.CLIENTE:
        ordenes = ordenes.filter(cliente=request.user)
    elif rol == PerfilUsuario.Rol.MECANICO:
        ordenes = ordenes.filter(mecanico_asignado=request.user)

    estado = request.GET.get('estado')
    if estado in dict(ESTADO_CHOICES):
        ordenes = ordenes.filter(estado=estado)

    busqueda = request.GET.get('q', '').strip()
    if busqueda:
        ordenes = ordenes.filter(
            Q(codigo_orden__icontains=busqueda)
            | Q(ticket__icontains=busqueda)
            | Q(vehiculo__placa__icontains=busqueda)
            | Q(vehiculo__marca__icontains=busqueda)
            | Q(vehiculo__modelo__icontains=busqueda)
            | Q(cliente__username__icontains=busqueda)
            | Q(nombre_cliente_walkin__icontains=busqueda)
        )

    vehiculo = request.GET.get('vehiculo', '').strip()
    if vehiculo:
        ordenes = ordenes.filter(
            Q(vehiculo__placa__icontains=vehiculo)
            | Q(vehiculo__marca__icontains=vehiculo)
            | Q(vehiculo__modelo__icontains=vehiculo)
        )

    mecanico = request.GET.get('mecanico', '')
    if mecanico == 'sin_asignar':
        ordenes = ordenes.filter(mecanico_asignado__isnull=True)
    elif mecanico.isdigit():
        ordenes = ordenes.filter(mecanico_asignado_id=int(mecanico))

    ordenes = list(ordenes)
    for orden in ordenes:
        orden.mensajes_no_leidos = orden.mensajes.exclude(
            autor=request.user
        ).exclude(leidos_por=request.user).count()

    return render(request, 'workshop/orden_lista.html', {
        'title': 'Órdenes',
        'ordenes': ordenes,
        'estados': ESTADO_CHOICES,
        'estado_actual': estado or '',
        'busqueda': busqueda,
        'vehiculo_actual': vehiculo,
        'mecanico_actual': mecanico,
        'mecanicos': User.objects.filter(perfil__rol=PerfilUsuario.Rol.MECANICO).order_by(
            'first_name', 'last_name', 'username'
        ),
        'es_admin_operativo': es_admin_operativo(request.user),
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR, PerfilUsuario.Rol.CLIENTE)
def orden_nueva(request):
    admin_operativo = es_admin_operativo(request.user)
    form = OrdenFallaForm(user=request.user)
    cliente_rapido_form = ClienteRapidoForm() if admin_operativo else None

    if request.method == 'POST':
        if 'crear_cliente_rapido' in request.POST:
            if not admin_operativo:
                raise PermissionDenied
            cliente_rapido_form = ClienteRapidoForm(request.POST)
            if cliente_rapido_form.is_valid():
                cliente = cliente_rapido_form.save()
                messages.success(request, f'Cliente {cliente.get_username()} creado.')
                return redirect(f"{reverse('orden_nueva')}?cliente={cliente.pk}")
        else:
            form = OrdenFallaForm(request.POST, user=request.user)
            if form.is_valid():
                orden = form.save(commit=False)
                if es_cliente(request.user):
                    orden.cliente = request.user
                orden.save()
                form.save_m2m()
                evidencia = form.save_narrativa(orden)
                if evidencia:
                    _actualizar_prediagnostico(
                        request,
                        orden,
                        'Orden creada; síntoma guardado y prediagnóstico generado.',
                    )
                else:
                    messages.success(
                        request,
                        'Orden creada. Comparte el enlace de seguimiento con el cliente.',
                    )
                return redirect(
                    f"{reverse('orden_detalle', args=[orden.pk])}#evidencias"
                )
    else:
        initial = {}
        cliente_id = request.GET.get('cliente')
        if cliente_id and admin_operativo:
            initial['cliente'] = cliente_id
        vehiculo_id = request.GET.get('vehiculo')
        if vehiculo_id:
            initial['vehiculo'] = vehiculo_id
        form = OrdenFallaForm(initial=initial, user=request.user)

    return render(request, 'workshop/orden_nueva.html', {
        'title': 'Nueva orden',
        'subtitle': 'Registra un vehículo y el síntoma del cliente.',
        'form': form,
        'cliente_rapido_form': cliente_rapido_form,
        'es_admin_operativo': admin_operativo,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR, PerfilUsuario.Rol.CLIENTE)
def vehiculo_nueva(request):
    initial = {}
    if es_cliente(request.user):
        initial['cliente'] = request.user
    form = VehiculoForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        vehiculo = form.save(commit=False)
        if es_cliente(request.user):
            vehiculo.cliente = request.user
        vehiculo.save()
        messages.success(request, f'Vehículo {vehiculo.placa} registrado.')
        return redirect(f"{reverse('orden_nueva')}?vehiculo={vehiculo.pk}")

    return render(request, 'workshop/vehiculo_nueva.html', {
        'title': 'Registrar vehículo',
        'form': form,
    })


@login_required
def decodificar_vin_api(request):
    from .vin import decodificar_vin_nhtsa

    vin = (request.GET.get('vin') or '').strip()
    try:
        datos = decodificar_vin_nhtsa(vin)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except RuntimeError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=502)
    return JsonResponse(datos)


@login_required
def api_buscar_dtc(request):
    from .obd_codes import decodificar_dtcs

    q = (request.GET.get('q') or '').strip()
    if not q:
        return JsonResponse({'ok': True, 'dtcs': []})
    return JsonResponse({'ok': True, 'dtcs': decodificar_dtcs(q)})


@login_required
@require_http_methods(['GET', 'POST'])
def api_calcular_pid_obd(request):
    from .obd_tools import calcular_pid_obd

    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8')) if request.body else {}
        except (ValueError, UnicodeDecodeError):
            payload = request.POST
    else:
        payload = request.GET

    formula = (payload.get('formula') or '').strip()
    byte_a = (payload.get('byte_a') or '').strip()
    byte_b = (payload.get('byte_b') or '').strip()
    byte_c = (payload.get('byte_c') or '').strip()
    byte_d = (payload.get('byte_d') or '').strip()
    unidad = (payload.get('unidad') or '').strip()

    try:
        datos = calcular_pid_obd(formula, byte_a, byte_b, byte_c, byte_d, unidad=unidad)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse(datos)


@login_required
def api_tutorial_youtube(request):
    from .obd_tools import buscar_tutorial_youtube

    q = (request.GET.get('q') or '').strip()
    limit_raw = request.GET.get('limit') or '4'
    limit = int(limit_raw) if str(limit_raw).isdigit() else 4
    try:
        datos = buscar_tutorial_youtube(q, limit=limit)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse(datos)


@login_required
def api_decodificar_mode03(request):
    from .obd_tools import decodificar_trama_mode03

    trama = (request.GET.get('trama') or '').strip()
    try:
        datos = decodificar_trama_mode03(trama)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse(datos)


@login_required
@require_http_methods(['POST'])
def agregar_dtc_hoja_trabajo(request, orden_id):
    """Agrega un código DTC a HojaTrabajoTaller.codigos_dtc sin sobrescribir los existentes."""
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    try:
        payload = json.loads(request.body.decode('utf-8')) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        payload = request.POST

    codigo = (payload.get('codigo') or '').strip().upper()
    if not codigo:
        return JsonResponse({'ok': False, 'error': 'Código DTC requerido.'}, status=400)

    hoja, _ = HojaTrabajoTaller.objects.get_or_create(orden=orden)
    existentes = [
        c.strip().upper()
        for c in (hoja.codigos_dtc or '').replace(';', ',').split(',')
        if c.strip()
    ]
    agregado = codigo not in existentes
    if agregado:
        existentes.append(codigo)
        hoja.codigos_dtc = ', '.join(existentes)
        hoja.actualizado_por = request.user
        hoja.save(update_fields=['codigos_dtc', 'actualizado_por', 'actualizado_en'])

    return JsonResponse({
        'ok': True,
        'codigo': codigo,
        'agregado': agregado,
        'codigos_dtc': hoja.codigos_dtc,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def consultar_nhtsa_orden(request, orden_id):
    """Consulta Recalls oficiales y quejas comunes en NHTSA y los guarda en el vehículo.

    Acepta GET (consulta desde el servidor) o POST (respaldo enviado desde el navegador
    cuando el servidor tiene proxy restringido, ej. PythonAnywhere gratuito).
    """
    orden = get_object_or_404(OrdenFalla.objects.select_related('vehiculo'), pk=orden_id)
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    import re
    from django.utils import timezone
    from .vin import (
        consultar_nhtsa_vehiculo,
        normalizar_nhtsa_vehiculo_payload,
        resumir_nhtsa_espanol,
    )

    vehiculo = orden.vehiculo
    traducir = request.GET.get('traducir') == '1'

    if request.method == 'POST':
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
        except (ValueError, UnicodeDecodeError):
            body = {}
        modelo_limpio = re.sub(r'\s+\d{4}$', '', (vehiculo.modelo or '').strip()).strip()
        datos = normalizar_nhtsa_vehiculo_payload(
            vehiculo.marca,
            modelo_limpio,
            vehiculo.anio,
            body.get('recalls_raw') or [],
            body.get('complaints_raw') or [],
        )
        vehiculo.nhtsa_cache = datos
        vehiculo.nhtsa_actualizado_en = timezone.now()
        vehiculo.save(update_fields=['nhtsa_cache', 'nhtsa_actualizado_en'])
    else:
        forzar = request.GET.get('forzar') == '1'
        if vehiculo.nhtsa_cache and not forzar:
            datos = dict(vehiculo.nhtsa_cache)
        else:
            try:
                datos = consultar_nhtsa_vehiculo(
                    vehiculo.marca,
                    vehiculo.modelo,
                    vehiculo.anio,
                )
            except ValueError as exc:
                return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
            except RuntimeError as exc:
                return JsonResponse({'ok': False, 'error': str(exc)}, status=502)
            vehiculo.nhtsa_cache = datos
            vehiculo.nhtsa_actualizado_en = timezone.now()
            vehiculo.save(update_fields=['nhtsa_cache', 'nhtsa_actualizado_en'])

    if traducir and (datos.get('recalls') or datos.get('complaints')) and not datos.get('resumen_es'):
        resumen_es = resumir_nhtsa_espanol(datos)
        if resumen_es:
            datos['resumen_es'] = resumen_es
            vehiculo.nhtsa_cache = datos
            vehiculo.save(update_fields=['nhtsa_cache'])

    return JsonResponse(datos)


@login_required
def orden_detalle(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related(
            'cliente', 'mecanico_asignado', 'vehiculo', 'taller'
        ).prefetch_related(
            'items_presupuesto', 'evidencias', 'etiquetas', 'analisis_ia',
            'mensajes__autor',
        ),
        pk=orden_id,
    )
    if not puede_ver_orden(request.user, orden):
        raise PermissionDenied

    admin_operativo = es_admin_operativo(request.user)
    tecnico_asignado = es_tecnico(request.user) and orden.mecanico_asignado_id == request.user.id
    cliente_dueno = orden.cliente_id == request.user.id
    puede_cambiar_estado = puede_editar_estado(request.user, orden)
    puede_operar = admin_operativo or tecnico_asignado
    puede_evidenciar = _puede_gestionar_evidencias(request.user, orden)
    config_distribucion = getattr(orden, 'config_distribucion', None)
    codigos_estado = [codigo for codigo, _ in ESTADO_CHOICES]
    indice_actual = codigos_estado.index(orden.estado)
    mensajes_no_leidos = orden.mensajes.exclude(
        autor=request.user
    ).exclude(leidos_por=request.user).count()
    store_orders = list(
        StoreOrder.objects.filter(repair_order=orden)
        .prefetch_related('items__product')
    )
    store_items = [
        item
        for store_order in store_orders
        for item in store_order.items.all()
    ]
    repair_products = []
    puede_proponer_repuesto = (
        (tecnico_asignado or admin_operativo)
        and orden.estado != 'ENTREGADO'
    )
    puede_agregar_repuesto_cliente = (
        cliente_dueno
        and orden.estado != 'ENTREGADO'
    )
    puede_aprobar_walkin_repuesto = admin_operativo and orden.cliente_id is None
    factura_orden = (
        Factura.objects.filter(repair_order=orden)
        .prefetch_related('pagos')
        .first()
    )
    iva_taller = (
        WorkshopTaxConfiguration.objects.filter(workshop=orden.taller)
        .values_list('iva_percentage', flat=True)
        .first()
        or Decimal('0.00')
    )
    if puede_proponer_repuesto or puede_agregar_repuesto_cliente:
        repair_products = list(
            Product.objects.filter(is_active=True)
            .select_related('category')
            .prefetch_related(
                Prefetch(
                    'workshop_stocks',
                    queryset=WorkshopStock.objects.filter(workshop=orden.taller),
                    to_attr='repair_workshop_stocks',
                )
            )
        )
        for product in repair_products:
            stocks = product.repair_workshop_stocks
            product.repair_available = stocks[0].quantity if stocks else Decimal('0.000')

    context = {
        'title': f'Orden {orden.codigo_orden}',
        'orden': orden,
        'es_admin_operativo': admin_operativo,
        'es_tecnico_asignado': tecnico_asignado,
        'es_cliente_dueno': cliente_dueno,
        'puede_cambiar_estado': puede_cambiar_estado,
        'puede_operar': puede_operar,
        'puede_evidenciar': puede_evidenciar,
        'puede_gestionar_evidencias': puede_evidenciar,
        'form_estado': CambioEstadoForm(orden=orden) if puede_cambiar_estado else None,
        'form_mecanico': AsignarMecanicoForm(instance=orden) if admin_operativo else None,
        'form_editar': EditarOrdenForm(instance=orden) if admin_operativo else None,
        'form_item': ItemPresupuestoForm() if puede_operar else None,
        'form_evidencia': EvidenciaSintomaForm() if puede_evidenciar else None,
        'es_admin': es_admin_jefe(request.user),
        'historial_cambios': (
            orden.historial_cambios.select_related('usuario').all()
            if es_admin_jefe(request.user)
            else []
        ),
        'store_items': store_items,
        'repair_products': repair_products,
        'puede_proponer_repuesto': puede_proponer_repuesto,
        'puede_agregar_repuesto_cliente': puede_agregar_repuesto_cliente,
        'puede_aprobar_walkin_repuesto': puede_aprobar_walkin_repuesto,
        'factura_orden': factura_orden,
        'iva_taller': iva_taller,
        'payment_methods': Pago.Method.choices,
        'mensaje_form': MensajeOrdenForm(),
        'mensajes': orden.mensajes.select_related('autor').all(),
        'mensajes_no_leidos': mensajes_no_leidos,
        'usuario_id': request.user.id,
        'puede_ver_diagnostico': puede_ver_diagnostico_ia(request.user, orden),
        'puede_gestionar_diagnostico': puede_gestionar_diagnostico_ia(request.user, orden),
        'puede_ver_hoja_trabajo': puede_gestionar_diagnostico_ia(request.user, orden),
        'hoja_trabajo': (
            hoja_obj := HojaTrabajoTaller.objects.filter(orden=orden).first()
            if puede_gestionar_diagnostico_ia(request.user, orden)
            else None
        ),
        'hoja_trabajo_filas': (
            (hoja_obj or HojaTrabajoTaller(orden=orden)).filas_checklist()
            if puede_gestionar_diagnostico_ia(request.user, orden)
            else []
        ),
        'hoja_chat_historial': (
            list(hoja_obj.chat_historial)
            if hoja_obj and isinstance(hoja_obj.chat_historial, list)
            else []
        ),
        'hoja_memoria_clave': hoja_obj.memoria_clave if hoja_obj else '',
        'hoja_estado_choices': HojaTrabajoTaller.ESTADO_ITEM_CHOICES,
        'nhtsa_cache': (
            orden.vehiculo.nhtsa_cache
            if (orden.vehiculo.nhtsa_cache and puede_gestionar_diagnostico_ia(request.user, orden))
            else None
        ),
        'dtc_diccionario_es': _dtc_diccionario_si_autorizado(request.user, orden),
        'obd_pid_presets': (
            __import__('workshop.obd_tools', fromlist=['OBD_PID_PRESETS']).OBD_PID_PRESETS
            if puede_gestionar_diagnostico_ia(request.user, orden)
            else []
        ),
        'ultimo_analisis': (
            orden.analisis_ia.order_by('-creado_en', '-pk').first()
            if puede_ver_diagnostico_ia(request.user, orden)
            else None
        ),
        'proveedor_diagnostico': proveedor_diagnostico(),
        'config_distribucion': config_distribucion,
        'workflow': [
            {
                'codigo': codigo,
                'etiqueta': etiqueta,
                'completado': indice <= indice_actual,
                'actual': indice == indice_actual,
            }
            for indice, (codigo, etiqueta) in enumerate(ESTADO_CHOICES)
        ],
        'total_presupuesto': sum(
            (item.subtotal for item in orden.items_presupuesto.all()), Decimal('0')
        ),
        'importe_cobrable': orden.importe_cobrable,
        'recordatorio_aprobacion': (
            _construir_recordatorio_aprobacion(request, orden, store_items, config_distribucion)
            if admin_operativo
            else None
        ),
        'telegram_deep_link': _telegram_deep_link_seguro(orden),
    }
    return render(request, 'workshop/orden_detalle.html', context)


def _telegram_deep_link_seguro(orden):
    from distribucion.services import construir_enlace_telegram_orden

    try:
        return construir_enlace_telegram_orden(orden)
    except Exception:
        return ''


def _dtc_diccionario_si_autorizado(user, orden):
    if not puede_gestionar_diagnostico_ia(user, orden):
        return {}
    from .obd_codes import DTC_ES

    return DTC_ES


def _construir_recordatorio_aprobacion(request, orden, store_items, config_distribucion):
    from distribucion.services import (
        DistribucionError,
        construir_url_whatsapp,
        obtener_telefono_whatsapp,
    )

    pendientes_manuales = [
        item for item in orden.items_presupuesto.all() if not item.aprobado_cliente
    ]
    pendientes_tienda = [
        item for item in store_items if item.approval_status == 'pendiente'
    ]
    total_pendientes = len(pendientes_manuales) + len(pendientes_tienda)
    if not total_pendientes:
        return {
            'count': 0,
            'monto': Decimal('0.00'),
            'mensaje': '',
            'whatsapp_url': '',
            'email_destino': '',
        }

    monto = sum((item.subtotal for item in pendientes_manuales), Decimal('0.00')) + sum(
        (item.line_total for item in pendientes_tienda), Decimal('0.00')
    )
    detalle_lineas = [
        f'• {item.descripcion} (x{item.cantidad}): ${item.subtotal:.2f}'
        for item in pendientes_manuales[:6]
    ] + [
        f'• {item.description_snapshot} (x{item.quantity}): ${item.line_total:.2f}'
        for item in pendientes_tienda[:6]
    ]

    if orden.cliente_id:
        enlace = request.build_absolute_uri(reverse('orden_detalle', args=[orden.pk])) + '#presupuesto'
    else:
        enlace = request.build_absolute_uri(reverse('seguimiento_publico', args=[orden.token_publico]))

    mensaje = '\n'.join([
        f'Hola {orden.cliente_efectivo}, te compartimos el presupuesto pendiente de tu *{orden.vehiculo}* ({orden.vehiculo.placa}):',
        '',
        f'📋 *Orden:* {orden.codigo_orden} · *Ticket:* {orden.ticket}',
        *detalle_lineas,
        '',
        f'💰 *Total pendiente por aprobar:* ${monto:.2f}',
        f'🔗 *Revisar y aprobar aquí:* {enlace}',
        '',
        f'{orden.taller.nombre} · SargasMech AI',
    ])

    whatsapp_url = ''
    telefono = obtener_telefono_whatsapp(orden, config_distribucion)
    if telefono:
        try:
            whatsapp_url = construir_url_whatsapp(telefono, mensaje)
        except DistribucionError:
            whatsapp_url = ''

    email_destino = ''
    if config_distribucion and config_distribucion.email_destino:
        email_destino = config_distribucion.email_destino
    elif orden.cliente_id and orden.cliente.email:
        email_destino = orden.cliente.email

    return {
        'count': total_pendientes,
        'monto': monto,
        'mensaje': mensaje,
        'whatsapp_url': whatsapp_url,
        'email_destino': email_destino,
    }


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def enviar_recordatorio_aprobacion(request, orden_id):
    from django.core.mail import EmailMultiAlternatives
    from distribucion.services import (
        get_configured_email_connection,
        get_configured_from_email,
    )

    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller', 'cliente').prefetch_related(
            'items_presupuesto',
            'store_orders__items',
        ),
        pk=orden_id,
    )
    store_items = [
        item
        for store_order in orden.store_orders.all()
        for item in store_order.items.all()
    ]
    config_distribucion = getattr(orden, 'config_distribucion', None)
    recordatorio = _construir_recordatorio_aprobacion(request, orden, store_items, config_distribucion)
    if not recordatorio['count']:
        messages.info(request, 'No hay partidas ni repuestos pendientes por aprobar en esta orden.')
        return redirect(f'{reverse("orden_detalle", args=[orden.pk])}#presupuesto')

    destino = (
        request.POST.get('email_destino', '').strip()
        or recordatorio['email_destino']
    )
    if not destino:
        messages.error(request, 'La orden no tiene un correo de cliente configurado para enviar el recordatorio.')
        return redirect(f'{reverse("orden_detalle", args=[orden.pk])}#presupuesto')

    asunto = f'Presupuesto pendiente por aprobar · {orden.codigo_orden} ({orden.vehiculo.placa})'
    cuerpo = recordatorio['mensaje'].replace('*', '')
    try:
        conn = get_configured_email_connection()
        msg = EmailMultiAlternatives(
            asunto,
            cuerpo,
            get_configured_from_email(),
            [destino],
            connection=conn,
        )
        msg.send(fail_silently=False)
    except Exception as exc:
        messages.error(request, f'No se pudo enviar el recordatorio por correo: {exc}')
    else:
        messages.success(
            request,
            f'Recordatorio de aprobación (${recordatorio["monto"]:.2f}) enviado a {destino}.',
        )
    return redirect(f'{reverse("orden_detalle", args=[orden.pk])}#presupuesto')


@login_required
@require_POST
def guardar_hoja_trabajo(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    hoja, _ = HojaTrabajoTaller.objects.get_or_create(orden=orden)
    estados_validos = {codigo for codigo, _ in HojaTrabajoTaller.ESTADO_ITEM_CHOICES}
    checklist_nuevo = {}
    for clave, _etiqueta in HojaTrabajoTaller.CHECKLIST_ITEMS:
        estado = request.POST.get(f'chk_estado_{clave}', 'PENDIENTE').strip().upper()
        if estado not in estados_validos:
            estado = 'PENDIENTE'
        nota = request.POST.get(f'chk_nota_{clave}', '').strip()[:250]
        checklist_nuevo[clave] = {'estado': estado, 'nota': nota}

    hoja.checklist = checklist_nuevo
    hoja.codigos_dtc = ', '.join(
        c.strip().upper()
        for c in request.POST.get('codigos_dtc', '').replace(';', ',').split(',')
        if c.strip()
    )[:250]
    hoja.lecturas_obd = {
        'voltaje': request.POST.get('obd_voltaje', '').strip()[:40],
        'rpm': request.POST.get('obd_rpm', '').strip()[:40],
        'temp_refrigerante': request.POST.get('obd_temp_refrigerante', '').strip()[:40],
        'fuel_trim': request.POST.get('obd_fuel_trim', '').strip()[:60],
        'mil_encendido': request.POST.get('obd_mil_encendido', '').strip()[:20],
    }
    hoja.notas_internas = request.POST.get('notas_internas', '').strip()
    hoja.actualizado_por = request.user
    hoja.save()
    messages.success(request, 'Hoja de trabajo y notas internas guardadas.')
    return redirect(f'{reverse("orden_detalle", args=[orden.pk])}#hoja-trabajo')


def _validar_acciones_checklist(raw_acciones):
    """Valida y normaliza acciones propuestas para HojaTrabajoTaller.checklist."""
    items_map = dict(HojaTrabajoTaller.CHECKLIST_ITEMS)
    estados_validos = {codigo for codigo, _ in HojaTrabajoTaller.ESTADO_ITEM_CHOICES}
    resultado = []
    vistos = set()
    if not isinstance(raw_acciones, list):
        return resultado
    for entry in raw_acciones:
        if not isinstance(entry, dict):
            continue
        clave = str(entry.get('clave') or '').strip().lower()
        if clave not in items_map or clave in vistos:
            continue
        estado = str(entry.get('estado') or 'PENDIENTE').strip().upper()
        if estado not in estados_validos:
            estado = 'PENDIENTE'
        nota = str(entry.get('nota') or '').strip()[:250]
        vistos.add(clave)
        resultado.append({
            'clave': clave,
            'etiqueta': items_map[clave],
            'estado': estado,
            'nota': nota,
        })
    return resultado


def _extraer_metadatos_asistente(texto):
    """Separa MEMORIA_CLAVE: y ACCION_CHECKLIST: del texto visible para el mecánico."""
    lineas_visibles = []
    nueva_clave = None
    acciones = []
    for linea in (texto or '').splitlines():
        limpia = linea.strip()
        upper = limpia.upper()
        if upper.startswith('MEMORIA_CLAVE:'):
            valor = limpia.split(':', 1)[1].strip()
            if valor:
                nueva_clave = valor[:450]
            continue
        if upper.startswith('ACCION_CHECKLIST:'):
            raw_json = limpia.split(':', 1)[1].strip()
            try:
                acciones = _validar_acciones_checklist(json.loads(raw_json))
            except (ValueError, TypeError):
                acciones = []
            continue
        lineas_visibles.append(linea)
    return '\n'.join(lineas_visibles).strip(), nueva_clave, acciones


def _registrar_turno_asistente(hoja, user, pregunta, respuesta_raw, modelo_label):
    from store.analytics import _clean_ai_text

    respuesta_visible, nueva_clave, acciones = _extraer_metadatos_asistente(
        _clean_ai_text(respuesta_raw)
    )
    hoja.agregar_turno_chat('user', pregunta)
    hoja.agregar_turno_chat('assistant', respuesta_visible, modelo=modelo_label)
    if nueva_clave:
        hoja.memoria_clave = nueva_clave
    hoja.actualizado_por = user
    hoja.save(update_fields=['chat_historial', 'memoria_clave', 'actualizado_por', 'actualizado_en'])
    return {
        'ok': True,
        'respuesta': respuesta_visible,
        'modelo': modelo_label,
        'memoria_clave': hoja.memoria_clave,
        'acciones_sugeridas': acciones,
    }


@login_required
@require_POST
def aplicar_acciones_hoja_trabajo(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        data = {}

    acciones = _validar_acciones_checklist(data.get('acciones') or [])
    if not acciones:
        return JsonResponse({'ok': False, 'error': 'No hay acciones válidas para aplicar.'}, status=400)

    hoja, _ = HojaTrabajoTaller.objects.get_or_create(orden=orden)
    checklist_actual = dict(hoja.checklist) if isinstance(hoja.checklist, dict) else {}
    for acc in acciones:
        checklist_actual[acc['clave']] = {
            'estado': acc['estado'],
            'nota': acc['nota'],
        }
    hoja.checklist = checklist_actual
    hoja.actualizado_por = request.user
    hoja.save(update_fields=['checklist', 'actualizado_por', 'actualizado_en'])
    return JsonResponse({
        'ok': True,
        'aplicadas': acciones,
        'checklist': hoja.checklist,
    })


@login_required
@require_POST
def asistente_mecanico_ia(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller').prefetch_related(
            'evidencias', 'analisis_ia'
        ),
        pk=orden_id,
    )
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        data = {}

    hoja, _ = HojaTrabajoTaller.objects.get_or_create(orden=orden)
    accion = (data.get('accion') or request.POST.get('accion') or '').strip().lower()
    if accion == 'limpiar':
        hoja.chat_historial = []
        if data.get('limpiar_clave'):
            hoja.memoria_clave = ''
        hoja.actualizado_por = request.user
        hoja.save(update_fields=['chat_historial', 'memoria_clave', 'actualizado_por', 'actualizado_en'])
        return JsonResponse({'ok': True, 'limpiado': True, 'memoria_clave': hoja.memoria_clave})

    pregunta = (data.get('pregunta') or request.POST.get('pregunta') or '').strip()
    if not pregunta:
        return JsonResponse({'ok': False, 'error': 'Escribe una consulta para el asistente.'}, status=400)
    modo_voz = bool(data.get('modo_voz'))

    filas = hoja.filas_checklist()
    checklist_txt = '\n'.join(
        f'- {f["etiqueta"]}: {f["estado"]}' + (f' ({f["nota"]})' if f['nota'] else '')
        for f in filas
    )
    sintomas_txt = ' | '.join(
        e.narrativa_cliente for e in orden.evidencias.all() if e.narrativa_cliente
    ) or 'Sin narrativa registrada'
    analisis = orden.analisis_ia.order_by('-creado_en', '-pk').first()
    diag_txt = (
        f'Riesgo: {analisis.get_nivel_riesgo_display()}; Causas: '
        + ', '.join(f'{c.get("causa")} ({c.get("probabilidad")}%)' for c in (analisis.causas_probables or []))
        if analisis
        else 'Sin análisis IA previo'
    )
    turnos_previos = hoja.ultimos_turnos(6)
    historial_txt = '\n'.join(
        f'{"Mecánico" if t.get("role") == "user" else "Ayudante"}: {t.get("text", "")}'
        for t in turnos_previos
    ) or 'Sin conversación previa'

    regla_voz = (
        'El mecánico está en MODO VOZ con manos ocupadas: responde en 2 a 4 frases claras y directas, fáciles de escuchar en voz alta, sin listas largas ni símbolos.'
        if modo_voz
        else 'Responde de forma práctica, breve y paso a paso.'
    )
    system_prompt = (
        'Eres un mecánico maestro ayudante en un taller automotriz. '
        f'{regla_voz} '
        'Usa texto plano limpio en español (sin asteriscos ** ni LaTeX). '
        'Si en esta respuesta se confirma un hallazgo técnico clave, medición o decisión importante para recordar en turnos futuros, '
        'agrega al final una única línea con el formato exacto: MEMORIA_CLAVE: <resumen compacto acumulado de máximo 300 caracteres>. '
        'Si además el mecánico confirmó resultados reales de inspección (no cuando solo pregunta qué revisar), '
        'agrega una última línea con JSON válido en una sola línea: '
        'ACCION_CHECKLIST: [{"clave":"frenos|fluidos|bateria|suspension|neumaticos|motor","estado":"OK|ATENCION|CRITICO|PENDIENTE","nota":"observación breve"}]. '
        'Si no hay hallazgos confirmados para actualizar el checklist, no incluyas ACCION_CHECKLIST.'
    )
    prompt = (
        f'Vehículo: {orden.vehiculo.marca} {orden.vehiculo.modelo} {orden.vehiculo.anio} '
        f'(Motor: {orden.vehiculo.motor or "N/D"}, VIN: {orden.vehiculo.vin or "N/D"}, {orden.kilometraje_ingreso} km)\n'
        f'Síntomas reportados: {sintomas_txt}\n'
        f'Escáner OBD-II: {hoja.resumen_obd_texto() or "Sin datos OBD-II"}\n'
        f'Diagnóstico previo: {diag_txt}\n'
        f'Checklist actual:\n{checklist_txt}\n'
        f'Notas internas: {(hoja.notas_internas if hoja.notas_internas else "Ninguna")}\n'
        f'Memoria clave acumulada: {hoja.memoria_clave or "Ninguna"}\n'
        f'Últimos turnos:\n{historial_txt}\n\n'
        f'Consulta actual del mecánico: {pregunta}'
    )

    from diagnostico_ia.api_pool import PoolIAError, consultar_con_pool

    try:
        texto, api_cfg = consultar_con_pool(
            modulo='asistente_mecanico',
            prompt=prompt,
            system_instruction=system_prompt,
            generation_config={'temperature': 0.3, 'maxOutputTokens': 650},
            timeout=35,
        )
    except PoolIAError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=502)

    if texto and api_cfg:
        payload = _registrar_turno_asistente(
            hoja, request.user, pregunta, texto, f'{api_cfg.nombre} ({api_cfg.modelo})'
        )
        return JsonResponse(payload)

    # Fallback a la configuración general si aún no hay API asignada al módulo asistente_mecanico
    from diagnostico_ia.services import DiagnosticoIAError, _consultar_gemini, _consultar_ollama, _proveedor_configurado
    from django.conf import settings as django_settings

    try:
        prov = _proveedor_configurado()
        if prov == 'gemini':
            raw = _consultar_gemini(f'{system_prompt}\n\n{prompt}')
            payload = _registrar_turno_asistente(
                hoja, request.user, pregunta, raw, f'Gemini ({django_settings.GEMINI_MODEL})'
            )
            return JsonResponse(payload)
        elif prov == 'ollama':
            raw = _consultar_ollama(
                f'{system_prompt}\n\n{prompt}',
                django_settings.OLLAMA_MODEL,
                django_settings.OLLAMA_BASE_URL,
                django_settings.OLLAMA_API_KEY,
            )
            payload = _registrar_turno_asistente(
                hoja, request.user, pregunta, raw, f'Ollama ({django_settings.OLLAMA_MODEL})'
            )
            return JsonResponse(payload)
    except DiagnosticoIAError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=502)

    return JsonResponse({
        'ok': False,
        'error': 'No hay una API configurada para el Ayudante de Mecánico. Configúrala en Sistema, APIs y Gmail.',
    }, status=400)


@login_required
def exportar_chat_asistente_pdf(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller', 'cliente'),
        pk=orden_id,
    )
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    hoja = HojaTrabajoTaller.objects.filter(orden=orden).first()
    pdf = construir_pdf_chat_asistente(orden, hoja)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{nombre_archivo_pdf_chat(orden)}"'
    return response


def _generar_resumen_cierre_ia(orden, user=None, forzar=False):
    """Genera y persiste el informe técnico de cierre IA para la hoja de vida de la orden."""
    hoja, _ = HojaTrabajoTaller.objects.get_or_create(orden=orden)
    if hoja.resumen_cierre_ia and not forzar:
        return hoja.resumen_cierre_ia, None

    checklist_txt = '\n'.join(
        f'- {f["etiqueta"]}: {f["estado"]}' + (f' ({f["nota"]})' if f['nota'] else '')
        for f in hoja.filas_checklist()
    )
    sintomas_txt = ' | '.join(
        e.narrativa_cliente for e in orden.evidencias.all() if e.narrativa_cliente
    ) or 'Sin narrativa registrada'
    analisis = orden.analisis_ia.order_by('-creado_en', '-pk').first()
    diag_txt = (
        f'Riesgo: {analisis.get_nivel_riesgo_display()}; Causas: '
        + ', '.join(f'{c.get("causa")} ({c.get("probabilidad")}%)' for c in (analisis.causas_probables or []))
        if analisis
        else 'Sin análisis IA previo'
    )
    partidas_txt = '\n'.join(
        f'- {p.descripcion} ({p.get_tipo_display()}, cant. {p.cantidad})'
        for p in orden.items_presupuesto.all()
    ) or 'Sin partidas de presupuesto'
    repuestos_txt = '\n'.join(
        f'- {it.description_snapshot} [SKU {it.sku_snapshot}] x{it.quantity}'
        for so in orden.store_orders.prefetch_related('items').all()
        for it in so.items.all()
    ) or 'Sin repuestos de inventario'

    system_prompt = (
        'Eres el jefe de taller redactando el Informe Técnico de Cierre para la hoja de vida interna del vehículo. '
        'Usa español claro, texto plano limpio (sin asteriscos ** ni LaTeX) y estructura en 3 bloques cortos: '
        '1) Diagnóstico confirmado, 2) Trabajos realizados y repuestos, 3) Alertas o recomendaciones para la próxima visita.'
    )
    prompt = (
        f'Orden: {orden.codigo_orden} · Vehículo: {orden.vehiculo} ({orden.vehiculo.placa}, {orden.kilometraje_ingreso} km)\n'
        f'Síntomas de ingreso: {sintomas_txt}\n'
        f'Escáner OBD-II: {hoja.resumen_obd_texto() or "Sin datos OBD-II"}\n'
        f'Pre-diagnóstico IA: {diag_txt}\n'
        f'Checklist de taller:\n{checklist_txt}\n'
        f'Notas técnicas internas: {hoja.notas_internas or "Ninguna"}\n'
        f'Memoria clave asistente: {hoja.memoria_clave or "Ninguna"}\n'
        f'Trabajos / presupuesto:\n{partidas_txt}\n'
        f'Repuestos de tienda:\n{repuestos_txt}'
    )

    from diagnostico_ia.api_pool import PoolIAError, consultar_con_pool
    from diagnostico_ia.services import (
        DiagnosticoIAError,
        _consultar_gemini,
        _consultar_ollama,
        _proveedor_configurado,
    )
    from django.conf import settings as django_settings
    from store.analytics import _clean_ai_text

    texto_final = None
    try:
        texto, api_cfg = consultar_con_pool(
            modulo='asistente_mecanico',
            prompt=prompt,
            system_instruction=system_prompt,
            generation_config={'temperature': 0.25, 'maxOutputTokens': 700},
            timeout=35,
        )
        if texto and api_cfg:
            texto_final = _clean_ai_text(texto)
    except PoolIAError as exc:
        return None, str(exc)

    if not texto_final:
        try:
            prov = _proveedor_configurado()
            if prov == 'gemini':
                texto_final = _clean_ai_text(_consultar_gemini(f'{system_prompt}\n\n{prompt}'))
            elif prov == 'ollama':
                texto_final = _clean_ai_text(
                    _consultar_ollama(
                        f'{system_prompt}\n\n{prompt}',
                        django_settings.OLLAMA_MODEL,
                        django_settings.OLLAMA_BASE_URL,
                        django_settings.OLLAMA_API_KEY,
                    )
                )
        except DiagnosticoIAError as exc:
            return None, str(exc)

    if not texto_final:
        return None, 'No hay API de IA configurada para generar el informe de cierre.'

    hoja.resumen_cierre_ia = texto_final
    if user is not None:
        hoja.actualizado_por = user
    hoja.save(update_fields=['resumen_cierre_ia', 'actualizado_por', 'actualizado_en'])
    return texto_final, None


@login_required
@require_POST
def generar_resumen_cierre(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller').prefetch_related(
            'evidencias', 'analisis_ia', 'items_presupuesto'
        ),
        pk=orden_id,
    )
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    resumen, err = _generar_resumen_cierre_ia(orden, user=request.user, forzar=True)
    if resumen:
        messages.success(request, 'Informe técnico de cierre IA indexado en la hoja de vida.')
    else:
        messages.warning(request, err or 'No se pudo generar el informe técnico de cierre.')
    return redirect(f'{reverse("orden_detalle", args=[orden.pk])}#hoja-trabajo')


def _archivar_y_enviar_expediente(orden, enviar_email=True):
    """Guarda el expediente PDF en carpeta por placa y opcionalmente lo envía al correo de archivo."""
    from django.core.mail import EmailMultiAlternatives
    from distribucion.models import ConfiguracionRemitente
    from distribucion.services import (
        get_configured_email_connection,
        get_configured_from_email,
    )

    pdf_bytes = construir_pdf_expediente_tecnico(orden)
    ruta = archivar_expediente_local(orden, pdf_bytes=pdf_bytes)

    remitente = ConfiguracionRemitente.obtener()
    destino = (
        remitente.email_archivo_taller
        or remitente.email_remitente
        or remitente.smtp_user
        or ''
    ).strip()
    if not enviar_email or not destino:
        return {
            'ruta': str(ruta),
            'enviado': False,
            'destino': destino,
            'error': None if not enviar_email else 'Sin correo de archivo configurado.',
        }

    placa = (orden.vehiculo.placa or 'SIN-PLACA').strip().upper()
    hoja = HojaTrabajoTaller.objects.filter(orden=orden).first()
    asunto = f'[HOJA-VIDA] {placa} · {orden.codigo_orden} · {orden.vehiculo}'
    resumen = (hoja.resumen_cierre_ia if hoja and hoja.resumen_cierre_ia else '') or 'Sin resumen de cierre IA.'
    cuerpo = (
        f'Expediente técnico de taller\n'
        f'Orden: {orden.codigo_orden} ({orden.get_estado_display()})\n'
        f'Vehículo: {orden.vehiculo} · Placa: {placa} · {orden.kilometraje_ingreso} km\n'
        f'Cliente: {orden.cliente_efectivo}\n'
        f'Mecánico: {orden.mecanico_asignado.get_username() if orden.mecanico_asignado else "Sin asignar"}\n\n'
        f'Resumen de cierre:\n{resumen}\n'
    )
    try:
        conn = get_configured_email_connection()
        msg = EmailMultiAlternatives(
            asunto,
            cuerpo,
            get_configured_from_email(),
            [destino],
            connection=conn,
        )
        msg.attach(nombre_archivo_pdf_expediente(orden), pdf_bytes, 'application/pdf')
        msg.send(fail_silently=False)
    except Exception as exc:
        return {'ruta': str(ruta), 'enviado': False, 'destino': destino, 'error': str(exc)}

    return {'ruta': str(ruta), 'enviado': True, 'destino': destino, 'error': None}


@login_required
@require_POST
def archivar_expediente_orden(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller', 'mecanico_asignado').prefetch_related(
            'items_presupuesto', 'evidencias', 'analisis_ia'
        ),
        pk=orden_id,
    )
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    res = _archivar_y_enviar_expediente(orden, enviar_email=True)
    if res['enviado']:
        messages.success(
            request,
            f'Expediente guardado en carpeta de placa y enviado a {res["destino"]}.',
        )
    elif res['error']:
        messages.warning(
            request,
            f'Expediente guardado localmente ({res["ruta"]}), pero no se envió el correo: {res["error"]}',
        )
    else:
        messages.success(request, f'Expediente guardado localmente en {res["ruta"]}.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
def hoja_vida_vehiculos(request):
    """Buscador y línea de tiempo histórica de órdenes por placa (solo personal del taller)."""
    if not (es_admin_operativo(request.user) or es_tecnico(request.user)):
        raise PermissionDenied

    q = (request.GET.get('q') or '').strip()
    vehiculo_id = request.GET.get('vehiculo')

    vehiculos_qs = Vehiculo.objects.select_related('cliente').order_by('placa')
    if q:
        vehiculos_qs = vehiculos_qs.filter(
            Q(placa__icontains=q)
            | Q(vin__icontains=q)
            | Q(marca__icontains=q)
            | Q(modelo__icontains=q)
            | Q(cliente__username__icontains=q)
            | Q(cliente__first_name__icontains=q)
            | Q(cliente__last_name__icontains=q)
            | Q(ordenes__hoja_trabajo__codigos_dtc__icontains=q)
        ).distinct()
    vehiculos = list(vehiculos_qs[:30])

    vehiculo_seleccionado = None
    if vehiculo_id and str(vehiculo_id).isdigit():
        vehiculo_seleccionado = Vehiculo.objects.select_related('cliente').filter(pk=int(vehiculo_id)).first()
    elif q:
        exacto = next((v for v in vehiculos if v.placa.upper() == q.upper()), None)
        vehiculo_seleccionado = exacto or (vehiculos[0] if len(vehiculos) == 1 else None)

    historial_ordenes = []
    if vehiculo_seleccionado:
        ordenes_v = (
            OrdenFalla.objects.filter(vehiculo=vehiculo_seleccionado)
            .select_related('taller', 'mecanico_asignado', 'cliente', 'hoja_trabajo')
            .prefetch_related('items_presupuesto', 'store_orders__items', 'etiquetas')
            .order_by('-creado_en', '-pk')
        )
        for o in ordenes_v:
            hoja = getattr(o, 'hoja_trabajo', None)
            repuestos = [
                it
                for so in o.store_orders.all()
                for it in so.items.all()
            ]
            historial_ordenes.append({
                'orden': o,
                'hoja': hoja,
                'filas_checklist': hoja.filas_checklist() if hoja else [],
                'repuestos': repuestos,
                'puede_abrir': puede_ver_orden(request.user, o),
            })

    return render(request, 'workshop/hoja_vida_vehiculos.html', {
        'title': 'Hoja de vida por placa',
        'q': q,
        'vehiculos': vehiculos,
        'vehiculo_seleccionado': vehiculo_seleccionado,
        'historial_ordenes': historial_ordenes,
    })


def _snapshot_orden(orden):
    return {
        'Cliente': str(orden.cliente_efectivo),
        'Teléfono walk-in': orden.telefono_cliente_walkin or '—',
        'Taller': orden.taller.nombre,
        'Kilometraje': f'{orden.kilometraje_ingreso} km',
        'Placa': orden.vehiculo.placa,
        'Marca': orden.vehiculo.marca,
        'Modelo': orden.vehiculo.modelo,
        'Año': str(orden.vehiculo.anio),
        'Motor': orden.vehiculo.motor or '—',
        'Color': orden.vehiculo.color or '—',
        'Etiquetas': ', '.join(
            sorted(orden.etiquetas.values_list('nombre', flat=True))
        ) or '—',
    }


def _registrar_cambio_orden(orden, user, accion, cambios):
    if cambios:
        HistorialCambioOrden.objects.create(
            orden=orden,
            usuario=user,
            accion=accion,
            cambios=cambios,
        )


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
def editar_orden(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related(
            'cliente', 'mecanico_asignado', 'vehiculo', 'taller'
        ).prefetch_related('etiquetas'),
        pk=orden_id,
    )

    antes = _snapshot_orden(orden) if request.method == 'POST' else None
    form = EditarOrdenForm(request.POST or None, instance=orden)
    if request.method == 'POST' and form.is_valid():
        orden = form.save()
        orden.refresh_from_db()
        despues = _snapshot_orden(orden)
        cambios = [
            {'campo': campo, 'antes': antes[campo], 'despues': despues[campo]}
            for campo in antes
            if antes[campo] != despues[campo]
        ]
        _registrar_cambio_orden(orden, request.user, 'Edición de ficha', cambios)
        messages.success(request, f'La orden {orden.codigo_orden} fue actualizada.')
        return redirect('orden_detalle', orden_id=orden.pk)

    sugeridas = [
        '#Motor',
        '#Frenos',
        '#Suspensión',
        '#Sistema eléctrico',
        '#Refrigeración',
        '#Transmisión',
        '#Urgente',
        '#Garantía',
        '#Mantención',
    ]
    etiquetas_sugeridas = Etiqueta.objects.filter(nombre__in=sugeridas).order_by('nombre')

    return render(request, 'workshop/editar_orden.html', {
        'title': f'Editar orden {orden.codigo_orden}',
        'orden': orden,
        'form': form,
        'etiquetas_sugeridas': etiquetas_sugeridas,
        'sugerencias_etiquetas': sugeridas,
    })


@login_required
def mensajes_orden(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_ver_orden(request.user, orden):
        raise PermissionDenied
    mensajes = orden.mensajes.select_related('autor').all()
    for mensaje in mensajes.exclude(autor=request.user).exclude(leidos_por=request.user):
        mensaje.leidos_por.add(request.user)
    return render(request, 'workshop/_mensajes_orden.html', {
        'mensajes': mensajes,
        'usuario_id': request.user.id,
    })


@login_required
@require_POST
def enviar_mensaje_orden(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_ver_orden(request.user, orden):
        raise PermissionDenied

    form = MensajeOrdenForm(request.POST)
    if form.is_valid():
        mensaje = form.save(commit=False)
        mensaje.orden = orden
        mensaje.autor = request.user
        mensaje.save()
        mensaje.leidos_por.add(request.user)
        messages.success(request, 'Mensaje enviado al ticket.')
    else:
        messages.error(request, 'Escribe un mensaje antes de enviarlo.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
@require_POST
def cambiar_estado(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not puede_editar_estado(request.user, orden):
        raise PermissionDenied

    estado_anterior = orden.get_estado_display()
    nuevo_estado = request.POST.get('estado', '')
    try:
        orden.cambiar_estado(nuevo_estado)
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if exc.messages else 'Transición no válida.')
    else:
        if orden.get_estado_display() != estado_anterior:
            _registrar_cambio_orden(
                orden,
                request.user,
                'Cambio de estado',
                [{'campo': 'Estado', 'antes': estado_anterior, 'despues': orden.get_estado_display()}],
            )
        if nuevo_estado == 'ENTREGADO':
            _generar_resumen_cierre_ia(orden, user=request.user, forzar=False)
            from distribucion.models import ConfiguracionRemitente

            remitente_cfg = ConfiguracionRemitente.obtener()
            _archivar_y_enviar_expediente(
                orden,
                enviar_email=remitente_cfg.archivar_auto_al_entregar,
            )
        messages.success(request, f'Estado actualizado a {orden.get_estado_display()}.')
    return redirect('orden_detalle', orden_id=orden.pk)


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def asignar_mecanico(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    mecanico_anterior = (
        orden.mecanico_asignado.get_username() if orden.mecanico_asignado_id else 'Sin asignar'
    )
    form = AsignarMecanicoForm(request.POST, instance=orden)
    if form.is_valid():
        form.save()
        mecanico_nuevo = (
            orden.mecanico_asignado.get_username() if orden.mecanico_asignado_id else 'Sin asignar'
        )
        if mecanico_nuevo != mecanico_anterior:
            _registrar_cambio_orden(
                orden,
                request.user,
                'Asignación de mecánico',
                [{'campo': 'Mecánico', 'antes': mecanico_anterior, 'despues': mecanico_nuevo}],
            )
        if orden.mecanico_asignado_id:
            messages.success(request, f'Mecánico asignado: {orden.mecanico_asignado.get_username()}.')
        else:
            messages.info(request, 'Orden sin mecánico asignado.')
    else:
        messages.error(request, 'No se pudo asignar el mecánico.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
@require_POST
def agregar_item(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    es_tecnico_asignado = es_tecnico(request.user) and orden.mecanico_asignado_id == request.user.id
    if not (es_admin_operativo(request.user) or es_tecnico_asignado):
        raise PermissionDenied

    form = ItemPresupuestoForm(request.POST)
    if form.is_valid():
        item = form.save(commit=False)
        item.orden = orden
        item.save()
        messages.success(request, 'Ítem de presupuesto agregado.')
    else:
        messages.error(request, 'Revisa los datos del ítem de presupuesto.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
@require_POST
def eliminar_item(request, orden_id, item_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    es_tecnico_asignado = es_tecnico(request.user) and orden.mecanico_asignado_id == request.user.id
    if not (es_admin_operativo(request.user) or es_tecnico_asignado):
        raise PermissionDenied

    item = get_object_or_404(orden.items_presupuesto, pk=item_id)
    item.delete()
    messages.success(request, 'Ítem de presupuesto eliminado.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
@require_POST
def aprobar_item(request, orden_id, item_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if orden.cliente_id != request.user.id:
        raise PermissionDenied

    item = get_object_or_404(orden.items_presupuesto, pk=item_id)
    item.aprobado_cliente = True
    item.save(update_fields=['aprobado_cliente'])
    messages.success(request, 'Ítem aprobado.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
@require_POST
def agregar_evidencia(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not _puede_gestionar_evidencias(request.user, orden):
        raise PermissionDenied

    form = EvidenciaSintomaForm(request.POST, request.FILES)
    if form.is_valid():
        evidencia = form.save(commit=False)
        evidencia.orden = orden
        if orden.cliente_id == request.user.id and not evidencia.nivel_riesgo:
            evidencia.nivel_riesgo = 'PRECAUCION'
        evidencia.save()
        _actualizar_prediagnostico(
            request,
            orden,
            'Evidencia guardada y prediagnóstico actualizado.',
        )
    else:
        messages.error(request, 'Revisa los datos de la evidencia.')
    return redirect(f"{reverse('orden_detalle', args=[orden.pk])}#evidencias")


@login_required
@require_http_methods(['GET', 'POST'])
def editar_evidencia(request, orden_id, evidencia_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not _puede_gestionar_evidencias(request.user, orden):
        raise PermissionDenied
    evidencia = get_object_or_404(orden.evidencias, pk=evidencia_id)

    form = EvidenciaSintomaForm(
        request.POST or None,
        request.FILES or None,
        instance=evidencia,
    )
    if request.method == 'POST':
        if form.is_valid():
            form.save()
            messages.success(
                request,
                'Evidencia actualizada. Usa “Analizar síntomas” para refrescar el prediagnóstico.',
            )
            return redirect(
                f"{reverse('orden_detalle', args=[orden.pk])}#evidencias"
            )
        messages.error(request, 'Revisa los datos de la evidencia.')

    return render(request, 'workshop/editar_evidencia.html', {
        'title': f'Editar evidencia de {orden.codigo_orden}',
        'orden': orden,
        'evidencia': evidencia,
        'form': form,
    })


@login_required
@require_POST
def eliminar_evidencia(request, orden_id, evidencia_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    if not _puede_gestionar_evidencias(request.user, orden):
        raise PermissionDenied
    evidencia = get_object_or_404(orden.evidencias, pk=evidencia_id)
    evidencia.delete()
    messages.success(
        request,
        'Evidencia eliminada. Usa “Analizar síntomas” para refrescar el prediagnóstico.',
    )
    return redirect(f"{reverse('orden_detalle', args=[orden.pk])}#evidencias")


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
def cliente_rapido(request):
    form = ClienteRapidoForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        cliente = form.save()
        messages.success(request, f'Cliente {cliente.get_username()} creado.')
        return redirect(f"{reverse('orden_nueva')}?cliente={cliente.pk}")

    return render(request, 'workshop/cliente_rapido.html', {
        'title': 'Crear cliente rápido',
        'form': form,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def regenerar_token(request, orden_id):
    orden = get_object_or_404(OrdenFalla, pk=orden_id)
    orden.regenerar_token()
    messages.success(request, 'Se generó un nuevo enlace de seguimiento.')
    return redirect('orden_detalle', orden_id=orden.pk)


@login_required
def generar_pdf(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller').prefetch_related(
            'items_presupuesto', 'etiquetas', 'evidencias', 'analisis_ia'
        ),
        pk=orden_id,
    )
    if not puede_ver_orden(request.user, orden):
        raise PermissionDenied

    items_tienda = [
        item
        for store_order in orden.store_orders.prefetch_related('items').all()
        for item in store_order.items.all()
    ]
    return render(request, 'workshop/generar_pdf.html', {
        'title': f'Reporte {orden.codigo_orden}',
        'orden': orden,
        'analisis': None,
        'items_tienda': items_tienda,
        'total_presupuesto': orden.total_presupuesto,
        'importe_cobrable': orden.importe_cobrable,
    })


@login_required
def descargar_pdf(request, orden_id):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller').prefetch_related(
            'items_presupuesto', 'evidencias', 'analisis_ia'
        ),
        pk=orden_id,
    )
    if not puede_ver_orden(request.user, orden):
        raise PermissionDenied

    pdf = construir_pdf(orden, incluir_diagnostico=False)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{nombre_archivo_pdf(orden)}"'
    )
    return response


@login_required
def descargar_expediente_tecnico_pdf(request, orden_id):
    """Descarga el PDF técnico completo (hoja de vida de la orden) para el taller."""
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller', 'mecanico_asignado').prefetch_related(
            'items_presupuesto', 'evidencias', 'analisis_ia'
        ),
        pk=orden_id,
    )
    if not puede_gestionar_diagnostico_ia(request.user, orden):
        raise PermissionDenied

    pdf = construir_pdf_expediente_tecnico(orden)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{nombre_archivo_pdf_expediente(orden)}"'
    )
    return response


def descargar_pdf_publico(request, token):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('vehiculo', 'taller').prefetch_related(
            'items_presupuesto', 'evidencias', 'analisis_ia'
        ),
        token_publico=token,
    )
    if not orden.token_vigente:
        raise Http404('Enlace de reporte expirado.')

    pdf = construir_pdf(orden)
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{nombre_archivo_pdf(orden)}"'
    )
    return response


def seguimiento_publico(request, token):
    orden = get_object_or_404(
        OrdenFalla.objects.select_related('cliente', 'mecanico_asignado').prefetch_related(
            'items_presupuesto', 'etiquetas'
        ),
        token_publico=token,
    )
    if not orden.token_vigente:
        raise Http404('Enlace de seguimiento expirado.')

    return render(request, 'workshop/seguimiento_publico.html', {
        'title': f'Seguimiento {orden.codigo_orden}',
        'orden': orden,
        'total_presupuesto': sum(
            (item.subtotal for item in orden.items_presupuesto.all()), Decimal('0')
        ),
        'importe_cobrable': orden.importe_cobrable,
        'telegram_deep_link': _telegram_deep_link_seguro(orden),
        'telegram_vinculado': bool(
            getattr(getattr(orden, 'config_distribucion', None), 'chat_telegram_id', '')
        ),
    })


@login_required
def dashboard(request):
    if es_admin_operativo(request.user):
        return redirect('dashboard_admin')
    if es_tecnico(request.user):
        return redirect('dashboard_tecnico')
    return redirect('dashboard_cliente')


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
def dashboard_admin(request):
    ordenes = OrdenFalla.objects.select_related('cliente', 'mecanico_asignado')
    compras_pendientes = (
        StoreOrder.objects.filter(
            origin=StoreOrder.Origin.CLIENT_REQUEST,
            status__in=(
                StoreOrder.Status.PENDING_APPROVAL,
                StoreOrder.Status.APPROVED,
            ),
        )
        .select_related('customer', 'workshop')
        .order_by('-created_at')
    )
    return render(request, 'dashboard/admin.html', {
        'title': 'Panel de administración',
        'total_ordenes': ordenes.count(),
        'ordenes_activas': ordenes.exclude(estado='ENTREGADO').count(),
        'ordenes_entregadas': ordenes.filter(estado='ENTREGADO').count(),
        'ordenes_sin_mecanico': ordenes.filter(mecanico_asignado__isnull=True).count(),
        'tecnicos': User.objects.filter(perfil__rol=PerfilUsuario.Rol.MECANICO).count(),
        'ordenes_recientes': ordenes[:8],
        'compras_pendientes': compras_pendientes[:8],
        'compras_pendientes_total': compras_pendientes.count(),
        'conteo_estados': [
            (dict(ESTADO_CHOICES)[codigo], ordenes.filter(estado=codigo).count())
            for codigo, _ in ESTADO_CHOICES
        ],
    })


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
def dashboard_cliente(request):
    ordenes = OrdenFalla.objects.filter(cliente=request.user).prefetch_related('items_presupuesto')
    return render(request, 'dashboard/cliente.html', {
        'title': 'Mi panel',
        'ordenes': ordenes,
        'total_ordenes': ordenes.count(),
        'ordenes_activas': ordenes.exclude(estado='ENTREGADO').count(),
        'ordenes_entregadas': ordenes.filter(estado='ENTREGADO').count(),
    })


@rol_requerido(PerfilUsuario.Rol.MECANICO)
def dashboard_tecnico(request):
    ordenes = OrdenFalla.objects.filter(mecanico_asignado=request.user).select_related('cliente')
    return render(request, 'dashboard/tecnico.html', {
        'title': 'Panel del técnico',
        'ordenes': ordenes,
        'total_ordenes': ordenes.count(),
        'ordenes_activas': ordenes.exclude(estado='ENTREGADO').count(),
        'ordenes_entregadas': ordenes.filter(estado='ENTREGADO').count(),
    })
