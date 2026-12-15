"""
HU-13 — situação de um boleto vista pelo comprador (link público e portal).

Diz, em linguagem de quem vai pagar, se o boleto pode ser pago e, se não puder,
por quê: já pago, cancelado, contrato encerrado ou ainda não emitido. O texto
não expõe dados pessoais nem bancários; só o motivo e o que fazer.

Só lê o que está gravado na parcela. Não muda nenhuma regra de cobrança: os
mesmos estados que o download público já recusa (pago e cancelado) aparecem
aqui como "não pagar".
"""
from contratos.models import StatusContrato
from financeiro.models import StatusBoleto, StatusCobranca

PAGO = 'PAGO'
CANCELADO = 'CANCELADO'
CONTRATO_ENCERRADO = 'CONTRATO_ENCERRADO'
NAO_EMITIDO = 'NAO_EMITIDO'
VENCIDO = 'VENCIDO'
EM_ABERTO = 'EM_ABERTO'

_STATUS_CANCELADO = (StatusBoleto.CANCELADO, StatusBoleto.BAIXADO)
_COBRANCA_CANCELADA = (StatusCobranca.BAIXADA, StatusCobranca.ESTORNADA)


def parcela_esta_paga(parcela) -> bool:
    return bool(
        parcela.pago
        or parcela.status_boleto == StatusBoleto.PAGO
        or parcela.status_cobranca == StatusCobranca.LIQUIDADA
    )


def boleto_esta_cancelado(parcela) -> bool:
    return (
        parcela.status_boleto in _STATUS_CANCELADO
        or parcela.status_cobranca in _COBRANCA_CANCELADA
    )


def contrato_encerrado(parcela) -> bool:
    return parcela.contrato.status == StatusContrato.CANCELADO


def _data_pagamento(parcela):
    if parcela.data_pagamento:
        return parcela.data_pagamento
    if parcela.data_pagamento_boleto:
        return parcela.data_pagamento_boleto.date()
    return None


def situacao_publica(parcela, hoje=None) -> dict:
    """
    Situação do boleto para o comprador.

    Retorna dict com:
      codigo       — PAGO, CANCELADO, CONTRATO_ENCERRADO, NAO_EMITIDO, VENCIDO, EM_ABERTO
      rotulo       — texto curto do selo
      cor          — classe de cor (success, danger, secondary, warning, primary)
      titulo       — frase principal
      mensagem     — o que fazer
      pode_pagar   — True quando as opções de pagamento devem aparecer
      data_pagamento (só PAGO)
    """
    from django.utils import timezone
    hoje = hoje or timezone.localdate()

    if parcela_esta_paga(parcela):
        return {
            'codigo': PAGO, 'rotulo': 'Pago', 'cor': 'success', 'icone': 'fa-circle-check',
            'titulo': 'Esta parcela já está paga',
            'mensagem': 'Não é necessário pagar novamente. Guarde o seu comprovante.',
            'pode_pagar': False,
            'data_pagamento': _data_pagamento(parcela),
        }
    if contrato_encerrado(parcela):
        return {
            'codigo': CONTRATO_ENCERRADO, 'rotulo': 'Indisponível', 'cor': 'secondary',
            'icone': 'fa-ban',
            'titulo': 'Este boleto não deve ser pago',
            'mensagem': ('O contrato desta parcela foi encerrado. Fale com a imobiliária '
                         'antes de fazer qualquer pagamento.'),
            'pode_pagar': False,
        }
    if boleto_esta_cancelado(parcela):
        return {
            'codigo': CANCELADO, 'rotulo': 'Cancelado', 'cor': 'secondary', 'icone': 'fa-ban',
            'titulo': 'Este boleto foi cancelado e não deve ser pago',
            'mensagem': ('Se a parcela continua em aberto, peça um boleto novo à imobiliária. '
                         'Um pagamento feito com este boleto pode não ser reconhecido.'),
            'pode_pagar': False,
        }
    if not parcela.tem_boleto:
        return {
            'codigo': NAO_EMITIDO, 'rotulo': 'Aguardando emissão', 'cor': 'warning',
            'icone': 'fa-hourglass-half',
            'titulo': 'O boleto desta parcela ainda não foi emitido',
            'mensagem': ('Quando a imobiliária emitir o boleto, as opções de pagamento '
                         'aparecem nesta página. Em caso de dúvida, fale com a imobiliária.'),
            'pode_pagar': False,
        }
    if parcela.data_vencimento < hoje:
        return {
            'codigo': VENCIDO, 'rotulo': 'Vencido', 'cor': 'danger',
            'icone': 'fa-triangle-exclamation',
            'titulo': 'Boleto vencido',
            'mensagem': 'O valor para pagamento hoje inclui juros e multa pelo atraso.',
            'pode_pagar': True,
        }
    return {
        'codigo': EM_ABERTO, 'rotulo': 'A vencer', 'cor': 'primary', 'icone': 'fa-clock',
        'titulo': 'Boleto em aberto',
        'mensagem': '',
        'pode_pagar': True,
    }
