# SargasMech AI - Sistema de Taller Mecánico con Pre-Diagnóstico IA

SargasMech AI es una aplicación web desarrollada en Django para gestionar el flujo de trabajo de un taller mecánico con diagnóstico asistido por inteligencia artificial. El sistema permite registrar órdenes de servicio, capturar síntomas del cliente, analizar fallas con IA, generar reportes PDF y distribuir información por Telegram o correo electrónico.

## Índice

- [Descripción general](#descripción-general)
- [Objetivos del proyecto](#objetivos-del-proyecto)
- [Funcionalidades principales](#funcionalidades-principales)
- [Tecnologías utilizadas](#tecnologías-utilizadas)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Requisitos previos](#requisitos-previos)
- [Instalación y configuración](#instalación-y-configuración)
- [Ejecución de la aplicación](#ejecución-de-la-aplicación)
- [Rutas principales](#rutas-principales)
- [Flujo de trabajo](#flujo-de-trabajo)
- [Documentación adicional](#documentación-adicional)
- [Notas de desarrollo](#notas-de-desarrollo)

## Descripción general

Este proyecto nace para mejorar la eficiencia operativa de talleres automotrices, especialmente en la recepción y triage inicial de vehículos. En muchos talleres, el cliente describe un síntoma de forma imprecisa (ruidos, vibraciones, luces, fallas eléctricas, humo, etc.), lo que genera retrasos y errores al diagnosticar el problema.

SargasMech AI busca reducir ese tiempo de atención con un proceso inteligente que:

- recibe la información del vehículo y del cliente,
- analiza síntomas usando IA,
- propone causas probables con niveles de riesgo,
- recomienda pruebas de taller,
- gestiona la orden de trabajo,
- genera reportes ejecutivos y técnicos en PDF,
- distribuye el reporte por los canales elegidos.

## Objetivos del proyecto

1. Automatizar la revisión preliminar de fallas mecánicas.
2. Reducir el tiempo de recepción en taller.
3. Mejorar la trazabilidad de las órdenes de trabajo.
4. Integrar información multimodal, como texto, imágenes y audio.
5. Generar reportes profesionales para clientes y coordinación interna.
6. Crear una base para futuras integraciones con IA, Telegram y correos automáticos.

## Funcionalidades principales

### 1. Gestión de órdenes de trabajo y taller
- Registro de cliente (o cliente walk-in) y vehículo con **decodificador gratuito de VIN (NHTSA)** y **fallback WMI offline (12,765 prefijos)** para autocompletar marca, modelo, año y motor.
- Estados de orden con historial de cambios y portal público de seguimiento (`/seguimiento/<token>/`).
- Asignación de mecánicos, chat de orden, evidencias multimodales y presupuesto interactivo.
- **Hoja de trabajo interna del mecánico** organizada en 3 sub-pestañas (*1. Inspección rápida*, *2. Escáner OBD-II y Notas*, *3. Cierre IA y NHTSA*): checklist rápido, bloque de escáner OBD-II, consulta gratuita de **Recalls y Fallas Comunes NHTSA** (persistida en el vehículo con traducción y resumen en español vía IA bajo demanda), notas técnicas internas e **informe técnico de cierre generado con IA**.
- **OBD-II & Herramientas** (sección dedicada en la orden): explorador visual de códigos DTC (`P/C/B/U`) respaldado por un **catálogo offline de 16,664 códigos**, **decodificador de tramas crudas ELM327 (`Mode 03`)**, **calculadora segura de PIDs OBD-II**, búsqueda de **múltiples tutoriales en YouTube**, sincronización en 1 clic hacia la Hoja de trabajo y salto directo a **Presupuesto / Repuestos**.
- **Hoja de vida por placa** (`/workshop/vehiculos/historial/`): buscador por placa, VIN, código DTC (ej. `P0300`), marca o cliente con línea de tiempo histórica de todas las visitas, boletines NHTSA guardados, checklists, lecturas OBD-II, repuestos e informes de cierre.
- **Recordatorio de aprobación de presupuesto en 1 clic** para el Asesor (mensaje listo para WhatsApp y envío por correo).
- Tarjeta de **Acciones** organizada en pasos (*1. Para el cliente* / *2. Expediente del taller*) con ayuda contextual flotante (`?`).

### 2. Pre-diagnóstico, Pool Multi-API y Asistente IA
- Análisis de síntomas del cliente (texto, imagen y audio) enriquecido con **VIN y lecturas OBD-II/DTC**, con causas probables, nivel de riesgo y pruebas sugeridas.
- **Pool Multi-API (Gemini / Ollama)** configurable desde la interfaz por módulo (`diagnostico`, `asistente_mecanico`, `cierre_caja`, `decisiones`), con prioridades, fallback automático y panel retraíble de métricas de consumo (**RPM, RPD, TPM, TPD**).
- **IA Ayudante del Mecánico (chat flotante)**: conversacional por orden con **memoria clave** compacta, **aplicación en 1 clic de sugerencias al checklist**, lectura en voz alta (TTS), manos libres configurable por palabra clave con tolerancia fonética (en Chrome) y exportación de la bitácora a **PDF**.

### 3. Tienda, Facturación y Resumen del Negocio
- Catálogo de repuestos e inventario con alertas de **stock bajo**.
- Órdenes de tienda vinculadas a reparaciones, facturación con tasa BCV y pagos multimoneda (Efectivo USD/Bs, Pago Móvil, Zelle, Binance, Punto de Venta).
- **Resumen del Negocio (Admin)**: cierre de caja diario por fecha/sede y método, gráficos de tendencia, reseña de datos y sugerencias comerciales generadas por IA.

### 4. Reportes PDF, Expedientes y Distribución
- **Separación de reportes**:
  - **Reporte / PDF Cliente**: versión limpia y puntual (vehículo, evidencias, presupuesto y totales), ocultando siempre probabilidades crudas de pre-diagnóstico IA, pruebas de taller y notas internas sin importar qué rol lo descargue.
  - **Expediente Técnico PDF**: documento completo interno del taller (pre-diagnóstico IA, checklist, notas internas, memoria clave e informe de cierre IA).
  - **Bitácora IA PDF**: exportación imprimible de la conversación del IA Ayudante del Mecánico.
- **Archivo automático por placa**: al pasar una orden a **Entregado** (o en 1 clic con *Archivar en correo*), guarda el expediente en `reportes/expedientes/<PLACA>/` y lo envía al **correo de archivo técnico** configurado (`[HOJA-VIDA] <PLACA>`).
- Envío de reportes al cliente por **Telegram individual** (vinculación en 1 clic vía `/start <token>`, menú persistente de consulta de estado/presupuesto/PDF y webhook) y correo electrónico (SMTP).

### 5. Administración del Sistema (`ADMIN_SISTEMA`)
- Configuración centralizada de SMTP, **correo de archivo técnico** (con envío automático al entregar), Telegram y pool de APIs de IA.
- **Test de Salud en 1 clic** para SMTP, Telegram e IA.
- **Bot de Averías / Chequeo Diario** (`python manage.py healthcheck_diario`): verificación programable desde la interfaz (hora editable) con alertas por Telegram (menú `Salud`, `Stock bajo`, `Caja hoy`) y respaldo por correo de soporte.
- Monitoreo de **usuarios activos** y **mapa de calor** de uso de la aplicación.

## Tecnologías utilizadas

- Python 3.13+
- Django 6.1+
- SQLite (base de datos por defecto)
- HTML / CSS / JavaScript
- xhtml2pdf para generación de PDF
- Pillow para manejo de imágenes
- ReportLab y pypdf para soporte de documentos
- Python-dotenv para configuración de entorno

## Estructura del proyecto

```text
proyectoadakedmy/
├── README.md
├── openspec/
│   ├── changes/
│   ├── config.yaml
│   └── specs/
├── taller_mecanico/
│   ├── accounts/
│   ├── diagnostico_ia/
│   ├── distribucion/
│   ├── store/
│   ├── docs/
│   ├── reportes/
│   ├── reports/
│   ├── taller_mecanico/
│   ├── templates/
│   ├── workshop/
│   ├── db.sqlite3
│   ├── manage.py
│   ├── requirements.txt
│   ├── setup.bat
│   └── start_django.bat
└── Arquitectura Técnica - Sistema de Taller Mecánico con Pre-Diagnóstico IA.pdf
```

### Descripción de módulos principales

- `accounts/`: autenticación, roles (`PerfilUsuario`), perfiles, configuración del sistema, tests de salud y actividad.
- `workshop/`: gestión de órdenes, hoja de trabajo del mecánico, IA ayudante, PDFs y flujo de taller.
- `store/`: catálogo de repuestos, inventario, facturación, pagos y resumen del negocio.
- `diagnostico_ia/`: lógica de análisis inteligente de síntomas, pool multi-API (Gemini/Ollama) y métricas de consumo.
- `distribucion/`: flujo de envío y distribución de reportes por Telegram y correo.
- `taller_mecanico/`: configuración del proyecto Django y rutas globales.
- `templates/`: plantillas HTML reutilizables y páginas del sistema.
- `docs/`: documentación complementaria del proyecto.
- `openspec/`: especificación del sistema y cambios funcionales estructurados.

## Requisitos previos

Antes de ejecutar el proyecto, asegúrate de tener instalado:

- Python 3.11 o superior
- pip
- Git
- Un entorno virtual recomendado

## Instalación y configuración

1. Entrar al proyecto:

```bash
cd taller_mecanico
```

2. Crear y activar un entorno virtual:

```bash
python -m venv venv
```

En Windows:

```bash
venv\Scripts\activate
```

En Linux/macOS:

```bash
source venv/bin/activate
```

3. Instalar dependencias:

```bash
pip install -r requirements.txt
```

4. Verificar que Django quedó instalado correctamente:

```bash
python -m django --version
```

5. Configurar variables de entorno y migrar:

```bash
cp .env.example .env
python manage.py migrate
python manage.py seed_demo
```

Edite `.env` con la clave de Django y, opcionalmente, `OPENAI_API_KEY`, Telegram y SMTP. El motor local funciona sin claves externas.

## Ejecución de la aplicación

Desde la carpeta del proyecto:

```bash
cd taller_mecanico
python manage.py runserver
```

La aplicación estará disponible en:

- http://127.0.0.1:8000/

También puedes iniciar usando el script incluido:

```bash
start_django.bat
```

## Rutas principales

El proyecto cuenta con rutas principales para acceder a los módulos clave:

```text
/                                              -> Inicio del sistema
/accounts/login/                               -> Login
/accounts/sistema/                             -> Sistema, APIs, Gmail, Test de Salud y métricas IA
/registro/                                     -> Registro público de clientes
/panel/                                        -> Redirección al panel según rol
/panel/admin/                                  -> Panel de administrador / asesor
/panel/cliente/                                -> Panel del cliente
/panel/tecnico/                                -> Panel del técnico
/panel/clientes/nuevo/                         -> Alta rápida de cliente
/seguimiento/<token>/                          -> Portal público de seguimiento
/store/                                        -> Tienda y catálogo de repuestos
/store/resumen-negocio/                        -> Cierre de caja, stock bajo, gráficos y análisis IA
/workshop/vehiculo/nuevo/                      -> Registrar vehículo (con buscador VIN NHTSA)
/workshop/vehiculo/decodificar-vin/            -> API interna de decodificación de VIN
/workshop/vehiculos/historial/                 -> Hoja de vida por placa, VIN o DTC (solo taller)
/workshop/orden/nueva/                         -> Crear nueva orden (con buscador VIN NHTSA)
/workshop/orden/lista/                         -> Lista de órdenes filtrada por rol
/workshop/orden/<id>/                          -> Detalle de orden y hoja de trabajo
/workshop/orden/<id>/hoja-trabajo/             -> Guardar checklist, OBD-II/DTC y notas internas
/workshop/orden/<id>/hoja-trabajo/aplicar-ia/  -> Aplicar sugerencias del IA Ayudante en 1 clic
/workshop/orden/<id>/hoja-trabajo/agregar-dtc/ -> Agregar código DTC desde OBD-II & Herramientas
/workshop/api/dtc/                             -> Catálogo DTC (español + 16,664 códigos offline)
/workshop/api/obd-calc/                        -> Calculadora segura de PIDs OBD-II (bytes hex)
/workshop/api/obd-mode03/                      -> Decodificador de tramas crudas ELM327 Mode 03
/workshop/api/youtube-tutorial/                -> Búsqueda de múltiples tutoriales en YouTube
/workshop/orden/<id>/nhtsa/                    -> Recalls y fallas comunes NHTSA (con cache por vehículo)
/workshop/orden/<id>/resumen-cierre/           -> Generar informe técnico de cierre IA
/workshop/orden/<id>/archivar-expediente/      -> Guardar en carpeta de placa y enviar a archivo
/workshop/orden/<id>/asistente-ia/             -> IA Ayudante conversacional del mecánico
/workshop/orden/<id>/asistente-ia/pdf/         -> Exportar bitácora del IA Ayudante en PDF
/workshop/pdf/<id>/                            -> Vista previa del reporte para el cliente
/workshop/pdf/<id>/descargar/                  -> Descarga del PDF para el cliente
/workshop/pdf/<id>/expediente/                 -> Descarga del Expediente Técnico PDF (solo taller)
/api/diagnostico/analizar/<id>/                -> Diagnóstico IA
/api/diagnostico/resultado/<id>/               -> Resultado del análisis
/api/distribucion/configurar/<id>/             -> Configuración de entrega
/api/distribucion/enviar/<id>/                 -> Envío de reporte
```

## Roles y acceso

El sistema usa `PerfilUsuario` sobre el `User` de Django con cinco roles:

- `ADMIN_SISTEMA`: configuración técnica (SMTP, Telegram, pool de APIs IA, Test de Salud, usuarios activos y mapa de calor).
- `ADMIN`: acceso operativo completo, cierre de caja, resumen del negocio y Django admin.
- `ASESOR`: acceso operativo completo, recordatorios de presupuesto y atención al cliente (sin Django admin).
- `MECANICO`: órdenes asignadas; hoja de trabajo interna, IA ayudante, evidencias y presupuesto.
- `CLIENTE`: solo sus órdenes y compras; alta, seguimiento y aprobación de presupuesto.

Los clientes pueden registrarse públicamente. Los técnicos y asesores se crean desde el admin o con el comando de datos demo:

```bash
python manage.py seed_demo
```

Credenciales locales de demostración: `admin`, `asesor`, `tecnico` y `cliente`, todas con contraseña `demo12345`.

VINs de prueba para validar el flujo completo (Decodificador NHTSA + fallback WMI + Recalls/Fallas):
- `1HGCM82633A004352` (Honda Accord 2003)
- `2HGFC2F59JH500001` (Honda Civic 2018)
- `1FA6P8CF5H5200001` (Ford Mustang 2017)
- `4T1B11HK5JU000001` (Toyota Camry 2018)
- `5YJ3E1EA7JF000001` (Tesla Model 3 2018 — útil para probar fallback WMI offline)

Datos de demostración para **OBD-II & Herramientas**:
- **Códigos DTC (Explorador P/C/B/U + YouTube + Repuestos)**: `P0300, P0171, P0420, C0035, B0001, U0100, P2000`
- **Tramas crudas ELM327 (Mode 03)**:
  - `43 01 0C 02 34` → decodifica `P010C`, `P0234`
  - `43 01 72 05 00 04 42` → decodifica `P0172`, `P0500`, `P0442`
  - `43 00 00 00 00` → trama válida sin códigos almacenados
- **Calculadora de PIDs OBD-II**:
  - `010C` (RPM): `Byte A = 0B`, `Byte B = B8` → `750 RPM`
  - `0105` (Temp. refrigerante): `Byte A = 82` → `90 °C`
  - `0110` (MAF): `Byte A = 01`, `Byte B = 90` → `4 g/s`
  - `0142` (Voltaje módulo): `Byte A = 37`, `Byte B = 78` → `14.199 V` / `~14.2 V`

Las órdenes walk-in permiten registrar un cliente sin cuenta indicando nombre y teléfono. Toda orden genera un enlace público `seguimiento/<token>/` que el administrador o asesor puede compartir.

## Flujo de trabajo

1. El cliente solicita atención en el taller.
2. Se registra la orden con datos del vehículo y síntoma.
3. El sistema procesa la información con IA.
4. Se genera un diagnóstico probable:
   - causas,
   - riesgo,
   - pruebas sugeridas,
   - recomendaciones.
5. El técnico revisa la orden y cambia su estado.
6. Se genera un PDF del reporte.
7. El reporte se distribuye por Telegram, correo o ambos.

## Documentación adicional

Este proyecto incluye documentación complementaria en:

- `taller_mecanico/docs/usuario_informacion.md`
- `openspec/changes/...` para la especificación funcional y cambios del sistema

## Notas de desarrollo

- El sistema incluye autenticación, roles, paneles, gestión de órdenes, tienda, facturación, hoja de trabajo, IA ayudante, PDFs y distribución.
- `Taller` y `Vehiculo` son entidades persistentes; `OrdenFalla` conserva códigos `OR-YYYY-NNN` y tickets `TKT-YYYY-NNN`.
- Las integraciones de IA (Gemini / Ollama), SMTP y Telegram pueden configurarse desde `Sistema, APIs y Gmail` (`ADMIN_SISTEMA`) sin reiniciar el servidor, con registro de consumo por modelo/API.
- En el modo voz del IA Ayudante, la lectura en voz alta (`speechSynthesis`) funciona en navegadores modernos; el dictado continuo Web Speech (`SpeechRecognition`) requiere Google Chrome (otros navegadores como Edge o Brave bloquean el servicio de voz de Google).
- La generación de PDF usa `xhtml2pdf` y está cubierta por pruebas automatizadas.
- Para desplegar actualizaciones en **PythonAnywhere**: ejecutar `git pull`, `python manage.py migrate`, `python manage.py collectstatic --noinput` y recargar la aplicación web desde el panel.

## Siguiente evolución recomendada

- Añadir aislamiento multi-taller por usuario y permisos por taller.
- Incorporar notificaciones en tiempo real y auditoría de cambios de estado.
- Añadir flujo de invitación o restablecimiento de contraseña para clientes rápidos.
- Endurecer la validación de archivos y almacenar media en un servicio externo.
- Medir precisión real de transcripción y visión con un conjunto de pruebas del taller.

## Licencia

Este proyecto se entrega como desarrollo local de aplicación interna para taller mecánico. Si se va a distribuir en un entorno profesional, se recomienda revisar la licencia adecuada antes de su uso comercial o publicación pública.
