"""
D41 — boleto protestado não pode ser pago pelo link público (`/b/<token>/`),
como já não podia pelo portal: a página mostra o aviso, sem linha digitável,
Pix nem PDF, e o download responde 404.
"""
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from financeiro.models import StatusBoleto, TipoParcela
from financeiro.services.boleto_publico import PROTESTADO, situacao_publica
from tests.fixtures.factories import (
    ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '33690.00009 00000.000000 00000.000000 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-protestado'
PDF = b'%PDF-1.4 boleto protestado'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _parcela(conta, status=StatusBoleto.PROTESTADO):
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria))
    p = contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by(
        'numero_parcela').first()
    p.data_vencimento = timezone.localdate() - timedelta(days=40)
    p.conta_bancaria = conta
    p.provider = conta.provider
    p.cobranca_id = 'cob-protesto'
    p.nosso_numero = '9191'
    p.status_boleto = status
    p.linha_digitavel = LINHA
    p.pix_copia_cola = PIX
    p.valor_boleto = p.valor_atual
    p.boleto_pdf_db = PDF
    p.save()
    return p


@pytest.fixture(params=['offline', 'registrada'])
def conta(request, db):
    imobiliaria = ImobiliariaFactory()
    if request.param == 'offline':
        return ContaBancariaFactory(imobiliaria=imobiliaria, principal=True,
                                    provider='pycobranca')
    return ContaBancariaApiFactory(imobiliaria=imobiliaria, banco='336', provider='c6',
                                   principal=True)


def test_situacao_publica_protestado_nao_pode_pagar(conta):
    situacao = situacao_publica(_parcela(conta))
    assert situacao['codigo'] == PROTESTADO
    assert situacao['pode_pagar'] is False


def test_pagina_mostra_aviso_sem_codigos(client, conta):
    p = _parcela(conta)
    resp = client.get(p.get_link_publico())
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'protestado e não deve ser pago por aqui' in html
    assert LINHA not in html
    assert PIX not in html
    assert 'download/' not in html


def test_download_responde_404(client, conta):
    p = _parcela(conta)
    resp = client.get(p.get_link_publico() + 'download/')
    assert resp.status_code == 404
    assert PDF not in resp.content


def test_boleto_vencido_nao_protestado_continua_pagavel(client, conta):
    p = _parcela(conta, status=StatusBoleto.VENCIDO)
    assert situacao_publica(p)['pode_pagar'] is True
    resp = client.get(p.get_link_publico())
    assert LINHA in resp.content.decode()
