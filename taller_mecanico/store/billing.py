from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import PerfilUsuario
from accounts.permissions import es_admin_operativo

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
    if not es_admin_operativo(user):
        raise PermissionDenied


def _parse_optional_decimal(raw_value, *, label):
    text = str(raw_value or '').strip().replace(',', '.')
    if not text:
        return None
    try:
        val = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f'El {label} debe ser un número válido.') from exc
    if not val.is_finite() or val < 0:
        raise ValidationError(f'El {label} no puede ser negativo.')
    return val.quantize(_CENT, rounding=ROUND_HALF_UP)


def parse_payment_date(raw_value):
    text = str(raw_value or '').strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError('La fecha del pago no es válida.') from exc
    if parsed > timezone.localdate():
        raise ValidationError('La fecha del pago no puede ser futura.')
    return parsed


def validate_receipt_file(uploaded_file):
    if not uploaded_file:
        return
    ext = Path(getattr(uploaded_file, 'name', '')).suffix.lower()
    if ext and ext not in {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}:
        raise ValidationError('El comprobante debe ser una imagen (.jpg, .png, .webp) o .pdf.')


def validate_unique_payment_reference(reference, *, exclude_order_id=None):
    ref = (reference or '').strip()
    if not ref:
        return ''
    if ref.isdigit() and not (6 <= len(ref) <= 12):
        raise ValidationError('El número de referencia debe tener entre 6 y 12 dígitos.')
    pago_exists = Pago.objects.filter(reference__iexact=ref).exists()
    order_qs = Order.objects.filter(reported_payment_reference__iexact=ref)
    if exclude_order_id:
        order_qs = order_qs.exclude(pk=exclude_order_id)
    if pago_exists or order_qs.exists():
        raise ValidationError(f'La referencia "{ref}" ya fue registrada anteriormente.')
    return ref


def convert_currency_to_usd(*, currency, raw_amount, default_usd):
    curr = (currency or 'USD').strip().upper()
    if curr not in {'USD', 'BS'}:
        curr = 'USD'
    if not str(raw_amount or '').strip():
        return curr, None, Decimal(str(default_usd)).quantize(_CENT, rounding=ROUND_HALF_UP)
    parsed = _parse_positive_amount(raw_amount, label='monto de pago')
    if curr == 'BS':
        rate = ExchangeRate.current()
        if not rate or rate.rate_bs <= 0:
            raise ValidationError('No hay tasa BCV vigente para convertir el monto en Bs.')
        usd_amount = (parsed / rate.rate_bs).quantize(_CENT, rounding=ROUND_HALF_UP)
        return 'BS', parsed, usd_amount
    return 'USD', parsed, parsed


def parse_payments_from_post(post_data, *, default_amount, files_data=None):
    """Parse 1 or 2 payment lines from a checkout POST, defaulting to full cash if omitted."""
    method_1 = (post_data.get('payment_method') or '').strip()
    raw_amount_1 = (post_data.get('payment_amount') or '').strip()
    currency_1 = (post_data.get('payment_currency') or 'USD').strip().upper()
    ref_1 = (post_data.get('payment_reference') or '').strip()
    note_1 = (post_data.get('payment_note') or '').strip()
    account_id_1 = (post_data.get('company_account') or '').strip()
    receipt_1 = files_data.get('receipt_image') if files_data else None
    validate_receipt_file(receipt_1)

    payment_date_1 = parse_payment_date(post_data.get('payment_date'))
    issuing_bank_1 = (post_data.get('issuing_bank') or '').strip()
    sender_contact_1 = (post_data.get('sender_contact') or '').strip()
    sender_name_1 = (post_data.get('sender_name') or '').strip()
    bill_serials_1 = (post_data.get('bill_serials') or '').strip()
    tendered_1 = _parse_optional_decimal(post_data.get('tendered_amount'), label='monto entregado')
    change_1 = _parse_optional_decimal(post_data.get('change_amount'), label='vuelto')
    bills_verified_1 = post_data.get('bills_verified') in {'on', '1', 'true', 'True'}
    pos_card_type_1 = (post_data.get('pos_card_type') or '').strip()
    pos_card_last4_1 = (post_data.get('pos_card_last4') or '').strip()[:4]
    pos_lot_1 = (post_data.get('pos_lot_number') or '').strip()
    pos_approval_1 = (post_data.get('pos_approval_code') or '').strip()

    if not method_1 and not raw_amount_1:
        return [{
            'method': Pago.Method.EFECTIVO_USD,
            'amount': Decimal(str(default_amount)).quantize(_CENT, rounding=ROUND_HALF_UP),
            'currency': 'USD',
            'original_amount': None,
            'reference': '',
            'note': '',
            'company_account_id': account_id_1 or None,
            'receipt_image': receipt_1,
        }]

    payments = []
    if method_1 or raw_amount_1:
        curr_1, orig_1, amount_1 = convert_currency_to_usd(
            currency=currency_1,
            raw_amount=raw_amount_1,
            default_usd=default_amount,
        )
        if tendered_1 is not None and change_1 is None:
            change_1 = max(Decimal('0.00'), (tendered_1 - amount_1).quantize(_CENT, rounding=ROUND_HALF_UP))
        payments.append({
            'method': method_1 or Pago.Method.EFECTIVO_USD,
            'amount': amount_1,
            'currency': curr_1,
            'original_amount': orig_1,
            'reference': ref_1,
            'note': note_1,
            'company_account_id': account_id_1 or None,
            'receipt_image': receipt_1,
            'payment_date': payment_date_1,
            'issuing_bank': issuing_bank_1,
            'sender_contact': sender_contact_1,
            'sender_name': sender_name_1,
            'bill_serials': bill_serials_1,
            'tendered_amount': tendered_1,
            'change_amount': change_1,
            'bills_verified': bills_verified_1,
            'pos_card_type': pos_card_type_1,
            'pos_card_last4': pos_card_last4_1,
            'pos_lot_number': pos_lot_1,
            'pos_approval_code': pos_approval_1,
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
            'currency': 'USD',
            'original_amount': amount_2.quantize(_CENT, rounding=ROUND_HALF_UP),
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
            currency=raw_entry.get('currency') or 'USD',
            original_amount=raw_entry.get('original_amount'),
            payment_date=raw_entry.get('payment_date'),
            issuing_bank=(raw_entry.get('issuing_bank') or '')[:80],
            sender_contact=(raw_entry.get('sender_contact') or '')[:120],
            sender_name=(raw_entry.get('sender_name') or '')[:120],
            bill_serials=(raw_entry.get('bill_serials') or '')[:255],
            tendered_amount=raw_entry.get('tendered_amount'),
            change_amount=raw_entry.get('change_amount'),
            bills_verified=bool(raw_entry.get('bills_verified')),
            pos_card_type=(raw_entry.get('pos_card_type') or '')[:20],
            pos_card_last4=(raw_entry.get('pos_card_last4') or '')[:4],
            pos_lot_number=(raw_entry.get('pos_lot_number') or '')[:20],
            pos_approval_code=(raw_entry.get('pos_approval_code') or '')[:30],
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
            'currency': order.reported_currency or 'USD',
            'original_amount': order.reported_amount,
            'payment_date': order.reported_payment_date,
            'issuing_bank': order.reported_issuing_bank or '',
            'sender_contact': order.reported_sender_contact or '',
            'sender_name': order.reported_sender_name or '',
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
