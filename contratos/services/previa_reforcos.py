"""
HU-14 — Efeito das parcelas adicionais (intermediárias, os "reforços") na
prestação mensal e no saldo, antes de gravar.

Usa as mesmas tabelas que o contrato grava (`Contrato._tabela_amortizacao_price`
/ `_tabela_amortizacao_sac`, chamadas por `recalcular_amortizacao` com a taxa
do ciclo 1) e a mesma base das prestações: com `intermediarias_reduzem_pmt`, o
principal das prestações mensais é o financiado menos a soma dos reforços
(R$ 80.000 financiados − R$ 10.000 de reforço = R$ 70.000 nas prestações); sem
a opção, as prestações amortizam o financiado inteiro e o reforço é cobrado
além delas.
"""
from decimal import Decimal

CENTAVO = Decimal('0.01')


def _dec(valor):
    return Decimal(str(valor if valor not in (None, '') else 0))


def taxa_ciclo1_das_faixas(faixas):
    """
    Taxa mensal do ciclo 1 a partir das faixas de juros do assistente, com a
    regra de `TabelaJurosContrato.get_juros_para_ciclo` (faixa que cobre o
    ciclo 1; a de maior início vence). Sem faixa: 0.
    """
    escolhida = None
    for faixa in faixas or []:
        try:
            inicio = int(faixa.get('ciclo_inicio') or 0)
            fim = faixa.get('ciclo_fim')
            fim = int(fim) if fim not in (None, '') else None
        except (TypeError, ValueError):
            continue
        if inicio <= 1 and (fim is None or fim >= 1):
            if escolhida is None or inicio > escolhida[0]:
                escolhida = (inicio, _dec(faixa.get('juros_mensal')))
    return escolhida[1] if escolhida else Decimal('0')


def _tabela(tipo_amortizacao, base, taxa, n):
    from contratos.models import Contrato, TipoAmortizacao
    if tipo_amortizacao == TipoAmortizacao.SAC:
        return Contrato._tabela_amortizacao_sac(base, taxa, n)
    return Contrato._tabela_amortizacao_price(base, taxa, n)


def _resumo_prestacoes(tipo_amortizacao, base, taxa, n):
    tabela = _tabela(tipo_amortizacao, base, taxa, n)
    if not tabela:
        return None
    return {
        'primeira': tabela[0][0],
        'ultima': tabela[-1][0],
        'amortizacao_total': sum((t[1] for t in tabela), Decimal('0')),
        'juros_total': sum((t[2] for t in tabela), Decimal('0')),
        'total_prestacoes': sum((t[0] for t in tabela), Decimal('0')),
    }


def simular_reforcos(valor_financiado, numero_parcelas, taxa_mensal, tipo_amortizacao,
                     reforcos, reduzem_pmt):
    """
    Compara as prestações mensais sem e com os reforços informados.

    `reforcos`: lista de dicts com `valor` (e `mes_vencimento`).
    Retorna None quando não há financiado ou número de parcelas.
    """
    valor_financiado = _dec(valor_financiado)
    taxa_mensal = _dec(taxa_mensal)
    n = int(numero_parcelas or 0)
    if valor_financiado <= 0 or n <= 0:
        return None

    soma = sum((_dec(r.get('valor')) for r in reforcos or []), Decimal('0'))
    reduzem_pmt = bool(reduzem_pmt)
    base = max(valor_financiado - soma, CENTAVO) if reduzem_pmt and soma else valor_financiado

    sem = _resumo_prestacoes(tipo_amortizacao, valor_financiado, taxa_mensal, n)
    com = _resumo_prestacoes(tipo_amortizacao, base, taxa_mensal, n)
    if not sem or not com:
        return None

    return {
        'valor_financiado': valor_financiado,
        'numero_parcelas': n,
        'taxa_mensal': taxa_mensal,
        'tipo_amortizacao': tipo_amortizacao,
        'reduzem_pmt': reduzem_pmt,
        'quantidade_reforcos': len(reforcos or []),
        'soma_reforcos': soma,
        'base_prestacoes': base,
        'sem_reforcos': sem,
        'com_reforcos': com,
        'prestacao_diminui': com['primeira'] < sem['primeira'],
        'reducao_primeira': sem['primeira'] - com['primeira'],
        # Principal pago pelo comprador: prestações + reforços. Com a opção
        # "reduzem a prestação" é o próprio financiado (sem desconto duplo).
        'principal_total': com['amortizacao_total'] + soma,
        'total_com_reforcos': com['total_prestacoes'] + soma,
    }


def previa_json(previa):
    """Versão serializável: decimais como texto e o texto formatado em R$."""
    from core.templatetags.format_filters import moeda
    if not previa:
        return None

    def campo(destino, nome, valor):
        destino[nome] = str(valor)
        destino[f'{nome}_fmt'] = moeda(valor)

    saida = {
        'numero_parcelas': previa['numero_parcelas'],
        'taxa_mensal': str(previa['taxa_mensal']),
        'tipo_amortizacao': previa['tipo_amortizacao'],
        'reduzem_pmt': previa['reduzem_pmt'],
        'quantidade_reforcos': previa['quantidade_reforcos'],
        'prestacao_diminui': previa['prestacao_diminui'],
    }
    for nome in ('valor_financiado', 'soma_reforcos', 'base_prestacoes', 'reducao_primeira',
                 'principal_total', 'total_com_reforcos'):
        campo(saida, nome, previa[nome])
    for lado in ('sem_reforcos', 'com_reforcos'):
        saida[lado] = {}
        for nome, valor in previa[lado].items():
            campo(saida[lado], nome, valor)
    return saida
