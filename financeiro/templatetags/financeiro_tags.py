"""
Template tags e filters para o app financeiro.

Uso nos templates:
    {% load financeiro_tags %}
    {{ valor|moeda }}          -> R$ 1.234,56
"""
from django import template
from decimal import Decimal, InvalidOperation

register = template.Library()


@register.filter
def moeda(valor):
    """
    Formata valor como moeda brasileira: R$ 1.234,56
    """
    if valor is None:
        return 'R$ 0,00'

    try:
        valor = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return 'R$ 0,00'

    valor_formatado = '{:,.2f}'.format(valor)
    valor_formatado = valor_formatado.replace(',', 'X').replace('.', ',').replace('X', '.')

    return f'R$ {valor_formatado}'


@register.filter
def moeda_sem_rs(valor):
    """
    Formata valor sem o R$: 1.234,56
    """
    if valor is None:
        return '0,00'

    try:
        valor = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return '0,00'

    valor_formatado = '{:,.2f}'.format(valor)
    valor_formatado = valor_formatado.replace(',', 'X').replace('.', ',').replace('X', '.')

    return valor_formatado


@register.filter
def numero_br(valor, casas_decimais=2):
    """
    Formata numero no formato brasileiro: 1.234,56
    """
    if valor is None:
        return '0,00'

    try:
        valor = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return '0,00'

    formato = '{:,.' + str(casas_decimais) + 'f}'
    valor_formatado = formato.format(valor)
    valor_formatado = valor_formatado.replace(',', 'X').replace('.', ',').replace('X', '.')

    return valor_formatado


@register.filter
def percentual(valor):
    """
    Formata percentual: 12,34%
    """
    if valor is None:
        return '0,00%'

    try:
        valor = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return '0,00%'

    valor_formatado = '{:.2f}'.format(valor).replace('.', ',')

    return f'{valor_formatado}%'


@register.simple_tag(takes_context=True)
def orientacoes_bloqueio_lote(context, grupos):
    """
    HU-06: orientação de bloqueio por reajuste para a geração em lote.

    Para cada linha de contrato com parcelas bloqueadas, anexa à linha
    `orientacao_bloqueio` (ciclo pendente, desde quando, quem pode liberar) e
    devolve a lista para o resumo do painel. Não altera o lote: só lê.
    """
    from financeiro.services.bloqueio_reajuste import nova_cache, orientacao_contrato

    request = context.get('request')
    user = getattr(request, 'user', None)
    if user is None:
        return []
    cache = nova_cache(user)
    orientacoes = []
    for grupo in grupos or []:
        for row in grupo.get('contratos', []):
            if not row.get('bloqueados'):
                continue
            o = orientacao_contrato(user, row['contrato'], cache=cache)
            row['orientacao_bloqueio'] = o
            if o:
                orientacoes.append(o)
    return orientacoes
