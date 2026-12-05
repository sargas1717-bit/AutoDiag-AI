"""Decodificador de VIN y consultas NHTSA gratuitas (vPIC, Recalls y Quejas)."""

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

_VIN_YEAR_CHARS = 'ABCDEFGHJKLMNPRSTVWXY123456789'


@lru_cache(maxsize=1)
def _cargar_wmi_offline():
    ruta = Path(__file__).resolve().parent / 'data' / 'wmi_catalog.json.gz'
    if not ruta.exists():
        return {}
    try:
        with gzip.open(ruta, 'rt', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _anio_desde_vin(vin_limpio):
    """Decodifica el año aproximado ISO 3779 desde el carácter 10 del VIN."""
    if len(vin_limpio) != 17:
        return None
    codigo = vin_limpio[9]
    if codigo not in _VIN_YEAR_CHARS:
        return None
    idx = _VIN_YEAR_CHARS.index(codigo)
    # En Norteamérica/ISO 3779: si posición 7 es letra, ciclo 2010+; si dígito, 1980-2009
    es_ciclo_moderno = vin_limpio[6].isalpha()
    base = 2010 if es_ciclo_moderno else 1980
    anio = base + idx
    if anio > 2030:
        anio -= 30
    return anio


def decodificar_vin_wmi_offline(vin):
    """Decodifica fabricante, país y año aproximado usando el catálogo WMI local."""
    vin_limpio = (vin or '').strip().upper()
    if len(vin_limpio) != 17 or not vin_limpio.isalnum():
        raise ValueError('El VIN debe tener exactamente 17 caracteres alfanuméricos.')

    wmi_map = _cargar_wmi_offline()
    entrada = wmi_map.get(vin_limpio[:3])
    if not entrada:
        return None

    fabricante = (entrada.get('f') or '').title()
    pais = (entrada.get('p') or '').strip()
    anio = _anio_desde_vin(vin_limpio)
    if not fabricante and not pais:
        return None

    return {
        'ok': True,
        'vin': vin_limpio,
        'marca': fabricante,
        'modelo': '',
        'anio': anio,
        'motor': '',
        'combustible': '',
        'pais': pais,
        'fuente': 'wmi_offline',
    }


def decodificar_vin_nhtsa(vin):
    """Consulta vpic.nhtsa.dot.gov y devuelve marca, modelo, año y motor (con fallback WMI offline)."""
    vin_limpio = (vin or '').strip().upper()
    if len(vin_limpio) != 17 or not vin_limpio.isalnum():
        raise ValueError('El VIN debe tener exactamente 17 caracteres alfanuméricos.')

    url = f'https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{vin_limpio}?format=json'
    req = urllib.request.Request(url, headers={'User-Agent': 'SargasMech-AI/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception as exc:
        offline = decodificar_vin_wmi_offline(vin_limpio)
        if offline:
            return offline
        raise RuntimeError(f'No se pudo consultar la API de NHTSA: {exc}') from exc

    valores = {
        item.get('Variable'): (item.get('Value') or '').strip()
        for item in (data.get('Results') or [])
        if item.get('Variable') and item.get('Value') not in (None, '', 'Not Applicable')
    }

    marca = valores.get('Make', '').title()
    modelo = valores.get('Model', '').strip()
    anio_raw = valores.get('Model Year', '').strip()
    anio = int(anio_raw) if anio_raw.isdigit() else None
    cilindrada = valores.get('Displacement (L)', '').strip()
    cilindros = valores.get('Engine Number of Cylinders', '').strip()
    motor = ''
    if cilindrada:
        motor = f'{cilindrada}L'
        if cilindros:
            motor = f'{motor} ({cilindros} cil.)'
    elif cilindros:
        motor = f'{cilindros} cil.'

    if not any([marca, modelo, anio]):
        offline = decodificar_vin_wmi_offline(vin_limpio)
        if offline:
            return offline
        raise ValueError('La NHTSA no devolvió datos de vehículo para ese VIN.')

    return {
        'ok': True,
        'vin': vin_limpio,
        'marca': marca,
        'modelo': modelo,
        'anio': anio,
        'motor': motor,
        'combustible': valores.get('Fuel Type - Primary', ''),
        'fuente': 'nhtsa',
    }


def _traducir_componente_nhtsa(nombre):
    raw = (nombre or '').strip()
    if not raw:
        return ''
    mapa = {
        'ENGINE': 'Motor',
        'FUEL SYSTEM': 'Sistema de combustible',
        'SERVICE BRAKES': 'Frenos de servicio',
        'BRAKES': 'Frenos',
        'PARKING BRAKE': 'Freno de estacionamiento',
        'AIR BAGS': 'Airbags',
        'STEERING': 'Dirección',
        'SUSPENSION': 'Suspensión',
        'ELECTRICAL SYSTEM': 'Sistema eléctrico',
        'POWER TRAIN': 'Tren motriz / Transmisión',
        'TIRES': 'Neumáticos',
        'WHEELS': 'Ruedas',
        'COOLING SYSTEM': 'Sistema de refrigeración',
        'EXTERIOR LIGHTING': 'Iluminación exterior',
        'SEAT BELTS': 'Cinturones de seguridad',
        'VISIBILITY': 'Visibilidad / Parabrisas',
        'STRUCTURE': 'Carrocería / Estructura',
    }
    partes = [p.strip() for p in raw.split(',') if p.strip()]
    traducidas = []
    for p in partes:
        up = p.upper()
        match = next((v for k, v in mapa.items() if k in up), None)
        traducidas.append(match or p)
    return ', '.join(dict.fromkeys(traducidas))


def _get_json_nhtsa(url, timeout=10):
    req = urllib.request.Request(url, headers={'User-Agent': 'SargasMech-AI/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {'results': []}
        raise RuntimeError(f'Error NHTSA HTTP {exc.code}') from exc
    except Exception as exc:
        raise RuntimeError(f'No se pudo consultar NHTSA: {exc}') from exc


def normalizar_nhtsa_vehiculo_payload(marca, modelo, anio_str, recalls_raw, complaints_raw):
    recalls = [
        {
            'campana': (r.get('NHTSACampaignNumber') or '').strip(),
            'componente': _traducir_componente_nhtsa(r.get('Component')),
            'resumen': (r.get('Summary') or '').strip()[:320],
            'consecuencia': (r.get('Consequence') or '').strip()[:220],
        }
        for r in (recalls_raw or [])[:5]
    ]
    complaints = [
        {
            'componente': _traducir_componente_nhtsa(c.get('components')),
            'resumen': (c.get('summary') or '').strip()[:320],
            'fecha': (c.get('dateOfIncident') or c.get('dateComplaintFiled') or '').strip(),
        }
        for c in (complaints_raw or [])[:5]
    ]
    return {
        'ok': True,
        'vehiculo': f'{marca} {modelo} ({anio_str})',
        'total_recalls': len(recalls_raw or []),
        'recalls': recalls,
        'total_complaints': len(complaints_raw or []),
        'complaints': complaints,
    }


def consultar_nhtsa_vehiculo(marca, modelo, anio):
    """Consulta Recalls oficiales y fallas/quejas comunes en NHTSA por Marca/Modelo/Año."""
    import re

    marca_limpia = (marca or '').strip()
    modelo_limpio = re.sub(r'\s+\d{4}$', '', (modelo or '').strip()).strip()
    marca_q = urllib.parse.quote(marca_limpia)
    modelo_q = urllib.parse.quote(modelo_limpio)
    anio_str = str(anio or '').strip()
    if not (marca_q and modelo_q and anio_str.isdigit()):
        raise ValueError('El vehículo debe tener marca, modelo y año válidos para consultar NHTSA.')

    recalls_url = (
        f'https://api.nhtsa.gov/recalls/recallsByVehicle'
        f'?make={marca_q}&model={modelo_q}&modelYear={anio_str}'
    )
    complaints_url = (
        f'https://api.nhtsa.gov/complaints/complaintsByVehicle'
        f'?make={marca_q}&model={modelo_q}&modelYear={anio_str}'
    )

    recalls_raw = _get_json_nhtsa(recalls_url).get('results') or []
    complaints_raw = _get_json_nhtsa(complaints_url).get('results') or []
    return normalizar_nhtsa_vehiculo_payload(
        marca_limpia, modelo_limpio, anio_str, recalls_raw, complaints_raw
    )


def resumir_nhtsa_espanol(datos):
    """Traduce y resume en español técnico de taller los recalls y quejas NHTSA."""
    from diagnostico_ia.api_pool import PoolIAError, consultar_con_pool
    from diagnostico_ia.services import (
        DiagnosticoIAError,
        _consultar_gemini,
        _consultar_ollama,
        _proveedor_configurado,
    )
    from store.analytics import _clean_ai_text

    recalls_txt = '\n'.join(
        f'- Recall {r["campana"]} ({r["componente"]}): {r["resumen"]}'
        for r in (datos.get('recalls') or [])
    ) or 'Sin recalls.'
    complaints_txt = '\n'.join(
        f'- Queja ({c["componente"]}): {c["resumen"]}'
        for c in (datos.get('complaints') or [])
    ) or 'Sin quejas.'

    system_prompt = (
        'Eres un asesor técnico automotriz. Traduce al español y resume de forma clara y puntual '
        'los boletines NHTSA (recalls y fallas comunes) para un mecánico de taller. '
        'Usa texto plano limpio sin asteriscos ** ni LaTeX.'
    )
    prompt = (
        f'Vehículo: {datos.get("vehiculo")}\n'
        f'Recalls ({datos.get("total_recalls", 0)}):\n{recalls_txt}\n\n'
        f'Fallas reportadas ({datos.get("total_complaints", 0)}):\n{complaints_txt}'
    )

    try:
        texto, api_cfg = consultar_con_pool(
            modulo='asistente_mecanico',
            prompt=prompt,
            system_instruction=system_prompt,
            generation_config={'temperature': 0.2, 'maxOutputTokens': 550},
            timeout=25,
        )
        if texto and api_cfg:
            return _clean_ai_text(texto)
    except PoolIAError:
        pass

    try:
        prov = _proveedor_configurado()
        if prov == 'gemini':
            return _clean_ai_text(_consultar_gemini(f'{system_prompt}\n\n{prompt}'))
        if prov == 'ollama':
            return _clean_ai_text(_consultar_ollama(f'{system_prompt}\n\n{prompt}'))
    except DiagnosticoIAError:
        pass

    return ''
