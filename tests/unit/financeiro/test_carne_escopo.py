"""
Isolamento entre imobiliárias nas telas de carnê (HU-07).

Contrato de outra imobiliária é recusado (403 do middleware de isolamento
ou 404 da própria view) em `gerar_carne` e
`download_carne_pdf`, sem gerar nem listar nada dele.
"""
import json

import pytest
from django.urls import reverse

from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a))
    contrato_b = ContratoFactory()
    assert contrato_b.imobiliaria_id != imob_a.pk
    parcela_b = ParcelaFactory(contrato=contrato_b)
    return {'user': user, 'contrato_a': contrato_a, 'contrato_b': contrato_b, 'parcela_b': parcela_b}


@pytest.mark.django_db
class TestCarneEscopo:
    def test_download_carne_get_outra_imobiliaria_404(self, client, cenario):
        client.force_login(cenario['user'])
        url = reverse('financeiro:download_carne_pdf', args=[cenario['contrato_b'].pk])
        assert client.get(url).status_code in (403, 404)

    def test_download_carne_post_outra_imobiliaria_404(self, client, cenario):
        client.force_login(cenario['user'])
        url = reverse('financeiro:download_carne_pdf', args=[cenario['contrato_b'].pk])
        resp = client.post(url, data=json.dumps({'parcela_ids': [cenario['parcela_b'].pk]}),
                           content_type='application/json')
        assert resp.status_code in (403, 404)

    def test_gerar_carne_outra_imobiliaria_404(self, client, cenario):
        client.force_login(cenario['user'])
        url = reverse('financeiro:gerar_carne', args=[cenario['contrato_b'].pk])
        resp = client.post(url, data=json.dumps({'parcela_ids': [cenario['parcela_b'].pk]}),
                           content_type='application/json')
        assert resp.status_code in (403, 404)
        cenario['parcela_b'].refresh_from_db()
        assert not cenario['parcela_b'].nosso_numero

    def test_download_carne_propria_imobiliaria_nao_404(self, client, cenario):
        client.force_login(cenario['user'])
        url = reverse('financeiro:download_carne_pdf', args=[cenario['contrato_a'].pk])
        assert client.get(url).status_code != 404

    def test_staff_acessa_qualquer_contrato(self, client, cenario):
        client.force_login(UserFactory(is_staff=True))
        url = reverse('financeiro:download_carne_pdf', args=[cenario['contrato_b'].pk])
        assert client.get(url).status_code != 404
