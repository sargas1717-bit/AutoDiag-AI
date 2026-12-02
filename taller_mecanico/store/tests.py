from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib import admin as django_admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import PerfilUsuario
from workshop.models import ItemPresupuestoRepuestos, OrdenFalla, Taller, Vehiculo

from .admin import (
    InventoryMovementAdmin,
    ProductAdmin,
    WorkshopStockAdmin,
    WorkshopTaxConfigurationAdmin,
)
from .models import (
    InventoryMovement,
    Order,
    OrderItem,
    Product,
    ProductCategory,
    WorkshopStock,
    WorkshopTaxConfiguration,
)
from .services import (
    InsufficientStockError,
    calculate_order_totals,
    create_client_order,
    create_direct_sale,
    propose_repair_item,
    record_inventory_movement,
    review_client_order_item,
)


class StoreModelTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username='store-model-user')
        self.workshop = Taller.objects.create(nombre='Taller de tienda')
        self.category = ProductCategory.objects.create(name='Lubricantes')
        self.product = Product.objects.create(
            name='Aceite 5W-30',
            manufacturer='Fabricante',
            sku='ACE-530',
            category=self.category,
            sale_price=Decimal('12500.00'),
        )
        self.stock = WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop,
            quantity=Decimal('8.000'),
        )
        self.order = Order.objects.create(
            workshop=self.workshop,
            created_by=self.user,
            origin=Order.Origin.DIRECT,
        )

    def test_sku_is_unique(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    name='Otro producto',
                    sku=self.product.sku,
                    category=self.category,
                    sale_price=Decimal('1.00'),
                )

    def test_stock_is_unique_per_product_and_workshop(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                WorkshopStock.objects.create(
                    product=self.product,
                    workshop=self.workshop,
                    quantity=Decimal('1.000'),
                )

    def test_stock_cannot_be_negative(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                WorkshopStock.objects.create(
                    product=self.product,
                    workshop=Taller.objects.create(nombre='Otro taller'),
                    quantity=Decimal('-1.000'),
                )

    def test_order_item_preserves_the_historical_price(self):
        item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            sku_snapshot=self.product.sku,
            description_snapshot=self.product.name,
            quantity=Decimal('2.000'),
            unit_price=Decimal('12500.00'),
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        )

        self.product.sale_price = Decimal('15000.00')
        self.product.save(update_fields=['sale_price', 'updated_at'])
        item.refresh_from_db()

        self.assertEqual(item.unit_price, Decimal('12500.00'))
        self.assertEqual(item.line_total, Decimal('25000.00000'))

    def test_order_item_rejects_unknown_approval_state(self):
        item = OrderItem(
            order=self.order,
            product=self.product,
            sku_snapshot=self.product.sku,
            description_snapshot=self.product.name,
            quantity=Decimal('1.000'),
            unit_price=Decimal('12500.00'),
            approval_status='unknown',
        )

        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_product_with_order_history_cannot_be_deleted(self):
        OrderItem.objects.create(
            order=self.order,
            product=self.product,
            sku_snapshot=self.product.sku,
            description_snapshot=self.product.name,
            quantity=Decimal('1.000'),
            unit_price=Decimal('12500.00'),
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        )

        with self.assertRaises(ProtectedError):
            self.product.delete()


class StoreAdminPermissionTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin_user = user_model.objects.create_superuser(
            username='store-admin',
            password='test-password',
        )
        self.advisor = user_model.objects.create_user(
            username='store-advisor',
            password='test-password',
            is_staff=True,
        )
        PerfilUsuario.objects.update_or_create(
            user=self.advisor,
            defaults={'rol': PerfilUsuario.Rol.ASESOR},
        )
        self.mechanic = user_model.objects.create_user(
            username='store-mechanic',
            password='test-password',
            is_staff=True,
        )
        PerfilUsuario.objects.update_or_create(
            user=self.mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )
        request_factory = RequestFactory()
        self.admin_request = request_factory.get('/admin/')
        self.admin_request.user = self.admin_user
        self.advisor_request = request_factory.get('/admin/')
        self.advisor_request.user = self.advisor
        self.mechanic_request = request_factory.get('/admin/')
        self.mechanic_request.user = self.mechanic

    def test_only_admin_role_can_manage_catalog_in_admin(self):
        product_admin = ProductAdmin(Product, django_admin.site)
        tax_admin = WorkshopTaxConfigurationAdmin(
            WorkshopTaxConfiguration,
            django_admin.site,
        )

        self.assertTrue(product_admin.has_add_permission(self.admin_request))
        self.assertTrue(tax_admin.has_add_permission(self.admin_request))
        self.assertFalse(product_admin.has_module_permission(self.advisor_request))
        self.assertFalse(product_admin.has_add_permission(self.advisor_request))
        self.assertFalse(product_admin.has_change_permission(self.advisor_request))
        self.assertFalse(product_admin.has_delete_permission(self.advisor_request))
        self.assertFalse(tax_admin.has_module_permission(self.advisor_request))
        self.assertFalse(tax_admin.has_add_permission(self.advisor_request))
        self.assertFalse(product_admin.has_module_permission(self.mechanic_request))
        self.assertFalse(product_admin.has_add_permission(self.mechanic_request))
        self.assertFalse(product_admin.has_change_permission(self.mechanic_request))
        self.assertFalse(product_admin.has_delete_permission(self.mechanic_request))

    def test_stock_and_movements_are_read_only_in_admin(self):
        stock_admin = WorkshopStockAdmin(WorkshopStock, django_admin.site)
        movement_admin = InventoryMovementAdmin(
            InventoryMovement,
            django_admin.site,
        )

        self.assertTrue(stock_admin.has_view_permission(self.admin_request))
        self.assertFalse(stock_admin.has_add_permission(self.admin_request))
        self.assertFalse(stock_admin.has_change_permission(self.admin_request))
        self.assertFalse(stock_admin.has_delete_permission(self.admin_request))
        self.assertTrue(movement_admin.has_view_permission(self.admin_request))
        self.assertFalse(movement_admin.has_add_permission(self.admin_request))
        self.assertFalse(movement_admin.has_change_permission(self.admin_request))
        self.assertFalse(movement_admin.has_delete_permission(self.admin_request))
        self.assertFalse(stock_admin.has_view_permission(self.advisor_request))
        self.assertFalse(movement_admin.has_view_permission(self.mechanic_request))


class InventoryMovementServiceTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin = user_model.objects.create_superuser(
            username='store-inventory-admin',
            password='test-password',
        )
        self.client_user = user_model.objects.create_user(
            username='store-inventory-client',
            password='test-password',
        )
        self.advisor = user_model.objects.create_user(username='store-inventory-advisor')
        PerfilUsuario.objects.update_or_create(
            user=self.advisor,
            defaults={'rol': PerfilUsuario.Rol.ASESOR},
        )
        self.mechanic = user_model.objects.create_user(username='store-inventory-mechanic')
        PerfilUsuario.objects.update_or_create(
            user=self.mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )
        self.workshop = Taller.objects.create(nombre='Taller movimientos')
        self.category = ProductCategory.objects.create(name='Repuestos')
        self.product = Product.objects.create(
            name='Filtro de aceite',
            sku='FIL-001',
            category=self.category,
            sale_price=Decimal('5000.00'),
        )
        self.stock = WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop,
            quantity=Decimal('8.000'),
        )

    def _create_approved_item(self, repair_order=None):
        order = Order.objects.create(
            workshop=self.workshop,
            customer=self.client_user if repair_order else None,
            repair_order=repair_order,
            created_by=self.admin,
            origin=Order.Origin.REPAIR if repair_order else Order.Origin.DIRECT,
            status=Order.Status.APPROVED,
        )
        return OrderItem.objects.create(
            order=order,
            product=self.product,
            sku_snapshot=self.product.sku,
            description_snapshot=self.product.name,
            quantity=Decimal('1.000'),
            unit_price=self.product.sale_price,
            approval_status=OrderItem.ApprovalStatus.APPROVED,
        )

    def test_receipt_sale_adjustment_and_return_record_balances(self):
        record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.RECEIPT,
            quantity='2.500',
            reason='Compra de prueba',
            user=self.admin,
        )
        item = self._create_approved_item()
        record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.SALE,
            quantity='3.000',
            reason='Venta de prueba',
            user=self.admin,
            order_item=item,
        )
        record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.ADJUSTMENT_OUT,
            quantity='1.000',
            reason='Conteo de prueba',
            user=self.admin,
        )
        record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.RETURN,
            quantity='0.500',
            reason='Devolución de prueba',
            user=self.admin,
        )

        self.stock.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('7.000'))
        self.assertIsNotNone(item.stock_debited_at)
        self.assertEqual(InventoryMovement.objects.count(), 4)

    def test_repair_consumption_records_linked_movement(self):
        vehicle = Vehiculo.objects.create(
            placa='MOV001',
            marca='Toyota',
            modelo='Corolla',
            anio=2020,
            cliente=self.client_user,
        )
        repair_order = OrdenFalla.objects.create(
            taller=self.workshop,
            vehiculo=vehicle,
            cliente=self.client_user,
            kilometraje_ingreso=10000,
        )
        item = self._create_approved_item(repair_order=repair_order)

        movement = record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.REPAIR_CONSUMPTION,
            quantity='1.000',
            reason='Repuesto aprobado por el cliente',
            user=self.client_user,
            order_item=item,
        )

        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('7.000'))
        self.assertEqual(movement.repair_order, repair_order)
        self.assertEqual(movement.order_item_id, item.pk)

    def test_movement_creation_failure_rolls_back_stock(self):
        with patch(
            'store.services.InventoryMovement.objects.create',
            side_effect=IntegrityError('Fallo simulado de auditoría'),
        ):
            with self.assertRaises(IntegrityError):
                record_inventory_movement(
                    stock=self.stock,
                    movement_type=InventoryMovement.MovementType.RECEIPT,
                    quantity='2.000',
                    reason='Ingreso con fallo',
                    user=self.admin,
                )

        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('8.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)

    def test_insufficient_stock_deduction_changes_neither_order_nor_movements(self):
        item = self._create_approved_item()

        with self.assertRaises(InsufficientStockError):
            record_inventory_movement(
                stock=self.stock,
                movement_type=InventoryMovement.MovementType.SALE,
                quantity='9.000',
                reason='Venta sin existencias',
                user=self.admin,
                order_item=item,
            )

        self.stock.refresh_from_db()
        item.order.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('8.000'))
        self.assertEqual(item.order.status, Order.Status.APPROVED)
        self.assertEqual(InventoryMovement.objects.count(), 0)

    def test_second_competing_deduction_cannot_oversell(self):
        self.stock.quantity = Decimal('1.000')
        self.stock.save(update_fields=['quantity', 'updated_at'])
        first_item = self._create_approved_item()
        second_item = self._create_approved_item()

        record_inventory_movement(
            stock=self.stock,
            movement_type=InventoryMovement.MovementType.SALE,
            quantity='1.000',
            reason='Primera venta',
            user=self.admin,
            order_item=first_item,
        )
        with self.assertRaises(InsufficientStockError):
            record_inventory_movement(
                stock=self.stock,
                movement_type=InventoryMovement.MovementType.SALE,
                quantity='1.000',
                reason='Segunda venta',
                user=self.admin,
                order_item=second_item,
            )

        self.stock.refresh_from_db()
        second_item.order.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('0.000'))
        self.assertEqual(second_item.order.status, Order.Status.APPROVED)
        self.assertEqual(InventoryMovement.objects.count(), 1)

    def test_only_admin_can_create_manual_stock_movements(self):
        for user in (self.mechanic, self.client_user):
            for movement_type in (
                InventoryMovement.MovementType.RECEIPT,
                InventoryMovement.MovementType.ADJUSTMENT_OUT,
            ):
                with self.subTest(role=user.perfil.rol, movement=movement_type):
                    with self.assertRaises(PermissionDenied):
                        record_inventory_movement(
                            stock=self.stock,
                            movement_type=movement_type,
                            quantity='1.000',
                            reason='Movimiento no autorizado',
                            user=user,
                        )

        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('8.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)


class StoreCatalogViewTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.client_user = user_model.objects.create_user(username='catalog-client')
        PerfilUsuario.objects.update_or_create(
            user=self.client_user,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.mechanic = user_model.objects.create_user(username='catalog-mechanic')
        PerfilUsuario.objects.update_or_create(
            user=self.mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )
        self.admin = user_model.objects.create_user(username='pos-admin')
        PerfilUsuario.objects.update_or_create(
            user=self.admin,
            defaults={'rol': PerfilUsuario.Rol.ADMIN},
        )
        self.advisor = user_model.objects.create_user(username='pos-advisor')
        PerfilUsuario.objects.update_or_create(
            user=self.advisor,
            defaults={'rol': PerfilUsuario.Rol.ASESOR},
        )
        self.workshop_a = Taller.objects.create(nombre='Sede Norte')
        self.workshop_b = Taller.objects.create(nombre='Sede Sur')
        category = ProductCategory.objects.create(name='Aceites')
        self.product = Product.objects.create(
            name='Aceite motor 5W30',
            manufacturer='Motul',
            sku='MOT-5W30',
            category=category,
            sale_price=Decimal('12000.00'),
            is_favorite=True,
        )
        self.other_product = Product.objects.create(
            name='Filtro de aire',
            manufacturer='Bosch',
            sku='BOS-A1',
            category=category,
            sale_price=Decimal('8000.00'),
        )
        WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop_a,
            quantity=Decimal('2.000'),
        )
        WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop_b,
            quantity=Decimal('9.000'),
        )
        WorkshopStock.objects.create(
            product=self.other_product,
            workshop=self.workshop_a,
            quantity=Decimal('5.000'),
        )

    def test_catalog_searches_by_name_manufacturer_sku_and_category(self):
        self.client.force_login(self.client_user)
        url = reverse('store:catalog')

        for query in ('5W30', 'Motul', 'MOT-5W30', 'Aceites'):
            with self.subTest(query=query):
                response = self.client.get(url, {
                    'workshop': self.workshop_a.pk,
                    'q': query,
                })
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, self.product.name)

    def test_favorites_filter_only_returns_favorite_products(self):
        self.client.force_login(self.client_user)

        response = self.client.get(reverse('store:catalog'), {
            'workshop': self.workshop_a.pk,
            'favorites': '1',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.product.name)
        self.assertNotContains(response, self.other_product.name)

    def test_catalog_displays_stock_only_for_the_selected_workshop(self):
        self.client.force_login(self.client_user)

        response = self.client.get(reverse('store:catalog'), {
            'workshop': self.workshop_a.pk,
        })

        product = next(item for item in response.context['products'] if item.pk == self.product.pk)
        self.assertEqual(product.selected_stock, Decimal('2.000'))
        self.assertNotEqual(product.selected_stock, Decimal('9.000'))

    def test_mechanic_and_anonymous_can_read_catalog_with_appropriate_stock_visibility(self):
        self.client.force_login(self.mechanic)
        response = self.client.get(reverse('store:catalog'), {
            'workshop': self.workshop_a.pk,
        })
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse('store:add_to_cart', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '1.000'},
        )
        self.assertEqual(response.status_code, 403)

        self.client.logout()
        anon_resp = self.client.get(reverse('store:catalog'), {
            'workshop': self.workshop_a.pk,
        })
        self.assertEqual(anon_resp.status_code, 200)
        self.assertContains(anon_resp, 'Disponible')
        self.assertContains(anon_resp, 'Iniciar sesión para comprar')
        self.assertNotContains(anon_resp, '5.000')
        cart_resp = self.client.post(reverse('store:add_to_cart', args=[self.product.pk]))
        self.assertEqual(cart_resp.status_code, 302)

    def test_only_admin_and_advisor_can_open_pos(self):
        for user in (self.admin, self.advisor):
            with self.subTest(role=user.perfil.rol):
                self.client.force_login(user)
                response = self.client.get(reverse('store:pos'), {
                    'workshop': self.workshop_a.pk,
                })
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'Liquidación')
                self.assertContains(response, self.product.sku)

        self.client.force_login(self.mechanic)
        response = self.client.get(reverse('store:pos'))
        self.assertEqual(response.status_code, 403)

    def test_pos_search_add_update_and_remove_cart_lines(self):
        self.client.force_login(self.advisor)
        response = self.client.get(reverse('store:pos'), {
            'workshop': self.workshop_a.pk,
            'q': self.product.sku,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.product.name)
        self.assertNotContains(response, self.other_product.name)

        response = self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '1.000'},
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse('store:pos'), {
            'workshop': self.workshop_a.pk,
        })
        self.assertEqual(len(response.context['cart_lines']), 1)
        self.assertEqual(response.context['cart_lines'][0]['quantity'], Decimal('1.000'))

        response = self.client.post(
            reverse('store:pos_update_item', args=[self.product.pk]),
            {'quantity': '2.000'},
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse('store:pos'), {
            'workshop': self.workshop_a.pk,
        })
        self.assertEqual(response.context['cart_lines'][0]['quantity'], Decimal('2.000'))
        self.assertEqual(
            response.context['cart_lines'][0]['line_total'],
            Decimal('24000.00000'),
        )

        response = self.client.post(
            reverse('store:pos_remove_item', args=[self.product.pk]),
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse('store:pos'), {
            'workshop': self.workshop_a.pk,
        })
        self.assertEqual(response.context['cart_lines'], [])

    def test_pos_cart_cannot_mix_workshops_or_exceed_stock(self):
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '1.000'},
        )
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_b.pk, 'quantity': '1.000'},
        )
        cart = self.client.session['store_pos_cart']
        self.assertEqual(cart['workshop_id'], self.workshop_a.pk)
        self.assertEqual(cart['items'][str(self.product.pk)], '1.000')

        response = self.client.post(
            reverse('store:pos_update_item', args=[self.product.pk]),
            {'quantity': '3.000'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.session['store_pos_cart']['items'][str(self.product.pk)],
            '1.000',
        )

    def test_pos_totals_apply_discount_and_optional_tax_exemption(self):
        WorkshopTaxConfiguration.objects.create(
            workshop=self.workshop_a,
            iva_percentage=Decimal('13.00'),
        )
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '2.000'},
        )
        response = self.client.post(
            reverse('store:pos_update_totals'),
            {
                'workshop': self.workshop_a.pk,
                'discount': '4000.00',
            },
            follow=True,
        )
        totals = response.context['totals']
        self.assertEqual(totals['subtotal'], Decimal('24000.00'))
        self.assertEqual(totals['discount'], Decimal('4000.00'))
        self.assertEqual(totals['tax_amount'], Decimal('2600.00'))
        self.assertEqual(totals['total'], Decimal('22600.00'))

        response = self.client.post(
            reverse('store:pos_update_totals'),
            {
                'workshop': self.workshop_a.pk,
                'discount': '4000.00',
                'tax_exempt': 'on',
            },
            follow=True,
        )
        totals = response.context['totals']
        self.assertTrue(totals['tax_exempt'])
        self.assertEqual(totals['tax_amount'], Decimal('0.00'))
        self.assertEqual(totals['total'], Decimal('20000.00'))

    def test_pos_rejects_discount_above_subtotal(self):
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '1.000'},
        )

        response = self.client.post(
            reverse('store:pos_update_totals'),
            {
                'workshop': self.workshop_a.pk,
                'discount': '12001.00',
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.session['store_pos_cart']['discount'],
            '0.00',
        )

    def test_pos_checkout_records_paid_sale_and_debits_selected_workshop_once(self):
        WorkshopTaxConfiguration.objects.create(
            workshop=self.workshop_a,
            iva_percentage=Decimal('13.00'),
        )
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop_a.pk, 'quantity': '1.000'},
        )
        self.client.post(
            reverse('store:pos_update_totals'),
            {'workshop': self.workshop_a.pk, 'discount': '1000.00'},
        )

        response = self.client.post(
            reverse('store:pos_checkout'),
            {'customer': self.client_user.pk},
        )

        order = Order.objects.get(origin=Order.Origin.DIRECT)
        item = order.items.get()
        stock_a = WorkshopStock.objects.get(
            product=self.product,
            workshop=self.workshop_a,
        )
        stock_b = WorkshopStock.objects.get(
            product=self.product,
            workshop=self.workshop_b,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.customer, self.client_user)
        self.assertEqual(order.paid_by, self.advisor)
        self.assertIsNotNone(order.paid_at)
        self.assertEqual(order.subtotal, Decimal('12000.00'))
        self.assertEqual(order.discount, Decimal('1000.00'))
        self.assertEqual(order.tax_amount, Decimal('1430.00'))
        self.assertEqual(order.total, Decimal('12430.00'))
        self.assertIsNotNone(item.stock_debited_at)
        self.assertEqual(stock_a.quantity, Decimal('1.000'))
        self.assertEqual(stock_b.quantity, Decimal('9.000'))
        self.assertEqual(InventoryMovement.objects.filter(
            movement_type=InventoryMovement.MovementType.SALE,
            order_item=item,
        ).count(), 1)
        self.assertNotIn('store_pos_cart', self.client.session)

        self.client.post(reverse('store:pos_checkout'))
        self.assertEqual(InventoryMovement.objects.count(), 1)

    def test_direct_sale_rolls_back_all_items_when_any_item_lacks_stock(self):
        with self.assertRaises(InsufficientStockError):
            create_direct_sale(
                user=self.admin,
                workshop=self.workshop_a,
                cart_items={
                    str(self.product.pk): '1.000',
                    str(self.other_product.pk): '6.000',
                },
            )

        self.assertFalse(Order.objects.exists())
        self.assertEqual(
            WorkshopStock.objects.get(
                product=self.product,
                workshop=self.workshop_a,
            ).quantity,
            Decimal('2.000'),
        )
        self.assertEqual(InventoryMovement.objects.count(), 0)


class OrderTotalsTests(TestCase):
    def test_calculates_discount_before_tax_and_rounds_half_up(self):
        totals = calculate_order_totals(
            line_amounts=[Decimal('10.00'), Decimal('5.00')],
            discount=Decimal('2.00'),
            iva_percentage=Decimal('13.00'),
            tax_exempt=False,
        )

        self.assertEqual(totals['subtotal'], Decimal('15.00'))
        self.assertEqual(totals['discount'], Decimal('2.00'))
        self.assertEqual(totals['tax_amount'], Decimal('1.69'))
        self.assertEqual(totals['total'], Decimal('14.69'))
        rounded = calculate_order_totals(
            line_amounts=[Decimal('0.05')],
            discount=Decimal('0.00'),
            iva_percentage=Decimal('10.00'),
            tax_exempt=False,
        )
        self.assertEqual(rounded['tax_amount'], Decimal('0.01'))

    def test_exemption_waives_tax_and_discount_cannot_exceed_subtotal(self):
        exempt = calculate_order_totals(
            line_amounts=[Decimal('10.00')],
            discount=Decimal('1.00'),
            iva_percentage=Decimal('13.00'),
            tax_exempt=True,
        )
        self.assertEqual(exempt['tax_amount'], Decimal('0.00'))
        self.assertEqual(exempt['total'], Decimal('9.00'))

        with self.assertRaises(ValidationError):
            calculate_order_totals(
                line_amounts=[Decimal('10.00')],
                discount=Decimal('10.01'),
                iva_percentage=Decimal('13.00'),
                tax_exempt=False,
            )


class ClientOrderFlowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.client_user = user_model.objects.create_user(username='store-request-client')
        PerfilUsuario.objects.update_or_create(
            user=self.client_user,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.other_client = user_model.objects.create_user(username='other-store-client')
        PerfilUsuario.objects.update_or_create(
            user=self.other_client,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.advisor = user_model.objects.create_user(username='store-request-advisor')
        PerfilUsuario.objects.update_or_create(
            user=self.advisor,
            defaults={'rol': PerfilUsuario.Rol.ASESOR},
        )
        self.admin = user_model.objects.create_user(username='store-request-admin')
        PerfilUsuario.objects.update_or_create(
            user=self.admin,
            defaults={'rol': PerfilUsuario.Rol.ADMIN},
        )
        self.workshop = Taller.objects.create(nombre='Taller de solicitudes')
        category = ProductCategory.objects.create(name='Frenos')
        self.product = Product.objects.create(
            name='Líquido de frenos',
            sku='FRE-001',
            category=category,
            sale_price=Decimal('4500.00'),
        )
        self.other_product = Product.objects.create(
            name='Pastillas delanteras',
            sku='FRE-002',
            category=category,
            sale_price=Decimal('18000.00'),
        )
        self.product_stock = WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop,
            quantity=Decimal('10.000'),
        )
        WorkshopStock.objects.create(
            product=self.other_product,
            workshop=self.workshop,
            quantity=Decimal('4.000'),
        )

    def _add_product_to_cart(self, user, product, quantity='1.000'):
        self.client.force_login(user)
        return self.client.post(
            reverse('store:add_to_cart', args=[product.pk]),
            {
                'workshop': self.workshop.pk,
                'quantity': quantity,
            },
        )

    def test_client_submits_own_cart_without_deducting_stock(self):
        response = self._add_product_to_cart(self.client_user, self.product, '2.000')
        self.assertRedirects(
            response,
            f'{reverse("store:catalog")}?workshop={self.workshop.pk}',
            fetch_redirect_response=False,
        )
        response = self.client.get(reverse('store:client_cart'))
        self.assertContains(response, self.product.name)

        response = self.client.post(reverse('store:submit_cart'))

        order = Order.objects.get(customer=self.client_user)
        item = order.items.get()
        self.product_stock.refresh_from_db()
        self.assertRedirects(
            response,
            reverse('store:client_orders'),
            fetch_redirect_response=False,
        )
        self.assertEqual(order.status, Order.Status.PENDING_APPROVAL)
        self.assertEqual(item.approval_status, OrderItem.ApprovalStatus.PENDING_STAFF)
        self.assertEqual(item.unit_price, Decimal('4500.00'))
        self.assertEqual(self.product_stock.quantity, Decimal('10.000'))
        self.assertNotIn('store_cart', self.client.session)

    def test_client_order_list_does_not_expose_another_clients_request(self):
        self._add_product_to_cart(self.other_client, self.product)
        self.client.post(reverse('store:submit_cart'))

        self.client.force_login(self.client_user)
        response = self.client.get(reverse('store:client_orders'))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['orders'].exists())

    def test_staff_reviews_each_line_without_deducting_stock(self):
        WorkshopTaxConfiguration.objects.create(
            workshop=self.workshop,
            iva_percentage=Decimal('13.00'),
        )
        order = create_client_order(
            user=self.client_user,
            workshop=self.workshop,
            cart_items={
                str(self.product.pk): '1.000',
                str(self.other_product.pk): '1.000',
            },
        )
        first_item = order.items.get(product=self.product)
        second_item = order.items.get(product=self.other_product)
        self.client.force_login(self.advisor)

        response = self.client.post(reverse(
            'store:decide_client_request_item',
            args=[order.pk, first_item.pk, OrderItem.ApprovalStatus.APPROVED],
        ))
        self.assertRedirects(
            response,
            reverse('store:client_requests'),
            fetch_redirect_response=False,
        )
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_APPROVAL)

        response = self.client.post(reverse(
            'store:decide_client_request_item',
            args=[order.pk, second_item.pk, OrderItem.ApprovalStatus.REJECTED],
        ))
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.product_stock.refresh_from_db()
        first_item.refresh_from_db()
        second_item.refresh_from_db()
        self.assertEqual(order.status, Order.Status.APPROVED)
        self.assertEqual(first_item.approval_status, OrderItem.ApprovalStatus.APPROVED)
        self.assertEqual(second_item.approval_status, OrderItem.ApprovalStatus.REJECTED)
        self.assertEqual(order.iva_percentage, Decimal('13.00'))
        self.assertEqual(order.subtotal, Decimal('4500.00'))
        self.assertEqual(order.tax_amount, Decimal('585.00'))
        self.assertEqual(order.total, Decimal('5085.00'))
        self.assertEqual(self.product_stock.quantity, Decimal('10.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)

    def test_client_cannot_review_another_clients_request(self):
        order = create_client_order(
            user=self.other_client,
            workshop=self.workshop,
            cart_items={str(self.product.pk): '1.000'},
        )
        item = order.items.get()
        self.client.force_login(self.client_user)

        response = self.client.post(reverse(
            'store:decide_client_request_item',
            args=[order.pk, item.pk, OrderItem.ApprovalStatus.APPROVED],
        ))

        self.assertEqual(response.status_code, 403)
        item.refresh_from_db()
        self.assertEqual(item.approval_status, OrderItem.ApprovalStatus.PENDING_STAFF)

    def test_staff_collection_marks_request_paid_and_debits_stock_once(self):
        order = create_client_order(
            user=self.client_user,
            workshop=self.workshop,
            cart_items={str(self.product.pk): '2.000'},
        )
        item = order.items.get()
        self.client.force_login(self.advisor)
        self.client.post(reverse(
            'store:decide_client_request_item',
            args=[order.pk, item.pk, OrderItem.ApprovalStatus.APPROVED],
        ))

        response = self.client.post(
            reverse('store:collect_order', args=[order.pk]),
        )

        order.refresh_from_db()
        self.product_stock.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.paid_by, self.advisor)
        self.assertIsNotNone(order.paid_at)
        self.assertEqual(order.total, Decimal('9000.00'))
        self.assertEqual(self.product_stock.quantity, Decimal('8.000'))
        self.assertIsNotNone(item.stock_debited_at)
        self.assertEqual(InventoryMovement.objects.count(), 1)

        self.client.post(reverse('store:collect_order', args=[order.pk]))
        self.product_stock.refresh_from_db()
        self.assertEqual(self.product_stock.quantity, Decimal('8.000'))
        self.assertEqual(InventoryMovement.objects.count(), 1)

    def test_admin_can_collect_an_approved_request(self):
        order = create_client_order(
            user=self.client_user,
            workshop=self.workshop,
            cart_items={str(self.product.pk): '1.000'},
        )
        item = order.items.get()
        review_client_order_item(
            order_id=order.pk,
            item_id=item.pk,
            decision=OrderItem.ApprovalStatus.APPROVED,
            user=self.advisor,
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse('store:collect_order', args=[order.pk]),
        )

        order.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.paid_by, self.admin)

    def test_client_and_mechanic_cannot_use_pos_or_collect_orders(self):
        order = create_client_order(
            user=self.client_user,
            workshop=self.workshop,
            cart_items={str(self.product.pk): '1.000'},
        )
        item = order.items.get()
        review_client_order_item(
            order_id=order.pk,
            item_id=item.pk,
            decision=OrderItem.ApprovalStatus.APPROVED,
            user=self.advisor,
        )
        mechanic = get_user_model().objects.create_user(
            username='store-payment-mechanic',
        )
        PerfilUsuario.objects.update_or_create(
            user=mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )

        for user in (self.client_user, mechanic):
            with self.subTest(role=user.perfil.rol):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse('store:pos')).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('store:pos_checkout'),
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('store:collect_order', args=[order.pk]),
                    ).status_code,
                    403,
                )

        order.refresh_from_db()
        self.product_stock.refresh_from_db()
        self.assertEqual(order.status, Order.Status.APPROVED)
        self.assertEqual(self.product_stock.quantity, Decimal('10.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)


class RepairStoreFlowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.client_user = user_model.objects.create_user(username='repair-store-client')
        PerfilUsuario.objects.update_or_create(
            user=self.client_user,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.other_client = user_model.objects.create_user(username='other-repair-client')
        PerfilUsuario.objects.update_or_create(
            user=self.other_client,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.mechanic = user_model.objects.create_user(username='repair-store-mechanic')
        PerfilUsuario.objects.update_or_create(
            user=self.mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )
        self.other_mechanic = user_model.objects.create_user(
            username='other-repair-mechanic',
        )
        PerfilUsuario.objects.update_or_create(
            user=self.other_mechanic,
            defaults={'rol': PerfilUsuario.Rol.MECANICO},
        )
        self.workshop = Taller.objects.create(nombre='Taller de repuestos de reparación')
        self.vehicle = Vehiculo.objects.create(
            placa='REP001',
            marca='Toyota',
            modelo='Yaris',
            anio=2020,
            cliente=self.client_user,
        )
        self.repair_order = OrdenFalla.objects.create(
            taller=self.workshop,
            vehiculo=self.vehicle,
            cliente=self.client_user,
            mecanico_asignado=self.mechanic,
            kilometraje_ingreso=25000,
            estado='EN_TALLER',
        )
        category = ProductCategory.objects.create(name='Repuestos de reparación')
        self.product = Product.objects.create(
            name='Bujía de encendido',
            sku='REP-BUJ-01',
            category=category,
            sale_price=Decimal('2500.00'),
        )
        self.stock = WorkshopStock.objects.create(
            product=self.product,
            workshop=self.workshop,
            quantity=Decimal('5.000'),
        )

    def _propose_item(self, quantity='1.000'):
        return propose_repair_item(
            repair_order_id=self.repair_order.pk,
            product_id=self.product.pk,
            quantity=quantity,
            user=self.mechanic,
        )

    def test_assigned_mechanic_sees_scoped_stock_and_can_propose_without_debit(self):
        self.client.force_login(self.mechanic)
        response = self.client.get(
            reverse('orden_detalle', args=[self.repair_order.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Consultar existencias y proponer repuestos')
        self.assertEqual(
            response.context['repair_products'][0].repair_available,
            Decimal('5.000'),
        )

        response = self.client.post(
            reverse(
                'store:propose_repair_product',
                args=[self.repair_order.pk, self.product.pk],
            ),
            {'quantity': '2.000'},
        )

        item = OrderItem.objects.get()
        self.stock.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(item.approval_status, OrderItem.ApprovalStatus.PENDING_CUSTOMER)
        self.assertEqual(item.unit_price, Decimal('2500.00'))
        self.assertEqual(item.order.origin, Order.Origin.REPAIR)
        self.assertEqual(item.order.repair_order, self.repair_order)
        self.assertEqual(self.stock.quantity, Decimal('5.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)

    def test_unassigned_mechanic_and_delivered_order_cannot_receive_suggestions(self):
        self.client.force_login(self.other_mechanic)
        response = self.client.get(
            reverse('orden_detalle', args=[self.repair_order.pk]),
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse(
                'store:propose_repair_product',
                args=[self.repair_order.pk, self.product.pk],
            ),
            {'quantity': '1.000'},
        )
        self.assertEqual(response.status_code, 403)

        self.repair_order.estado = 'ENTREGADO'
        self.repair_order.save(update_fields=['estado', 'actualizado_en'])
        self.client.force_login(self.mechanic)
        response = self.client.post(
            reverse(
                'store:propose_repair_product',
                args=[self.repair_order.pk, self.product.pk],
            ),
            {'quantity': '1.000'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(OrderItem.objects.exists())

    def test_client_approval_debits_once_and_rejection_does_not_add_charge(self):
        ItemPresupuestoRepuestos.objects.create(
            orden=self.repair_order,
            tipo='MANO_OBRA',
            descripcion='Mano de obra aprobada',
            cantidad=1,
            precio_unitario=Decimal('300.00'),
            aprobado_cliente=True,
        )
        ItemPresupuestoRepuestos.objects.create(
            orden=self.repair_order,
            tipo='REPUESTO',
            descripcion='Partida manual pendiente',
            cantidad=1,
            precio_unitario=Decimal('500.00'),
        )
        approved_item = self._propose_item()
        rejected_item = self._propose_item()
        order = approved_item.order
        self.client.force_login(self.client_user)

        response = self.client.post(
            reverse(
                'store:decide_repair_product',
                args=[order.pk, approved_item.pk, OrderItem.ApprovalStatus.APPROVED],
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.stock.refresh_from_db()
        order.refresh_from_db()
        approved_item.refresh_from_db()
        rejected_item.refresh_from_db()
        movement = InventoryMovement.objects.get()
        self.assertEqual(self.stock.quantity, Decimal('4.000'))
        self.assertEqual(approved_item.approval_status, OrderItem.ApprovalStatus.APPROVED)
        self.assertIsNotNone(approved_item.stock_debited_at)
        self.assertEqual(movement.movement_type, InventoryMovement.MovementType.REPAIR_CONSUMPTION)
        self.assertEqual(movement.repair_order, self.repair_order)
        self.assertEqual(order.status, Order.Status.PENDING_APPROVAL)
        self.assertEqual(order.total, Decimal('2500.00'))

        response = self.client.post(
            reverse(
                'store:decide_repair_product',
                args=[order.pk, rejected_item.pk, OrderItem.ApprovalStatus.REJECTED],
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.stock.refresh_from_db()
        order.refresh_from_db()
        rejected_item.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('4.000'))
        self.assertEqual(rejected_item.approval_status, OrderItem.ApprovalStatus.REJECTED)
        self.assertEqual(order.status, Order.Status.APPROVED)
        self.assertEqual(order.subtotal, Decimal('2500.00'))
        self.assertEqual(order.total, Decimal('2500.00'))
        self.assertEqual(
            self.repair_order.total_presupuesto,
            Decimal('800.00'),
        )
        self.assertEqual(
            self.repair_order.importe_cobrable,
            Decimal('2800.00'),
        )
        self.assertEqual(InventoryMovement.objects.count(), 1)

        response = self.client.get(
            reverse('orden_detalle', args=[self.repair_order.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_presupuesto'], Decimal('800.00'))
        self.assertEqual(response.context['importe_cobrable'], Decimal('2800.00'))
        self.assertContains(response, 'Importe cobrable (solo partidas aprobadas)')

        report_response = self.client.get(
            reverse('generar_pdf', args=[self.repair_order.pk]),
        )
        self.assertEqual(report_response.status_code, 200)
        self.assertEqual(
            report_response.context['importe_cobrable'],
            Decimal('2800.00'),
        )
        self.assertContains(
            report_response,
            'Importe cobrable (solo partidas aprobadas)',
        )

    def test_another_client_cannot_view_repair_or_its_store_approvals(self):
        self._propose_item()
        self.client.force_login(self.other_client)

        response = self.client.get(
            reverse('orden_detalle', args=[self.repair_order.pk]),
        )

        self.assertEqual(response.status_code, 403)

    def test_different_client_cannot_decide_repair_suggestion(self):
        item = self._propose_item()
        self.client.force_login(self.other_client)

        response = self.client.post(
            reverse(
                'store:decide_repair_product',
                args=[item.order_id, item.pk, OrderItem.ApprovalStatus.APPROVED],
            ),
        )

        self.assertEqual(response.status_code, 403)
        item.refresh_from_db()
        self.stock.refresh_from_db()
        self.assertEqual(item.approval_status, OrderItem.ApprovalStatus.PENDING_CUSTOMER)
        self.assertEqual(self.stock.quantity, Decimal('5.000'))
        self.assertEqual(InventoryMovement.objects.count(), 0)


class StoreSpreadsheetImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.workshop = Taller.objects.create(nombre='Sede Principal', activo=True)
        cls.admin = get_user_model().objects.create_user(username='import-admin')
        cls.advisor = get_user_model().objects.create_user(username='import-advisor')
        cls.mechanic = get_user_model().objects.create_user(username='import-mechanic')
        cls.client_user = get_user_model().objects.create_user(username='import-client')
        for user, role in (
            (cls.admin, PerfilUsuario.Rol.ADMIN),
            (cls.advisor, PerfilUsuario.Rol.ASESOR),
            (cls.mechanic, PerfilUsuario.Rol.MECANICO),
            (cls.client_user, PerfilUsuario.Rol.CLIENTE),
        ):
            PerfilUsuario.objects.update_or_create(user=user, defaults={'rol': role})

    def test_only_admin_can_access_import_and_template(self):
        for user in (self.mechanic, self.client_user):
            with self.subTest(role=user.perfil.rol):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse('store:inventory_import')).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.get(reverse('store:inventory_template')).status_code,
                    403,
                )

        for staff_user in (self.admin, self.advisor):
            with self.subTest(role=staff_user.perfil.rol):
                self.client.force_login(staff_user)
                self.assertEqual(
                    self.client.get(reverse('store:inventory_import')).status_code,
                    200,
                )
        template_resp = self.client.get(reverse('store:inventory_template'))
        self.assertEqual(template_resp.status_code, 200)
        body = template_resp.content.decode('utf-8-sig')
        self.assertIn('sku;nombre;fabricante;categoria;precio_venta;unidad;existencia;favorito', body)
        self.assertIn('12,50', body)

    def test_import_venezuela_csv_add_and_set_modes(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        csv_content = (
            'sku;nombre;fabricante;categoria;precio_venta;unidad;existencia;favorito\r\n'
            'IMP-001;Bujia Iridium;NGK;Encendido;1.250,50;unidad;10,000;si\r\n'
            'IMP-002;Refrigerante;Prestone;Fluidos;8,75;litro;5,500;no\r\n'
        ).encode('utf-8-sig')
        uploaded = SimpleUploadedFile('inventario.csv', csv_content, content_type='text/csv')

        response = self.client.post(reverse('store:inventory_import'), {
            'workshop': self.workshop.pk,
            'mode': 'add',
            'spreadsheet': uploaded,
        })
        self.assertEqual(response.status_code, 200)

        p1 = Product.objects.get(sku='IMP-001')
        p2 = Product.objects.get(sku='IMP-002')
        self.assertEqual(p1.sale_price, Decimal('1250.50'))
        self.assertTrue(p1.is_favorite)
        self.assertEqual(p2.unit, Product.Unit.LITER)
        s1 = WorkshopStock.objects.get(product=p1, workshop=self.workshop)
        s2 = WorkshopStock.objects.get(product=p2, workshop=self.workshop)
        self.assertEqual(s1.quantity, Decimal('10.000'))
        self.assertEqual(s2.quantity, Decimal('5.500'))
        self.assertEqual(InventoryMovement.objects.count(), 2)

        # Now test 'set' mode adjusting IMP-001 down to 6,000 and IMP-002 up to 8,000
        csv_set = (
            'sku;nombre;fabricante;categoria;precio_venta;unidad;existencia;favorito\r\n'
            'IMP-001;Bujia Iridium;NGK;Encendido;1.250,50;unidad;6,000;si\r\n'
            'IMP-002;Refrigerante;Prestone;Fluidos;8,75;litro;8,000;no\r\n'
        ).encode('utf-8-sig')
        uploaded_set = SimpleUploadedFile('conteo.csv', csv_set, content_type='text/csv')
        self.client.post(reverse('store:inventory_import'), {
            'workshop': self.workshop.pk,
            'mode': 'set',
            'spreadsheet': uploaded_set,
        })
        s1.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(s1.quantity, Decimal('6.000'))
        self.assertEqual(s2.quantity, Decimal('8.000'))
        self.assertEqual(InventoryMovement.objects.count(), 4)

    def test_import_xlsx_and_rollback_on_invalid_row(self):
        import io
        import zipfile
        from django.core.files.uploadedfile import SimpleUploadedFile

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr(
                'xl/sharedStrings.xml',
                (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<si><t>sku</t></si>'
                    '<si><t>nombre</t></si>'
                    '<si><t>categoria</t></si>'
                    '<si><t>precio_venta</t></si>'
                    '<si><t>existencia</t></si>'
                    '<si><t>XLSX-01</t></si>'
                    '<si><t>Pastilla de freno</t></si>'
                    '<si><t>Frenos</t></si>'
                    '</sst>'
                ),
            )
            zf.writestr(
                'xl/worksheets/sheet1.xml',
                (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData>'
                    '<row r="1">'
                    '<c r="A1" t="s"><v>0</v></c>'
                    '<c r="B1" t="s"><v>1</v></c>'
                    '<c r="D1" t="s"><v>2</v></c>'
                    '<c r="E1" t="s"><v>3</v></c>'
                    '<c r="G1" t="s"><v>4</v></c>'
                    '</row>'
                    '<row r="2">'
                    '<c r="A2" t="s"><v>5</v></c>'
                    '<c r="B2" t="s"><v>6</v></c>'
                    '<c r="D2" t="s"><v>7</v></c>'
                    '<c r="E2"><v>45.25</v></c>'
                    '<c r="G2"><v>3</v></c>'
                    '</row>'
                    '</sheetData>'
                    '</worksheet>'
                ),
            )
        self.client.force_login(self.admin)
        xlsx_file = SimpleUploadedFile(
            'inventario.xlsx',
            buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response = self.client.post(reverse('store:inventory_import'), {
            'workshop': self.workshop.pk,
            'mode': 'add',
            'spreadsheet': xlsx_file,
        })
        self.assertEqual(response.status_code, 200)
        prod = Product.objects.get(sku='XLSX-01')
        self.assertEqual(prod.sale_price, Decimal('45.25'))
        self.assertEqual(
            WorkshopStock.objects.get(product=prod, workshop=self.workshop).quantity,
            Decimal('3.000'),
        )

        # Invalid second row must roll back the whole file
        bad_csv = (
            'sku;nombre;fabricante;categoria;precio_venta;unidad;existencia;favorito\r\n'
            'ROLLBACK-1;Producto Bueno;Marca;Cat;10,00;unidad;2;no\r\n'
            'ROLLBACK-2;Producto Malo;Marca;Cat;-5,00;unidad;1;no\r\n'
        ).encode('utf-8-sig')
        bad_file = SimpleUploadedFile('bad.csv', bad_csv, content_type='text/csv')
        self.client.post(reverse('store:inventory_import'), {
            'workshop': self.workshop.pk,
            'mode': 'add',
            'spreadsheet': bad_file,
        })
        self.assertFalse(Product.objects.filter(sku='ROLLBACK-1').exists())


class StoreProductThumbnailTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.category = ProductCategory.objects.create(name='Filtros', is_active=True)
        cls.product = Product.objects.create(
            name='Filtro Aire',
            sku='FLT-AIR-01',
            category=cls.category,
            sale_price=Decimal('14.00'),
        )
        cls.admin = get_user_model().objects.create_user(username='thumb-admin')
        cls.advisor = get_user_model().objects.create_user(username='thumb-advisor')
        cls.mechanic = get_user_model().objects.create_user(username='thumb-mechanic')
        cls.client_user = get_user_model().objects.create_user(username='thumb-client')
        for user, role in (
            (cls.admin, PerfilUsuario.Rol.ADMIN),
            (cls.advisor, PerfilUsuario.Rol.ASESOR),
            (cls.mechanic, PerfilUsuario.Rol.MECANICO),
            (cls.client_user, PerfilUsuario.Rol.CLIENTE),
        ):
            PerfilUsuario.objects.update_or_create(user=user, defaults={'rol': role})

    def _make_png_bytes(self, size=(1200, 900)):
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new('RGB', size, color=(30, 90, 180)).save(buf, format='PNG')
        return buf.getvalue()

    def test_only_admin_can_upload_product_thumbnails(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        png = self._make_png_bytes((200, 200))
        for user in (self.mechanic, self.client_user):
            with self.subTest(role=user.perfil.rol):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.post(
                        reverse('store:product_image_upload', args=[self.product.pk]),
                        {'image': SimpleUploadedFile('a.png', png, content_type='image/png')},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('store:bulk_product_images'),
                        {'images': SimpleUploadedFile('FLT-AIR-01.png', png, content_type='image/png')},
                    ).status_code,
                    403,
                )

    def test_single_and_bulk_thumbnail_upload_compresses_to_lightweight_webp(self):
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        large_png = self._make_png_bytes((1200, 900))
        resp = self.client.post(
            reverse('store:product_image_upload', args=[self.product.pk]),
            {'image': SimpleUploadedFile('foto_grande.png', large_png, content_type='image/png')},
        )
        self.assertEqual(resp.status_code, 302)
        self.product.refresh_from_db()
        self.assertTrue(self.product.image.name.endswith('.webp'))
        with Image.open(self.product.image.path) as saved_img:
            self.assertEqual(saved_img.format, 'WEBP')
            self.assertLessEqual(saved_img.width, 480)
            self.assertLessEqual(saved_img.height, 480)
        self.product.image.delete(save=True)

        # Bulk upload matched by SKU filename
        bulk_resp = self.client.post(
            reverse('store:bulk_product_images'),
            {
                'images': [
                    SimpleUploadedFile('flt-air-01.png', large_png, content_type='image/png'),
                    SimpleUploadedFile('NO-EXISTE.png', large_png, content_type='image/png'),
                ],
            },
        )
        self.assertEqual(bulk_resp.status_code, 302)
        self.product.refresh_from_db()
        self.assertTrue(self.product.image.name.endswith('.webp'))
        self.product.image.delete(save=True)


class StoreInventoryListAndBackupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.workshop = Taller.objects.create(nombre='Sede Norte', activo=True)
        cls.cat1 = ProductCategory.objects.create(name='Lubricantes', is_active=True)
        cls.cat2 = ProductCategory.objects.create(name='Filtros', is_active=True)
        cls.product = Product.objects.create(
            name='Aceite 15W-40',
            manufacturer='Shell',
            sku='ACE-15W40-01',
            category=cls.cat1,
            sale_price=Decimal('10.00'),
        )
        cls.stock = WorkshopStock.objects.create(
            product=cls.product,
            workshop=cls.workshop,
            quantity=Decimal('20.000'),
        )
        cls.admin = get_user_model().objects.create_user(username='inv-admin')
        cls.advisor = get_user_model().objects.create_user(username='inv-advisor')
        cls.mechanic = get_user_model().objects.create_user(username='inv-mechanic')
        cls.client_user = get_user_model().objects.create_user(username='inv-client')
        for user, role in (
            (cls.admin, PerfilUsuario.Rol.ADMIN),
            (cls.advisor, PerfilUsuario.Rol.ASESOR),
            (cls.mechanic, PerfilUsuario.Rol.MECANICO),
            (cls.client_user, PerfilUsuario.Rol.CLIENTE),
        ):
            PerfilUsuario.objects.update_or_create(user=user, defaults={'rol': role})

    def test_only_admin_can_access_inventory_list_edit_and_export(self):
        for user in (self.mechanic, self.client_user):
            with self.subTest(role=user.perfil.rol):
                self.client.force_login(user)
                self.assertEqual(
                    self.client.get(reverse('store:inventory_list')).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.get(reverse('store:inventory_export')).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('store:inventory_quick_update', args=[self.product.pk]),
                        {'workshop': self.workshop.pk, 'name': 'Hack'},
                    ).status_code,
                    403,
                )

    def test_admin_can_quick_edit_brand_price_stock_and_export_backup(self):
        self.client.force_login(self.admin)
        list_resp = self.client.get(reverse('store:inventory_list'))
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, 'ACE-15W40-01')

        edit_resp = self.client.post(
            reverse('store:inventory_quick_update', args=[self.product.pk]),
            {
                'workshop': self.workshop.pk,
                'name': 'Aceite Helix HX5 15W-40',
                'manufacturer': 'Shell Helix',
                'category': self.cat2.pk,
                'sale_price': '14,75',
                'unit': Product.Unit.LITER,
                'quantity': '25,000',
                'is_favorite': 'on',
            },
        )
        self.assertEqual(edit_resp.status_code, 302)
        self.product.refresh_from_db()
        self.stock.refresh_from_db()
        self.assertEqual(self.product.name, 'Aceite Helix HX5 15W-40')
        self.assertEqual(self.product.manufacturer, 'Shell Helix')
        self.assertEqual(self.product.category, self.cat2)
        self.assertEqual(self.product.sale_price, Decimal('14.75'))
        self.assertEqual(self.product.unit, Product.Unit.LITER)
        self.assertTrue(self.product.is_favorite)
        self.assertEqual(self.stock.quantity, Decimal('25.000'))
        self.assertEqual(InventoryMovement.objects.count(), 1)
        self.assertEqual(
            InventoryMovement.objects.get().movement_type,
            InventoryMovement.MovementType.ADJUSTMENT_IN,
        )

        export_resp = self.client.get(
            f'{reverse("store:inventory_export")}?workshop={self.workshop.pk}',
        )
        self.assertEqual(export_resp.status_code, 200)
        csv_text = export_resp.content.decode('utf-8-sig')
        self.assertIn('sku;nombre;fabricante;categoria;precio_venta;unidad;existencia;favorito', csv_text)
        self.assertIn('ACE-15W40-01;Aceite Helix HX5 15W-40;Shell Helix;Filtros;14,75;litro;25,000;si', csv_text)

    def test_admin_can_create_and_bulk_update_or_deactivate_inventory(self):
        self.client.force_login(self.mechanic)
        self.assertEqual(
            self.client.post(
                reverse('store:inventory_create'),
                {'workshop': self.workshop.pk, 'sku': 'NEW-01', 'name': 'No'},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse('store:inventory_bulk_update'),
                {'workshop': self.workshop.pk, 'action': 'save_all'},
            ).status_code,
            403,
        )

        # ASESOR puede gestionar inventario y sus cambios quedan auditados para ADMIN
        from .models import StoreAuditLog

        self.client.force_login(self.advisor)
        advisor_list = self.client.get(reverse('store:inventory_list'))
        self.assertEqual(advisor_list.status_code, 200)
        self.assertNotContains(advisor_list, 'Registro de cambios en tienda e inventario')
        advisor_edit = self.client.post(
            reverse('store:inventory_quick_update', args=[self.product.pk]),
            {
                'workshop': self.workshop.pk,
                'name': self.product.name,
                'manufacturer': self.product.manufacturer,
                'category': self.cat1.pk,
                'sale_price': '19,99',
                'unit': self.product.unit,
                'quantity': '10,000',
            },
        )
        self.assertEqual(advisor_edit.status_code, 302)
        audit = StoreAuditLog.objects.filter(usuario=self.advisor).first()
        self.assertIsNotNone(audit)
        self.assertIn('$19.99', audit.detalle)

        self.client.force_login(self.admin)
        admin_list = self.client.get(reverse('store:inventory_list'))
        self.assertContains(admin_list, 'Registro de cambios en tienda e inventario')
        self.assertContains(admin_list, '$19.99')
        create_resp = self.client.post(
            reverse('store:inventory_create'),
            {
                'workshop': self.workshop.pk,
                'sku': 'NEW-BUJ-01',
                'name': 'Bujía Platinum',
                'manufacturer': 'Denso',
                'new_category': 'Bujías',
                'sale_price': '6,50',
                'unit': Product.Unit.PIECE,
                'quantity': '12,000',
                'is_favorite': 'on',
            },
        )
        self.assertEqual(create_resp.status_code, 302)
        new_prod = Product.objects.get(sku='NEW-BUJ-01')
        self.assertEqual(new_prod.category.name, 'Bujías')
        self.assertEqual(new_prod.sale_price, Decimal('6.50'))
        self.assertEqual(
            WorkshopStock.objects.get(product=new_prod, workshop=self.workshop).quantity,
            Decimal('12.000'),
        )

        # Bulk save_selected updates only self.product, leaving new_prod untouched
        self.client.post(
            reverse('store:inventory_bulk_update'),
            {
                'workshop': self.workshop.pk,
                'action': 'save_selected',
                'selected_ids': [str(self.product.pk)],
                'row_ids': [str(self.product.pk), str(new_prod.pk)],
                f'name_{self.product.pk}': 'Aceite Actualizado',
                f'manufacturer_{self.product.pk}': 'Shell Pro',
                f'category_{self.product.pk}': str(self.cat1.pk),
                f'sale_price_{self.product.pk}': '11,20',
                f'unit_{self.product.pk}': Product.Unit.LITER,
                f'quantity_{self.product.pk}': '18,000',
                f'name_{new_prod.pk}': 'No debe cambiar',
                f'manufacturer_{new_prod.pk}': 'X',
                f'category_{new_prod.pk}': str(self.cat1.pk),
                f'sale_price_{new_prod.pk}': '99,00',
                f'unit_{new_prod.pk}': Product.Unit.PIECE,
                f'quantity_{new_prod.pk}': '1,000',
            },
        )
        self.product.refresh_from_db()
        new_prod.refresh_from_db()
        self.assertEqual(self.product.name, 'Aceite Actualizado')
        self.assertEqual(self.product.sale_price, Decimal('11.20'))
        self.assertEqual(new_prod.name, 'Bujía Platinum')

        # Bulk save_all updates both
        self.client.post(
            reverse('store:inventory_bulk_update'),
            {
                'workshop': self.workshop.pk,
                'action': 'save_all',
                'row_ids': [str(self.product.pk), str(new_prod.pk)],
                f'name_{self.product.pk}': 'Aceite Todo',
                f'manufacturer_{self.product.pk}': 'Shell',
                f'category_{self.product.pk}': str(self.cat1.pk),
                f'sale_price_{self.product.pk}': '12,00',
                f'unit_{self.product.pk}': Product.Unit.LITER,
                f'quantity_{self.product.pk}': '15,000',
                f'name_{new_prod.pk}': 'Bujía Todo',
                f'manufacturer_{new_prod.pk}': 'Denso',
                f'category_{new_prod.pk}': str(new_prod.category_id),
                f'sale_price_{new_prod.pk}': '7,00',
                f'unit_{new_prod.pk}': Product.Unit.PIECE,
                f'quantity_{new_prod.pk}': '10,000',
            },
        )
        self.product.refresh_from_db()
        new_prod.refresh_from_db()
        self.assertEqual(self.product.name, 'Aceite Todo')
        self.assertEqual(new_prod.name, 'Bujía Todo')

        # Bulk deactivate_selected
        self.client.post(
            reverse('store:inventory_bulk_update'),
            {
                'workshop': self.workshop.pk,
                'action': 'deactivate_selected',
                'selected_ids': [str(new_prod.pk)],
            },
        )
        new_prod.refresh_from_db()
        self.assertFalse(new_prod.is_active)


class StoreBillingPaymentsAndInvoicesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from workshop.models import ItemPresupuestoRepuestos, OrdenFalla, Vehiculo

        cls.workshop = Taller.objects.create(nombre='Sede Central', activo=True)
        cls.admin = get_user_model().objects.create_user(username='bill-admin')
        cls.advisor = get_user_model().objects.create_user(username='bill-advisor')
        cls.mechanic = get_user_model().objects.create_user(username='bill-mechanic')
        cls.client_user = get_user_model().objects.create_user(
            username='bill-client',
            email='cliente@test.com',
        )
        cls.other_client = get_user_model().objects.create_user(username='bill-other')
        for user, role in (
            (cls.admin, PerfilUsuario.Rol.ADMIN),
            (cls.advisor, PerfilUsuario.Rol.ASESOR),
            (cls.mechanic, PerfilUsuario.Rol.MECANICO),
            (cls.client_user, PerfilUsuario.Rol.CLIENTE),
            (cls.other_client, PerfilUsuario.Rol.CLIENTE),
        ):
            PerfilUsuario.objects.update_or_create(user=user, defaults={'rol': role})

        WorkshopTaxConfiguration.objects.create(
            workshop=cls.workshop,
            iva_percentage=Decimal('16.00'),
        )
        cls.cat = ProductCategory.objects.create(name='Frenos', is_active=True)
        cls.product = Product.objects.create(
            name='Pastilla Cerámica',
            sku='FRN-001',
            category=cls.cat,
            sale_price=Decimal('50.00'),
        )
        cls.stock = WorkshopStock.objects.create(
            product=cls.product,
            workshop=cls.workshop,
            quantity=Decimal('10.000'),
        )
        cls.vehicle = Vehiculo.objects.create(
            placa='FAC-100',
            marca='Ford',
            modelo='Fiesta',
            anio=2019,
            cliente=cls.client_user,
        )
        cls.repair_order = OrdenFalla.objects.create(
            cliente=cls.client_user,
            taller=cls.workshop,
            vehiculo=cls.vehicle,
            kilometraje_ingreso=10000,
            mecanico_asignado=cls.mechanic,
        )
        ItemPresupuestoRepuestos.objects.create(
            orden=cls.repair_order,
            tipo='MANO_OBRA',
            descripcion='Cambio de pastillas',
            cantidad=1,
            precio_unitario=Decimal('30.00'),
            aprobado_cliente=True,
        )
        cls.walkin_vehicle = Vehiculo.objects.create(
            placa='WLK-200',
            marca='Chevrolet',
            modelo='Aveo',
            anio=2018,
        )
        cls.walkin_order = OrdenFalla.objects.create(
            nombre_cliente_walkin='Pedro Walkin',
            telefono_cliente_walkin='04141234567',
            taller=cls.workshop,
            vehiculo=cls.walkin_vehicle,
            kilometraje_ingreso=20000,
            mecanico_asignado=cls.mechanic,
        )

    def test_pos_mixed_payments_issue_factura_and_pdf(self):
        from .models import Factura, Pago

        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '2'},
        )
        # 2 * 50 = 100 + 16% IVA = 116.00
        resp = self.client.post(
            reverse('store:pos_checkout'),
            {
                'customer': self.client_user.pk,
                'payment_method': Pago.Method.EFECTIVO_USD,
                'payment_amount': '66.00',
                'payment_method_2': Pago.Method.PAGO_MOVIL,
                'payment_amount_2': '50.00',
                'payment_reference_2': 'PM-9988',
            },
        )
        self.assertEqual(resp.status_code, 302)
        factura = Factura.objects.get(store_order__origin=Order.Origin.DIRECT)
        self.assertEqual(factura.total, Decimal('116.00'))
        self.assertEqual(factura.paid_amount, Decimal('116.00'))
        self.assertEqual(factura.status, Factura.Status.PAGADA)
        self.assertEqual(factura.pagos.count(), 2)

        # Client owner can view and download PDF; other client gets 403
        self.client.force_login(self.client_user)
        self.assertEqual(
            self.client.get(reverse('store:factura_detail', args=[factura.pk])).status_code,
            200,
        )
        pdf_resp = self.client.get(reverse('store:factura_pdf', args=[factura.pk]))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b'%PDF'))

        self.client.force_login(self.other_client)
        self.assertEqual(
            self.client.get(reverse('store:factura_detail', args=[factura.pk])).status_code,
            403,
        )

    def test_repair_order_partial_and_full_settlement_plus_email_send(self):
        from unittest.mock import patch
        from .models import Factura, Pago
        from .services import decide_repair_item

        # Mechanic proposes 1 unit ($50) and client approves
        item = propose_repair_item(
            repair_order_id=self.repair_order.pk,
            product_id=self.product.pk,
            quantity='1',
            user=self.mechanic,
        )
        decide_repair_item(
            order_id=item.order_id,
            item_id=item.pk,
            decision=OrderItem.ApprovalStatus.APPROVED,
            user=self.client_user,
        )
        # Consolidated: $30 labor + $50 part = $80 + 16% IVA ($12.80) = $92.80
        self.client.force_login(self.advisor)
        resp1 = self.client.post(
            reverse('store:settle_repair', args=[self.repair_order.pk]),
            {
                'discount': '0.00',
                'payment_method': Pago.Method.ZELLE,
                'payment_amount': '42.80',
                'payment_reference': 'ZEL-111',
            },
        )
        self.assertEqual(resp1.status_code, 302)
        factura = Factura.objects.get(repair_order=self.repair_order)
        self.assertEqual(factura.total, Decimal('92.80'))
        self.assertEqual(factura.paid_amount, Decimal('42.80'))
        self.assertEqual(factura.status, Factura.Status.ABONADA)

        # Pay remaining $50.00
        self.client.post(
            reverse('store:settle_repair', args=[self.repair_order.pk]),
            {
                'payment_method': Pago.Method.EFECTIVO_USD,
                'payment_amount': '50.00',
            },
        )
        factura.refresh_from_db()
        self.assertEqual(factura.status, Factura.Status.PAGADA)
        self.assertEqual(factura.pending_amount, Decimal('0.00'))
        repair_store_order = Order.objects.get(pk=item.order_id)
        self.assertEqual(repair_store_order.status, Order.Status.PAID)

        # Send invoice via email (mocked)
        with patch('distribucion.services.enviar_email') as mock_email:
            send_resp = self.client.post(
                reverse('store:factura_send', args=[factura.pk]),
                {'channel': 'email', 'destination': 'cliente@test.com'},
            )
            self.assertEqual(send_resp.status_code, 302)
            mock_email.assert_called_once()

    def test_walkin_repair_allows_mechanic_propose_and_advisor_approve(self):
        item = propose_repair_item(
            repair_order_id=self.walkin_order.pk,
            product_id=self.product.pk,
            quantity='1',
            user=self.mechanic,
        )
        self.client.force_login(self.advisor)
        resp = self.client.post(
            reverse(
                'store:decide_repair_product',
                args=[item.order_id, item.pk, OrderItem.ApprovalStatus.APPROVED],
            ),
        )
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.approval_status, OrderItem.ApprovalStatus.APPROVED)

    def test_exchange_rate_company_accounts_client_reported_payment_and_dashboard(self):
        from .models import CompanyPaymentAccount, ExchangeRate, PaymentMethod

        self.client.force_login(self.mechanic)
        self.assertEqual(
            self.client.get(reverse('store:store_settings')).status_code,
            403,
        )
        self.client.force_login(self.advisor)
        self.assertEqual(
            self.client.get(reverse('store:store_settings')).status_code,
            200,
        )

        # ADMIN configures daily rate (45.00 Bs/$) and Pago Movil account
        self.client.force_login(self.admin)
        self.client.post(
            reverse('store:store_settings'),
            {'action': 'set_rate', 'rate_bs': '45,00', 'rate_date': '2026-11-29'},
        )
        self.client.post(
            reverse('store:store_settings'),
            {
                'action': 'add_account',
                'method': PaymentMethod.PAGO_MOVIL,
                'workshop': self.workshop.pk,
                'title': 'Pago Móvil Banesco',
                'details': 'RIF J-12345678-9 · 0414-0000000',
            },
        )
        self.assertEqual(ExchangeRate.current().rate_bs, Decimal('45.0000'))
        self.assertTrue(CompanyPaymentAccount.objects.filter(title='Pago Móvil Banesco').exists())

        # CLIENT adds product to cart, sees company account + Bs conversion, submits payment reference
        self.client.force_login(self.client_user)
        self.client.post(
            reverse('store:add_to_cart', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '1'},
        )
        cart_resp = self.client.get(reverse('store:client_cart'))
        self.assertContains(cart_resp, 'Pago Móvil Banesco')
        self.assertContains(cart_resp, 'Bs.')

        self.client.post(
            reverse('store:submit_cart'),
            {
                'payment_method': PaymentMethod.PAGO_MOVIL,
                'payment_reference': 'PM-CLIENT-777',
                'payment_note': 'Pagado desde Banesco',
            },
        )
        req_order = Order.objects.get(
            customer=self.client_user,
            origin=Order.Origin.CLIENT_REQUEST,
        )
        self.assertEqual(req_order.reported_payment_method, PaymentMethod.PAGO_MOVIL)
        self.assertEqual(req_order.reported_payment_reference, 'PM-CLIENT-777')

        # ADMIN/ASESOR dashboard shows the pending store purchase and its reference
        self.client.force_login(self.advisor)
        dash_resp = self.client.get(reverse('dashboard_admin'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'PM-CLIENT-777')

    def test_client_can_pick_store_product_directly_for_own_repair_order(self):
        # Other client cannot add to repair_order
        self.client.force_login(self.other_client)
        self.assertEqual(
            self.client.post(
                reverse('store:client_add_repair_product', args=[self.repair_order.pk, self.product.pk]),
                {'quantity': '1'},
            ).status_code,
            403,
        )

        # Owning client adds 1 unit ($50) directly
        self.client.force_login(self.client_user)
        resp = self.client.post(
            reverse('store:client_add_repair_product', args=[self.repair_order.pk, self.product.pk]),
            {'quantity': '1'},
        )
        self.assertEqual(resp.status_code, 302)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, Decimal('9.000'))
        self.assertEqual(self.repair_order.importe_cobrable, Decimal('88.00'))

    def test_venezuela_company_accounts_validation_and_pago_verification(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .billing import issue_store_order_factura
        from .models import CompanyPaymentAccount, ExchangeRate, Factura, Pago, PaymentMethod

        self.client.force_login(self.admin)
        self.client.post(
            reverse('store:store_settings'),
            {'action': 'set_rate', 'rate_bs': '48,50', 'rate_date': '2026-11-29'},
        )

        # Transferencia with invalid 10-digit account is rejected
        self.client.post(
            reverse('store:store_settings'),
            {
                'action': 'add_account',
                'method': PaymentMethod.TRANSFERENCIA,
                'bank_name': 'Banesco',
                'account_number': '0134123456',
                'account_type': CompanyPaymentAccount.AccountType.CORRIENTE,
                'account_holder': 'AutoDiag CA',
                'document_id': 'J-123456789',
            },
        )
        self.assertFalse(
            CompanyPaymentAccount.objects.filter(method=PaymentMethod.TRANSFERENCIA).exists()
        )

        # Valid 20-digit Transferencia & Pago Movil succeed
        self.client.post(
            reverse('store:store_settings'),
            {
                'action': 'add_account',
                'method': PaymentMethod.TRANSFERENCIA,
                'bank_name': 'Banesco',
                'account_number': '01340000111122223333',
                'account_type': CompanyPaymentAccount.AccountType.CORRIENTE,
                'account_holder': 'AutoDiag CA',
                'document_id': 'J-123456789',
            },
        )
        acc = CompanyPaymentAccount.objects.get(method=PaymentMethod.TRANSFERENCIA)
        self.assertIn('01340000111122223333', acc.details)

        # Create a Factura with a PENDING payment + capture image and verify via pago_verify
        order = Order.objects.create(
            workshop=self.workshop,
            customer=self.client_user,
            created_by=self.client_user,
            origin=Order.Origin.CLIENT_REQUEST,
            status=Order.Status.PAID,
            subtotal=Decimal('50.00'),
            total=Decimal('58.00'),
        )
        capture = SimpleUploadedFile('capture.png', b'PNGDATA', content_type='image/png')
        factura = issue_store_order_factura(
            order=order,
            user=self.advisor,
            payments=[{
                'method': PaymentMethod.TRANSFERENCIA,
                'amount': Decimal('58.00'),
                'reference': 'TRF-555',
                'company_account': acc,
                'receipt_image': capture,
                'verification_status': Pago.VerificationStatus.PENDIENTE,
            }],
        )
        self.assertEqual(factura.exchange_rate_bs, Decimal('48.5000'))
        self.assertEqual(factura.status, Factura.Status.EMITIDA)
        self.assertEqual(factura.paid_amount, Decimal('0.00'))

        pago = factura.pagos.get()
        self.client.force_login(self.advisor)
        detail_resp = self.client.get(reverse('store:factura_detail', args=[factura.pk]))
        self.assertContains(detail_resp, 'Aprobar pago')
        self.assertContains(detail_resp, '48,50')

        self.client.post(
            reverse('store:pago_verify', args=[pago.pk, Pago.VerificationStatus.APROBADO]),
        )
        factura.refresh_from_db()
        pago.refresh_from_db()
        self.assertEqual(pago.verification_status, Pago.VerificationStatus.APROBADO)
        self.assertEqual(factura.status, Factura.Status.PAGADA)
        self.assertEqual(factura.paid_amount, Decimal('58.00'))
        if pago.receipt_image:
            pago.receipt_image.delete(save=False)

    def test_bcv_scraping_fallback_management_command_and_pago_rate_snapshot(self):
        from datetime import date
        from unittest.mock import MagicMock, patch
        from django.core.management import call_command
        from .bcv import fetch_bcv_rate
        from .models import ExchangeRate

        bcv_html = (
            '<html><body>'
            '<div id="dolar"><div class="centrado"><strong> 51,4321 </strong></div></div>'
            '<span class="date-display-single">Lunes, 30 Noviembre 2026</span>'
            '</body></html>'
        )
        ok_resp = MagicMock(status_code=200, text=bcv_html)
        with patch('store.bcv.requests.get', return_value=ok_resp) as mock_get:
            rate, rdate, src = fetch_bcv_rate()
            self.assertEqual(rate, Decimal('51.4321'))
            self.assertEqual(rdate, date(2026, 11, 30))
            self.assertEqual(src, 'BCV')
            self.assertFalse(mock_get.call_args.kwargs['verify'])

        # Fallback to dolarapi when BCV blocks / fails
        import requests as req_lib

        fallback_resp = MagicMock(status_code=200)
        fallback_resp.json.return_value = {'promedio': 52.75}
        with patch(
            'store.bcv.requests.get',
            side_effect=[req_lib.RequestException('SSL error'), fallback_resp],
        ):
            rate, _, src = fetch_bcv_rate()
            self.assertEqual(rate, Decimal('52.7500'))
            self.assertEqual(src, 'Respaldo API')

        # Management command sync_bcv + button in store_settings
        with patch('store.bcv.requests.get', return_value=ok_resp):
            call_command('sync_bcv')
        saved = ExchangeRate.objects.get(rate_date=date(2026, 11, 30))
        self.assertEqual(saved.rate_bs, Decimal('51.4321'))
        self.assertEqual(saved.source, 'BCV')

        self.client.force_login(self.admin)
        with patch('store.bcv.requests.get', return_value=ok_resp):
            btn_resp = self.client.post(
                reverse('store:store_settings'),
                {'action': 'sync_bcv'},
            )
            self.assertEqual(btn_resp.status_code, 302)

    def test_client_report_validations_and_pos_physical_audit_fields(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import Order, Pago, PaymentMethod

        # POS checkout con Efectivo USD + seriales + vuelto + revisión UV
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '1'},
        )
        pos_resp = self.client.post(
            reverse('store:pos_checkout'),
            {
                'workshop': self.workshop.pk,
                'payment_method': PaymentMethod.EFECTIVO_USD,
                'payment_currency': 'USD',
                'payment_amount': '58.00',
                'bill_serials': 'KB73920184C',
                'tendered_amount': '100.00',
                'bills_verified': 'on',
            },
        )
        self.assertEqual(pos_resp.status_code, 302)
        pago_pos = Pago.objects.order_by('-pk').first()
        self.assertIsNotNone(pago_pos)
        self.assertEqual(pago_pos.bill_serials, 'KB73920184C')
        self.assertEqual(pago_pos.tendered_amount, Decimal('100.00'))
        self.assertEqual(pago_pos.change_amount, Decimal('42.00'))
        self.assertTrue(pago_pos.bills_verified)

        detail_resp = self.client.get(reverse('store:factura_detail', args=[pago_pos.factura_id]))
        self.assertContains(detail_resp, 'KB73920184C')
        self.assertContains(detail_resp, 'Billetes revisados')

        # Reporte de cliente rechaza fecha futura y referencia corta/duplicada
        self.client.force_login(self.client_user)
        self.client.post(
            reverse('store:add_to_cart', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '1'},
        )
        future_date = (timezone.localdate() + timedelta(days=2)).isoformat()
        bad_date = self.client.post(
            reverse('store:submit_cart'),
            {
                'payment_method': PaymentMethod.PAGO_MOVIL,
                'payment_date': future_date,
                'payment_reference': '12345678',
            },
        )
        self.assertEqual(bad_date.status_code, 302)
        self.assertFalse(Order.objects.filter(reported_payment_reference='12345678').exists())

        bad_ref = self.client.post(
            reverse('store:submit_cart'),
            {
                'payment_method': PaymentMethod.PAGO_MOVIL,
                'payment_reference': '123',
            },
        )
        self.assertEqual(bad_ref.status_code, 302)
        self.assertFalse(Order.objects.filter(reported_payment_reference='123').exists())

        ok_client = self.client.post(
            reverse('store:submit_cart'),
            {
                'payment_method': PaymentMethod.PAGO_MOVIL,
                'payment_currency': 'BS',
                'payment_amount': '514.32',
                'payment_date': timezone.localdate().isoformat(),
                'issuing_bank': '0134 - Banesco',
                'sender_contact': '0414-5551234',
                'sender_name': 'Maria Perez',
                'payment_reference': '84920174',
            },
        )
        self.assertEqual(ok_client.status_code, 302)
        ord_client = Order.objects.get(reported_payment_reference='84920174')
        self.assertEqual(ord_client.reported_issuing_bank, '0134 - Banesco')
        self.assertEqual(ord_client.reported_sender_name, 'Maria Perez')

        # Referencia duplicada rechazada
        self.client.post(
            reverse('store:add_to_cart', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '1'},
        )
        dup_ref = self.client.post(
            reverse('store:submit_cart'),
            {
                'payment_method': PaymentMethod.PAGO_MOVIL,
                'payment_reference': '84920174',
            },
        )
        self.assertEqual(dup_ref.status_code, 302)
        self.assertEqual(Order.objects.filter(reported_payment_reference='84920174').count(), 1)

    def test_business_summary_permissions_cash_close_low_stock_and_ai_advice(self):
        from .models import Pago, PaymentMethod

        for user in (self.advisor, self.mechanic, self.client_user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse('store:business_summary')).status_code, 403)

        # Create a POS sale so there is today's cash flow & top product
        self.client.force_login(self.advisor)
        self.client.post(
            reverse('store:pos_add_item', args=[self.product.pk]),
            {'workshop': self.workshop.pk, 'quantity': '6'},
        )
        self.client.post(
            reverse('store:pos_checkout'),
            {
                'workshop': self.workshop.pk,
                'payment_method': PaymentMethod.EFECTIVO_USD,
                'payment_amount': '348.00',
            },
        )
        self.assertTrue(Pago.objects.exists())

        self.client.force_login(self.admin)
        resp = self.client.get(
            reverse('store:business_summary'),
            {'workshop': self.workshop.pk, 'min_stock': '5'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Cierre de Caja y Analítica')
        self.assertContains(resp, 'Pastilla Cerámica')
        self.assertContains(resp, '$348.00')

        # AI advice button works (uses fallback or configured AI without error)
        ai_resp = self.client.post(
            reverse('store:business_summary'),
            {'action': 'ai_advice', 'workshop': self.workshop.pk, 'min_stock': '5'},
        )
        self.assertEqual(ai_resp.status_code, 200)
        self.assertContains(ai_resp, 'Fuente:')
