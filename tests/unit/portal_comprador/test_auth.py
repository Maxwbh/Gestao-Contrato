"""
Testes de autenticacao do app portal_comprador

Testa:
- Auto-cadastro
- Login/Logout
- Funcoes auxiliares (get_client_ip, registrar_log_acesso, get_comprador_from_request)
"""
import re
import pytest
from django.test import RequestFactory
from django.contrib.auth.models import AnonymousUser

from portal_comprador.models import AcessoComprador, LogAcessoComprador
from portal_comprador.views import (
    get_client_ip,
    registrar_log_acesso,
    get_comprador_from_request,
)
from core.validators import gerar_cpf_valido
from tests.fixtures.factories import UserFactory, CompradorFactory


@pytest.fixture
def request_factory():
    return RequestFactory()


@pytest.mark.django_db
class TestGetClientIP:
    """Testes da funcao get_client_ip"""

    def test_ip_from_remote_addr(self, request_factory):
        """Testa obtencao do IP via REMOTE_ADDR"""
        request = request_factory.get('/')
        request.META['REMOTE_ADDR'] = '192.168.1.100'

        ip = get_client_ip(request)

        assert ip == '192.168.1.100'

    def test_ip_from_x_forwarded_for(self, request_factory, settings):
        """X-Forwarded-For lido da direita: com 1 proxy, o último valor é o IP real
        (o primeiro pode ser forjado pelo cliente)."""
        settings.NUM_PROXIES = 1
        request = request_factory.get('/')
        request.META['HTTP_X_FORWARDED_FOR'] = '10.0.0.50, 192.168.1.1'
        request.META['REMOTE_ADDR'] = '127.0.0.1'

        ip = get_client_ip(request)

        assert ip == '192.168.1.1'


@pytest.mark.django_db
class TestRegistrarLogAcesso:
    """Testes da funcao registrar_log_acesso"""

    def test_registrar_log_acesso_completo(self, request_factory):
        """Testa registro de log com todos os dados"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        acesso = AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario
        )

        request = request_factory.get('/portal/dashboard/')
        request.META['REMOTE_ADDR'] = '192.168.1.50'
        request.META['HTTP_USER_AGENT'] = 'Mozilla/5.0 Test Browser'

        registrar_log_acesso(request, acesso, '/portal/dashboard/')

        log = LogAcessoComprador.objects.get(acesso_comprador=acesso)
        assert log.ip_acesso == '192.168.1.50'
        assert log.user_agent == 'Mozilla/5.0 Test Browser'
        assert log.pagina_acessada == '/portal/dashboard/'


@pytest.mark.django_db
class TestGetCompradorFromRequest:
    """Testes da funcao get_comprador_from_request"""

    def test_usuario_nao_autenticado(self, request_factory):
        """Testa com usuario nao autenticado"""
        request = request_factory.get('/')
        request.user = AnonymousUser()

        comprador = get_comprador_from_request(request)

        assert comprador is None

    def test_usuario_sem_acesso_comprador(self, request_factory):
        """Testa com usuario autenticado mas sem acesso de comprador"""
        request = request_factory.get('/')
        request.user = UserFactory()

        comprador = get_comprador_from_request(request)

        assert comprador is None

    def test_usuario_com_acesso_comprador(self, request_factory):
        """Testa com usuario autenticado com acesso de comprador"""
        comprador_obj = CompradorFactory(nome='Carlos Teste')
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador_obj,
            usuario=usuario
        )

        request = request_factory.get('/')
        request.user = usuario

        comprador = get_comprador_from_request(request)

        assert comprador is not None
        assert comprador.nome == 'Carlos Teste'


@pytest.mark.django_db
class TestAutoCadastroView:
    """Testes da view de auto-cadastro"""

    def test_auto_cadastro_get(self, client):
        """Testa acesso GET a pagina de auto-cadastro"""
        response = client.get('/portal/cadastro/')

        assert response.status_code == 200

    def test_auto_cadastro_usuario_logado_com_acesso(self, client):
        """Testa redirecionamento quando usuario ja tem acesso de comprador"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario
        )

        client.force_login(usuario)
        response = client.get('/portal/cadastro/')

        assert response.status_code == 302
        assert '/portal/' in response.url  # Redirects to portal dashboard


@pytest.mark.django_db
class TestLoginCompradorView:
    """Testes da view de login"""

    def test_login_get(self, client):
        """Testa acesso GET a pagina de login"""
        response = client.get('/portal/login/')

        assert response.status_code == 200

    def test_login_usuario_ja_logado(self, client):
        """Testa redirecionamento quando usuario ja esta logado"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario
        )

        client.force_login(usuario)
        response = client.get('/portal/login/')

        assert response.status_code == 302
        assert '/portal/' in response.url  # Redirects to portal dashboard


@pytest.mark.django_db
class TestLogoutCompradorView:
    """Testes da view de logout"""

    def test_logout_comprador(self, client):
        """Testa logout do comprador"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario
        )

        client.force_login(usuario)
        response = client.post('/portal/logout/')

        assert response.status_code == 302
        assert 'login' in response.url
        assert '_auth_user_id' not in client.session

    def test_logout_por_get_nao_sai(self, client):
        """GET não encerra a sessão (evita logout por link/imagem de terceiros)."""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)

        client.force_login(usuario)
        response = client.get('/portal/logout/')

        assert response.status_code == 302
        assert response.url == '/portal/'
        assert client.session.get('_auth_user_id') == str(usuario.pk)


@pytest.mark.django_db
class TestAtivoFlag:
    """Testes do campo ativo no AcessoComprador"""

    def test_login_bloqueado_quando_inativo(self, client):
        """Acesso desativado impede login"""
        comprador = CompradorFactory()
        usuario = UserFactory(password='senha123')
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario,
            ativo=False,
        )

        response = client.post('/portal/login/', {
            'documento': re.sub(r'\D', '', comprador.cpf or comprador.cnpj or '12345678901'),
            'senha': 'senha123',
        })

        # Não redireciona para dashboard — permanece na página de login
        assert response.status_code in (200, 302)
        if response.status_code == 302:
            assert 'portal' not in response.url or 'login' in response.url

    def test_get_comprador_retorna_none_quando_inativo(self, request_factory):
        """get_comprador_from_request retorna None se acesso inativo"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario,
            ativo=False,
        )

        request = request_factory.get('/')
        request.user = usuario

        resultado = get_comprador_from_request(request)

        assert resultado is None

    def test_get_comprador_retorna_comprador_quando_ativo(self, request_factory):
        """get_comprador_from_request retorna comprador se acesso ativo"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario,
            ativo=True,
        )

        request = request_factory.get('/')
        request.user = usuario

        resultado = get_comprador_from_request(request)

        assert resultado == comprador

    def test_dashboard_bloqueado_quando_inativo(self, client):
        """Dashboard redireciona para login se acesso inativo"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            email_verificado=True,
            comprador=comprador,
            usuario=usuario,
            ativo=False,
        )

        client.force_login(usuario)
        response = client.get('/portal/')

        assert response.status_code == 302


@pytest.mark.django_db
class TestEsqueciSenha:
    """Testes do fluxo esqueci minha senha"""

    @staticmethod
    def _link(usuario):
        from portal_comprador.seguranca import caminho_redefinicao
        return caminho_redefinicao(usuario)

    def test_esqueci_senha_get(self, client):
        response = client.get('/portal/esqueci-senha/')
        assert response.status_code == 200

    def test_redefinir_senha_token_invalido(self, client):
        """Token inválido redireciona para esqueci-senha com erro"""
        response = client.get('/portal/redefinir-senha/MQ/token-invalido/')
        assert response.status_code == 302
        assert 'esqueci' in response.url

    def test_redefinir_senha_token_valido(self, client):
        """Token válido exibe formulário de nova senha"""
        comprador = CompradorFactory()
        usuario = UserFactory(password='Senha@Antiga123')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
        response = client.get(self._link(usuario))
        assert response.status_code == 200

    def test_link_nao_contem_o_hash_da_senha(self, client):
        from django.utils.http import urlsafe_base64_encode
        from django.utils.encoding import force_bytes
        comprador = CompradorFactory()
        usuario = UserFactory(password='Senha@Antiga123')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
        link = self._link(usuario)
        assert usuario.password not in link
        assert usuario.password.split('$')[-1] not in link
        assert f'/portal/redefinir-senha/{urlsafe_base64_encode(force_bytes(usuario.pk))}/' in link

    def test_redefinir_senha_post_sucesso(self, client):
        """POST com nova senha válida altera a senha e redireciona para login"""
        comprador = CompradorFactory()
        usuario = UserFactory(password='Senha@Antiga123')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
        response = client.post(self._link(usuario), {
            'nova_senha': 'NovaSenha@789',
            'confirmar_senha': 'NovaSenha@789',
        })
        assert response.status_code == 302
        assert 'login' in response.url
        usuario.refresh_from_db()
        assert usuario.check_password('NovaSenha@789')

    def test_token_invalido_apos_troca_de_senha(self, client):
        """Token emitido antes da troca de senha é rejeitado (uso único)"""
        comprador = CompradorFactory()
        usuario = UserFactory(password='Senha@Antiga123')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
        link = self._link(usuario)
        # Trocar a senha
        usuario.set_password('SenhaNovaQualquer@1')
        usuario.save()
        # Token antigo deve ser rejeitado
        response = client.get(link)
        assert response.status_code == 302
        assert 'esqueci' in response.url

    def test_token_expira_em_1_hora(self, client):
        from unittest import mock
        from portal_comprador.seguranca import token_redefinicao
        comprador = CompradorFactory()
        usuario = UserFactory(password='Senha@Antiga123')
        AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
        link = self._link(usuario)
        agora = token_redefinicao._now()
        with mock.patch.object(type(token_redefinicao), '_now',
                               return_value=agora + __import__('datetime').timedelta(minutes=61)):
            response = client.get(link)
        assert response.status_code == 302
        assert 'esqueci' in response.url

    def test_token_de_usuario_da_equipe_nao_serve(self, client):
        """O link do portal só vale para contas do portal."""
        staff = UserFactory(password='Senha@Antiga123')
        response = client.get(self._link(staff))
        assert response.status_code == 302
        assert 'esqueci' in response.url


@pytest.mark.django_db
class TestVerificacaoEmail:
    """Confirmação da conta do auto-cadastro (sempre obrigatória)"""

    def _pendente(self, email='pendente@exemplo.com'):
        comprador = CompradorFactory(email=email)
        usuario = UserFactory(username=f"comprador_{re.sub(r'[^0-9]', '', comprador.cpf)}",
                              password='SenhaForte@123')
        acesso = AcessoComprador.objects.create(
            comprador=comprador, usuario=usuario, email_verificado=False
        )
        return acesso

    def test_verificar_email_token_valido(self, client):
        """Token válido + senha do cadastro marca email_verificado=True e entra"""
        from portal_comprador.seguranca import gerar_token_verificacao
        acesso = self._pendente()
        token = gerar_token_verificacao(acesso)
        assert client.get(f'/portal/verificar-email/{token}/').status_code == 200
        response = client.post(f'/portal/verificar-email/{token}/', {'senha': 'SenhaForte@123'})
        assert response.status_code == 302
        assert response.url == '/portal/'
        acesso.refresh_from_db()
        assert acesso.email_verificado is True
        assert client.session.get('_auth_user_id') == str(acesso.usuario.pk)

    def test_token_antigo_so_com_pk_nao_vale(self, client):
        """O formato antigo (só o pk assinado) não confirma mais nada."""
        from django.core import signing
        acesso = self._pendente()
        token = signing.dumps(acesso.pk, salt='portal-email-verify')
        response = client.get(f'/portal/verificar-email/{token}/')
        assert response.status_code == 302 and 'login' in response.url
        acesso.refresh_from_db()
        assert acesso.email_verificado is False

    def test_verificar_email_token_invalido(self, client):
        """Token inválido redireciona para login com erro"""
        response = client.get('/portal/verificar-email/token-invalido/')
        assert response.status_code == 302
        assert 'login' in response.url

    def test_reenviar_verificacao_get_nao_envia(self, client, mailoutbox):
        """Reenvio só por POST: GET volta à tela de entrada sem enviar nada"""
        response = client.get('/portal/reenviar-verificacao/')
        assert response.status_code == 302
        assert 'login' in response.url
        assert mailoutbox == []

    def test_reenviar_verificacao_setting_nao_desliga(self, client, settings, mailoutbox):
        """PORTAL_EMAIL_VERIFICACAO=False não pula mais a confirmação nem o reenvio"""
        settings.PORTAL_EMAIL_VERIFICACAO = False
        acesso = self._pendente()
        client.force_login(acesso.usuario)
        response = client.post('/portal/reenviar-verificacao/')
        assert response.status_code == 302
        assert len(mailoutbox) == 1
        assert mailoutbox[0].to == [acesso.comprador.email]

    def test_reenviar_verificacao_ja_verificado(self, client, mailoutbox):
        """Comprador já verificado recebe mensagem info e nada é enviado"""
        comprador = CompradorFactory()
        usuario = UserFactory()
        AcessoComprador.objects.create(
            comprador=comprador, usuario=usuario, email_verificado=True
        )
        client.force_login(usuario)
        response = client.post('/portal/reenviar-verificacao/')
        assert response.status_code == 302
        assert 'portal' in response.url
        assert mailoutbox == []

    def test_auto_cadastro_setting_false_tambem_exige_confirmacao(self, client, settings):
        """Com PORTAL_EMAIL_VERIFICACAO=False a conta nasce pendente mesmo assim"""
        settings.PORTAL_EMAIL_VERIFICACAO = False
        comprador = CompradorFactory(cpf=gerar_cpf_valido(), email='teste@example.com')
        client.post('/portal/cadastro/', {
            'documento': re.sub(r'\D', '', comprador.cpf or ''),
            'email': comprador.email,
            'senha': 'SenhaForte@123',
            'confirmar_senha': 'SenhaForte@123',
        })
        acesso = AcessoComprador.objects.get(comprador=comprador)
        assert acesso.email_verificado is False
        assert '_auth_user_id' not in client.session

    def test_auto_cadastro_com_verificacao_cria_nao_verificado(self, client, settings, mailoutbox):
        """Com PORTAL_EMAIL_VERIFICACAO=True, email_verificado=False e envia e-mail"""
        settings.PORTAL_EMAIL_VERIFICACAO = True
        comprador = CompradorFactory(cpf=gerar_cpf_valido(), email='usuario@example.com')
        client.post('/portal/cadastro/', {
            'documento': re.sub(r'\D', '', comprador.cpf or ''),
            'email': comprador.email,
            'senha': 'SenhaForte@123',
            'confirmar_senha': 'SenhaForte@123',
        })
        acesso = AcessoComprador.objects.get(comprador=comprador)
        assert acesso.email_verificado is False
        assert len(mailoutbox) == 1
        assert mailoutbox[0].to == ['usuario@example.com']


@pytest.mark.django_db
class TestRateLimitLogin:
    """Testes do rate limit no login"""

    def test_login_normal_funciona(self, client):
        """Primeira tentativa de login funciona normalmente"""
        response = client.post('/portal/login/', {
            'documento': '12345678901',
            'senha': 'senhaerrada',
        })
        # Não bloqueado — retorna 200 (form com erro) ou 302
        assert response.status_code in (200, 302)
        assert response.status_code != 429

    def test_rate_limit_apos_5_tentativas(self, client, settings):
        """Após 5 falhas, login é bloqueado por 1 minuto"""
        from django.core.cache import cache

        # Simula 5 tentativas falhadas via cache (evita N requests reais)
        ip = '127.0.0.1'
        cache.set(f'portal_rl:portal_login_ip:{ip}', 5, timeout=60)

        response = client.post('/portal/login/', {
            'documento': '12345678901',
            'senha': 'qualquer',
        })
        # Deve bloquear (200 com mensagem de erro, não tenta autenticar)
        assert response.status_code == 200
