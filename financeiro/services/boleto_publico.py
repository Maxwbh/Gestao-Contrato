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
PROTESTADO = 'PROTESTADO'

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


# Mensagem única do boleto que não pode ser pago (cancelado, baixado ou
# protestado), usada no portal e no atendimento por WhatsApp.
MSG_SEM_PAGAMENTO_BOLETO = (
    'Este boleto foi cancelado, baixado ou protestado e não pode ser pago. '
    'Fale com a imobiliária para receber um boleto novo.'
)


def motivo_sem_pagamento(parcela):
    """
    Motivo, em linguagem do comprador, pelo qual não se entrega meio de
    pagamento (linha digitável, código de barras, Pix, PDF ou 2ª via) desta
    parcela; None quando pode entregar.

    Mesma regra do PDF original bloqueado (HU-13/HU-21): parcela paga, contrato
    cancelado e boleto cancelado/baixado; e também boleto protestado. Regra
    única do portal do comprador e do atendimento por WhatsApp.
    """
    if parcela_esta_paga(parcela):
        return 'Esta parcela já está paga. Não é necessário pagar novamente.'
    if contrato_encerrado(parcela):
        return ('O contrato desta parcela foi encerrado. Fale com a imobiliária antes '
                'de fazer qualquer pagamento.')
    if boleto_esta_cancelado(parcela) or parcela.status_boleto == StatusBoleto.PROTESTADO:
        return MSG_SEM_PAGAMENTO_BOLETO
    return None


def _data_pagamento(parcela):
    if parcela.data_pagamento:
        return parcela.data_pagamento
    if parcela.data_pagamento_boleto:
        return parcela.data_pagamento_boleto.date()
    return None


# =============================================================================
# D33 — prazo e invalidação do link público (/b/<token>/)
# =============================================================================
#
# Regra única, por parcela, para todas as origens (individual, lote, carnê,
# geração mensal, intermediária, Boleto-API): o link vale até o fim do dia
# max(data da geração + N dias, data de vencimento + N dias), N = 90
# (parâmetro BOLETO_TOKEN_DIAS_VALIDADE). Independe da validade bancária.
#
# Invalidação imediata: parcela paga, boleto cancelado/baixado, contrato
# cancelado e boleto substituído (reemissão de um boleto já emitido → token
# novo). Além de trocar o token nesses eventos, o acesso confere o estado atual
# da parcela, para não depender de cada caminho de baixa.

DIAS_VALIDADE_LINK_PADRAO = 90


def dias_validade_link() -> int:
    try:
        from core.parametros import get_param
        return int(get_param('BOLETO_TOKEN_DIAS_VALIDADE', DIAS_VALIDADE_LINK_PADRAO))
    except Exception:
        return DIAS_VALIDADE_LINK_PADRAO


def _fim_do_dia(data):
    from datetime import datetime, time
    from django.utils import timezone
    return timezone.make_aware(datetime.combine(data, time(23, 59, 59)))


def calcular_expiracao_link(parcela, gerado_em=None):
    """
    Fim da validade do link: fim do dia de max(geração + N, vencimento + N).

    `gerado_em` (datetime ou date) é a data em que o link foi emitido; sem ela,
    vale só o vencimento.
    """
    from datetime import datetime, timedelta
    from django.utils import timezone
    dias = timedelta(days=dias_validade_link())
    datas = []
    if parcela.data_vencimento:
        datas.append(parcela.data_vencimento + dias)
    if gerado_em:
        if isinstance(gerado_em, datetime):
            gerado_em = timezone.localdate(gerado_em) if timezone.is_aware(gerado_em) else gerado_em.date()
        datas.append(gerado_em + dias)
    if not datas:
        return None
    return _fim_do_dia(max(datas))


def expiracao_efetiva_link(parcela):
    """
    Validade aplicada no acesso. Considera o prazo gravado (token_expira_em) e,
    para links emitidos antes da D33 (sem prazo, ou com 90 dias só a partir da
    geração), recalcula pela regra a partir da data de geração conhecida e do
    vencimento — nunca encurta abaixo de vencimento + N.
    """
    gravado = parcela.token_expira_em
    calculado = calcular_expiracao_link(
        parcela, gerado_em=None if gravado else parcela.data_geracao_boleto)
    candidatos = [d for d in (gravado, calculado) if d]
    return max(candidatos) if candidatos else None


def link_publico_valido(parcela, agora=None) -> bool:
    """True se o link público da parcela pode mostrar o boleto agora."""
    from django.utils import timezone
    if parcela_esta_paga(parcela) or boleto_esta_cancelado(parcela) or contrato_encerrado(parcela):
        return False
    expira = expiracao_efetiva_link(parcela)
    if expira is None:
        return True
    return (agora or timezone.now()) <= expira


def aplicar_prazo_link(parcela, substituicao=False, gerado_em=None):
    """
    Chamado em toda emissão de boleto, de qualquer origem (não salva).

    Grava o prazo do link pela regra única; quando a emissão substitui um boleto
    já emitido (reemissão, inclusive depois de cancelado), troca o token para
    que o link anterior deixe de valer.
    """
    import uuid
    from django.utils import timezone
    if substituicao:
        parcela.token_publico = uuid.uuid4()
    parcela.token_expira_em = calcular_expiracao_link(parcela, gerado_em or timezone.now())
    return ['token_publico', 'token_expira_em']


def invalidar_link(parcela):
    """Troca o token (não salva): o link enviado antes deixa de existir."""
    import uuid
    parcela.token_publico = uuid.uuid4()
    return ['token_publico']


def invalidar_links_do_contrato(contrato) -> int:
    """Contrato cancelado: troca o token de todas as parcelas do contrato."""
    from financeiro.models import Parcela
    parcelas = list(Parcela.objects.filter(contrato=contrato).only('pk', 'token_publico'))
    for p in parcelas:
        invalidar_link(p)
    if parcelas:
        Parcela.objects.bulk_update(parcelas, ['token_publico'])
    return len(parcelas)


# -----------------------------------------------------------------------------
# D33 — 2ª via simples: link válido é mantido; link expirado só é trocado por
# um novo mediante solicitação autenticada (equipe ou comprador no portal).
# -----------------------------------------------------------------------------

ORIGEM_EQUIPE = 'equipe'
ORIGEM_PORTAL = 'portal'


class LinkNaoDisponivel(Exception):
    """A parcela não pode ter link público (paga, cancelada, sem boleto...)."""


def motivo_sem_link(parcela):
    """
    Motivo, em linguagem da tela, pelo qual a parcela não ganha link novo;
    None quando pode ter link. Parcela paga, boleto cancelado/baixado e
    contrato cancelado nunca ganham link novo (a invalidação é definitiva).
    """
    if parcela_esta_paga(parcela):
        return 'Esta parcela já está paga; não há link de pagamento.'
    if contrato_encerrado(parcela):
        return 'O contrato foi cancelado; não há link de pagamento.'
    if boleto_esta_cancelado(parcela):
        return 'O boleto foi cancelado. Emita um boleto novo para gerar o link.'
    if not parcela.tem_boleto:
        return 'O boleto desta parcela ainda não foi emitido.'
    return None


def link_publico_vencido(parcela, agora=None) -> bool:
    """True quando só o prazo do link venceu (a parcela ainda pode ter link)."""
    from django.utils import timezone
    if motivo_sem_link(parcela):
        return False
    expira = expiracao_efetiva_link(parcela)
    return bool(expira and (agora or timezone.now()) > expira)


def obter_link_publico(parcela, request, origem):
    """
    Link público da parcela para uma solicitação autenticada.

    - Link no prazo: devolve o mesmo (a 2ª via simples não troca o link).
    - Link vencido: gera token novo, com o prazo da regra contado a partir de
      agora; o token anterior continua inválido. Registra quem pediu.
    - Parcela paga/cancelada ou contrato cancelado: LinkNaoDisponivel.

    Quem chama já validou o acesso do usuário à parcela (isolamento).
    Retorna dict: renovado (bool), caminho (str), expira_em (datetime|None).
    """
    import uuid
    from django.db import transaction
    from django.utils import timezone
    from financeiro.models import Parcela

    with transaction.atomic():
        parcela = (Parcela.objects.select_for_update()
                   .select_related('contrato').get(pk=parcela.pk))
        motivo = motivo_sem_link(parcela)
        if motivo:
            raise LinkNaoDisponivel(motivo)
        if not link_publico_vencido(parcela):
            return {'renovado': False, 'parcela': parcela,
                    'caminho': parcela.get_link_publico(),
                    'expira_em': expiracao_efetiva_link(parcela)}

        expirava_em = expiracao_efetiva_link(parcela)
        parcela.token_publico = uuid.uuid4()
        parcela.token_expira_em = calcular_expiracao_link(parcela, timezone.now())
        parcela.save(update_fields=['token_publico', 'token_expira_em'])

    from core.models import registrar_auditoria
    registrar_auditoria(
        request, 'LINK_PUBLICO_RENOVADO', entidade='Parcela', entidade_pk=parcela.pk,
        descricao=(f'Novo link público da parcela {parcela.numero_parcela} do contrato '
                   f'{parcela.contrato.numero_contrato} (link anterior vencido), '
                   f'solicitado pela {"equipe" if origem == ORIGEM_EQUIPE else "comprador no portal"}.'),
        dados={'origem': origem,
               'imobiliaria_id': parcela.contrato.imobiliaria_id,
               'contrato_id': parcela.contrato_id,
               'antes': {'link_valido_ate': expirava_em},
               'depois': {'link_valido_ate': parcela.token_expira_em}},
    )
    return {'renovado': True, 'parcela': parcela, 'caminho': parcela.get_link_publico(),
            'expira_em': parcela.token_expira_em}


def situacao_publica(parcela, hoje=None) -> dict:
    """
    Situação do boleto para o comprador.

    Retorna dict com:
      codigo       — PAGO, CONTRATO_ENCERRADO, CANCELADO, PROTESTADO, NAO_EMITIDO, VENCIDO,
                     EM_ABERTO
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
    if parcela.status_boleto == StatusBoleto.PROTESTADO:
        # Título protestado saiu da cobrança simples: nem o portal nem o link
        # público oferecem código de pagamento, PDF ou 2ª via.
        return {
            'codigo': PROTESTADO, 'rotulo': 'Protestado', 'cor': 'secondary',
            'icone': 'fa-ban',
            'titulo': 'Este boleto foi protestado e não deve ser pago por aqui',
            'mensagem': 'Fale com a imobiliária para saber como regularizar esta parcela.',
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
