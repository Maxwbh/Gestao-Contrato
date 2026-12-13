"""
HU-14 — recalcular_amortizacao (chamado ao criar/editar/excluir intermediária
com intermediarias_reduzem_pmt=True) não pode alterar parcela NORMAL já paga.
O saldo ainda não amortizado é redistribuído só pelas parcelas em aberto.
"""
from decimal import Decimal

import pytest

from financeiro.models import TipoParcela
from tests.fixtures.factories import ContratoFactory

pytestmark = pytest.mark.django_db


def _contrato():
    # valor_total 90.000, entrada 10.000 → financiado 80.000 em 12 parcelas, sem juros
    c = ContratoFactory(valor_total=Decimal('90000.00'), valor_entrada=Decimal('10000.00'))
    c.recalcular_amortizacao()
    return c


def _normais(c):
    return list(c.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by('numero_parcela'))


def test_sem_pagas_mantem_comportamento():
    c = _contrato()
    c.recalcular_amortizacao(base_pv=Decimal('70000.00'))
    total = sum(p.valor_atual for p in _normais(c))
    assert abs(total - Decimal('70000.00')) <= Decimal('0.12')


def test_parcela_paga_nao_muda_e_saldo_vai_para_as_abertas():
    c = _contrato()
    p1 = _normais(c)[0]
    valor_pago_original = p1.valor_original
    assert valor_pago_original == Decimal('6666.67')
    p1.pago = True
    p1.valor_pago = p1.valor_atual
    p1.save()

    # intermediária de 10.000 com reduzem_pmt → base 70.000
    c.recalcular_amortizacao(base_pv=Decimal('70000.00'))

    p1.refresh_from_db()
    assert p1.valor_original == valor_pago_original
    assert p1.valor_atual == valor_pago_original
    assert p1.amortizacao == valor_pago_original

    abertas = [p for p in _normais(c) if not p.pago]
    assert len(abertas) == 11
    total_amortizado = p1.amortizacao + sum(p.amortizacao for p in abertas)
    assert abs(total_amortizado - Decimal('70000.00')) <= Decimal('0.12')
    c.refresh_from_db()
    # PMT original do contrato é histórico quando já há parcela paga
    assert c.valor_parcela_original == valor_pago_original
