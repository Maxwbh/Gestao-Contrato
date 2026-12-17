"""
HU-26, RN-02 — % conciliado pela competência (mês de vencimento).

O indicador compara o valor liquidado até a data de corte com o valor total
dos títulos que vencem no mês. Recebimentos de outros meses e a carteira de
vencimentos futuros não entram no numerador nem no denominador.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from tests.fixtures.factories import ContratoFactory, ParcelaFactory, SuperUserFactory


def _primeiro_dia(d):
    return d.replace(day=1)


def _somar_meses(d, meses):
    m = d.month - 1 + meses
    return date(d.year + m // 12, m % 12 + 1, 1)


@pytest.fixture
def cliente(client, db):
    client.force_login(SuperUserFactory())
    return client


@pytest.fixture
def contrato(db):
    c = ContratoFactory()
    c.parcelas.all().delete()  # parcelas próprias de cada cenário
    return c


def _titulo(contrato, vencimento, valor, pago_em=None, **extra):
    from financeiro.models import StatusBoleto
    dados = dict(
        contrato=contrato, data_vencimento=vencimento,
        valor_original=Decimal(valor), valor_atual=Decimal(valor),
        status_boleto=StatusBoleto.GERADO,
    )
    if pago_em:
        dados.update(pago=True, data_pagamento=pago_em, valor_pago=Decimal(valor),
                     status_boleto=StatusBoleto.PAGO)
    dados.update(extra)
    return ParcelaFactory(**dados)


def _saude(cliente, contrato, mes, ano):
    r = cliente.get(reverse('financeiro:api_conciliacao_saude'), {
        'imobiliaria': contrato.imobiliaria_id, 'mes': mes, 'ano': ano,
    })
    assert r.status_code == 200
    return r.json()


@pytest.mark.django_db
class TestIndicadorCompetencia:

    def test_cenario_revisao_80_por_cento(self, cliente, contrato):
        """R$ 80 mil liquidados e R$ 20 mil em aberto na competência, mais
        R$ 400 mil futuros: o indicador do mês continua em 80%."""
        hoje = timezone.localdate()
        comp = _somar_meses(_primeiro_dia(hoje), -2)
        fim_comp = _somar_meses(comp, 1) - timedelta(days=1)

        for i in range(7):
            _titulo(contrato, comp + timedelta(days=i), '10000.00',
                    pago_em=comp + timedelta(days=i))
        # Antecipação: paga antes do mês de vencimento, conta como liquidada.
        _titulo(contrato, comp + timedelta(days=9), '10000.00',
                pago_em=comp - timedelta(days=5))
        # Em aberto na data de corte (uma nunca paga, outra paga depois do corte).
        _titulo(contrato, comp + timedelta(days=14), '10000.00')
        _titulo(contrato, comp + timedelta(days=19), '10000.00',
                pago_em=fim_comp + timedelta(days=3))
        # Vencimentos futuros, fora da competência.
        for k in range(1, 5):
            _titulo(contrato, _somar_meses(_primeiro_dia(hoje), k), '100000.00')

        data = _saude(cliente, contrato, comp.month, comp.year)

        assert data['pct_conciliado'] == 80
        assert data['sem_titulos'] is False
        assert data['competencia']['corte'] == fim_comp.isoformat()
        assert data['competencia']['total'] == 100000.0
        assert data['competencia']['liquidado'] == 80000.0
        assert data['competencia']['aberto'] == 20000.0
        assert data['pendente'] == 20000.0 and data['pendente_qtd'] == 2
        # A carteira atual continua visível à parte, sem afetar o indicador.
        assert data['carteira'] >= 400000.0

    def test_contrato_cancelado_fica_fora_boleto_cancelado_fica(self, cliente, contrato):
        """D32: boleto cancelado com parcela em aberto continua na competência."""
        from contratos.models import StatusContrato
        from financeiro.models import StatusBoleto
        hoje = timezone.localdate()
        comp = _somar_meses(_primeiro_dia(hoje), -1)

        _titulo(contrato, comp, '1000.00', pago_em=comp)
        _titulo(contrato, comp + timedelta(days=1), '1000.00')
        _titulo(contrato, comp + timedelta(days=2), '50000.00',
                status_boleto=StatusBoleto.CANCELADO)

        cancelado = ContratoFactory(imovel__imobiliaria=contrato.imobiliaria,
                                    status=StatusContrato.CANCELADO)
        cancelado.parcelas.all().delete()
        _titulo(cancelado, comp + timedelta(days=3), '70000.00')

        data = _saude(cliente, contrato, comp.month, comp.year)
        assert data['competencia']['total'] == 52000.0
        assert data['pct_conciliado'] == 2  # 1.000 ÷ 52.000

    def test_corte_no_mes_corrente_e_hoje(self, cliente, contrato):
        """No mês corrente o corte é hoje: pagamento futuro não existe ainda."""
        hoje = timezone.localdate()
        data = _saude(cliente, contrato, hoje.month, hoje.year)
        assert data['competencia']['corte'] == hoje.isoformat()

    def test_sem_titulos(self, cliente, contrato):
        hoje = timezone.localdate()
        comp = _somar_meses(_primeiro_dia(hoje), -6)
        _titulo(contrato, _somar_meses(comp, 1), '1000.00')  # outro mês

        data = _saude(cliente, contrato, comp.month, comp.year)
        assert data['sem_titulos'] is True
        assert data['pct_conciliado'] == 0

        r = cliente.get(reverse('financeiro:painel_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': comp.month, 'ano': comp.year,
        })
        # UX: "—" e a frase explícita, nunca "0%".
        assert 'Não há títulos nesta competência' in r.content.decode()
        assert r.context['indicadores_fechamento'][0]['valor'] == '—'

    def test_mes_invalido_responde_erro_claro(self, cliente, contrato):
        # D06: competência inválida é erro (400), nunca "sem filtro".
        r = cliente.get(reverse('financeiro:api_conciliacao_saude'),
                        {'mes': 13, 'ano': 2026})
        assert r.status_code == 400
        assert r.json()['sucesso'] is False
        assert 'Mês inválido' in r.json()['erro']


@pytest.mark.django_db
class TestAgingSemSobreposicao:

    def test_faixas_0_1_30_31_60_61(self, cliente, contrato):
        hoje = timezone.localdate()
        for dias in (0, 1, 30, 31, 60, 61):
            _titulo(contrato, hoje - timedelta(days=dias), '100.00')

        aging = _saude(cliente, contrato, hoje.month, hoje.year)['aging']
        assert aging['a_vencer']['qtd'] == 1   # vence hoje: sem atraso
        assert aging['d1_30']['qtd'] == 2      # 1 e 30
        assert aging['d31_60']['qtd'] == 2     # 31 e 60
        assert aging['d60_mais']['qtd'] == 1   # 61 inicia a última faixa
