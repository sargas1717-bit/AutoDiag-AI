import yaml
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import forms as auth_forms
from django.contrib.auth import views as auth_views
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import redirect, render
from django.template import loader

from distribucion.models import ConfiguracionRemitente
from distribucion.services import (
    get_configured_email_connection,
    get_configured_from_email,
)

from .decorators import rol_requerido
from .models import PerfilUsuario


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
            remitente.telegram_chat_id = request.POST.get('telegram_chat_id', '').strip()
            remitente.save()
            messages.success(request, 'Configuración de Gmail SMTP y Telegram guardada.')
            return redirect('configurar_sistema')

        if action == 'test_smtp':
            try:
                conn = get_configured_email_connection()
                conn.open()
                conn.close()
            except Exception as exc:
                messages.error(request, f'Falló la conexión SMTP: {exc}')
            else:
                messages.success(request, 'Conexión SMTP verificada correctamente.')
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

    ollama = ia_config.get('ollama', {}) or {}
    gemini = ia_config.get('gemini', {}) or {}
    openai = ia_config.get('openai', {}) or {}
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
