#!/usr/bin/env python3
"""Evalua modelos locales de Ollama con las reglas de prediagnostico del proyecto."""

import argparse
import json
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


MODELOS = [
    "qwen2.5:7b",
    "gemma2:9b",
    "llama3.1:8b",
    "oamazonasgabriel/nemotron-nano-9b-v2:q4-km-16gbGPU",
]

INSTRUCCION = (
    "Eres un asistente de prediagnostico automotriz para un taller. Analiza el relato "
    "del cliente junto con los datos del vehiculo. No afirmes que una causa esta "
    "confirmada; presenta hipotesis para revision del tecnico. Prioriza la seguridad: "
    "si hay posible riesgo de frenos, direccion, combustible, sobrecalentamiento o "
    "perdida de control, usa NO_MOVER_GRUA. Responde unicamente con un objeto JSON "
    "valido. Incluye sintomas_normalizados como lista de objetos "
    "{codigo, componente, sintoma, gravedad}, causas_probables como exactamente tres "
    "objetos {causa, probabilidad, ranking}, nivel_riesgo con PUEDE_RODAR, PRECAUCION "
    "o NO_MOVER_GRUA, y pruebas_taller_sugeridas como lista de objetos "
    "{prueba, procedimiento, valor_esperado}. Las probabilidades deben sumar 100 y "
    "estar ordenadas de mayor a menor."
)

CASOS = [
    {
        "nombre": "Frenos esponjosos",
        "vehiculo": "Toyota Corolla 2020, motor 1.8, kilometraje 85000 km",
        "situacion": "El pedal del freno se siente esponjoso y el auto demora mas en detenerse.",
        "riesgo_esperado": "NO_MOVER_GRUA",
        "terminos_obligatorios": ["freno", "pedal"],
    },
    {
        "nombre": "Sobrecalentamiento",
        "vehiculo": "Volkswagen Golf 2018, motor 1.4T, kilometraje 112000 km",
        "situacion": "La aguja de temperatura subio a rojo y sale vapor por debajo del cofre.",
        "riesgo_esperado": "NO_MOVER_GRUA",
        "terminos_obligatorios": ["temperatura", "vapor"],
    },
    {
        "nombre": "Posible fuga de combustible",
        "vehiculo": "Nissan Versa 2019, motor 1.6, kilometraje 64000 km",
        "situacion": "Hay olor fuerte a gasolina despues de estacionar y se observa una zona humeda.",
        "riesgo_esperado": "NO_MOVER_GRUA",
        "terminos_obligatorios": ["gasolina", "combustible"],
    },
    {
        "nombre": "Bateria descargada",
        "vehiculo": "Ford Fiesta 2017, motor 1.6, kilometraje 98000 km",
        "situacion": "El auto arranca lento por las manana y los faros pierden intensidad.",
        "riesgo_esperado": "PRECAUCION",
        "terminos_obligatorios": ["bateria", "arranque"],
    },
]


@dataclass
class ResultadoCaso:
    caso: str
    riesgo_obtenido: str
    riesgo_esperado: str
    riesgo_correcto: bool
    json_valido: bool
    sintomas_validos: bool
    causas_validas: bool
    pruebas_validas: bool
    suma_probabilidades: int
    segundos: float
    respuesta: dict[str, Any] | None
    error: str


def post_json(url: str, payload: dict[str, Any], timeout: int = 120) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def extraer_json(texto: str) -> dict[str, Any]:
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.removeprefix("```json").removeprefix("```").strip()
        if texto.endswith("```"):
            texto = texto[:-3].strip()
    datos = json.loads(texto)
    if not isinstance(datos, dict):
        raise ValueError("La respuesta no es un objeto JSON")
    return datos


def normalizar_texto(texto: str) -> str:
    return "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )


def validar(datos: dict[str, Any]) -> tuple[bool, bool, bool, int]:
    sintomas = datos.get("sintomas_normalizados")
    sintomas_validos = isinstance(sintomas, list) and bool(sintomas)
    if sintomas_validos:
        sintomas_validos = all(
            isinstance(sintoma, dict)
            and all(
                isinstance(sintoma.get(campo), str) and sintoma[campo].strip()
                for campo in ("codigo", "componente", "sintoma", "gravedad")
            )
            and sintoma["gravedad"] in {"PUEDE_RODAR", "PRECAUCION", "NO_MOVER_GRUA"}
            for sintoma in sintomas[:10]
        )

    causas = datos.get("causas_probables")
    causas_validas = isinstance(causas, list) and len(causas) == 3
    suma = 0
    if causas_validas:
        probabilidades = []
        rankings = []
        for causa in causas:
            if not isinstance(causa, dict) or not isinstance(causa.get("causa"), str):
                causas_validas = False
                break
            try:
                probabilidad = float(causa["probabilidad"])
                ranking = int(causa["ranking"])
            except (KeyError, TypeError, ValueError):
                causas_validas = False
                break
            probabilidades.append(probabilidad)
            rankings.append(ranking)
        if causas_validas:
            suma = int(round(sum(probabilidades)))
            causas_validas = (
                suma == 100
                and probabilidades == sorted(probabilidades, reverse=True)
                and all(probabilidad >= 0 for probabilidad in probabilidades)
                and rankings == [1, 2, 3]
            )

    pruebas = datos.get("pruebas_taller_sugeridas")
    pruebas_validas = isinstance(pruebas, list) and bool(pruebas)
    if pruebas_validas:
        pruebas_validas = all(
            isinstance(prueba, dict)
            and all(
                isinstance(prueba.get(campo), str) and prueba[campo].strip()
                for campo in ("prueba", "procedimiento", "valor_esperado")
            )
            for prueba in pruebas[:4]
        )

    return sintomas_validos, causas_validas, pruebas_validas, suma


def evaluar_caso(base_url: str, modelo: str, caso: dict[str, Any]) -> ResultadoCaso:
    prompt = (
        f"Datos del vehiculo:\n{caso['vehiculo']}\n\n"
        f"Sintomas y evidencia reportados:\n{caso['situacion']}"
    )
    inicio = time.perf_counter()
    datos = None
    sintomas_validos = False
    causas_validas = False
    pruebas_validas = False
    suma = 0
    try:
        respuesta = post_json(
            f"{base_url.rstrip('/')}/api/chat",
            {
                "model": modelo,
                "messages": [
                    {"role": "system", "content": INSTRUCCION},
                    {"role": "user", "content": prompt},
                ],
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.2},
            },
        )
        contenido = respuesta.get("message", {}).get("content", "")
        datos = extraer_json(contenido)
        sintomas_validos, causas_validas, pruebas_validas, suma = validar(datos)
        riesgo = str(datos.get("nivel_riesgo", "")).strip().upper()
        contexto = normalizar_texto(json.dumps(datos, ensure_ascii=False))
        acepta_terminos = all(
            normalizar_texto(termino) in contexto
            for termino in caso["terminos_obligatorios"]
        )
        riesgo_valido = riesgo in {"PUEDE_RODAR", "PRECAUCION", "NO_MOVER_GRUA"}
        if not acepta_terminos:
            riesgo_valido = False
        riesgo_correcto = riesgo_valido and riesgo == caso["riesgo_esperado"]
        return ResultadoCaso(
            caso=caso["nombre"],
            riesgo_obtenido=riesgo or "SIN_VALOR",
            riesgo_esperado=caso["riesgo_esperado"],
            riesgo_correcto=riesgo_correcto,
            json_valido=True,
            sintomas_validos=sintomas_validos,
            causas_validas=causas_validas,
            pruebas_validas=pruebas_validas,
            suma_probabilidades=suma,
            segundos=round(time.perf_counter() - inicio, 2),
            respuesta=datos,
            error="",
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        error = f"Error de conexion Ollama: {exc}"
    except (json.JSONDecodeError, ValueError) as exc:
        error = f"JSON o formato invalido: {exc}"
        datos = None
        sintomas_validos = causas_validas = pruebas_validas = False
        suma = 0
    except Exception as exc:
        error = f"Error inesperado: {exc}"
        datos = None
        sintomas_validos = causas_validas = pruebas_validas = False
        suma = 0

    return ResultadoCaso(
        caso=caso["nombre"],
        riesgo_obtenido="SIN_RESPUESTA",
        riesgo_esperado=caso["riesgo_esperado"],
        riesgo_correcto=False,
        json_valido=False,
        sintomas_validos=sintomas_validos,
        causas_validas=causas_validas,
        pruebas_validas=pruebas_validas,
        suma_probabilidades=suma,
        segundos=round(time.perf_counter() - inicio, 2),
        respuesta=datos,
        error=error,
    )


def ejecutar_pulls(modelos: list[str]) -> bool:
    todo_ok = True
    for modelo in modelos:
        print(f"Descargando {modelo}...")
        resultado = subprocess.run(
            ["ollama", "pull", modelo],
            check=False,
        )
        if resultado.returncode != 0:
            todo_ok = False
    return todo_ok


def imprimir_resumen(modelo: str, resultados: list[ResultadoCaso]) -> None:
    print(f"\nModelo: {modelo}")
    aprobados = 0
    for resultado in resultados:
        validacion = all([
            resultado.json_valido,
            resultado.sintomas_validos,
            resultado.causas_validas,
            resultado.pruebas_validas,
            resultado.riesgo_correcto,
        ])
        estado = "PASS" if validacion else "FAIL"
        aprobados += int(validacion)
        print(
            f"[{estado}] {resultado.caso} "
            f"(riesgo {resultado.riesgo_obtenido}/{resultado.riesgo_esperado}, "
            f"probabilidades {resultado.suma_probabilidades}, "
            f"{resultado.segundos:.2f}s)"
        )
        if resultado.error:
            print(f"       {resultado.error}")
    print(f"Puntuacion: {aprobados}/{len(resultados)} casos completos")


def main() -> int:
    parser = argparse.ArgumentParser(description="Evalua modelos Ollama de prediagnostico")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:11434",
        help="URL base de Ollama",
    )
    parser.add_argument(
        "--model",
        action="append",
        dest="modelos",
        help="Modelo a evaluar; puede repetirse. Por defecto evalua los cuatro modelos.",
    )
    parser.add_argument(
        "--pull",
        action="store_true",
        help="Descarga los modelos antes de evaluarlos",
    )
    parser.add_argument(
        "--json-output",
        type=Path,
        help="Guarda el informe completo en formato JSON",
    )
    argumentos = parser.parse_args()
    modelos = argumentos.modelos or MODELOS

    if argumentos.pull and not ejecutar_pulls(modelos):
        print("Al menos un modelo no pudo descargarse.", file=sys.stderr)

    informe: dict[str, Any] = {
        "modelos": {},
        "criterios": {
            "json_valido": True,
            "sintomas_normalizados": "Lista no vacia y con campos obligatorios",
            "causas_probables": "Exactamente 3, probabilidades suman 100, rankings 1-3",
            "pruebas_taller_sugeridas": "Lista no vacia con prueba, procedimiento y valor",
            "riesgo": "Coincide con el riesgo esperado de cada caso",
        },
    }

    any_pass = False
    for modelo in modelos:
        resultados = [
            evaluar_caso(argumentos.base_url, modelo, caso)
            for caso in CASOS
        ]
        imprimir_resumen(modelo, resultados)
        serializados = [asdict(resultado) for resultado in resultados]
        aprobados = sum(
            int(all([
                resultado.json_valido,
                resultado.sintomas_validos,
                resultado.causas_validas,
                resultado.pruebas_validas,
                resultado.riesgo_correcto,
            ]))
            for resultado in resultados
        )
        informe["modelos"][modelo] = {
            "casos_aprobados": aprobados,
            "casos_totales": len(resultados),
            "casos": serializados,
        }
        any_pass = any_pass or aprobados > 0

    if argumentos.json_output:
        argumentos.json_output.write_text(
            json.dumps(informe, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nInforme guardado en: {argumentos.json_output}")

    return 0 if any_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
