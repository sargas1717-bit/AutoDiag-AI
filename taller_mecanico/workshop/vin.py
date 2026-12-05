"""Decodificador de VIN gratuito mediante la API pública de la NHTSA (vPIC)."""

import json
import urllib.request


def decodificar_vin_nhtsa(vin):
    """Consulta vpic.nhtsa.dot.gov y devuelve marca, modelo, año y motor."""
    vin_limpio = (vin or '').strip().upper()
    if len(vin_limpio) != 17 or not vin_limpio.isalnum():
        raise ValueError('El VIN debe tener exactamente 17 caracteres alfanuméricos.')

    url = f'https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{vin_limpio}?format=json'
    req = urllib.request.Request(url, headers={'User-Agent': 'SargasMech-AI/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
    except Exception as exc:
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
        raise ValueError('La NHTSA no devolvió datos de vehículo para ese VIN.')

    return {
        'ok': True,
        'vin': vin_limpio,
        'marca': marca,
        'modelo': modelo,
        'anio': anio,
        'motor': motor,
        'combustible': valores.get('Fuel Type - Primary', ''),
    }
