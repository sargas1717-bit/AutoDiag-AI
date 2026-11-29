"""Generación de facturas PDF para ventas de tienda y órdenes de reparación."""

from io import BytesIO

from django.template.loader import render_to_string
from django.utils import timezone

from .models import Order, OrderItem


def factura_line_items(factura):
    """Return normalized line items for either a store order or a repair order invoice."""
    items = []
    if factura.store_order_id:
        for item in factura.store_order.items.filter(
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        ):
            items.append({
                'tipo': 'Tienda',
                'descripcion': f'{item.description_snapshot} (SKU {item.sku_snapshot})',
                'cantidad': item.quantity,
                'precio_unitario': item.unit_price,
                'subtotal': item.line_total,
            })
    elif factura.repair_order_id:
        for item in factura.repair_order.items_presupuesto.filter(aprobado_cliente=True):
            items.append({
                'tipo': item.get_tipo_display(),
                'descripcion': item.descripcion,
                'cantidad': item.cantidad,
                'precio_unitario': item.precio_unitario,
                'subtotal': item.subtotal,
            })
        for item in OrderItem.objects.filter(
            order__repair_order_id=factura.repair_order_id,
            order__origin=Order.Origin.REPAIR,
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        ):
            items.append({
                'tipo': 'Repuesto tienda',
                'descripcion': f'{item.description_snapshot} (SKU {item.sku_snapshot})',
                'cantidad': item.quantity,
                'precio_unitario': item.unit_price,
                'subtotal': item.line_total,
            })
    return items


def construir_pdf_factura(factura):
    """Render the invoice HTML template into PDF bytes."""
    from xhtml2pdf import pisa

    contexto = {
        'factura': factura,
        'line_items': factura_line_items(factura),
        'pagos': factura.pagos.all(),
        'fecha_generacion': timezone.localtime(),
    }
    html = render_to_string('pdf/factura.html', contexto)
    salida = BytesIO()
    resultado = pisa.CreatePDF(src=html, dest=salida, encoding='utf-8')
    if resultado.err:
        raise RuntimeError('No se pudo generar el PDF de la factura.')
    return salida.getvalue()
