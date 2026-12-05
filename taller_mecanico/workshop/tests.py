"""Pruebas específicas del taller."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import PerfilUsuario

from .models import EvidenciaSintoma, OrdenFalla, Taller, Vehiculo


class GestionEvidenciasTests(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user(
            username='cliente-evidencia',
            password='test-password',
        )
        PerfilUsuario.objects.update_or_create(
            user=self.cliente,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.otro_cliente = User.objects.create_user(
            username='otro-cliente',
            password='test-password',
        )
        PerfilUsuario.objects.update_or_create(
            user=self.otro_cliente,
            defaults={'rol': PerfilUsuario.Rol.CLIENTE},
        )
        self.admin = User.objects.create_superuser(
            username='admin-evidencia',
            email='admin-evidencia@example.com',
            password='test-password',
        )
        taller = Taller.objects.create(nombre='Taller de pruebas')
        vehiculo = Vehiculo.objects.create(
            placa='EVI001',
            marca='Toyota',
            modelo='Corolla',
            anio=2020,
            cliente=self.cliente,
        )
        self.orden = OrdenFalla.objects.create(
            taller=taller,
            vehiculo=vehiculo,
            cliente=self.cliente,
            kilometraje_ingreso=10000,
        )
        self.evidencia = EvidenciaSintoma.objects.create(
            orden=self.orden,
            narrativa_cliente='Ruido al girar.',
            nivel_riesgo='PRECAUCION',
        )

    def test_cliente_puede_editar_evidencia_de_su_orden(self):
        self.client.force_login(self.cliente)
        url = reverse(
            'editar_evidencia',
            args=[self.orden.pk, self.evidencia.pk],
        )
        detalle_url = reverse('orden_detalle', args=[self.orden.pk])

        respuesta = self.client.get(detalle_url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, url)
        self.assertContains(
            respuesta,
            reverse(
                'eliminar_evidencia',
                args=[self.orden.pk, self.evidencia.pk],
            ),
        )

        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Ruido al girar.')

        respuesta = self.client.post(url, {
            'narrativa_cliente': 'Vibración al girar.',
            'nivel_riesgo': 'PRECAUCION',
        })

        self.assertRedirects(
            respuesta,
            f'{detalle_url}#evidencias',
            fetch_redirect_response=False,
        )
        self.evidencia.refresh_from_db()
        self.assertEqual(self.evidencia.narrativa_cliente, 'Vibración al girar.')

    def test_cliente_puede_eliminar_evidencia_de_su_orden(self):
        self.client.force_login(self.cliente)

        respuesta = self.client.post(reverse(
            'eliminar_evidencia',
            args=[self.orden.pk, self.evidencia.pk],
        ))

        self.assertRedirects(
            respuesta,
            f'{reverse("orden_detalle", args=[self.orden.pk])}#evidencias',
            fetch_redirect_response=False,
        )
        self.assertFalse(
            EvidenciaSintoma.objects.filter(pk=self.evidencia.pk).exists()
        )

    def test_admin_puede_eliminar_evidencia(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(reverse(
            'eliminar_evidencia',
            args=[self.orden.pk, self.evidencia.pk],
        ))

        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(
            EvidenciaSintoma.objects.filter(pk=self.evidencia.pk).exists()
        )

    def test_cliente_no_puede_editar_evidencia_de_otra_orden(self):
        self.client.force_login(self.otro_cliente)

        respuesta = self.client.post(
            reverse(
                'editar_evidencia',
                args=[self.orden.pk, self.evidencia.pk],
            ),
            {
                'narrativa_cliente': 'Texto no autorizado.',
                'nivel_riesgo': 'PRECAUCION',
            },
        )

        self.assertEqual(respuesta.status_code, 403)
        self.evidencia.refresh_from_db()
        self.assertEqual(self.evidencia.narrativa_cliente, 'Ruido al girar.')


class HistorialCambioOrdenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.taller = Taller.objects.create(nombre='Taller Audit', activo=True)
        cls.admin = User.objects.create_user(username='hist-admin')
        cls.asesor = User.objects.create_user(username='hist-asesor')
        cls.mecanico = User.objects.create_user(username='hist-mecanico')
        cls.cliente = User.objects.create_user(username='hist-cliente')
        for usuario, rol in (
            (cls.admin, PerfilUsuario.Rol.ADMIN),
            (cls.asesor, PerfilUsuario.Rol.ASESOR),
            (cls.mecanico, PerfilUsuario.Rol.MECANICO),
            (cls.cliente, PerfilUsuario.Rol.CLIENTE),
        ):
            PerfilUsuario.objects.update_or_create(user=usuario, defaults={'rol': rol})
        cls.vehiculo = Vehiculo.objects.create(
            placa='AUD-123',
            marca='Toyota',
            modelo='Corolla',
            anio=2020,
            cliente=cls.cliente,
        )
        cls.orden = OrdenFalla.objects.create(
            cliente=cls.cliente,
            taller=cls.taller,
            vehiculo=cls.vehiculo,
            kilometraje_ingreso=50000,
            mecanico_asignado=cls.mecanico,
        )

    def test_editar_orden_registra_historial_solo_visible_para_admin(self):
        from .models import HistorialCambioOrden

        self.client.force_login(self.asesor)
        resp_asesor = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertEqual(resp_asesor.status_code, 200)
        self.assertContains(resp_asesor, '<button class="btn secondary" type="button" id="btn-editar-orden">')
        self.assertNotContains(resp_asesor, 'data-order-section="historial"')
        self.assertNotContains(resp_asesor, 'Nuevo vehículo')

        edit_resp = self.client.post(
            reverse('editar_orden', args=[self.orden.pk]),
            {
                'cliente': self.cliente.pk,
                'taller': self.taller.pk,
                'mecanico_asignado': self.mecanico.pk,
                'kilometraje_ingreso': 55000,
                'placa': 'AUD-123',
                'marca': 'Toyota',
                'modelo': 'Yaris',
                'anio': 2021,
                'motor': '1.5L',
                'color': 'Blanco',
            },
        )
        self.assertEqual(edit_resp.status_code, 302)
        self.assertEqual(HistorialCambioOrden.objects.filter(orden=self.orden).count(), 1)
        entrada = HistorialCambioOrden.objects.get(orden=self.orden)
        self.assertEqual(entrada.usuario, self.asesor)
        campos = {c['campo']: c for c in entrada.cambios}
        self.assertEqual(campos['Modelo']['antes'], 'Corolla')
        self.assertEqual(campos['Modelo']['despues'], 'Yaris')
        self.assertEqual(campos['Kilometraje']['despues'], '55000 km')

        # Mechanic and client cannot see inline edit or history
        for user in (self.mecanico, self.cliente):
            self.client.force_login(user)
            resp = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, '<button class="btn secondary" type="button" id="btn-editar-orden">')
            self.assertNotContains(resp, 'data-order-section="historial"')

        # Only ADMIN sees the history tab and changes
        self.client.force_login(self.admin)
        resp_admin = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertEqual(resp_admin.status_code, 200)
        self.assertContains(resp_admin, 'data-order-section="historial"')
        self.assertContains(resp_admin, 'Yaris')
        self.assertContains(resp_admin, 'hist-asesor')

    def test_cliente_solo_ve_sus_propios_vehiculos_al_crear_orden(self):
        otro_cliente = User.objects.create_user(username='otro-cli-veh')
        vehiculo_ajeno = Vehiculo.objects.create(
            placa='AJENO99', marca='Ford', modelo='Fiesta', anio=2018, cliente=otro_cliente
        )
        self.client.force_login(self.cliente)
        resp = self.client.get(reverse('orden_nueva'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.vehiculo.placa)
        self.assertNotContains(resp, vehiculo_ajeno.placa)

        # Cliente sin vehículos no ve el selector ni carros ajenos
        self.client.force_login(otro_cliente)
        vehiculo_ajeno.delete()
        resp_sin_veh = self.client.get(reverse('orden_nueva'))
        self.assertEqual(resp_sin_veh.status_code, 200)
        self.assertNotContains(resp_sin_veh, self.vehiculo.placa)
        self.assertContains(resp_sin_veh, 'Registra los datos de tu vehículo para esta orden.')

    def test_asesor_puede_enviar_recordatorio_de_aprobacion(self):
        from unittest.mock import patch
        from .models import ItemPresupuestoRepuestos

        self.cliente.email = 'dueno_vehiculo@example.com'
        self.cliente.save(update_fields=['email'])
        self.cliente.perfil.telefono = '+584141234567'
        self.cliente.perfil.save(update_fields=['telefono'])

        ItemPresupuestoRepuestos.objects.create(
            orden=self.orden,
            tipo='REPUESTO',
            descripcion='Bujía Iridium',
            cantidad=2,
            precio_unitario=15,
            aprobado_cliente=False,
        )

        # Cliente y mecánico no pueden disparar el recordatorio
        for user in (self.cliente, self.mecanico):
            self.client.force_login(user)
            self.assertEqual(
                self.client.post(reverse('enviar_recordatorio_aprobacion', args=[self.orden.pk])).status_code,
                403,
            )

        self.client.force_login(self.asesor)
        det = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertContains(det, 'Enviar presupuesto para aprobación')
        self.assertContains(det, '$30.00')
        self.assertContains(det, 'https://wa.me/584141234567')

        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            resp = self.client.post(
                reverse('enviar_recordatorio_aprobacion', args=[self.orden.pk]),
                {'email_destino': 'dueno_vehiculo@example.com'},
            )
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(mock_send.call_count, 1)

    def test_hoja_trabajo_mecanico_y_asistente_ia_flotante(self):
        import json
        from unittest.mock import patch
        from diagnostico_ia.models import ConfiguracionAPIIA
        from .models import HojaTrabajoTaller

        # Cliente no ve la hoja de trabajo ni puede usar los endpoints
        self.client.force_login(self.cliente)
        det_cli = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertNotContains(det_cli, 'Hoja de trabajo del mecánico')
        self.assertNotContains(det_cli, 'id="mech-ai-fab"')
        self.assertNotContains(det_cli, 'IA Ayudante')
        self.assertEqual(
            self.client.post(reverse('guardar_hoja_trabajo', args=[self.orden.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse('asistente_mecanico_ia', args=[self.orden.pk]),
                data=json.dumps({'pregunta': 'Hola'}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Mecánico asignado guarda checklist + notas internas
        self.client.force_login(self.mecanico)
        save_resp = self.client.post(reverse('guardar_hoja_trabajo', args=[self.orden.pk]), {
            'chk_estado_frenos': 'CRITICO',
            'chk_nota_frenos': 'Pastillas cristalizadas',
            'chk_estado_bateria': 'OK',
            'notas_internas': 'Revisar disco delantero derecho',
        })
        self.assertEqual(save_resp.status_code, 302)
        hoja = HojaTrabajoTaller.objects.get(orden=self.orden)
        self.assertEqual(hoja.checklist['frenos']['estado'], 'CRITICO')
        self.assertEqual(hoja.notas_internas, 'Revisar disco delantero derecho')

        # Cliente sigue sin ver las notas internas
        self.client.force_login(self.cliente)
        det_cli2 = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertNotContains(det_cli2, 'Revisar disco delantero derecho')

        # Asistente IA usa el pool de asistente_mecanico
        ConfiguracionAPIIA.objects.create(
            nombre='Ayudante Mecanico Test',
            modulo=ConfiguracionAPIIA.Modulo.ASISTENTE_MECANICO,
            proveedor=ConfiguracionAPIIA.Proveedor.GEMINI,
            modelo='gemini-2.5-flash',
            api_key='fake-key',
            prioridad=1,
        )
        self.client.force_login(self.mecanico)
        with patch(
            'diagnostico_ia.api_pool._post_json',
            return_value={
                'candidates': [{'content': {'parts': [{'text': '**1.** Revisa el espesor del disco.\nMEMORIA_CLAVE: Disco delantero derecho con desgaste severo.'}]}}],
                'usageMetadata': {'promptTokenCount': 10, 'candidatesTokenCount': 8, 'totalTokenCount': 18},
            },
        ):
            ai_resp = self.client.post(
                reverse('asistente_mecanico_ia', args=[self.orden.pk]),
                data=json.dumps({'pregunta': '¿Qué reviso primero en frenos?', 'modo_voz': True}),
                content_type='application/json',
            )
        self.assertEqual(ai_resp.status_code, 200)
        payload = ai_resp.json()
        self.assertTrue(payload['ok'])
        self.assertIn('Revisa el espesor del disco.', payload['respuesta'])
        self.assertNotIn('**', payload['respuesta'])
        self.assertNotIn('MEMORIA_CLAVE', payload['respuesta'])
        self.assertEqual(payload['memoria_clave'], 'Disco delantero derecho con desgaste severo.')

        hoja.refresh_from_db()
        self.assertEqual(len(hoja.chat_historial), 2)
        self.assertEqual(hoja.memoria_clave, 'Disco delantero derecho con desgaste severo.')

        # Exportar chat a PDF: permitido para mecánico, denegado para cliente
        pdf_resp = self.client.get(reverse('exportar_chat_asistente_pdf', args=[self.orden.pk]))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_resp.content.startswith(b'%PDF'))

        self.client.force_login(self.cliente)
        pdf_cli = self.client.get(reverse('exportar_chat_asistente_pdf', args=[self.orden.pk]))
        self.assertEqual(pdf_cli.status_code, 403)

        # Limpiar historial del chat
        self.client.force_login(self.mecanico)
        clear_resp = self.client.post(
            reverse('asistente_mecanico_ia', args=[self.orden.pk]),
            data=json.dumps({'accion': 'limpiar'}),
            content_type='application/json',
        )
        self.assertEqual(clear_resp.status_code, 200)
        hoja.refresh_from_db()
        self.assertEqual(hoja.chat_historial, [])

    def test_pdf_cliente_vs_expediente_tecnico(self):
        from django.template.loader import render_to_string
        from .models import HojaTrabajoTaller

        HojaTrabajoTaller.objects.create(
            orden=self.orden,
            checklist={'frenos': {'estado': 'CRITICO', 'nota': 'Pastillas al 10%'}},
            notas_internas='Nota interna secreta del taller',
            memoria_clave='Pastillas delanteras críticas',
        )

        # HTML del cliente (por defecto incluir_diagnostico=False, incluir_hoja_vida=False)
        html_cliente = render_to_string('pdf/informe_taller.html', {
            'orden': self.orden,
            'incluir_diagnostico': False,
            'incluir_hoja_vida': False,
            'analisis': None,
            'hoja_trabajo': None,
            'hoja_trabajo_filas': [],
            'evidencias': self.orden.evidencias.all(),
            'items_presupuesto': self.orden.items_presupuesto.all(),
            'items_tienda': [],
            'total_presupuesto': self.orden.total_presupuesto,
            'importe_cobrable': self.orden.importe_cobrable,
        })
        self.assertNotIn('Pre-diagnóstico IA', html_cliente)
        self.assertNotIn('Hoja de Trabajo e Inspección Interna', html_cliente)
        self.assertNotIn('Nota interna secreta del taller', html_cliente)

        # Descarga del expediente técnico completo: permitido para mecánico, denegado para cliente
        self.client.force_login(self.cliente)
        resp_cli = self.client.get(reverse('descargar_expediente_tecnico_pdf', args=[self.orden.pk]))
        self.assertEqual(resp_cli.status_code, 403)

        self.client.force_login(self.mecanico)
        resp_mec = self.client.get(reverse('descargar_expediente_tecnico_pdf', args=[self.orden.pk]))
        self.assertEqual(resp_mec.status_code, 200)
        self.assertEqual(resp_mec['Content-Type'], 'application/pdf')
        self.assertTrue(resp_mec.content.startswith(b'%PDF'))

    def test_hoja_vida_por_placa_y_resumen_cierre_ia(self):
        from unittest.mock import patch
        from diagnostico_ia.models import ConfiguracionAPIIA
        from .models import HojaTrabajoTaller

        HojaTrabajoTaller.objects.create(
            orden=self.orden,
            checklist={'frenos': {'estado': 'ATENCION', 'nota': 'Rectificar discos'}},
            notas_internas='Se verificó espesor 21mm',
        )

        # Cliente no puede acceder a Hoja de Vida ni generar resumen de cierre
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse('hoja_vida_vehiculos')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('generar_resumen_cierre', args=[self.orden.pk])).status_code,
            403,
        )

        ConfiguracionAPIIA.objects.create(
            nombre='Resumen Cierre Test',
            modulo=ConfiguracionAPIIA.Modulo.ASISTENTE_MECANICO,
            proveedor=ConfiguracionAPIIA.Proveedor.GEMINI,
            modelo='gemini-2.5-flash',
            api_key='fake-key',
            prioridad=1,
        )
        self.client.force_login(self.mecanico)
        with patch(
            'diagnostico_ia.api_pool._post_json',
            return_value={
                'candidates': [{'content': {'parts': [{'text': '1) Diagnóstico confirmado: desgaste de discos.\n2) Trabajos: rectificado.\n3) Recomendación: revisar en 5000 km.'}]}}],
                'usageMetadata': {'promptTokenCount': 12, 'candidatesTokenCount': 18, 'totalTokenCount': 30},
            },
        ):
            res = self.client.post(reverse('generar_resumen_cierre', args=[self.orden.pk]))
        self.assertEqual(res.status_code, 302)
        hoja = HojaTrabajoTaller.objects.get(orden=self.orden)
        self.assertIn('desgaste de discos', hoja.resumen_cierre_ia)

        # Buscar por placa en Hoja de Vida
        hv = self.client.get(
            reverse('hoja_vida_vehiculos'),
            {'q': self.orden.vehiculo.placa},
        )
        self.assertEqual(hv.status_code, 200)
        self.assertContains(hv, self.orden.codigo_orden)
        self.assertContains(hv, 'Se verificó espesor 21mm')
        self.assertContains(hv, 'desgaste de discos')

    def test_archivar_expediente_en_carpeta_y_correo(self):
        from pathlib import Path
        from django.core import mail
        from django.test import override_settings
        from distribucion.models import ConfiguracionRemitente

        cfg = ConfiguracionRemitente.obtener()
        cfg.email_archivo_taller = 'archivo.taller@example.com'
        cfg.save()

        # Cliente no puede archivar
        self.client.force_login(self.cliente)
        self.assertEqual(
            self.client.post(reverse('archivar_expediente_orden', args=[self.orden.pk])).status_code,
            403,
        )

        # Mecánico archiva: guarda en carpeta por placa y envía correo con PDF adjunto
        self.client.force_login(self.mecanico)
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            resp = self.client.post(reverse('archivar_expediente_orden', args=[self.orden.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ['archivo.taller@example.com'])
        self.assertIn(f'[HOJA-VIDA] {self.orden.vehiculo.placa.upper()}', email.subject)
        self.assertEqual(len(email.attachments), 1)

        from django.conf import settings
        ruta_esperada = (
            Path(settings.BASE_DIR)
            / 'reportes'
            / 'expedientes'
            / self.orden.vehiculo.placa.upper()
            / f'expediente-{self.orden.vehiculo.placa.upper()}-{self.orden.codigo_orden}.pdf'
        )
        self.assertTrue(ruta_esperada.exists())
        ruta_esperada.unlink(missing_ok=True)
        try:
            ruta_esperada.parent.rmdir()
        except OSError:
            pass

    def test_asistente_ia_propone_y_aplica_acciones_en_hoja_trabajo(self):
        import json
        from unittest.mock import patch
        from diagnostico_ia.models import ConfiguracionAPIIA
        from .models import HojaTrabajoTaller

        ConfiguracionAPIIA.objects.create(
            nombre='Ayudante Acciones Test',
            modulo=ConfiguracionAPIIA.Modulo.ASISTENTE_MECANICO,
            proveedor=ConfiguracionAPIIA.Proveedor.GEMINI,
            modelo='gemini-2.5-flash',
            api_key='fake-key',
            prioridad=1,
        )
        HojaTrabajoTaller.objects.create(
            orden=self.orden,
            checklist={'bateria': {'estado': 'OK', 'nota': '12.5V'}},
        )

        self.client.force_login(self.mecanico)
        with patch(
            'diagnostico_ia.api_pool._post_json',
            return_value={
                'candidates': [{
                    'content': {
                        'parts': [{
                            'text': (
                                'Anotado, frenos críticos.\n'
                                'MEMORIA_CLAVE: Frenos en 2mm.\n'
                                'ACCION_CHECKLIST: [{"clave":"frenos","estado":"CRITICO","nota":"Pastillas en 2mm"}]'
                            )
                        }]
                    }
                }],
                'usageMetadata': {'promptTokenCount': 15, 'candidatesTokenCount': 18, 'totalTokenCount': 33},
            },
        ):
            ai_resp = self.client.post(
                reverse('asistente_mecanico_ia', args=[self.orden.pk]),
                data=json.dumps({'pregunta': 'Ya medí frenos, pastillas en 2mm'}),
                content_type='application/json',
            )
        self.assertEqual(ai_resp.status_code, 200)
        data = ai_resp.json()
        self.assertNotIn('ACCION_CHECKLIST', data['respuesta'])
        self.assertEqual(len(data['acciones_sugeridas']), 1)
        self.assertEqual(data['acciones_sugeridas'][0]['clave'], 'frenos')
        self.assertEqual(data['acciones_sugeridas'][0]['estado'], 'CRITICO')

        # Cliente no puede aplicar acciones
        self.client.force_login(self.cliente)
        self.assertEqual(
            self.client.post(
                reverse('aplicar_acciones_hoja_trabajo', args=[self.orden.pk]),
                data=json.dumps({'acciones': data['acciones_sugeridas']}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Mecánico aplica en 1 clic y conserva batería intacta
        self.client.force_login(self.mecanico)
        apply_resp = self.client.post(
            reverse('aplicar_acciones_hoja_trabajo', args=[self.orden.pk]),
            data=json.dumps({'acciones': data['acciones_sugeridas']}),
            content_type='application/json',
        )
        self.assertEqual(apply_resp.status_code, 200)
        hoja = HojaTrabajoTaller.objects.get(orden=self.orden)
        self.assertEqual(hoja.checklist['frenos']['estado'], 'CRITICO')
        self.assertEqual(hoja.checklist['frenos']['nota'], 'Pastillas en 2mm')
        self.assertEqual(hoja.checklist['bateria']['estado'], 'OK')

    def test_decodificar_vin_nhtsa_endpoint(self):
        import io
        import json
        from unittest.mock import MagicMock, patch

        self.client.force_login(self.asesor)
        # VIN corto devuelve 400
        bad = self.client.get(reverse('decodificar_vin_api'), {'vin': '1234'})
        self.assertEqual(bad.status_code, 400)

        fake_payload = {
            'Results': [
                {'Variable': 'Make', 'Value': 'HONDA'},
                {'Variable': 'Model', 'Value': 'Civic'},
                {'Variable': 'Model Year', 'Value': '2018'},
                {'Variable': 'Displacement (L)', 'Value': '1.5'},
                {'Variable': 'Engine Number of Cylinders', 'Value': '4'},
            ]
        }
        fake_resp = MagicMock()
        fake_resp.__enter__.return_value = io.BytesIO(json.dumps(fake_payload).encode('utf-8'))
        with patch('workshop.vin.urllib.request.urlopen', return_value=fake_resp):
            ok = self.client.get(reverse('decodificar_vin_api'), {'vin': '2hgfc2f59jh500001'})
        self.assertEqual(ok.status_code, 200)
        data = ok.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['vin'], '2HGFC2F59JH500001')
        self.assertEqual(data['marca'], 'Honda')
        self.assertEqual(data['modelo'], 'Civic')
        self.assertEqual(data['anio'], 2018)
        self.assertEqual(data['motor'], '1.5L (4 cil.)')

    def test_hoja_trabajo_obd_dtc_y_busqueda_en_hoja_vida(self):
        from .models import HojaTrabajoTaller

        self.client.force_login(self.mecanico)
        resp = self.client.post(
            reverse('guardar_hoja_trabajo', args=[self.orden.pk]),
            {
                'chk_estado_motor': 'ATENCION',
                'chk_nota_motor': 'Fallo cilindro 2',
                'codigos_dtc': 'p0300; p0171',
                'obd_voltaje': '12.6V',
                'obd_rpm': '780 RPM',
                'obd_temp_refrigerante': '92 °C',
                'obd_fuel_trim': 'LTFT +19%',
                'obd_mil_encendido': 'Encendido',
                'notas_internas': 'Revisar bobina #2',
            },
        )
        self.assertEqual(resp.status_code, 302)
        hoja = HojaTrabajoTaller.objects.get(orden=self.orden)
        self.assertEqual(hoja.codigos_dtc, 'P0300, P0171')
        self.assertIn('P0300, P0171', hoja.resumen_obd_texto())
        self.assertIn('LTFT +19%', hoja.resumen_obd_texto())

        # Buscar por código DTC en Hoja de Vida
        hv = self.client.get(reverse('hoja_vida_vehiculos'), {'q': 'P0300'})
        self.assertEqual(hv.status_code, 200)
        self.assertContains(hv, self.orden.vehiculo.placa)
        self.assertContains(hv, 'P0300, P0171')

    def test_consultar_nhtsa_recalls_y_fallas_orden(self):
        from unittest.mock import patch

        self.client.force_login(self.cliente)
        self.assertEqual(
            self.client.get(reverse('consultar_nhtsa_orden', args=[self.orden.pk])).status_code,
            403,
        )

        self.client.force_login(self.mecanico)
        with patch(
            'workshop.vin._get_json_nhtsa',
            side_effect=[
                {
                    'results': [
                        {
                            'NHTSACampaignNumber': '21V123000',
                            'Component': 'FUEL SYSTEM, GASOLINE',
                            'Summary': 'Fuel pump impeller may fail.',
                            'Consequence': 'Engine stall.',
                        }
                    ]
                },
                {
                    'results': [
                        {
                            'components': 'ENGINE',
                            'summary': 'Rough idle and misfire at cold start.',
                            'dateOfIncident': '2024-05-01',
                        }
                    ]
                },
            ],
        ):
            resp = self.client.get(reverse('consultar_nhtsa_orden', args=[self.orden.pk]))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['total_recalls'], 1)
        self.assertEqual(data['recalls'][0]['campana'], '21V123000')
        self.assertEqual(data['total_complaints'], 1)
        self.assertEqual(data['complaints'][0]['componente'], 'Motor')

        # Queda guardado en vehiculo.nhtsa_cache y ?traducir=1 no reconsulta NHTSA
        self.orden.vehiculo.refresh_from_db()
        self.assertEqual(self.orden.vehiculo.nhtsa_cache['total_recalls'], 1)

        with patch('workshop.vin._get_json_nhtsa') as mock_nhtsa, patch(
            'workshop.vin.resumir_nhtsa_espanol', return_value='Resumen en español listo.'
        ):
            resp_tr = self.client.get(reverse('consultar_nhtsa_orden', args=[self.orden.pk]), {'traducir': '1'})
            mock_nhtsa.assert_not_called()
        self.assertEqual(resp_tr.status_code, 200)
        self.assertEqual(resp_tr.json()['resumen_es'], 'Resumen en español listo.')

        # También aparece guardado en Hoja de Vida
        hv = self.client.get(reverse('hoja_vida_vehiculos'), {'q': self.orden.vehiculo.placa})
        self.assertContains(hv, 'Resumen en español listo.')
        self.assertContains(hv, '21V123000')

    def test_nhtsa_post_browser_fallback_y_decodificador_dtc_local(self):
        import json
        from .obd_codes import decodificar_dtcs

        dtcs = decodificar_dtcs('p0300; p0171')
        self.assertEqual(dtcs[0]['codigo'], 'P0300')
        self.assertIn('misfire', dtcs[0]['descripcion'].lower())
        self.assertEqual(dtcs[1]['codigo'], 'P0171')
        self.assertIn('mezcla pobre', dtcs[1]['descripcion'].lower())

        self.client.force_login(self.mecanico)
        post_resp = self.client.post(
            reverse('consultar_nhtsa_orden', args=[self.orden.pk]),
            data=json.dumps({
                'recalls_raw': [
                    {'NHTSACampaignNumber': '24V001', 'Component': 'BRAKES', 'Summary': 'Brake hose check.'}
                ],
                'complaints_raw': [],
            }),
            content_type='application/json',
        )
        self.assertEqual(post_resp.status_code, 200)
        payload = post_resp.json()
        self.assertEqual(payload['total_recalls'], 1)
        self.assertEqual(payload['recalls'][0]['componente'], 'Frenos')

        det_mec = self.client.get(reverse('orden_detalle', args=[self.orden.pk]))
        self.assertContains(det_mec, 'id="dtc-dict-es"')
        self.assertContains(det_mec, 'data-order-section="obd-herramientas"')

    def test_catalogo_dtc_extendido_wmi_y_obd_tools(self):
        from unittest.mock import patch
        from .obd_codes import decodificar_dtcs
        from .obd_tools import calcular_pid_obd
        from .vin import decodificar_vin_nhtsa, decodificar_vin_wmi_offline

        dtcs = decodificar_dtcs('P0420, P2000, C0035')
        self.assertEqual(dtcs[0]['origen'], 'es')
        self.assertEqual(dtcs[0]['sistema'], 'P')
        self.assertEqual(dtcs[1]['origen'], 'catalogo')
        self.assertNotIn('no catalogado', dtcs[1]['descripcion'].lower())
        self.assertEqual(dtcs[2]['sistema'], 'C')

        wmi = decodificar_vin_wmi_offline('5YJ3E1EA7JF000001')
        self.assertIsNotNone(wmi)
        self.assertEqual(wmi['fuente'], 'wmi_offline')
        self.assertIn('Tesla', wmi['marca'])
        self.assertEqual(wmi['anio'], 2018)

        with patch('urllib.request.urlopen', side_effect=OSError('403 Forbidden')):
            fallback = decodificar_vin_nhtsa('5YJ3E1EA7JF000001')
        self.assertEqual(fallback['fuente'], 'wmi_offline')
        self.assertIn('Tesla', fallback['marca'])

        rpm = calcular_pid_obd('(A * 256 + B) / 4', '0B', 'B8', unidad='RPM')
        self.assertTrue(rpm['ok'])
        self.assertEqual(rpm['resultado'], 750)
        self.assertEqual(rpm['resultado_texto'], '750 RPM')

        with self.assertRaises(ValueError):
            calcular_pid_obd("__import__('os').system('echo 1')", '0A')

        self.client.force_login(self.mecanico)
        r_dtc = self.client.get(reverse('api_buscar_dtc'), {'q': 'P2000'})
        self.assertEqual(r_dtc.status_code, 200)
        self.assertEqual(r_dtc.json()['dtcs'][0]['origen'], 'catalogo')

        r_calc = self.client.get(
            reverse('api_calcular_pid_obd'),
            {'formula': 'A - 40', 'byte_a': '82', 'unidad': '°C'},
        )
        self.assertEqual(r_calc.status_code, 200)
        self.assertEqual(r_calc.json()['resultado'], 90)

        from .obd_tools import _extraer_videos_yt_initial_data
        fake_html = (
            '<script>var ytInitialData = {"contents": ['
            '{"videoRenderer": {"videoId": "abc123def45", "title": {"runs": [{"text": "P0420 Fix Real Mechanic"}]}, "ownerText": {"runs": [{"text": "Taller Pro"}]}, "lengthText": {"simpleText": "8:15"}}},'
            '{"videoRenderer": {"videoId": "xyz987uvw65", "title": {"runs": [{"text": "Catalytic Converter Test"}]}, "ownerText": {"runs": [{"text": "AutoLab"}]}, "lengthText": {"simpleText": "11:02"}}}'
            ']};</script>'
        )
        vids = _extraer_videos_yt_initial_data(fake_html, limit=4)
        self.assertEqual(len(vids), 2)
        self.assertEqual(vids[0]['titulo'], 'P0420 Fix Real Mechanic')
        self.assertEqual(vids[1]['canal'], 'AutoLab')
        self.assertEqual(vids[1]['duracion'], '11:02')

        r_add1 = self.client.post(
            reverse('agregar_dtc_hoja_trabajo', args=[self.orden.pk]),
            data='{"codigo": "P0420"}',
            content_type='application/json',
        )
        self.assertEqual(r_add1.status_code, 200)
        self.assertTrue(r_add1.json()['agregado'])
        self.assertIn('P0420', r_add1.json()['codigos_dtc'])

        r_add2 = self.client.post(
            reverse('agregar_dtc_hoja_trabajo', args=[self.orden.pk]),
            data='{"codigo": "p0420"}',
            content_type='application/json',
        )
        self.assertEqual(r_add2.status_code, 200)
        self.assertFalse(r_add2.json()['agregado'])

        r_m03 = self.client.get(reverse('api_decodificar_mode03'), {'trama': '43 01 0C 02 34 00 00'})
        self.assertEqual(r_m03.status_code, 200)
        self.assertEqual(r_m03.json()['codigos'], ['P010C', 'P0234'])

        r_m03_empty = self.client.get(reverse('api_decodificar_mode03'), {'trama': '43 00 00 00 00'})
        self.assertEqual(r_m03_empty.status_code, 200)
        self.assertTrue(r_m03_empty.json()['sin_fallas'])
