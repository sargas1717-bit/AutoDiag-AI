import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
import urllib3
from bs4 import BeautifulSoup
from django.utils import timezone

from .models import ExchangeRate

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_RATE_QUANT = Decimal('0.0001')
_BCV_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
}
_SPANISH_MONTHS = {
    'enero': 1,
    'febrero': 2,
    'marzo': 3,
    'abril': 4,
    'mayo': 5,
    'junio': 6,
    'julio': 7,
    'agosto': 8,
    'septiembre': 9,
    'setiembre': 9,
    'octubre': 10,
    'noviembre': 11,
    'diciembre': 12,
}


def _parse_bcv_fecha_valor(soup):
    """Try extracting BCV's 'Fecha Valor' date; fallback to today."""
    try:
        span = soup.find('span', class_='date-display-single')
        if span:
            text = span.get_text(' ', strip=True).lower()
            match = re.search(r'(\d{1,2})\s+([a-z]+)\s+(\d{4})', text)
            if match:
                day = int(match.group(1))
                month = _SPANISH_MONTHS.get(match.group(2))
                year = int(match.group(3))
                if month:
                    return datetime(year, month, day).date()
    except Exception:
        pass
    return timezone.localdate()


def fetch_bcv_rate():
    """Fetch official USD/Bs rate from BCV (verify=False) with dolarapi fallback.

    Returns a tuple ``(rate_bs, rate_date, source)`` or ``None`` if all sources fail.
    """
    try:
        resp = requests.get(
            'https://www.bcv.org.ve/',
            headers=_BCV_HEADERS,
            verify=False,
            timeout=10,
        )
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, 'html.parser')
            dolar_div = soup.find('div', id='dolar')
            if dolar_div:
                strong_tag = dolar_div.find('strong')
                if strong_tag:
                    raw_val = (
                        strong_tag.get_text(strip=True)
                        .replace('.', '')
                        .replace(',', '.')
                    )
                    rate = Decimal(raw_val).quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
                    if rate > 0:
                        return rate, _parse_bcv_fecha_valor(soup), 'BCV'
    except (requests.RequestException, InvalidOperation, ValueError):
        pass

    for fallback_url in (
        'https://ve.dolarapi.com/v1/dolares/oficial',
        'https://dolarapi.com',
    ):
        try:
            resp = requests.get(fallback_url, headers=_BCV_HEADERS, timeout=8)
            if resp.status_code == 200:
                data = resp.json()
                raw_avg = data.get('promedio')
                if raw_avg:
                    rate = Decimal(str(raw_avg)).quantize(
                        _RATE_QUANT,
                        rounding=ROUND_HALF_UP,
                    )
                    if rate > 0:
                        return rate, timezone.localdate(), 'Respaldo API'
        except (requests.RequestException, InvalidOperation, ValueError, TypeError):
            continue

    return None


def sync_bcv_rate(*, user=None):
    """Fetch and persist the daily BCV rate using update_or_create on rate_date."""
    result = fetch_bcv_rate()
    if not result:
        return None
    rate_bs, rate_date, source = result
    obj, _ = ExchangeRate.objects.update_or_create(
        rate_date=rate_date,
        defaults={
            'rate_bs': rate_bs,
            'source': source,
            'updated_by': user,
        },
    )
    return obj
