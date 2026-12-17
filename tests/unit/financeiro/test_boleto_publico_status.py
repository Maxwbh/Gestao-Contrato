"""
HU-13 — o download público (/b/<token>/download/) não serve o PDF de boleto
pago ou cancelado: o link antigo não pode levar a um pagamento indevido.

D33: o link inválido (pago, cancelado, contrato cancelado, fora do prazo ou
inexistente) responde sempre igual (404), sem dizer o motivo.
"""
import uuid

import pytest

from financeiro.models import StatusBoleto, StatusCobranca
from tests.fixtures.factories import ContratoFactory

pytestmark = pytest.mark.django_db

PDF = b'%PDF-1.4 boleto'


@pytest.fixture
def parcela():
    p = ContratoFactory().parcelas.order_by('numero_parcela').first()
    p.nosso_numero = '00001'
    p.status_boleto = StatusBoleto.GERADO
    p.boleto_pdf_db = PDF
    p.save()
    return p


def _url(p):
    return f'/b/{p.token_publico}/download/'


def _igual_a_inexistente(client, resp):
    assert resp.status_code == 404
    assert resp['Content-Type'] != 'application/pdf'
    assert resp.content == client.get(f'/b/{uuid.uuid4()}/download/').content


def test_boleto_ativo_continua_servindo_pdf(client, parcela):
    resp = client.get(_url(parcela))
    assert resp.status_code == 200
    assert resp['Content-Type'] == 'application/pdf'


def test_boleto_cancelado_nao_serve_pdf(client, parcela):
    parcela.status_boleto = StatusBoleto.CANCELADO
    parcela.save()
    _igual_a_inexistente(client, client.get(_url(parcela)))


def test_cobranca_baixada_no_gateway_nao_serve_pdf(client, parcela):
    parcela.status_cobranca = StatusCobranca.BAIXADA
    parcela.save()
    _igual_a_inexistente(client, client.get(_url(parcela)))


def test_parcela_paga_nao_serve_pdf(client, parcela):
    parcela.pago = True
    parcela.valor_pago = parcela.valor_atual
    parcela.status_boleto = StatusBoleto.PAGO
    parcela.save()
    _igual_a_inexistente(client, client.get(_url(parcela)))
