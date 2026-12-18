"""
D34 (bug 35) — telas do vínculo verificado entre a conta do portal e
cadastros de comprador com o mesmo CPF/CNPJ em outras imobiliárias.

- Portal (comprador): ver os cadastros vinculados, pedir código, confirmar,
  pedir validação à imobiliária e revogar.
- Gestão (imobiliária): o administrador da imobiliária responsável pelo
  cadastro valida ou recusa pedidos pendentes e revoga vínculos; o
  administrador global (superusuário) só intervém com justificativa. Nada da
  conta de origem (nem a outra imobiliária, nem o outro cadastro) aparece
  para o administrador local.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.permissions import portal_rate_limit

from .models import VinculoCadastroPortal
from . import vinculos as svc

_SALT_CANDIDATO = 'portal-vinculo-cadastro'
_CANDIDATO_MAX_AGE = 60 * 60  # 1 h


def _acesso(request):
    acesso = getattr(request.user, 'acesso_comprador', None)
    if acesso is None or not acesso.ativo:
        return None
    return acesso


def _token_candidato(acesso, comprador_id):
    return signing.dumps({'a': acesso.pk, 'c': comprador_id}, salt=_SALT_CANDIDATO)


def _comprador_do_token(acesso, token):
    """ID do cadastro no token; o token só vale para a conta que o recebeu."""
    try:
        dados = signing.loads(token or '', salt=_SALT_CANDIDATO, max_age=_CANDIDATO_MAX_AGE)
    except signing.BadSignature:
        raise Http404
    if not isinstance(dados, dict) or dados.get('a') != acesso.pk:
        raise Http404
    return dados.get('c')


def _imobiliarias_do_cadastro(comprador, somente=None):
    """
    Imobiliárias de um cadastro (contratos e vínculo cadastral D17). Com
    ``somente``, só as desses IDs (escopo liberado pela aprovação, 13c).
    """
    from core.models import Imobiliaria
    qs = Imobiliaria.objects.filter(
        Q(contratos__comprador=comprador)
        | Q(vinculos_comprador__comprador=comprador)
    )
    if somente is not None:
        qs = qs.filter(pk__in=somente)
    return list(qs.distinct().order_by('nome').values_list('nome', flat=True))


# =============================================================================
# Portal do comprador
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_cadastros(request):
    acesso = _acesso(request)
    if acesso is None:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    # Pedido "aguardando código" parado expira na leitura (sem rotina agendada).
    svc.expirar_pedidos_vencidos(acesso=acesso)
    vinculos = list(
        VinculoCadastroPortal.objects.filter(acesso=acesso)
        .select_related('comprador', 'acesso__comprador')
        .prefetch_related('imobiliarias_aprovadas')
        .order_by('-solicitado_em')
    )
    for v in vinculos:
        # Verificado, mas o documento do cadastro mudou: não vale mais (RN-10).
        v.vigente = svc.vinculo_vigente(v)
        v.suspenso = v.status == v.STATUS_VERIFICADO and not v.vigente
        # O nome da outra imobiliária só aparece depois de verificado, e só o
        # das imobiliárias cujos contratos o vínculo libera.
        v.imobiliarias = (
            _imobiliarias_do_cadastro(v.comprador, svc.imobiliarias_liberadas(v))
            if v.vigente else []
        )
    candidatos = []
    for c in svc.candidatos(acesso):
        contatos = svc.contatos_mascarados(c)
        candidatos.append({
            'token': _token_candidato(acesso, c.pk),
            'email': contatos['email'],
            'whatsapp': contatos['whatsapp'],
        })
    for v in vinculos:
        if v.status == v.STATUS_AGUARDANDO_CODIGO:
            v.token = _token_candidato(acesso, v.comprador_id)
            v.contatos = svc.contatos_mascarados(v.comprador)

    return render(request, 'portal_comprador/meus_cadastros.html', {
        'comprador': acesso.comprador,
        'imobiliarias_principal': _imobiliarias_do_cadastro(acesso.comprador),
        'vinculos': vinculos,
        'candidatos': candidatos,
        'max_tentativas': svc.CODIGO_MAX_TENTATIVAS,
    })


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def solicitar_vinculo(request):
    acesso = _acesso(request)
    if acesso is None:
        return redirect('portal_comprador:login')
    comprador_id = _comprador_do_token(acesso, request.POST.get('cadastro'))
    canal = request.POST.get('canal', '')
    try:
        if canal == 'IMOBILIARIA':
            svc.pedir_validacao_imobiliaria(acesso, comprador_id, request.user, request=request)
            messages.success(
                request,
                'Pedido enviado. A imobiliária desse cadastro vai conferir seus dados; '
                'os contratos aparecem aqui depois da confirmação.')
        else:
            v = svc.solicitar_codigo(acesso, comprador_id, canal, request.user, request=request)
            messages.success(request, f'Enviamos um código para {v.destino_mascarado}.')
    except svc.ErroVinculo as e:
        messages.error(request, str(e))
    return redirect('portal_comprador:meus_cadastros')


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def confirmar_vinculo(request, vinculo_id):
    acesso = _acesso(request)
    if acesso is None:
        return redirect('portal_comprador:login')
    vinculo = get_object_or_404(VinculoCadastroPortal, pk=vinculo_id, acesso=acesso)
    try:
        svc.confirmar_codigo(vinculo, request.POST.get('codigo', ''), request=request)
        messages.success(request, 'Cadastro vinculado. Os contratos já aparecem em Meus contratos.')
    except svc.ErroVinculo as e:
        messages.error(request, str(e))
    return redirect('portal_comprador:meus_cadastros')


@login_required(login_url='portal_comprador:login')
@require_POST
def revogar_vinculo(request, vinculo_id):
    acesso = _acesso(request)
    if acesso is None:
        return redirect('portal_comprador:login')
    vinculo = get_object_or_404(VinculoCadastroPortal, pk=vinculo_id, acesso=acesso)
    try:
        # A tela envia a situação que mostrava: se a imobiliária decidiu nesse
        # meio-tempo, o pedido não é encerrado por engano (13a).
        svc.revogar(vinculo, request.user, 'Revogado pelo comprador no portal',
                    status_esperado=request.POST.get('situacao', ''), request=request)
        messages.success(request, 'Vínculo encerrado. Os contratos desse cadastro saíram do portal.')
    except svc.ErroVinculo as e:
        messages.error(request, str(e))
    return redirect('portal_comprador:meus_cadastros')


# =============================================================================
# Gestão (imobiliária do cadastro vinculado)
# =============================================================================

_FILTROS_GESTAO = {
    'pendentes': [VinculoCadastroPortal.STATUS_AGUARDANDO_IMOBILIARIA],
    'verificados': [VinculoCadastroPortal.STATUS_VERIFICADO],
    'encerrados': [VinculoCadastroPortal.STATUS_RECUSADO, VinculoCadastroPortal.STATUS_REVOGADO],
}


def _mascarar_documento(doc):
    doc = doc or ''
    if len(doc) >= 6:
        return '*' * (len(doc) - 6) + doc[-6:]
    return '***'


@login_required
def gestao_vinculos(request):
    if not svc.pode_decidir_vinculos(request.user):
        raise Http404
    filtro = request.GET.get('situacao', 'pendentes')
    if filtro not in _FILTROS_GESTAO and filtro != 'todos':
        filtro = 'pendentes'
    qs = svc.vinculos_da_imobiliaria(request.user)
    if filtro != 'todos':
        qs = qs.filter(status__in=_FILTROS_GESTAO[filtro])
    vinculos = list(
        qs.select_related('decidido_por', 'revogado_por', 'acesso__comprador')
        .prefetch_related('imobiliarias_aprovadas')
        .order_by('-solicitado_em')[:200]
    )
    locais = set(
        svc.vinculos_do_admin_local(request.user)
        .filter(pk__in=[v.pk for v in vinculos]).values_list('pk', flat=True)
    )
    global_ = svc.eh_administrador_global(request.user)
    minhas = set(svc.imobiliarias_administradas(request.user))
    for v in vinculos:
        v.documento_mascarado = _mascarar_documento(v.comprador.documento)
        # Fora do escopo local, só o administrador global chega aqui: intervenção.
        v.intervencao_global = v.pk not in locais
        v.suspenso = v.status == v.STATUS_VERIFICADO and not svc.vinculo_vigente(v)
        # Aprovação local: mostra para quais imobiliárias (do escopo de quem vê)
        # os contratos foram liberados.
        liberadas = svc.imobiliarias_liberadas(v) if v.status == v.STATUS_VERIFICADO else None
        v.liberadas_nomes = None
        if liberadas is not None:
            visiveis = liberadas if global_ else liberadas & minhas
            v.liberadas_nomes = sorted(i.nome for i in v.imobiliarias_aprovadas.all()
                                       if i.pk in visiveis)
    return render(request, 'portal_comprador/gestao_vinculos.html', {
        'vinculos': vinculos,
        'filtro': filtro,
        'administrador_global': svc.eh_administrador_global(request.user),
    })


def _vinculo_da_gestao(request, vinculo_id):
    if not svc.pode_decidir_vinculos(request.user):
        raise Http404
    return get_object_or_404(svc.vinculos_da_imobiliaria(request.user), pk=vinculo_id)


@login_required
@require_POST
def gestao_decidir_vinculo(request, vinculo_id, acao):
    vinculo = _vinculo_da_gestao(request, vinculo_id)
    motivo = request.POST.get('motivo', '')
    try:
        if acao == 'confirmar':
            svc.decidir(vinculo, request.user, confirmar=True, motivo=motivo, request=request)
            messages.success(request, 'Vínculo confirmado.')
        elif acao == 'recusar':
            svc.decidir(vinculo, request.user, confirmar=False, motivo=motivo, request=request)
            messages.success(request, 'Pedido recusado.')
        elif acao == 'revogar':
            svc.revogar_pela_gestao(vinculo, request.user, motivo, request=request)
            messages.success(request, 'Vínculo revogado.')
        else:
            raise Http404
    except svc.ErroVinculo as e:
        messages.error(request, str(e))
    return redirect('portal_gestao:vinculos')
