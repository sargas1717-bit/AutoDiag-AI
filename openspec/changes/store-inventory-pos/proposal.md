# Propuesta

## Por qué

AutoDiag AI no tiene un catálogo ni control de existencias por sede, aunque el taller necesita vender productos y proponer repuestos desde las órdenes de reparación. Un módulo de tienda/POS permitirá controlar el stock con auditoría y distinguir las solicitudes de compra de las aprobaciones de materiales sugeridos por mecánicos.

## Qué cambia

- Incorporar catálogo, inventario aislado por taller, movimientos auditables y ventas con líneas que conservan el precio histórico.
- Ofrecer catálogo y carrito propio a clientes; las solicitudes de compra del cliente requieren aprobación de ADMIN o ASESOR antes del cobro.
- Permitir a MECANICO consultar existencias y proponer repuestos únicamente en órdenes asignadas; cada línea sugerida espera la aprobación o rechazo del cliente propietario.
- Restringir CRUD de productos y gestión de inventario a ADMIN; permitir a ASESOR operar ventas directas y cobrar, sin permisos de almacén.
- Permitir a ADMIN y ASESOR cerrar ventas como pagadas. Configurar el IVA por taller y permitir aplicarlo o exonerarlo por venta, conservando el cálculo aplicado como dato histórico.
- Incluir en el total cobrable de la orden de reparación las partidas manuales aprobadas y los repuestos aprobados de la tienda, sin duplicar importes.
- Añadir una interfaz POS de catálogo y carrito lateral que reutilice la paleta oscura y componentes existentes.

## Capacidades

### Capacidades nuevas

- `store-pos`: catálogo, inventario por taller, movimientos, carritos, ventas, aprobaciones, cobros e integración de repuestos con órdenes de reparación.

### Capacidades modificadas

- `role-based-access`: especificar los permisos de almacén, POS, cobro y aprobación de solicitudes según los roles existentes.
- `workshop-management`: incluir en el total cobrable de una reparación los ítems aprobados de la tienda sin sumar dos veces las partidas manuales.

## Impacto

- Nueva app Django `store`, sus modelos y migraciones, vistas, formularios, rutas, plantillas y pruebas.
- Integración con `accounts.PerfilUsuario` y `workshop.Taller`, `workshop.OrdenFalla` e `ItemPresupuestoRepuestos`.
- Ajustes al cálculo/presentación del total de reparación y a la navegación de `base.html`; el diseño deberá seguir la paleta oscura existente.
- Sin nuevas dependencias externas previstas.
