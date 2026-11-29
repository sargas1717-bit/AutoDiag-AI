from django.db.utils import OperationalError, ProgrammingError

from .models import ExchangeRate


def exchange_rate(request):
    try:
        rate = ExchangeRate.current()
    except (OperationalError, ProgrammingError):
        rate = None
    return {'exchange_rate': rate}
