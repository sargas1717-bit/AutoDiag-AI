import json
import os
import time
import urllib.request
from datetime import timedelta

import yaml
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import forms as auth_forms
from django.contrib.auth import views as auth_views
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import redirect, render
from django.template import loader
from django.utils import timezone

from distribucion.models import ConfiguracionRemitente
from distribucion.services import (
    get_configured_email_connection,
    get_configured_from_email,
)

from .decorators import rol_requerido
from .models import PerfilUsuario, RegistroUsoHorario


def _ia_yaml_path():
    local_path = settings.BASE_DIR / 'config' / 'diagnostico_ia.yaml'
    if local_path.exists():
        return local_path
    return settings.BASE_DIR / 'config' / 'diagnostico_ia.example.yaml'


def _load_ia_config():
    path = _ia_yaml_path()
    with path.open(encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    return data


def _save_ia_config(data):
    target = settings.BASE_DIR / 'config' / 'diagnostico_ia.yaml'
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('w', encoding='utf-8') as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

    # Refresh in-memory settings immediately
    settings.DIAGNOSTICO_IA_PROVIDER = str(data.get('provider', 'ollama')).strip().lower()
    ollama = data.get('ollama', {}) or {}
    gemini = data.get('gemini', {}) or {}
    openai = data.get('openai', {}) or {}
    settings.OLLAMA_CLOUD_ENABLED = bool(ollama.get('cloud_enabled', False))
    settings.OLLAMA_LOCAL_ENABLED = bool(ollama.get('local_enabled', True))
    settings.OLLAMA_BASE_URL = str(ollama.get('base_url', 'https://ollama.com')).rstrip('/')
    settings.OLLAMA_LOCAL_BASE_URL = str(ollama.get('local_base_url', 'http://127.0.0.1:11434')).rstrip('/')
    settings.OLLAMA_API_KEY = str(ollama.get('api_key', '')).strip()
    settings.GEMINI_API_KEY = str(gemini.get('api_key', '')).strip()
    settings.GEMINI_MODEL = str(gemini.get('model', 'gemini-3-flash-preview')).strip()
    settings.OPENAI_API_KEY = str(openai.get('api_key', '')).strip()


@rol_requerido(PerfilUsuario.Rol.ADMIN_SISTEMA)
def configurar_sistema(request):
    remitente = ConfiguracionRemitente.obtener()
    ia_config = _load_ia_config()

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()

        if action == 'save_smtp':
            remitente.email_remitente = request.POST.get('email_remitente', '').strip()
            remitente.email_archivo_taller = request.POST.get('email_archivo_taller', '').strip()
            remitente.archivar_auto_al_entregar = request.POST.get('archivar_auto_al_entregar') == 'on'
            remitente.smtp_host = request.POST.get('smtp_host', 'smtp.gmail.com').strip() or 'smtp.gmail.com'
            try:
                remitente.smtp_port = int(request.POST.get('smtp_port', '587'))
            except ValueError:
                remitente.smtp_port = 587
            remitente.smtp_user = request.POST.get('smtp_user', '').strip()
            new_smtp_pw = request.POST.get('smtp_password', '').strip()
            if new_smtp_pw:
                remitente.smtp_password = new_smtp_pw
            remitente.smtp_use_tls = request.POST.get('smtp_use_tls') == 'on'
            remitente.smtp_use_ssl = request.POST.get('smtp_use_ssl') == 'on'
            new_tg_token = request.POST.get('telegram_bot_token', '').strip()
            if new_tg_token:
                remitente.telegram_bot_token = new_tg_token
            remitente.telegram_bot_username = (
                request.POST.get('telegram_bot_username', '').strip().lstrip('@')
            )
            remitente.telegram_chat_id = request.POST.get('telegram_chat_id', '').strip()
            remitente.save()
            messages.success(request, 'Configuración de Gmail SMTP y Telegram guardada.')
            return redirect('configurar_sistema')

        if action == 'save_healthcheck_cfg':
            from datetime import time as dt_time

            remitente.chequeo_diario_activo = request.POST.get('chequeo_diario_activo') == 'on'
            hora_raw = request.POST.get('chequeo_diario_hora', '07:30').strip()
            try:
                hh, mm = [int(x) for x in hora_raw.split(':')[:2]]
                remitente.chequeo_diario_hora = dt_time(hh, mm)
            except (ValueError, TypeError):
                remitente.chequeo_diario_hora = dt_time(7, 30)
            remitente.email_soporte_alertas = request.POST.get('email_soporte_alertas', '').strip()
            remitente.save(update_fields=[
                'chequeo_diario_activo',
                'chequeo_diario_hora',
                'email_soporte_alertas',
                'actualizado_en',
            ])
            messages.success(
                request,
                f'Horario del bot de averías guardado ({remitente.chequeo_diario_hora:%H:%M}).',
            )
            return redirect('configurar_sistema')

        if action == 'run_healthcheck_now':
            from .healthcheck import enviar_chequeo_diario

            res = enviar_chequeo_diario(forzar=True)
            if res.get('enviado'):
                messages.success(
                    request,
                    f'Chequeo ejecutado y enviado (Telegram={res["tg_enviado"]}, Correo={res["email_enviado"]}).',
                )
            else:
                messages.warning(
                    request,
                    'Chequeo ejecutado, pero no se pudo enviar (verifica Chat ID de Telegram o correo de soporte).',
                )
            return redirect('configurar_sistema')

        if action == 'test_smtp':
            destino = (
                request.POST.get('test_email', '').strip()
                or (request.user.email or '').strip()
                or (remitente.email_remitente or '').strip()
            )
            try:
                conn = get_configured_email_connection()
                if destino:
                    msg = EmailMultiAlternatives(
                        'SargasMech AI · Prueba de correo SMTP',
                        'Esta es una prueba de envío SMTP desde Sistema, APIs y Gmail. Todo funciona correctamente.',
                        get_configured_from_email(),
                        [destino],
                        connection=conn,
                    )
                    msg.send(fail_silently=False)
                else:
                    conn.open()
                    conn.close()
            except Exception as exc:
                messages.error(request, f'Falló la prueba SMTP: {exc}')
            else:
                if destino:
                    messages.success(request, f'Correo de prueba enviado correctamente a {destino}.')
                else:
                    messages.success(request, 'Conexión SMTP verificada correctamente (indica un correo destino para probar envío real).')
            return redirect('configurar_sistema')

        if action == 'test_telegram':
            token = (
                (remitente.telegram_bot_token or '').strip()
                or os.environ.get('TELEGRAM_BOT_TOKEN', '')
                or getattr(settings, 'TELEGRAM_BOT_TOKEN', '')
            )
            chat_id = (
                request.POST.get('telegram_chat_id', '').strip()
                or (remitente.telegram_chat_id or '').strip()
            )
            if not token:
                messages.error(request, 'Falta configurar el token del bot de Telegram.')
                return redirect('configurar_sistema')
            if not chat_id:
                messages.error(request, 'Falta configurar el Chat ID de Telegram.')
                return redirect('configurar_sistema')
            try:
                payload = json.dumps({
                    'chat_id': chat_id,
                    'text': '✅ SargasMech AI: prueba de conexión Telegram exitosa.',
                }).encode('utf-8')
                req = urllib.request.Request(
                    f'https://api.telegram.org/bot{token}/sendMessage',
                    data=payload,
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                if not data.get('ok'):
                    raise RuntimeError(data.get('description', 'Error desconocido de Telegram'))
            except Exception as exc:
                messages.error(request, f'Falló la prueba de Telegram: {exc}')
            else:
                messages.success(request, f'Mensaje de prueba enviado a Telegram (chat {chat_id}).')
            return redirect('configurar_sistema')

        if action == 'test_ia':
            provider = str(ia_config.get('provider', 'ollama')).strip().lower()
            inicio = time.monotonic()
            try:
                if provider == 'gemini':
                    key = (ia_config.get('gemini', {}) or {}).get('api_key') or getattr(settings, 'GEMINI_API_KEY', '')
                    model = (ia_config.get('gemini', {}) or {}).get('model') or getattr(settings, 'GEMINI_MODEL', 'gemini-2.5-flash')
                    if not key:
                        raise RuntimeError('Falta configurar GEMINI_API_KEY.')
                    url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
                    payload = json.dumps({
                        'contents': [{'role': 'user', 'parts': [{'text': 'Responde OK'}]}],
                        'generationConfig': {'maxOutputTokens': 16},
                    }).encode('utf-8')
                    req = urllib.request.Request(
                        url,
                        data=payload,
                        headers={'Content-Type': 'application/json', 'x-goog-api-key': key},
                        method='POST',
                    )
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        json.loads(resp.read().decode('utf-8'))
                    ms = int((time.monotonic() - inicio) * 1000)
                    messages.success(request, f'Gemini ({model}) respondió correctamente en {ms} ms.')
                elif provider == 'openai':
                    key = (ia_config.get('openai', {}) or {}).get('api_key') or getattr(settings, 'OPENAI_API_KEY', '')
                    if not key:
                        raise RuntimeError('Falta configurar OPENAI_API_KEY.')
                    req = urllib.request.Request(
                        'https://api.openai.com/v1/models',
                        headers={'Authorization': f'Bearer {key}'},
                        method='GET',
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        json.loads(resp.read().decode('utf-8'))
                    ms = int((time.monotonic() - inicio) * 1000)
                    messages.success(request, f'OpenAI API respondió correctamente en {ms} ms.')
                else:
                    ollama_cfg = ia_config.get('ollama', {}) or {}
                    cloud_on = bool(ollama_cfg.get('cloud_enabled', True))
                    base = (
                        (ollama_cfg.get('base_url') or 'https://ollama.com')
                        if cloud_on
                        else (ollama_cfg.get('local_base_url') or 'http://127.0.0.1:11434')
                    ).rstrip('/')
                    headers = {}
                    if cloud_on and ollama_cfg.get('api_key'):
                        headers['Authorization'] = f'Bearer {ollama_cfg["api_key"]}'
                    req = urllib.request.Request(f'{base}/api/tags', headers=headers, method='GET')
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        data = json.loads(resp.read().decode('utf-8'))
                    ms = int((time.monotonic() - inicio) * 1000)
                    total_models = len(data.get('models', []))
                    messages.success(request, f'Ollama ({base}) respondió en {ms} ms ({total_models} modelos disponibles).')
            except Exception as exc:
                messages.error(request, f'Falló la prueba de IA ({provider}): {exc}')
            return redirect('configurar_sistema')

        if action == 'save_ia':
            provider = request.POST.get('provider', 'ollama').strip().lower()
            if provider not in ('ollama', 'gemini', 'openai'):
                provider = 'ollama'
            ia_config['provider'] = provider
            ollama = ia_config.setdefault('ollama', {})
            ollama['cloud_enabled'] = request.POST.get('ollama_cloud_enabled') == 'on'
            ollama['local_enabled'] = request.POST.get('ollama_local_enabled') == 'on'
            ollama['base_url'] = request.POST.get('ollama_base_url', ollama.get('base_url', 'https://ollama.com')).strip()
            ollama['local_base_url'] = request.POST.get('ollama_local_base_url', ollama.get('local_base_url', 'http://127.0.0.1:11434')).strip()
            new_ollama_key = request.POST.get('ollama_api_key', '').strip()
            if new_ollama_key:
                ollama['api_key'] = new_ollama_key

            gemini = ia_config.setdefault('gemini', {})
            gemini['model'] = request.POST.get('gemini_model', gemini.get('model', 'gemini-3-flash-preview')).strip()
            new_gemini_key = request.POST.get('gemini_api_key', '').strip()
            if new_gemini_key:
                gemini['api_key'] = new_gemini_key

            openai = ia_config.setdefault('openai', {})
            new_openai_key = request.POST.get('openai_api_key', '').strip()
            if new_openai_key:
                openai['api_key'] = new_openai_key

            _save_ia_config(ia_config)
            messages.success(request, 'Configuración de APIs de diagnóstico IA actualizada.')
            return redirect('configurar_sistema')

        if action == 'add_api':
            from diagnostico_ia.models import ConfiguracionAPIIA

            nombre = request.POST.get('api_nombre', '').strip()
            modulo = request.POST.get('api_modulo', ConfiguracionAPIIA.Modulo.DIAGNOSTICO).strip()
            proveedor = request.POST.get('api_proveedor', ConfiguracionAPIIA.Proveedor.GEMINI).strip()
            modelo = request.POST.get('api_modelo', 'gemini-2.5-flash').strip() or 'gemini-2.5-flash'
            api_key = request.POST.get('api_key_valor', '').strip()
            base_url = request.POST.get('api_base_url', '').strip()

            def _opt_int(field_name, default=None):
                raw = request.POST.get(field_name, '').strip()
                if not raw:
                    return default
                try:
                    return max(1, int(raw))
                except ValueError:
                    return default

            if not nombre:
                messages.error(request, 'Indica un nombre o etiqueta para la API.')
            elif modulo not in set(ConfiguracionAPIIA.Modulo.values):
                messages.error(request, 'El módulo seleccionado no es válido.')
            elif proveedor not in set(ConfiguracionAPIIA.Proveedor.values):
                messages.error(request, 'El proveedor seleccionado no es válido.')
            else:
                ConfiguracionAPIIA.objects.create(
                    nombre=nombre,
                    modulo=modulo,
                    proveedor=proveedor,
                    modelo=modelo,
                    api_key=api_key,
                    base_url=base_url,
                    prioridad=_opt_int('api_prioridad', default=1),
                    limite_rpm=_opt_int('limite_rpm'),
                    limite_rpd=_opt_int('limite_rpd'),
                    limite_tpm=_opt_int('limite_tpm'),
                    limite_tpd=_opt_int('limite_tpd'),
                    activa=True,
                )
                messages.success(request, f'API "{nombre}" agregada al módulo seleccionado.')
            return redirect('configurar_sistema')

        if action in ('toggle_api', 'delete_api', 'test_api_item'):
            from diagnostico_ia.api_pool import PoolIAError, llamar_api_individual
            from diagnostico_ia.models import ConfiguracionAPIIA

            api_id = request.POST.get('api_id')
            api_cfg = ConfiguracionAPIIA.objects.filter(pk=api_id).first()
            if not api_cfg:
                messages.error(request, 'La API seleccionada ya no existe.')
                return redirect('configurar_sistema')
            if action == 'toggle_api':
                api_cfg.activa = not api_cfg.activa
                api_cfg.save(update_fields=['activa'])
                messages.success(
                    request,
                    f'API "{api_cfg.nombre}" {"activada" if api_cfg.activa else "desactivada"}.',
                )
            elif action == 'delete_api':
                nombre = api_cfg.nombre
                api_cfg.delete()
                messages.info(request, f'API "{nombre}" eliminada.')
            elif action == 'test_api_item':
                try:
                    _, stats = llamar_api_individual(
                        api_cfg,
                        prompt='Responde únicamente OK.',
                        generation_config={'maxOutputTokens': 16, 'temperature': 0.0},
                        timeout=20,
                    )
                except PoolIAError as exc:
                    messages.error(request, f'Falló "{api_cfg.nombre}": {exc}')
                else:
                    messages.success(
                        request,
                        f'"{api_cfg.nombre}" OK ({stats["latencia_ms"]} ms · {stats["tokens_total"]} tokens).',
                    )
            return redirect('configurar_sistema')

    ollama = ia_config.get('ollama', {}) or {}
    gemini = ia_config.get('gemini', {}) or {}
    openai = ia_config.get('openai', {}) or {}

    ahora = timezone.localtime()
    hace_15_min = ahora - timedelta(minutes=15)
    usuarios_activos_ahora = list(
        PerfilUsuario.objects.select_related('user')
        .filter(ultima_actividad__gte=hace_15_min)
        .order_by('-ultima_actividad')
    )
    actividad_reciente = list(
        PerfilUsuario.objects.select_related('user')
        .filter(ultima_actividad__isnull=False)
        .order_by('-ultima_actividad')[:15]
    )

    hoy = ahora.date()
    fechas = [hoy - timedelta(days=delta) for delta in range(6, -1, -1)]
    registros = {
        (reg.fecha, reg.hora): reg.conteo
        for reg in RegistroUsoHorario.objects.filter(fecha__gte=fechas[0], fecha__lte=hoy)
    }
    max_conteo = max(registros.values(), default=0)
    heatmap_rows = []
    for fecha in fechas:
        celdas = []
        for hora in range(24):
            conteo = registros.get((fecha, hora), 0)
            if conteo == 0 or max_conteo == 0:
                nivel = 0
            else:
                ratio = conteo / max_conteo
                if ratio <= 0.25:
                    nivel = 1
                elif ratio <= 0.5:
                    nivel = 2
                elif ratio <= 0.75:
                    nivel = 3
                else:
                    nivel = 4
            celdas.append({'hora': hora, 'conteo': conteo, 'nivel': nivel})
        heatmap_rows.append({'fecha': fecha, 'celdas': celdas})

    from diagnostico_ia.api_pool import metricas_consumo_api
    from diagnostico_ia.models import ConfiguracionAPIIA

    apis_ia = [
        {
            'obj': api_cfg,
            'metrics': metricas_consumo_api(api_cfg, ahora=ahora),
        }
        for api_cfg in ConfiguracionAPIIA.objects.all()
    ]

    return render(request, 'accounts/configurar_sistema.html', {
        'title': 'Sistema, APIs y Gmail',
        'remitente': remitente,
        'provider': ia_config.get('provider', 'ollama'),
        'ollama': ollama,
        'gemini': gemini,
        'openai': openai,
        'has_smtp_password': bool(remitente.smtp_password),
        'has_tg_token': bool(remitente.telegram_bot_token),
        'has_ollama_key': bool(ollama.get('api_key')),
        'has_gemini_key': bool(gemini.get('api_key')),
        'has_openai_key': bool(openai.get('api_key')),
        'apis_ia': apis_ia,
        'api_modulos': ConfiguracionAPIIA.Modulo.choices,
        'api_proveedores': ConfiguracionAPIIA.Proveedor.choices,
        'usuarios_activos_ahora': usuarios_activos_ahora,
        'actividad_reciente': actividad_reciente,
        'heatmap_rows': heatmap_rows,
        'heatmap_hours': list(range(24)),
        'heatmap_total': sum(registros.values()),
    })


class CustomPasswordResetForm(auth_forms.PasswordResetForm):
    """Send password reset emails using the Gmail/SMTP settings configured by ADMIN_SISTEMA."""

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        subject = loader.render_to_string(subject_template_name, context)
        subject = ''.join(subject.splitlines())
        body = loader.render_to_string(email_template_name, context)
        connection = get_configured_email_connection()
        effective_from = get_configured_from_email(from_email)
        email_message = EmailMultiAlternatives(
            subject,
            body,
            effective_from,
            [to_email],
            connection=connection,
        )
        if html_email_template_name is not None:
            html_email = loader.render_to_string(html_email_template_name, context)
            email_message.attach_alternative(html_email, 'text/html')
        email_message.send(fail_silently=False)


class CustomPasswordResetView(auth_views.PasswordResetView):
    """Password reset view wired to CustomPasswordResetForm with safe SMTP error handling."""

    form_class = CustomPasswordResetForm
    template_name = 'registration/password_reset_form.html'
    email_template_name = 'registration/password_reset_email.html'
    subject_template_name = 'registration/password_reset_subject.txt'

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except Exception as exc:
            messages.error(
                self.request,
                f'No se pudo enviar el correo de recuperación ({exc}). '
                'Verifica la configuración SMTP o solicita al Admin de Sistema restablecer tu clave.',
            )
            return redirect('password_reset')
