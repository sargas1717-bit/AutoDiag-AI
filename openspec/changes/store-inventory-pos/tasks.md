# Tasks

## 1. App y modelos de tienda

- [x] 1.1 Crear la app `store`, registrarla en Django y definir categoría, producto, stock por taller, movimiento, configuración de IVA, orden y líneas; verificar que `makemigrations --check` no detecte cambios pendientes después de generar las migraciones.
- [x] 1.2 Añadir restricciones y pruebas de modelos para SKU único, una existencia por producto/taller, precio histórico, estados de línea y protección de referencias históricas; verificar los casos válidos e inválidos.
- [x] 1.3 Registrar modelos y vistas de consulta apropiadas en Django admin; verificar que los modelos requeridos se puedan inspeccionar sin habilitar cambios de almacén por roles ASESOR o MECANICO.

## 2. Servicios de inventario y permisos de almacén

- [x] 2.1 Implementar operaciones transaccionales de ingreso, ajuste, consumo, venta y devolución con movimiento de auditoría; verificar que balance y movimiento se confirmen o reviertan juntos.
- [x] 2.2 Implementar verificación y deducción condicional de stock por taller; verificar que cantidades insuficientes o solicitudes concurrentes no permitan stock negativo ni pagos parciales.
- [x] 2.3 Añadir pruebas de autorización para CRUD y movimientos; verificar que solo ADMIN pueda administrar productos, configuración de IVA y movimientos manuales, y que ASESOR y MECANICO reciban denegación sin modificar datos.

## 3. Catálogo y solicitud de compra del cliente

- [x] 3.1 Crear catálogo con búsqueda por nombre, fabricante y SKU, filtro de favoritos y disponibilidad del taller seleccionado; verificar los resultados y el aislamiento de stock entre talleres.
- [x] 3.2 Implementar carrito propio y envío de solicitud de cliente con revisión por ADMIN o ASESOR; verificar que el cliente solo acceda a sus datos, las líneas se aprueben/rechacen individualmente y no se descuente stock antes del cobro.
- [x] 3.3 Añadir pruebas de permisos del catálogo y solicitudes; verificar aislamiento entre clientes y que MECANICO no pueda editar catálogo, precios ni stock.

## 4. POS, IVA y cobro

- [x] 4.1 Implementar la interfaz POS con buscador, tarjetas de producto, indicadores de stock y panel lateral de liquidación en el tema oscuro existente; verificar renderizado, navegación y actualización del carrito.
- [x] 4.2 Implementar cálculo de subtotal, descuentos, IVA configurable por taller, exoneración y total con instantánea de importes en la orden; verificar montos con IVA, exentos y redondeo monetario.
- [x] 4.3 Implementar venta directa y cobro de órdenes aprobadas por ADMIN/ASESOR; verificar que el cobro registra usuario y fecha, marca `pagada` y deduce stock una sola vez.
- [x] 4.4 Añadir pruebas de permisos del POS y cobro; verificar que ADMIN y ASESOR puedan cobrar y que CLIENTE y MECANICO no puedan marcar una orden como pagada.

## 5. Integración con órdenes de reparación

- [x] 5.1 Permitir que MECANICO consulte existencias y proponga productos solo en órdenes activas asignadas; verificar que cada línea quede pendiente de decisión del cliente y no altere aún el stock.
- [x] 5.2 Implementar aprobación/rechazo por el cliente propietario con consumo de inventario al aprobar; verificar que una aprobación crea un único movimiento y un rechazo no afecta stock ni importe.
- [x] 5.3 Añadir cálculo separado del importe cobrable que sume partidas manuales aprobadas y líneas de tienda aprobadas sin copiar ni duplicar líneas; verificar que el estimado existente conserve su comportamiento y que pendientes/rechazadas no se cobren.
- [x] 5.4 Añadir pruebas de integración de visibilidad y aprobación por cliente/mecánico; verificar denegaciones para órdenes ajenas o mecánicos no asignados y el total consolidado en detalle y reportes (sin registrar cobros de reparación).

## 6. Verificación integral y documentación

- [x] 6.1 Actualizar la documentación de uso para catálogo, administración de stock, solicitud y aprobación de repuestos, IVA y cierre de cobros; verificar que los flujos y roles documentados coincidan con el comportamiento implementado.
- [x] 6.2 Ejecutar migraciones, `manage.py check` y las pruebas focalizadas de `store`, `workshop` y `accounts`; verificar que pasan y que no se rompe el flujo existente de órdenes, presupuestos y roles.
