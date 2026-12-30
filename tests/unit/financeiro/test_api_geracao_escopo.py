"""
Isolamento entre imobiliárias nas APIs de geração de boletos por seleção
(`api_gerar_boletos_parcelas` e `api_gerar_boletos_lote`).

Os IDs chegam no corpo do POST, fora do alcance do middleware de isolamento
(que só olha os parâmetros da URL). Parcela ou contrato de outra imobiliária
é tratado como inexistente: nenhum boleto é emitido para ele.
"""
import json
from unittest.mock import patch

import pytest
from django.urls import reverse

from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)

GERAR = 'financeiro.models.Parcela.gerar_boleto'


@pytest.fixture
def cenario(db):
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a))
    contrato_b = ContratoFactory()
    assert contrato_b.imobiliaria_id != imob_a.pk
    parcela_b = ParcelaFactory(contrato=contrato_b, pago=False)
    return {'user': user, 'contrato_a': contrato_a, 'contrato_b': contrato_b,
            'parcela_b': parcela_b}


def _post(client, nome, corpo):
    return client.post(reverse(f'financeiro:{nome}'), data=json.dumps(corpo),
                       content_type='application/json')


@pytest.mark.django_db
class TestApiGeracaoEscopo:
    def test_parcela_de_outra_imobiliaria_nao_gera(self, client, cenario):
        client.force_login(cenario['user'])
        with patch(GERAR) as gerar:
            r = _post(client, 'api_gerar_boletos_parcelas',
                      {'parcela_ids': [cenario['parcela_b'].pk], 'force': True})
        gerar.assert_not_called()
        # Grupo C: parcela fora das imobiliárias editáveis do usuário → 403.
        assert r.status_code == 403
        assert r.json()['sucesso'] is False

    def test_contrato_de_outra_imobiliaria_nao_gera(self, client, cenario):
        client.force_login(cenario['user'])
        with patch(GERAR) as gerar:
            r = _post(client, 'api_gerar_boletos_lote',
                      {'contratos': [cenario['contrato_b'].pk], 'force': True})
        gerar.assert_not_called()
        # Grupo C: contrato fora das imobiliárias editáveis do usuário → 403.
        assert r.status_code == 403
        assert r.json()['sucesso'] is False

    def test_superuser_continua_vendo_todas(self, client, cenario):
        # D30: só o superusuário é global.
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        with patch(GERAR, return_value={'sucesso': True, 'nosso_numero': '1'}):
            r = _post(client, 'api_gerar_boletos_parcelas',
                      {'parcela_ids': [cenario['parcela_b'].pk], 'force': True})
        # A parcela é encontrada (o resultado depende da conta da fábrica).
        assert r.json()['detalhes'][0].get('erro') != 'Parcela não encontrada'
