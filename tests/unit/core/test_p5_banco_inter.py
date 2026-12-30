"""
P5 — Banco Inter (077) só On-line: o motor offline (pyCobrança) não emite boleto
do Inter. Esquema de account_config sem parâmetro obrigatório, tela coerente,
relatório --verificar e dados de teste com --banco 077. Dados fictícios.
"""
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.template.loader import get_template

from core.models import (
    ACCOUNT_CONFIG_SCHEMA, BANCOS_SO_ONLINE, PROVIDERS_POR_BANCO, ContaBancaria,
    ProviderBoleto, provider_online_do_banco,
)
from financeiro.services.bancos import BANCOS_SUPORTADOS, validar_banco_offline


@pytest.fixture
def imob(db):
    from tests.fixtures.factories import ImobiliariaFactory
    return ImobiliariaFactory()


def _conta(imob, **kw):
    base = dict(imobiliaria=imob, descricao='Conta fictícia', agencia='0001',
                conta='1234567-8', ativo=True)
    base.update(kw)
    return ContaBancaria.objects.create(**base)


# ── Regra ───────────────────────────────────────────────────────────────────

def test_inter_so_online_e_coerente_com_o_motor():
    assert PROVIDERS_POR_BANCO['077'] == {ProviderBoleto.INTER}
    assert '077' in BANCOS_SO_ONLINE
    assert provider_online_do_banco('077') == 'inter'
    # Todo banco "só On-line" está fora do motor offline, e vice-versa nos 3 bancos on-line.
    for banco in BANCOS_SO_ONLINE:
        assert banco not in BANCOS_SUPORTADOS
    for banco, provs in PROVIDERS_POR_BANCO.items():
        if banco in BANCOS_SUPORTADOS:
            assert ProviderBoleto.PYCOBRANCA in provs


def test_esquema_inter_sem_obrigatorias():
    assert ACCOUNT_CONFIG_SCHEMA[ProviderBoleto.INTER] == {
        'obrigatorias': [], 'opcionais': ['chave_pix']}


def test_conta_inter_online_valida_e_sem_parametro_faltando(imob):
    c = _conta(imob, banco='077', modo_cobranca='online')
    assert c.provider == 'inter'
    c.full_clean()
    assert c.account_config_faltando() == []


def test_conta_inter_offline_recusada_no_clean(imob):
    c = ContaBancaria(imobiliaria=imob, descricao='x', banco='077', agencia='0001',
                      conta='1234567-8', provider='pycobranca', modo_cobranca='offline')
    with pytest.raises(ValidationError) as e:
        c.clean()
    assert 'provider' in e.value.message_dict
    assert validar_banco_offline('077', 'pycobranca')


def test_api_recusa_conta_inter_offline(imob, client, django_user_model):
    import json
    from django.urls import reverse
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    r = client.post(reverse('core:api_criar_conta'), data=json.dumps({
        'imobiliaria_id': imob.pk, 'banco': '077', 'descricao': 'Inter fictícia',
        'agencia': '0001', 'conta': '1234567-8', 'modo_cobranca': 'offline',
    }), content_type='application/json')
    assert r.status_code == 400
    assert not ContaBancaria.objects.filter(imobiliaria=imob, banco='077').exists()


# ── Relatório --verificar ───────────────────────────────────────────────────

def test_verificar_aponta_conta_inter_offline_sem_gravar(imob):
    c = _conta(imob, banco='077', modo_cobranca='online')
    # Como estaria uma conta antiga, gravada antes da regra (sem passar pelo save()).
    ContaBancaria.objects.filter(pk=c.pk).update(provider='pycobranca', modo_cobranca='offline')
    out = StringIO()
    call_command('contas_em_revisao', '--verificar', stdout=out)
    texto = out.getvalue()
    assert 'Contas incoerentes ainda não sinalizadas: 1' in texto
    assert f'conta id={c.pk}' in texto
    assert 'não emite boleto do banco 077' in texto
    c.refresh_from_db()
    assert c.provider == 'pycobranca' and not c.revisao_pendente  # só aponta


def test_verificar_nao_aponta_contas_coerentes(imob):
    _conta(imob, banco='077', modo_cobranca='online')
    _conta(imob, banco='001', convenio='1234567', carteira='18')
    out = StringIO()
    call_command('contas_em_revisao', '--verificar', stdout=out)
    assert 'Contas incoerentes ainda não sinalizadas: 0' in out.getvalue()


# ── Tela ────────────────────────────────────────────────────────────────────

def test_formulario_inter_so_online_e_valida_credenciais():
    src = get_template('core/imobiliaria_form.html').template.source
    assert "const BANCOS_SO_ONLINE = ['077'];" in src
    assert list(BANCOS_SO_ONLINE) == ['077']  # o JS acompanha o modelo
    assert 'id="provider_so_online"' in src
    assert 'data-provider="inter"' in src
    # Inter entra na validação dos provedores on-line (credenciais), não na do CNAB.
    assert "prov === 'c6' || prov === 'sicoob' || prov === 'inter'" in src
    assert 'inter: [] }[prov]' in src


# ── Dados de teste ──────────────────────────────────────────────────────────

def test_gerar_dados_teste_aceita_077():
    from core.management.commands.gerar_dados_teste import Command
    parser = Command().create_parser('manage.py', 'gerar_dados_teste')
    assert parser.parse_args(['--banco', '077']).banco == '077'


def test_conta_inter_de_teste_so_com_banco_077(imob):
    from core.management.commands.gerar_dados_teste import Command
    cmd = Command(stdout=StringIO())
    cmd.banco_unico = None
    cmd.criar_contas_bancarias([imob])
    assert not ContaBancaria.objects.filter(imobiliaria=imob, banco='077').exists()

    cmd.banco_unico = '077'
    cmd.criar_contas_bancarias([imob], so_bancos={'077'})
    inter = ContaBancaria.objects.get(imobiliaria=imob, banco='077')
    assert inter.provider == 'inter' and inter.modo_cobranca == 'online'
    assert inter.boleto_api_ambiente == 'homologacao'
    assert inter.principal
    inter.full_clean()


def test_endpoint_boletos_teste_aceita_077(client, django_user_model, monkeypatch, settings):
    import json
    from django.urls import reverse
    import threading
    import core.views as v
    chamadas = []
    monkeypatch.setattr(v, '_bloqueia_dados_teste', lambda r: None)

    class _SemThread:
        def __init__(self, *a, **kw):
            self.daemon = True

        def start(self):
            chamadas.append(1)
    monkeypatch.setattr(threading, 'Thread', _SemThread)
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    url = reverse('core:gerar_boletos_teste')
    r = client.post(url, data=json.dumps({'banco': '077'}), content_type='application/json')
    assert r.status_code == 202, r.content
    assert chamadas == [1]
    r = client.post(url, data=json.dumps({'banco': '999'}), content_type='application/json')
    assert r.status_code == 400


def test_lista_de_bancos_do_cadastro_inclui_inter(client, django_user_model, monkeypatch):
    """O seletor de banco vem do motor offline; o Inter entra como banco só On-line."""
    from django.urls import reverse
    import financeiro.services.bancos as b
    monkeypatch.setattr(b, 'descobrir_bancos_fallback', lambda url=None: [
        {'codigo': '001', 'nome': 'Banco do Brasil', 'layouts_cnab': ['CNAB_400']}])
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    bancos = client.get(reverse('core:api_listar_bancos')).json()['bancos']
    inter = [x for x in bancos if x['codigo'] == '077']
    assert len(inter) == 1
    assert inter[0]['nome'] == 'Banco Inter' and inter[0]['so_online'] is True
    assert inter[0]['layouts_cnab'] == []
