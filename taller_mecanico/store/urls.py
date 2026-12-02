from django.urls import path

from . import views

app_name = 'store'

urlpatterns = [
    path('', views.catalog, name='catalog'),
    path('pos/', views.pos, name='pos'),
    path('pos/agregar/<int:product_id>/', views.pos_add_item, name='pos_add_item'),
    path('pos/resumen/', views.pos_update_totals, name='pos_update_totals'),
    path('pos/cobrar/', views.pos_checkout, name='pos_checkout'),
    path('pos/item/<int:product_id>/actualizar/', views.pos_update_item, name='pos_update_item'),
    path('pos/item/<int:product_id>/quitar/', views.pos_remove_item, name='pos_remove_item'),
    path('carrito/', views.client_cart, name='client_cart'),
    path('carrito/agregar/<int:product_id>/', views.add_to_cart, name='add_to_cart'),
    path('carrito/item/<int:product_id>/actualizar/', views.update_cart_item, name='update_cart_item'),
    path('carrito/item/<int:product_id>/quitar/', views.remove_from_cart, name='remove_from_cart'),
    path('carrito/enviar/', views.submit_cart, name='submit_cart'),
    path('mis-solicitudes/', views.client_orders, name='client_orders'),
    path('solicitudes/', views.client_requests, name='client_requests'),
    path('inventario/', views.inventory_list, name='inventory_list'),
    path('inventario/exportar/', views.inventory_export, name='inventory_export'),
    path('inventario/nuevo/', views.inventory_create, name='inventory_create'),
    path('inventario/masivo/', views.inventory_bulk_update, name='inventory_bulk_update'),
    path('inventario/producto/<int:product_id>/actualizar/', views.inventory_quick_update, name='inventory_quick_update'),
    path('inventario/importar/', views.inventory_import, name='inventory_import'),
    path('inventario/plantilla/', views.inventory_template, name='inventory_template'),
    path('inventario/imagenes/', views.bulk_product_images, name='bulk_product_images'),
    path('producto/<int:product_id>/imagen/', views.product_image_upload, name='product_image_upload'),
    path(
        'solicitudes/<int:order_id>/item/<int:item_id>/<str:decision>/',
        views.decide_client_request_item,
        name='decide_client_request_item',
    ),
    path('solicitudes/<int:order_id>/cobrar/', views.collect_order, name='collect_order'),
    path(
        'reparacion/<int:repair_order_id>/producto/<int:product_id>/proponer/',
        views.propose_repair_product,
        name='propose_repair_product',
    ),
    path(
        'reparacion/<int:repair_order_id>/producto/<int:product_id>/agregar-cliente/',
        views.client_add_repair_product,
        name='client_add_repair_product',
    ),
    path(
        'reparacion/orden/<int:order_id>/item/<int:item_id>/<str:decision>/',
        views.decide_repair_product,
        name='decide_repair_product',
    ),
    path(
        'reparacion/<int:repair_order_id>/cobrar/',
        views.settle_repair_view,
        name='settle_repair',
    ),
    path('facturas/', views.factura_list, name='factura_list'),
    path('facturas/<int:factura_id>/', views.factura_detail, name='factura_detail'),
    path('facturas/<int:factura_id>/pdf/', views.factura_pdf, name='factura_pdf'),
    path('facturas/<int:factura_id>/enviar/', views.factura_send, name='factura_send'),
    path('pagos/<int:pago_id>/<str:decision>/', views.pago_verify, name='pago_verify'),
    path('configuracion/', views.store_settings, name='store_settings'),
    path('configuracion/cuenta/<int:account_id>/estado/', views.store_account_toggle, name='store_account_toggle'),
    path('resumen-negocio/', views.business_summary, name='business_summary'),
]
