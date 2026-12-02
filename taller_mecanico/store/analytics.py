"""Analítica de negocio, cierre de caja diario, tendencias y recomendaciones IA."""

import json
import re
import urllib.request
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum
from django.utils import timezone

from .models import (
    ExchangeRate,
    Factura,
    Order,
    OrderItem,
    Pago,
    PaymentMethod,
    Product,
    WorkshopStock,
)


def _day_bounds(target_date):
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(target_date, time.min), tz)
    end = timezone.make_aware(datetime.combine(target_date, time.max), tz)
    return start, end


def build_business_summary(*, target_date, workshop=None, min_stock=Decimal('5.000')):
    """Construye el resumen diario de caja, tendencias de ventas, stock bajo y reseña."""
    start_day, end_day = _day_bounds(target_date)
    current_rate = ExchangeRate.current()
    fallback_rate_bs = current_rate.rate_bs if current_rate else Decimal('0.00')

    pagos_qs = Pago.objects.filter(
        verification_status=Pago.VerificationStatus.APROBADO,
        recorded_at__range=(start_day, end_day),
    )
    facturas_qs = Factura.objects.filter(
        issued_at__range=(start_day, end_day),
    ).exclude(status=Factura.Status.ANULADA)

    if workshop is not None:
        pagos_qs = pagos_qs.filter(factura__workshop=workshop)
        facturas_qs = facturas_qs.filter(workshop=workshop)

    method_labels = dict(PaymentMethod.choices)
    by_method_map = {key: {'amount': Decimal('0.00'), 'count': 0} for key in method_labels}
    total_dia = Decimal('0.00')
    total_dia_bs = Decimal('0.00')
    pagos_count = 0

    for pago in pagos_qs.only('method', 'amount', 'exchange_rate_bs', 'currency', 'original_amount'):
        pagos_count += 1
        total_dia += pago.amount
        if pago.currency == 'BS' and pago.original_amount:
            total_dia_bs += pago.original_amount
        else:
            rate = pago.exchange_rate_bs or fallback_rate_bs
            if rate:
                total_dia_bs += (pago.amount * rate).quantize(Decimal('0.01'))
        bucket = by_method_map.setdefault(pago.method, {'amount': Decimal('0.00'), 'count': 0})
        bucket['amount'] += pago.amount
        bucket['count'] += 1

    method_breakdown = []
    for key, label in PaymentMethod.choices:
        data = by_method_map[key]
        pct = int((data['amount'] / total_dia * 100)) if total_dia > 0 else 0
        method_breakdown.append({
            'method': key,
            'label': label,
            'amount': data['amount'],
            'count': data['count'],
            'pct': pct,
        })

    # Tendencia últimos 7 días
    trend_start_date = target_date - timedelta(days=6)
    trend_start, _ = _day_bounds(trend_start_date)
    trend_pagos = Pago.objects.filter(
        verification_status=Pago.VerificationStatus.APROBADO,
        recorded_at__range=(trend_start, end_day),
    )
    if workshop is not None:
        trend_pagos = trend_pagos.filter(factura__workshop=workshop)

    daily_totals = {trend_start_date + timedelta(days=i): Decimal('0.00') for i in range(7)}
    for pago in trend_pagos.only('recorded_at', 'amount'):
        local_day = timezone.localtime(pago.recorded_at).date()
        if local_day in daily_totals:
            daily_totals[local_day] += pago.amount

    max_trend = max(daily_totals.values(), default=Decimal('0.00'))
    trend_7d = []
    for day, amount in daily_totals.items():
        pct = int((amount / max_trend * 100)) if max_trend > 0 else 0
        trend_7d.append({'date': day, 'amount': amount, 'pct': pct})

    # Top productos más vendidos (últimos 30 días)
    window_start, _ = _day_bounds(target_date - timedelta(days=29))
    sold_items_qs = OrderItem.objects.filter(
        approval_status=OrderItem.ApprovalStatus.APPROVED,
        order__created_at__range=(window_start, end_day),
    ).filter(
        Q(order__status=Order.Status.PAID) | Q(stock_debited_at__isnull=False)
    )
    if workshop is not None:
        sold_items_qs = sold_items_qs.filter(order__workshop=workshop)

    top_raw = list(
        sold_items_qs.values('product_id', 'product__name', 'product__sku', 'product__category__name')
        .annotate(
            total_qty=Sum('quantity'),
            total_rev=Sum(
                ExpressionWrapper(
                    F('quantity') * F('unit_price'),
                    output_field=DecimalField(max_digits=14, decimal_places=2),
                )
            ),
        )
        .order_by('-total_rev', '-total_qty')[:8]
    )
    max_rev = max((row['total_rev'] or Decimal('0.00') for row in top_raw), default=Decimal('0.00'))
    top_products = [
        {
            'product_id': row['product_id'],
            'name': row['product__name'],
            'sku': row['product__sku'],
            'category': row['product__category__name'],
            'total_qty': row['total_qty'] or Decimal('0.000'),
            'total_rev': row['total_rev'] or Decimal('0.00'),
            'pct': int(((row['total_rev'] or Decimal('0.00')) / max_rev * 100)) if max_rev > 0 else 0,
        }
        for row in top_raw
    ]

    sold_product_ids = set(
        sold_items_qs.values_list('product_id', flat=True).distinct()
    )

    # Productos con stock disponible pero sin rotación en 30 días
    stock_qs = WorkshopStock.objects.select_related('product', 'product__category', 'workshop').filter(
        product__is_active=True,
    )
    if workshop is not None:
        stock_qs = stock_qs.filter(workshop=workshop)

    slow_products = list(
        stock_qs.filter(quantity__gt=Decimal('0.000'))
        .exclude(product_id__in=sold_product_ids)
        .order_by('-quantity', 'product__name')[:8]
    )

    # Alertas de stock bajo
    low_stock_items = list(
        stock_qs.filter(quantity__lte=min_stock)
        .order_by('quantity', 'product__name')[:20]
    )
    out_of_stock_count = sum(1 for item in low_stock_items if item.quantity <= 0)

    # Reseña automática basada en los datos
    auto_review = []
    if total_dia > 0:
        dominant = max(method_breakdown, key=lambda m: m['amount'])
        auto_review.append(
            f'Ingreso del día: ${total_dia:.2f} (Bs. {total_dia_bs:.2f}) en {pagos_count} pagos aprobados; '
            f'el método principal fue {dominant["label"]} ({dominant["pct"]}%).'
        )
    else:
        auto_review.append('No se registran pagos aprobados para la fecha y sede seleccionadas.')

    if top_products:
        estrella = top_products[0]
        auto_review.append(
            f'Producto líder (30 días): {estrella["name"]} ({estrella["sku"]}) '
            f'con ${estrella["total_rev"]:.2f} facturados.'
        )
    if slow_products:
        auto_review.append(
            f'Hay {len(slow_products)} repuesto(s) con existencia disponible pero sin ventas en los últimos 30 días '
            f'(ej. {slow_products[0].product.name}).'
        )
    if low_stock_items:
        auto_review.append(
            f'Alerta de reposición: {len(low_stock_items)} ítem(s) están en o por debajo de {min_stock} unidades '
            f'({out_of_stock_count} agotado(s)).'
        )

    return {
        'target_date': target_date,
        'workshop': workshop,
        'min_stock': min_stock,
        'current_rate': current_rate,
        'total_dia': total_dia,
        'total_dia_bs': total_dia_bs,
        'pagos_count': pagos_count,
        'facturas_emitidas': facturas_qs.count(),
        'facturas_pagadas': facturas_qs.filter(status=Factura.Status.PAGADA).count(),
        'method_breakdown': method_breakdown,
        'trend_7d': trend_7d,
        'top_products': top_products,
        'slow_products': slow_products,
        'low_stock_items': low_stock_items,
        'out_of_stock_count': out_of_stock_count,
        'auto_review': auto_review,
    }


def _fallback_business_advice(summary):
    lineas = ['Análisis automático local (sin conexión IA):']
    if summary['total_dia'] > 0:
        lineas.append(
            f'- Flujo de caja: Se recaudaron ${summary["total_dia"]:.2f}. '
            'Verifica que los pagos digitales en Bs. y divisas coincidan con los cierres bancarios y de punto de venta.'
        )
    else:
        lineas.append('- Flujo de caja: Sin movimientos cobrados en la fecha consultada.')
    if summary['low_stock_items']:
        criticos = ', '.join(item.product.name for item in summary['low_stock_items'][:3])
        lineas.append(f'- Reposición prioritaria: Reabastecer cuanto antes {criticos}.')
    if summary['top_products'] and summary['slow_products']:
        top_name = summary['top_products'][0]['name']
        slow_name = summary['slow_products'][0].product.name
        lineas.append(
            f'- Impulso de ventas: Crea un combo o descuento cruzado combinando "{top_name}" (alta rotación) '
            f'con "{slow_name}" (sin salida reciente) para mover inventario estancado.'
        )
    return '\n'.join(lineas)


def _clean_ai_text(text):
    """Limpia Markdown (**), encabezados (#) y fórmulas LaTeX ($\\le$) de respuestas IA."""
    cleaned = (text or '').strip()
    cleaned = cleaned.replace('$\\le$', '≤').replace('\\le', '≤')
    cleaned = cleaned.replace('$\\ge$', '≥').replace('\\ge', '≥')
    cleaned = re.sub(r'\*\*(.+?)\*\*', r'\1', cleaned)
    cleaned = re.sub(r'__(.+?)__', r'\1', cleaned)
    cleaned = re.sub(r'^#{1,6}\s*', '', cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r'\$([^$\n]+)\$', r'\1', cleaned)
    return cleaned.strip()


def generate_ai_business_advice(summary):
    """Solicita al proveedor IA configurado un balance y sugerencias comerciales."""
    metodos_txt = ', '.join(
        f'{m["label"]}: ${m["amount"]:.2f} ({m["pct"]}%)'
        for m in summary['method_breakdown']
        if m['amount'] > 0
    ) or 'Sin cobros hoy'
    top_txt = ', '.join(
        f'{p["name"]} (${p["total_rev"]:.2f})'
        for p in summary['top_products'][:5]
    ) or 'Sin datos'
    slow_txt = ', '.join(
        f'{s.product.name} (stock {s.quantity})'
        for s in summary['slow_products'][:5]
    ) or 'Ninguno'
    low_txt = ', '.join(
        f'{l.product.name} ({l.quantity})'
        for l in summary['low_stock_items'][:5]
    ) or 'Ninguno'

    prompt = (
        'Eres asesor financiero y comercial de un taller mecánico y tienda de repuestos en Venezuela.\n'
        'Con base en estos datos reales (sin inventar cifras), redacta en español 3 recomendaciones concretas y breves:\n'
        '1) Balance del flujo de caja del día.\n'
        '2) Prioridad de reposición de stock.\n'
        '3) Estrategia o combo para vender los productos de baja rotación.\n'
        'Responde en texto plano limpio: NO uses asteriscos (**), ni encabezados (#), ni símbolos LaTeX (como $\\le$).\n\n'
        f'- Fecha: {summary["target_date"]:%d/%m/%Y}\n'
        f'- Total cobrado hoy: ${summary["total_dia"]:.2f} (Bs. {summary["total_dia_bs"]:.2f}) en {summary["pagos_count"]} pagos\n'
        f'- Desglose por método: {metodos_txt}\n'
        f'- Top vendidos (30 días): {top_txt}\n'
        f'- Sin ventas en 30 días con stock: {slow_txt}\n'
        f'- Alertas stock bajo (<= {summary["min_stock"]}): {low_txt}\n'
    )

    try:
        from diagnostico_ia.api_pool import consultar_con_pool

        pool_text, pool_api = consultar_con_pool(
            modulo='cierre_caja',
            prompt=prompt,
            timeout=25,
        )
        if pool_text and pool_api:
            return _clean_ai_text(pool_text), f'{pool_api.nombre} ({pool_api.modelo})'
    except Exception:
        pass

    provider = getattr(settings, 'DIAGNOSTICO_IA_PROVIDER', 'ollama').lower()
    try:
        if provider == 'gemini' and getattr(settings, 'GEMINI_API_KEY', ''):
            model = getattr(settings, 'GEMINI_MODEL', 'gemini-2.5-flash')
            url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
            payload = json.dumps({
                'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.3, 'maxOutputTokens': 500},
            }).encode('utf-8')
            req = urllib.request.Request(
                url,
                data=payload,
                headers={'Content-Type': 'application/json', 'x-goog-api-key': settings.GEMINI_API_KEY},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            text = ''.join(
                p.get('text', '') for p in data['candidates'][0]['content']['parts']
            ).strip()
            if text:
                return _clean_ai_text(text), f'Gemini ({model})'
        elif provider == 'openai' and getattr(settings, 'OPENAI_API_KEY', ''):
            payload = json.dumps({
                'model': 'gpt-4o-mini',
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': 500,
            }).encode('utf-8')
            req = urllib.request.Request(
                'https://api.openai.com/v1/chat/completions',
                data=payload,
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {settings.OPENAI_API_KEY}',
                },
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            text = data['choices'][0]['message']['content'].strip()
            if text:
                return _clean_ai_text(text), 'OpenAI'
        elif provider == 'ollama':
            cloud_on = getattr(settings, 'OLLAMA_CLOUD_ENABLED', False)
            base = (
                getattr(settings, 'OLLAMA_BASE_URL', 'https://ollama.com')
                if cloud_on
                else getattr(settings, 'OLLAMA_LOCAL_BASE_URL', 'http://127.0.0.1:11434')
            ).rstrip('/')
            model = getattr(settings, 'OLLAMA_MODEL', 'llama3.2')
            headers = {'Content-Type': 'application/json'}
            if cloud_on and getattr(settings, 'OLLAMA_API_KEY', ''):
                headers['Authorization'] = f'Bearer {settings.OLLAMA_API_KEY}'
            payload = json.dumps({
                'model': model,
                'messages': [{'role': 'user', 'content': prompt}],
                'stream': False,
            }).encode('utf-8')
            req = urllib.request.Request(f'{base}/api/chat', data=payload, headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            text = data.get('message', {}).get('content', '').strip()
            if text:
                return _clean_ai_text(text), f'Ollama ({model})'
    except Exception:
        pass

    return _fallback_business_advice(summary), 'Análisis local'
