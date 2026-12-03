from django.db import models
from django.utils import timezone


class AnalisisSintoma(models.Model):
    """AI analysis of vehicle symptoms from multimodal inputs."""
    
    TIPO_RIESGO_CHOICES = [
        ('PUEDE_RODAR', 'Puede Rodar'),
        ('PRECAUCION', 'Precaución'),
        ('NO_MOVER_GRUA', 'No Mover Grúa'),
    ]
    
    orden = models.ForeignKey('workshop.OrdenFalla', on_delete=models.CASCADE, related_name='analisis_ia', verbose_name='Orden')
    sintomas_normalizados = models.JSONField('Síntomas Normalizados', default=list, help_text='Descripción estandarizada de los síntomas')
    causas_probables = models.JSONField('Causas Probables', default=list, help_text='Lista de causas con probabilidades')
    nivel_riesgo = models.CharField('Nivel de Riesgo', max_length=20, choices=TIPO_RIESGO_CHOICES)
    pruebas_taller_sugeridas = models.JSONField('Pruebas de Taller Sugeridas', default=list, help_text='Procedimientos y valores esperados')
    transcripcion_confianza = models.FloatField('Confianza de Transcripción', default=0.0)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now_add=True)
    
    class Meta:
        verbose_name = 'Análisis de Síntoma IA'
        verbose_name_plural = 'Análisis de Síntoma IA'
    
    def __str__(self):
        return f'Análisis IA - {self.orden.codigo_orden}'


class EntradaMultimodal(models.Model):
    """Multimodal input entries for AI processing."""
    
    MODO_CHOICES = [
        ('VOZ', 'Voz/Transcripción'),
        ('IMAGEN', 'Imagen'),
        ('DATOS_VEHICULO', 'Datos del Vehículo'),
        ('NARRATIVA', 'Narrativa del Cliente'),
    ]
    
    orden = models.ForeignKey('workshop.OrdenFalla', on_delete=models.CASCADE, related_name='entradas_multimodales', verbose_name='Orden')
    modo = models.CharField('Modo de Entrada', max_length=20, choices=MODO_CHOICES)
    contenido = models.TextField('Contenido')
    archivo = models.FileField('Archivo', upload_to='multimodal/', null=True, blank=True)
    metadatos = models.JSONField('Metadatos', null=True, blank=True)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now_add=True)
    
    class Meta:
        verbose_name = 'Entrada Multimodal'
        verbose_name_plural = 'Entradas Multimodales'
    
    def __str__(self):
        return f'{self.get_modo_display()} - {self.orden.codigo_orden}'


class PlantillaPDF(models.Model):
    """PDF templates for workshop reports."""
    
    nombre = models.CharField('Nombre', max_length=100)
    descripcion = models.TextField('Descripción', blank=True)
    html_template = models.TextField('Plantilla HTML')
    es_predeterminado = models.BooleanField('Predeterminado', default=False)
    creado_en = models.DateTimeField('Creado Automáticamente', auto_now_add=True)
    
    class Meta:
        verbose_name = 'Plantilla PDF'
        verbose_name_plural = 'Plantillas PDF'
    
    def __str__(self):
        return self.nombre


class ConfiguracionAPIIA(models.Model):
    """Credencial y modelo IA asignado a un módulo específico con respaldo y límites."""

    class Modulo(models.TextChoices):
        DIAGNOSTICO = 'diagnostico', 'Diagnóstico de síntomas'
        ASISTENTE_MECANICO = 'asistente_mecanico', 'Ayudante de mecánico'
        CIERRE_CAJA = 'cierre_caja', 'Cierre de caja y analítica'
        DECISIONES = 'decisiones', 'Decisiones / Clasificación (Gemini Decision 1)'
        GENERAL = 'general', 'Respaldo general'

    class Proveedor(models.TextChoices):
        GEMINI = 'gemini', 'Gemini'
        OLLAMA = 'ollama', 'Ollama'
        OPENAI = 'openai', 'OpenAI'

    nombre = models.CharField('Nombre / Etiqueta', max_length=80)
    modulo = models.CharField(
        'Módulo asignado',
        max_length=30,
        choices=Modulo.choices,
        default=Modulo.DIAGNOSTICO,
    )
    proveedor = models.CharField(
        'Proveedor',
        max_length=20,
        choices=Proveedor.choices,
        default=Proveedor.GEMINI,
    )
    modelo = models.CharField('Modelo', max_length=100, default='gemini-2.5-flash')
    api_key = models.CharField('API Key', max_length=255, blank=True)
    base_url = models.URLField('URL base (opcional)', blank=True)
    prioridad = models.PositiveSmallIntegerField('Prioridad (1 = principal)', default=1)
    activa = models.BooleanField('Activa', default=True)
    limite_rpm = models.PositiveIntegerField('Límite RPM (ref.)', null=True, blank=True)
    limite_rpd = models.PositiveIntegerField('Límite RPD (ref.)', null=True, blank=True)
    limite_tpm = models.PositiveIntegerField('Límite TPM (ref.)', null=True, blank=True)
    limite_tpd = models.PositiveIntegerField('Límite TPD (ref.)', null=True, blank=True)
    ultima_llamada = models.DateTimeField('Última llamada', null=True, blank=True)
    ultimo_error = models.CharField('Último error', max_length=255, blank=True)
    creado_en = models.DateTimeField('Creada', auto_now_add=True)

    class Meta:
        ordering = ['modulo', 'prioridad', 'pk']
        verbose_name = 'Configuración de API IA'
        verbose_name_plural = 'Configuraciones de APIs IA'

    @property
    def masked_key(self):
        key = (self.api_key or '').strip()
        if not key:
            return 'Sin clave'
        if len(key) <= 6:
            return '***'
        return f'{key[:4]}...{key[-4:]}'

    def __str__(self):
        return f'{self.nombre} ({self.get_modulo_display()} · {self.modelo})'


class RegistroConsumoIA(models.Model):
    """Registro de peticiones y tokens por API Key para métricas RPM/RPD/TPM/TPD."""

    api_config = models.ForeignKey(
        ConfiguracionAPIIA,
        on_delete=models.CASCADE,
        related_name='consumos',
        verbose_name='API IA',
    )
    creado_en = models.DateTimeField('Fecha', default=timezone.now, db_index=True)
    tokens_entrada = models.PositiveIntegerField('Tokens entrada', default=0)
    tokens_salida = models.PositiveIntegerField('Tokens salida', default=0)
    tokens_total = models.PositiveIntegerField('Tokens total', default=0)
    exitoso = models.BooleanField('Exitosa', default=True)
    latencia_ms = models.PositiveIntegerField('Latencia (ms)', default=0)
    detalle_error = models.CharField('Error', max_length=255, blank=True)

    class Meta:
        ordering = ['-creado_en', '-pk']
        verbose_name = 'Registro de consumo IA'
        verbose_name_plural = 'Registros de consumo IA'

    def __str__(self):
        return f'{self.api_config.nombre} · {self.tokens_total} tok'
