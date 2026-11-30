from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from workshop.models import OrdenFalla, Taller


class PaymentMethod(models.TextChoices):
    EFECTIVO_USD = 'efectivo_usd', 'Efectivo ($)'
    EFECTIVO_BS = 'efectivo_bs', 'Efectivo (Bs)'
    PAGO_MOVIL = 'pago_movil', 'Pago Móvil'
    TRANSFERENCIA = 'transferencia', 'Transferencia'
    PUNTO_VENTA = 'punto_venta', 'Punto de venta'
    ZELLE = 'zelle', 'Zelle'
    BINANCE = 'binance', 'Binance'
    OTRO = 'otro', 'Otro'


VENEZUELA_BANKS = [
    '0134 - Banesco',
    '0102 - Banco de Venezuela',
    '0105 - Mercantil',
    '0108 - BBVA Provincial',
    '0191 - BNC (Banco Nacional de Crédito)',
    '0172 - Bancamiga',
    '0163 - Banco del Tesoro',
    '0175 - Banco Bicentenario',
    '0115 - Banco Exterior',
    '0174 - Banplus',
    '0138 - Banco Plaza',
    '0151 - BFC Banco Fondo Común',
    '0171 - Banco Activo',
    '0104 - Venezolano de Crédito',
    'Otro',
]


class ProductCategory(models.Model):
    name = models.CharField('Nombre', max_length=80, unique=True)
    is_active = models.BooleanField('Activa', default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Categoría de producto'
        verbose_name_plural = 'Categorías de productos'

    def __str__(self):
        return self.name


class Product(models.Model):
    class Unit(models.TextChoices):
        PIECE = 'piece', 'Unidad'
        LITER = 'liter', 'Litro'
        KILOGRAM = 'kilogram', 'Kilogramo'
        SET = 'set', 'Juego'
        OTHER = 'other', 'Otro'

    name = models.CharField('Nombre', max_length=150)
    manufacturer = models.CharField('Fabricante', max_length=100, blank=True)
    sku = models.CharField('SKU', max_length=64, unique=True)
    category = models.ForeignKey(
        ProductCategory,
        on_delete=models.PROTECT,
        related_name='products',
        verbose_name='Categoría',
    )
    sale_price = models.DecimalField(
        'Precio de venta',
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    unit = models.CharField('Unidad', max_length=12, choices=Unit.choices, default=Unit.PIECE)
    image = models.ImageField('Imagen', upload_to='store/products/', blank=True)
    is_favorite = models.BooleanField('Favorito', default=False)
    is_active = models.BooleanField('Activo', default=True)
    created_at = models.DateTimeField('Creado', auto_now_add=True)
    updated_at = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        ordering = ['name', 'pk']
        verbose_name = 'Producto'
        verbose_name_plural = 'Productos'

    def __str__(self):
        return f'{self.name} ({self.sku})'

    def save(self, *args, **kwargs):
        if self.image and not getattr(self.image, '_committed', True):
            from .images import optimize_product_thumbnail

            optimized = optimize_product_thumbnail(self.image, sku=self.sku)
            self.image.save(optimized.name, optimized, save=False)
        super().save(*args, **kwargs)


class WorkshopStock(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='workshop_stocks',
        verbose_name='Producto',
    )
    workshop = models.ForeignKey(
        Taller,
        on_delete=models.PROTECT,
        related_name='product_stocks',
        verbose_name='Taller',
    )
    quantity = models.DecimalField(
        'Existencia',
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal('0.000'))],
        default=Decimal('0.000'),
    )
    updated_at = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        ordering = ['workshop__nombre', 'product__name']
        constraints = [
            models.UniqueConstraint(
                fields=['product', 'workshop'],
                name='store_unique_product_workshop_stock',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=0),
                name='store_workshop_stock_nonnegative',
            ),
        ]
        verbose_name = 'Existencia por taller'
        verbose_name_plural = 'Existencias por taller'

    def __str__(self):
        return f'{self.product} - {self.workshop}: {self.quantity} {self.product.get_unit_display()}'


class WorkshopTaxConfiguration(models.Model):
    workshop = models.OneToOneField(
        Taller,
        on_delete=models.CASCADE,
        related_name='store_tax_configuration',
        verbose_name='Taller',
    )
    iva_percentage = models.DecimalField(
        'Porcentaje de IVA',
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[
            MinValueValidator(Decimal('0.00')),
            MaxValueValidator(Decimal('100.00')),
        ],
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_tax_configurations_updated',
        verbose_name='Actualizado por',
    )
    updated_at = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        verbose_name = 'Configuración de impuestos por taller'
        verbose_name_plural = 'Configuraciones de impuestos por taller'

    def __str__(self):
        return f'{self.workshop}: IVA {self.iva_percentage}%'


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_APPROVAL = 'pendiente_aprobacion', 'Pendiente de aprobación'
        APPROVED = 'aprobada', 'Aprobada'
        PAID = 'pagada', 'Pagada'
        CANCELLED = 'cancelada', 'Cancelada'

    class Origin(models.TextChoices):
        DIRECT = 'direct', 'Venta directa'
        CLIENT_REQUEST = 'client_request', 'Solicitud de cliente'
        REPAIR = 'repair', 'Repuesto de reparación'

    workshop = models.ForeignKey(
        Taller,
        on_delete=models.PROTECT,
        related_name='store_orders',
        verbose_name='Taller',
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_orders',
        verbose_name='Cliente',
    )
    repair_order = models.ForeignKey(
        OrdenFalla,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='store_orders',
        verbose_name='Orden de reparación',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='store_orders_created',
        verbose_name='Creada por',
    )
    origin = models.CharField('Origen', max_length=20, choices=Origin.choices)
    status = models.CharField(
        'Estado', max_length=24, choices=Status.choices, default=Status.PENDING_APPROVAL
    )
    subtotal = models.DecimalField(
        'Subtotal', max_digits=12, decimal_places=2, default=Decimal('0.00')
    )
    discount = models.DecimalField(
        'Descuento',
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    iva_percentage = models.DecimalField(
        'IVA aplicado (%)',
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[
            MinValueValidator(Decimal('0.00')),
            MaxValueValidator(Decimal('100.00')),
        ],
    )
    tax_exempt = models.BooleanField('Exonerada de IVA', default=False)
    tax_amount = models.DecimalField(
        'Impuesto', max_digits=12, decimal_places=2, default=Decimal('0.00')
    )
    total = models.DecimalField(
        'Total', max_digits=12, decimal_places=2, default=Decimal('0.00')
    )
    reported_payment_method = models.CharField(
        'Forma de pago reportada',
        max_length=20,
        choices=PaymentMethod.choices,
        blank=True,
    )
    reported_payment_reference = models.CharField(
        'Referencia reportada', max_length=80, blank=True
    )
    reported_payment_note = models.CharField(
        'Nota de pago del cliente', max_length=200, blank=True
    )
    reported_company_account = models.ForeignKey(
        'CompanyPaymentAccount',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reported_orders',
        verbose_name='Cuenta receptora reportada',
    )
    reported_currency = models.CharField('Moneda reportada', max_length=5, default='USD', blank=True)
    reported_amount = models.DecimalField(
        'Monto reportado', max_digits=12, decimal_places=2, null=True, blank=True
    )
    reported_payment_date = models.DateField('Fecha de pago reportada', null=True, blank=True)
    reported_issuing_bank = models.CharField('Banco emisor', max_length=80, blank=True)
    reported_sender_contact = models.CharField('Teléfono / Correo origen', max_length=120, blank=True)
    reported_sender_name = models.CharField('Titular que envía', max_length=120, blank=True)
    reported_receipt_image = models.FileField(
        'Comprobante / Capture reportado',
        upload_to='store/receipts/',
        blank=True,
    )
    paid_at = models.DateTimeField('Pagada el', null=True, blank=True)
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_orders_paid',
        verbose_name='Cobrada por',
    )
    created_at = models.DateTimeField('Creada', auto_now_add=True)
    updated_at = models.DateTimeField('Actualizada', auto_now=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        verbose_name = 'Orden de tienda'
        verbose_name_plural = 'Órdenes de tienda'

    def clean(self):
        super().clean()
        if self.repair_order_id and self.workshop_id and self.repair_order.taller_id != self.workshop_id:
            from django.core.exceptions import ValidationError

            raise ValidationError({
                'workshop': 'El taller debe coincidir con el taller de la orden de reparación.'
            })

    def __str__(self):
        return f'Venta #{self.pk or "nueva"} - {self.get_status_display()}'


class OrderItem(models.Model):
    class ApprovalStatus(models.TextChoices):
        PENDING_STAFF = 'pending_staff', 'Pendiente de revisión del taller'
        PENDING_CUSTOMER = 'pending_customer', 'Pendiente de aprobación del cliente'
        APPROVED = 'approved', 'Aprobado'
        REJECTED = 'rejected', 'Rechazado'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='items',
        verbose_name='Orden',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='order_items',
        verbose_name='Producto',
    )
    sku_snapshot = models.CharField('SKU al vender', max_length=64)
    description_snapshot = models.CharField('Descripción al vender', max_length=200)
    quantity = models.DecimalField(
        'Cantidad',
        max_digits=10,
        decimal_places=3,
        validators=[MinValueValidator(Decimal('0.001'))],
    )
    unit_price = models.DecimalField(
        'Precio unitario histórico',
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    approval_status = models.CharField(
        'Aprobación',
        max_length=20,
        choices=ApprovalStatus.choices,
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_order_items_decided',
        verbose_name='Decidido por',
    )
    decided_at = models.DateTimeField('Decidido el', null=True, blank=True)
    stock_debited_at = models.DateTimeField('Stock descontado el', null=True, blank=True)
    created_at = models.DateTimeField('Creado', auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='store_order_item_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=0),
                name='store_order_item_price_nonnegative',
            ),
        ]
        verbose_name = 'Línea de orden de tienda'
        verbose_name_plural = 'Líneas de órdenes de tienda'

    @property
    def line_total(self):
        return self.quantity * self.unit_price

    def __str__(self):
        return f'{self.description_snapshot} x {self.quantity}'


class InventoryMovement(models.Model):
    class MovementType(models.TextChoices):
        RECEIPT = 'receipt', 'Ingreso'
        SALE = 'sale', 'Venta'
        REPAIR_CONSUMPTION = 'repair_consumption', 'Consumo en reparación'
        RETURN = 'return', 'Devolución'
        ADJUSTMENT_IN = 'adjustment_in', 'Ajuste de ingreso'
        ADJUSTMENT_OUT = 'adjustment_out', 'Ajuste de egreso'

    stock = models.ForeignKey(
        WorkshopStock,
        on_delete=models.PROTECT,
        related_name='movements',
        verbose_name='Existencia',
    )
    movement_type = models.CharField(
        'Tipo de movimiento', max_length=24, choices=MovementType.choices
    )
    quantity = models.DecimalField(
        'Cantidad',
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal('0.001'))],
    )
    reason = models.CharField('Motivo', max_length=250)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='store_inventory_movements',
        verbose_name='Responsable',
    )
    order_item = models.ForeignKey(
        OrderItem,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='inventory_movements',
        verbose_name='Línea de orden',
    )
    repair_order = models.ForeignKey(
        OrdenFalla,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='inventory_movements',
        verbose_name='Orden de reparación',
    )
    created_at = models.DateTimeField('Fecha', default=timezone.now, editable=False)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='store_inventory_movement_quantity_positive',
            ),
        ]
        verbose_name = 'Movimiento de inventario'
        verbose_name_plural = 'Movimientos de inventario'

    def __str__(self):
        return f'{self.get_movement_type_display()} {self.quantity} - {self.stock}'


class Factura(models.Model):
    class Status(models.TextChoices):
        EMITIDA = 'emitida', 'Emitida'
        ABONADA = 'abonada', 'Abonada'
        PAGADA = 'pagada', 'Pagada'
        ANULADA = 'anulada', 'Anulada'

    numero = models.CharField('Número', max_length=24, unique=True)
    workshop = models.ForeignKey(
        Taller,
        on_delete=models.PROTECT,
        related_name='facturas',
        verbose_name='Taller',
    )
    store_order = models.OneToOneField(
        Order,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='factura',
        verbose_name='Orden de tienda',
    )
    repair_order = models.OneToOneField(
        OrdenFalla,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='factura',
        verbose_name='Orden de reparación',
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='facturas',
        verbose_name='Cliente',
    )
    customer_name = models.CharField('Nombre del cliente', max_length=150, blank=True)
    customer_phone = models.CharField('Teléfono', max_length=40, blank=True)
    customer_email = models.EmailField('Correo', blank=True)
    subtotal = models.DecimalField('Subtotal', max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount = models.DecimalField(
        'Descuento',
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    iva_percentage = models.DecimalField(
        'IVA aplicado (%)',
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    tax_exempt = models.BooleanField('Exonerada de IVA', default=False)
    tax_amount = models.DecimalField('Impuesto', max_digits=12, decimal_places=2, default=Decimal('0.00'))
    total = models.DecimalField('Total', max_digits=12, decimal_places=2, default=Decimal('0.00'))
    paid_amount = models.DecimalField('Monto pagado', max_digits=12, decimal_places=2, default=Decimal('0.00'))
    exchange_rate_bs = models.DecimalField(
        'Tasa del día aplicada (Bs/$)',
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )
    status = models.CharField('Estado', max_length=16, choices=Status.choices, default=Status.EMITIDA)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='facturas_emitidas',
        verbose_name='Emitida por',
    )
    issued_at = models.DateTimeField('Emitida el', default=timezone.now, editable=False)
    paid_at = models.DateTimeField('Pagada el', null=True, blank=True)

    class Meta:
        ordering = ['-issued_at', '-pk']
        verbose_name = 'Factura'
        verbose_name_plural = 'Facturas'

    @classmethod
    def generar_numero(cls):
        anio = timezone.localdate().year
        prefijo = f'FAC-{anio}-'
        ultimo = (
            cls.objects.filter(numero__startswith=prefijo)
            .order_by('-numero')
            .values_list('numero', flat=True)
            .first()
        )
        correlativo = int(ultimo.split('-')[-1]) + 1 if ultimo else 1
        return f'{prefijo}{correlativo:03d}'

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = self.generar_numero()
        super().save(*args, **kwargs)

    @property
    def pending_amount(self):
        return max(Decimal('0.00'), self.total - self.paid_amount)

    @property
    def display_customer(self):
        if self.customer_name:
            return self.customer_name
        if self.customer_id:
            return self.customer.get_full_name() or self.customer.get_username()
        return 'Cliente de mostrador'

    def __str__(self):
        return f'{self.numero} · ${self.total:.2f} ({self.get_status_display()})'


class Pago(models.Model):
    Method = PaymentMethod

    class VerificationStatus(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        APROBADO = 'aprobado', 'Aprobado'
        RECHAZADO = 'rechazado', 'Rechazado'

    factura = models.ForeignKey(
        Factura,
        on_delete=models.PROTECT,
        related_name='pagos',
        verbose_name='Factura',
    )
    company_account = models.ForeignKey(
        'CompanyPaymentAccount',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pagos',
        verbose_name='Cuenta receptora',
    )
    method = models.CharField('Forma de pago', max_length=20, choices=Method.choices)
    amount = models.DecimalField(
        'Monto',
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    reference = models.CharField('Referencia', max_length=80, blank=True)
    receipt_image = models.FileField(
        'Comprobante / Capture',
        upload_to='store/receipts/',
        blank=True,
    )
    currency = models.CharField('Moneda', max_length=5, default='USD', blank=True)
    original_amount = models.DecimalField(
        'Monto en moneda original', max_digits=12, decimal_places=2, null=True, blank=True
    )
    payment_date = models.DateField('Fecha del pago', null=True, blank=True)
    issuing_bank = models.CharField('Banco emisor', max_length=80, blank=True)
    sender_contact = models.CharField('Teléfono / Correo origen', max_length=120, blank=True)
    sender_name = models.CharField('Titular que transfiere', max_length=120, blank=True)
    bill_serials = models.CharField('Seriales de billetes (USD)', max_length=255, blank=True)
    tendered_amount = models.DecimalField(
        'Monto entregado (USD)', max_digits=12, decimal_places=2, null=True, blank=True
    )
    change_amount = models.DecimalField(
        'Vuelto entregado (USD)', max_digits=12, decimal_places=2, null=True, blank=True
    )
    bills_verified = models.BooleanField('Billetes revisados (lápiz/UV)', default=False)
    pos_card_type = models.CharField('Tipo de tarjeta (POS)', max_length=20, blank=True)
    pos_card_last4 = models.CharField('Últimos 4 dígitos', max_length=4, blank=True)
    pos_lot_number = models.CharField('Número de lote', max_length=20, blank=True)
    pos_approval_code = models.CharField('Código de aprobación', max_length=30, blank=True)
    verification_status = models.CharField(
        'Estado de verificación',
        max_length=16,
        choices=VerificationStatus.choices,
        default=VerificationStatus.APROBADO,
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pagos_verificados',
        verbose_name='Verificado por',
    )
    verified_at = models.DateTimeField('Verificado el', null=True, blank=True)
    exchange_rate_bs = models.DecimalField(
        'Tasa del día aplicada (Bs/$)',
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )
    note = models.CharField('Nota', max_length=200, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='pagos_registrados',
        verbose_name='Registrado por',
    )
    recorded_at = models.DateTimeField('Fecha', default=timezone.now, editable=False)

    class Meta:
        ordering = ['recorded_at', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name='store_pago_amount_positive',
            ),
        ]
        verbose_name = 'Pago'
        verbose_name_plural = 'Pagos'

    def __str__(self):
        ref = f' ({self.reference})' if self.reference else ''
        return f'{self.get_method_display()} ${self.amount:.2f}{ref}'

    @property
    def audit_summary_items(self):
        items = []
        if self.currency == 'BS' and self.original_amount:
            items.append(('Monto Bs.', f'Bs. {self.original_amount:.2f}'))
        if self.payment_date:
            items.append(('Fecha pago', f'{self.payment_date:%d/%m/%Y}'))
        if self.issuing_bank:
            items.append(('Banco emisor', self.issuing_bank))
        if self.sender_name:
            items.append(('Titular', self.sender_name))
        if self.sender_contact:
            items.append(('Origen', self.sender_contact))
        if self.bill_serials:
            items.append(('Seriales USD', self.bill_serials))
        if self.tendered_amount is not None:
            items.append(('Entregado', f'${self.tendered_amount:.2f}'))
        if self.change_amount is not None:
            items.append(('Vuelto', f'${self.change_amount:.2f}'))
        if self.bills_verified:
            items.append(('Revisión física', 'Billetes revisados (lápiz/UV)'))
        if self.pos_card_type:
            items.append(('Tarjeta', self.pos_card_type.capitalize()))
        if self.pos_card_last4:
            items.append(('Últimos 4', f'****{self.pos_card_last4}'))
        if self.pos_lot_number:
            items.append(('Lote', self.pos_lot_number))
        if self.pos_approval_code:
            items.append(('Aprobación', self.pos_approval_code))
        return items


class ExchangeRate(models.Model):
    rate_bs = models.DecimalField(
        'Tasa (Bs por 1 USD)',
        max_digits=12,
        decimal_places=4,
        validators=[MinValueValidator(Decimal('0.0001'))],
    )
    rate_date = models.DateField(
        'Fecha de vigencia',
        default=timezone.localdate,
        unique=True,
    )
    source = models.CharField(
        'Origen',
        max_length=50,
        default='Manual',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_exchange_rates',
        verbose_name='Actualizado por',
    )
    updated_at = models.DateTimeField('Actualizado', auto_now=True)

    class Meta:
        ordering = ['-rate_date', '-updated_at', '-pk']
        verbose_name = 'Tasa de cambio'
        verbose_name_plural = 'Tasas de cambio'

    @classmethod
    def current(cls, for_date=None):
        target = for_date or timezone.localdate()
        return cls.objects.filter(rate_date__lte=target).first() or cls.objects.first()

    def __str__(self):
        return f'{self.rate_bs} Bs/$ ({self.rate_date:%d/%m/%Y} · {self.source})'


class CompanyPaymentAccount(models.Model):
    class AccountType(models.TextChoices):
        CORRIENTE = 'corriente', 'Corriente'
        AHORRO = 'ahorro', 'Ahorro'

    workshop = models.ForeignKey(
        Taller,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='payment_accounts',
        verbose_name='Taller (opcional, vacío = todas las sedes)',
    )
    method = models.CharField(
        'Forma de pago',
        max_length=20,
        choices=PaymentMethod.choices,
    )
    title = models.CharField('Título / Banco', max_length=100)
    bank_name = models.CharField('Banco', max_length=80, blank=True)
    phone = models.CharField('Teléfono', max_length=30, blank=True)
    document_id = models.CharField('Cédula o RIF', max_length=30, blank=True)
    account_number = models.CharField('Número de cuenta (20 dígitos)', max_length=20, blank=True)
    account_type = models.CharField(
        'Tipo de cuenta',
        max_length=16,
        choices=AccountType.choices,
        blank=True,
    )
    account_holder = models.CharField('Titular / Razón social', max_length=120, blank=True)
    email_or_id = models.CharField('Correo / Pay ID / Nickname', max_length=120, blank=True)
    qr_image = models.ImageField('Imagen QR (opcional)', upload_to='store/payment_qr/', blank=True)
    instructions = models.TextField('Instrucciones / Nota', blank=True)
    details = models.TextField('Resumen de datos de la cuenta', blank=True)
    is_active = models.BooleanField('Activa', default=True)
    created_at = models.DateTimeField('Creada', auto_now_add=True)

    class Meta:
        ordering = ['method', 'title']
        verbose_name = 'Cuenta de pago de la empresa'
        verbose_name_plural = 'Cuentas de pago de la empresa'

    def build_summary(self):
        parts = []
        if self.bank_name:
            parts.append(f'Banco: {self.bank_name}')
        if self.account_type:
            parts.append(f'Tipo: {self.get_account_type_display()}')
        if self.account_number:
            parts.append(f'Cuenta: {self.account_number}')
        if self.account_holder:
            parts.append(f'Titular: {self.account_holder}')
        if self.document_id:
            parts.append(f'Cédula/RIF: {self.document_id}')
        if self.phone:
            parts.append(f'Teléfono: {self.phone}')
        if self.email_or_id:
            parts.append(f'ID / Correo: {self.email_or_id}')
        if self.instructions:
            parts.append(self.instructions)
        return '\n'.join(parts)

    def save(self, *args, **kwargs):
        summary = self.build_summary()
        if summary:
            self.details = summary
        if not self.title:
            self.title = self.bank_name or self.account_holder or self.get_method_display()
        super().save(*args, **kwargs)

    def __str__(self):
        scope = self.workshop.nombre if self.workshop_id else 'Todas las sedes'
        return f'{self.get_method_display()} - {self.title} ({scope})'


class StoreAuditLog(models.Model):
    """Registro de auditoría de cambios en tienda, precios, inventario y configuración."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='store_audit_logs',
        verbose_name='Usuario',
    )
    accion = models.CharField('Acción', max_length=120)
    detalle = models.TextField('Detalle', blank=True)
    creado_en = models.DateTimeField('Fecha', auto_now_add=True)

    class Meta:
        ordering = ['-creado_en', '-pk']
        verbose_name = 'Auditoría de tienda'
        verbose_name_plural = 'Auditoría de tienda'

    @classmethod
    def registrar(cls, *, usuario, accion, detalle=''):
        return cls.objects.create(
            usuario=usuario if getattr(usuario, 'is_authenticated', False) else None,
            accion=accion[:120],
            detalle=detalle,
        )

    def __str__(self):
        actor = self.usuario.get_username() if self.usuario_id else 'Sistema'
        return f'{self.accion} · {actor}'
