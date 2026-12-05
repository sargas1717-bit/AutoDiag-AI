"""Entrega de reportes PDF por Telegram y correo electrónico."""

import html
import json
import os
import time
import urllib.request
import uuid
from urllib.parse import quote

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from workshop.pdf import construir_pdf, nombre_archivo_pdf

from .models import (
    ConfiguracionDistribucion,
    ConfiguracionRemitente,
    EnvioReportes,
)


class DistribucionError(Exception):
    pass


def _multipart(fields, files):
    boundary = f'----AutoDiagReport{uuid.uuid4().hex}'
    lineas = []
    for nombre, valor in fields.items():
        lineas.extend([
            f'--{boundary}'.encode(),
            f'Content-Disposition: form-data; name="{nombre}"'.encode(),
            b'',
            str(valor).encode(),
        ])
    for nombre, (filename, contenido, content_type) in files.items():
        lineas.extend([
            f'--{boundary}'.encode(),
            f'Content-Disposition: form-data; name="{nombre}"; filename="{filename}"'.encode(),
            f'Content-Type: {content_type}'.encode(),
            b'',
            contenido,
        ])
    lineas.append(f'--{boundary}--'.encode())
    lineas.append(b'')
    return boundary, b'\r\n'.join(lineas)


def enviar_telegram(pdf, nombre_archivo, chat_id, caption='', parse_mode='HTML'):
    remitente = ConfiguracionRemitente.objects.first()
    token = (
        (remitente.telegram_bot_token if remitente and remitente.telegram_bot_token else '')
        or os.environ.get('TELEGRAM_BOT_TOKEN')
        or getattr(settings, 'TELEGRAM_BOT_TOKEN', '')
    )
    if not chat_id and remitente and remitente.telegram_chat_id:
        chat_id = remitente.telegram_chat_id
    if not token:
        raise DistribucionError('TELEGRAM_BOT_TOKEN no está configurado.')
    if not chat_id:
        raise DistribucionError('No se indicó el chat de Telegram.')

    fields = {'chat_id': chat_id, 'caption': caption}
    if parse_mode:
        fields['parse_mode'] = parse_mode

    boundary, body = _multipart(
        fields,
        {'document': (nombre_archivo, pdf, 'application/pdf')},
    )
    request = urllib.request.Request(
        f'https://api.telegram.org/bot{token}/sendDocument',
        data=body,
        method='POST',
    )
    request.add_header('Content-Type', f'multipart/form-data; boundary={boundary}')
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception as exc:
        raise DistribucionError(f'Telegram rechazó el envío: {exc}') from exc
    if not data.get('ok'):
        raise DistribucionError(data.get('description', 'Telegram devolvió un error.'))


def get_configured_email_connection():
    """Return a Django email backend connection using DB SMTP settings if configured."""
    remitente = ConfiguracionRemitente.objects.first()
    if remitente and remitente.smtp_user and remitente.smtp_password:
        return get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=remitente.smtp_host or 'smtp.gmail.com',
            port=remitente.smtp_port or 587,
            username=remitente.smtp_user,
            password=remitente.smtp_password,
            use_tls=remitente.smtp_use_tls,
            use_ssl=remitente.smtp_use_ssl,
            timeout=15,
        )
    return get_connection()


def get_configured_from_email(fallback=None):
    remitente = ConfiguracionRemitente.objects.first()
    if remitente and remitente.email_remitente:
        return remitente.email_remitente
    if remitente and remitente.smtp_user:
        return remitente.smtp_user
    return fallback or getattr(settings, 'DEFAULT_FROM_EMAIL', 'autodiag@localhost')


def enviar_email(
    pdf,
    nombre_archivo,
    destinatario,
    asunto,
    cuerpo,
    from_email=None,
    html_cuerpo=None,
):
    if not destinatario:
        raise DistribucionError('No se indicó el correo de destino.')
    connection = get_configured_email_connection()
    effective_from = get_configured_from_email(from_email)
    mensaje = EmailMultiAlternatives(
        asunto,
        cuerpo,
        from_email=effective_from,
        to=[destinatario],
        connection=connection,
    )
    if html_cuerpo:
        mensaje.attach_alternative(html_cuerpo, 'text/html')
    mensaje.attach(nombre_archivo, pdf, 'application/pdf')
    enviados = mensaje.send(fail_silently=False)
    if not enviados:
        raise DistribucionError('El servidor SMTP no aceptó el mensaje.')


def obtener_telefono_whatsapp(orden, config=None):
    if config and config.telefono_whatsapp:
        return config.telefono_whatsapp
    if orden.telefono_cliente_walkin:
        return orden.telefono_cliente_walkin
    if orden.cliente_id:
        perfil = getattr(orden.cliente, 'perfil', None)
        if perfil and perfil.telefono:
            return perfil.telefono
    return ''


def _mecanico_nombre(orden):
    if orden.mecanico_asignado:
        return (
            orden.mecanico_asignado.get_full_name()
            or orden.mecanico_asignado.get_username()
        )
    return 'Sin asignar'


def _resumen_orden(orden):
    presupuesto = orden.total_presupuesto
    aprobados = orden.items_presupuesto.filter(aprobado_cliente=True).count()
    pendientes = orden.items_presupuesto.filter(aprobado_cliente=False).count()
    return {
        'presupuesto': presupuesto,
        'aprobados': aprobados,
        'pendientes': pendientes,
        'mecanico': _mecanico_nombre(orden),
    }


def _esc(valor, quote=True):
    return html.escape(str(valor), quote=quote)


def _construir_caption_telegram(orden, resumen, enlace_seguimiento=''):
    lineas = [
        '🔧 <b>SargasMech AI · Reporte de Taller</b>',
        '━━━━━━━━━━━━━━━━━━━━',
        f'📋 <b>Orden:</b> <code>{_esc(orden.codigo_orden)}</code>',
        f'🎫 <b>Ticket:</b> <code>{_esc(orden.ticket)}</code>',
        f'🚗 <b>Vehículo:</b> {_esc(orden.vehiculo)} · Placa <code>{_esc(orden.vehiculo.placa)}</code>',
        f'📌 <b>Estado:</b> {_esc(orden.get_estado_display())}',
        f'👨‍🔧 <b>Mecánico:</b> {_esc(resumen["mecanico"])}',
        f'💰 <b>Presupuesto:</b> <code>${_esc(resumen["presupuesto"])}</code> '
        f'(Aprobados: {resumen["aprobados"]} · Pendientes: {resumen["pendientes"]})',
    ]
    if enlace_seguimiento:
        lineas.append(f'🔗 <a href="{_esc(enlace_seguimiento)}">Ver seguimiento en línea</a>')
    return '\n'.join(lineas)[:1024]


def _construir_email_html(
    orden,
    resumen,
    enlace_seguimiento='',
    enlace_pdf='',
    telefono_taller='',
):
    botones = []
    if enlace_seguimiento:
        botones.append(
            f'<a href="{_esc(enlace_seguimiento)}" '
            'style="display:inline-block;background:#f59e0b;color:#0f172a;text-decoration:none;'
            'font-weight:700;font-size:14px;padding:10px 18px;border-radius:6px;margin-right:10px;">'
            'Ver seguimiento en línea</a>'
        )
    if enlace_pdf:
        botones.append(
            f'<a href="{_esc(enlace_pdf)}" '
            'style="display:inline-block;background:#0f172a;color:#ffffff;text-decoration:none;'
            'font-weight:700;font-size:14px;padding:10px 18px;border-radius:6px;">'
            'Descargar reporte PDF</a>'
        )
    botones_html = (
        f'<div style="margin-top:20px;">{"".join(botones)}</div>'
        if botones
        else ''
    )
    filas = [
        ('Orden', f'<code>{_esc(orden.codigo_orden)}</code>'),
        ('Ticket / Seguimiento', f'<code>{_esc(orden.ticket)}</code>'),
        ('Cliente', _esc(orden.cliente_efectivo)),
        ('Vehículo', _esc(orden.vehiculo)),
        ('Placa', f'<code>{_esc(orden.vehiculo.placa)}</code>'),
        ('Estado', f'<strong>{_esc(orden.get_estado_display())}</strong>'),
        ('Mecánico', _esc(resumen['mecanico'])),
        ('Presupuesto total', f'<strong>${_esc(resumen["presupuesto"])}</strong>'),
        ('Ítems aprobados / pendientes', f'{resumen["aprobados"]} aprobados · {resumen["pendientes"]} pendientes'),
        ('Contacto del taller', _esc(telefono_taller or 'No disponible')),
    ]
    filas_html = ''.join(
        '<tr>'
        f'<td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;color:#64748b;font-size:12px;text-transform:uppercase;letter-spacing:0.04em;width:38%;">{label}</td>'
        f'<td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;color:#0f172a;font-size:14px;">{valor}</td>'
        '</tr>'
        for label, valor in filas
    )
    return (
        '<!DOCTYPE html><html lang="es"><body style="margin:0;padding:24px;background:#f1f5f9;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Helvetica,Arial,sans-serif;color:#1e293b;">'
        '<div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;overflow:hidden;'
        'border:1px solid #e2e8f0;">'
        '<div style="background:#0f172a;padding:20px 24px;border-bottom:4px solid #f59e0b;">'
        '<div style="font-size:11px;letter-spacing:0.12em;text-transform:uppercase;color:#fbbf24;font-weight:700;">'
        'SargasMech AI · Taller Mecánico</div>'
        '<h1 style="margin:6px 0 0;font-size:20px;line-height:1.3;color:#ffffff;">'
        f'Reporte de Orden {_esc(orden.codigo_orden)}</h1>'
        f'<div style="margin-top:4px;font-size:13px;color:#cbd5e1;">Ticket: {_esc(orden.ticket)}</div>'
        '</div>'
        '<div style="padding:22px 24px;">'
        '<p style="margin:0 0 16px;font-size:14px;line-height:1.55;color:#334155;">'
        'Adjunto encontrarás el informe técnico en PDF con el detalle del diagnóstico, evidencias y presupuesto.'
        '</p>'
        f'<table style="width:100%;border-collapse:collapse;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;">{filas_html}</table>'
        f'{botones_html}'
        '</div>'
        '<div style="padding:14px 24px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;">'
        'SargasMech AI · Mensaje automático del sistema de taller.'
        '</div></div></body></html>'
    )


def construir_mensaje_whatsapp(
    orden,
    enlace_seguimiento='',
    enlace_pdf='',
    telefono_taller='',
):
    resumen = _resumen_orden(orden)
    partes = [
        '🔧 *SargasMech AI · Estado de tu Orden*',
        '━━━━━━━━━━━━━━━━━━━━',
        f'📋 *Orden:* `{orden.codigo_orden}`',
        f'🎫 *Ticket / seguimiento:* `{orden.ticket}`',
        f'🚗 *Vehículo:* {orden.vehiculo}',
        f'🪪 *Placa:* `{orden.vehiculo.placa}`',
        f'📌 *Estado:* {orden.get_estado_display()}',
        f'👨‍🔧 *Mecánico:* {resumen["mecanico"]}',
        f'💰 *Presupuesto total:* `${resumen["presupuesto"]}`',
        f'✅ *Ítems aprobados:* {resumen["aprobados"]}',
        f'⏳ *Ítems pendientes:* {resumen["pendientes"]}',
    ]
    if enlace_seguimiento:
        partes.extend(['', f'🔗 *Seguimiento:* {enlace_seguimiento}'])
    if enlace_pdf:
        partes.append(f'📄 *Reporte PDF:* {enlace_pdf}')
    if telefono_taller:
        partes.append(f'📞 *Contacto del taller:* {telefono_taller}')
    partes.extend(['', '_SargasMech AI · Taller mecánico_'])
    return '\n'.join(partes)


def construir_url_whatsapp(telefono, mensaje):
    numero = ''.join(caracter for caracter in str(telefono) if caracter.isdigit())
    if not numero:
        raise DistribucionError('No se indicó un teléfono válido para WhatsApp.')
    return f'https://wa.me/{numero}?text={quote(mensaje)}'


def _registrar(orden, metodo, estado, error=''):
    return EnvioReportes.objects.create(
        orden=orden,
        metodo=metodo,
        estado=estado,
        mensaje_error=error,
    )


def _con_reintentos(orden, metodo, funcion, max_intentos=3):
    errores = []
    for intento in range(1, max_intentos + 1):
        try:
            funcion()
        except Exception as exc:
            errores.append(str(exc))
            _registrar(orden, metodo, 'Fallido', str(exc))
            if intento < max_intentos:
                time.sleep(min(0.2 * intento, 1))
        else:
            _registrar(orden, metodo, 'ENVIADO')
            return True, ''
    return False, errores[-1] if errores else 'Error desconocido'


def enviar_reporte(
    orden,
    config=None,
    max_intentos=3,
    enlace_seguimiento='',
    enlace_pdf='',
):
    """Envía el reporte según la configuración y devuelve un resumen."""
    config = config or getattr(orden, 'config_distribucion', None)
    if config is None:
        config, _ = ConfiguracionDistribucion.objects.get_or_create(orden=orden)

    if config.metodo == 'NINGUNO':
        return {
            'ok': True,
            'omitido': True,
            'mensaje': 'La orden está configurada sin envío automático. Usa la descarga local.',
            'resultados': [],
        }
    if config.metodo == 'WHATSAPP':
        return {
            'ok': False,
            'omitido': False,
            'requiere_accion': True,
            'mensaje': (
                'WhatsApp Web no envía el mensaje ni adjunta archivos automáticamente. '
                'Abre la conversación y confirma el envío del enlace seguro al PDF.'
            ),
            'resultados': [],
        }

    pdf = construir_pdf(orden)
    nombre = nombre_archivo_pdf(orden)
    asunto = f'Reporte {orden.codigo_orden} ({orden.ticket}) - {orden.vehiculo}'
    remitente = ConfiguracionRemitente.obtener()
    resumen = _resumen_orden(orden)
    cuerpo = (
        f'SargasMech AI · Reporte del Taller\n'
        f'================================\n\n'
        f'Orden: {orden.codigo_orden}\n'
        f'Ticket / seguimiento: {orden.ticket}\n'
        f'Cliente: {orden.cliente_efectivo}\n'
        f'Vehículo: {orden.vehiculo}\n'
        f'Placa: {orden.vehiculo.placa}\n'
        f'Estado: {orden.get_estado_display()}\n'
        f'Mecánico: {resumen["mecanico"]}\n'
        f'Presupuesto total: ${resumen["presupuesto"]}\n'
        f'Ítems aprobados: {resumen["aprobados"]}\n'
        f'Ítems pendientes: {resumen["pendientes"]}\n\n'
        f'Enlace de seguimiento: {enlace_seguimiento or "No disponible"}\n'
        f'Descarga del reporte PDF: {enlace_pdf or "No disponible"}\n'
        f'Contacto del taller: {remitente.telefono_whatsapp or "No disponible"}\n'
    )
    html_cuerpo = _construir_email_html(
        orden,
        resumen,
        enlace_seguimiento=enlace_seguimiento,
        enlace_pdf=enlace_pdf,
        telefono_taller=remitente.telefono_whatsapp,
    )
    caption = _construir_caption_telegram(
        orden,
        resumen,
        enlace_seguimiento=enlace_seguimiento,
    )

    resultados = []
    if config.metodo in {'TELEGRAM', 'AMBOS'}:
        ok, error = _con_reintentos(
            orden,
            'TELEGRAM',
            lambda: enviar_telegram(pdf, nombre, config.chat_telegram_id, caption),
            max_intentos,
        )
        resultados.append({'canal': 'Telegram', 'ok': ok, 'error': error})

    if config.metodo in {'EMAIL', 'AMBOS', 'WHATSAPP_EMAIL'}:
        destino = config.email_destino or (orden.cliente.email if orden.cliente_id else '')
        ok, error = _con_reintentos(
            orden,
            'EMAIL',
            lambda: enviar_email(
                pdf,
                nombre,
                destino,
                asunto,
                cuerpo,
                remitente.email_remitente or settings.DEFAULT_FROM_EMAIL,
                html_cuerpo=html_cuerpo,
            ),
            max_intentos,
        )
        resultados.append({'canal': 'Email', 'ok': ok, 'error': error})

    if config.metodo == 'WHATSAPP_EMAIL':
        resultados.append({
            'canal': 'WhatsApp Web',
            'ok': False,
            'error': 'Requiere confirmación manual; usa el botón para abrir WhatsApp Web.',
        })

    resultados_automaticos = [
        resultado for resultado in resultados
        if resultado['canal'] != 'WhatsApp Web'
    ]
    correo_enviado = any(
        resultado['canal'] == 'Email' and resultado['ok']
        for resultado in resultados
    )
    return {
        'ok': bool(resultados_automaticos)
        and all(resultado['ok'] for resultado in resultados_automaticos),
        'omitido': False,
        'requiere_accion': config.metodo == 'WHATSAPP_EMAIL',
        'correo_enviado': correo_enviado,
        'mensaje': (
            (
                'Correo enviado con el PDF adjunto; WhatsApp requiere confirmación manual.'
                if correo_enviado
                else 'No se pudo enviar el correo; WhatsApp requiere confirmación manual.'
            )
            if config.metodo == 'WHATSAPP_EMAIL'
            else 'Envío completado.' if all(r['ok'] for r in resultados)
            else 'Algún canal falló.'
        ),
        'pdf': pdf,
        'nombre_archivo': nombre,
        'resultados': resultados,
    }


def obtener_telegram_token():
    remitente = ConfiguracionRemitente.objects.first()
    return (
        (remitente.telegram_bot_token if remitente and remitente.telegram_bot_token else '')
        or os.environ.get('TELEGRAM_BOT_TOKEN')
        or getattr(settings, 'TELEGRAM_BOT_TOKEN', '')
    ).strip()


def obtener_bot_username(remitente=None):
    remitente = remitente or ConfiguracionRemitente.objects.first()
    if remitente and remitente.telegram_bot_username:
        return remitente.telegram_bot_username.strip().lstrip('@')
    token = obtener_telegram_token()
    if not token:
        return ''
    try:
        req = urllib.request.Request(f'https://api.telegram.org/bot{token}/getMe', method='GET')
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        username = ((data.get('result') or {}).get('username') or '').strip().lstrip('@')
        if username and remitente:
            remitente.telegram_bot_username = username
            remitente.save(update_fields=['telegram_bot_username'])
        return username
    except Exception:
        return ''


def construir_enlace_telegram_orden(orden):
    """Devuelve https://t.me/<bot>?start=<token_publico> si hay bot y token de orden."""
    if not orden or not orden.token_publico:
        return ''
    username = obtener_bot_username()
    if not username:
        return ''
    return f'https://t.me/{username}?start={orden.token_publico}'


TELEGRAM_CLIENTE_KEYBOARD = {
    'keyboard': [
        [{'text': '📊 Estado de mi orden'}, {'text': '💰 Presupuesto'}],
        [{'text': '📄 Recibir PDF'}, {'text': '💬 Hablar con asesor'}],
    ],
    'resize_keyboard': True,
    'is_persistent': True,
}


def enviar_mensaje_telegram_texto(chat_id, texto, reply_markup=None):
    token = obtener_telegram_token()
    if not token or not chat_id or not texto:
        return False
    body = {'chat_id': str(chat_id), 'text': str(texto)}
    if reply_markup is not None:
        body['reply_markup'] = reply_markup
    payload = json.dumps(body).encode('utf-8')
    req = urllib.request.Request(
        f'https://api.telegram.org/bot{token}/sendMessage',
        data=payload,
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        return bool(data.get('ok'))
    except Exception:
        return False


def _responder_comando_cliente_telegram(orden, chat_id, text):
    """Atiende los botones persistentes del menú de Telegram para el cliente."""
    cmd = text.strip().lower()
    if cmd in ('📊 estado de mi orden', '/estado'):
        mecanico = _mecanico_nombre(orden)
        msg = (
            f'📊 Orden {orden.codigo_orden}\n'
            f'Vehículo: {orden.vehiculo} ({orden.vehiculo.placa})\n'
            f'Estado actual: {orden.get_estado_display()}\n'
            f'Mecánico: {mecanico}\n'
            f'Última actualización: {orden.actualizado_en:%d/%m/%Y %H:%M}'
        )
        enviar_mensaje_telegram_texto(chat_id, msg, reply_markup=TELEGRAM_CLIENTE_KEYBOARD)
        return {'procesado': True, 'comando': 'estado', 'orden': orden.codigo_orden}

    if cmd in ('💰 presupuesto', '/presupuesto'):
        items = list(orden.items_presupuesto.all())
        if items:
            lineas = '\n'.join(
                f'- {it.descripcion} (x{it.cantidad}): ${it.subtotal:.2f} '
                f'[{"Aprobado" if it.aprobado_cliente else "Pendiente"}]'
                for it in items
            )
            msg = (
                f'💰 Presupuesto · {orden.codigo_orden}\n'
                f'{lineas}\n\n'
                f'Total estimado: ${orden.total_presupuesto:.2f}\n'
                f'Importe aprobado: ${orden.importe_cobrable:.2f}'
            )
        else:
            msg = f'💰 Orden {orden.codigo_orden}: el presupuesto todavía está en elaboración.'
        enviar_mensaje_telegram_texto(chat_id, msg, reply_markup=TELEGRAM_CLIENTE_KEYBOARD)
        return {'procesado': True, 'comando': 'presupuesto', 'orden': orden.codigo_orden}

    if cmd in ('📄 recibir pdf', '/pdf'):
        try:
            pdf = construir_pdf(orden, incluir_diagnostico=False)
            enviar_telegram(
                pdf,
                nombre_archivo_pdf(orden),
                chat_id,
                caption=f'📄 Reporte de tu orden {orden.codigo_orden} ({orden.vehiculo.placa})',
            )
            return {'procesado': True, 'comando': 'pdf', 'orden': orden.codigo_orden}
        except Exception as exc:
            enviar_mensaje_telegram_texto(
                chat_id,
                f'No se pudo enviar el PDF en este momento ({exc}).',
                reply_markup=TELEGRAM_CLIENTE_KEYBOARD,
            )
            return {'procesado': True, 'comando': 'pdf_error', 'orden': orden.codigo_orden}

    if cmd in ('💬 hablar con asesor', '/asesor'):
        enviar_mensaje_telegram_texto(
            chat_id,
            '💬 Escribe tu mensaje aquí abajo y se lo enviaremos de inmediato al asesor del taller.',
            reply_markup=TELEGRAM_CLIENTE_KEYBOARD,
        )
        return {'procesado': True, 'comando': 'asesor', 'orden': orden.codigo_orden}

    return None


def procesar_update_telegram(update):
    """Procesa un update entrante de Telegram (/start <token> o mensaje del cliente)."""
    from workshop.models import OrdenFalla

    message = update.get('message') or update.get('edited_message') or {}
    chat = message.get('chat') or {}
    chat_id = str(chat.get('id') or '').strip()
    text = (message.get('text') or '').strip()
    if not chat_id or not text:
        return {'procesado': False}

    # Menú rápido para el chat del ADMIN_SISTEMA / taller
    remitente_admin = ConfiguracionRemitente.objects.first()
    if remitente_admin and remitente_admin.telegram_chat_id and str(remitente_admin.telegram_chat_id) == chat_id:
        cmd_admin = text.strip().lower()
        if cmd_admin in ('/menu', '/admin') or cmd_admin == '/start':
            from accounts.healthcheck import TELEGRAM_ADMIN_KEYBOARD

            enviar_mensaje_telegram_texto(
                chat_id,
                '🛠️ Menú de administración SargasMech AI activo. Elige una opción abajo:',
                reply_markup=TELEGRAM_ADMIN_KEYBOARD,
            )
            return {'procesado': True, 'comando_admin': 'menu'}
        if cmd_admin in ('🩺 salud del sistema', '/salud'):
            from accounts.healthcheck import TELEGRAM_ADMIN_KEYBOARD, diagnosticar_salud_sistema

            diag = diagnosticar_salud_sistema()
            enviar_mensaje_telegram_texto(chat_id, diag['resumen_texto'], reply_markup=TELEGRAM_ADMIN_KEYBOARD)
            return {'procesado': True, 'comando_admin': 'salud'}
        if cmd_admin in ('📦 stock bajo', '/stock'):
            from django.utils import timezone
            from accounts.healthcheck import TELEGRAM_ADMIN_KEYBOARD
            from store.analytics import build_business_summary

            resumen = build_business_summary(target_date=timezone.localdate())
            bajos = resumen['low_stock_items'][:12]
            if bajos:
                lineas = '\n'.join(f'- {b.product.name}: {b.quantity} u.' for b in bajos)
                msg_stock = f'📦 Productos con stock bajo ({len(resumen["low_stock_items"])}):\n{lineas}'
            else:
                msg_stock = '📦 Todo el inventario está por encima del mínimo.'
            enviar_mensaje_telegram_texto(chat_id, msg_stock, reply_markup=TELEGRAM_ADMIN_KEYBOARD)
            return {'procesado': True, 'comando_admin': 'stock'}
        if cmd_admin in ('💵 caja hoy', '/caja'):
            from django.utils import timezone
            from accounts.healthcheck import TELEGRAM_ADMIN_KEYBOARD
            from store.analytics import build_business_summary

            resumen = build_business_summary(target_date=timezone.localdate())
            msg_caja = (
                f'💵 Cierre parcial de hoy ({resumen["target_date"]:%d/%m/%Y}):\n'
                f'Total cobrado: ${resumen["total_dia"]:.2f} USD ({resumen["total_dia_bs"]:.2f} Bs)\n'
                f'Pagos registrados: {resumen["pagos_count"]}'
            )
            enviar_mensaje_telegram_texto(chat_id, msg_caja, reply_markup=TELEGRAM_ADMIN_KEYBOARD)
            return {'procesado': True, 'comando_admin': 'caja'}

    if text.startswith('/start'):
        partes = text.split(maxsplit=1)
        token_orden = partes[1].strip() if len(partes) > 1 else ''
        if not token_orden:
            enviar_mensaje_telegram_texto(
                chat_id,
                'Hola. Abre el enlace desde tu orden de taller para vincular tus notificaciones.',
            )
            return {'procesado': True, 'vinculado': False}

        orden = OrdenFalla.objects.select_related('cliente', 'vehiculo').filter(
            token_publico=token_orden
        ).first()
        if not orden:
            enviar_mensaje_telegram_texto(
                chat_id,
                'No encontramos esa orden. Solicita un enlace actualizado al taller.',
            )
            return {'procesado': True, 'vinculado': False}

        config, _ = ConfiguracionDistribucion.objects.get_or_create(orden=orden)
        config.chat_telegram_id = chat_id
        config.save(update_fields=['chat_telegram_id', 'actualizado_en'])

        if orden.cliente_id:
            perfil = getattr(orden.cliente, 'perfil', None)
            if perfil and perfil.telegram_chat_id != chat_id:
                perfil.telegram_chat_id = chat_id
                perfil.save(update_fields=['telegram_chat_id'])

        enviar_mensaje_telegram_texto(
            chat_id,
            f'✅ ¡Listo! Vinculamos tu Telegram a la orden {orden.codigo_orden} ({orden.vehiculo}). '
            'Usa los botones de abajo para consultar estado, presupuesto o descargar tu PDF.',
            reply_markup=TELEGRAM_CLIENTE_KEYBOARD,
        )
        return {'procesado': True, 'vinculado': True, 'orden': orden.codigo_orden, 'chat_id': chat_id}

    # Mensaje regular del cliente ya vinculado
    orden = (
        OrdenFalla.objects.select_related('vehiculo', 'cliente', 'mecanico_asignado')
        .prefetch_related('items_presupuesto')
        .filter(config_distribucion__chat_telegram_id=chat_id)
        .order_by('-creado_en', '-pk')
        .first()
    )
    if not orden:
        if text.strip().lower() in (
            '📊 estado de mi orden',
            '💰 presupuesto',
            '📄 recibir pdf',
            '💬 hablar con asesor',
            '/estado',
            '/presupuesto',
            '/pdf',
            '/asesor',
        ):
            enviar_mensaje_telegram_texto(
                chat_id,
                'ℹ️ Este chat aún no está vinculado a ninguna orden. Abre el enlace "Vincular mi Telegram" desde tu orden.',
            )
            return {'procesado': True, 'sin_orden': True}
        return {'procesado': False}

    cmd_res = _responder_comando_cliente_telegram(orden, chat_id, text)
    if cmd_res is not None:
        return cmd_res

    clasif = _clasificar_intencion_local(text)
    remitente = ConfiguracionRemitente.objects.first()
    if remitente and remitente.telegram_chat_id and str(remitente.telegram_chat_id) != chat_id:
        etiqueta = f' [{clasif["intencion"]} · Urgencia {clasif["urgencia"]}]'
        enviar_mensaje_telegram_texto(
            remitente.telegram_chat_id,
            f'📩 Mensaje de cliente por Telegram ({orden.codigo_orden} · {orden.vehiculo.placa}){etiqueta}:\n{text}',
        )
    enviar_mensaje_telegram_texto(
        chat_id,
        '✅ Recibimos tu mensaje y ya lo enviamos al asesor del taller.',
        reply_markup=TELEGRAM_CLIENTE_KEYBOARD,
    )
    return {'procesado': True, 'orden': orden.codigo_orden, 'clasificacion': clasif}


def _clasificar_intencion_local(texto):
    """Clasificador rápido sin IA externa para mensajes de clientes por Telegram."""
    t = (texto or '').lower()
    if any(k in t for k in ('aprueb', 'autoriz', 'acept', 'procedan', 'háganlo', 'haganlo', 'dale')):
        return {'intencion': 'APROBAR_PRESUPUESTO', 'urgencia': 'ALTA'}
    if any(k in t for k in ('urgente', 'hoy', 'reclam', 'queja', 'mal', 'falla', 'rechaz', 'no sirve')):
        return {'intencion': 'RECHAZAR_O_QUEJA', 'urgencia': 'ALTA'}
    if any(k in t for k in ('como va', 'cómo va', 'estado', 'listo', 'termin')):
        return {'intencion': 'CONSULTA_ESTADO', 'urgencia': 'MEDIA'}
    if any(k in t for k in ('retir', 'buscar', 'paso', 'hora', 'cita')):
        return {'intencion': 'CITA_RETIRO', 'urgencia': 'MEDIA'}
    return {'intencion': 'MENSAJE_CLIENTE', 'urgencia': 'BAJA'}


def sincronizar_vinculaciones_telegram():
    """Consulta getUpdates de Telegram (útil en local) y vincula /start pendientes."""
    token = obtener_telegram_token()
    if not token:
        raise DistribucionError('No hay token de bot Telegram configurado.')

    req = urllib.request.Request(f'https://api.telegram.org/bot{token}/getUpdates', method='GET')
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception as exc:
        raise DistribucionError(f'No se pudo consultar Telegram: {exc}') from exc

    vinculados = 0
    for upd in data.get('result') or []:
        res = procesar_update_telegram(upd)
        if res.get('vinculado'):
            vinculados += 1
    return vinculados
