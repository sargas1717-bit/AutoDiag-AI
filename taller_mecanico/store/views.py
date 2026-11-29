from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from accounts.decorators import rol_requerido
from accounts.models import PerfilUsuario
from workshop.models import Taller

from .models import (
    InventoryMovement,
    Order,
    OrderItem,
    Product,
    ProductCategory,
    WorkshopStock,
    WorkshopTaxConfiguration,
)
from .importers import (
    build_inventory_export_csv,
    build_inventory_template_csv,
    import_inventory_spreadsheet,
    parse_regional_decimal,
)
from .services import (
    calculate_order_totals,
    collect_client_order,
    create_client_order,
    create_direct_sale,
    decide_repair_item,
    propose_repair_item,
    record_inventory_movement,
    review_client_order_item,
)


@rol_requerido(
    PerfilUsuario.Rol.ADMIN,
    PerfilUsuario.Rol.ASESOR,
    PerfilUsuario.Rol.MECANICO,
    PerfilUsuario.Rol.CLIENTE,
)
def catalog(request):
    workshops = Taller.objects.filter(activo=True)
    requested_workshop_id = request.GET.get('workshop')
    if requested_workshop_id:
        workshop = get_object_or_404(
            workshops,
            pk=requested_workshop_id,
        )
    else:
        workshop = workshops.first()

    products = Product.objects.filter(is_active=True).select_related('category')
    if workshop:
        products = products.prefetch_related(
            Prefetch(
                'workshop_stocks',
                queryset=WorkshopStock.objects.filter(workshop=workshop),
                to_attr='selected_workshop_stocks',
            )
        )

    query = request.GET.get('q', '').strip()
    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(manufacturer__icontains=query)
            | Q(sku__icontains=query)
            | Q(category__name__icontains=query)
        )
    favorites_only = request.GET.get('favorites') == '1'
    if favorites_only:
        products = products.filter(is_favorite=True)

    product_list = list(products)
    available_products = []
    out_of_stock_products = []
    for product in product_list:
        stock_rows = getattr(product, 'selected_workshop_stocks', ())
        product.selected_stock = stock_rows[0].quantity if stock_rows else Decimal('0.000')
        if product.selected_stock > 0:
            available_products.append(product)
        else:
            out_of_stock_products.append(product)

    return render(request, 'store/catalog.html', {
        'title': 'Catálogo de productos',
        'products': product_list,
        'available_products': available_products,
        'out_of_stock_products': out_of_stock_products,
        'workshops': workshops,
        'selected_workshop': workshop,
        'search_query': query,
        'favorites_only': favorites_only,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
def pos(request):
    workshops = Taller.objects.filter(activo=True)
    cart = request.session.get('store_pos_cart', {})
    requested_workshop_id = request.GET.get('workshop')
    if cart.get('items'):
        workshop = get_object_or_404(
            workshops,
            pk=cart.get('workshop_id'),
        )
        if requested_workshop_id and str(workshop.pk) != requested_workshop_id:
            messages.error(request, 'Vacía el carrito antes de cambiar de sede.')
    elif requested_workshop_id:
        workshop = get_object_or_404(workshops, pk=requested_workshop_id)
    elif cart.get('workshop_id'):
        workshop = get_object_or_404(workshops, pk=cart.get('workshop_id'))
    else:
        workshop = workshops.first()

    products = Product.objects.filter(is_active=True).select_related('category')
    if workshop:
        products = products.prefetch_related(
            Prefetch(
                'workshop_stocks',
                queryset=WorkshopStock.objects.filter(workshop=workshop),
                to_attr='selected_workshop_stocks',
            )
        )
    query = request.GET.get('q', '').strip()
    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(manufacturer__icontains=query)
            | Q(sku__icontains=query)
            | Q(category__name__icontains=query)
        )
    product_list = list(products)
    for product in product_list:
        stock_rows = getattr(product, 'selected_workshop_stocks', ())
        product.selected_stock = stock_rows[0].quantity if stock_rows else Decimal('0.000')
    product_list.sort(key=lambda item: item.selected_stock <= 0)

    cart_lines = []
    subtotal = Decimal('0.00')
    if workshop and cart.get('items'):
        cart_products = Product.objects.filter(
            pk__in=cart['items'].keys(),
        ).prefetch_related(
            Prefetch(
                'workshop_stocks',
                queryset=WorkshopStock.objects.filter(workshop=workshop),
                to_attr='selected_workshop_stocks',
            )
        )
        for product in cart_products:
            quantity = Decimal(str(cart['items'].get(str(product.pk), '0')))
            stock_rows = product.selected_workshop_stocks
            available = stock_rows[0].quantity if stock_rows else Decimal('0.000')
            line_total = quantity * product.sale_price
            subtotal += line_total
            cart_lines.append({
                'product': product,
                'quantity': quantity,
                'available': available,
                'line_total': line_total,
            })

    iva_percentage = Decimal('0.00')
    if workshop:
        iva_percentage = WorkshopTaxConfiguration.objects.filter(
            workshop=workshop,
        ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
    discount = cart.get('discount', '0.00')
    tax_exempt = bool(cart.get('tax_exempt', False))
    try:
        totals = calculate_order_totals(
            line_amounts=[line['line_total'] for line in cart_lines],
            discount=discount,
            iva_percentage=iva_percentage,
            tax_exempt=tax_exempt,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
        totals = None

    return render(request, 'store/pos.html', {
        'title': 'Punto de venta',
        'workshops': workshops,
        'selected_workshop': workshop,
        'products': product_list,
        'search_query': query,
        'cart_lines': cart_lines,
        'subtotal': subtotal,
        'discount': discount,
        'iva_percentage': iva_percentage,
        'tax_exempt': tax_exempt,
        'totals': totals,
        'customers': get_user_model().objects.filter(
            perfil__rol=PerfilUsuario.Rol.CLIENTE,
        ).order_by('first_name', 'last_name', 'username'),
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def pos_add_item(request, product_id):
    product = get_object_or_404(Product, pk=product_id, is_active=True)
    workshop = get_object_or_404(
        Taller,
        pk=request.POST.get('workshop'),
        activo=True,
    )
    try:
        quantity = Decimal(request.POST.get('quantity', '1'))
    except (InvalidOperation, TypeError, ValueError):
        messages.error(request, 'Indica una cantidad válida.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')
    if not quantity.is_finite() or quantity <= 0:
        messages.error(request, 'La cantidad debe ser mayor que cero.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    stock = WorkshopStock.objects.filter(
        product=product,
        workshop=workshop,
    ).first()
    if not stock or stock.quantity < quantity:
        messages.error(request, 'No hay suficiente existencia en esta sede.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    cart = request.session.get(
        'store_pos_cart',
        {
            'workshop_id': workshop.pk,
            'items': {},
            'discount': '0.00',
            'tax_exempt': False,
        },
    )
    if cart.get('items') and cart.get('workshop_id') != workshop.pk:
        messages.error(request, 'Vacía el carrito antes de cambiar de sede.')
        return redirect('store:pos')
    cart['workshop_id'] = workshop.pk
    cart.setdefault('items', {})
    product_key = str(product.pk)
    current_quantity = Decimal(str(cart['items'].get(product_key, '0')))
    total_quantity = current_quantity + quantity
    if total_quantity > stock.quantity:
        messages.error(request, 'La cantidad supera la existencia disponible.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    cart['items'][product_key] = str(total_quantity)
    request.session['store_pos_cart'] = cart
    messages.success(request, f'{product.name} agregado a la venta.')
    return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def pos_update_totals(request):
    cart = request.session.get('store_pos_cart', {})
    workshop_id = cart.get('workshop_id') or request.POST.get('workshop')
    workshop = get_object_or_404(Taller, pk=workshop_id, activo=True)
    if cart.get('items') and cart.get('workshop_id') != workshop.pk:
        messages.error(request, 'El taller no coincide con la venta actual.')
        return redirect('store:pos')

    products = {
        str(product.pk): product
        for product in Product.objects.filter(
            pk__in=cart.get('items', {}).keys(),
            is_active=True,
        )
    }
    if len(products) != len(cart.get('items', {})):
        messages.error(request, 'Hay productos no disponibles en la venta actual.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    line_amounts = []
    try:
        for product_id, raw_quantity in cart.get('items', {}).items():
            quantity = Decimal(str(raw_quantity))
            if not quantity.is_finite() or quantity <= 0:
                raise ValidationError('La cantidad de un producto no es válida.')
            line_amounts.append(quantity * products[product_id].sale_price)
        iva_percentage = WorkshopTaxConfiguration.objects.filter(
            workshop=workshop,
        ).values_list('iva_percentage', flat=True).first() or Decimal('0.00')
        totals = calculate_order_totals(
            line_amounts=line_amounts,
            discount=request.POST.get('discount', '0.00'),
            iva_percentage=iva_percentage,
            tax_exempt=request.POST.get('tax_exempt') == 'on',
        )
    except (InvalidOperation, TypeError, ValueError, ValidationError) as exc:
        errors = exc.messages if isinstance(exc, ValidationError) else [
            'Los importes de la venta deben ser válidos.'
        ]
        for error in errors:
            messages.error(request, error)
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    cart.setdefault('items', {})
    cart['workshop_id'] = workshop.pk
    cart['discount'] = str(totals['discount'])
    cart['tax_exempt'] = totals['tax_exempt']
    request.session['store_pos_cart'] = cart
    messages.success(request, 'Se actualizó el resumen de la venta.')
    return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def pos_checkout(request):
    cart = request.session.get('store_pos_cart', {})
    if not cart.get('items'):
        messages.error(request, 'Agrega productos antes de cobrar.')
        return redirect('store:pos')
    workshop = get_object_or_404(
        Taller,
        pk=cart.get('workshop_id'),
        activo=True,
    )
    customer = None
    customer_id = request.POST.get('customer')
    if customer_id:
        try:
            customer = get_user_model().objects.get(
                pk=customer_id,
                perfil__rol=PerfilUsuario.Rol.CLIENTE,
            )
        except (get_user_model().DoesNotExist, ValueError):
            messages.error(request, 'El cliente seleccionado no es válido.')
            return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    try:
        order = create_direct_sale(
            user=request.user,
            workshop=workshop,
            cart_items=cart['items'],
            discount=cart.get('discount', '0.00'),
            tax_exempt=cart.get('tax_exempt', False),
            customer=customer,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    request.session.pop('store_pos_cart', None)
    messages.success(request, f'Venta #{order.pk} cobrada por ${order.total:.2f}.')
    return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def collect_order(request, order_id):
    try:
        order = collect_client_order(
            order_id=order_id,
            user=request.user,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(
            request,
            f'Solicitud #{order.pk} cobrada por ${order.total:.2f}.',
        )
    return redirect('store:client_requests')


@rol_requerido(PerfilUsuario.Rol.MECANICO)
@require_POST
def propose_repair_product(request, repair_order_id, product_id):
    try:
        item = propose_repair_item(
            repair_order_id=repair_order_id,
            product_id=product_id,
            quantity=request.POST.get('quantity', '1'),
            user=request.user,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(
            request,
            f'{item.description_snapshot} enviado al cliente para aprobación.',
        )
    return redirect(f'{reverse("orden_detalle", args=[repair_order_id])}#presupuesto')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
@require_POST
def decide_repair_product(request, order_id, item_id, decision):
    repair_order_id = get_object_or_404(
        Order.objects.filter(origin=Order.Origin.REPAIR),
        pk=order_id,
    ).repair_order_id
    try:
        item = decide_repair_item(
            order_id=order_id,
            item_id=item_id,
            decision=decision,
            user=request.user,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(
            request,
            f'{item.description_snapshot} {item.get_approval_status_display().lower()}.',
        )
    return redirect(
        f'{reverse("orden_detalle", args=[repair_order_id])}#presupuesto'
    )


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def pos_update_item(request, product_id):
    cart = request.session.get('store_pos_cart', {})
    product_key = str(product_id)
    if product_key not in cart.get('items', {}):
        messages.error(request, 'El producto no está en la venta.')
        return redirect('store:pos')

    try:
        quantity = Decimal(request.POST.get('quantity', '0'))
    except (InvalidOperation, TypeError, ValueError):
        messages.error(request, 'Indica una cantidad válida.')
        return redirect('store:pos')
    if not quantity.is_finite() or quantity <= 0:
        messages.error(request, 'La cantidad debe ser mayor que cero.')
        return redirect('store:pos')

    workshop = get_object_or_404(
        Taller,
        pk=cart.get('workshop_id'),
        activo=True,
    )
    stock = WorkshopStock.objects.filter(
        product_id=product_id,
        workshop=workshop,
    ).first()
    if not stock or stock.quantity < quantity:
        messages.error(request, 'La cantidad supera la existencia disponible.')
        return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')

    cart['items'][product_key] = str(quantity)
    request.session['store_pos_cart'] = cart
    return redirect(f'{reverse("store:pos")}?workshop={workshop.pk}')


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def pos_remove_item(request, product_id):
    cart = request.session.get('store_pos_cart', {})
    cart.get('items', {}).pop(str(product_id), None)
    workshop_id = cart.get('workshop_id')
    if cart.get('items'):
        request.session['store_pos_cart'] = cart
    else:
        request.session.pop('store_pos_cart', None)
    if workshop_id:
        return redirect(f'{reverse("store:pos")}?workshop={workshop_id}')
    return redirect('store:pos')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
def client_cart(request):
    cart = request.session.get('store_cart', {})
    workshop = None
    cart_lines = []
    subtotal = Decimal('0.00')
    if cart:
        workshop = get_object_or_404(
            Taller,
            pk=cart.get('workshop_id'),
            activo=True,
        )
        products = Product.objects.filter(
            pk__in=cart.get('items', {}).keys(),
            is_active=True,
        ).prefetch_related(
            Prefetch(
                'workshop_stocks',
                queryset=WorkshopStock.objects.filter(workshop=workshop),
                to_attr='selected_workshop_stocks',
            )
        )
        for product in products:
            quantity = Decimal(str(cart['items'].get(str(product.pk), '0')))
            stock_rows = product.selected_workshop_stocks
            available = stock_rows[0].quantity if stock_rows else Decimal('0.000')
            line_total = quantity * product.sale_price
            subtotal += line_total
            cart_lines.append({
                'product': product,
                'quantity': quantity,
                'available': available,
                'line_total': line_total,
            })

    return render(request, 'store/cart.html', {
        'title': 'Mi carrito',
        'cart_lines': cart_lines,
        'selected_workshop': workshop,
        'subtotal': subtotal,
    })


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
@require_POST
def add_to_cart(request, product_id):
    product = get_object_or_404(Product, pk=product_id, is_active=True)
    workshop = get_object_or_404(
        Taller,
        pk=request.POST.get('workshop'),
        activo=True,
    )
    try:
        quantity = Decimal(request.POST.get('quantity', '1'))
    except (InvalidOperation, TypeError, ValueError):
        messages.error(request, 'Indica una cantidad válida.')
        return redirect('store:catalog')
    if not quantity.is_finite() or quantity <= 0:
        messages.error(request, 'La cantidad debe ser mayor que cero.')
        return redirect('store:catalog')

    stock = WorkshopStock.objects.filter(
        product=product,
        workshop=workshop,
    ).first()
    if not stock or stock.quantity < quantity:
        messages.error(request, 'No hay suficiente existencia en esta sede.')
        return redirect(f'{reverse("store:catalog")}?workshop={workshop.pk}')

    cart = request.session.get('store_cart', {'workshop_id': workshop.pk, 'items': {}})
    if cart.get('workshop_id') != workshop.pk:
        messages.error(request, 'Vacía el carrito antes de cambiar de sede.')
        return redirect('store:client_cart')
    product_key = str(product.pk)
    current_quantity = Decimal(str(cart['items'].get(product_key, '0')))
    total_quantity = current_quantity + quantity
    if total_quantity > stock.quantity:
        messages.error(request, 'La cantidad supera la existencia disponible.')
        return redirect(f'{reverse("store:catalog")}?workshop={workshop.pk}')

    cart['items'][product_key] = str(total_quantity)
    request.session['store_cart'] = cart
    messages.success(request, f'{product.name} agregado al carrito.')
    return redirect(f'{reverse("store:catalog")}?workshop={workshop.pk}')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
@require_POST
def update_cart_item(request, product_id):
    cart = request.session.get('store_cart', {})
    product_key = str(product_id)
    if product_key not in cart.get('items', {}):
        messages.error(request, 'El producto no está en tu carrito.')
        return redirect('store:client_cart')

    try:
        quantity = Decimal(request.POST.get('quantity', '0'))
    except (InvalidOperation, TypeError, ValueError):
        messages.error(request, 'Indica una cantidad válida.')
        return redirect('store:client_cart')
    if not quantity.is_finite() or quantity <= 0:
        messages.error(request, 'La cantidad debe ser mayor que cero.')
        return redirect('store:client_cart')

    workshop = get_object_or_404(Taller, pk=cart.get('workshop_id'), activo=True)
    stock = WorkshopStock.objects.filter(
        product_id=product_id,
        workshop=workshop,
    ).first()
    if not stock or stock.quantity < quantity:
        messages.error(request, 'La cantidad supera la existencia disponible.')
        return redirect('store:client_cart')

    cart['items'][product_key] = str(quantity)
    request.session['store_cart'] = cart
    return redirect('store:client_cart')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
@require_POST
def remove_from_cart(request, product_id):
    cart = request.session.get('store_cart', {})
    cart.get('items', {}).pop(str(product_id), None)
    if cart.get('items'):
        request.session['store_cart'] = cart
    else:
        request.session.pop('store_cart', None)
    return redirect('store:client_cart')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
@require_POST
def submit_cart(request):
    cart = request.session.get('store_cart', {})
    if not cart.get('items'):
        messages.error(request, 'El carrito está vacío.')
        return redirect('store:client_cart')
    workshop = get_object_or_404(
        Taller,
        pk=cart.get('workshop_id'),
        activo=True,
    )
    try:
        order = create_client_order(
            user=request.user,
            workshop=workshop,
            cart_items=cart['items'],
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
        return redirect('store:client_cart')

    request.session.pop('store_cart', None)
    messages.success(request, f'Solicitud #{order.pk} enviada para revisión.')
    return redirect('store:client_orders')


@rol_requerido(PerfilUsuario.Rol.CLIENTE)
def client_orders(request):
    orders = (
        Order.objects.filter(
            customer=request.user,
            origin=Order.Origin.CLIENT_REQUEST,
        )
        .prefetch_related('items')
    )
    return render(request, 'store/client_orders.html', {
        'title': 'Mis solicitudes',
        'orders': orders,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
def client_requests(request):
    orders = (
        Order.objects.filter(
            origin=Order.Origin.CLIENT_REQUEST,
            status=Order.Status.PENDING_APPROVAL,
        )
        .select_related('customer', 'workshop')
        .prefetch_related('items__product')
    )
    approved_orders = (
        Order.objects.filter(
            origin=Order.Origin.CLIENT_REQUEST,
            status=Order.Status.APPROVED,
        )
        .select_related('customer', 'workshop')
        .prefetch_related('items__product')
    )
    return render(request, 'store/client_requests.html', {
        'title': 'Solicitudes de productos',
        'orders': orders,
        'approved_orders': approved_orders,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN, PerfilUsuario.Rol.ASESOR)
@require_POST
def decide_client_request_item(request, order_id, item_id, decision):
    try:
        review_client_order_item(
            order_id=order_id,
            item_id=item_id,
            decision=decision,
            user=request.user,
        )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(request, 'La línea de la solicitud fue revisada.')
    return redirect('store:client_requests')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
def inventory_import(request):
    workshops = Taller.objects.filter(activo=True)
    selected_workshop = workshops.first()
    selected_mode = 'add'
    summary = None

    if request.method == 'POST':
        workshop_id = request.POST.get('workshop')
        selected_mode = request.POST.get('mode', 'add')
        uploaded_file = request.FILES.get('spreadsheet')

        if not workshop_id:
            messages.error(request, 'Selecciona un taller de destino.')
        elif not uploaded_file:
            messages.error(request, 'Selecciona un archivo .csv o .xlsx para importar.')
        else:
            selected_workshop = get_object_or_404(workshops, pk=workshop_id)
            try:
                summary = import_inventory_spreadsheet(
                    uploaded_file=uploaded_file,
                    workshop=selected_workshop,
                    user=request.user,
                    mode=selected_mode,
                )
            except ValidationError as exc:
                for error in exc.messages:
                    messages.error(request, error)
            else:
                messages.success(
                    request,
                    (
                        f'Importación completada en {summary["workshop"].nombre}: '
                        f'{summary["created_products"]} creados, '
                        f'{summary["updated_products"]} actualizados, '
                        f'{summary["movements_recorded"]} movimientos registrados.'
                    ),
                )

    return render(request, 'store/inventory_import.html', {
        'title': 'Importar inventario',
        'workshops': workshops,
        'selected_workshop': selected_workshop,
        'selected_mode': selected_mode,
        'summary': summary,
    })


@rol_requerido(PerfilUsuario.Rol.ADMIN)
def inventory_template(request):
    content = build_inventory_template_csv()
    response = HttpResponse(content, content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="plantilla_inventario_ve.csv"'
    return response


@rol_requerido(PerfilUsuario.Rol.ADMIN)
@require_POST
def product_image_upload(request, product_id):
    product = get_object_or_404(Product, pk=product_id)
    uploaded_image = request.FILES.get('image')
    workshop_id = request.POST.get('workshop', '').strip()
    query = request.POST.get('q', '').strip()

    if not uploaded_image:
        messages.error(request, 'Selecciona una imagen para el producto.')
    else:
        try:
            product.image = uploaded_image
            product.save(update_fields=['image', 'updated_at'])
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
        else:
            messages.success(
                request,
                f'Miniatura optimizada y asignada a {product.name} ({product.sku}).',
            )

    params = []
    if workshop_id:
        params.append(f'workshop={workshop_id}')
    if query:
        params.append(f'q={query}')
    suffix = f'?{"&".join(params)}' if params else ''
    return redirect(f'{reverse("store:catalog")}{suffix}')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
@require_POST
def bulk_product_images(request):
    images = request.FILES.getlist('images')
    if not images:
        messages.error(request, 'Selecciona al menos una imagen.')
        return redirect('store:inventory_import')

    updated = 0
    unmatched = []
    invalid = []

    for uploaded in images:
        stem = Path(uploaded.name).stem.strip()
        product = Product.objects.filter(sku__iexact=stem).first()
        if not product:
            unmatched.append(uploaded.name)
            continue
        try:
            product.image = uploaded
            product.save(update_fields=['image', 'updated_at'])
            updated += 1
        except ValidationError:
            invalid.append(uploaded.name)

    if updated:
        messages.success(
            request,
            f'Se optimizaron y asignaron {updated} miniaturas por SKU.',
        )
    if unmatched:
        messages.warning(
            request,
            f'Sin coincidencia de SKU: {", ".join(unmatched)}.',
        )
    if invalid:
        messages.error(
            request,
            f'Archivos de imagen no válidos: {", ".join(invalid)}.',
        )
    return redirect('store:inventory_import')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
def inventory_list(request):
    workshops = Taller.objects.filter(activo=True)
    requested_workshop_id = request.GET.get('workshop')
    if requested_workshop_id:
        workshop = get_object_or_404(workshops, pk=requested_workshop_id)
    else:
        workshop = workshops.first()

    products = Product.objects.filter(is_active=True).select_related('category')
    if workshop:
        products = products.prefetch_related(
            Prefetch(
                'workshop_stocks',
                queryset=WorkshopStock.objects.filter(workshop=workshop),
                to_attr='selected_workshop_stocks',
            )
        )

    query = request.GET.get('q', '').strip()
    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(manufacturer__icontains=query)
            | Q(sku__icontains=query)
            | Q(category__name__icontains=query)
        )

    product_list = list(products)
    for product in product_list:
        stock_rows = getattr(product, 'selected_workshop_stocks', ())
        product.selected_stock = stock_rows[0].quantity if stock_rows else Decimal('0.000')

    return render(request, 'store/inventory_list.html', {
        'title': 'Lista de inventario',
        'workshops': workshops,
        'selected_workshop': workshop,
        'products': product_list,
        'categories': ProductCategory.objects.filter(is_active=True),
        'unit_choices': Product.Unit.choices,
        'search_query': query,
    })


def _apply_inventory_row_update(*, product, workshop, name, manufacturer, category_id, sale_price_raw, unit, quantity_raw, is_favorite, user):
    if not name:
        raise ValidationError(f'El nombre de {product.sku} no puede estar vacío.')
    if unit not in dict(Product.Unit.choices):
        raise ValidationError(f'Unidad no válida para {product.sku}.')

    category = ProductCategory.objects.filter(pk=category_id, is_active=True).first()
    if not category:
        raise ValidationError(f'Categoría no válida para {product.sku}.')

    sale_price = parse_regional_decimal(
        sale_price_raw,
        field_label=f'precio_venta ({product.sku})',
    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    new_qty = parse_regional_decimal(
        quantity_raw,
        field_label=f'existencia ({product.sku})',
    ).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)

    product.name = name
    product.manufacturer = manufacturer
    product.category = category
    product.sale_price = sale_price
    product.unit = unit
    product.is_favorite = is_favorite
    product.save(update_fields=[
        'name',
        'manufacturer',
        'category',
        'sale_price',
        'unit',
        'is_favorite',
        'updated_at',
    ])

    stock, _ = WorkshopStock.objects.get_or_create(
        product=product,
        workshop=workshop,
        defaults={'quantity': Decimal('0.000')},
    )
    delta = (new_qty - stock.quantity).quantize(
        Decimal('0.001'),
        rounding=ROUND_HALF_UP,
    )
    if delta > 0:
        record_inventory_movement(
            stock=stock,
            movement_type=InventoryMovement.MovementType.ADJUSTMENT_IN,
            quantity=delta,
            reason='Edición rápida desde lista de inventario',
            user=user,
        )
    elif delta < 0:
        record_inventory_movement(
            stock=stock,
            movement_type=InventoryMovement.MovementType.ADJUSTMENT_OUT,
            quantity=abs(delta),
            reason='Edición rápida desde lista de inventario',
            user=user,
        )


@rol_requerido(PerfilUsuario.Rol.ADMIN)
@require_POST
def inventory_quick_update(request, product_id):
    product = get_object_or_404(Product, pk=product_id, is_active=True)
    workshop_id = request.POST.get('workshop', '').strip()
    query = request.POST.get('q', '').strip()
    workshop = get_object_or_404(Taller, pk=workshop_id, activo=True)

    try:
        with transaction.atomic():
            _apply_inventory_row_update(
                product=product,
                workshop=workshop,
                name=request.POST.get('name', '').strip(),
                manufacturer=request.POST.get('manufacturer', '').strip(),
                category_id=request.POST.get('category', '').strip(),
                sale_price_raw=request.POST.get('sale_price', ''),
                unit=request.POST.get('unit', product.unit).strip(),
                quantity_raw=request.POST.get('quantity', ''),
                is_favorite=request.POST.get('is_favorite') == 'on',
                user=request.user,
            )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(request, f'{product.name} ({product.sku}) actualizado.')

    params = [f'workshop={workshop.pk}']
    if query:
        params.append(f'q={query}')
    return redirect(f'{reverse("store:inventory_list")}?{"&".join(params)}')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
@require_POST
def inventory_create(request):
    workshop_id = request.POST.get('workshop', '').strip()
    query = request.POST.get('q', '').strip()
    workshop = get_object_or_404(Taller, pk=workshop_id, activo=True)

    sku = request.POST.get('sku', '').strip()
    name = request.POST.get('name', '').strip()
    manufacturer = request.POST.get('manufacturer', '').strip()
    new_category = request.POST.get('new_category', '').strip()
    category_id = request.POST.get('category', '').strip()
    unit = request.POST.get('unit', Product.Unit.PIECE).strip()
    is_favorite = request.POST.get('is_favorite') == 'on'

    try:
        if not sku:
            raise ValidationError('El SKU es obligatorio.')
        if Product.objects.filter(sku__iexact=sku).exists():
            raise ValidationError(f'Ya existe un producto con el SKU "{sku}".')
        if not name:
            raise ValidationError('El nombre del producto es obligatorio.')
        if unit not in dict(Product.Unit.choices):
            raise ValidationError('La unidad seleccionada no es válida.')

        sale_price = parse_regional_decimal(
            request.POST.get('sale_price', ''),
            field_label='precio_venta',
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        initial_qty = parse_regional_decimal(
            request.POST.get('quantity', '0'),
            field_label='existencia',
        ).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)

        with transaction.atomic():
            if new_category:
                category, _ = ProductCategory.objects.get_or_create(
                    name=new_category,
                    defaults={'is_active': True},
                )
            else:
                category = ProductCategory.objects.filter(
                    pk=category_id,
                    is_active=True,
                ).first()
                if not category:
                    raise ValidationError('Selecciona una categoría o escribe una nueva.')

            product = Product.objects.create(
                sku=sku,
                name=name,
                manufacturer=manufacturer,
                category=category,
                sale_price=sale_price,
                unit=unit,
                is_favorite=is_favorite,
                is_active=True,
            )
            stock = WorkshopStock.objects.create(
                product=product,
                workshop=workshop,
                quantity=Decimal('0.000'),
            )
            if initial_qty > 0:
                record_inventory_movement(
                    stock=stock,
                    movement_type=InventoryMovement.MovementType.RECEIPT,
                    quantity=initial_qty,
                    reason='Alta directa desde lista de inventario',
                    user=request.user,
                )
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
    else:
        messages.success(request, f'Producto {product.name} ({product.sku}) añadido al inventario.')

    params = [f'workshop={workshop.pk}']
    if query:
        params.append(f'q={query}')
    return redirect(f'{reverse("store:inventory_list")}?{"&".join(params)}')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
@require_POST
def inventory_bulk_update(request):
    workshop_id = request.POST.get('workshop', '').strip()
    query = request.POST.get('q', '').strip()
    workshop = get_object_or_404(Taller, pk=workshop_id, activo=True)

    single_id = request.POST.get('single_id', '').strip()
    action = request.POST.get('action', '').strip()
    row_ids = request.POST.getlist('row_ids')
    selected_ids = request.POST.getlist('selected_ids')

    if single_id:
        target_ids = [single_id]
        mode = 'save'
    elif action == 'save_all':
        target_ids = row_ids
        mode = 'save'
    elif action == 'save_selected':
        target_ids = selected_ids
        mode = 'save'
    elif action == 'deactivate_selected':
        target_ids = selected_ids
        mode = 'deactivate'
    else:
        target_ids = []
        mode = 'save'

    if not target_ids:
        messages.error(request, 'Selecciona al menos un producto para aplicar la acción.')
    elif mode == 'deactivate':
        deactivated = Product.objects.filter(
            pk__in=target_ids,
            is_active=True,
        ).update(is_active=False)
        messages.success(request, f'Se desactivaron {deactivated} productos del catálogo.')
    else:
        products_by_id = {
            str(p.pk): p
            for p in Product.objects.filter(pk__in=target_ids, is_active=True)
        }
        try:
            with transaction.atomic():
                updated_count = 0
                for pid in target_ids:
                    product = products_by_id.get(str(pid))
                    if not product:
                        continue
                    _apply_inventory_row_update(
                        product=product,
                        workshop=workshop,
                        name=request.POST.get(f'name_{pid}', '').strip(),
                        manufacturer=request.POST.get(f'manufacturer_{pid}', '').strip(),
                        category_id=request.POST.get(f'category_{pid}', '').strip(),
                        sale_price_raw=request.POST.get(f'sale_price_{pid}', ''),
                        unit=request.POST.get(f'unit_{pid}', product.unit).strip(),
                        quantity_raw=request.POST.get(f'quantity_{pid}', ''),
                        is_favorite=request.POST.get(f'is_favorite_{pid}') == 'on',
                        user=request.user,
                    )
                    updated_count += 1
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
        else:
            messages.success(
                request,
                f'Se guardaron {updated_count} productos en {workshop.nombre}.',
            )

    params = [f'workshop={workshop.pk}']
    if query:
        params.append(f'q={query}')
    return redirect(f'{reverse("store:inventory_list")}?{"&".join(params)}')


@rol_requerido(PerfilUsuario.Rol.ADMIN)
def inventory_export(request):
    workshops = Taller.objects.filter(activo=True)
    workshop_id = request.GET.get('workshop')
    if workshop_id:
        workshop = get_object_or_404(workshops, pk=workshop_id)
    else:
        workshop = workshops.first()
    if not workshop:
        messages.error(request, 'No hay talleres activos para exportar.')
        return redirect('store:inventory_list')

    content = build_inventory_export_csv(workshop)
    today = timezone.localdate().isoformat()
    slug_name = slugify(workshop.nombre) or 'sede'
    response = HttpResponse(content, content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="respaldo_inventario_{slug_name}_{today}.csv"'
    )
    return response
