"""
Provedor da conta = Off-line / On-line (modo_cobranca); o banco é o campo
`banco`. O provider interno (c6/sicoob/inter/pycobranca) é derivado.
Dados fictícios.
"""
import importlib
import json

import pytest
from django.urls import reverse

from core.models import ContaBancaria, ModoCobranca, provider_online_do_banco


@pytest.fixture
def imob(db):
    from tests.fixtures.factories import ImobiliariaFactory
    return ImobiliariaFactory()


@pytest.fixture
def su_client(client, django_user_model):
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    return client


def _conta(imob, **kw):
    base = dict(imobiliaria=imob, descricao='Conta fictícia', agencia='3073-0',
                conta='12345-6', ativo=True)
    base.update(kw)
    return ContaBancaria.objects.create(**base)


class TestDerivacao:
    def test_provider_online_do_banco(self):
        assert provider_online_do_banco('336') == 'c6'
        assert provider_online_do_banco('756') == 'sicoob'
        assert provider_online_do_banco('077') == 'inter'
        assert provider_online_do_banco('001') == ''

    def test_padrao_offline(self, imob):
        c = _conta(imob, banco='756')
        assert c.modo_cobranca == 'offline' and c.provider == 'pycobranca'

    def test_online_deriva_do_banco(self, imob):
        c = _conta(imob, banco='756', modo_cobranca='online')
        assert c.provider == 'sicoob'
        assert c.tenant_id == f'imob{imob.pk}-sicoob'

    def test_online_em_banco_sem_online_vira_offline(self, imob):
        c = _conta(imob, banco='001', modo_cobranca='online')
        assert c.modo_cobranca == 'offline' and c.provider == 'pycobranca'

    def test_provider_legado_marca_online(self, imob):
        c = _conta(imob, banco='336', provider='c6')
        assert c.modo_cobranca == 'online'

    def test_definir_modo_offline(self, imob):
        c = _conta(imob, banco='336', modo_cobranca='online')
        c.definir_modo('offline'); c.save()
        c.refresh_from_db()
        assert c.modo_cobranca == 'offline' and c.provider == 'pycobranca'

    def test_update_fields_grava_modo(self, imob):
        c = _conta(imob, banco='756')
        c.provider = 'sicoob'
        c.save(update_fields=['provider'])
        c.refresh_from_db()
        assert c.modo_cobranca == 'online'


class TestMigracao:
    def test_preenche_modo_sem_trocar_banco(self, imob):
        """D03: a 0046 nunca altera o banco; a incoerente fica para a 0050."""
        from django.apps import apps
        mig = importlib.import_module('core.migrations.0046_conta_modo_cobranca')
        a = _conta(imob, banco='756', modo_cobranca='online')
        b = _conta(imob, banco='237')
        c = _conta(imob, banco='336', modo_cobranca='online')
        # gravadas sem passar pelo save()
        ContaBancaria.objects.filter(pk=a.pk).update(banco='001', provider='c6', modo_cobranca='offline')
        ContaBancaria.objects.filter(pk=b.pk).update(provider='brcobranca', modo_cobranca='online')
        ContaBancaria.objects.filter(pk=c.pk).update(modo_cobranca='offline')
        mig.preencher_modo(apps, None)
        a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db()
        assert (a.banco, a.provider) == ('001', 'c6')   # banco preservado
        assert (b.banco, b.provider, b.modo_cobranca) == ('237', 'pycobranca', 'offline')
        assert (c.banco, c.provider, c.modo_cobranca) == ('336', 'c6', 'online')


class TestApi:
    def _payload(self, imob, **kw):
        d = {'imobiliaria_id': imob.pk, 'banco': '756', 'descricao': 'Sicoob fictícia',
             'agencia': '3073', 'conta': '12345-6', 'convenio': '1234567', 'carteira': '1',
             'layout_cnab': 'CNAB_240'}
        d.update(kw)
        return json.dumps(d)

    def test_criar_online(self, su_client, imob):
        r = su_client.post(reverse('core:api_criar_conta'),
                           data=self._payload(imob, modo_cobranca='online',
                                              account_config={'numeroCliente': '1', 'codigoModalidade': '1'}),
                           content_type='application/json')
        assert r.status_code == 200, r.content
        c = ContaBancaria.objects.get(pk=r.json()['conta_id'])
        assert (c.modo_cobranca, c.provider) == ('online', 'sicoob')

    def test_criar_online_em_banco_sem_online_recusa(self, su_client, imob):
        r = su_client.post(reverse('core:api_criar_conta'),
                           data=self._payload(imob, banco='001', modo_cobranca='online'),
                           content_type='application/json')
        assert r.status_code == 400
        assert 'on-line' in r.json()['message']

    def test_provider_de_outro_banco_recusa(self, su_client, imob):
        r = su_client.post(reverse('core:api_criar_conta'),
                           data=self._payload(imob, banco='001', provider='c6'),
                           content_type='application/json')
        assert r.status_code == 400

    def test_atualizar_para_offline(self, su_client, imob):
        c = _conta(imob, banco='756', modo_cobranca='online')
        r = su_client.post(reverse('core:api_atualizar_conta', args=[c.pk]),
                           data=json.dumps({'modo_cobranca': 'offline'}),
                           content_type='application/json')
        assert r.status_code == 200, r.content
        c.refresh_from_db()
        assert (c.modo_cobranca, c.provider) == ('offline', 'pycobranca')
        g = su_client.get(reverse('core:api_obter_conta', args=[c.pk])).json()['conta']
        assert g['modo_cobranca'] == 'offline'


def test_tabela_da_tela_igual_ao_modelo():
    """A tela repete o mapa banco → provedor on-line; tem de bater com o modelo."""
    from pathlib import Path
    from django.conf import settings
    from core.models import PROVIDERS_POR_BANCO
    html = (Path(settings.BASE_DIR) / 'templates/core/imobiliaria_form.html').read_text()
    for banco in PROVIDERS_POR_BANCO:
        assert f"'{banco}': '{provider_online_do_banco(banco)}'" in html
