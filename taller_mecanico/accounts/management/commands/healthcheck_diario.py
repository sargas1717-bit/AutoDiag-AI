from django.core.management.base import BaseCommand

from accounts.healthcheck import enviar_chequeo_diario


class Command(BaseCommand):
    help = 'Ejecuta el chequeo diario de salud (bot de averías) y notifica al Admin de Sistema.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--forzar',
            action='store_true',
            help='Ejecuta y envía el reporte ignorando la hora configurada y el límite diario.',
        )

    def handle(self, *args, **options):
        res = enviar_chequeo_diario(forzar=options['forzar'])
        if res.get('omitido'):
            self.stdout.write(f'Omitido: {res.get("motivo")}')
            return
        if res.get('enviado'):
            self.stdout.write(
                self.style.SUCCESS(
                    f'Chequeo enviado (Telegram={res["tg_enviado"]}, Email={res["email_enviado"]}).'
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING('Chequeo ejecutado, pero no se pudo enviar ni por Telegram ni por correo.')
            )
