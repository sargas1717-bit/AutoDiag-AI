from django.db import models


METODO_DISTRIBUCION_CHOICES = [
    ('TELEGRAM', 'Telegram'),
    ('EMAIL', 'Email'),
    ('WHATSAPP', 'WhatsApp Web (confirmación manual)'),
    ('WHATSAPP_EMAIL', 'Correo y WhatsApp Web (confirmación manual)'),
    ('AMBOS', 'Ambos'),
    ('NINGUNO', 'Ninguno'),
]


class ConfiguracionDistribucion(models.Model):
    """Configuration for report distribution methods."""
    
    METODO_CHOICES = METODO_DISTRIBUCION_CHOICES
    
    orden = models.OneToOneField('workshop.OrdenFalla', on_delete=models.CASCADE, related_name='config_distribucion', verbose_name='Orden')
    metodo = models.CharField('Método de Distribución', max_length=20, choices=METODO_CHOICES, default='TELEGRAM')
    chat_telegram_id = models.CharField('ID Chat Telegram', max_length=50, null=True, blank=True)
    email_destino = models.EmailField('Email Destino', max_length=254, null=True, blank=True)
    telefono_whatsapp = models.CharField('Teléfono WhatsApp', max_length=30, null=True, blank=True)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now_add=True)
    actualizado_en = models.DateTimeField('Actualizado Automáticamente', auto_now=True)
    
    class Meta:
        verbose_name = 'Configuración de Distribución'
        verbose_name_plural = 'Configuraciones de Distribución'
    
    def __str__(self):
        return f'Distribución {self.orden.codigo_orden} - {self.get_metodo_display()}'


class ConfiguracionRemitente(models.Model):
    """Public contact details used when the workshop shares a report."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    telefono_whatsapp = models.CharField(
        'Teléfono WhatsApp del taller', max_length=30, blank=True
    )
    email_remitente = models.EmailField(
        'Correo remitente de los reportes', blank=True
    )
    email_archivo_taller = models.EmailField(
        'Correo de archivo técnico (Hoja de vida)', blank=True
    )
    archivar_auto_al_entregar = models.BooleanField(
        'Enviar expediente técnico al correo al entregar', default=True
    )
    smtp_host = models.CharField('Servidor SMTP', max_length=150, blank=True, default='smtp.gmail.com')
    smtp_port = models.PositiveIntegerField('Puerto SMTP', default=587)
    smtp_user = models.CharField('Usuario / Correo SMTP', max_length=150, blank=True)
    smtp_password = models.CharField('Clave de aplicación SMTP', max_length=255, blank=True)
    smtp_use_tls = models.BooleanField('Usar TLS', default=True)
    smtp_use_ssl = models.BooleanField('Usar SSL', default=False)
    telegram_bot_token = models.CharField('Token del bot Telegram', max_length=200, blank=True)
    telegram_bot_username = models.CharField('Usuario del bot Telegram (sin @)', max_length=80, blank=True)
    telegram_chat_id = models.CharField('Chat ID Telegram por defecto', max_length=80, blank=True)
    chequeo_diario_activo = models.BooleanField('Activar chequeo diario automático', default=True)
    chequeo_diario_hora = models.TimeField('Hora del chequeo diario', default='07:30')
    chequeo_diario_ultimo_envio = models.DateField('Último chequeo diario enviado', null=True, blank=True)
    email_soporte_alertas = models.EmailField('Correo de soporte (respaldo alertas)', blank=True)
    actualizado_en = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'Configuración de remitente'
        verbose_name_plural = 'Configuración de remitente'

    @classmethod
    def obtener(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def __str__(self):
        return 'Datos de contacto del taller'


class EnvioReportes(models.Model):
    """Log of report distribution attempts."""
    
    ESTADO_CHOICES = [
        ('PENDIENTE', 'Pendiente'),
        ('ENVIADO', 'Enviado'),
        ('Fallido', 'Fallido'),
    ]
    
    METODO_CHOICES = METODO_DISTRIBUCION_CHOICES
    
    orden = models.ForeignKey('workshop.OrdenFalla', on_delete=models.CASCADE, related_name='logs_envios', verbose_name='Orden')
    metodo = models.CharField('Método', max_length=20, choices=METODO_CHOICES, default='TELEGRAM')
    estado = models.CharField('Estado', max_length=10, choices=ESTADO_CHOICES, default='PENDIENTE')
    mensaje_error = models.TextField('Mensaje de Error', null=True, blank=True)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now=True)
    
    class Meta:
        verbose_name = 'Envío de Reporte'
        verbose_name_plural = 'Log de Envios de Reportes'
    
    def __str__(self):
        return f'Envio {self.id} - {self.orden.codigo_orden} ({self.get_estado_display()})'


class PlantillaEmail(models.Model):
    """Email templates for report distribution."""
    
    nombre = models.CharField('Nombre', max_length=100)
    asunto = models.CharField('Asunto', max_length=200)
    cuerpo_html = models.TextField('Cuerpo HTML')
    es_predeterminado = models.BooleanField('Predeterminado', default=False)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now=True)
    
    class Meta:
        verbose_name = 'Plantilla de Email'
        verbose_name_plural = 'Plantillas de Email'
    
    def __str__(self):
        return self.nombre
