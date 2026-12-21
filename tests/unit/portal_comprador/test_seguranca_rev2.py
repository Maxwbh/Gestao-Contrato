"""
Revisão 2 do portal — segurança da conta e do core.

- A conta do portal não entra pelo login da equipe; conta com e-mail não
  confirmado não vê nada do portal, venha a sessão de onde vier.
- Login da equipe com limite de tentativas por IP e por usuário.
- Comprador não usa as telas da equipe de sair e de trocar a senha; a troca
  de senha da equipe segue a regra de senha do projeto.
- Senha atual com limite de tentativas no portal.
- Respostas do portal a quem está logado com ``no-store``.
- ``next`` sem segmentos "." e "..".
- APIs de parâmetros só para o superusuário; a exportação mascara segredos.
"""
import json
import re

import pytest
from django.core import mail
from django.core.cache import cache

from core.models import ParametroSistema
from core.validators import gerar_cpf_valido
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import AcessoUsuarioFactory, CompradorFactory, UserFactory

pytestmark = pytest.mark.django_db

SENHA = 'SenhaForte@123'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _doc(comprador):
    return re.sub(r'\D', '', comprador.cpf)


@pytest.fixture
def vitima():
    return CompradorFactory(cpf=gerar_cpf_valido(), email='vitima@exemplo.com')


@pytest.fixture
def conta(vitima):
    """Conta do portal confirmada, com a senha SENHA."""
    u = UserFactory(username=f'comprador_{_doc(vitima)}', password=SENHA, email=vitima.email)
    AcessoComprador.objects.create(comprador=vitima, usuario=u, email_verificado=True)
    return u


def _entrar_no_portal(client, vitima):
    client.post('/portal/login/', {'documento': _doc(vitima), 'senha': SENHA})
    assert client.session.get('_auth_user_id')


# ---------------------------------------------------------------------------
# Conta do portal fora do login da equipe
# ---------------------------------------------------------------------------

class TestContaDoPortalNoLoginDaEquipe:
    def test_conta_pendente_nao_entra_pelo_login_da_equipe(self, client, vitima):
        doc = _doc(vitima)
        client.post('/portal/cadastro/', {
            'documento': doc, 'email': vitima.email,
            'senha': 'Invasor#2026x', 'confirmar_senha': 'Invasor#2026x'})
        acesso = AcessoComprador.objects.get(usuario__username=f'comprador_{doc}')
        assert acesso.email_verificado is False

        r = client.post('/accounts/login/', {'username': f'comprador_{doc}',
                                             'password': 'Invasor#2026x'})
        assert r.status_code == 200
        assert '_auth_user_id' not in client.session
        assert 'Portal do Comprador' in r.content.decode()

    def test_conta_confirmada_tambem_usa_o_login_do_portal(self, client, vitima, conta):
        r = client.post('/accounts/login/', {'username': conta.username, 'password': SENHA})
        assert r.status_code == 200
        assert '_auth_user_id' not in client.session

    def test_superusuario_com_conta_de_comprador_entra(self, client, vitima, conta):
        # D30: o superusuário é global (o modelo não deixa comprador ter acesso interno).
        conta.is_superuser = True
        conta.save(update_fields=['is_superuser'])
        r = client.post('/accounts/login/', {'username': conta.username, 'password': SENHA})
        assert r.status_code == 302
        assert client.session.get('_auth_user_id') == str(conta.pk)

    def test_sessao_de_conta_nao_confirmada_nao_ve_o_portal(self, client, vitima):
        u = UserFactory(username=f'comprador_{_doc(vitima)}', password=SENHA)
        AcessoComprador.objects.create(comprador=vitima, usuario=u, email_verificado=False)
        client.force_login(u)
        r = client.get('/portal/meus-dados/')
        assert r.status_code == 302
        assert vitima.email.encode() not in r.content
        r = client.get('/portal/api/boletos/')
        assert vitima.nome.encode() not in r.content


# ---------------------------------------------------------------------------
# Limite de tentativas no login da equipe
# ---------------------------------------------------------------------------

class TestLimiteLoginEquipe:
    def test_usuario_bloqueado_apos_10_falhas(self, client):
        UserFactory(username='gestor', password=SENHA)
        for i in range(10):
            client.post('/accounts/login/', {'username': 'gestor', 'password': f'x{i}'},
                        REMOTE_ADDR=f'10.0.0.{i}')
        r = client.post('/accounts/login/', {'username': 'gestor', 'password': SENHA},
                        REMOTE_ADDR='10.0.1.1')
        assert r.status_code == 200
        assert '_auth_user_id' not in client.session
        assert 'Muitas tentativas' in r.content.decode()

    def test_ip_bloqueado_apos_10_falhas(self, client):
        UserFactory(username='outro', password=SENHA)
        for i in range(10):
            client.post('/accounts/login/', {'username': f'u{i}', 'password': 'x'},
                        REMOTE_ADDR='10.9.9.9')
        r = client.post('/accounts/login/', {'username': 'outro', 'password': SENHA},
                        REMOTE_ADDR='10.9.9.9')
        assert '_auth_user_id' not in client.session
        assert 'Muitas tentativas' in r.content.decode()

    def test_login_certo_zera_as_falhas_do_usuario(self, client):
        UserFactory(username='gestor2', password=SENHA)
        for i in range(9):
            client.post('/accounts/login/', {'username': 'gestor2', 'password': f'x{i}'},
                        REMOTE_ADDR=f'10.1.0.{i}')
        r = client.post('/accounts/login/', {'username': 'gestor2', 'password': SENHA},
                        REMOTE_ADDR='10.1.1.1')
        assert r.status_code == 302
        client.logout()
        for i in range(9):
            client.post('/accounts/login/', {'username': 'gestor2', 'password': f'y{i}'},
                        REMOTE_ADDR=f'10.1.2.{i}')
        r = client.post('/accounts/login/', {'username': 'gestor2', 'password': SENHA},
                        REMOTE_ADDR='10.1.3.1')
        assert r.status_code == 302


# ---------------------------------------------------------------------------
# Telas da equipe de sair e trocar senha; regra de senha
# ---------------------------------------------------------------------------

class TestTelasDaEquipe:
    def test_get_em_accounts_logout_nao_derruba_o_comprador(self, client, vitima, conta):
        _entrar_no_portal(client, vitima)
        client.get('/accounts/logout/')
        assert client.session.get('_auth_user_id') == str(conta.pk)

    def test_comprador_nao_troca_a_senha_pela_tela_da_equipe(self, client, vitima, conta):
        _entrar_no_portal(client, vitima)
        client.post('/accounts/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': '12345678', 'confirmar_senha': '12345678'})
        conta.refresh_from_db()
        assert conta.check_password(SENHA)

    def test_equipe_nao_troca_para_senha_fraca(self, client):
        u = UserFactory(username='func', password=SENHA)
        AcessoUsuarioFactory(usuario=u)
        client.force_login(u)
        r = client.post('/accounts/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': '12345678', 'confirmar_senha': '12345678'})
        assert r.status_code == 200
        u.refresh_from_db()
        assert u.check_password(SENHA)

    def test_equipe_troca_para_senha_forte(self, client):
        u = UserFactory(username='func2', password=SENHA)
        AcessoUsuarioFactory(usuario=u)
        client.force_login(u)
        r = client.post('/accounts/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': 'Outra#Senha2026', 'confirmar_senha': 'Outra#Senha2026'})
        assert r.status_code == 302
        u.refresh_from_db()
        assert u.check_password('Outra#Senha2026')


# ---------------------------------------------------------------------------
# Senha atual com limite de tentativas no portal
# ---------------------------------------------------------------------------

class TestSenhaAtualComLimite:
    def test_alterar_senha_para_apos_5_erros(self, client, vitima, conta):
        _entrar_no_portal(client, vitima)
        for i in range(5):
            client.post('/portal/alterar-senha/', {
                'senha_atual': f'errada{i}', 'nova_senha': 'Nova#Senha2026',
                'confirmar_senha': 'Nova#Senha2026'})
        r = client.post('/portal/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': 'Nova#Senha2026',
            'confirmar_senha': 'Nova#Senha2026'}, follow=True)
        conta.refresh_from_db()
        assert conta.check_password(SENHA)
        assert 'Muitas tentativas' in r.content.decode()

    def test_alterar_senha_com_a_senha_certa(self, client, vitima, conta):
        _entrar_no_portal(client, vitima)
        client.post('/portal/alterar-senha/', {
            'senha_atual': SENHA, 'nova_senha': 'Nova#Senha2026',
            'confirmar_senha': 'Nova#Senha2026'})
        conta.refresh_from_db()
        assert conta.check_password('Nova#Senha2026')

    def test_troca_de_email_para_apos_5_erros(self, client, vitima, conta):
        from portal_comprador import seguranca
        for _ in range(5):
            assert not seguranca.conferir_senha_atual(conta, 'errada')
        assert seguranca.senha_atual_bloqueada(conta)
        assert not seguranca.conferir_senha_atual(conta, SENHA)


# ---------------------------------------------------------------------------
# no-store e next
# ---------------------------------------------------------------------------

class TestCacheENext:
    @pytest.mark.parametrize('caminho', ['/portal/', '/portal/meus-dados/',
                                         '/portal/api/resumo-financeiro/'])
    def test_paginas_logadas_sem_cache(self, client, vitima, conta, caminho):
        _entrar_no_portal(client, vitima)
        r = client.get(caminho)
        assert 'no-store' in r.get('Cache-Control', '')
        assert 'private' in r.get('Cache-Control', '')

    @pytest.mark.parametrize('proximo', [
        '/portal/../admin/', '/portal/%2e%2e/accounts/logout/', '/portal/./%2E%2E/core/',
    ])
    def test_next_com_segmento_de_ponto_vai_para_o_painel(self, client, vitima, conta, proximo):
        r = client.post('/portal/login/', {'documento': _doc(vitima), 'senha': SENHA,
                                           'next': proximo})
        assert r.status_code == 302
        assert r['Location'] == '/portal/'

    def test_next_valido_continua(self, client, vitima, conta):
        r = client.post('/portal/login/', {'documento': _doc(vitima), 'senha': SENHA,
                                           'next': '/portal/boletos/'})
        assert r['Location'] == '/portal/boletos/'


# ---------------------------------------------------------------------------
# APIs de parâmetros
# ---------------------------------------------------------------------------

@pytest.fixture
def parametros():
    ParametroSistema.objects.update_or_create(
        chave='SITE_URL', defaults={'valor': 'https://app.exemplo.com', 'grupo': 'aplicacao',
                                    'tipo': 'str'})
    ParametroSistema.objects.update_or_create(
        chave='EMAIL_HOST_PASSWORD', defaults={'valor': 'segredo-smtp', 'grupo': 'email',
                                               'tipo': 'secret'})
    ParametroSistema.objects.update_or_create(
        chave='TWILIO_AUTH_TOKEN', defaults={'valor': 'tok-123', 'grupo': 'twilio',
                                             'tipo': 'str'})


class TestApisDeParametros:
    def test_funcionario_comum_nao_le_nem_grava(self, client, parametros, vitima, conta):
        func = UserFactory(username='func', password=SENHA)
        AcessoUsuarioFactory(usuario=func)
        client.force_login(func)

        r = client.get('/api/parametros/exportar/')
        assert r.status_code == 403
        assert b'segredo-smtp' not in r.content

        r = client.post('/api/parametros/', data=json.dumps({
            'grupo': 'aplicacao', 'parametros': {'SITE_URL': 'https://evil.example'}}),
            content_type='application/json')
        assert r.status_code == 403
        site = ParametroSistema.objects.get(chave='SITE_URL')
        r = client.patch(f'/api/parametros/{site.pk}/', data=json.dumps({'valor': 'https://evil.example'}),
                         content_type='application/json')
        assert r.status_code == 403
        site.refresh_from_db()
        assert site.valor == 'https://app.exemplo.com'

        client.logout()
        cache.clear()
        mail.outbox.clear()
        client.post('/portal/esqueci-senha/', {'documento': _doc(vitima)})
        assert 'evil.example' not in mail.outbox[0].body

    def test_superusuario_exporta_sem_segredos(self, client, parametros):
        admin = UserFactory(username='raiz', password=SENHA, is_superuser=True, is_staff=True)
        client.force_login(admin)
        r = client.get('/api/parametros/exportar/')
        assert r.status_code == 200
        dados = {p['chave']: p['valor'] for p in json.loads(r.content)['parametros']}
        assert dados['SITE_URL'] == 'https://app.exemplo.com'
        assert dados['EMAIL_HOST_PASSWORD'] == '********'
        assert dados['TWILIO_AUTH_TOKEN'] == '********'
        assert b'segredo-smtp' not in r.content and b'tok-123' not in r.content

    def test_superusuario_grava(self, client, parametros):
        admin = UserFactory(username='raiz2', password=SENHA, is_superuser=True, is_staff=True)
        client.force_login(admin)
        r = client.post('/api/parametros/', data=json.dumps({
            'grupo': 'aplicacao', 'parametros': {'SITE_URL': 'https://novo.exemplo.com'}}),
            content_type='application/json')
        assert r.status_code == 200
        assert ParametroSistema.objects.get(chave='SITE_URL').valor == 'https://novo.exemplo.com'
