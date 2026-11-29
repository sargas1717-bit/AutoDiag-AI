from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from workshop.models import OrdenFalla, Taller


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
