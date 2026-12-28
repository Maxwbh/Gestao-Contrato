"""
Cobrança_API 3.1 — configuração por conta (no sistema, não no ambiente):
POST /credenciais no formato novo (provider "on", banco, ambiente,
credentials), ambiente por conta, inscrição dos eventos com segredo HMAC
cifrado por conta/tenant e o `ping` de teste aceito pelo receptor. Mocks.
"""
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse

from financeiro.services.boleto_api_client import BoletoApiClient

CLIENT = 'financeiro.services.boleto_api_client.BoletoApiClient'


def _resp(status, body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


@pytest.fixture
def conta_sicoob(db):
    from tests.fixtures.factories import ImobiliariaFactory, ContaBancariaFactory
    imob = ImobiliariaFactory()
    conta = ContaBancariaFactory(
        imobiliaria=imob, banco='756', ativo=True, provider='sicoob',
        tenant_id='imob-ficticia-sicoob',
        account_config={'numeroCliente': '1', 'codigoModalidade': '1'})
    conta.credenciais = {'client_id': 'id-ficticio', 'client_secret': 'x'}
    conta.save()
    return conta


@pytest.fixture
def su_client(client, django_user_model):
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    return client


class TestCriarCredenciais:
    def test_payload_novo(self):
        cli = BoletoApiClient()
        with patch.object(cli, '_request', return_value=_resp(
                200, {'token': 'bapi_1', 'ambiente': 'producao'})) as req:
            r = cli.criar_credenciais('t1', 'sicoob', {'client_id': 'a'}, ambiente='producao')
        body = req.call_args.kwargs['json']
        assert body == {'tenant_id': 't1', 'provider': 'on', 'banco': 'sicoob',
                        'ambiente': 'producao', 'credentials': {'client_id': 'a'}}
        assert r['sucesso'] and r['bapi_token'] == 'bapi_1' and r['ambiente'] == 'producao'

    def test_padrao_homologacao(self):
        cli = BoletoApiClient()
        with patch.object(cli, '_request', return_value=_resp(200, {'token': 'bapi_1'})) as req:
            cli.criar_credenciais('t1', 'c6', {})
        assert req.call_args.kwargs['json']['ambiente'] == 'homologacao'

    def test_ambiente_divergente_nao_guarda_token(self):
        cli = BoletoApiClient()
        with patch.object(cli, '_request', return_value=_resp(
                200, {'token': 'bapi_1', 'ambiente': 'homologacao'})):
            r = cli.criar_credenciais('t1', 'c6', {}, ambiente='producao')
        assert not r['sucesso'] and 'bapi_token' not in r


class TestOnboardingAmbiente:
    def test_onboard_usa_ambiente_da_conta(self, conta_sicoob):
        from financeiro.services.boleto_api_onboarding import onboard_conta
        conta_sicoob.boleto_api_ambiente = 'producao'
        conta_sicoob.save()
        cli = MagicMock()
        cli.criar_credenciais.return_value = {'sucesso': True, 'bapi_token': 'bapi_p',
                                              'ambiente': 'producao'}
        r = onboard_conta(conta_sicoob, client=cli)
        assert r['sucesso'] and r['ambiente'] == 'producao'
        assert cli.criar_credenciais.call_args.kwargs['ambiente'] == 'producao'
        conta_sicoob.refresh_from_db()
        assert conta_sicoob.bapi_token == 'bapi_p'


class TestInscreverEventos:
    def test_criacao_guarda_segredo_cifrado(self, conta_sicoob):
        from financeiro.services.boleto_api_onboarding import inscrever_eventos_conta
        conta_sicoob.set_bapi_token('bapi_t'); conta_sicoob.save()
        cli = MagicMock()
        cli.inscrever_eventos.return_value = {'sucesso': True, 'criada': True, 'secret': 'whsec_novo'}
        cli.testar_eventos.return_value = {'sucesso': True, 'status_code': 200, 'erro': ''}
        r = inscrever_eventos_conta(conta_sicoob, 'https://h/financeiro/webhooks/boleto-api/?tenant=t',
                                    client=cli)
        assert r['sucesso'] and r['teste']['sucesso']
        cli.rotacionar_segredo_eventos.assert_not_called()
        conta_sicoob.refresh_from_db()
        assert conta_sicoob.evento_secret == 'whsec_novo'
        assert 'whsec_novo' not in conta_sicoob.evento_secret_cifrado
        assert conta_sicoob.eventos_inscritos_em is not None

    def test_inscricao_existente_rotaciona(self, conta_sicoob):
        from financeiro.services.boleto_api_onboarding import inscrever_eventos_conta
        conta_sicoob.set_bapi_token('bapi_t'); conta_sicoob.save()
        cli = MagicMock()
        cli.inscrever_eventos.return_value = {'sucesso': True, 'criada': False, 'secret': ''}
        cli.rotacionar_segredo_eventos.return_value = {'sucesso': True, 'secret': 'whsec_rot'}
        cli.testar_eventos.return_value = {'sucesso': True}
        r = inscrever_eventos_conta(conta_sicoob, 'https://h/x', client=cli)
        assert r['sucesso']
        conta_sicoob.refresh_from_db()
        assert conta_sicoob.evento_secret == 'whsec_rot'

    def test_cliente_http_inscrever(self):
        cli = BoletoApiClient()
        with patch.object(cli, '_request', return_value=_resp(
                201, {'secret': 'whsec_a', 'tenant_id': 't'})) as req:
            r = cli.inscrever_eventos('t', 'https://h/x', 'bapi_t')
        assert r == {'sucesso': True, 'criada': True, 'secret': 'whsec_a'}
        assert req.call_args.args[:2] == ('PUT', '/config/webhook-eventos')
        assert req.call_args.kwargs['params'] == {'tenant_id': 't'}
        assert req.call_args.kwargs['json'] == {'url': 'https://h/x'}
        assert req.call_args.kwargs['headers'] == {'Authorization': 'Bearer bapi_t'}

    def test_cliente_http_troca_url_nao_devolve_mascarado(self):
        cli = BoletoApiClient()
        with patch.object(cli, '_request', return_value=_resp(200, {'secret': 'whsec_Ab…'})):
            r = cli.inscrever_eventos('t', 'https://h/x', 'bapi_t')
        assert r['secret'] == ''


def _assinado(client, payload, secret, tenant=None):
    body = json.dumps(payload, separators=(',', ':')).encode()
    sig = 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    url = reverse('financeiro:webhook_boleto_api') + (f'?tenant={tenant}' if tenant else '')
    return client.post(url, data=body, content_type='application/json', HTTP_X_SIGNATURE=sig)


class TestReceptorPorConta:
    def test_ping_com_segredo_da_conta(self, client, settings, conta_sicoob):
        settings.EVENT_WEBHOOK_SECRET = ''
        settings.DEBUG = False
        conta_sicoob.set_evento_secret('whsec_conta'); conta_sicoob.save()
        r = _assinado(client, {'event': 'ping', 'tenant_id': conta_sicoob.tenant_id,
                               'enviado_em': '2026-12-28T00:00:00Z'},
                      'whsec_conta', tenant=conta_sicoob.tenant_id)
        assert r.status_code == 200 and r.json()['event'] == 'ping'

    def test_segredo_de_outra_conta_recusado(self, client, settings, conta_sicoob):
        settings.EVENT_WEBHOOK_SECRET = ''
        settings.DEBUG = False
        conta_sicoob.set_evento_secret('whsec_conta'); conta_sicoob.save()
        r = _assinado(client, {'event': 'ping'}, 'whsec_outro', tenant=conta_sicoob.tenant_id)
        assert r.status_code == 401

    def test_sem_segredo_nenhum_503(self, client, settings, db):
        settings.EVENT_WEBHOOK_SECRET = ''
        settings.DEBUG = False
        r = _assinado(client, {'event': 'ping'}, 'qualquer', tenant='inexistente')
        assert r.status_code == 503

    def test_global_continua_valendo(self, client, settings, db):
        settings.EVENT_WEBHOOK_SECRET = 'global-s'
        r = _assinado(client, {'event': 'ping'}, 'global-s')
        assert r.status_code == 200


class TestViewsConta:
    def test_atualizar_ambiente_troca_token_e_nao_expoe_segredos(self, su_client, conta_sicoob):
        conta_sicoob.set_bapi_token('bapi_velho'); conta_sicoob.set_evento_secret('whsec_x')
        conta_sicoob.save()
        r = su_client.post(reverse('core:api_atualizar_conta', args=[conta_sicoob.pk]),
                              data=json.dumps({'provider': 'sicoob',
                                               'boleto_api_ambiente': 'producao'}),
                              content_type='application/json')
        assert r.status_code == 200, r.content
        conta_sicoob.refresh_from_db()
        assert conta_sicoob.boleto_api_ambiente == 'producao'
        assert conta_sicoob.bapi_token == ''
        g = su_client.get(reverse('core:api_obter_conta', args=[conta_sicoob.pk])).json()['conta']
        assert g['boleto_api_ambiente'] == 'producao'
        assert g['tem_evento_secret'] is True and g['tem_bapi_token'] is False
        texto = json.dumps(g)
        assert 'whsec_x' not in texto and 'id-ficticio' not in texto

    def test_recadastrar(self, su_client, conta_sicoob):
        with patch(f'{CLIENT}.criar_credenciais', return_value={
                'sucesso': True, 'bapi_token': 'bapi_n', 'ambiente': 'homologacao'}) as m:
            r = su_client.post(reverse('core:api_conta_boleto_api_recadastrar',
                                          args=[conta_sicoob.pk]))
        assert r.status_code == 200 and r.json()['status'] == 'success'
        assert 'bapi_n' not in r.content.decode()
        assert m.call_args.kwargs['ambiente'] == 'homologacao'
        conta_sicoob.refresh_from_db()
        assert conta_sicoob.bapi_token == 'bapi_n'

    def test_inscrever_eventos_url_https_com_tenant(self, su_client, settings, conta_sicoob):
        settings.DEBUG = False
        conta_sicoob.set_bapi_token('bapi_t'); conta_sicoob.save()
        with patch(f'{CLIENT}.inscrever_eventos', return_value={
                'sucesso': True, 'criada': True, 'secret': 'whsec_v'}) as m, \
             patch(f'{CLIENT}.testar_eventos', return_value={'sucesso': True}):
            r = su_client.post(reverse('core:api_conta_boleto_api_inscrever_eventos',
                                          args=[conta_sicoob.pk]))
        assert r.status_code == 200, r.content
        assert 'whsec_v' not in r.content.decode()
        url = m.call_args.args[1]
        assert url.startswith('https://')
        assert url.endswith('/financeiro/webhooks/boleto-api/?tenant=imob-ficticia-sicoob')

    def test_conta_offline_recusada(self, su_client, db):
        from tests.fixtures.factories import ContaBancariaFactory
        conta = ContaBancariaFactory(provider='pycobranca', ativo=True)
        r = su_client.post(reverse('core:api_conta_boleto_api_recadastrar', args=[conta.pk]))
        assert r.status_code == 400

    def test_sem_acesso_403(self, client, conta_sicoob, django_user_model):
        u = django_user_model.objects.create_user(username='semacesso', password='x')
        client.force_login(u)
        r = client.post(reverse('core:api_conta_boleto_api_recadastrar', args=[conta_sicoob.pk]))
        assert r.status_code == 403
