"""
Isolamento entre imobiliárias no painel por imobiliária e no cálculo de encargos.

- `dashboard_imobiliaria` só abre para imobiliária acessível ao usuário.
- `api_calcular_encargos` só calcula para parcela de contrato do usuário.
- O superusuário continua vendo tudo (D30).
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse

from core.hashids_utils import encode_id
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImovelFactory, ParcelaFactory, UserFactory,
)


@pytest.fixture
def cenario(db):
    cache.clear()
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a))
    contrato_b = ContratoFactory()
    assert contrato_b.imobiliaria_id != imob_a.pk
    venc = date.today() - timedelta(days=5)
    parcela_a = ParcelaFactory(contrato=contrato_a, data_vencimento=venc, valor_atual=Decimal('100'))
    parcela_b = ParcelaFactory(contrato=contrato_b, data_vencimento=venc, valor_atual=Decimal('200'))
    return {
        'user': user, 'imob_a': imob_a, 'imob_b': contrato_b.imobiliaria,
        'parcela_a': parcela_a, 'parcela_b': parcela_b,
    }


def _encargos(parcela):
    return reverse('financeiro:api_calcular_encargos', args=[encode_id(parcela.pk)])


def _painel(imob):
    return reverse('financeiro:dashboard_imobiliaria', args=[imob.pk])


@pytest.mark.django_db
class TestPainelPorImobiliaria:
    def test_propria_imobiliaria_abre(self, client, cenario):
        client.force_login(cenario['user'])
        assert client.get(_painel(cenario['imob_a'])).status_code == 200

    def test_outra_imobiliaria_nao_abre(self, client, cenario):
        client.force_login(cenario['user'])
        assert client.get(_painel(cenario['imob_b'])).status_code in (403, 404)

    def test_superusuario_abre_qualquer(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        assert client.get(_painel(cenario['imob_b'])).status_code == 200


@pytest.mark.django_db
class TestCalcularEncargos:
    def test_parcela_propria(self, client, cenario):
        client.force_login(cenario['user'])
        resp = client.get(_encargos(cenario['parcela_a']))
        assert resp.status_code == 200
        assert resp.json()['valor_atual'] == 100.0

    def test_parcela_de_outra_imobiliaria(self, client, cenario):
        client.force_login(cenario['user'])
        resp = client.get(_encargos(cenario['parcela_b']))
        assert resp.status_code in (403, 404)
        assert b'200' not in resp.content

    def test_superusuario(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        assert client.get(_encargos(cenario['parcela_b'])).status_code == 200
