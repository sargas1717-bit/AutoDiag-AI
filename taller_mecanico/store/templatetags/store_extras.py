from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template

register = template.Library()
_CENT = Decimal('0.01')


@register.filter
def to_bs(amount, exchange_rate):
    """Convert a USD Decimal amount to Bs using the given ExchangeRate."""
    if not exchange_rate or amount is None:
        return None
    try:
        value = Decimal(str(amount)) * Decimal(str(exchange_rate.rate_bs))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


@register.filter
def usd_bs(amount, exchange_rate):
    """Format an amount as '$10.00 (Bs. 450.00)' when an exchange rate is configured."""
    if amount is None:
        return '$0.00'
    try:
        usd = Decimal(str(amount)).quantize(_CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return f'${amount}'
    bs_val = to_bs(usd, exchange_rate)
    if bs_val is not None:
        return f'${usd:.2f} (Bs. {bs_val:.2f})'
    return f'${usd:.2f}'
