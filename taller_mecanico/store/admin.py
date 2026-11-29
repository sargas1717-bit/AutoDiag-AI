from django.contrib import admin

from accounts.models import PerfilUsuario
from accounts.permissions import rol_de

from .models import (
    CompanyPaymentAccount,
    ExchangeRate,
    Factura,
    InventoryMovement,
    Order,
    OrderItem,
    Pago,
    Product,
    ProductCategory,
    WorkshopStock,
    WorkshopTaxConfiguration,
)


class StoreRoleAdminMixin:
    def _is_admin(self, request):
        return (
            request.user.is_active
            and request.user.is_staff
            and rol_de(request.user) == PerfilUsuario.Rol.ADMIN
        )

    def has_module_permission(self, request):
        return self._is_admin(request) and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return self._is_admin(request) and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return self._is_admin(request) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return self._is_admin(request) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._is_admin(request) and super().has_delete_permission(request, obj)


class ReadOnlyStoreAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ProductCategory)
class ProductCategoryAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    list_display = ('name', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name',)


@admin.register(Product)
class ProductAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    list_display = ('name', 'sku', 'manufacturer', 'category', 'sale_price', 'is_active')
    list_filter = ('category', 'is_active', 'is_favorite')
    search_fields = ('name', 'manufacturer', 'sku')


@admin.register(WorkshopStock)
class WorkshopStockAdmin(ReadOnlyStoreAdmin):
    list_display = ('product', 'workshop', 'quantity', 'updated_at')
    list_filter = ('workshop', 'product__category')
    search_fields = ('product__name', 'product__sku', 'workshop__nombre')


@admin.register(InventoryMovement)
class InventoryMovementAdmin(ReadOnlyStoreAdmin):
    list_display = ('created_at', 'movement_type', 'stock', 'quantity', 'created_by')
    list_filter = ('movement_type', 'stock__workshop')
    search_fields = ('reason', 'stock__product__name', 'stock__product__sku', 'created_by__username')
    readonly_fields = (
        'stock',
        'movement_type',
        'quantity',
        'reason',
        'created_by',
        'order_item',
        'repair_order',
        'created_at',
    )


@admin.register(WorkshopTaxConfiguration)
class WorkshopTaxConfigurationAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    list_display = ('workshop', 'iva_percentage', 'updated_by', 'updated_at')
    readonly_fields = ('updated_at',)


@admin.register(Order)
class OrderAdmin(ReadOnlyStoreAdmin):
    list_display = ('id', 'workshop', 'customer', 'origin', 'status', 'total', 'created_at')
    list_filter = ('status', 'origin', 'workshop')
    search_fields = ('customer__username', 'repair_order__codigo_orden')


@admin.register(OrderItem)
class OrderItemAdmin(ReadOnlyStoreAdmin):
    list_display = (
        'order',
        'product',
        'sku_snapshot',
        'quantity',
        'unit_price',
        'approval_status',
    )
    list_filter = ('approval_status',)
    search_fields = ('sku_snapshot', 'description_snapshot', 'product__name')


@admin.register(Factura)
class FacturaAdmin(ReadOnlyStoreAdmin):
    list_display = ('numero', 'workshop', 'display_customer', 'total', 'paid_amount', 'status', 'issued_at')
    list_filter = ('status', 'workshop')
    search_fields = ('numero', 'customer_name', 'customer__username')


@admin.register(Pago)
class PagoAdmin(ReadOnlyStoreAdmin):
    list_display = ('factura', 'method', 'amount', 'reference', 'recorded_by', 'recorded_at')
    list_filter = ('method',)
    search_fields = ('factura__numero', 'reference')


@admin.register(ExchangeRate)
class ExchangeRateAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    list_display = ('rate_bs', 'rate_date', 'source', 'updated_by', 'updated_at')


@admin.register(CompanyPaymentAccount)
class CompanyPaymentAccountAdmin(StoreRoleAdminMixin, admin.ModelAdmin):
    list_display = ('title', 'method', 'workshop', 'is_active')
    list_filter = ('method', 'is_active', 'workshop')
