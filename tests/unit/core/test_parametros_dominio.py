"""
Tela de parâmetros: só o valor é alterado, validado pelo domínio; senhas e
tokens ficam cifrados no banco e nunca voltam à tela nem à API.
"""
import json

import pytest
from django.test import Client
from django.urls import reverse

from core.models import ParametroSistema
from core.parametros import get_param, invalidar_cache
from tests.fixtures.factories import SuperUserFactory

pytestmark = pytest.mark.django_db

SEGREDO = 'token-ficticio-0000'


def _cliente(user):
    c = Client()
    c.force_login(user)
    return c


def _patch(user, param, corpo):
    url = reverse('core:api_parametro_atualizar', kwargs={'parametro_id': param.pk})
    return _cliente(user).patch(url, data=json.dumps(corpo), content_type='application/json', secure=True)


@pytest.fixture(autouse=True)
def _cache_limpo():
    invalidar_cache()
    yield
    invalidar_cache()


def test_segredo_fica_cifrado_e_e_lido_em_claro():
    p = ParametroSistema.objects.create(chave='TWILIO_AUTH_TOKEN', tipo='secret', grupo='twilio', valor=SEGREDO)
    p.refresh_from_db()
    assert p.valor != SEGREDO and p.valor.startswith('gAAAAA')
    assert p.get_valor_tipado() == SEGREDO
    assert get_param('TWILIO_AUTH_TOKEN') == SEGREDO


def test_segredo_nao_aparece_na_tela_nem_na_resposta():
    ParametroSistema.objects.create(chave='TWILIO_AUTH_TOKEN', tipo='secret', grupo='twilio', valor=SEGREDO)
    admin = SuperUserFactory()
    html = _cliente(admin).get(reverse('core:configuracoes_sistema'), secure=True).content.decode()
    assert SEGREDO not in html
    p = ParametroSistema.objects.get(chave='TWILIO_AUTH_TOKEN')
    assert p.valor not in html  # nem o texto cifrado
    assert 'Definido' in html
    r = _patch(admin, p, {'valor': 'outro-token-ficticio'})
    assert r.status_code == 200 and 'valor' not in r.json() and r.json()['definido'] is True
    assert get_param('TWILIO_AUTH_TOKEN') == 'outro-token-ficticio'


def test_segredo_vazio_e_recusado_e_apagar_e_explicito():
    p = ParametroSistema.objects.create(chave='TASK_TOKEN', tipo='secret', grupo='tarefa', valor=SEGREDO)
    admin = SuperUserFactory()
    assert _patch(admin, p, {'valor': ''}).status_code == 400
    assert get_param('TASK_TOKEN') == SEGREDO
    r = _patch(admin, p, {'apagar': True})
    assert r.status_code == 200 and r.json()['definido'] is False
    p.refresh_from_db()
    assert p.valor == ''


@pytest.mark.parametrize('tipo,opcoes,valor,ok,gravado', [
    ('int', [], '45', True, '45'),
    ('int', [], 'abc', False, None),
    ('int', [], '', False, None),
    ('bool', [], 'False', True, 'False'),
    ('bool', [], 'talvez', False, None),
    ('lista', [['1', 'Sim'], ['0', 'Não']], '1', True, '1'),
    ('lista', [['1', 'Sim'], ['0', 'Não']], '2', False, None),
])
def test_valor_validado_pelo_dominio(tipo, opcoes, valor, ok, gravado):
    p = ParametroSistema.objects.create(chave='PARAM_FICTICIO', tipo=tipo, opcoes=opcoes, valor='')
    r = _patch(SuperUserFactory(), p, {'valor': valor})
    assert (r.status_code == 200) is ok
    p.refresh_from_db()
    assert p.valor == (gravado if ok else '')


def test_api_nao_altera_nome_dominio_nem_grupo():
    p = ParametroSistema.objects.create(chave='PORTAL_NOME', valor='A', grupo='portal')
    _patch(SuperUserFactory(), p, {'valor': 'B', 'tipo': 'secret', 'grupo': 'email', 'chave': 'X'})
    p.refresh_from_db()
    assert (p.chave, p.tipo, p.grupo, p.valor) == ('PORTAL_NOME', 'str', 'portal', 'B')


def test_modo_de_teste_nao_e_editavel_pela_tela():
    """D01: TEST_* vêm só do ambiente; não aparecem nem aceitam alteração."""
    p = ParametroSistema.objects.create(chave='TEST_MODE', tipo='bool', grupo='teste', valor='True')
    admin = SuperUserFactory()
    html = _cliente(admin).get(reverse('core:configuracoes_sistema'), secure=True).content.decode()
    assert 'TEST_MODE' not in html
    assert _patch(admin, p, {'valor': 'False'}).status_code == 404


def test_quem_nao_e_superusuario_nao_altera(django_user_model):
    p = ParametroSistema.objects.create(chave='PORTAL_NOME', valor='A', grupo='portal')
    staff = django_user_model.objects.create_user('staff-ficticio', password='x', is_staff=True)
    assert _patch(staff, p, {'valor': 'B'}).status_code == 403
    p.refresh_from_db()
    assert p.valor == 'A'


def test_testar_twilio_sem_credenciais():
    r = _cliente(SuperUserFactory()).post(reverse('core:api_testar_twilio'), secure=True)
    assert r.status_code == 400 and r.json()['sucesso'] is False


def test_testar_twilio_consulta_a_conta_sem_enviar_sms(monkeypatch):
    ParametroSistema.objects.create(chave='TWILIO_ACCOUNT_SID', valor='AC' + '0' * 32, grupo='twilio')
    ParametroSistema.objects.create(chave='TWILIO_AUTH_TOKEN', tipo='secret', valor=SEGREDO, grupo='twilio')
    chamadas = {}

    class Conta:
        status = 'active'

    class Contas:
        def __call__(self, sid):
            chamadas['sid'] = sid
            return self

        def fetch(self):
            return Conta()

    class Cliente:
        def __init__(self, sid, token):
            chamadas['token'] = token
            self.api = type('A', (), {'v2010': type('V', (), {'accounts': Contas()})()})()
            self.messages = None  # nenhum envio

    import twilio.rest
    monkeypatch.setattr(twilio.rest, 'Client', Cliente)
    r = _cliente(SuperUserFactory()).post(reverse('core:api_testar_twilio'), secure=True)
    assert r.json()['sucesso'] is True
    assert chamadas == {'sid': 'AC' + '0' * 32, 'token': SEGREDO}
