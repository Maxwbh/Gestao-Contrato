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

Pagamento parcial: o modelo ainda não registra pagamento parcial (HU-29,
implementação futura). `valor_pago` só é gravado junto com `pago=True`, na
baixa integral. Por isso o principal em aberto é o `valor_atual` da parcela não
paga; quando a HU-29 existir, o desconto do que já foi pago entra em
`principal_em_aberto` e vale para todas as telas de uma vez.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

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
