"""
HU-14 / D15 — o recálculo da amortização (intermediárias com
intermediarias_reduzem_pmt) preserva os reajustes já aplicados.

Tabela da D15:
- paga: intocada;
- parcialmente paga (pago=False com valor_pago > 0): preservada;
- reajustada e em aberto: recalculada sobre o novo saldo mantendo o fator dos
  ciclos aplicados, sem criar Reajuste nem aplicar o índice de novo;
- em aberto sem reajuste: recalculada conforme o contrato;
- com boleto registrado: recalculada e listada para atualização bancária,
  sem mexer no boleto;
- boleto cancelado (não há parcela cancelada no modelo): desconsiderado na
  atualização bancária.
Mais: prévia sem gravar e recálculo idempotente.
"""
import json
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse

from contratos.models import PrestacaoIntermediaria, TabelaJurosContrato, TipoAmortizacao
from core.hashids_utils import encode_id
from financeiro.models import Reajuste, StatusBoleto, StatusCobranca, TipoParcela
from tests.fixtures.factories import ContratoFactory, ImovelFactory, SuperUserFactory

pytestmark = pytest.mark.django_db

D = Decimal


def _contrato(**kw):
    # valor_total 100.000, entrada 10.000 → financiado 90.000 em 12 parcelas de
    # 7.500 (sem juros); ciclo de reajuste de 6 meses → ciclo 2 = parcelas 7–12
    kw.setdefault('prazo_reajuste_meses', 6)
    c = ContratoFactory(**kw)
    c.recalcular_amortizacao()
    return c


def _normais(c):
    return {p.numero_parcela: p for p in c.parcelas.filter(tipo_parcela=TipoParcela.NORMAL)}


def _pagar(c, *numeros):
    for p in c.parcelas.filter(numero_parcela__in=numeros):
        p.pago = True
        p.valor_pago = p.valor_atual
        p.save()


def _reajustar(c, percentual='10', ciclo=2, inicial=7):
    r = Reajuste.objects.create(
        contrato=c, indice_tipo='IPCA', percentual=D(percentual),
        parcela_inicial=inicial, parcela_final=c.numero_parcelas, ciclo=ciclo,
    )
    resultado = r.aplicar_reajuste()
    assert resultado['sucesso']
    return r


def _estado(c):
    return {
        n: (p.valor_original, p.valor_atual, p.amortizacao, p.juros_embutido)
        for n, p in _normais(c).items()
    }


# ── Paga ────────────────────────────────────────────────────────────────────

def test_paga_fica_intocada_mesmo_reajustada():
    c = _contrato()
    _reajustar(c)
    _pagar(c, 7)
    antes = _normais(c)[7]

    c.recalcular_amortizacao(base_pv=D('84000.00'))

    p7 = _normais(c)[7]
    assert (p7.valor_original, p7.valor_atual, p7.amortizacao) == (
        antes.valor_original, antes.valor_atual, antes.amortizacao)
    assert p7.valor_atual == D('8250.00')


# ── Parcialmente paga ───────────────────────────────────────────────────────

def test_parcialmente_paga_e_preservada_e_sai_do_saldo():
    c = _contrato()
    p4 = _normais(c)[4]
    p4.valor_pago = D('1000.00')  # sem pago=True: pagamento parcial
    p4.save()

    previa = c.recalcular_amortizacao(base_pv=D('84000.00'))

    normais = _normais(c)
    assert normais[4].valor_atual == D('7500.00')
    assert normais[4].valor_pago == D('1000.00')
    situacao = {x['numero_parcela']: x['situacao'] for x in previa['parcelas']}
    assert situacao[4] == 'PARCIALMENTE_PAGA'
    # Os 84.000 − 7.500 da parcial vão para as outras 11
    outras = [p for n, p in normais.items() if n != 4]
    assert abs(sum(p.amortizacao for p in outras) - D('76500.00')) <= D('0.12')


# ── Reajustada e em aberto ──────────────────────────────────────────────────

def test_reajustada_em_aberto_mantem_fator_do_ciclo():
    c = _contrato()
    _pagar(c, 1, 2, 3, 4, 5, 6)
    reajuste = _reajustar(c)  # 7–12: 7.500 → 8.250
    assert _normais(c)[7].valor_atual == D('8250.00')

    # intermediária de 6.000 → base 84.000; pagas amortizaram 45.000;
    # sobram 39.000 em 6 parcelas = 6.500 na base, × 1,10 = 7.150
    c.recalcular_amortizacao(base_pv=D('84000.00'))

    normais = _normais(c)
    for n in range(7, 12):
        assert normais[n].valor_original == D('6500.00')
        assert normais[n].valor_atual == D('7150.00')
    # o histórico de reajustes não muda e nenhum Reajuste é criado
    assert c.reajustes.count() == 1
    reajuste.refresh_from_db()
    assert reajuste.percentual == D('10.0000') and reajuste.aplicado


def test_reajustada_nao_volta_para_taxa_do_ciclo_1():
    """Regressão do bug 12: antes, as reajustadas voltavam ao valor sem reajuste."""
    c = _contrato()
    _reajustar(c)
    c.recalcular_amortizacao(base_pv=D('90000.00'))
    normais = _normais(c)
    assert normais[1].valor_atual == D('7500.00')
    assert normais[7].valor_atual == D('8250.00')
    assert normais[7].valor_original == D('7500.00')


def test_recalcular_duas_vezes_nao_reaplica_o_indice():
    c = _contrato()
    _pagar(c, 1, 2)
    _reajustar(c)
    c.recalcular_amortizacao(base_pv=D('84000.00'))
    primeiro = _estado(c)

    c.recalcular_amortizacao(base_pv=D('84000.00'))
    c.recalcular_amortizacao(base_pv=D('84000.00'))

    assert _estado(c) == primeiro
    assert c.reajustes.count() == 1


def test_dois_ciclos_aplicados_sao_mantidos():
    c = _contrato(numero_parcelas=18)
    _reajustar(c, '10', ciclo=2, inicial=7)
    _reajustar(c, '5', ciclo=3, inicial=13)
    # financiado 90.000 / 18 = 5.000; ciclo 2 → 5.500; ciclo 3 → 5.775
    assert _normais(c)[13].valor_atual == D('5775.00')

    c.recalcular_amortizacao(base_pv=D('72000.00'))  # 4.000 na base

    normais = _normais(c)
    assert normais[1].valor_atual == D('4000.00')
    assert normais[7].valor_atual == D('4400.00')
    assert normais[13].valor_atual == D('4620.00')
    assert c.reajustes.count() == 2


def test_reajustada_price_com_juros_mantem_fator():
    c = ContratoFactory(prazo_reajuste_meses=6)
    TabelaJurosContrato.objects.create(contrato=c, ciclo_inicio=1, ciclo_fim=None,
                                       juros_mensal=D('1.0000'))
    c.recalcular_amortizacao()
    _reajustar(c)  # modo Tabela Price: PMT × 1,10 × 1,01^6 em todas as abertas
    antes = _normais(c)
    fator = antes[12].valor_atual / antes[12].valor_original

    c.recalcular_amortizacao(base_pv=D('84000.00'))

    depois = _normais(c)
    assert depois[12].valor_original < antes[12].valor_original
    assert depois[12].valor_atual == (depois[12].valor_original * fator).quantize(D('0.01'))
    primeiro = _estado(c)
    c.recalcular_amortizacao(base_pv=D('84000.00'))
    assert _estado(c) == primeiro


def test_reajustada_sac_mantem_fator_e_saldo_corrigido():
    c = ContratoFactory(prazo_reajuste_meses=6, tipo_amortizacao=TipoAmortizacao.SAC)
    TabelaJurosContrato.objects.create(contrato=c, ciclo_inicio=1, ciclo_fim=None,
                                       juros_mensal=D('1.0000'))
    c.recalcular_amortizacao()
    _pagar(c, 1, 2, 3, 4, 5, 6)
    _reajustar(c)  # modo SAC: saldo corrigido em 10%

    c.recalcular_amortizacao(base_pv=D('84000.00'))

    normais = _normais(c)
    # pagas amortizaram 45.000; sobram 39.000 → amortização 6.500 × 1,10
    for n in range(7, 12):
        assert normais[n].amortizacao == D('7150.00')
        assert normais[n].valor_atual > normais[n].valor_original
    primeiro = _estado(c)
    c.recalcular_amortizacao(base_pv=D('84000.00'))
    assert _estado(c) == primeiro


# ── Em aberto sem reajuste ──────────────────────────────────────────────────

def test_em_aberto_sem_reajuste_recalcula_conforme_contrato():
    c = _contrato()
    _pagar(c, 1, 2, 3)
    _reajustar(c)

    c.recalcular_amortizacao(base_pv=D('84000.00'))

    normais = _normais(c)
    # pagas: 22.500; sobram 61.500 em 9 parcelas = 6.833,33
    for n in (4, 5, 6):
        assert normais[n].valor_original == normais[n].valor_atual == D('6833.33')
    assert normais[7].valor_atual == D('7516.66')  # 6.833,33 × 1,10


# ── Boleto registrado / cancelado ───────────────────────────────────────────

def test_boleto_registrado_recalcula_e_pede_atualizacao_bancaria():
    c = _contrato()
    _reajustar(c)
    p8 = _normais(c)[8]
    p8.nosso_numero = '00000000801'
    p8.status_boleto = StatusBoleto.REGISTRADO
    p8.valor_boleto = p8.valor_atual
    p8.save()
    p9 = _normais(c)[9]
    p9.cobranca_id = 'cob-d15-9'
    p9.status_cobranca = StatusCobranca.REGISTRADA
    p9.save()

    resumo = c.recalcular_amortizacao(base_pv=D('84000.00'))

    assert resumo['parcelas_atualizacao_bancaria'] == [8, 9]
    p8.refresh_from_db()
    assert p8.valor_atual == D('7700.00')  # 7.000 × 1,10
    # o boleto não é cancelado nem reemitido
    assert p8.status_boleto == StatusBoleto.REGISTRADO
    assert p8.nosso_numero == '00000000801'
    assert p8.valor_boleto == D('8250.00')
    p9.refresh_from_db()
    assert p9.status_cobranca == StatusCobranca.REGISTRADA


def test_boleto_cancelado_e_desconsiderado_na_atualizacao_bancaria():
    c = _contrato()
    p5 = _normais(c)[5]
    p5.nosso_numero = '00000000501'
    p5.status_boleto = StatusBoleto.CANCELADO
    p5.save()

    resumo = c.recalcular_amortizacao(base_pv=D('84000.00'))

    assert resumo['parcelas_atualizacao_bancaria'] == []
    p5.refresh_from_db()
    assert p5.valor_atual == D('7000.00')  # recalculada: segue devida
    assert p5.status_boleto == StatusBoleto.CANCELADO


def test_boleto_registrado_sem_mudanca_de_valor_nao_pede_atualizacao():
    c = _contrato()
    p2 = _normais(c)[2]
    p2.nosso_numero = '00000000201'
    p2.status_boleto = StatusBoleto.REGISTRADO
    p2.save()
    resumo = c.previa_recalculo_amortizacao(base_pv=D('90000.00'))
    assert resumo['qtd_alteradas'] == 0
    assert resumo['parcelas_atualizacao_bancaria'] == []


# ── Prévia ──────────────────────────────────────────────────────────────────

def test_previa_nao_grava_e_bate_com_o_recalculo():
    c = _contrato()
    _pagar(c, 1)
    _reajustar(c)
    antes = _estado(c)

    previa = c.previa_recalculo_amortizacao(base_pv=D('84000.00'))

    assert _estado(c) == antes
    por_num = {x['numero_parcela']: x for x in previa['parcelas']}
    assert por_num[1]['situacao'] == 'PAGA' and not por_num[1]['altera']
    assert por_num[2]['situacao'] == 'EM_ABERTO'
    assert por_num[7]['situacao'] == 'REAJUSTADA'
    assert por_num[7]['ciclo_reajuste'] == 2
    assert por_num[7]['valor_atual'] == '8250.00'
    assert por_num[7]['fator_reajuste'] == '1.100000'
    assert previa['qtd_alteradas'] == 11

    c.recalcular_amortizacao(base_pv=D('84000.00'))
    normais = _normais(c)
    for n, item in por_num.items():
        assert str(normais[n].valor_atual) == item['valor_novo']


# ── Fluxo de intermediária (prévia antes de gravar) ─────────────────────────

@pytest.fixture
def cliente():
    cl = Client()
    cl.force_login(SuperUserFactory())
    return cl


def _contrato_reduz_pmt():
    c = _contrato(intermediarias_reduzem_pmt=True)
    _reajustar(c)
    return c


def _post(cliente, url, body):
    return cliente.post(url, data=json.dumps(body), content_type='application/json')


def test_view_criar_intermediaria_previa_nao_grava(cliente):
    c = _contrato_reduz_pmt()
    antes = _estado(c)
    url = reverse('contratos:intermediarias_criar', kwargs={'contrato_hid': encode_id(c.pk)})

    resp = _post(cliente, url, {'mes_vencimento': 6, 'valor': '6000', 'previa': True})

    assert resp.status_code == 200
    data = resp.json()
    assert data['sucesso'] and data['previa'] and data['recalcula']
    por_num = {x['numero_parcela']: x for x in data['recalculo']['parcelas']}
    assert por_num[7]['valor_novo'] == '7700.00'
    assert not PrestacaoIntermediaria.objects.filter(contrato=c).exists()
    assert _estado(c) == antes

    resp = _post(cliente, url, {'mes_vencimento': 6, 'valor': '6000'})
    assert resp.json()['sucesso']
    assert _normais(c)[7].valor_atual == D('7700.00')
    assert c.reajustes.count() == 1


def test_view_atualizar_intermediaria_previa_e_aviso_bancario(cliente):
    c = _contrato_reduz_pmt()
    inter = PrestacaoIntermediaria.objects.create(
        contrato=c, numero_sequencial=1, mes_vencimento=6, valor=D('6000'))
    c.recalcular_amortizacao(base_pv=D('84000.00'))
    p8 = _normais(c)[8]
    p8.nosso_numero = '00000000802'
    p8.status_boleto = StatusBoleto.REGISTRADO
    p8.save()
    antes = _estado(c)
    url = reverse('contratos:intermediarias_atualizar', kwargs={'hid': encode_id(inter.pk)})

    resp = _post(cliente, url, {'valor': '12000', 'previa': True})
    data = resp.json()
    assert data['previa'] and data['recalculo']['parcelas_atualizacao_bancaria'] == [8]
    inter.refresh_from_db()
    assert inter.valor == D('6000')
    assert _estado(c) == antes

    resp = _post(cliente, url, {'valor': '12000'})
    data = resp.json()
    assert data['sucesso']
    assert 'atualize ou reemita' in data['mensagem']
    p8.refresh_from_db()
    assert p8.valor_atual == D('7150.00')  # 78.000/12 = 6.500 × 1,10
    assert p8.status_boleto == StatusBoleto.REGISTRADO


def test_view_excluir_intermediaria_previa_nao_exclui(cliente):
    c = _contrato_reduz_pmt()
    inter = PrestacaoIntermediaria.objects.create(
        contrato=c, numero_sequencial=1, mes_vencimento=6, valor=D('6000'))
    c.recalcular_amortizacao(base_pv=D('84000.00'))
    url = reverse('contratos:intermediarias_excluir', kwargs={'hid': encode_id(inter.pk)})

    data = _post(cliente, url, {'previa': True}).json()

    assert data['previa']
    assert {x['numero_parcela']: x['valor_novo'] for x in data['recalculo']['parcelas']}[7] == '8250.00'
    assert PrestacaoIntermediaria.objects.filter(pk=inter.pk).exists()


def test_view_previa_sem_reduzir_pmt_nao_recalcula(cliente):
    c = ContratoFactory(imovel=ImovelFactory())
    url = reverse('contratos:intermediarias_criar', kwargs={'contrato_hid': encode_id(c.pk)})
    data = _post(cliente, url, {'mes_vencimento': 6, 'valor': '6000', 'previa': True}).json()
    assert data['sucesso'] and data['previa'] and data['recalcula'] is False
    assert not PrestacaoIntermediaria.objects.filter(contrato=c).exists()
