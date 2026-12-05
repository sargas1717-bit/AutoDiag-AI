"""Chequeo diario de salud del sistema y bot de averías para ADMIN_SISTEMA."""

import json
import urllib.request

from django.contrib.auth.models import User
from django.core.mail import EmailMultiAlternatives
from django.db import connection
from django.utils import timezone

from diagnostico_ia.api_pool import metricas_consumo_api
from diagnostico_ia.models import ConfiguracionAPIIA
from distribucion.models import ConfiguracionRemitente
from distribucion.services import (
    enviar_mensaje_telegram_texto,
    get_configured_email_connection,
    get_configured_from_email,
    obtener_telegram_token,
)

TELEGRAM_ADMIN_KEYBOARD = {
    'keyboard': [
        [{'text': '🩺 Salud del sistema'}, {'text': '📦 Stock bajo'}],
        [{'text': '💵 Caja hoy'}],
    ],
    'resize_keyboard': True,
    'is_persistent': True,
}


def diagnosticar_salud_sistema():
    """Ejecuta pruebas rápidas de BD, SMTP, Telegram, APIs IA y stock."""
    checks = []
    averias = []
    ahora = timezone.localtime()

    # 1. Base de datos
    try:
        connection.ensure_connection()
        total_users = User.objects.count()
        checks.append(f'BD: OK ({total_users} usuarios)')
    except Exception as exc:
        checks.append(f'BD: ERROR ({exc})')
        averias.append(f'Base de datos: {exc}')

    # 2. SMTP
    remitente = ConfiguracionRemitente.obtener()
    if remitente.smtp_user or remitente.email_remitente:
        try:
            conn = get_configured_email_connection()
            conn.open()
            conn.close()
            checks.append('SMTP: OK')
        except Exception as exc:
            checks.append(f'SMTP: ERROR ({exc})')
            averias.append(f'SMTP: {exc}')
    else:
        checks.append('SMTP: Sin configurar')

    # 3. Telegram Bot
    token = obtener_telegram_token()
    if token:
        try:
            req = urllib.request.Request(f'https://api.telegram.org/bot{token}/getMe', method='GET')
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            if data.get('ok'):
                bot_user = (data.get('result') or {}).get('username', 'Bot')
                checks.append(f'Telegram: OK (@{bot_user})')
            else:
                checks.append('Telegram: ERROR')
                averias.append('Telegram getMe devolvió ok=false')
        except Exception as exc:
            checks.append(f'Telegram: ERROR ({exc})')
            averias.append(f'Telegram: {exc}')
    else:
        checks.append('Telegram: Sin token')

    # 4. Pool de APIs IA
    apis_activas = list(ConfiguracionAPIIA.objects.filter(activa=True))
    apis_ok = 0
    apis_alerta = []
    for api_cfg in apis_activas:
        met = metricas_consumo_api(api_cfg, ahora=ahora)
        if api_cfg.limite_rpd and met['rpd'] >= api_cfg.limite_rpd:
            apis_alerta.append(f'{api_cfg.nombre} al 100% RPD ({met["rpd"]}/{api_cfg.limite_rpd})')
        elif api_cfg.ultimo_error:
            apis_alerta.append(f'{api_cfg.nombre} con último error: {api_cfg.ultimo_error[:60]}')
        else:
            apis_ok += 1

    if apis_activas:
        checks.append(f'IA: {apis_ok}/{len(apis_activas)} APIs listas')
        if apis_alerta:
            averias.extend(apis_alerta)
    else:
        checks.append('IA: Sin APIs en pool')

    # 5. Stock bajo (informativo)
    try:
        from store.analytics import build_business_summary

        bajos = build_business_summary(target_date=ahora.date())['low_stock_items']
        checks.append(f'Stock bajo: {len(bajos)} producto(s)')
    except Exception:
        pass

    todo_ok = len(averias) == 0
    encabezado = (
        f'✅ SargasMech AI · Chequeo {ahora:%d/%m/%Y %H:%M} — TODO EN ORDEN'
        if todo_ok
        else f'🚨 SargasMech AI · ALERTA DE AVERÍA ({ahora:%d/%m/%Y %H:%M})'
    )
    cuerpo = encabezado + '\n' + '\n'.join(f'• {c}' for c in checks)
    if averias:
        cuerpo += '\n\nDetalle de averías:\n' + '\n'.join(f'⚠️ {a}' for a in averias)

    return {
        'todo_ok': todo_ok,
        'checks': checks,
        'averias': averias,
        'resumen_texto': cuerpo,
    }


def enviar_chequeo_diario(forzar=False):
    """Evalúa si toca enviar el chequeo diario según la hora configurada y lo despacha."""
    remitente = ConfiguracionRemitente.obtener()
    ahora = timezone.localtime()

    if not forzar:
        if not remitente.chequeo_diario_activo:
            return {'enviado': False, 'omitido': True, 'motivo': 'Chequeo diario desactivado.'}
        if remitente.chequeo_diario_ultimo_envio == ahora.date():
            return {'enviado': False, 'omitido': True, 'motivo': 'Ya se envió el chequeo de hoy.'}
        if remitente.chequeo_diario_hora and ahora.time() < remitente.chequeo_diario_hora:
            return {
                'enviado': False,
                'omitido': True,
                'motivo': f'Aún no es la hora programada ({remitente.chequeo_diario_hora:%H:%M}).',
            }

    diag = diagnosticar_salud_sistema()
    tg_enviado = False
    email_enviado = False

    if remitente.telegram_chat_id:
        tg_enviado = enviar_mensaje_telegram_texto(
            remitente.telegram_chat_id,
            diag['resumen_texto'],
            reply_markup=TELEGRAM_ADMIN_KEYBOARD,
        )

    # Enviar correo de respaldo si falló Telegram o si hay avería y existe correo de soporte
    if remitente.email_soporte_alertas and (not tg_enviado or not diag['todo_ok']):
        try:
            conn = get_configured_email_connection()
            asunto = (
                f'[SargasMech AI] Chequeo diario OK ({ahora:%d/%m/%Y})'
                if diag['todo_ok']
                else f'[SargasMech AI] ALERTA DE AVERÍA ({ahora:%d/%m/%Y})'
            )
            msg = EmailMultiAlternatives(
                asunto,
                diag['resumen_texto'],
                get_configured_from_email(),
                [remitente.email_soporte_alertas],
                connection=conn,
            )
            msg.send(fail_silently=False)
            email_enviado = True
        except Exception:
            email_enviado = False

    if tg_enviado or email_enviado:
        remitente.chequeo_diario_ultimo_envio = ahora.date()
        remitente.save(update_fields=['chequeo_diario_ultimo_envio'])

    return {
        'enviado': tg_enviado or email_enviado,
        'omitido': False,
        'tg_enviado': tg_enviado,
        'email_enviado': email_enviado,
        'todo_ok': diag['todo_ok'],
        'resumen_texto': diag['resumen_texto'],
    }
