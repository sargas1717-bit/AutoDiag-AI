from django.core.management.base import BaseCommand, CommandError

from store.bcv import sync_bcv_rate


class Command(BaseCommand):
    help = 'Sincroniza la tasa oficial USD/Bs desde el BCV (con respaldo automático).'

    def handle(self, *args, **options):
        rate_obj = sync_bcv_rate()
        if not rate_obj:
            raise CommandError('No se pudo obtener la tasa desde el BCV ni desde el respaldo.')
        self.stdout.write(
            self.style.SUCCESS(
                f'Tasa {rate_obj.source} guardada: {rate_obj.rate_bs} Bs/$ (vigencia {rate_obj.rate_date:%d/%m/%Y}).'
            )
        )
