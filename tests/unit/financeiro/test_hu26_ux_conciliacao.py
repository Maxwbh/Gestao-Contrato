"""
HU-26 — Revisão de UX (entrega 2): tela de conciliação em três blocos.

- "Fechamento mensal", "Movimentação financeira" e "Carteira em aberto";
- cada indicador com data de corte, fórmula em texto e link para as parcelas
  de origem, cuja lista tem exatamente as linhas que geraram o número;
- "Tempo de atraso" com faixas explícitas e sem sobreposição;
- "sem títulos na competência" distinto de "0% liquidado".
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from tests.fixtures.factories import (
    ContratoFactory, HistoricoPagamentoFactory, ImobiliariaFactory,
    ParcelaFactory, SuperUserFactory,
)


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
    c.parcelas.all().delete()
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


def _painel(cliente, contrato, mes, ano, **extra):
    r = cliente.get(reverse('financeiro:painel_conciliacao_saude'), {
        'imobiliaria': contrato.imobiliaria_id, 'mes': mes, 'ano': ano, **extra,
    })
    assert r.status_code == 200
    return r


def _cenario_80(contrato):
    """R$ 80 mil liquidados e R$ 20 mil em aberto na competência, mais R$ 400
    mil de vencimentos futuros. Devolve a competência (1º dia do mês)."""
    hoje = timezone.localdate()
    comp = _somar_meses(hoje.replace(day=1), -2)
    for i in range(8):
        _titulo(contrato, comp + timedelta(days=i), '10000.00', pago_em=comp + timedelta(days=i))
    _titulo(contrato, comp + timedelta(days=14), '10000.00')
    _titulo(contrato, comp + timedelta(days=19), '10000.00')
    for k in range(1, 5):
        _titulo(contrato, _somar_meses(hoje.replace(day=1), k), '100000.00')
    return comp


@pytest.mark.django_db
class TestFechamentoMensal:

    def test_aceite_80_por_cento_com_400_mil_futuros(self, cliente, contrato):
        comp = _cenario_80(contrato)
        r = _painel(cliente, contrato, comp.month, comp.year)
        html = r.content.decode()

        pct = r.context['indicadores_fechamento'][0]
        assert pct['valor'] == '80%'
        assert pct['formula'] == (
            'Liquidado ÷ total da competência = R$ 80.000,00 ÷ R$ 100.000,00 = 80%')
        assert pct['formula'] in html
        fim = _somar_meses(comp, 1) - timedelta(days=1)
        assert pct['corte'] == f'Pagamentos até {fim:%d/%m/%Y}'
        aberto = r.context['indicadores_fechamento'][3]
        assert aberto['formula'] == (
            'Total da competência − liquidado = R$ 100.000,00 − R$ 80.000,00 = R$ 20.000,00')

    @pytest.mark.parametrize('lista,qtd,valor', [
        ('competencia', 10, Decimal('100000.00')),
        ('competencia_liquidados', 8, Decimal('80000.00')),
        ('competencia_em_aberto', 2, Decimal('20000.00')),
    ])
    def test_parcelas_de_origem_batem_com_o_indicador(self, cliente, contrato, lista, qtd, valor):
        comp = _cenario_80(contrato)
        r = _painel(cliente, contrato, comp.month, comp.year, lista=lista)
        linhas = r.context['origem_linhas']
        assert r.context['origem_total'] == len(linhas) == qtd
        assert sum(p.valor_atual for p in linhas) == valor
        # Os R$ 400 mil futuros não são parcelas de origem do fechamento.
        assert all((p.data_vencimento.year, p.data_vencimento.month) == (comp.year, comp.month)
                   for p in linhas)
        # Os links do fechamento apontam para essa lista.
        links = [i['link'] for i in r.context['indicadores_fechamento']]
        assert any(f'lista={lista}#' in link for link in links)

    def test_pago_depois_do_corte_aparece_em_aberto(self, cliente, contrato):
        hoje = timezone.localdate()
        comp = _somar_meses(hoje.replace(day=1), -2)
        fim = _somar_meses(comp, 1) - timedelta(days=1)
        _titulo(contrato, comp, '500.00', pago_em=fim + timedelta(days=2))
        r = _painel(cliente, contrato, comp.month, comp.year, lista='competencia_em_aberto')
        assert r.context['origem_total'] == 1
        assert r.context['origem_linhas'][0].liquidado_no_corte is False
        assert 'depois do corte' in r.content.decode()

    def test_zero_por_cento_e_diferente_de_sem_titulos(self, cliente, contrato):
        hoje = timezone.localdate()
        comp = _somar_meses(hoje.replace(day=1), -3)
        _titulo(contrato, comp + timedelta(days=4), '1000.00')   # nada pago

        r = _painel(cliente, contrato, comp.month, comp.year)
        pct = r.context['indicadores_fechamento'][0]
        assert pct['valor'] == '0%'
        assert 'Não há títulos nesta competência' not in r.content.decode()

        vazia = _somar_meses(comp, -2)
        r = _painel(cliente, contrato, vazia.month, vazia.year)
        pct = r.context['indicadores_fechamento'][0]
        assert pct['valor'] == '—'
        assert pct['detalhe'] == 'Não há títulos nesta competência'
        assert '0%' not in pct['formula'].replace('não é o mesmo que 0% liquidado', '')


@pytest.mark.django_db
class TestTresBlocos:

    def test_blocos_nota_e_vocabulario(self, cliente, contrato):
        hoje = timezone.localdate()
        html = _painel(cliente, contrato, hoje.month, hoje.year).content.decode()
        for titulo in ('Fechamento mensal', 'Movimentação financeira', 'Carteira em aberto',
                       'Tempo de atraso'):
            assert titulo in html
        assert 'Recebimentos do mês não são o mesmo que títulos da competência' in html
        assert 'Aging' not in html and 'aging' not in html.replace('aging-', '')

    def test_todo_indicador_tem_corte_formula_e_link(self, cliente, contrato):
        hoje = timezone.localdate()
        r = _painel(cliente, contrato, hoje.month, hoje.year)
        inds = (r.context['indicadores_fechamento'] + r.context['indicadores_carteira']
                + [r.context['indicador_recebido']])
        assert len(r.context['indicadores_carteira']) == 5   # D09
        for ind in inds:
            assert ind['corte'] and ind['formula'] and ind['link'], ind['titulo']
        html = r.content.decode()
        assert html.count('Data de corte') == len(inds)
        assert 'Ver parcelas de origem' in html

    def test_recebidos_incluem_outras_competencias(self, cliente, contrato):
        hoje = timezone.localdate()
        prox = _somar_meses(hoje.replace(day=1), 1)
        p = _titulo(contrato, prox.replace(day=10), '700.00', pago_em=hoje)
        HistoricoPagamentoFactory(parcela=p, data_pagamento=hoje, valor_pago=Decimal('700.00'))

        r = _painel(cliente, contrato, hoje.month, hoje.year, lista='recebidos')
        assert r.context['recebido_qtd'] == r.context['origem_total'] == 1
        assert r.context['origem_linhas'][0].outra_competencia is True
        assert 'Outra competência' in r.content.decode()
        # O pagamento antecipado não entra nos títulos da competência atual.
        assert r.context['competencia']['liquidado_valor'] == Decimal('0.00')


@pytest.mark.django_db
class TestCarteiraEmAberto:

    def test_links_da_carteira_batem_com_os_contadores(self, cliente, contrato):
        """Bug 45: cada indicador da carteira abre exatamente as suas linhas."""
        from contratos.models import PrestacaoIntermediaria
        from financeiro.models import StatusBoleto
        hoje = timezone.localdate()
        _titulo(contrato, hoje + timedelta(days=40), '100.00', status_boleto=StatusBoleto.NAO_GERADO)
        _titulo(contrato, hoje + timedelta(days=20), '200.00', status_boleto=StatusBoleto.REGISTRADO)
        _titulo(contrato, hoje - timedelta(days=5), '300.00', status_boleto=StatusBoleto.NAO_GERADO)
        _titulo(contrato, hoje - timedelta(days=50), '400.00', status_boleto=StatusBoleto.VENCIDO)
        PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=1, mes_vencimento=12,
            valor=Decimal('5000.00'))

        base = _painel(cliente, contrato, hoje.month, hoje.year).context
        esperado = {
            'a_vencer': base['carteira_a_vencer']['qtd'],
            'boletos_a_vencer': base['boletos_a_vencer']['qtd'],
            'vencidas': base['vencido_qtd'],
        }
        assert esperado == {'a_vencer': 3, 'boletos_a_vencer': 1, 'vencidas': 2}
        for faixa, qtd in esperado.items():
            r = _painel(cliente, contrato, hoje.month, hoje.year, faixa=faixa)
            assert len(r.context['pendencias']) == r.context['pendencias_total'] == qtd, faixa

    def test_faixas_0_1_30_31_60_61_cada_dia_em_uma_faixa(self, cliente, contrato):
        from financeiro.views import FAIXAS_ATRASO
        hoje = timezone.localdate()
        parcelas = {d: _titulo(contrato, hoje - timedelta(days=d), '100.00')
                    for d in (0, 1, 30, 31, 60, 61)}
        esperado = {0: 'a_vencer', 1: 'd1_30', 30: 'd1_30', 31: 'd31_60',
                    60: 'd31_60', 61: 'd60_mais'}

        onde = {d: [] for d in parcelas}
        for faixa in FAIXAS_ATRASO:
            r = _painel(cliente, contrato, hoje.month, hoje.year, faixa=faixa)
            assert r.context['aging'][faixa]['qtd'] == r.context['pendencias_total']
            pks = {p.pk for p in r.context['pendencias']}
            for d, p in parcelas.items():
                if p.pk in pks:
                    onde[d].append(faixa)
        assert onde == {d: [f] for d, f in esperado.items()}

        html = r.content.decode()
        for rotulo in ('A vencer (vence hoje ou depois)', '1 a 30 dias', '31 a 60 dias',
                       '61 dias ou mais'):
            assert rotulo in html

    def test_lista_de_origem_respeita_a_imobiliaria(self, contrato):
        from core.models import AcessoUsuario
        hoje = timezone.localdate()
        _titulo(contrato, hoje.replace(day=1), '900.00')
        minha = ImobiliariaFactory()
        u = get_user_model().objects.create_user('hu26_ux_comum', password='x')
        AcessoUsuario.objects.create(usuario=u, imobiliaria=minha,
                                     contabilidade=minha.contabilidade)
        c = Client()
        c.force_login(u)
        r = c.get(reverse('financeiro:painel_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
            'lista': 'competencia',
        })
        assert r.status_code == 200
        assert r.context['origem_total'] == 0
