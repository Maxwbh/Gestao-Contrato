"""
D35 (HU-19) — Atendimento humano no WhatsApp.

Situações do contato (por imobiliária + canal + telefone do comprador):

    atendimento automático → aguardando atendente      (comprador pede atendente)
    aguardando atendente   → em atendimento             (atendente assume)
    em atendimento         → em atendimento             (transferência de responsável)
    em atendimento         → encerrado                  (atendente encerra)
    aguardando atendente   → encerrado                  (inatividade)
    em atendimento         → encerrado                  (inatividade)
    encerrado              → atendimento automático     (robô retomado)

Qualquer outra transição é recusada (``TransicaoInvalida``). Enquanto o contato
está aguardando atendente ou em atendimento, o robô não responde; as mensagens
recebidas ficam em ``MensagemAtendimentoWhatsApp``.

Permissão: assumir, transferir e encerrar exigem ``AcessoUsuario`` ativo com
``pode_atender_whatsapp`` na imobiliária do atendimento (administração global:
superusuário, pode tudo; staff segue os seus acessos — D30).
"""
import datetime
import logging

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from notificacoes.models import (
    AtendimentoWhatsApp,
    ConfiguracaoWhatsApp,
    EventoAtendimentoWhatsApp as Evento,
    MensagemAtendimentoWhatsApp,
    SituacaoAtendimento as S,
)

logger = logging.getLogger(__name__)

PARAM_INATIVIDADE = 'WHATSAPP_ATENDIMENTO_INATIVIDADE_HORAS'
INATIVIDADE_PADRAO_HORAS = 24
_TAMANHO_MAX_MENSAGEM = 4000

# (de, para, evento) permitidos
TRANSICOES = frozenset({
    (S.AUTOMATICO, S.AGUARDANDO, Evento.SOLICITADO),
    (S.AGUARDANDO, S.EM_ATENDIMENTO, Evento.ASSUMIDO),
    (S.EM_ATENDIMENTO, S.EM_ATENDIMENTO, Evento.TRANSFERIDO),
    (S.EM_ATENDIMENTO, S.ENCERRADO, Evento.ENCERRADO_MANUAL),
    (S.AGUARDANDO, S.ENCERRADO, Evento.ENCERRADO_INATIVIDADE),
    (S.EM_ATENDIMENTO, S.ENCERRADO, Evento.ENCERRADO_INATIVIDADE),
    (S.ENCERRADO, S.AUTOMATICO, Evento.RETOMADO_AUTOMATICO),
})


class TransicaoInvalida(Exception):
    """Mudança de situação fora das transições permitidas."""


class SemPermissaoAtendimento(PermissionDenied):
    """Usuário sem permissão de atendimento na imobiliária."""


# -----------------------------------------------------------------------------
# Permissões
# -----------------------------------------------------------------------------

def _admin_global(user):
    from core.models import usuario_tem_permissao_total
    return bool(user and user.is_authenticated and usuario_tem_permissao_total(user))


def imobiliarias_que_atende(user):
    """Imobiliárias em que o usuário pode atender (admin global: todas)."""
    from core.models import Imobiliaria
    if not user or not user.is_authenticated:
        return Imobiliaria.objects.none()
    if _admin_global(user):
        return Imobiliaria.objects.all()
    return Imobiliaria.objects.filter(
        acessos_usuarios__usuario=user,
        acessos_usuarios__ativo=True,
        acessos_usuarios__pode_atender_whatsapp=True,
    ).distinct()


def pode_atender(user, imobiliaria_id):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if _admin_global(user):
        return True
    from core.models import AcessoUsuario
    return AcessoUsuario.objects.filter(
        usuario=user, imobiliaria_id=imobiliaria_id, ativo=True, pode_atender_whatsapp=True,
    ).exists()


def atendentes_da_imobiliaria(imobiliaria_id):
    """Quem pode receber uma transferência: acesso ativo com permissão de atendimento."""
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(
        is_active=True,
        acessos__imobiliaria_id=imobiliaria_id,
        acessos__ativo=True,
        acessos__pode_atender_whatsapp=True,
    ).distinct().order_by('first_name', 'username')


def _exigir_permissao(user, atendimento):
    if not pode_atender(user, atendimento.imobiliaria_id):
        raise SemPermissaoAtendimento(
            'Você não tem permissão de atendimento no WhatsApp para esta imobiliária.')


# -----------------------------------------------------------------------------
# Máquina de estados
# -----------------------------------------------------------------------------

def _transicionar(atendimento, para, tipo, usuario=None, responsavel=None, agora=None):
    """Aplica a transição (já com a linha travada) e grava o evento."""
    de = atendimento.situacao_contato
    if (de, para, tipo) not in TRANSICOES:
        raise TransicaoInvalida(
            f'Transição não permitida: {S(de).label} → {S(para).label}.')
    agora = agora or timezone.now()
    anterior = atendimento.responsavel
    campos = ['atualizado_em']
    if para == S.AUTOMATICO:
        atendimento.retomado_em = agora
        campos.append('retomado_em')
    else:
        atendimento.situacao = para
        campos.append('situacao')
    if tipo in (Evento.ASSUMIDO, Evento.TRANSFERIDO):
        atendimento.responsavel = responsavel
        atendimento.ultima_atividade_em = agora
        campos += ['responsavel', 'ultima_atividade_em']
        if tipo == Evento.ASSUMIDO:
            atendimento.assumido_em = agora
            campos.append('assumido_em')
    if para == S.ENCERRADO:
        atendimento.encerrado_em = agora
        atendimento.motivo_encerramento = (
            AtendimentoWhatsApp.MOTIVO_INATIVIDADE if tipo == Evento.ENCERRADO_INATIVIDADE
            else AtendimentoWhatsApp.MOTIVO_MANUAL)
        campos += ['encerrado_em', 'motivo_encerramento']
    atendimento.save(update_fields=campos)
    Evento.objects.create(
        atendimento=atendimento, tipo=tipo, de_situacao=de, para_situacao=para,
        usuario=usuario, responsavel_anterior=anterior if tipo == Evento.TRANSFERIDO else None,
        responsavel=atendimento.responsavel, criado_em=agora,
    )
    return atendimento


def _travar(atendimento):
    return AtendimentoWhatsApp.objects.select_for_update().get(pk=atendimento.pk)


# -----------------------------------------------------------------------------
# Lado do comprador (robô)
# -----------------------------------------------------------------------------

def canal(config_wa):
    """Configuração de WhatsApp gravável como chave (None se não for uma do banco)."""
    return config_wa if isinstance(config_wa, ConfiguracaoWhatsApp) and config_wa.pk else None


def atendimento_aberto(config_wa, telefone, imobiliaria_ids=None):
    """
    Atendimento aberto para o contato neste canal. ``imobiliaria_ids`` restringe
    às imobiliárias da conversa (um atendimento aberto numa imobiliária não
    pausa a conversa com outra); ``None`` considera qualquer imobiliária.
    """
    qs = AtendimentoWhatsApp.objects.abertos().filter(
        numero_whatsapp=telefone, configuracao=canal(config_wa))
    if imobiliaria_ids is not None:
        qs = qs.filter(imobiliaria_id__in=list(imobiliaria_ids))
    return qs.order_by('solicitado_em', 'id').first()


def solicitar(*, imobiliaria, config_wa, telefone, comprador=None, contrato=None):
    """
    Abre o atendimento (automático → aguardando atendente). Devolve
    ``(atendimento, novo)``; se já houver um aberto para a chave, devolve esse.
    """
    chave = dict(imobiliaria=imobiliaria, configuracao=canal(config_wa), numero_whatsapp=telefone)
    existente = AtendimentoWhatsApp.objects.abertos().filter(**chave).first()
    if existente:
        return existente, False
    agora = timezone.now()
    try:
        with transaction.atomic():
            at = AtendimentoWhatsApp.objects.create(
                **chave, comprador=comprador, contrato=contrato,
                situacao=S.AGUARDANDO, solicitado_em=agora, ultima_atividade_em=agora,
            )
            Evento.objects.create(
                atendimento=at, tipo=Evento.SOLICITADO,
                de_situacao=S.AUTOMATICO, para_situacao=S.AGUARDANDO, criado_em=agora,
            )
    except IntegrityError:
        # Outra mensagem abriu o mesmo atendimento ao mesmo tempo.
        return AtendimentoWhatsApp.objects.abertos().get(**chave), False
    return at, True


def registrar_mensagem(atendimento, texto, tipo_msg='text'):
    """Guarda a mensagem do comprador para o atendente e renova a atividade."""
    agora = timezone.now()
    MensagemAtendimentoWhatsApp.objects.create(
        atendimento=atendimento, tipo=(tipo_msg or 'text')[:10],
        texto=(texto or '')[:_TAMANHO_MAX_MENSAGEM], recebida_em=agora,
    )
    AtendimentoWhatsApp.objects.filter(pk=atendimento.pk).update(ultima_atividade_em=agora)


# -----------------------------------------------------------------------------
# Lado da equipe
# -----------------------------------------------------------------------------

def assumir(atendimento, usuario):
    """Aguardando atendente → em atendimento; o usuário passa a ser o responsável."""
    _exigir_permissao(usuario, atendimento)
    with transaction.atomic():
        at = _travar(atendimento)
        return _transicionar(at, S.EM_ATENDIMENTO, Evento.ASSUMIDO,
                             usuario=usuario, responsavel=usuario)


def transferir(atendimento, usuario, destino):
    """Troca o responsável por outro usuário com permissão na mesma imobiliária."""
    _exigir_permissao(usuario, atendimento)
    if destino is None or not atendentes_da_imobiliaria(atendimento.imobiliaria_id).filter(
            pk=destino.pk).exists():
        raise SemPermissaoAtendimento(
            'O destino da transferência precisa ter permissão de atendimento nesta imobiliária.')
    with transaction.atomic():
        at = _travar(atendimento)
        if at.responsavel_id == destino.pk:
            raise TransicaoInvalida('O atendimento já está com este responsável.')
        return _transicionar(at, S.EM_ATENDIMENTO, Evento.TRANSFERIDO,
                             usuario=usuario, responsavel=destino)


def encerrar(atendimento, usuario):
    """Em atendimento → encerrado (manual) → atendimento automático."""
    _exigir_permissao(usuario, atendimento)
    with transaction.atomic():
        at = _travar(atendimento)
        _transicionar(at, S.ENCERRADO, Evento.ENCERRADO_MANUAL, usuario=usuario)
        _retomar_automatico(at)
    _avisar_comprador(
        at, '✅ Seu atendimento foi encerrado. Se precisar de algo, digite *menu* '
            'para ver as opções automáticas ou *0* para falar com um atendente.')
    return at


def prazo_inatividade():
    """Prazo de inatividade (``WHATSAPP_ATENDIMENTO_INATIVIDADE_HORAS``, padrão 24 h)."""
    from core.parametros import get_param
    try:
        horas = int(get_param(PARAM_INATIVIDADE, INATIVIDADE_PADRAO_HORAS))
    except (TypeError, ValueError):
        horas = INATIVIDADE_PADRAO_HORAS
    if horas <= 0:
        horas = INATIVIDADE_PADRAO_HORAS
    return datetime.timedelta(hours=horas)


def encerrar_inativos(agora=None):
    """Encerra os atendimentos abertos sem atividade dentro do prazo. Devolve quantos."""
    agora = agora or timezone.now()
    limite = agora - prazo_inatividade()
    total = 0
    ids = list(AtendimentoWhatsApp.objects.abertos().filter(
        ultima_atividade_em__lt=limite).values_list('pk', flat=True))
    for pk in ids:
        with transaction.atomic():
            at = AtendimentoWhatsApp.objects.select_for_update().get(pk=pk)
            # Releitura travada: uma mensagem pode ter chegado nesse meio-tempo.
            if not at.aberto or at.ultima_atividade_em >= limite:
                continue
            _transicionar(at, S.ENCERRADO, Evento.ENCERRADO_INATIVIDADE, agora=agora)
            _retomar_automatico(at, agora=agora)
        _avisar_comprador(
            at, '⏱ Seu atendimento foi encerrado por falta de interação. Se precisar, '
                'digite *menu* para ver as opções automáticas ou *0* para falar com um atendente.')
        total += 1
    return total


def _retomar_automatico(atendimento, agora=None):
    """Encerrado → atendimento automático; limpa o pedido guardado na conversa."""
    from notificacoes.models import SessaoConversaWhatsApp
    _transicionar(atendimento, S.AUTOMATICO, Evento.RETOMADO_AUTOMATICO, agora=agora)
    if AtendimentoWhatsApp.objects.abertos().filter(
            numero_whatsapp=atendimento.numero_whatsapp).exists():
        return
    for sessao in SessaoConversaWhatsApp.objects.select_for_update().filter(
            numero_whatsapp=atendimento.numero_whatsapp, ativo=True):
        dados = dict(sessao.dados or {})
        if dados.pop('atendimento_solicitado_em', None) is not None:
            sessao.dados = dados
            sessao.save(update_fields=['dados', 'atualizado_em'])


def _avisar_comprador(atendimento, texto):
    if not atendimento.configuracao_id:
        return
    try:
        from notificacoes.whatsapp_bot import WhatsAppBotService
        WhatsAppBotService()._responder(atendimento.numero_whatsapp, texto, atendimento.configuracao)
    except Exception:
        logger.exception('[AtendimentoWA] falha ao avisar o comprador do encerramento')
