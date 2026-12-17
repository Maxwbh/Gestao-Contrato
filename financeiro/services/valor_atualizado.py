"""
D32 (HU-18) — valor atualizado de parcelas vencidas, com composição.

Um único cálculo para painel financeiro, listagem de parcelas, portal do
comprador e carteira/conciliação: para uma parcela (ou um conjunto) e uma data
de referência devolve

    principal em aberto + multa + juros = total atualizado

Regras:
- juros e multa vêm de `Parcela.calcular_juros_multa(data_referencia)` (RN-04),
  sem nenhuma regra própria;
- cada valor é arredondado a centavos (meio para cima) POR PARCELA, como no
  registro do pagamento, e o total de um conjunto é a soma dos valores já
  arredondados — assim todas as telas dão o mesmo número, centavo a centavo;
- a data de referência é sempre passada por quem chama (a data de hoje da
  tela, ou a data já escolhida nela): nada aqui lê o relógio;
- parcela paga não tem nada em aberto (principal, multa e juros zero).

Seleção (D32, revisão 2): a parcela é a referência da obrigação. Compõe o
saldo em aberto a parcela não paga de contrato não cancelado:

    | Situação                                   | Compõe o saldo em aberto |
    |--------------------------------------------|--------------------------|
    | Contrato ativo (ou suspenso) e parcela     | sim                      |
    |   vencida/em aberto                        |                          |
    | Contrato cancelado                         | não                      |
    | Parcela paga                               | não                      |
    | Boleto cancelado e parcela em aberto       | sim                      |
    | Boleto ainda não emitido, parcela em aberto| sim                      |
    | Boleto substituído (reemitido)             | sim, uma única vez       |

- O estado do boleto (`status_boleto`) nunca exclui a parcela: a seleção é
  por parcela, nunca por boleto. O boleto vive na própria parcela (uma linha
  por parcela; a reemissão sobrescreve os dados do boleto), então um boleto
  substituído não cria outra linha. Quem juntar a seleção com tabelas de
  boleto/remessa/retorno deve continuar contando parcelas (`pk` distinto).
- "Parcela cancelada" não existe no modelo: `StatusBoleto.CANCELADO` é do
  boleto e a parcela segue devida. Se um dia existir, o filtro entra aqui.
- "Contrato cancelado sem saldo residual exigível": o modelo não tem o
  conceito de saldo residual exigível de contrato cancelado (rescisão/
  distrato não gera parcela exigível). Por isso o contrato cancelado sai
  inteiro da seleção; quando o conceito existir, a exceção entra aqui.

Pagamento parcial: o modelo ainda não registra pagamento parcial (HU-29,
implementação futura). `valor_pago` só é gravado junto com `pago=True`, na
baixa integral. Por isso o principal em aberto é o `valor_atual` da parcela não
paga; quando a HU-29 existir, o desconto do que já foi pago entra em
`principal_em_aberto` e vale para todas as telas de uma vez.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

CENTAVO = Decimal('0.01')
ZERO = Decimal('0.00')


def centavos(valor) -> Decimal:
    """Arredonda a centavos, meio para cima (como no registro do pagamento)."""
    return Decimal(valor or 0).quantize(CENTAVO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ValorAtualizado:
    """Composição do valor atualizado em uma data de referência."""
    data_referencia: date
    principal: Decimal = ZERO
    multa: Decimal = ZERO
    juros: Decimal = ZERO
    quantidade: int = 0  # parcelas em aberto somadas

    @property
    def encargos(self) -> Decimal:
        return self.multa + self.juros

    @property
    def total(self) -> Decimal:
        return self.principal + self.multa + self.juros

    def __add__(self, outro):
        if not isinstance(outro, ValorAtualizado):
            return NotImplemented
        if outro.data_referencia != self.data_referencia:
            raise ValueError('Valores atualizados com datas de referência diferentes.')
        return ValorAtualizado(
            data_referencia=self.data_referencia,
            principal=self.principal + outro.principal,
            multa=self.multa + outro.multa,
            juros=self.juros + outro.juros,
            quantidade=self.quantidade + outro.quantidade,
        )


def principal_em_aberto(parcela) -> Decimal:
    """Principal ainda devido da parcela (sem pagamento parcial no modelo)."""
    if parcela.pago:
        return ZERO
    return centavos(parcela.valor_atual)


def valor_atualizado_parcela(parcela, data_referencia: date) -> ValorAtualizado:
    """Principal, multa, juros e total de uma parcela em `data_referencia`."""
    if data_referencia is None:
        raise ValueError('Informe a data de referência do cálculo.')
    if parcela.pago:
        return ValorAtualizado(data_referencia=data_referencia)
    juros, multa = parcela.calcular_juros_multa(data_referencia)
    return ValorAtualizado(
        data_referencia=data_referencia,
        principal=principal_em_aberto(parcela),
        multa=centavos(multa),
        juros=centavos(juros),
        quantidade=1,
    )


def valor_atualizado(parcelas, data_referencia: date) -> ValorAtualizado:
    """Soma, parcela a parcela, dos valores atualizados de um conjunto."""
    total = ValorAtualizado(data_referencia=data_referencia)
    for parcela in parcelas:
        total = total + valor_atualizado_parcela(parcela, data_referencia)
    return total


def encargos_em_centavos(parcela, data_referencia: date) -> Decimal:
    """Multa + juros da parcela, cada um em centavos (para a carteira)."""
    return valor_atualizado_parcela(parcela, data_referencia).encargos


def parcelas_para_calculo(queryset):
    """
    Restringe a consulta aos campos que o cálculo lê (evita carregar PDFs e
    textos longos quando o conjunto é grande).
    """
    return queryset.select_related(None).select_related('contrato').only(
        'pk', 'pago', 'valor_atual', 'data_vencimento', 'contrato_id',
        'contrato__percentual_multa', 'contrato__percentual_juros_mora',
    )


# ---------------------------------------------------------------------------
# Seleção compartilhada (D32): quais parcelas compõem o saldo em aberto
# ---------------------------------------------------------------------------

def _status_contrato_cancelado():
    from contratos.models import StatusContrato
    return StatusContrato.CANCELADO


def q_saldo_em_aberto(prefixo: str = '') -> Q:
    """
    Q das parcelas que compõem o saldo em aberto (vencidas ou a vencer).

    `prefixo` permite usar a mesma regra a partir de outro modelo
    (ex.: 'parcelas__' num agregado de Contrato). Nada de `status_boleto`.
    """
    return (Q(**{f'{prefixo}pago': False})
            & ~Q(**{f'{prefixo}contrato__status': _status_contrato_cancelado()}))


def q_vencidas_em_aberto(data_referencia: date, prefixo: str = '') -> Q:
    """Q das parcelas do saldo em aberto já vencidas em `data_referencia`."""
    if data_referencia is None:
        raise ValueError('Informe a data de referência da seleção.')
    return q_saldo_em_aberto(prefixo) & Q(**{f'{prefixo}data_vencimento__lt': data_referencia})


def parcelas_em_aberto(queryset):
    """Restringe um queryset de Parcela às que compõem o saldo em aberto."""
    return queryset.filter(q_saldo_em_aberto())


def parcelas_vencidas_em_aberto(queryset, data_referencia: date):
    """Restringe um queryset de Parcela às vencidas do saldo em aberto."""
    return queryset.filter(q_vencidas_em_aberto(data_referencia))


def compoe_saldo_em_aberto(parcela) -> bool:
    """A mesma regra de `q_saldo_em_aberto`, para uma parcela já carregada."""
    return (not parcela.pago
            and parcela.contrato.status != _status_contrato_cancelado())


def contratos_com_maior_atraso(parcelas_qs, data_referencia: date, limite: int = 10):
    """
    D32: contratos com maior atraso pelo total atualizado das vencidas
    (principal + multa + juros em `data_referencia`), com a mesma seleção e o
    mesmo cálculo do painel e da listagem. Cada parcela conta uma vez.

    Devolve [{contrato, parcelas_atraso, valor_atraso (total atualizado),
    composicao (ValorAtualizado), dias_atraso}], do maior total para o menor.
    """
    from contratos.models import Contrato

    por_contrato = {}
    vistas = set()
    qs = parcelas_para_calculo(parcelas_vencidas_em_aberto(parcelas_qs, data_referencia))
    for p in qs.order_by().iterator(chunk_size=2000):
        if p.pk in vistas:
            continue
        vistas.add(p.pk)
        atual = por_contrato.get(p.contrato_id)
        v = valor_atualizado_parcela(p, data_referencia)
        if atual is None:
            por_contrato[p.contrato_id] = [v, p.data_vencimento]
        else:
            atual[0] = atual[0] + v
            atual[1] = min(atual[1], p.data_vencimento)

    ordem = sorted(por_contrato.items(), key=lambda kv: (-kv[1][0].total, kv[0]))[:limite]
    contratos = Contrato.objects.select_related('comprador', 'imovel').in_bulk(
        [cid for cid, _ in ordem])
    resultado = []
    for cid, (va, primeira) in ordem:
        resultado.append({
            'contrato': contratos[cid],
            'parcelas_atraso': va.quantidade,
            'valor_atraso': va.total,
            'composicao': va,
            'dias_atraso': (data_referencia - primeira).days,
        })
    return resultado
