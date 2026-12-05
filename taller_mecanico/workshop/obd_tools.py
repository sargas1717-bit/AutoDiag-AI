"""Herramientas OBD-II: evaluador seguro de PIDs hexadecimales y buscador de tutoriales YouTube."""

import ast
import json
import operator
import re
import urllib.parse
import urllib.request

SAFE_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

MAX_EXPONENT = 100

OBD_PID_PRESETS = [
    {
        'pid': '010C',
        'nombre': 'RPM del motor',
        'formula': '(A * 256 + B) / 4',
        'unidad': 'RPM',
        'bytes': 2,
        'ejemplo': 'A=0B, B=B8 -> 750 RPM',
    },
    {
        'pid': '0105',
        'nombre': 'Temperatura del refrigerante (ECT)',
        'formula': 'A - 40',
        'unidad': '°C',
        'bytes': 1,
        'ejemplo': 'A=82 -> 90 °C',
    },
    {
        'pid': '010D',
        'nombre': 'Velocidad del vehículo (VSS)',
        'formula': 'A',
        'unidad': 'km/h',
        'bytes': 1,
        'ejemplo': 'A=50 -> 80 km/h',
    },
    {
        'pid': '0111',
        'nombre': 'Posición del acelerador (TPS)',
        'formula': '(A * 100) / 255',
        'unidad': '%',
        'bytes': 1,
        'ejemplo': 'A=33 -> 20%',
    },
    {
        'pid': '0110',
        'nombre': 'Flujo de aire (MAF)',
        'formula': '(A * 256 + B) / 100',
        'unidad': 'g/s',
        'bytes': 2,
        'ejemplo': 'A=01, B=90 -> 4 g/s',
    },
    {
        'pid': '0106',
        'nombre': 'Fuel Trim (STFT / LTFT)',
        'formula': '(A - 128) * 100 / 128',
        'unidad': '%',
        'bytes': 1,
        'ejemplo': 'A=88 -> +6.25%',
    },
    {
        'pid': '010E',
        'nombre': 'Avance de encendido',
        'formula': '(A - 128) / 2',
        'unidad': '°',
        'bytes': 1,
        'ejemplo': 'A=98 -> +12°',
    },
    {
        'pid': '0142',
        'nombre': 'Voltaje módulo de control',
        'formula': '(A * 256 + B) / 1000',
        'unidad': 'V',
        'bytes': 2,
        'ejemplo': 'A=37, B=78 -> 14.2 V',
    },
]


def safe_eval(formula: str, variables: dict) -> float:
    """Evalúa de forma segura una fórmula aritmética usando solo operaciones básicas."""
    formula_str = (formula or '').strip()
    if not formula_str:
        raise ValueError('La fórmula no puede estar vacía.')
    try:
        tree = ast.parse(formula_str, mode='eval')
    except SyntaxError as exc:
        raise ValueError(f'Sintaxis de fórmula inválida: {exc}') from exc

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return node.value
            raise ValueError(f'Constante no soportada: {type(node.value).__name__}')
        if isinstance(node, ast.Name):
            if node.id in variables:
                return variables[node.id]
            raise ValueError(f'Variable desconocida: {node.id} (usa A, B, C, D)')
        if isinstance(node, ast.BinOp):
            op_type = type(node.op)
            if op_type not in SAFE_OPERATORS:
                raise ValueError(f'Operador no soportado: {op_type.__name__}')
            left = _eval(node.left)
            right = _eval(node.right)
            if op_type is ast.Pow and abs(right) > MAX_EXPONENT:
                raise ValueError(f'Exponente demasiado grande (máx. {MAX_EXPONENT})')
            if op_type in (ast.Div, ast.FloorDiv, ast.Mod) and right == 0:
                raise ValueError('División entre cero')
            return SAFE_OPERATORS[op_type](left, right)
        if isinstance(node, ast.UnaryOp):
            op_type = type(node.op)
            if op_type not in SAFE_OPERATORS:
                raise ValueError(f'Operador no soportado: {op_type.__name__}')
            return SAFE_OPERATORS[op_type](_eval(node.operand))
        raise ValueError(f'Expresión no soportada: {type(node).__name__}')

    return _eval(tree)


def _parse_hex_byte(raw: str, nombre: str) -> int:
    limpio = (raw or '').strip().upper().replace('0X', '')
    if not limpio:
        raise ValueError(f'Falta el byte {nombre}.')
    try:
        val = int(limpio, 16)
    except ValueError as exc:
        raise ValueError(f'Byte {nombre} inválido ({raw!r}). Debe ser hexadecimal (00-FF).') from exc
    if not (0 <= val <= 255):
        raise ValueError(f'Byte {nombre} fuera de rango (00-FF): {val}.')
    return val


def calcular_pid_obd(formula: str, byte_a: str, byte_b: str = '', byte_c: str = '', byte_d: str = '', unidad: str = '') -> dict:
    """Calcula un valor OBD-II a partir de bytes hexadecimales A..D y una fórmula."""
    a = _parse_hex_byte(byte_a, 'A')
    b = _parse_hex_byte(byte_b, 'B') if (byte_b or '').strip() else 0
    c = _parse_hex_byte(byte_c, 'C') if (byte_c or '').strip() else 0
    d = _parse_hex_byte(byte_d, 'D') if (byte_d or '').strip() else 0

    resultado = safe_eval(formula, {'A': a, 'B': b, 'C': c, 'D': d})
    if isinstance(resultado, float) and resultado.is_integer():
        resultado_num = int(resultado)
        resultado_str = str(resultado_num)
    elif isinstance(resultado, float):
        resultado_num = round(resultado, 4)
        resultado_str = f'{resultado:.4f}'.rstrip('0').rstrip('.')
    else:
        resultado_num = resultado
        resultado_str = str(resultado)

    desglose = [f'A=0x{a:02X} ({a})']
    if (byte_b or '').strip():
        desglose.append(f'B=0x{b:02X} ({b})')
    if (byte_c or '').strip():
        desglose.append(f'C=0x{c:02X} ({c})')
    if (byte_d or '').strip():
        desglose.append(f'D=0x{d:02X} ({d})')

    return {
        'ok': True,
        'formula': formula.strip(),
        'bytes': ', '.join(desglose),
        'resultado': resultado_num,
        'resultado_texto': f'{resultado_str} {unidad}'.strip() if unidad else resultado_str,
    }


def _extraer_videos_yt_initial_data(html: str, limit: int = 4) -> list:
    """Extrae videos con título, canal y duración desde ytInitialData si está presente."""
    match = re.search(r'var ytInitialData\s*=\s*(\{.*?\});</script>', html, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []

    encontrados = []
    vistos = set()

    def _recorrer(nodo):
        if len(encontrados) >= limit:
            return
        if isinstance(nodo, dict):
            vr = nodo.get('videoRenderer')
            if isinstance(vr, dict):
                vid = (vr.get('videoId') or '').strip()
                if vid and vid not in vistos:
                    vistos.add(vid)
                    runs_titulo = (vr.get('title') or {}).get('runs') or []
                    titulo = ''.join(r.get('text', '') for r in runs_titulo).strip() or f'Video {vid}'
                    runs_canal = (vr.get('ownerText') or {}).get('runs') or []
                    canal = ''.join(r.get('text', '') for r in runs_canal).strip()
                    duracion = ((vr.get('lengthText') or {}).get('simpleText') or '').strip()
                    encontrados.append({
                        'video_id': vid,
                        'titulo': titulo,
                        'canal': canal,
                        'duracion': duracion,
                        'url': f'https://www.youtube.com/watch?v={vid}',
                        'thumbnail': f'https://img.youtube.com/vi/{vid}/hqdefault.jpg',
                    })
                return
            for v in nodo.values():
                _recorrer(v)
        elif isinstance(nodo, list):
            for item in nodo:
                _recorrer(item)

    _recorrer(data)
    return encontrados


def buscar_tutorial_youtube(query: str, limit: int = 4) -> dict:
    """Busca varios tutoriales en YouTube y devuelve lista de videos + enlace de búsqueda."""
    consulta = (query or '').strip()
    if not consulta:
        raise ValueError('Debes indicar un código DTC o consulta.')

    max_videos = max(1, min(int(limit or 4), 8))
    search_url = f'https://www.youtube.com/results?search_query={urllib.parse.quote_plus(consulta)}'
    req = urllib.request.Request(
        search_url,
        headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
        },
    )
    videos = []
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            html = resp.read().decode('utf-8', errors='ignore')
        videos = _extraer_videos_yt_initial_data(html, limit=max_videos)
        if not videos:
            vistos = set()
            for vid in re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html):
                if vid in vistos:
                    continue
                vistos.add(vid)
                videos.append({
                    'video_id': vid,
                    'titulo': f'Tutorial YouTube ({vid})',
                    'canal': '',
                    'duracion': '',
                    'url': f'https://www.youtube.com/watch?v={vid}',
                    'thumbnail': f'https://img.youtube.com/vi/{vid}/hqdefault.jpg',
                })
                if len(videos) >= max_videos:
                    break
    except Exception:
        videos = []

    primero = videos[0] if videos else None
    return {
        'ok': True,
        'videos': videos,
        'video_id': primero['video_id'] if primero else '',
        'url': primero['url'] if primero else search_url,
        'thumbnail': primero['thumbnail'] if primero else '',
        'search_url': search_url,
        'directo': bool(videos),
    }


_MODE03_PREFIJOS = ('P', 'C', 'B', 'U')


def decodificar_trama_mode03(trama_hex: str) -> dict:
    """Decodifica una respuesta hexadecimal ELM327 Mode 03 (ej. '43 01 0C 02 34') a códigos DTC."""
    from .obd_codes import buscar_dtc

    limpio = re.sub(r'0X', '', (trama_hex or '').upper())
    tokens = [t for t in re.split(r'[\s,;:-]+', limpio) if t]
    if not tokens:
        raise ValueError('Pega una trama hexadecimal Mode 03 (ej. 43 01 0C 02 34).')

    # Soportar trama continua sin espacios (ej. "43010C0234")
    if len(tokens) == 1 and len(tokens[0]) > 2:
        raw_hex = tokens[0]
        if len(raw_hex) % 2 != 0:
            raise ValueError('La trama hexadecimal debe tener un número par de dígitos.')
        tokens = [raw_hex[i:i + 2] for i in range(0, len(raw_hex), 2)]

    bytes_vals = []
    for tok in tokens:
        try:
            val = int(tok, 16)
        except ValueError as exc:
            raise ValueError(f'Byte hexadecimal inválido: {tok!r}.') from exc
        if not (0 <= val <= 255):
            raise ValueError(f'Byte fuera de rango (00-FF): {tok!r}.')
        bytes_vals.append(val)

    # Quitar cabecera 43 (respuesta positiva estándar de Mode 03) si está presente
    if bytes_vals and bytes_vals[0] == 0x43:
        bytes_vals = bytes_vals[1:]

    if len(bytes_vals) < 2:
        return {'ok': True, 'codigos': [], 'dtcs': [], 'sin_fallas': True}

    codigos = []
    vistos = set()
    for i in range(0, len(bytes_vals) - 1, 2):
        b1, b2 = bytes_vals[i], bytes_vals[i + 1]
        if b1 == 0 and b2 == 0:
            continue
        prefijo = _MODE03_PREFIJOS[(b1 >> 6) & 0x03]
        d2 = (b1 >> 4) & 0x03
        d3 = b1 & 0x0F
        d4 = (b2 >> 4) & 0x0F
        d5 = b2 & 0x0F
        codigo = f'{prefijo}{d2}{d3:X}{d4:X}{d5:X}'
        if codigo not in vistos:
            vistos.add(codigo)
            codigos.append(codigo)

    dtcs = [buscar_dtc(c) for c in codigos]
    return {
        'ok': True,
        'codigos': codigos,
        'dtcs': dtcs,
        'sin_fallas': len(codigos) == 0,
    }
