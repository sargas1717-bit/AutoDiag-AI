from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from accounts.models import PerfilUsuario
from accounts.permissions import es_admin_jefe, es_admin_operativo, rol_de
from workshop.models import OrdenFalla as OrderRepairModel

from .models import (
    InventoryMovement,
    Order,
    OrderItem,
    Product,
    WorkshopStock,
    WorkshopTaxConfiguration,
)

_CENT = Decimal('0.01')
_PERCENT_BASE = Decimal('100')


def calculate_order_totals(*, line_amounts, discount, iva_percentage, tax_exempt):
    try:
        amounts = [Decimal(str(amount)) for amount in line_amounts]
        discount_amount = Decimal(str(discount)).quantize(_CENT, rounding=ROUND_HALF_UP)
        tax_rate = Decimal(str(iva_percentage)).quantize(_CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError('Los importes de la venta deben ser válidos.') from exc

    if any(not amount.is_finite() or amount < 0 for amount in amounts):
        raise ValidationError('Los importes de las líneas deben ser válidos.')
    if not discount_amount.is_finite() or discount_amount < 0:
        raise ValidationError({'discount': 'El descuento debe ser un importe válido y no negativo.'})
    if not tax_rate.is_finite() or not Decimal('0.00') <= tax_rate <= Decimal('100.00'):
        raise ValidationError({'iva_percentage': 'El porcentaje de IVA debe estar entre 0 y 100.'})

    subtotal = sum(amounts, Decimal('0.00')).quantize(_CENT, rounding=ROUND_HALF_UP)
    if discount_amount > subtotal:
        raise ValidationError({'discount': 'El descuento no puede superar el subtotal.'})

    taxable_amount = subtotal - discount_amount
    tax_amount = Decimal('0.00')
    if not tax_exempt:
        tax_amount = (
            taxable_amount * tax_rate / _PERCENT_BASE
        ).quantize(_CENT, rounding=ROUND_HALF_UP)
    return {
        'subtotal': subtotal,
        'discount': discount_amount,
        'iva_percentage': tax_rate,
        'tax_exempt': bool(tax_exempt),
        'tax_amount': tax_amount,
        'total': (taxable_amount + tax_amount).quantize(
            _CENT,
            rounding=ROUND_HALF_UP,
        ),
    }


def update_order_totals(order):
    approved_items = order.items.filter(
        approval_status=OrderItem.ApprovalStatus.APPROVED,
    )
    totals = calculate_order_totals(
        line_amounts=[item.line_total for item in approved_items],
        discount=order.discount,
        iva_percentage=order.iva_percentage,
        tax_exempt=order.tax_exempt,
    )
    for field, value in totals.items():
        setattr(order, field, value)
    return totals


def _require_cashier(user):
    if not es_admin_operativo(user):
        raise PermissionDenied


def _collect_approved_order(order, user, payments=None):
    if order.status != Order.Status.APPROVED:
        raise ValidationError('Solo se pueden cobrar órdenes aprobadas.')
    if order.origin not in (
        Order.Origin.DIRECT,
        Order.Origin.CLIENT_REQUEST,
    ):
        raise ValidationError('Esta orden no se cobra desde la tienda.')

    items = list(
        order.items.filter(
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        ).select_related('product')
    )
    if not items:
        raise ValidationError('La orden no tiene productos aprobados para cobrar.')

    update_order_totals(order)
    order.save(update_fields=[
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])

    from .billing import issue_store_order_factura

    issue_store_order_factura(order=order, user=user, payments=payments)

    for item in items:
        if item.stock_debited_at:
            continue
        stock = WorkshopStock.objects.filter(
            product_id=item.product_id,
            workshop_id=order.workshop_id,
        ).first()
        if not stock:
            raise InsufficientStockError(
                f'No hay existencia de {item.description_snapshot} en este taller.'
            )
        record_inventory_movement(
            stock=stock,
            movement_type=InventoryMovement.MovementType.SALE,
            quantity=item.quantity,
            reason=f'Cobro de orden de tienda #{order.pk}',
            user=user,
            order_item=item,
        )

    order.status = Order.Status.PAID
    order.paid_by = user
    order.paid_at = timezone.now()
    order.save(update_fields=['status', 'paid_by', 'paid_at', 'updated_at'])
    return order


@transaction.atomic
def collect_client_order(*, order_id, user, payments=None):
    _require_cashier(user)
    try:
        order = Order.objects.select_for_update().get(
            pk=order_id,
            origin=Order.Origin.CLIENT_REQUEST,
        )
    except Order.DoesNotExist as exc:
        raise ValidationError('La solicitud de compra no existe.') from exc
    return _collect_approved_order(order, user, payments=payments)


@transaction.atomic
def create_direct_sale(
    *,
    user,
    workshop,
    cart_items,
    discount=Decimal('0.00'),
    tax_exempt=False,
    customer=None,
    payments=None,
):
    _require_cashier(user)
    if not cart_items:
        raise ValidationError('La venta no contiene productos.')
    if customer and rol_de(customer) != PerfilUsuario.Rol.CLIENTE:
        raise ValidationError('El cliente seleccionado no es válido.')

    workshop_id = workshop.pk if hasattr(workshop, 'pk') else workshop
    tax_percentage = WorkshopTaxConfiguration.objects.filter(
        workshop_id=workshop_id,
    ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
    order = Order.objects.create(
        workshop_id=workshop_id,
        customer=customer,
        created_by=user,
        origin=Order.Origin.DIRECT,
        status=Order.Status.APPROVED,
        discount=discount,
        iva_percentage=tax_percentage,
        tax_exempt=tax_exempt,
    )
    line_amounts = []
    for product_id, raw_quantity in cart_items.items():
        try:
            quantity = Decimal(str(raw_quantity))
            product = Product.objects.get(pk=product_id, is_active=True)
        except (InvalidOperation, Product.DoesNotExist) as exc:
            raise ValidationError(
                'Un producto de la venta ya no está disponible.'
            ) from exc
        if not quantity.is_finite() or quantity <= 0:
            raise ValidationError('La cantidad debe ser mayor que cero.')
        stock = WorkshopStock.objects.filter(
            product=product,
            workshop_id=workshop_id,
        ).first()
        if not stock or stock.quantity < quantity:
            raise InsufficientStockError(
                f'Existencia insuficiente para {product.name}.'
            )
        OrderItem.objects.create(
            order=order,
            product=product,
            sku_snapshot=product.sku,
            description_snapshot=product.name,
            quantity=quantity,
            unit_price=product.sale_price,
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        )
        line_amounts.append(quantity * product.sale_price)

    totals = calculate_order_totals(
        line_amounts=line_amounts,
        discount=discount,
        iva_percentage=tax_percentage,
        tax_exempt=tax_exempt,
    )
    for field, value in totals.items():
        setattr(order, field, value)
    order.save(update_fields=[
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])

    return _collect_approved_order(order, user, payments=payments)


class InsufficientStockError(ValidationError):
    pass


_INCOMING_MOVEMENTS = {
    InventoryMovement.MovementType.RECEIPT,
    InventoryMovement.MovementType.RETURN,
    InventoryMovement.MovementType.ADJUSTMENT_IN,
}
_ADMIN_ONLY_MOVEMENTS = {
    InventoryMovement.MovementType.RECEIPT,
    InventoryMovement.MovementType.RETURN,
    InventoryMovement.MovementType.ADJUSTMENT_IN,
    InventoryMovement.MovementType.ADJUSTMENT_OUT,
}
_DEDUCTING_MOVEMENTS = {
    InventoryMovement.MovementType.SALE,
    InventoryMovement.MovementType.REPAIR_CONSUMPTION,
}


def _validate_movement_permission(user, movement_type):
    if not user or not user.is_authenticated:
        raise PermissionDenied

    role = rol_de(user)
    if movement_type in _ADMIN_ONLY_MOVEMENTS:
        if not es_admin_operativo(user):
            raise PermissionDenied
    elif movement_type == InventoryMovement.MovementType.SALE:
        if role not in (
            PerfilUsuario.Rol.ADMIN_SISTEMA,
            PerfilUsuario.Rol.ADMIN,
            PerfilUsuario.Rol.ASESOR,
        ):
            raise PermissionDenied
    elif movement_type == InventoryMovement.MovementType.REPAIR_CONSUMPTION:
        if role not in (
            PerfilUsuario.Rol.CLIENTE,
            PerfilUsuario.Rol.ADMIN,
            PerfilUsuario.Rol.ASESOR,
        ):
            raise PermissionDenied


def _validate_order_item(stock, movement_type, order_item, user, repair_order):
    if movement_type not in _DEDUCTING_MOVEMENTS and order_item is None:
        return None, repair_order
    if order_item is None:
        raise ValidationError('Este movimiento requiere una línea de orden.')

    try:
        item = (
            OrderItem.objects.select_related('order', 'order__repair_order')
            .get(pk=order_item.pk)
        )
    except OrderItem.DoesNotExist as exc:
        raise ValidationError('La línea de orden no existe.') from exc

    if item.product_id != stock.product_id or item.order.workshop_id != stock.workshop_id:
        raise ValidationError('La línea de orden no corresponde a esta existencia.')
    if item.approval_status != OrderItem.ApprovalStatus.APPROVED:
        raise ValidationError('Solo se puede descontar stock de una línea aprobada.')
    if item.stock_debited_at:
        raise ValidationError('El stock de esta línea ya fue descontado.')

    if movement_type == InventoryMovement.MovementType.REPAIR_CONSUMPTION:
        repair_order = item.order.repair_order
        if not repair_order:
            raise PermissionDenied
        if repair_order.cliente_id:
            if repair_order.cliente_id != user.pk:
                raise PermissionDenied
        elif not es_admin_operativo(user):
            raise PermissionDenied
    elif repair_order and item.order.repair_order_id != repair_order.pk:
        raise ValidationError('La orden de reparación no coincide con la línea.')

    return item, repair_order


@transaction.atomic
def record_inventory_movement(
    *,
    stock,
    movement_type,
    quantity,
    reason,
    user,
    order_item=None,
    repair_order=None,
):
    try:
        movement_type = InventoryMovement.MovementType(movement_type)
        amount = Decimal(str(quantity))
    except (ValueError, InvalidOperation) as exc:
        raise ValidationError('Tipo o cantidad de movimiento inválidos.') from exc

    if not amount.is_finite() or amount <= 0:
        raise ValidationError({'quantity': 'La cantidad debe ser mayor que cero.'})
    if not reason or not reason.strip():
        raise ValidationError({'reason': 'Indica el motivo del movimiento.'})

    _validate_movement_permission(user, movement_type)

    stock_id = stock.pk if isinstance(stock, WorkshopStock) else stock
    try:
        stock = WorkshopStock.objects.get(pk=stock_id)
    except WorkshopStock.DoesNotExist as exc:
        raise ValidationError('La existencia no existe.') from exc

    item, repair_order = _validate_order_item(
        stock,
        movement_type,
        order_item,
        user,
        repair_order,
    )

    now = timezone.now()
    delta = amount if movement_type in _INCOMING_MOVEMENTS else -amount
    balance_updates = {
        'quantity': F('quantity') + delta,
        'updated_at': now,
    }
    balances = WorkshopStock.objects.filter(pk=stock.pk)
    if delta < 0:
        balances = balances.filter(quantity__gte=amount)

    if balances.update(**balance_updates) != 1:
        raise InsufficientStockError('No hay suficiente existencia en este taller.')

    if movement_type in _DEDUCTING_MOVEMENTS:
        updated_items = OrderItem.objects.filter(
            pk=item.pk,
            stock_debited_at__isnull=True,
        ).update(stock_debited_at=now)
        if updated_items != 1:
            raise ValidationError('El stock de esta línea ya fue descontado.')

    movement = InventoryMovement.objects.create(
        stock=stock,
        movement_type=movement_type,
        quantity=amount,
        reason=reason.strip(),
        created_by=user,
        order_item=item,
        repair_order=repair_order,
    )
    return movement


@transaction.atomic
def create_client_order(
    *,
    user,
    workshop,
    cart_items,
    reported_payment_method='',
    reported_payment_reference='',
    reported_payment_note='',
    reported_company_account=None,
    reported_receipt_image=None,
    reported_currency='USD',
    reported_amount=None,
    reported_payment_date=None,
    reported_issuing_bank='',
    reported_sender_contact='',
    reported_sender_name='',
):
    if not user or not user.is_authenticated or rol_de(user) != PerfilUsuario.Rol.CLIENTE:
        raise PermissionDenied
    if not cart_items:
        raise ValidationError('El carrito está vacío.')

    tax_percentage = WorkshopTaxConfiguration.objects.filter(
        workshop=workshop,
    ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
    order = Order.objects.create(
        workshop=workshop,
        customer=user,
        created_by=user,
        origin=Order.Origin.CLIENT_REQUEST,
        status=Order.Status.PENDING_APPROVAL,
        iva_percentage=tax_percentage,
        reported_payment_method=reported_payment_method,
        reported_payment_reference=reported_payment_reference[:80],
        reported_payment_note=reported_payment_note[:200],
        reported_company_account=reported_company_account,
        reported_currency=(reported_currency or 'USD')[:5],
        reported_amount=reported_amount,
        reported_payment_date=reported_payment_date,
        reported_issuing_bank=reported_issuing_bank[:80],
        reported_sender_contact=reported_sender_contact[:120],
        reported_sender_name=reported_sender_name[:120],
        reported_receipt_image=reported_receipt_image or '',
    )

    for product_id, quantity in cart_items.items():
        try:
            amount = Decimal(str(quantity))
            product = Product.objects.get(pk=product_id, is_active=True)
        except (InvalidOperation, Product.DoesNotExist) as exc:
            raise ValidationError('Un producto del carrito ya no está disponible.') from exc
        if not amount.is_finite() or amount <= 0:
            raise ValidationError('La cantidad debe ser mayor que cero.')
        stock = WorkshopStock.objects.filter(
            product=product,
            workshop=workshop,
        ).first()
        if not stock or stock.quantity < amount:
            raise InsufficientStockError(
                f'Existencia insuficiente para {product.name}.'
            )
        OrderItem.objects.create(
            order=order,
            product=product,
            sku_snapshot=product.sku,
            description_snapshot=product.name,
            quantity=amount,
            unit_price=product.sale_price,
            approval_status=OrderItem.ApprovalStatus.PENDING_STAFF,
        )

    return order


@transaction.atomic
def review_client_order_item(*, order_id, item_id, decision, user):
    if not es_admin_operativo(user):
        raise PermissionDenied
    if decision not in (
        OrderItem.ApprovalStatus.APPROVED,
        OrderItem.ApprovalStatus.REJECTED,
    ):
        raise ValidationError('La decisión de revisión no es válida.')

    try:
        order = Order.objects.select_for_update().get(
            pk=order_id,
            origin=Order.Origin.CLIENT_REQUEST,
        )
        item = order.items.select_for_update().get(pk=item_id)
    except (Order.DoesNotExist, OrderItem.DoesNotExist) as exc:
        raise ValidationError('La solicitud o línea no existe.') from exc

    if order.status != Order.Status.PENDING_APPROVAL:
        raise ValidationError('La solicitud ya no está pendiente de revisión.')
    if item.approval_status != OrderItem.ApprovalStatus.PENDING_STAFF:
        raise ValidationError('La línea ya fue revisada.')

    if decision == OrderItem.ApprovalStatus.APPROVED:
        stock = WorkshopStock.objects.filter(
            product=item.product,
            workshop=order.workshop,
            quantity__gte=item.quantity,
        ).first()
        if not stock:
            raise InsufficientStockError(
                f'Existencia insuficiente para {item.description_snapshot}.'
            )

    item.approval_status = decision
    item.decided_by = user
    item.decided_at = timezone.now()
    item.save(update_fields=['approval_status', 'decided_by', 'decided_at'])

    remaining = order.items.filter(
        approval_status=OrderItem.ApprovalStatus.PENDING_STAFF,
    ).exists()
    has_approved_items = order.items.filter(
        approval_status=OrderItem.ApprovalStatus.APPROVED,
    ).exists()
    if remaining:
        order.status = Order.Status.PENDING_APPROVAL
    elif has_approved_items:
        order.status = Order.Status.APPROVED
    else:
        order.status = Order.Status.CANCELLED
    update_order_totals(order)
    order.save(update_fields=[
        'status',
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])
    return item


@transaction.atomic
def client_add_repair_item(*, repair_order_id, product_id, quantity, user):
    """Allow the owning client to directly add an in-stock store product to their repair order."""
    if not user or not user.is_authenticated or rol_de(user) != PerfilUsuario.Rol.CLIENTE:
        raise PermissionDenied

    try:
        repair_order = (
            OrderRepairModel.objects.select_for_update()
            .select_related('taller', 'cliente')
            .get(pk=repair_order_id)
        )
    except OrderRepairModel.DoesNotExist as exc:
        raise ValidationError('La orden de reparación no existe.') from exc
    if repair_order.cliente_id != user.pk:
        raise PermissionDenied
    if repair_order.estado == 'ENTREGADO':
        raise ValidationError('No se pueden agregar repuestos a una orden entregada.')

    try:
        amount = Decimal(str(quantity))
        product = Product.objects.get(pk=product_id, is_active=True)
    except (InvalidOperation, Product.DoesNotExist) as exc:
        raise ValidationError('El producto o la cantidad no son válidos.') from exc
    if not amount.is_finite() or amount <= 0:
        raise ValidationError({'quantity': 'La cantidad debe ser mayor que cero.'})

    stock = WorkshopStock.objects.filter(
        product=product,
        workshop=repair_order.taller,
    ).first()
    if not stock or stock.quantity < amount:
        raise InsufficientStockError(
            f'No hay existencia suficiente de {product.name} en este taller.'
        )

    store_order = (
        Order.objects.select_for_update()
        .filter(
            repair_order=repair_order,
            origin=Order.Origin.REPAIR,
            status__in=(Order.Status.PENDING_APPROVAL, Order.Status.APPROVED),
        )
        .first()
    )
    if not store_order:
        tax_percentage = WorkshopTaxConfiguration.objects.filter(
            workshop=repair_order.taller,
        ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
        store_order = Order.objects.create(
            workshop=repair_order.taller,
            customer=user,
            repair_order=repair_order,
            created_by=user,
            origin=Order.Origin.REPAIR,
            status=Order.Status.APPROVED,
            iva_percentage=tax_percentage,
        )

    item = OrderItem.objects.create(
        order=store_order,
        product=product,
        sku_snapshot=product.sku,
        description_snapshot=product.name,
        quantity=amount,
        unit_price=product.sale_price,
        approval_status=OrderItem.ApprovalStatus.APPROVED,
        decided_by=user,
        decided_at=timezone.now(),
    )
    record_inventory_movement(
        stock=stock,
        movement_type=InventoryMovement.MovementType.REPAIR_CONSUMPTION,
        quantity=amount,
        reason=f'Repuesto elegido por cliente para orden {repair_order.codigo_orden}',
        user=user,
        order_item=item,
        repair_order=repair_order,
    )
    pending = store_order.items.filter(
        approval_status=OrderItem.ApprovalStatus.PENDING_CUSTOMER,
    ).exists()
    store_order.status = (
        Order.Status.PENDING_APPROVAL if pending else Order.Status.APPROVED
    )
    update_order_totals(store_order)
    store_order.save(update_fields=[
        'status',
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])
    return item


@transaction.atomic
def propose_repair_item(*, repair_order_id, product_id, quantity, user):
    if not user or not user.is_authenticated:
        raise PermissionDenied
    is_operativo = es_admin_operativo(user)
    if not is_operativo and rol_de(user) != PerfilUsuario.Rol.MECANICO:
        raise PermissionDenied

    try:
        repair_order = (
            OrderRepairModel.objects.select_for_update()
            .select_related('taller', 'cliente')
            .get(pk=repair_order_id)
        )
    except OrderRepairModel.DoesNotExist as exc:
        raise ValidationError('La orden de reparación no existe.') from exc
    if not is_operativo and repair_order.mecanico_asignado_id != user.pk:
        raise PermissionDenied
    if repair_order.estado == 'ENTREGADO':
        raise ValidationError('No se pueden agregar repuestos a una orden entregada.')

    try:
        amount = Decimal(str(quantity))
        product = Product.objects.get(pk=product_id, is_active=True)
    except (InvalidOperation, Product.DoesNotExist) as exc:
        raise ValidationError('El producto o la cantidad no son válidos.') from exc
    if not amount.is_finite() or amount <= 0:
        raise ValidationError({'quantity': 'La cantidad debe ser mayor que cero.'})

    stock = WorkshopStock.objects.filter(
        product=product,
        workshop=repair_order.taller,
    ).first()
    if not stock or stock.quantity < amount:
        raise InsufficientStockError(
            f'No hay existencia suficiente de {product.name} en este taller.'
        )

    store_order = (
        Order.objects.select_for_update()
        .filter(
            repair_order=repair_order,
            origin=Order.Origin.REPAIR,
            status__in=(Order.Status.PENDING_APPROVAL, Order.Status.APPROVED),
        )
        .first()
    )
    if not store_order:
        tax_percentage = WorkshopTaxConfiguration.objects.filter(
            workshop=repair_order.taller,
        ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
        store_order = Order.objects.create(
            workshop=repair_order.taller,
            customer=repair_order.cliente,
            repair_order=repair_order,
            created_by=user,
            origin=Order.Origin.REPAIR,
            status=Order.Status.PENDING_APPROVAL,
            iva_percentage=tax_percentage,
        )
    elif store_order.status != Order.Status.PENDING_APPROVAL:
        store_order.status = Order.Status.PENDING_APPROVAL
        store_order.save(update_fields=['status', 'updated_at'])

    item = OrderItem.objects.create(
        order=store_order,
        product=product,
        sku_snapshot=product.sku,
        description_snapshot=product.name,
        quantity=amount,
        unit_price=product.sale_price,
        approval_status=OrderItem.ApprovalStatus.PENDING_CUSTOMER,
    )
    update_order_totals(store_order)
    store_order.save(update_fields=[
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])
    return item


@transaction.atomic
def decide_repair_item(*, order_id, item_id, decision, user):
    if not user or not user.is_authenticated:
        raise PermissionDenied
    role = rol_de(user)
    if role not in (
        PerfilUsuario.Rol.CLIENTE,
        PerfilUsuario.Rol.ADMIN,
        PerfilUsuario.Rol.ASESOR,
    ):
        raise PermissionDenied
    if decision not in (
        OrderItem.ApprovalStatus.APPROVED,
        OrderItem.ApprovalStatus.REJECTED,
    ):
        raise ValidationError('La decisión del cliente no es válida.')

    try:
        order = (
            Order.objects.select_for_update()
            .select_related('repair_order')
            .get(pk=order_id, origin=Order.Origin.REPAIR)
        )
        item = order.items.select_for_update().get(pk=item_id)
    except (Order.DoesNotExist, OrderItem.DoesNotExist) as exc:
        raise ValidationError('La orden o el repuesto no existe.') from exc
    if not order.repair_order:
        raise PermissionDenied
    if order.repair_order.cliente_id:
        if role != PerfilUsuario.Rol.CLIENTE or order.customer_id != user.pk or order.repair_order.cliente_id != user.pk:
            raise PermissionDenied
    elif not es_admin_operativo(user):
        raise PermissionDenied
    if order.status != Order.Status.PENDING_APPROVAL:
        raise ValidationError('La solicitud ya no está pendiente de aprobación.')
    if item.approval_status != OrderItem.ApprovalStatus.PENDING_CUSTOMER:
        raise ValidationError('Este repuesto ya fue revisado.')

    item.approval_status = decision
    item.decided_by = user
    item.decided_at = timezone.now()
    item.save(update_fields=['approval_status', 'decided_by', 'decided_at'])

    if decision == OrderItem.ApprovalStatus.APPROVED:
        stock = WorkshopStock.objects.filter(
            product_id=item.product_id,
            workshop_id=order.workshop_id,
        ).first()
        if not stock:
            raise InsufficientStockError(
                f'No existe inventario de {item.description_snapshot} en este taller.'
            )
        record_inventory_movement(
            stock=stock,
            movement_type=InventoryMovement.MovementType.REPAIR_CONSUMPTION,
            quantity=item.quantity,
            reason=f'Repuesto aprobado para orden {order.repair_order.codigo_orden}',
            user=user,
            order_item=item,
            repair_order=order.repair_order,
        )

    pending = order.items.filter(
        approval_status=OrderItem.ApprovalStatus.PENDING_CUSTOMER,
    ).exists()
    approved = order.items.filter(
        approval_status=OrderItem.ApprovalStatus.APPROVED,
    ).exists()
    if pending:
        order.status = Order.Status.PENDING_APPROVAL
    elif approved:
        order.status = Order.Status.APPROVED
    else:
        order.status = Order.Status.CANCELLED
    update_order_totals(order)
    order.save(update_fields=[
        'status',
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])
    return item


@transaction.atomic
def client_add_repair_item(*, repair_order_id, product_id, quantity, user):
    """Allow the owning client to directly add an in-stock store product to their repair order."""
    if not user or not user.is_authenticated or rol_de(user) != PerfilUsuario.Rol.CLIENTE:
        raise PermissionDenied

    try:
        repair_order = (
            OrderRepairModel.objects.select_for_update()
            .select_related('taller', 'cliente')
            .get(pk=repair_order_id)
        )
    except OrderRepairModel.DoesNotExist as exc:
        raise ValidationError('La orden de reparación no existe.') from exc
    if repair_order.cliente_id != user.pk:
        raise PermissionDenied
    if repair_order.estado == 'ENTREGADO':
        raise ValidationError('No se pueden agregar repuestos a una orden entregada.')

    try:
        amount = Decimal(str(quantity))
        product = Product.objects.get(pk=product_id, is_active=True)
    except (InvalidOperation, Product.DoesNotExist) as exc:
        raise ValidationError('El producto o la cantidad no son válidos.') from exc
    if not amount.is_finite() or amount <= 0:
        raise ValidationError({'quantity': 'La cantidad debe ser mayor que cero.'})

    stock = WorkshopStock.objects.filter(
        product=product,
        workshop=repair_order.taller,
    ).first()
    if not stock or stock.quantity < amount:
        raise InsufficientStockError(
            f'No hay existencia suficiente de {product.name} en este taller.'
        )

    store_order = (
        Order.objects.select_for_update()
        .filter(
            repair_order=repair_order,
            origin=Order.Origin.REPAIR,
            status__in=(Order.Status.PENDING_APPROVAL, Order.Status.APPROVED),
        )
        .first()
    )
    if not store_order:
        tax_percentage = WorkshopTaxConfiguration.objects.filter(
            workshop=repair_order.taller,
        ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
        store_order = Order.objects.create(
            workshop=repair_order.taller,
            customer=user,
            repair_order=repair_order,
            created_by=user,
            origin=Order.Origin.REPAIR,
            status=Order.Status.APPROVED,
            iva_percentage=tax_percentage,
        )

    item = OrderItem.objects.create(
        order=store_order,
        product=product,
        sku_snapshot=product.sku,
        description_snapshot=product.name,
        quantity=amount,
        unit_price=product.sale_price,
        approval_status=OrderItem.ApprovalStatus.APPROVED,
        decided_by=user,
        decided_at=timezone.now(),
    )
    record_inventory_movement(
        stock=stock,
        movement_type=InventoryMovement.MovementType.REPAIR_CONSUMPTION,
        quantity=amount,
        reason=f'Repuesto elegido por cliente para orden {repair_order.codigo_orden}',
        user=user,
        order_item=item,
        repair_order=repair_order,
    )
    pending = store_order.items.filter(
        approval_status=OrderItem.ApprovalStatus.PENDING_CUSTOMER,
    ).exists()
    store_order.status = (
        Order.Status.PENDING_APPROVAL if pending else Order.Status.APPROVED
    )
    update_order_totals(store_order)
    store_order.save(update_fields=[
        'status',
        'subtotal',
        'discount',
        'iva_percentage',
        'tax_exempt',
        'tax_amount',
        'total',
        'updated_at',
    ])
    return item
