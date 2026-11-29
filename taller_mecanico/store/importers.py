import csv
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree import ElementTree as ET

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.models import PerfilUsuario
from accounts.permissions import rol_de

from .models import InventoryMovement, Product, ProductCategory, WorkshopStock
from .services import record_inventory_movement

TEMPLATE_HEADERS = [
    'sku',
    'nombre',
    'fabricante',
    'categoria',
    'precio_venta',
    'unidad',
    'existencia',
    'favorito',
]

_UNIT_ALIASES = {
    '': Product.Unit.PIECE,
    'piece': Product.Unit.PIECE,
    'unidad': Product.Unit.PIECE,
    'u': Product.Unit.PIECE,
    'liter': Product.Unit.LITER,
    'litro': Product.Unit.LITER,
    'l': Product.Unit.LITER,
    'kilogram': Product.Unit.KILOGRAM,
    'kilogramo': Product.Unit.KILOGRAM,
    'kg': Product.Unit.KILOGRAM,
    'set': Product.Unit.SET,
    'juego': Product.Unit.SET,
    'other': Product.Unit.OTHER,
    'otro': Product.Unit.OTHER,
}

_TRUTHY_VALUES = {'1', 'si', 'sí', 'yes', 'true', 'verdadero', 'x'}
_FALSY_VALUES = {'', '0', 'no', 'false', 'falso'}
_CELL_REF_RE = re.compile(r'^([A-Z]+)')
_PRICE_QUANT = Decimal('0.01')
_QTY_QUANT = Decimal('0.001')


def build_inventory_template_csv():
    """Return a Venezuela-locale CSV template (UTF-8 BOM, ';' delimiter, ',' decimals)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=';', lineterminator='\r\n')
    writer.writerow(TEMPLATE_HEADERS)
    writer.writerow([
        'FLT-ACE-001',
        'Filtro de aceite sintético',
        'Bosch',
        'Filtros',
        '12,50',
        'unidad',
        '15,000',
        'si',
    ])
    writer.writerow([
        'ACE-5W30-01',
        'Aceite sintético 5W-30',
        'Shell',
        'Lubricantes',
        '9,80',
        'litro',
        '24,000',
        'no',
    ])
    return buffer.getvalue().encode('utf-8-sig')


def _format_regional_decimal(value):
    return str(value).replace('.', ',')


def build_inventory_export_csv(workshop):
    """Export current workshop inventory in Venezuela CSV format for backup or re-import."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=';', lineterminator='\r\n')
    writer.writerow(TEMPLATE_HEADERS)

    stocks = {
        row.product_id: row.quantity
        for row in WorkshopStock.objects.filter(workshop=workshop)
    }
    products = Product.objects.filter(is_active=True).select_related('category')
    for product in products:
        qty = stocks.get(product.pk, Decimal('0.000'))
        writer.writerow([
            product.sku,
            product.name,
            product.manufacturer,
            product.category.name,
            _format_regional_decimal(product.sale_price),
            product.get_unit_display().lower(),
            _format_regional_decimal(qty),
            'si' if product.is_favorite else 'no',
        ])
    return buffer.getvalue().encode('utf-8-sig')


def parse_regional_decimal(raw_value, *, field_label):
    """Parse numbers formatted with either Venezuelan (1.250,50) or dot (1250.50) decimals."""
    text = str(raw_value or '').strip()
    if not text:
        raise ValidationError(f'El campo "{field_label}" es obligatorio.')

    cleaned = text.replace(' ', '')
    if ',' in cleaned and '.' in cleaned:
        if cleaned.rfind(',') > cleaned.rfind('.'):
            cleaned = cleaned.replace('.', '').replace(',', '.')
        else:
            cleaned = cleaned.replace(',', '')
    elif ',' in cleaned:
        cleaned = cleaned.replace(',', '.')

    try:
        value = Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(
            f'El campo "{field_label}" tiene un número inválido: "{text}".'
        ) from exc

    if not value.is_finite() or value < 0:
        raise ValidationError(
            f'El campo "{field_label}" no puede ser negativo.'
        )
    return value


def _parse_bool(raw_value, *, field_label):
    normalized = str(raw_value or '').strip().lower()
    if normalized in _TRUTHY_VALUES:
        return True
    if normalized in _FALSY_VALUES:
        return False
    raise ValidationError(
        f'El campo "{field_label}" debe ser si/no (recibido: "{raw_value}").'
    )


def _decode_csv_bytes(raw_bytes):
    for encoding in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValidationError('No se pudo decodificar el archivo CSV en UTF-8 o Latin-1.')


def _detect_csv_delimiter(sample_text):
    first_line = sample_text.splitlines()[0] if sample_text.splitlines() else ''
    if ';' in first_line:
        return ';'
    if ',' in first_line:
        return ','
    if '\t' in first_line:
        return '\t'
    return ';'


def _read_csv_rows(raw_bytes):
    text = _decode_csv_bytes(raw_bytes)
    if not text.strip():
        raise ValidationError('La hoja de cálculo está vacía.')
    delimiter = _detect_csv_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [row for row in reader if any(str(cell).strip() for cell in row)]


def _col_letters_to_index(col_letters):
    index = 0
    for ch in col_letters:
        index = index * 26 + (ord(ch) - ord('A') + 1)
    return index - 1


def _read_xlsx_rows(raw_bytes):
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValidationError('El archivo .xlsx no es válido o está dañado.') from exc

    with archive:
        shared_strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            sst_root = ET.fromstring(archive.read('xl/sharedStrings.xml'))
            for si in sst_root.iter():
                if si.tag.endswith('}si') or si.tag == 'si':
                    parts = [
                        t.text or ''
                        for t in si.iter()
                        if t.tag.endswith('}t') or t.tag == 't'
                    ]
                    shared_strings.append(''.join(parts))

        sheet_names = sorted(
            name for name in archive.namelist()
            if name.startswith('xl/worksheets/sheet') and name.endswith('.xml')
        )
        if not sheet_names:
            raise ValidationError('El archivo .xlsx no contiene hojas de cálculo.')

        sheet_root = ET.fromstring(archive.read(sheet_names[0]))
        rows = []
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith('}row') or row_el.tag == 'row'):
                continue
            row_values = {}
            max_col = -1
            for cell in row_el:
                if not (cell.tag.endswith('}c') or cell.tag == 'c'):
                    continue
                ref = cell.attrib.get('r', '')
                match = _CELL_REF_RE.match(ref)
                col_idx = _col_letters_to_index(match.group(1)) if match else max_col + 1
                max_col = max(max_col, col_idx)

                cell_type = cell.attrib.get('t', '')
                value = ''
                if cell_type == 'inlineStr':
                    parts = [
                        t.text or ''
                        for t in cell.iter()
                        if t.tag.endswith('}t') or t.tag == 't'
                    ]
                    value = ''.join(parts)
                else:
                    v_el = next(
                        (child for child in cell if child.tag.endswith('}v') or child.tag == 'v'),
                        None,
                    )
                    if v_el is not None and v_el.text is not None:
                        if cell_type == 's':
                            idx = int(v_el.text)
                            value = shared_strings[idx] if 0 <= idx < len(shared_strings) else ''
                        else:
                            value = v_el.text
                row_values[col_idx] = value

            if max_col >= 0:
                row = [row_values.get(i, '') for i in range(max_col + 1)]
                if any(str(c).strip() for c in row):
                    rows.append(row)
        return rows


def read_spreadsheet_rows(uploaded_file):
    """Read header and data rows from an uploaded .csv or .xlsx file."""
    filename = (getattr(uploaded_file, 'name', '') or '').lower()
    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise ValidationError('El archivo seleccionado está vacío.')

    if filename.endswith('.xlsx'):
        rows = _read_xlsx_rows(raw_bytes)
    elif filename.endswith('.csv') or filename.endswith('.txt'):
        rows = _read_csv_rows(raw_bytes)
    else:
        raise ValidationError('Formato no soportado. Sube un archivo .csv o .xlsx.')

    if len(rows) < 2:
        raise ValidationError(
            'La hoja debe incluir la fila de encabezados y al menos una fila de datos.'
        )
    return rows


def _normalize_headers(header_row):
    headers = [str(cell or '').strip().lower() for cell in header_row]
    required = {'sku', 'nombre', 'categoria', 'precio_venta', 'existencia'}
    missing = sorted(required - set(headers))
    if missing:
        raise ValidationError(
            f'Faltan columnas obligatorias en el encabezado: {", ".join(missing)}.'
        )
    return {name: idx for idx, name in enumerate(headers) if name}


@transaction.atomic
def import_inventory_spreadsheet(*, uploaded_file, workshop, user, mode='add'):
    """Import products and workshop stock from a spreadsheet with full auditability."""
    if not user or not user.is_authenticated or rol_de(user) != PerfilUsuario.Rol.ADMIN:
        raise PermissionDenied
    if mode not in ('add', 'set'):
        raise ValidationError('Modo de importación inválido.')
    if not workshop or not workshop.activo:
        raise ValidationError('Selecciona un taller activo.')

    rows = read_spreadsheet_rows(uploaded_file)
    col_map = _normalize_headers(rows[0])

    def _cell(row, key):
        idx = col_map.get(key)
        if idx is None or idx >= len(row):
            return ''
        return str(row[idx] or '').strip()

    errors = []
    parsed_rows = []
    seen_skus = set()

    for line_num, row in enumerate(rows[1:], start=2):
        sku = _cell(row, 'sku')
        name = _cell(row, 'nombre')
        manufacturer = _cell(row, 'fabricante')
        category_name = _cell(row, 'categoria')
        unit_raw = _cell(row, 'unidad').lower()
        favorite_raw = _cell(row, 'favorito')

        if not sku:
            errors.append(f'Fila {line_num}: el SKU es obligatorio.')
            continue
        sku_key = sku.lower()
        if sku_key in seen_skus:
            errors.append(f'Fila {line_num}: el SKU "{sku}" está repetido en el archivo.')
            continue
        seen_skus.add(sku_key)

        if not name:
            errors.append(f'Fila {line_num}: el nombre es obligatorio.')
            continue
        if not category_name:
            errors.append(f'Fila {line_num}: la categoría es obligatoria.')
            continue
        if unit_raw not in _UNIT_ALIASES:
            errors.append(
                f'Fila {line_num}: unidad "{unit_raw}" no válida '
                '(usa unidad, litro, kilogramo, juego u otro).'
            )
            continue

        try:
            sale_price = parse_regional_decimal(
                _cell(row, 'precio_venta'),
                field_label='precio_venta',
            ).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
            quantity = parse_regional_decimal(
                _cell(row, 'existencia'),
                field_label='existencia',
            ).quantize(_QTY_QUANT, rounding=ROUND_HALF_UP)
            is_favorite = _parse_bool(favorite_raw, field_label='favorito')
        except ValidationError as exc:
            for msg in exc.messages:
                errors.append(f'Fila {line_num}: {msg}')
            continue

        parsed_rows.append({
            'sku': sku,
            'name': name,
            'manufacturer': manufacturer,
            'category_name': category_name,
            'sale_price': sale_price,
            'unit': _UNIT_ALIASES[unit_raw],
            'quantity': quantity,
            'is_favorite': is_favorite,
        })

    if errors:
        raise ValidationError(errors)

    created_products = 0
    updated_products = 0
    movements_recorded = 0

    for item in parsed_rows:
        category, _ = ProductCategory.objects.get_or_create(
            name=item['category_name'],
            defaults={'is_active': True},
        )
        product, created = Product.objects.update_or_create(
            sku=item['sku'],
            defaults={
                'name': item['name'],
                'manufacturer': item['manufacturer'],
                'category': category,
                'sale_price': item['sale_price'],
                'unit': item['unit'],
                'is_favorite': item['is_favorite'],
                'is_active': True,
            },
        )
        if created:
            created_products += 1
        else:
            updated_products += 1

        stock, _ = WorkshopStock.objects.get_or_create(
            product=product,
            workshop=workshop,
            defaults={'quantity': Decimal('0.000')},
        )

        if mode == 'add':
            if item['quantity'] > 0:
                record_inventory_movement(
                    stock=stock,
                    movement_type=InventoryMovement.MovementType.RECEIPT,
                    quantity=item['quantity'],
                    reason='Importación masiva de inventario',
                    user=user,
                )
                movements_recorded += 1
        else:
            delta = (item['quantity'] - stock.quantity).quantize(
                _QTY_QUANT,
                rounding=ROUND_HALF_UP,
            )
            if delta > 0:
                record_inventory_movement(
                    stock=stock,
                    movement_type=InventoryMovement.MovementType.ADJUSTMENT_IN,
                    quantity=delta,
                    reason='Ajuste por importación masiva de inventario',
                    user=user,
                )
                movements_recorded += 1
            elif delta < 0:
                record_inventory_movement(
                    stock=stock,
                    movement_type=InventoryMovement.MovementType.ADJUSTMENT_OUT,
                    quantity=abs(delta),
                    reason='Ajuste por importación masiva de inventario',
                    user=user,
                )
                movements_recorded += 1

    return {
        'created_products': created_products,
        'updated_products': updated_products,
        'movements_recorded': movements_recorded,
        'total_rows': len(parsed_rows),
        'workshop': workshop,
    }
