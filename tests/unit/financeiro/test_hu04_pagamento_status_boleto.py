"""
HU-04 — pagamento manual de parcela com boleto emitido.

- CA-7: com boleto emitido, o registro de pagamento (formulário e AJAX) deixa
  a parcela com status_boleto = PAGO.
- O formulário grava parcela + HistoricoPagamento numa única transação: se o
  histórico falhar, a parcela não fica paga sem histórico.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse

from core.hashids_utils import encode_id
from financeiro.models import HistoricoPagamento, Parcela, StatusBoleto
from tests.fixtures.factories import ContratoFactory, ParcelaFactory, SuperUserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


def _parcela(**kw):
    return ParcelaFactory(contrato=ContratoFactory(), valor_atual=Decimal('100.00'), **kw)


def _dados(**kw):
    dados = {'valor_pago': '100,00', 'data_pagamento': date.today().isoformat(),
             'forma_pagamento': 'PIX'}
    dados.update(kw)
    return dados


class TestStatusBoletoNoPagamentoManual:

    def test_formulario_com_boleto_marca_status_pago(self, cliente):
        parcela = _parcela(status_boleto=StatusBoleto.GERADO, nosso_numero='12345')
        cliente.post(reverse('financeiro:registrar_pagamento', args=[encode_id(parcela.pk)]), _dados())

        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.status_boleto == StatusBoleto.PAGO
        assert parcela.valor_pago_boleto == Decimal('100.00')
        assert parcela.data_pagamento_boleto is not None
        assert HistoricoPagamento.objects.filter(parcela=parcela, origem_pagamento='MANUAL').count() == 1

    def test_ajax_com_boleto_marca_status_pago(self, cliente):
        parcela = _parcela(status_boleto=StatusBoleto.REGISTRADO, nosso_numero='999')
        resp = cliente.post(reverse('financeiro:pagar_parcela_ajax', args=[encode_id(parcela.pk)]),
                            {'valor_pago': '100.00', 'forma_pagamento': 'PIX'})

        assert resp.status_code == 200
        parcela.refresh_from_db()
        assert parcela.status_boleto == StatusBoleto.PAGO

    def test_formulario_sem_boleto_mantem_nao_gerado(self, cliente):
        parcela = _parcela()
        cliente.post(reverse('financeiro:registrar_pagamento', args=[encode_id(parcela.pk)]), _dados())

        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.status_boleto == StatusBoleto.NAO_GERADO

    def test_formulario_falha_no_historico_nao_deixa_parcela_paga(self, cliente):
        parcela = _parcela(status_boleto=StatusBoleto.GERADO, nosso_numero='12345')
        with patch.object(HistoricoPagamento.objects, 'create', side_effect=RuntimeError('falha')):
            resp = cliente.post(reverse('financeiro:registrar_pagamento', args=[encode_id(parcela.pk)]),
                                _dados())

        assert resp.status_code == 200  # formulário reexibido com a mensagem de erro
        parcela = Parcela.objects.get(pk=parcela.pk)
        assert parcela.pago is False
        assert parcela.status_boleto == StatusBoleto.GERADO
        assert not HistoricoPagamento.objects.filter(parcela=parcela).exists()
