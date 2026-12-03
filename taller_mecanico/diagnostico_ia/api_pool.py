"""Pool Multi-API de proveedores IA con rotación por prioridad y métricas RPM/RPD/TPM/TPD."""

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dt_time, timedelta

from django.db.models import Sum
from django.utils import timezone

from .models import ConfiguracionAPIIA, RegistroConsumoIA


class PoolIAError(Exception):
    pass


def obtener_apis_para_modulo(modulo):
    """Devuelve APIs activas del módulo ordenadas por prioridad, seguidas de respaldo general."""
    especificas = list(
        ConfiguracionAPIIA.objects.filter(activa=True, modulo=modulo).order_by('prioridad', 'pk')
    )
    if modulo != ConfiguracionAPIIA.Modulo.GENERAL:
        generales = list(
            ConfiguracionAPIIA.objects.filter(
                activa=True,
                modulo=ConfiguracionAPIIA.Modulo.GENERAL,
            ).order_by('prioridad', 'pk')
        )
        return especificas + generales
    return especificas


def _post_json(url, payload, headers=None, timeout=45):
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, method='POST')
    req.add_header('Content-Type', 'application/json')
    for clave, valor in (headers or {}).items():
        req.add_header(clave, valor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        detalle = ''
        try:
            detalle = exc.read().decode('utf-8', errors='replace')[:250]
        except Exception:
            pass
        raise RuntimeError(f'HTTP {exc.code}: {detalle or exc.reason}') from exc


def llamar_api_individual(
    api_config,
    *,
    prompt,
    system_instruction='',
    generation_config=None,
    timeout=45,
):
    """Ejecuta una llamada contra una ConfiguracionAPIIA y registra su consumo."""
    inicio = time.monotonic()
    tokens_in = 0
    tokens_out = 0
    tokens_total = 0

    try:
        if api_config.proveedor == ConfiguracionAPIIA.Proveedor.GEMINI:
            if not api_config.api_key:
                raise PoolIAError(f'La API "{api_config.nombre}" no tiene API Key.')
            model = (api_config.modelo or 'gemini-2.5-flash').strip()
            if model.lower() == 'gemini-decision-1':
                respuesta = _post_json(
                    'https://generativelanguage.googleapis.com/v1beta/decisions',
                    {
                        'model': 'gemini-decision-1',
                        'input': prompt,
                        'questions': {
                            'valida': {
                                'type': 'noul',
                                'instructions': 'Is this a valid message or request?',
                            }
                        },
                    },
                    headers={'x-goog-api-key': api_config.api_key},
                    timeout=timeout,
                )
                answers = respuesta.get('answers') or {}
                usage = respuesta.get('usage') or {}
                tokens_in = int(usage.get('total_input_tokens') or 0)
                tokens_out = int(usage.get('total_output_tokens') or 0)
                tokens_total = int(usage.get('total_tokens') or (tokens_in + tokens_out))
                texto = json.dumps(answers, ensure_ascii=False)
            else:
                url = (
                    'https://generativelanguage.googleapis.com/v1beta/models/'
                    f'{model}:generateContent'
                )
                body = {
                    'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
                    'generationConfig': generation_config or {'temperature': 0.2, 'maxOutputTokens': 1024},
                }
                if system_instruction:
                    body['systemInstruction'] = {'parts': [{'text': system_instruction}]}
                respuesta = _post_json(
                    url,
                    body,
                    headers={'x-goog-api-key': api_config.api_key},
                    timeout=timeout,
                )
                texto = ''.join(
                    parte.get('text', '')
                    for parte in respuesta['candidates'][0]['content']['parts']
                ).strip()
                usage = respuesta.get('usageMetadata') or {}
                tokens_in = int(usage.get('promptTokenCount') or 0)
                tokens_out = int(usage.get('candidatesTokenCount') or 0)
                tokens_total = int(usage.get('totalTokenCount') or (tokens_in + tokens_out))
        elif api_config.proveedor == ConfiguracionAPIIA.Proveedor.OPENAI:
            if not api_config.api_key:
                raise PoolIAError(f'La API "{api_config.nombre}" no tiene API Key.')
            model = (api_config.modelo or 'gpt-4o-mini').strip()
            messages_list = []
            if system_instruction:
                messages_list.append({'role': 'system', 'content': system_instruction})
            messages_list.append({'role': 'user', 'content': prompt})
            respuesta = _post_json(
                'https://api.openai.com/v1/chat/completions',
                {'model': model, 'messages': messages_list},
                headers={'Authorization': f'Bearer {api_config.api_key}'},
                timeout=timeout,
            )
            texto = respuesta['choices'][0]['message']['content'].strip()
            usage = respuesta.get('usage') or {}
            tokens_in = int(usage.get('prompt_tokens') or 0)
            tokens_out = int(usage.get('completion_tokens') or 0)
            tokens_total = int(usage.get('total_tokens') or (tokens_in + tokens_out))
        else:
            base = (api_config.base_url or 'https://ollama.com').rstrip('/')
            model = (api_config.modelo or 'llama3.2').strip()
            headers = {}
            if api_config.api_key:
                headers['Authorization'] = f'Bearer {api_config.api_key}'
            messages_list = []
            if system_instruction:
                messages_list.append({'role': 'system', 'content': system_instruction})
            messages_list.append({'role': 'user', 'content': prompt})
            respuesta = _post_json(
                f'{base}/api/chat',
                {'model': model, 'messages': messages_list, 'stream': False},
                headers=headers,
                timeout=timeout,
            )
            texto = respuesta.get('message', {}).get('content', '').strip()
            tokens_in = int(respuesta.get('prompt_eval_count') or 0)
            tokens_out = int(respuesta.get('eval_count') or 0)
            tokens_total = tokens_in + tokens_out

        if not texto:
            raise PoolIAError(f'La API "{api_config.nombre}" devolvió una respuesta vacía.')

        latencia_ms = int((time.monotonic() - inicio) * 1000)
        ahora = timezone.now()
        RegistroConsumoIA.objects.create(
            api_config=api_config,
            creado_en=ahora,
            tokens_entrada=tokens_in,
            tokens_salida=tokens_out,
            tokens_total=tokens_total,
            exitoso=True,
            latencia_ms=latencia_ms,
        )
        ConfiguracionAPIIA.objects.filter(pk=api_config.pk).update(
            ultima_llamada=ahora,
            ultimo_error='',
        )
        return texto, {
            'latencia_ms': latencia_ms,
            'tokens_total': tokens_total,
            'tokens_entrada': tokens_in,
            'tokens_salida': tokens_out,
        }
    except Exception as exc:
        latencia_ms = int((time.monotonic() - inicio) * 1000)
        ahora = timezone.now()
        err_msg = str(exc)[:250]
        RegistroConsumoIA.objects.create(
            api_config=api_config,
            creado_en=ahora,
            exitoso=False,
            latencia_ms=latencia_ms,
            detalle_error=err_msg,
        )
        ConfiguracionAPIIA.objects.filter(pk=api_config.pk).update(
            ultima_llamada=ahora,
            ultimo_error=err_msg,
        )
        raise PoolIAError(err_msg) from exc


def consultar_con_pool(
    *,
    modulo,
    prompt,
    system_instruction='',
    generation_config=None,
    timeout=45,
):
    """Intenta las APIs configuradas para el módulo en orden de prioridad con rotación."""
    apis = obtener_apis_para_modulo(modulo)
    if not apis:
        return None, None

    errores = []
    for api_cfg in apis:
        try:
            texto, _ = llamar_api_individual(
                api_cfg,
                prompt=prompt,
                system_instruction=system_instruction,
                generation_config=generation_config,
                timeout=timeout,
            )
            return texto, api_cfg
        except PoolIAError as exc:
            errores.append(f'{api_cfg.nombre}: {exc}')

    raise PoolIAError('Todas las APIs asignadas fallaron: ' + ' | '.join(errores))


def metricas_consumo_api(api_config, ahora=None):
    """Calcula RPM, RPD, TPM y TPD reales registrados para una API."""
    ahora = ahora or timezone.localtime()
    hace_1_min = ahora - timedelta(seconds=60)
    tz = timezone.get_current_timezone()
    inicio_dia = timezone.make_aware(datetime.combine(ahora.date(), dt_time.min), tz)

    qs_dia = api_config.consumos.filter(creado_en__gte=inicio_dia)
    qs_min = qs_dia.filter(creado_en__gte=hace_1_min)

    rpm = qs_min.count()
    rpd = qs_dia.count()
    tpm = qs_min.aggregate(total=Sum('tokens_total'))['total'] or 0
    tpd = qs_dia.aggregate(total=Sum('tokens_total'))['total'] or 0
    errores_hoy = qs_dia.filter(exitoso=False).count()

    return {
        'rpm': rpm,
        'rpd': rpd,
        'tpm': tpm,
        'tpd': tpd,
        'errores_hoy': errores_hoy,
    }


def clasificar_intencion_mensaje(texto_cliente):
    """Usa el módulo 'decisiones' (Gemini Decision 1 u otro asignado) para clasificar intención.

    Devuelve dict {'intencion', 'urgencia', 'confianza'} o None si no hay API de decisiones
    configurada o si ocurre algún error (nunca bloquea el flujo de mensajería).
    """
    texto_limpio = (texto_cliente or '').strip()
    if not texto_limpio:
        return None
    apis = list(
        ConfiguracionAPIIA.objects.filter(
            activa=True,
            modulo=ConfiguracionAPIIA.Modulo.DECISIONES,
        ).order_by('prioridad', 'pk')
    )
    if not apis:
        return None

    system_prompt = (
        'Eres un clasificador ultrarrápido de mensajes de clientes de taller automotriz. '
        'Responde únicamente con JSON válido sin markdown ni texto adicional: '
        '{"intencion": "APROBAR_PRESUPUESTO|RECHAZAR_O_QUEJA|CONSULTA_ESTADO|CITA_RETIRO|OTRO", '
        '"urgencia": "ALTA|MEDIA|BAJA", "confianza": 0.0}'
    )
    for api_cfg in apis:
        try:
            if (
                api_cfg.proveedor == ConfiguracionAPIIA.Proveedor.GEMINI
                and (api_cfg.modelo or '').strip().lower() == 'gemini-decision-1'
            ):
                inicio = time.monotonic()
                resp = _post_json(
                    'https://generativelanguage.googleapis.com/v1beta/decisions',
                    {
                        'model': 'gemini-decision-1',
                        'input': texto_limpio[:500],
                        'questions': {
                            'intencion': {
                                'type': 'choice',
                                'instructions': 'Clasifica la intención principal del mensaje del cliente del taller.',
                                'criteria': {
                                    'APROBAR_PRESUPUESTO': 'El cliente aprueba o autoriza el presupuesto o reparación.',
                                    'RECHAZAR_O_QUEJA': 'El cliente rechaza, reclama o expresa inconformidad.',
                                    'CONSULTA_ESTADO': 'El cliente pregunta cómo va su vehículo o reparación.',
                                    'CITA_RETIRO': 'El cliente coordina entrega, retiro o visita al taller.',
                                    'OTRO': 'Saludo u otro mensaje general.',
                                },
                            },
                            'urgencia': {
                                'type': 'choice',
                                'instructions': 'Clasifica la urgencia del mensaje.',
                                'criteria': {
                                    'ALTA': 'Requiere atención hoy o expresa prisa/reclamo.',
                                    'MEDIA': 'Consulta o aprobación normal.',
                                    'BAJA': 'Saludo o comentario sin urgencia.',
                                },
                            },
                        },
                    },
                    headers={'x-goog-api-key': api_cfg.api_key},
                    timeout=12,
                )
                usage = resp.get('usage') or {}
                tin = int(usage.get('total_input_tokens') or 0)
                tout = int(usage.get('total_output_tokens') or 0)
                ttot = int(usage.get('total_tokens') or (tin + tout))
                RegistroConsumoIA.objects.create(
                    api_config=api_cfg,
                    tokens_entrada=tin,
                    tokens_salida=tout,
                    tokens_total=ttot,
                    exitoso=True,
                    latencia_ms=int((time.monotonic() - inicio) * 1000),
                )
                api_cfg.ultima_llamada = timezone.now()
                api_cfg.ultimo_error = ''
                api_cfg.save(update_fields=['ultima_llamada', 'ultimo_error'])
                ans = resp.get('answers') or {}
                int_ans = ans.get('intencion') or {}
                urg_ans = ans.get('urgencia') or {}
                if int_ans.get('choice'):
                    return {
                        'intencion': str(int_ans.get('choice', 'OTRO')).upper(),
                        'urgencia': str(urg_ans.get('choice', 'MEDIA')).upper(),
                        'confianza': float(int_ans.get('confidence') or 0.0),
                    }
                continue

            raw, _ = llamar_api_individual(
                api_cfg,
                prompt=f'Mensaje del cliente: {texto_limpio[:500]}',
                system_instruction=system_prompt,
                generation_config={'temperature': 0.0, 'maxOutputTokens': 120},
                timeout=12,
            )
            cleaned = raw.strip().strip('`')
            if cleaned.lower().startswith('json'):
                cleaned = cleaned[4:].strip()
            data = json.loads(cleaned)
            if isinstance(data, dict) and data.get('intencion'):
                return {
                    'intencion': str(data.get('intencion', 'OTRO')).upper(),
                    'urgencia': str(data.get('urgencia', 'MEDIA')).upper(),
                    'confianza': float(data.get('confianza') or 0.0),
                }
        except Exception:
            continue
    return None
