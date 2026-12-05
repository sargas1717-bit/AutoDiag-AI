"""Diccionario local de códigos OBD-II / DTC en español + catálogo extendido offline (0 tokens)."""

import gzip
import json
from functools import lru_cache
from pathlib import Path

DTC_SISTEMAS = {
    'P': 'Tren motriz / Motor',
    'C': 'Chasis / Frenos / Dirección',
    'B': 'Carrocería / Seguridad',
    'U': 'Red / Comunicación CAN',
}

DTC_ES = {
    'P0100': 'Circuito del sensor de flujo de masa de aire (MAF)',
    'P0101': 'Rango/rendimiento del sensor MAF',
    'P0102': 'Señal baja en sensor MAF',
    'P0103': 'Señal alta en sensor MAF',
    'P0105': 'Circuito del sensor de presión absoluta del múltiple (MAP)',
    'P0106': 'Rango/rendimiento del sensor MAP / barométrico',
    'P0107': 'Señal baja en sensor MAP',
    'P0108': 'Señal alta en sensor MAP',
    'P0110': 'Circuito del sensor de temperatura de aire de admisión (IAT)',
    'P0113': 'Señal alta en sensor IAT',
    'P0115': 'Circuito del sensor de temperatura del refrigerante (ECT)',
    'P0117': 'Señal baja en sensor de temperatura del refrigerante (ECT)',
    'P0118': 'Señal alta en sensor de temperatura del refrigerante (ECT)',
    'P0120': 'Circuito del sensor de posición del acelerador (TPS)',
    'P0121': 'Rango/rendimiento del sensor TPS',
    'P0122': 'Señal baja en sensor TPS',
    'P0123': 'Señal alta en sensor TPS',
    'P0128': 'Temperatura de refrigerante por debajo del termostato (termostato abierto)',
    'P0130': 'Circuito del sensor de oxígeno (O2) Banco 1 Sensor 1',
    'P0131': 'Voltaje bajo en sensor O2 Banco 1 Sensor 1',
    'P0133': 'Respuesta lenta del sensor O2 Banco 1 Sensor 1',
    'P0135': 'Falla en calentador de sensor O2 Banco 1 Sensor 1',
    'P0136': 'Circuito del sensor O2 Banco 1 Sensor 2',
    'P0141': 'Falla en calentador de sensor O2 Banco 1 Sensor 2',
    'P0171': 'Mezcla pobre en Banco 1 (exceso de aire o falta de combustible)',
    'P0172': 'Mezcla rica en Banco 1 (exceso de combustible)',
    'P0174': 'Mezcla pobre en Banco 2',
    'P0175': 'Mezcla rica en Banco 2',
    'P0190': 'Circuito del sensor de presión de riel de combustible',
    'P0191': 'Rango/rendimiento del sensor de presión de riel de combustible',
    'P0201': 'Circuito del inyector cilindro 1',
    'P0202': 'Circuito del inyector cilindro 2',
    'P0203': 'Circuito del inyector cilindro 3',
    'P0204': 'Circuito del inyector cilindro 4',
    'P0300': 'Fallo de encendido (misfire) aleatorio / múltiples cilindros',
    'P0301': 'Fallo de encendido (misfire) en cilindro 1',
    'P0302': 'Fallo de encendido (misfire) en cilindro 2',
    'P0303': 'Fallo de encendido (misfire) en cilindro 3',
    'P0304': 'Fallo de encendido (misfire) en cilindro 4',
    'P0305': 'Fallo de encendido (misfire) en cilindro 5',
    'P0306': 'Fallo de encendido (misfire) en cilindro 6',
    'P0325': 'Circuito del sensor de detonación (Knock) 1',
    'P0335': 'Circuito del sensor de posición del cigüeñal (CKP)',
    'P0340': 'Circuito del sensor de posición del árbol de levas (CMP)',
    'P0351': 'Circuito primario/secundario de bobina de encendido A',
    'P0352': 'Circuito primario/secundario de bobina de encendido B',
    'P0353': 'Circuito primario/secundario de bobina de encendido C',
    'P0354': 'Circuito primario/secundario de bobina de encendido D',
    'P0401': 'Flujo insuficiente en sistema EGR',
    'P0420': 'Eficiencia del catalizador por debajo del umbral (Banco 1)',
    'P0430': 'Eficiencia del catalizador por debajo del umbral (Banco 2)',
    'P0440': 'Falla general en sistema de control de emisiones evaporativas (EVAP)',
    'P0442': 'Fuga pequeña detectada en sistema EVAP',
    'P0443': 'Circuito de válvula de purga EVAP',
    'P0455': 'Fuga grande detectada en sistema EVAP (revisar tapa de gasolina)',
    'P0500': 'Sensor de velocidad del vehículo (VSS)',
    'P0505': 'Sistema de control de aire en ralentí (IAC)',
    'P0506': 'RPM de ralentí más bajas de lo esperado',
    'P0507': 'RPM de ralentí más altas de lo esperado',
    'P0562': 'Voltaje del sistema bajo (batería o alternador)',
    'P0563': 'Voltaje del sistema alto (regulador de alternador)',
    'P0600': 'Enlace de comunicación serial de ECM/PCM',
    'P0700': 'Falla en sistema de control de transmisión (TCM)',
    'P0715': 'Sensor de velocidad de turbina de entrada (transmisión)',
    'P0720': 'Sensor de velocidad de eje de salida (transmisión)',
    'P0740': 'Circuito de embrague del convertidor de par (TCC)',
    'P0750': 'Solenoide de cambio A',
    'P0755': 'Solenoide de cambio B',
    'C0035': 'Sensor de velocidad de rueda delantera izquierda (ABS)',
    'C0040': 'Sensor de velocidad de rueda delantera derecha (ABS)',
    'C0045': 'Sensor de velocidad de rueda trasera izquierda (ABS)',
    'C0050': 'Sensor de velocidad de rueda trasera derecha (ABS)',
    'B0001': 'Circuito de despliegue frontal etapa 1 conductor (Airbag)',
    'U0100': 'Pérdida de comunicación con ECM/PCM',
    'U0101': 'Pérdida de comunicación con módulo de transmisión (TCM)',
    'U0121': 'Pérdida de comunicación con módulo ABS',
    'U0140': 'Pérdida de comunicación con módulo de carrocería (BCM)',
    'U0155': 'Pérdida de comunicación con tablero de instrumentos (IPC)',
}


@lru_cache(maxsize=1)
def _cargar_dtc_extendido():
    ruta = Path(__file__).resolve().parent / 'data' / 'dtc_catalog.json.gz'
    if not ruta.exists():
        return {}
    try:
        with gzip.open(ruta, 'rt', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def info_sistema_dtc(codigo):
    letra = (codigo or '').strip().upper()[:1]
    if letra in DTC_SISTEMAS:
        return letra, DTC_SISTEMAS[letra]
    return 'X', 'Sistema general'


def buscar_dtc(codigo):
    """Busca un código DTC primero en DTC_ES y luego en el catálogo offline extendido."""
    cod = (codigo or '').strip().upper()
    letra, sistema_label = info_sistema_dtc(cod)
    if cod in DTC_ES:
        return {
            'codigo': cod,
            'descripcion': DTC_ES[cod],
            'sistema': letra,
            'sistema_label': sistema_label,
            'origen': 'es',
        }
    extendido = _cargar_dtc_extendido()
    if cod in extendido:
        return {
            'codigo': cod,
            'descripcion': extendido[cod],
            'sistema': letra,
            'sistema_label': sistema_label,
            'origen': 'catalogo',
        }
    return {
        'codigo': cod,
        'descripcion': 'Código específico del fabricante o no catalogado localmente',
        'sistema': letra,
        'sistema_label': sistema_label,
        'origen': 'desconocido',
    }


def decodificar_dtcs(codigos_str):
    """Devuelve lista de dicts {'codigo', 'descripcion', 'sistema', 'sistema_label', 'origen'}."""
    resultado = []
    vistos = set()
    for raw in (codigos_str or '').replace(';', ',').split(','):
        cod = raw.strip().upper()
        if not cod or cod in vistos:
            continue
        vistos.add(cod)
        resultado.append(buscar_dtc(cod))
    return resultado
