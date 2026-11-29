from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import PerfilUsuario
from accounts.permissions import rol_de

from .models import (
    CompanyPaymentAccount,
    ExchangeRate,
    Factura,
    Order,
    OrderItem,
    Pago,
    WorkshopTaxConfiguration,
)
from .services import calculate_order_totals

_CENT = Decimal('0.01')


def _require_cashier(user):
    if not user or not user.is_authenticated:
        raise PermissionDenied
    if rol_de(user) not in (
        PerfilUsuario.Rol.ADMIN,
        PerfilUsuario.Rol.ASESOR,
    ):
        raise PermissionDenied


def parse_payments_from_post(post_data, *, default_amount, files_data=None):
    """Parse 1 or 2 payment lines from a checkout POST, defaulting to full cash if omitted."""
    method_1 = (post_data.get('payment_method') or '').strip()
    raw_amount_1 = (post_data.get('payment_amount') or '').strip()
    ref_1 = (post_data.get('payment_reference') or '').strip()
    note_1 = (post_data.get('payment_note') or '').strip()
    account_id_1 = (post_data.get('company_account') or '').strip()
    receipt_1 = files_data.get('receipt_image') if files_data else None

    if not method_1 and not raw_amount_1:
        return [{
            'method': Pago.Method.EFECTIVO_USD,
            'amount': Decimal(str(default_amount)).quantize(_CENT, rounding=ROUND_HALF_UP),
            'reference': '',
            'note': '',
            'company_account_id': account_id_1 or None,
            'receipt_image': receipt_1,
        }]

    payments = []
    if method_1 or raw_amount_1:
        amount_1 = (
            Decimal(str(default_amount))
            if not raw_amount_1
            else _parse_positive_amount(raw_amount_1, label='monto de pago')
        )
        payments.append({
            'method': method_1 or Pago.Method.EFECTIVO_USD,
            'amount': amount_1.quantize(_CENT, rounding=ROUND_HALF_UP),
            'reference': ref_1,
            'note': note_1,
            'company_account_id': account_id_1 or None,
            'receipt_image': receipt_1,
        })

    method_2 = (post_data.get('payment_method_2') or '').strip()
    raw_amount_2 = (post_data.get('payment_amount_2') or '').strip()
    ref_2 = (post_data.get('payment_reference_2') or '').strip()
    note_2 = (post_data.get('payment_note_2') or '').strip()
    if raw_amount_2:
        amount_2 = _parse_positive_amount(raw_amount_2, label='segundo monto de pago')
        payments.append({
            'method': method_2 or Pago.Method.EFECTIVO_USD,
            'amount': amount_2.quantize(_CENT, rounding=ROUND_HALF_UP),
            'reference': ref_2,
            'note': note_2,
        })

    return payments


def _parse_positive_amount(raw_value, *, label):
    text = str(raw_value or '').strip().replace(',', '.')
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f'El {label} debe ser un número válido.') from exc
    if not amount.is_finite() or amount <= 0:
        raise ValidationError(f'El {label} debe ser mayor que cero.')
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP)


@transaction.atomic
def register_factura_payments(*, factura, payments, user, allow_partial=False):
    _require_cashier(user)
    factura = Factura.objects.select_for_update().get(pk=factura.pk)
    if factura.status == Factura.Status.ANULADA:
        raise ValidationError('No se pueden registrar pagos en una factura anulada.')
    if factura.status == Factura.Status.PAGADA:
        raise ValidationError('Esta factura ya se encuentra pagada en su totalidad.')
    if not payments:
        raise ValidationError('Indica al menos una forma de pago.')

    valid_methods = set(Pago.Method.values)
    normalized = []
    added_total = Decimal('0.00')
    for entry in payments:
        method = entry.get('method')
        if method not in valid_methods:
            raise ValidationError('La forma de pago seleccionada no es válida.')
        amount = _parse_positive_amount(entry.get('amount'), label='monto de pago')
        added_total += amount
        normalized.append({
            'method': method,
            'amount': amount,
            'reference': (entry.get('reference') or '').strip()[:80],
            'note': (entry.get('note') or '').strip()[:200],
        })

    new_paid_total = (factura.paid_amount + added_total).quantize(_CENT, rounding=ROUND_HALF_UP)
    if new_paid_total > factura.total:
        raise ValidationError(
            f'El monto pagado (${new_paid_total:.2f}) supera el saldo de la factura (${factura.total:.2f}).'
        )
    if not allow_partial and new_paid_total < factura.total:
        raise ValidationError(
            f'El pago (${new_paid_total:.2f}) debe cubrir el total de la factura (${factura.total:.2f}).'
        )

    current_rate = ExchangeRate.current()
    applied_rate_bs = current_rate.rate_bs if current_rate else factura.exchange_rate_bs
    for entry in normalized:
        idx = normalized.index(entry)
        raw_entry = payments[idx]
        acc_id = raw_entry.get('company_account_id')
        company_account = (
            CompanyPaymentAccount.objects.filter(pk=acc_id).first()
            if acc_id
            else raw_entry.get('company_account')
        )
        verification_status = raw_entry.get(
            'verification_status',
            Pago.VerificationStatus.APROBADO,
        )
        Pago.objects.create(
            factura=factura,
            company_account=company_account,
            method=entry['method'],
            amount=entry['amount'],
            reference=entry['reference'],
            receipt_image=raw_entry.get('receipt_image') or '',
            verification_status=verification_status,
            verified_by=user if verification_status == Pago.VerificationStatus.APROBADO else None,
            verified_at=timezone.now() if verification_status == Pago.VerificationStatus.APROBADO else None,
            exchange_rate_bs=applied_rate_bs,
            note=entry['note'],
            recorded_by=user,
        )

    _recalculate_factura_paid_state(factura, user)
    return factura


def _recalculate_factura_paid_state(factura, user):
    approved_total = (
        factura.pagos.filter(verification_status=Pago.VerificationStatus.APROBADO)
        .aggregate(total=Sum('amount'))['total']
        or Decimal('0.00')
    ).quantize(_CENT, rounding=ROUND_HALF_UP)

    factura.paid_amount = approved_total
    if approved_total >= factura.total:
        factura.status = Factura.Status.PAGADA
        factura.paid_at = factura.paid_at or timezone.now()
    elif approved_total > Decimal('0.00'):
        factura.status = Factura.Status.ABONADA
        factura.paid_at = None
    else:
        factura.status = Factura.Status.EMITIDA
        factura.paid_at = None
    factura.save(update_fields=['paid_amount', 'status', 'paid_at'])

    if factura.status == Factura.Status.PAGADA and factura.repair_order_id:
        Order.objects.filter(
            repair_order_id=factura.repair_order_id,
            origin=Order.Origin.REPAIR,
            status=Order.Status.APPROVED,
        ).update(
            status=Order.Status.PAID,
            paid_by=user,
            paid_at=factura.paid_at,
            updated_at=factura.paid_at,
        )


@transaction.atomic
def verify_pago(*, pago_id, decision, user):
    _require_cashier(user)
    if decision not in (
        Pago.VerificationStatus.APROBADO,
        Pago.VerificationStatus.RECHAZADO,
    ):
        raise ValidationError('Estado de verificación inválido.')
    try:
        pago = Pago.objects.select_for_update().select_related('factura').get(pk=pago_id)
    except Pago.DoesNotExist as exc:
        raise ValidationError('El pago no existe.') from exc

    pago.verification_status = decision
    pago.verified_by = user
    pago.verified_at = timezone.now()
    pago.save(update_fields=['verification_status', 'verified_by', 'verified_at'])

    factura = Factura.objects.select_for_update().get(pk=pago.factura_id)
    _recalculate_factura_paid_state(factura, user)
    return pago


@transaction.atomic
def issue_store_order_factura(*, order, user, payments=None):
    _require_cashier(user)
    existing = Factura.objects.filter(store_order=order).first()
    if existing:
        return existing

    customer = order.customer
    customer_name = ''
    customer_phone = ''
    customer_email = ''
    if customer:
        customer_name = customer.get_full_name() or customer.get_username()
        customer_email = customer.email or ''
        perfil = getattr(customer, 'perfil', None)
        customer_phone = getattr(perfil, 'telefono', '') or ''

    current_rate = ExchangeRate.current()
    factura = Factura.objects.create(
        workshop=order.workshop,
        store_order=order,
        customer=customer,
        customer_name=customer_name,
        customer_phone=customer_phone,
        customer_email=customer_email,
        subtotal=order.subtotal,
        discount=order.discount,
        iva_percentage=order.iva_percentage,
        tax_exempt=order.tax_exempt,
        tax_amount=order.tax_amount,
        total=order.total,
        paid_amount=Decimal('0.00'),
        exchange_rate_bs=current_rate.rate_bs if current_rate else None,
        status=Factura.Status.EMITIDA,
        issued_by=user,
    )
    if payments is None:
        payments = [{
            'method': order.reported_payment_method or Pago.Method.EFECTIVO_USD,
            'amount': order.total,
            'reference': order.reported_payment_reference or '',
            'note': order.reported_payment_note or '',
            'company_account': order.reported_company_account,
            'receipt_image': order.reported_receipt_image,
        }]
    else:
        for p in payments:
            if not p.get('company_account') and not p.get('company_account_id') and order.reported_company_account_id:
                p['company_account'] = order.reported_company_account
            if not p.get('receipt_image') and order.reported_receipt_image:
                p['receipt_image'] = order.reported_receipt_image
    return register_factura_payments(
        factura=factura,
        payments=payments,
        user=user,
        allow_partial=False,
    )


@transaction.atomic
def settle_repair_order(
    *,
    repair_order,
    user,
    discount=Decimal('0.00'),
    tax_exempt=False,
    payments=None,
    allow_partial=True,
):
    _require_cashier(user)
    factura = Factura.objects.select_for_update().filter(repair_order=repair_order).first()
    if factura:
        if not payments:
            raise ValidationError('Indica el monto y la forma de pago del abono.')
        return register_factura_payments(
            factura=factura,
            payments=payments,
            user=user,
            allow_partial=allow_partial,
        )

    manual_items = list(repair_order.items_presupuesto.filter(aprobado_cliente=True))
    store_items = list(
        OrderItem.objects.filter(
            order__repair_order=repair_order,
            order__origin=Order.Origin.REPAIR,
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        )
    )
    if not manual_items and not store_items:
        raise ValidationError(
            'La orden no tiene partidas de presupuesto ni repuestos aprobados para facturar.'
        )

    line_amounts = [item.subtotal for item in manual_items] + [
        item.line_total for item in store_items
    ]
    iva_percentage = (
        WorkshopTaxConfiguration.objects.filter(workshop=repair_order.taller)
        .values_list('iva_percentage', flat=True)
        .first()
        or Decimal('0.00')
    )
    totals = calculate_order_totals(
        line_amounts=line_amounts,
        discount=discount,
        iva_percentage=iva_percentage,
        tax_exempt=tax_exempt,
    )

    customer = repair_order.cliente
    customer_email = customer.email if customer else ''
    customer_phone = (
        (getattr(getattr(customer, 'perfil', None), 'telefono', '') or '')
        if customer
        else (repair_order.telefono_cliente_walkin or '')
    )

    current_rate = ExchangeRate.current()
    factura = Factura.objects.create(
        workshop=repair_order.taller,
        repair_order=repair_order,
        customer=customer,
        customer_name=repair_order.cliente_efectivo,
        customer_phone=customer_phone,
        customer_email=customer_email,
        subtotal=totals['subtotal'],
        discount=totals['discount'],
        iva_percentage=totals['iva_percentage'],
        tax_exempt=totals['tax_exempt'],
        tax_amount=totals['tax_amount'],
        total=totals['total'],
        paid_amount=Decimal('0.00'),
        exchange_rate_bs=current_rate.rate_bs if current_rate else None,
        status=Factura.Status.EMITIDA,
        issued_by=user,
    )
    if payments:
        return register_factura_payments(
            factura=factura,
            payments=payments,
            user=user,
            allow_partial=allow_partial,
        )
    return factura
