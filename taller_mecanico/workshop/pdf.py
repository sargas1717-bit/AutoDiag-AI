"""Generación de reportes PDF del taller."""

from io import BytesIO

from django.template.loader import render_to_string
from django.utils import timezone


def nombre_archivo_pdf(orden):
    """Devuelve un nombre de archivo PDF legible que incluye orden y ticket."""
    codigo = (orden.codigo_orden or f'orden-{orden.pk}').strip()
    ticket = (orden.ticket or '').strip()
    if ticket:
        return f'reporte-{codigo}-{ticket}.pdf'
    return f'reporte-{codigo}.pdf'


def construir_pdf(orden, incluir_diagnostico=False, incluir_hoja_vida=False):
    """Renderiza el informe HTML y devuelve los bytes del PDF.

    Por defecto genera el reporte puntual para el cliente (sin diagnóstico IA
    crudo ni notas internas de taller).
    """
    from xhtml2pdf import pisa

    analisis = (
        orden.analisis_ia.order_by('-creado_en', '-pk').first()
        if incluir_diagnostico
        else None
    )
    items_tienda = [
        item
        for store_order in orden.store_orders.prefetch_related('items').all()
        for item in store_order.items.all()
    ]
    hoja_trabajo = None
    hoja_trabajo_filas = []
    if incluir_hoja_vida:
        from .models import HojaTrabajoTaller

        hoja_trabajo = HojaTrabajoTaller.objects.filter(orden=orden).first()
        if hoja_trabajo:
            hoja_trabajo_filas = hoja_trabajo.filas_checklist()

    contexto = {
        'orden': orden,
        'incluir_diagnostico': incluir_diagnostico,
        'incluir_hoja_vida': incluir_hoja_vida,
        'analisis': analisis,
        'hoja_trabajo': hoja_trabajo,
        'hoja_trabajo_filas': hoja_trabajo_filas,
        'evidencias': orden.evidencias.all(),
        'items_presupuesto': orden.items_presupuesto.all(),
        'items_tienda': items_tienda,
        'total_presupuesto': orden.total_presupuesto,
        'importe_cobrable': orden.importe_cobrable,
        'fecha_generacion': timezone.localtime(),
    }
    html = render_to_string('pdf/informe_taller.html', contexto)
    salida = BytesIO()
    resultado = pisa.CreatePDF(src=html, dest=salida, encoding='utf-8')
    if resultado.err:
        raise RuntimeError('No se pudo generar el PDF del reporte.')
    return salida.getvalue()


def nombre_archivo_pdf_expediente(orden):
    """Devuelve el nombre del PDF técnico completo (hoja de vida de la orden)."""
    codigo = (orden.codigo_orden or f'orden-{orden.pk}').strip()
    placa = (orden.vehiculo.placa or 'SIN-PLACA').strip().upper()
    return f'expediente-{placa}-{codigo}.pdf'


def construir_pdf_expediente_tecnico(orden):
    """Genera el PDF técnico completo para archivo interno del taller."""
    return construir_pdf(orden, incluir_diagnostico=True, incluir_hoja_vida=True)


def archivar_expediente_local(orden, pdf_bytes=None):
    """Guarda el PDF técnico en reportes/expedientes/<PLACA>/ y devuelve la ruta."""
    import re
    from django.conf import settings

    if pdf_bytes is None:
        pdf_bytes = construir_pdf_expediente_tecnico(orden)
    placa_limpia = re.sub(r'[^A-Za-z0-9_-]+', '_', (orden.vehiculo.placa or 'SIN_PLACA').strip().upper())
    carpeta = settings.BASE_DIR / 'reportes' / 'expedientes' / placa_limpia
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / nombre_archivo_pdf_expediente(orden)
    ruta.write_bytes(pdf_bytes)
    return ruta


def nombre_archivo_pdf_chat(orden):
    """Devuelve el nombre del PDF del historial del IA Ayudante."""
    codigo = (orden.codigo_orden or f'orden-{orden.pk}').strip()
    return f'asistente-ia-{codigo}.pdf'


def construir_pdf_chat_asistente(orden, hoja):
    """Renderiza el PDF del chat del IA Ayudante y la hoja de trabajo."""
    from xhtml2pdf import pisa

    filas = hoja.filas_checklist() if hoja else []
    historial = list(hoja.chat_historial) if hoja and isinstance(hoja.chat_historial, list) else []
    contexto = {
        'orden': orden,
        'hoja': hoja,
        'filas_checklist': filas,
        'historial': historial,
        'fecha_generacion': timezone.localtime(),
    }
    html = render_to_string('pdf/chat_asistente_taller.html', contexto)
    salida = BytesIO()
    resultado = pisa.CreatePDF(src=html, dest=salida, encoding='utf-8')
    if resultado.err:
        raise RuntimeError('No se pudo generar el PDF del asistente IA.')
    return salida.getvalue()
