from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from django.utils import timezone
from datetime import timedelta

from .models import InvitacionPersonal, PerfilUsuario
from workshop.models import Etiqueta, MensajeOrden, Taller, Vehiculo, OrdenFalla


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PerfilUsuarioTests(TestCase):
    def test_signal_crea_perfil_cliente(self):
        user = User.objects.create_user('nuevo', password='ClaveSegura123')
        self.assertEqual(user.perfil.rol, PerfilUsuario.Rol.CLIENTE)

    def test_superusuario_recibe_rol_admin(self):
        user = User.objects.create_superuser('root', 'root@example.com', 'ClaveSegura123')
        self.assertEqual(user.perfil.rol, PerfilUsuario.Rol.ADMIN)

    def test_registro_publico_siempre_crea_cliente(self):
        response = self.client.post(reverse('registro'), {
            'username': 'cliente_nuevo',
            'email': 'cliente_nuevo@example.com',
            'first_name': 'Nuevo',
            'last_name': 'Cliente',
            'telefono': '8095550100',
            'rol': 'ADMIN',
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })
        self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)
        user = User.objects.get(username='cliente_nuevo')
        self.assertEqual(user.perfil.rol, PerfilUsuario.Rol.CLIENTE)
        self.assertEqual(user.perfil.telefono, '8095550100')

    def test_registro_cliente_requiere_telefono(self):
        response = self.client.post(reverse('registro'), {
            'username': 'cliente_sin_telefono',
            'email': 'cliente_sin_telefono@example.com',
            'first_name': 'Cliente',
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Indica un teléfono de contacto')
        self.assertFalse(User.objects.filter(username='cliente_sin_telefono').exists())

    def test_cliente_actualiza_datos_de_contacto_desde_su_perfil(self):
        cliente = User.objects.create_user(
            'cliente_perfil',
            email='antes@example.com',
            password='ClaveSegura123',
        )
        self.client.force_login(cliente)

        response = self.client.post(reverse('perfil_cliente'), {
            'email': 'nuevo@example.com',
            'first_name': 'Ana',
            'last_name': 'Cliente',
            'telefono': '8095550101',
        })

        self.assertRedirects(
            response,
            reverse('perfil_cliente'),
            fetch_redirect_response=False,
        )
        cliente.refresh_from_db()
        self.assertEqual(cliente.email, 'nuevo@example.com')
        self.assertEqual(cliente.first_name, 'Ana')
        self.assertEqual(cliente.perfil.telefono, '8095550101')

    def test_login_redirige_al_panel(self):
        User.objects.create_user('cliente', password='ClaveSegura123')
        response = self.client.post(reverse('login'), {
            'username': 'cliente',
            'password': 'ClaveSegura123',
        })
        self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class InicioPorRolTests(TestCase):
    def setUp(self):
        self.taller = Taller.objects.create(nombre='Taller AutoDiag')
        self.cliente = User.objects.create_user('cliente_inicio', password='ClaveSegura123')
        self.otro_cliente = User.objects.create_user('otro_cliente', password='ClaveSegura123')
        self.vehiculo = Vehiculo.objects.create(
            placa='ABC-101',
            marca='Toyota',
            modelo='Corolla',
            anio=2024,
            cliente=self.cliente,
        )

    def test_inicio_cliente_es_portada_distinta_del_panel(self):
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=self.vehiculo,
            cliente=self.cliente,
            kilometraje_ingreso=12500,
            estado='EN_TALLER',
        )
        self.client.login(username='cliente_inicio', password='ClaveSegura123')

        response = self.client.get(reverse('home'))

        self.assertTemplateUsed(response, 'home.html')
        self.assertTemplateNotUsed(response, 'dashboard/cliente.html')
        self.assertContains(response, 'Diagnóstico inteligente')
        self.assertNotContains(response, 'Mis órdenes recientes')
        self.assertNotContains(response, 'Toyota Corolla')

    def test_inicio_cliente_no_expone_ordenes(self):
        otro_vehiculo = Vehiculo.objects.create(
            placa='XYZ-202',
            marca='Honda',
            modelo='Civic',
            anio=2023,
            cliente=self.otro_cliente,
        )
        OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=otro_vehiculo,
            cliente=self.otro_cliente,
            kilometraje_ingreso=8000,
        )
        self.client.login(username='cliente_inicio', password='ClaveSegura123')

        response = self.client.get(reverse('home'))

        self.assertTemplateUsed(response, 'home.html')
        self.assertNotContains(response, 'XYZ-202')
        self.assertNotContains(response, 'Honda Civic')


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PersonalTests(TestCase):
    def setUp(self):
        self.taller = Taller.objects.create(nombre='Taller Edición')
        self.admin = User.objects.create_superuser(
            'admin_personal',
            'admin_personal@example.com',
            'ClaveSegura123',
        )

    def test_admin_crea_usuario_mecanico(self):
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.post(reverse('gestionar_personal'), {
            'crear_personal': '1',
            'username': 'mecanico_nuevo',
            'email': 'mecanico_nuevo@example.com',
            'first_name': 'Juan',
            'last_name': 'Técnico',
            'rol': PerfilUsuario.Rol.MECANICO,
            'especialidad': 'Motor',
            'telefono': '8095550101',
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })

        self.assertRedirects(response, reverse('gestionar_personal'), fetch_redirect_response=False)
        mecanico = User.objects.get(username='mecanico_nuevo')
        self.assertEqual(mecanico.perfil.rol, PerfilUsuario.Rol.MECANICO)
        self.assertEqual(mecanico.perfil.especialidad, 'Motor')

    def test_codigo_mecanico_asigna_puesto_al_registrarse(self):
        invitacion = InvitacionPersonal.objects.create(
            rol=PerfilUsuario.Rol.MECANICO,
            especialidad='Electricidad',
            telefono='8095550102',
            creado_por=self.admin,
            expira_en=timezone.now() + timedelta(days=7),
        )

        response = self.client.post(reverse('registro'), {
            'username': 'mecanico_codigo',
            'email': 'mecanico_codigo@example.com',
            'first_name': 'Carlos',
            'last_name': 'Taller',
            'codigo_puesto': invitacion.codigo,
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })

        self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)
        mecanico = User.objects.get(username='mecanico_codigo')
        self.assertEqual(mecanico.perfil.rol, PerfilUsuario.Rol.MECANICO)
        invitacion.refresh_from_db()
        self.assertEqual(invitacion.usado_por, mecanico)

    def test_codigo_invalido_no_asigna_puesto_personal(self):
        response = self.client.post(reverse('registro'), {
            'username': 'cliente_codigo',
            'email': 'cliente_codigo@example.com',
            'first_name': 'Ana',
            'last_name': 'Cliente',
            'codigo_puesto': 'NO-EXISTE',
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'El código de puesto no es válido')
        self.assertFalse(User.objects.filter(username='cliente_codigo').exists())

    def test_admin_actualiza_puesto_de_usuario_registrado(self):
        usuario = User.objects.create_user(
            'cliente_cambio',
            email='cliente_cambio@example.com',
            password='ClaveSegura123',
        )
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.post(reverse('gestionar_usuarios'), {
            'accion': 'actualizar',
            'usuario_id': usuario.pk,
            'rol': PerfilUsuario.Rol.MECANICO,
            'telefono': '8095551111',
            'especialidad': 'Suspensión',
        })

        self.assertRedirects(response, reverse('gestionar_usuarios'), fetch_redirect_response=False)
        usuario.refresh_from_db()
        self.assertEqual(usuario.perfil.rol, PerfilUsuario.Rol.MECANICO)
        self.assertEqual(usuario.perfil.especialidad, 'Suspensión')

    def test_admin_elimina_usuario_registrado(self):
        usuario = User.objects.create_user(
            'usuario_eliminable',
            email='usuario_eliminable@example.com',
            password='ClaveSegura123',
        )
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.post(reverse('gestionar_usuarios'), {
            'accion': 'eliminar',
            'usuario_id': usuario.pk,
        })

        self.assertRedirects(response, reverse('gestionar_usuarios'), fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(pk=usuario.pk).exists())

    def test_usuario_no_admin_no_gestiona_usuarios(self):
        usuario = User.objects.create_user(
            'cliente_sin_permiso',
            password='ClaveSegura123',
        )
        self.client.login(username='cliente_sin_permiso', password='ClaveSegura123')

        response = self.client.get(reverse('gestionar_usuarios'))

        self.assertEqual(response.status_code, 403)

    def test_interfaz_no_muestra_django_admin(self):
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.get(reverse('gestionar_usuarios'))

        self.assertContains(response, 'Usuarios registrados')
        self.assertNotContains(response, '/admin/')

    def test_ruta_django_admin_ya_no_esta_disponible(self):
        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 404)

    def test_mensaje_recibido_se_marca_leido_al_abrir_orden(self):
        cliente = User.objects.create_user(
            'cliente_chat',
            email='cliente_chat@example.com',
            password='ClaveSegura123',
        )
        mecanico = User.objects.create_user(
            'mecanico_chat',
            password='ClaveSegura123',
        )
        mecanico.perfil.rol = PerfilUsuario.Rol.MECANICO
        mecanico.perfil.save(update_fields=['rol'])
        vehiculo = Vehiculo.objects.create(
            placa='CHAT-001',
            marca='Toyota',
            modelo='Camry',
            anio=2023,
            cliente=cliente,
        )
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=vehiculo,
            cliente=cliente,
            mecanico_asignado=mecanico,
            kilometraje_ingreso=15000,
        )
        mensaje = MensajeOrden.objects.create(
            orden=orden,
            autor=cliente,
            contenido='¿Ya revisaron el vehículo?',
        )
        self.client.login(username='mecanico_chat', password='ClaveSegura123')

        lista = self.client.get(reverse('orden_lista'))
        orden_lista = next(item for item in lista.context['ordenes'] if item.pk == orden.pk)
        self.assertEqual(orden_lista.mensajes_no_leidos, 1)

        detalle = self.client.get(reverse('orden_detalle', args=[orden.pk]))
        self.assertEqual(detalle.context['mensajes_no_leidos'], 1)
        chat = self.client.get(reverse('mensajes_orden', args=[orden.pk]))
        self.assertEqual(chat.status_code, 200)
        mensaje.refresh_from_db()
        self.assertTrue(mensaje.leidos_por.filter(pk=mecanico.pk).exists())

    def test_admin_edita_datos_y_etiquetas_de_una_orden(self):
        cliente = User.objects.create_user(
            'cliente_edicion',
            email='cliente_edicion@example.com',
            password='ClaveSegura123',
        )
        vehiculo = Vehiculo.objects.create(
            placa='OLD-001',
            marca='Toyota',
            modelo='Corolla',
            anio=2022,
            cliente=cliente,
        )
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=vehiculo,
            cliente=cliente,
            kilometraje_ingreso=10000,
        )
        etiqueta_existente = Etiqueta.objects.create(
            nombre='#Motor',
            color='#f59e0b',
        )
        orden.etiquetas.add(etiqueta_existente)
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.post(reverse('editar_orden', args=[orden.pk]), {
            'cliente': cliente.pk,
            'nombre_cliente_walkin': '',
            'telefono_cliente_walkin': '',
            'taller': self.taller.pk,
            'mecanico_asignado': '',
            'kilometraje_ingreso': 14500,
            'etiquetas': [etiqueta_existente.pk],
            'placa': 'NEW-001',
            'marca': 'Honda',
            'modelo': 'Civic',
            'anio': 2024,
            'motor': '1.5 Turbo',
            'color': 'Gris',
            'nuevas_etiquetas': 'Urgente, Garantía',
        })

        self.assertRedirects(
            response,
            reverse('orden_detalle', args=[orden.pk]),
            fetch_redirect_response=False,
        )
        orden.refresh_from_db()
        vehiculo.refresh_from_db()
        self.assertEqual(orden.kilometraje_ingreso, 14500)
        self.assertEqual(vehiculo.placa, 'NEW-001')
        self.assertEqual(vehiculo.marca, 'Honda')
        self.assertTrue(orden.etiquetas.filter(nombre='#Urgente').exists())
        self.assertTrue(orden.etiquetas.filter(nombre='#Garantía').exists())

    def test_admin_puede_quitar_y_agregar_etiquetas_en_edicion(self):
        cliente = User.objects.create_user(
            'cliente_etiquetas',
            email='cliente_etiquetas@example.com',
            password='ClaveSegura123',
        )
        vehiculo = Vehiculo.objects.create(
            placa='TAG-001',
            marca='Mazda',
            modelo='3',
            anio=2021,
            cliente=cliente,
        )
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=vehiculo,
            cliente=cliente,
            kilometraje_ingreso=8000,
        )
        etiqueta_vieja = Etiqueta.objects.create(nombre='#Revisión', color='#64748b')
        orden.etiquetas.add(etiqueta_vieja)
        self.client.login(username='admin_personal', password='ClaveSegura123')

        response = self.client.post(reverse('editar_orden', args=[orden.pk]), {
            'cliente': cliente.pk,
            'nombre_cliente_walkin': '',
            'telefono_cliente_walkin': '',
            'taller': self.taller.pk,
            'mecanico_asignado': '',
            'kilometraje_ingreso': 9000,
            'etiquetas': [],
            'placa': 'TAG-001',
            'marca': 'Mazda',
            'modelo': '3',
            'anio': 2021,
            'motor': '',
            'color': '',
            'nuevas_etiquetas': 'Urgente',
        })

        self.assertRedirects(
            response,
            reverse('orden_detalle', args=[orden.pk]),
            fetch_redirect_response=False,
        )
        orden.refresh_from_db()
        self.assertFalse(orden.etiquetas.filter(pk=etiqueta_vieja.pk).exists())
        self.assertTrue(orden.etiquetas.filter(nombre='#Urgente').exists())

    def test_pantallas_nueva_y_edicion_organizan_etiquetas(self):
        cliente = User.objects.create_user(
            'cliente_layout',
            email='cliente_layout@example.com',
            password='ClaveSegura123',
        )
        vehiculo = Vehiculo.objects.create(
            placa='LAY-001',
            marca='Nissan',
            modelo='Sentra',
            anio=2023,
            cliente=cliente,
        )
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=vehiculo,
            cliente=cliente,
            kilometraje_ingreso=5000,
        )
        self.client.login(username='admin_personal', password='ClaveSegura123')

        nueva = self.client.get(reverse('orden_nueva'))
        edicion = self.client.get(reverse('editar_orden', args=[orden.pk]))

        self.assertContains(nueva, 'Etiquetas disponibles')
        self.assertContains(nueva, 'Etiquetas nuevas')
        self.assertContains(nueva, 'Etiquetas sugeridas')
        self.assertContains(edicion, 'Etiquetas existentes')
        self.assertContains(edicion, 'Etiquetas nuevas')

    def test_detalle_muestra_menu_lateral_y_chat_no_leido(self):
        cliente = User.objects.create_user(
            'cliente_menu',
            email='cliente_menu@example.com',
            password='ClaveSegura123',
        )
        mecanico = User.objects.create_user(
            'mecanico_menu',
            password='ClaveSegura123',
        )
        mecanico.perfil.rol = PerfilUsuario.Rol.MECANICO
        mecanico.perfil.save(update_fields=['rol'])
        vehiculo = Vehiculo.objects.create(
            placa='MENU-001',
            marca='Toyota',
            modelo='Hilux',
            anio=2024,
            cliente=cliente,
        )
        orden = OrdenFalla.objects.create(
            taller=self.taller,
            vehiculo=vehiculo,
            cliente=cliente,
            mecanico_asignado=mecanico,
            kilometraje_ingreso=12000,
        )
        MensajeOrden.objects.create(
            orden=orden,
            autor=cliente,
            contenido='¿Hay novedades con el trabajo?',
        )
        self.client.login(username='mecanico_menu', password='ClaveSegura123')

        detalle = self.client.get(reverse('orden_detalle', args=[orden.pk]))
        lista = self.client.get(reverse('orden_lista'))

        self.assertContains(detalle, 'data-order-section="chat"')
        self.assertContains(detalle, 'Presupuesto')
        self.assertContains(detalle, 'Diagnóstico IA')
        self.assertContains(detalle, 'Distribución')
        self.assertContains(detalle, 'unread-badge')
        self.assertEqual(detalle.context['mensajes_no_leidos'], 1)

        chat = self.client.get(reverse('mensajes_orden', args=[orden.pk]))
        self.assertEqual(chat.status_code, 200)
        mensajes = MensajeOrden.objects.filter(orden=orden).first()
        self.assertTrue(mensajes.leidos_por.filter(pk=mecanico.pk).exists())


class AdminSistemaAndRecoveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_jefe = User.objects.create_user(
            username='jefe_admin',
            password='ClaveSegura123',
        )
        cls.admin_jefe.perfil.rol = PerfilUsuario.Rol.ADMIN
        cls.admin_jefe.perfil.save(update_fields=['rol'])

        cls.admin_sistema = User.objects.create_user(
            username='sys_admin',
            password='ClaveSegura123',
        )
        cls.admin_sistema.perfil.rol = PerfilUsuario.Rol.ADMIN_SISTEMA
        cls.admin_sistema.perfil.save(update_fields=['rol'])

        cls.cliente = User.objects.create_user(
            username='cliente_soporte',
            email='cliente_soporte@example.com',
            password='ClaveSegura123',
        )

    def test_only_admin_sistema_can_access_system_config_and_reset_passwords(self):
        from distribucion.models import ConfiguracionRemitente

        # Regular ADMIN has operational access (gestionar_usuarios) but NOT configurar_sistema
        self.client.force_login(self.admin_jefe)
        self.assertEqual(self.client.get(reverse('gestionar_usuarios')).status_code, 200)
        self.assertEqual(self.client.get(reverse('configurar_sistema')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('gestionar_usuarios'), {
                'accion': 'reset_password',
                'usuario_id': self.cliente.pk,
            }).status_code,
            403,
        )

        # ADMIN_SISTEMA accesses configurar_sistema, saves SMTP/Telegram, and resets user password
        self.client.force_login(self.admin_sistema)
        self.assertEqual(self.client.get(reverse('configurar_sistema')).status_code, 200)
        resp = self.client.post(reverse('configurar_sistema'), {
            'action': 'save_smtp',
            'email_remitente': 'soporte@gmail.com',
            'smtp_host': 'smtp.gmail.com',
            'smtp_port': '587',
            'smtp_user': 'soporte@gmail.com',
            'smtp_password': 'app-password-123',
            'smtp_use_tls': 'on',
            'telegram_bot_token': '123:ABC',
            'telegram_chat_id': '99999',
        })
        self.assertEqual(resp.status_code, 302)
        cfg = ConfiguracionRemitente.obtener()
        self.assertEqual(cfg.smtp_user, 'soporte@gmail.com')
        self.assertEqual(cfg.telegram_bot_token, '123:ABC')

        old_hash = self.cliente.password
        reset_resp = self.client.post(reverse('gestionar_usuarios'), {
            'accion': 'reset_password',
            'usuario_id': self.cliente.pk,
        })
        self.assertEqual(reset_resp.status_code, 302)
        self.cliente.refresh_from_db()
        self.assertNotEqual(self.cliente.password, old_hash)

    def test_password_reset_page_renders_and_links_from_login(self):
        login_resp = self.client.get(reverse('login'))
        self.assertContains(login_resp, reverse('password_reset'))
        reset_resp = self.client.get(reverse('password_reset'))
        self.assertEqual(reset_resp.status_code, 200)

    def test_admin_sistema_can_invite_admin_for_registration(self):
        from .models import InvitacionPersonal

        # Regular ADMIN cannot generate an ADMIN invitation code
        self.client.force_login(self.admin_jefe)
        denied_resp = self.client.post(reverse('gestionar_personal'), {
            'crear_invitacion': '1',
            'rol': PerfilUsuario.Rol.ADMIN,
            'especialidad': 'Dueño',
            'telefono': '5550001',
        })
        self.assertEqual(denied_resp.status_code, 200)
        self.assertFalse(InvitacionPersonal.objects.filter(rol=PerfilUsuario.Rol.ADMIN).exists())

        # ADMIN_SISTEMA can generate an ADMIN invitation code
        self.client.force_login(self.admin_sistema)
        ok_resp = self.client.post(reverse('gestionar_personal'), {
            'crear_invitacion': '1',
            'rol': PerfilUsuario.Rol.ADMIN,
            'especialidad': 'Dueño del taller',
            'telefono': '5550002',
        })
        self.assertEqual(ok_resp.status_code, 302)
        invitacion = InvitacionPersonal.objects.get(rol=PerfilUsuario.Rol.ADMIN)

        # Registering with that code assigns the ADMIN role
        self.client.logout()
        reg_resp = self.client.post(reverse('registro'), {
            'username': 'dueno_nuevo',
            'email': 'dueno@taller.local',
            'first_name': 'Carlos',
            'last_name': 'Dueño',
            'telefono': '5550002',
            'codigo_puesto': invitacion.codigo,
            'password1': 'ClaveSegura123',
            'password2': 'ClaveSegura123',
        })
        self.assertEqual(reg_resp.status_code, 302)
        nuevo_dueno = User.objects.get(username='dueno_nuevo')
        self.assertEqual(nuevo_dueno.perfil.rol, PerfilUsuario.Rol.ADMIN)

    def test_authenticated_users_see_password_change_and_reset_handles_smtp_errors(self):
        from unittest.mock import patch

        self.client.force_login(self.cliente)
        dash_resp = self.client.get(reverse('dashboard'), follow=True)
        self.assertContains(dash_resp, reverse('password_change'))
        self.assertEqual(self.client.get(reverse('password_change')).status_code, 200)

        self.client.force_login(self.admin_sistema)
        users_resp = self.client.get(reverse('gestionar_usuarios'))
        self.assertContains(users_resp, f'form="form-actualizar-{self.cliente.pk}"')
        self.assertContains(users_resp, f'@{self.cliente.username}')

        # ADMIN_SISTEMA resets password and user can log in with email or username
        self.client.post(reverse('gestionar_usuarios'), {
            'accion': 'reset_password',
            'usuario_id': self.cliente.pk,
            'nueva_clave': 'NuevaClave2026',
        })
        self.client.logout()
        login_email = self.client.post(reverse('login'), {
            'username': self.cliente.email.upper(),
            'password': 'NuevaClave2026',
        })
        self.assertEqual(login_email.status_code, 302)
        self.client.logout()

        # CustomPasswordResetForm calls configured SMTP connection and handles errors gracefully
        with patch('accounts.system_views.EmailMultiAlternatives.send', return_value=1) as mock_send:
            reset_ok = self.client.post(
                reverse('password_reset'),
                {'email': self.cliente.email},
            )
            self.assertEqual(reset_ok.status_code, 302)
            self.assertEqual(mock_send.call_count, 1)

        with patch('accounts.system_views.EmailMultiAlternatives.send', side_effect=OSError('SMTP blocked')):
            reset_post = self.client.post(
                reverse('password_reset'),
                {'email': self.cliente.email},
            )
            self.assertEqual(reset_post.status_code, 302)

    def test_system_health_checks_and_activity_heatmap(self):
        import io
        import json
        from unittest.mock import MagicMock, patch
        from .models import RegistroUsoHorario

        # Authenticated request records ultima_actividad & RegistroUsoHorario
        self.client.force_login(self.admin_sistema)
        resp_cfg = self.client.get(reverse('configurar_sistema'))
        self.assertEqual(resp_cfg.status_code, 200)
        self.admin_sistema.perfil.refresh_from_db()
        self.assertIsNotNone(self.admin_sistema.perfil.ultima_actividad)
        self.assertTrue(RegistroUsoHorario.objects.exists())
        self.assertContains(resp_cfg, 'Mapa de calor')
        self.assertContains(resp_cfg, 'Usuarios activos')

        # 1-click SMTP test sends test email
        self.client.post(reverse('configurar_sistema'), {
            'action': 'save_smtp',
            'email_remitente': 'taller@gmail.com',
            'smtp_host': 'smtp.gmail.com',
            'smtp_port': '587',
            'smtp_user': 'taller@gmail.com',
            'smtp_password': 'secret',
            'smtp_use_tls': 'on',
            'telegram_bot_token': '123:TG',
            'telegram_chat_id': '999',
        })
        with patch('accounts.system_views.EmailMultiAlternatives.send', return_value=1) as mock_smtp:
            smtp_resp = self.client.post(reverse('configurar_sistema'), {'action': 'test_smtp'})
            self.assertEqual(smtp_resp.status_code, 302)
            self.assertEqual(mock_smtp.call_count, 1)

        # 1-click Telegram test calls sendMessage
        tg_ok = MagicMock()
        tg_ok.__enter__.return_value = io.BytesIO(json.dumps({'ok': True}).encode('utf-8'))
        with patch('accounts.system_views.urllib.request.urlopen', return_value=tg_ok) as mock_tg:
            tg_resp = self.client.post(reverse('configurar_sistema'), {'action': 'test_telegram'})
            self.assertEqual(tg_resp.status_code, 302)
            self.assertIn('sendMessage', mock_tg.call_args.args[0].full_url)

        # 1-click IA test calls active provider
        ia_ok = MagicMock()
        ia_ok.__enter__.return_value = io.BytesIO(json.dumps({'models': [{'name': 'llama3.2'}]}).encode('utf-8'))
        with patch('accounts.system_views.urllib.request.urlopen', return_value=ia_ok):
            ia_resp = self.client.post(reverse('configurar_sistema'), {'action': 'test_ia'})
            self.assertEqual(ia_resp.status_code, 302)

    def test_multi_api_pool_rotation_and_rpm_tpm_metrics(self):
        from unittest.mock import patch
        from diagnostico_ia.api_pool import consultar_con_pool, metricas_consumo_api
        from diagnostico_ia.models import ConfiguracionAPIIA, RegistroConsumoIA

        self.client.force_login(self.admin_sistema)
        # Add primary and backup Gemini APIs for asistente_mecanico
        self.client.post(reverse('configurar_sistema'), {
            'action': 'add_api',
            'api_nombre': 'Gemini Ayudante 1',
            'api_modulo': 'asistente_mecanico',
            'api_proveedor': 'gemini',
            'api_modelo': 'gemini-2.5-flash',
            'api_key_valor': 'key-1',
            'api_prioridad': '1',
            'limite_rpm': '15',
            'limite_rpd': '1500',
        })
        self.client.post(reverse('configurar_sistema'), {
            'action': 'add_api',
            'api_nombre': 'Gemini Ayudante 2',
            'api_modulo': 'asistente_mecanico',
            'api_proveedor': 'gemini',
            'api_modelo': 'gemini-3.6-flash',
            'api_key_valor': 'key-2',
            'api_prioridad': '2',
        })
        api1 = ConfiguracionAPIIA.objects.get(nombre='Gemini Ayudante 1')
        api2 = ConfiguracionAPIIA.objects.get(nombre='Gemini Ayudante 2')

        # Pool rotates from api1 (error) to api2 (success) and records usageMetadata
        with patch(
            'diagnostico_ia.api_pool._post_json',
            side_effect=[
                RuntimeError('429 Too Many Requests'),
                {
                    'candidates': [{'content': {'parts': [{'text': 'Todo OK'}]}}],
                    'usageMetadata': {
                        'promptTokenCount': 20,
                        'candidatesTokenCount': 10,
                        'totalTokenCount': 30,
                    },
                },
            ],
        ):
            texto, usada = consultar_con_pool(modulo='asistente_mecanico', prompt='Hola')
            self.assertEqual(texto, 'Todo OK')
            self.assertEqual(usada.pk, api2.pk)

        self.assertEqual(RegistroConsumoIA.objects.filter(api_config=api1, exitoso=False).count(), 1)
        m2 = metricas_consumo_api(api2)
        self.assertEqual(m2['rpm'], 1)
        self.assertEqual(m2['rpd'], 1)
        self.assertEqual(m2['tpm'], 30)
        self.assertEqual(m2['tpd'], 30)

        page = self.client.get(reverse('configurar_sistema'))
        self.assertContains(page, 'Métricas de consumo por API (RPM · RPD · TPM · TPD)')
        self.assertContains(page, 'Gemini Ayudante 2')

    def test_bot_averias_chequeo_diario_configurable_y_comando(self):
        from datetime import datetime, time as dt_time
        from unittest.mock import patch
        from django.core import mail
        from django.core.management import call_command
        from django.test import override_settings
        from django.utils import timezone
        from distribucion.models import ConfiguracionRemitente
        from .healthcheck import enviar_chequeo_diario

        self.client.force_login(self.admin_sistema)
        resp = self.client.post(reverse('configurar_sistema'), {
            'action': 'save_healthcheck_cfg',
            'chequeo_diario_activo': 'on',
            'chequeo_diario_hora': '08:15',
            'email_soporte_alertas': 'soporte@taller.test',
        })
        self.assertEqual(resp.status_code, 302)

        rem = ConfiguracionRemitente.obtener()
        self.assertTrue(rem.chequeo_diario_activo)
        self.assertEqual(rem.chequeo_diario_hora, dt_time(8, 15))
        self.assertEqual(rem.email_soporte_alertas, 'soporte@taller.test')
        rem.telegram_chat_id = '5239438130'
        rem.save()

        # Antes de la hora configurada (07:00 < 08:15) se omite
        tz = timezone.get_current_timezone()
        temprano = timezone.make_aware(datetime(2026, 12, 3, 7, 0), tz)
        with patch('accounts.healthcheck.timezone.localtime', return_value=temprano):
            omitido = enviar_chequeo_diario(forzar=False)
        self.assertTrue(omitido['omitido'])

        # A la hora configurada (08:20 >= 08:15) envía por Telegram
        en_hora = timezone.make_aware(datetime(2026, 12, 3, 8, 20), tz)
        with patch('accounts.healthcheck.timezone.localtime', return_value=en_hora), patch(
            'accounts.healthcheck.enviar_mensaje_telegram_texto', return_value=True
        ) as mock_tg:
            enviado = enviar_chequeo_diario(forzar=False)
        self.assertTrue(enviado['enviado'])
        self.assertTrue(enviado['tg_enviado'])
        mock_tg.assert_called_once()

        # Si Telegram falla en --forzar, envía correo de respaldo a email_soporte_alertas
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'), patch(
            'accounts.healthcheck.enviar_mensaje_telegram_texto', return_value=False
        ):
            call_command('healthcheck_diario', '--forzar')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['soporte@taller.test'])
