# AutoDiag AI - Manual de Usuario y Operación

## 1. Requisitos

- Python 3.11 o superior.
- Dependencias de `taller_mecanico/requirements.txt`.
- Base de datos SQLite para desarrollo local (configurable en `settings.py`).
- Navegador moderno con acceso a `http://127.0.0.1:8000/`.

## 2. Instalación rápida

```powershell
cd taller_mecanico
..\.venv\Scripts\Activate.ps1
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
..\.venv\Scripts\python.exe manage.py migrate
..\.venv\Scripts\python.exe manage.py seed_demo
..\.venv\Scripts\python.exe manage.py runserver
```

Edite `.env` antes de usar servicios externos. El archivo `.env` no debe subirse al repositorio.

## 3. Variables de entorno

| Variable | Uso |
|----------|-----|
| `DJANGO_SECRET_KEY` | Clave secreta de Django. Obligatoria en producción. |
| `DJANGO_DEBUG` | `1` para desarrollo, `0` en producción. |
| `DJANGO_ALLOWED_HOSTS` | Hosts separados por coma. |
| `OPENAI_API_KEY` | Opcional. Habilita Whisper y visión con OpenAI. |
| `TELEGRAM_BOT_TOKEN` | Token del bot de Telegram. |
| `TELEGRAM_CHAT_ID` | Chat por defecto cuando la orden no define uno. |
| `EMAIL_BACKEND` | Backend SMTP o de consola. |
| `EMAIL_HOST`, `EMAIL_PORT` | Servidor y puerto SMTP. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Credenciales SMTP. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | Seguridad de la conexión SMTP. |
| `DEFAULT_FROM_EMAIL` | Remitente de los reportes. |

Compruebe la configuración de distribución con:

```powershell
..\.venv\Scripts\python.exe manage.py check_distribucion
```

El comando no envía reportes: valida el token de Telegram con `getMe` y abre/cierra la conexión SMTP.

## 4. Acceso y usuarios demo

- Login: `http://127.0.0.1:8000/accounts/login/`
- Administración Django: `http://127.0.0.1:8000/admin/`

Después de `seed_demo`:

| Usuario | Contraseña | Rol |
|---------|------------|-----|
| `admin` | `demo12345` | Administrador / superusuario |
| `asesor` | `demo12345` | Asesor operativo |
| `tecnico` | `demo12345` | Mecánico |
| `cliente` | `demo12345` | Cliente |

Cambie estas contraseñas antes de cualquier despliegue real.

## 5. Roles y permisos

- **ADMIN**: acceso completo, incluido el admin de Django (`/admin/`), la regeneración de tokens públicos, administración de catálogo (`ProductCategory`, `Product`), existencias por taller, configuración de IVA por sede, POS, revisión de solicitudes y cobros.
- **ASESOR**: gestión operativa de órdenes, clientes, presupuestos, PDF, distribución, punto de venta (`/store/pos/`), revisión de solicitudes de tienda (`/store/solicitudes/`) y cobros; sin admin de Django ni permisos de almacén (no crea/edita productos, IVA ni movimientos manuales).
- **MECANICO**: solo órdenes asignadas; puede cambiar estado, registrar evidencias, gestionar presupuesto, consultar existencias del catálogo (`/store/`) y proponer repuestos de tienda en órdenes activas asignadas. No puede editar catálogo, precios, stock ni cobrar.
- **CLIENTE**: solo sus propias órdenes; puede consultar el seguimiento público, aprobar o rechazar ítems del presupuesto y repuestos propuestos, consultar el catálogo (`/store/`), usar su carrito (`/store/carrito/`) y enviar solicitudes de compra (`/store/mis-solicitudes/`).

Las órdenes walk-in permiten registrar un cliente sin cuenta con nombre y teléfono.

## 6. Flujo operativo

1. **Registrar vehículo** en `/workshop/vehiculo/nuevo/` con placa, marca, modelo, año, motor y cliente.
2. **Crear orden** en `/workshop/orden/nueva/`. El sistema genera `OR-YYYY-NNN` y estado `PRE_DIAGNOSTICO`.
3. **Registrar evidencia** desde el detalle de la orden: narrativa, audio y/o imagen.
4. **Análisis IA** desde `/api/diagnostico/analizar/<orden_id>/`. El resultado muestra síntomas normalizados, tres causas con probabilidad, riesgo y pruebas sugeridas.
5. **Asignar mecánico** desde el detalle de la orden.
6. **Gestionar estado**: `PRE_DIAGNOSTICO → EN_TALLER → ESPERA_REPUESTO → LISTO → ENTREGADO`.
7. **Presupuesto**: agregar repuestos y mano de obra; el cliente puede aprobar cada ítem.
8. **PDF**: previsualizar en `/workshop/pdf/<orden_id>/` y descargar en `/workshop/pdf/<orden_id>/descargar/`.
9. **Distribución**: configurar en `/api/distribucion/configurar/<orden_id>/` y enviar en `/api/distribucion/enviar/<orden_id>/`.

Toda orden genera un enlace público `seguimiento/<token>/`; el administrador puede regenerarlo.

## 7. Pre-diagnóstico IA

### Motor local

Sin `OPENAI_API_KEY`, el sistema usa una taxonomía determinista en `diagnostico_ia/taxonomy.py`:

- Detecta componentes por palabras clave en español.
- Normaliza síntomas con códigos como `FRENOS-01` o `MOTOR-02`.
- Genera exactamente tres causas ordenadas por probabilidad.
- Ajusta el riesgo según palabras y componentes detectados.
- Propone pruebas con procedimiento y valor esperado.

### OpenAI opcional

Con `OPENAI_API_KEY`:

- Whisper transcribe notas de voz en español (`whisper-1`).
- Un modelo de visión describe fotos de evidencia (`gpt-4o-mini`).
- Ante cualquier error de red, cuota o API, se usa el resultado local sin bloquear la orden.

### Límites y criterios de riesgo

- **PUEDE_RODAR**: síntomas leves sin indicios de falla crítica.
- **PRECAUCION**: se recomienda movilizar el vehículo solo para inspección cercana.
- **NO_MOVER_GRUA**: se detectaron frenos, dirección, sobrecalentamiento, humo, fugas críticas u otra señal de alto riesgo.

Limitaciones importantes:

- La taxonomía local es orientativa y **no sustituye** la inspección de un mecánico certificado.
- Las probabilidades son relativas al ranking, no diagnósticos confirmados.
- La transcripción local no está habilitada; si no hay OpenAI, se usa la narrativa escrita.
- La confianza de transcripción se guarda en `transcripcion_confianza`; con Whisper se reporta `0.9`, sin servicio queda en `0.0`.
- La descripción local de imágenes solo reporta dimensiones y brillo; un modelo de visión externo es necesario para reconocer componentes.
- La precisión mínima del 90% en voz depende de la calidad del audio y del servicio externo; valide siempre el resultado.

## 8. PDF

El informe se genera con `xhtml2pdf` desde `templates/pdf/informe_taller.html`. Incluye:

- Datos de orden, taller, cliente y vehículo.
- Kilometraje, estado y fechas.
- Evidencias y análisis IA más reciente.
- Presupuesto con total y estado de aprobación.

Las pruebas automatizadas verifican que el PDF se genere en menos de 30 segundos y que funcione con y sin datos opcionales.

## 9. Distribución

Cada orden puede usar:

- **Telegram**: requiere `TELEGRAM_BOT_TOKEN` y un `chat_telegram_id` en la configuración de la orden o `TELEGRAM_CHAT_ID`.
- **Email**: requiere SMTP configurado y `email_destino`.
- **Ambos**: intenta los dos canales de forma independiente.
- **Ninguno**: deja disponible la descarga local.

Cada intento se registra en `EnvioReportes` con estado `Pendiente`, `Enviado` o `Fallido`. Los fallos se reintentan hasta tres veces con espera progresiva.

Para Telegram: cree un bot con `@BotFather`, copie el token y obtenga el chat ID escribiendo al bot o consultando `getUpdates`.

## 10. Tienda, inventario y punto de venta (POS)

### Catálogo y stock por sede

- **Ruta**: `/store/` (accesible para `ADMIN`, `ASESOR`, `MECANICO` y `CLIENTE`).
- Permite buscar por nombre, fabricante, SKU o categoría, filtrar por favoritos (`?favorites=1`) y seleccionar el taller/sede (`?workshop=<id>`).
- Las existencias (`WorkshopStock`) están aisladas por taller; cada producto tiene un registro independiente por sede.

### Administración de stock, catálogo e IVA

- Exclusiva para **ADMIN** desde `/admin/`:
  - `ProductCategory` y `Product`: alta y edición de categorías, productos, SKU único y precio de venta.
  - `WorkshopTaxConfiguration`: configuración del porcentaje de IVA por taller.
  - `WorkshopStock`, `InventoryMovement`, `Order` y `OrderItem`: consulta en modo solo lectura de existencias, movimientos auditables (ingreso, ajuste, consumo, venta, devolución) y órdenes históricas.
- `ASESOR`, `MECANICO` y `CLIENTE` no tienen permisos para modificar productos, precios, IVA ni movimientos de almacén.

### Carrito y solicitud de compra del cliente

1. El **CLIENTE** agrega productos disponibles de una misma sede desde `/store/` a su carrito (`/store/carrito/`).
2. Al enviar el carrito (`/store/carrito/enviar/`), se crea una solicitud en estado pendiente de aprobación (`PENDING_APPROVAL`) sin descontar stock todavía. El cliente puede consultar sus solicitudes en `/store/mis-solicitudes/`.
3. **ADMIN** o **ASESOR** revisan la solicitud en `/store/solicitudes/`, aprobando o rechazando cada línea individualmente.
4. Una vez aprobada la solicitud (`APPROVED`), **ADMIN** o **ASESOR** ejecutan el cobro (`/store/solicitudes/<order_id>/cobrar/`), lo que marca la orden como pagada (`PAID`), registra usuario y fecha de cobro y descuenta el stock de la sede una sola vez.

### Punto de venta (POS), IVA y cierre de cobros

- **Ruta**: `/store/pos/` (solo **ADMIN** y **ASESOR**).
- Permite seleccionar sede, buscar productos con stock disponible, ajustar cantidades en el panel lateral, aplicar descuento y marcar o desmarcar la exoneración de IVA (`tax_exempt`).
- El IVA se calcula usando el porcentaje configurado en `WorkshopTaxConfiguration` para la sede (o `0.00%` si no existe configuración). La orden guarda una instantánea histórica de `subtotal`, `discount`, `iva_percentage`, `tax_exempt`, `tax_amount` y `total`.
- Al cobrar (`/store/pos/cobrar/`), se registra la venta directa como `PAID` con usuario y fecha de cobro y se deduce el inventario de forma atómica (sin permitir stock negativo).

### Repuestos de tienda en órdenes de reparación

1. En órdenes de reparación activas asignadas, el **MECANICO** puede consultar existencias y proponer productos de la tienda desde el detalle de la orden (`/workshop/orden/<id>/`).
2. Cada línea propuesta queda pendiente de decisión del cliente (`PENDING`), sin descontar stock ni sumarse al importe cobrable.
3. El **CLIENTE** propietario de la orden aprueba o rechaza cada línea desde `/workshop/orden/<id>/#presupuesto`.
   - Si **aprueba**: se descuenta el stock del taller de la orden y se registra un único movimiento de inventario de tipo consumo.
   - Si **rechaza**: no se afecta el stock ni el importe.
4. El importe cobrable de la reparación suma por separado las partidas manuales aprobadas del presupuesto y las líneas de tienda aprobadas, sin duplicar líneas ni modificar el estimado original.

## 11. Problemas comunes

- **No se genera PDF**: revise `xhtml2pdf` instalado y ejecute las pruebas.
- **No hay transcripción**: configure `OPENAI_API_KEY` o utilice la narrativa escrita.
- **Telegram falla**: ejecute `check_distribucion`, confirme el chat ID y que el bot pueda enviar documentos.
- **Email falla**: confirme credenciales SMTP, TLS/SSL y que el remitente esté permitido.
- **Migraciones pendientes**: ejecute `python manage.py migrate`.
- **Datos demo dañados**: use una base limpia o actualice los vehículos/talleres existentes desde el admin.

## 12. Producción

- Use `DJANGO_DEBUG=0` y una `DJANGO_SECRET_KEY` robusta.
- Sirva archivos media y estáticos desde el servidor web, no desde Django.
- Ejecute `python manage.py migrate` en el entorno de producción.
- Configure HTTPS y copias de seguridad de la base de datos.
- No use las credenciales demo.

---

*Versión 1.1 - AutoDiag AI. Manual operativo del taller y del pre-diagnóstico IA.*
