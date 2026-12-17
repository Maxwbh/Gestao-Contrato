"""
HU-02 — Comparação PRICE × SAC para o simulador e a prévia do contrato.

Usa as mesmas tabelas que o contrato grava ao ser criado pelo assistente
(`Contrato.recalcular_amortizacao` → `Reajuste._calcular_price_tabela` /
`_calcular_sac_tabela`, com a taxa do ciclo 1). Assim os valores mostrados
na prévia são os valores das parcelas geradas. Reajustes e taxas de ciclos
seguintes mudam as prestações depois; por isso os juros são "estimados".
"""
from decimal import Decimal

from contratos.models import TipoAmortizacao

SISTEMAS = (TipoAmortizacao.PRICE, TipoAmortizacao.SAC)
NOMES = {TipoAmortizacao.PRICE: 'Tabela Price', TipoAmortizacao.SAC: 'SAC'}


def _tabela(sistema, base, taxa, n):
    from financeiro.models import Reajuste
    if sistema == TipoAmortizacao.SAC:
        return Reajuste._calcular_sac_tabela(base, taxa, n)
    return Reajuste._calcular_price_tabela(base, taxa, n)


def resumo_sistema(sistema, base, taxa, n, valor_entrada=Decimal('0'),
                   soma_intermediarias=Decimal('0'), incluir_tabela=True):
    """
    Resumo de um sistema de amortização.

    `base` é o principal das prestações mensais (o financiado, ou o
    financiado menos as intermediárias quando elas reduzem a prestação).
    `ajuste_final` é a diferença de centavos que a última prestação absorve
    para zerar o saldo: na Price, em relação à prestação fixa; no SAC, em
    relação à amortização constante.
    """
    tabela = _tabela(sistema, base, taxa, n)
    if not tabela:
        return None

    linhas = []
    saldo = base
    for numero, (pmt, amort, juros) in enumerate(tabela, start=1):
        saldo = (saldo - amort).quantize(Decimal('0.01'))
        linhas.append({
            'numero': numero, 'prestacao': pmt, 'amortizacao': amort,
            'juros': juros, 'saldo': saldo,
        })

    primeira, ultima = tabela[0], tabela[-1]
    if sistema == TipoAmortizacao.SAC:
        ajuste = ultima[1] - primeira[1] if n > 1 else Decimal('0')
    else:
        ajuste = ultima[0] - primeira[0] if n > 1 else Decimal('0')

    total_prestacoes = sum((t[0] for t in tabela), Decimal('0'))
    juros_total = sum((t[2] for t in tabela), Decimal('0'))
    amortizacao_total = sum((t[1] for t in tabela), Decimal('0'))
    if linhas:
        linhas[-1]['ajuste'] = ajuste

    resumo = {
        'sistema': sistema,
        'nome': NOMES[sistema],
        'primeira': primeira[0],
        'ultima': ultima[0],
        'juros_total': juros_total,
        'amortizacao_total': amortizacao_total,
        'total_prestacoes': total_prestacoes,
        'total_intermediarias': soma_intermediarias,
        'desembolso_total': valor_entrada + total_prestacoes + soma_intermediarias,
        'ajuste_final': ajuste,
        'saldo_final': linhas[-1]['saldo'],
    }
    if incluir_tabela:
        resumo['tabela'] = linhas
    return resumo


def comparar_sistemas(valor_financiado, valor_entrada, taxa_mensal, numero_parcelas,
                      soma_intermediarias=Decimal('0'), reduzem_pmt=False,
                      sistema_escolhido=TipoAmortizacao.PRICE, incluir_tabela=True):
    """
    Compara Price e SAC para os mesmos dados. Retorna None quando não há
    valor financiado ou número de parcelas para calcular.
    """
    valor_financiado = Decimal(str(valor_financiado or 0))
    valor_entrada = Decimal(str(valor_entrada or 0))
    taxa_mensal = Decimal(str(taxa_mensal or 0))
    soma_intermediarias = Decimal(str(soma_intermediarias or 0))
    n = int(numero_parcelas or 0)
    if valor_financiado <= 0 or n <= 0:
        return None

    # Mesma base de `_salvar_contrato` do assistente.
    base = max(valor_financiado - soma_intermediarias, Decimal('0.01')) if reduzem_pmt else valor_financiado

    sistemas = {
        s: resumo_sistema(s, base, taxa_mensal, n, valor_entrada, soma_intermediarias,
                          incluir_tabela=incluir_tabela)
        for s in SISTEMAS
    }
    return {
        'valor_entrada': valor_entrada,
        'valor_financiado': valor_financiado,
        'base_prestacoes': base,
        'taxa_mensal': taxa_mensal,
        'numero_parcelas': n,
        'soma_intermediarias': soma_intermediarias,
        'reduzem_pmt': bool(reduzem_pmt),
        'sistema_escolhido': sistema_escolhido if sistema_escolhido in SISTEMAS else TipoAmortizacao.PRICE,
        'sistemas': [sistemas[s] for s in SISTEMAS],
        'por_sistema': sistemas,
    }


def comparativo_json(comparativo):
    """Versão serializável (strings decimais + texto formatado em R$)."""
    from core.templatetags.format_filters import moeda
    if not comparativo:
        return None
    campos = ('primeira', 'ultima', 'juros_total', 'amortizacao_total', 'total_prestacoes',
              'total_intermediarias', 'desembolso_total', 'ajuste_final')
    sistemas = []
    for r in comparativo['sistemas']:
        item = {'sistema': r['sistema'], 'nome': r['nome']}
        for c in campos:
            item[c] = str(r[c])
            item[f'{c}_fmt'] = moeda(r[c])
        sistemas.append(item)
    return {
        'valor_entrada': str(comparativo['valor_entrada']),
        'valor_entrada_fmt': moeda(comparativo['valor_entrada']),
        'valor_financiado': str(comparativo['valor_financiado']),
        'valor_financiado_fmt': moeda(comparativo['valor_financiado']),
        'base_prestacoes_fmt': moeda(comparativo['base_prestacoes']),
        'taxa_mensal': str(comparativo['taxa_mensal']),
        'numero_parcelas': comparativo['numero_parcelas'],
        'sistema_escolhido': comparativo['sistema_escolhido'],
        'sistemas': sistemas,
    }
