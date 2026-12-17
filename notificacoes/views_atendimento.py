"""
D35 (HU-19) — Tela da equipe para o atendimento humano no WhatsApp.

Fila "Aguardando atendente" e "Em atendimento" das imobiliárias em que o
usuário tem permissão de atendimento, com assumir, transferir, registrar a
resposta ao comprador e encerrar (com justificativa; obrigatória para quem
aguarda atendente).
O escopo é aplicado no servidor: atendimento de outra imobiliária dá 404.
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from notificacoes import atendimento_whatsapp as svc
from notificacoes.models import (
    AtendimentoWhatsApp, JustificativaEncerramento, SituacaoAtendimento,
)


def _atendimentos_do_usuario(user):
    return AtendimentoWhatsApp.objects.filter(
        imobiliaria__in=svc.imobiliarias_que_atende(user),
    ).select_related('imobiliaria', 'comprador', 'contrato', 'responsavel')


def _exigir_alguma_imobiliaria(user):
    if not svc.imobiliarias_que_atende(user).exists():
        raise PermissionDenied('Você não tem permissão de atendimento no WhatsApp.')


def _obter(request, pk):
    _exigir_alguma_imobiliaria(request.user)
    return get_object_or_404(_atendimentos_do_usuario(request.user), pk=pk)


@login_required
def atendimentos_lista(request):
    _exigir_alguma_imobiliaria(request.user)
    qs = _atendimentos_do_usuario(request.user)
    abertos = list(qs.abertos().order_by('solicitado_em', 'id'))
    for at in abertos:
        at.atendentes = list(svc.atendentes_da_imobiliaria(at.imobiliaria_id).exclude(
            pk=at.responsavel_id))
        at.total_mensagens = at.mensagens.count()
    return render(request, 'notificacoes/atendimentos_whatsapp.html', {
        'aguardando': [a for a in abertos if a.situacao == SituacaoAtendimento.AGUARDANDO],
        'em_atendimento': [a for a in abertos if a.situacao == SituacaoAtendimento.EM_ATENDIMENTO],
        'encerrados': qs.filter(situacao=SituacaoAtendimento.ENCERRADO).order_by(
            '-encerrado_em')[:20],
        'prazo_horas': int(svc.prazo_inatividade().total_seconds() // 3600),
        'justificativas': JustificativaEncerramento.choices,
    })


@login_required
def atendimento_detalhe(request, pk):
    at = _obter(request, pk)
    return render(request, 'notificacoes/atendimento_whatsapp_detalhe.html', {
        'at': at,
        'eventos': at.eventos.select_related('usuario', 'responsavel', 'responsavel_anterior'),
        'mensagens': at.mensagens.all(),
        'atendentes': svc.atendentes_da_imobiliaria(at.imobiliaria_id).exclude(
            pk=at.responsavel_id),
        'pode_agir': svc.pode_atender(request.user, at.imobiliaria_id),
        'justificativas': JustificativaEncerramento.choices,
    })


def _executar(request, acao, *args):
    try:
        acao(*args)
        return True
    except svc.TransicaoInvalida as e:
        messages.error(request, str(e))
    except svc.SemPermissaoAtendimento as e:
        messages.error(request, str(e))
    except svc.JustificativaInvalida as e:
        messages.error(request, str(e))
    return False


def _voltar(request, at):
    if request.POST.get('voltar') == 'detalhe':
        return redirect('notificacoes:atendimento_detalhe', pk=at.pk)
    return redirect('notificacoes:atendimentos')


@login_required
@require_POST
def atendimento_assumir(request, pk):
    at = _obter(request, pk)
    if _executar(request, svc.assumir, at, request.user):
        messages.success(request, 'Atendimento assumido. Você é o responsável.')
    return _voltar(request, at)


@login_required
@require_POST
def atendimento_transferir(request, pk):
    at = _obter(request, pk)
    try:
        destino = get_user_model().objects.get(pk=int(request.POST.get('destino', '')))
    except (TypeError, ValueError, get_user_model().DoesNotExist):
        destino = None
    if destino is None:
        messages.error(request, 'Escolha para quem transferir o atendimento.')
    elif _executar(request, svc.transferir, at, request.user, destino):
        nome = destino.get_full_name() or destino.get_username()
        messages.success(request, f'Atendimento transferido para {nome}.')
    return _voltar(request, at)


@login_required
@require_POST
def atendimento_responder(request, pk):
    at = _obter(request, pk)
    if _executar(request, svc.registrar_resposta, at, request.user):
        messages.success(request, 'Resposta registrada. Agora o atendimento aguarda o comprador.')
    return _voltar(request, at)


@login_required
@require_POST
def atendimento_encerrar(request, pk):
    at = _obter(request, pk)
    if _executar(request, svc.encerrar, at, request.user,
                 request.POST.get('justificativa', ''), request.POST.get('justificativa_texto', '')):
        messages.success(request, 'Atendimento encerrado. O atendimento automático foi retomado.')
    return _voltar(request, at)

