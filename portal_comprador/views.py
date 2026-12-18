"""
Views do Portal do Comprador

Funcionalidades:
- Auto-cadastro por CPF/CNPJ
- Login/Logout
- Dashboard com contratos
- Visualização de boletos (pagos e a pagar)
- Atualização de dados pessoais
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, FileResponse
from django.views.decorators.http import require_POST, require_GET
from django.utils import timezone
from django.core.paginator import Paginator
from django.core.cache import cache
from django.conf import settings
from django.urls import reverse
from django.db.models import Sum, Count, Q
from decimal import Decimal
from datetime import timedelta
import logging

from contratos.models import Contrato, StatusContrato
from core.permissions import portal_rate_limit
from core.utils.rede import ip_do_cliente
from . import seguranca
from financeiro.models import Parcela, StatusBoleto
from financeiro.services.valor_atualizado import (
    compoe_saldo_em_aberto, q_saldo_em_aberto, q_vencidas_em_aberto,
    valor_atualizado, valor_atualizado_parcela,
)

from .models import AcessoComprador, LogAcessoComprador
from .forms import (
    AutoCadastroForm, LoginCompradorForm,
    DadosPessoaisForm, AlterarSenhaCompradorForm
)

logger = logging.getLogger(__name__)


def get_client_ip(request):
    """IP real do cliente (X-Forwarded-For lido da direita; ver core.utils.rede)."""
    return ip_do_cliente(request)


def registrar_log_acesso(request, acesso_comprador, pagina=''):
    """Registra um log de acesso"""
    LogAcessoComprador.objects.create(
        acesso_comprador=acesso_comprador,
        ip_acesso=get_client_ip(request),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
        pagina_acessada=pagina
    )


def get_comprador_from_request(request):
    """Obtém o comprador do usuário logado"""
    if not request.user.is_authenticated:
        return None
    try:
        acesso = request.user.acesso_comprador
        if not acesso.ativo:
            return None
        return acesso.comprador
    except (AttributeError, AcessoComprador.DoesNotExist):
        return None


def _cadastros_da_conta(request):
    """
    D34: IDs dos cadastros de comprador que a conta enxerga — o cadastro com
    que a conta foi criada e os cadastros de outras imobiliárias com vínculo
    VERIFICADO. Pendente, recusado ou revogado não entra; a coincidência de
    CPF/CNPJ sozinha não libera nada. Calculado uma vez por requisição.
    """
    ids = getattr(request, '_portal_cadastros', None)
    if ids is None:
        from .vinculos import cadastros_da_conta
        acesso = getattr(request.user, 'acesso_comprador', None) if request.user.is_authenticated else None
        ids = cadastros_da_conta(acesso)
        request._portal_cadastros = ids
    return ids


# HU-21: parcela de contrato cancelado não é cobrada pela operação. No portal ela
# não aparece como obrigação (atraso, a vencer) nem oferece meios de pagamento.
# D32: é a seleção compartilhada do saldo em aberto (painel, listagem,
# relatório, WhatsApp): parcela não paga de contrato não cancelado; o estado
# do boleto não tira a parcela.
_EM_ABERTO = q_saldo_em_aberto()


def _parcelas_do_comprador(cadastros):
    """
    Parcelas de todos os contratos do comprador (e só dele). O PDF guardado no
    banco não é carregado: basta saber se existe.
    """
    from django.db.models import BooleanField, ExpressionWrapper
    return (
        Parcela.objects.filter(contrato__comprador_id__in=cadastros)
        .select_related('contrato', 'contrato__imovel', 'contrato__imobiliaria')
        .defer('boleto_pdf_db')
        .annotate(tem_pdf_db=ExpressionWrapper(
            Q(boleto_pdf_db__isnull=False), output_field=BooleanField()))
    )


def _preparar_pagamento(parcelas, hoje):
    """
    Anexa a cada parcela o que a tela precisa para pagar (HU-21): a situação
    (mesma regra do link público, HU-13), o valor de hoje quando vencida e se há
    PDF para baixar.

    D32: o valor de hoje da vencida (principal + multa + juros) vem do cálculo
    compartilhado com o painel, a listagem e a carteira, na data `hoje`. Vale
    para toda parcela vencida do saldo em aberto, também quando o boleto foi
    cancelado ou ainda não foi emitido (o boleto não muda o que é devido).
    """
    from financeiro.services.boleto_publico import situacao_publica
    for p in parcelas:
        p.situacao = situacao_publica(p, hoje)
        p.valor_atualizado = (
            valor_atualizado_parcela(p, hoje)
            if compoe_saldo_em_aberto(p) and p.data_vencimento < hoje else None
        )
        p.tem_pdf = bool(getattr(p, 'tem_pdf_db', False)) or bool(p.boleto_pdf)
    return parcelas


def _pdf_do_boleto(parcela):
    """Conteúdo do PDF do boleto: banco primeiro (ambiente efêmero), depois arquivo."""
    if parcela.boleto_pdf_db:
        return bytes(parcela.boleto_pdf_db)
    if parcela.boleto_pdf:
        try:
            with parcela.boleto_pdf.open('rb') as f:
                return f.read()
        except Exception as e:
            logger.exception('Erro ao abrir PDF do boleto parcela pk=%s: %s', parcela.pk, e)
    return None


# =============================================================================
# AUTENTICAÇÃO
# =============================================================================

MENSAGEM_CADASTRO = (
    'Se os dados conferirem, enviaremos um link de confirmação para o e-mail do '
    'cadastro. Se não receber em alguns minutos, fale com a imobiliária.'
)
MENSAGEM_LOGIN_BLOQUEADO = (
    'Muitas tentativas de acesso para este CPF/CNPJ. Aguarde 15 minutos e tente novamente.'
)
MENSAGEM_REENVIO = (
    'Se houver conta aguardando confirmação para este CPF/CNPJ, enviaremos um novo '
    'link para o e-mail do cadastro.'
)
MENSAGEM_MUITAS_TENTATIVAS = 'Muitas tentativas. Aguarde alguns minutos e tente novamente.'

# Limites (tentativas, janela em segundos) por IP real e por documento.
LIMITE_CADASTRO_IP = (10, 3600)
LIMITE_CADASTRO_DOC = (5, 3600)
LIMITE_ESQUECI_IP = (10, 3600)
LIMITE_ESQUECI_DOC = (3, 3600)
LIMITE_REENVIO_IP = (10, 3600)
LIMITE_REENVIO_DOC = (3, 3600)


def _limite(nome, chave, limite):
    return seguranca.limite_excedido(f'{nome}:{chave}', *limite)


def _criar_conta_pendente(request, cleaned):
    """
    Cria a conta pendente (sem login) e manda a confirmação ao e-mail do
    cadastro; se a conta já existe, avisa o dono. Nada disso aparece na tela.
    """
    from django.db import IntegrityError, transaction

    documento = cleaned['documento']
    comprador = cleaned['comprador']
    existente = cleaned['acesso_existente']
    username = f'comprador_{documento}'

    if existente is not None:
        seguranca.enviar_aviso_conta_existente(request, existente)
        return
    if comprador is None or User.objects.filter(username=username).exists():
        return

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                email=comprador.email,
                password=cleaned['senha'],
                first_name=comprador.nome.split()[0] if comprador.nome else '',
                last_name=' '.join(comprador.nome.split()[1:]) if comprador.nome else '',
            )
            # Pendente até o comprador provar que controla o e-mail do cadastro.
            acesso = AcessoComprador.objects.create(
                comprador=comprador, usuario=user, email_verificado=False,
            )
    except IntegrityError:  # pedido simultâneo para o mesmo documento
        return

    seguranca.enviar_confirmacao_conta(request, acesso)
    registrar_log_acesso(request, acesso, 'auto_cadastro')


def auto_cadastro(request):
    """
    Auto-cadastro do comprador (CPF/CNPJ, e-mail do cadastro e senha).

    Não entra logado: a conta fica pendente até a confirmação pelo link
    enviado ao e-mail do cadastro da imobiliária (``Comprador.email``). A
    resposta é a mesma para todo pedido com formato válido — não revela se o
    documento tem contrato, e-mail ou conta.
    """
    if request.user.is_authenticated:
        if hasattr(request.user, 'acesso_comprador'):
            return redirect('portal_comprador:dashboard')
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = AutoCadastroForm(request.POST)
        if _limite('cadastro:ip', ip_do_cliente(request) or 'sem-ip', LIMITE_CADASTRO_IP):
            messages.error(request, MENSAGEM_MUITAS_TENTATIVAS)
            return render(request, 'portal_comprador/auto_cadastro.html',
                          {'form': AutoCadastroForm()})
        if form.is_valid():
            documento = form.cleaned_data['documento']
            if not _limite('cadastro:doc', seguranca.chave_documento(documento),
                           LIMITE_CADASTRO_DOC):
                _criar_conta_pendente(request, form.cleaned_data)
            messages.success(request, MENSAGEM_CADASTRO)
            return redirect('portal_comprador:login')
        for error in form.non_field_errors():
            messages.error(request, error)
    else:
        form = AutoCadastroForm()

    return render(request, 'portal_comprador/auto_cadastro.html', {'form': form})


def login_comprador(request):
    """
    Login do comprador por CPF/CNPJ e senha.

    - 5 tentativas por minuto por IP real;
    - 10 falhas em 15 min para o mesmo documento bloqueiam o documento por
      15 min (mesma mensagem exista ou não a conta);
    - conta com e-mail não confirmado não entra (oferece reenviar o link).
    """
    if request.user.is_authenticated:
        if hasattr(request.user, 'acesso_comprador'):
            return redirect('portal_comprador:dashboard')
        return redirect('core:dashboard')

    contexto = {}
    if request.method == 'POST':
        # Rate limit: 5 falhas por IP numa janela de 60 s contada da primeira
        # falha (janela fixa por relógio deixaria até 10 seguidas na virada
        # do minuto).
        ip = get_client_ip(request) or 'sem-ip'
        rl_nome = f'portal_login_ip:{ip}'
        if cache.get(f'portal_rl:{rl_nome}', 0) >= 5:
            messages.error(request, 'Muitas tentativas de login. Aguarde 1 minuto e tente novamente.')
            return render(request, 'portal_comprador/login.html', {'form': LoginCompradorForm()})

        form = LoginCompradorForm(request.POST)
        if form.is_valid():
            documento = form.cleaned_data['documento']
            senha = form.cleaned_data['senha']

            if seguranca.documento_bloqueado(documento):
                messages.error(request, MENSAGEM_LOGIN_BLOQUEADO)
                return render(request, 'portal_comprador/login.html', {'form': form})

            username = f'comprador_{documento}'
            user = authenticate(request, username=username, password=senha)

            if user is not None:
                acesso = getattr(user, 'acesso_comprador', None)
                if acesso is not None and not acesso.ativo:
                    messages.error(request, 'Acesso ao portal foi desativado. Entre em contato com o suporte.')
                elif acesso is not None and not acesso.email_verificado:
                    messages.warning(
                        request,
                        'Confirme sua conta pelo link enviado ao e-mail do cadastro antes '
                        'de entrar. Não recebeu? Peça um novo link abaixo.',
                    )
                    contexto['reenviar_documento'] = documento
                else:
                    login(request, user)
                    seguranca.limpar_falhas_login(documento)
                    if acesso is not None:
                        acesso.registrar_acesso()
                        registrar_log_acesso(request, acesso, 'login')
                    messages.success(request, 'Bem-vindo de volta!')
                    return redirect('portal_comprador:dashboard')
            else:
                # Incrementa contadores apenas em falha
                seguranca.limite_excedido(rl_nome, 5, 60)
                seguranca.registrar_falha_login(documento)
                messages.error(request, 'CPF/CNPJ ou senha inválidos.')
    else:
        form = LoginCompradorForm()

    contexto['form'] = form
    return render(request, 'portal_comprador/login.html', contexto)


def logout_comprador(request):
    """Logout do comprador: só por POST (com CSRF). GET volta ao painel."""
    if request.method != 'POST':
        return redirect('portal_comprador:dashboard')
    logout(request)
    messages.info(request, 'Você saiu do portal.')
    return redirect('portal_comprador:login')


# =============================================================================
# DASHBOARD
# =============================================================================

@login_required(login_url='portal_comprador:login')
def dashboard(request):
    """
    Dashboard do comprador.

    Mostra:
    - Resumo dos contratos
    - Próximas parcelas a vencer
    - Parcelas em atraso
    - Dados do comprador
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    hoje = timezone.localdate()  # D32: mesma data de referência das outras telas

    # Contratos do comprador
    contratos = Contrato.objects.filter(
        comprador_id__in=_cadastros_da_conta(request),
        status=StatusContrato.ATIVO
    ).select_related('imovel', 'imobiliaria')

    # Estatísticas gerais
    stats_contratos = contratos.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_total'),
    )

    # Todas as parcelas do comprador
    parcelas = _parcelas_do_comprador(_cadastros_da_conta(request))

    # HU-21: pendentes e vencidas contam só contratos que continuam cobrados.
    stats_parcelas = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=_EM_ABERTO),
        vencidas=Count('id', filter=_EM_ABERTO & Q(data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual'),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=_EM_ABERTO),
        valor_vencido=Sum('valor_atual', filter=_EM_ABERTO & Q(data_vencimento__lt=hoje)),
    )

    abertas = parcelas.filter(_EM_ABERTO)

    # D32: total em atraso para pagar hoje (principal + multa + juros), com a
    # mesma seleção e o mesmo cálculo do painel da imobiliária.
    from financeiro.services.valor_atualizado import parcelas_para_calculo
    vencido_atualizado = valor_atualizado(
        parcelas_para_calculo(parcelas.filter(q_vencidas_em_aberto(hoje))).iterator(),
        hoje)

    # Próximas parcelas a vencer (próximos 30 dias)
    proximas_parcelas = list(abertas.filter(
        data_vencimento__gte=hoje,
        data_vencimento__lte=hoje + timedelta(days=30)
    ).order_by('data_vencimento', 'contrato__numero_contrato')[:5])

    # Parcelas em atraso
    parcelas_atrasadas = _preparar_pagamento(list(abertas.filter(
        data_vencimento__lt=hoje
    ).order_by('data_vencimento', 'contrato__numero_contrato')[:10]), hoje)

    # HU-21: a próxima obrigação é a parcela em atraso mais antiga; sem atraso,
    # a próxima a vencer (em qualquer data). Vem com os meios de pagamento.
    proxima_obrigacao = (
        parcelas_atrasadas[0] if parcelas_atrasadas
        else abertas.filter(data_vencimento__gte=hoje)
        .order_by('data_vencimento', 'contrato__numero_contrato').first()
    )
    if proxima_obrigacao is not None and not hasattr(proxima_obrigacao, 'situacao'):
        _preparar_pagamento([proxima_obrigacao], hoje)

    # Últimos pagamentos
    ultimos_pagamentos = parcelas.filter(
        pago=True
    ).order_by('-data_pagamento')[:5]

    # Registrar acesso
    if hasattr(request.user, 'acesso_comprador'):
        registrar_log_acesso(request, request.user.acesso_comprador, 'dashboard')

    context = {
        'comprador': comprador,
        'contratos': contratos,
        'stats_contratos': stats_contratos,
        'stats_parcelas': stats_parcelas,
        'proximas_parcelas': proximas_parcelas,
        'parcelas_atrasadas': parcelas_atrasadas,
        'vencido_atualizado': vencido_atualizado,
        'proxima_obrigacao': proxima_obrigacao,
        'ultimos_pagamentos': ultimos_pagamentos,
        'hoje': hoje,
    }
    return render(request, 'portal_comprador/dashboard.html', context)


# =============================================================================
# CONTRATOS
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_contratos(request):
    """
    Lista os contratos da conta (D34): imobiliária, contrato, imóvel e
    situação, com filtro por imobiliária. Entram o cadastro próprio e os
    cadastros de outras imobiliárias já verificados.
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    todos = Contrato.objects.filter(
        comprador_id__in=_cadastros_da_conta(request)
    ).select_related('imovel', 'imobiliaria')

    # Filtro por imobiliária: só aceita imobiliária de um contrato da conta;
    # valor inválido ou de fora é ignorado (mostra todos).
    imobiliarias = sorted(
        {c.imobiliaria for c in todos if c.imobiliaria_id},
        key=lambda i: (i.nome or '').lower(),
    )
    imobiliaria_id = None
    try:
        _iid = int(request.GET.get('imobiliaria') or 0)
    except (TypeError, ValueError):
        _iid = 0
    if any(i.pk == _iid for i in imobiliarias):
        imobiliaria_id = _iid

    contratos = todos
    if imobiliaria_id:
        contratos = contratos.filter(imobiliaria_id=imobiliaria_id)
    contratos = contratos.annotate(
        total_parcelas=Count('parcelas'),
        parcelas_pagas=Count('parcelas', filter=Q(parcelas__pago=True)),
    ).order_by('imobiliaria__nome', '-data_contrato')

    from .vinculos import candidatos
    context = {
        'comprador': comprador,
        'contratos': contratos,
        'imobiliarias': imobiliarias,
        'imobiliaria_id': imobiliaria_id,
        'tem_cadastros_para_vincular': candidatos(request.user.acesso_comprador).exists(),
    }
    return render(request, 'portal_comprador/meus_contratos.html', context)


@login_required(login_url='portal_comprador:login')
def detalhe_contrato(request, contrato_id):
    """Exibe detalhes de um contrato do comprador"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(
        Contrato.objects.select_related('imovel', 'imobiliaria'),
        pk=contrato_id,
        comprador_id__in=_cadastros_da_conta(request)
    )

    hoje = timezone.localdate()  # D32: mesma data de referência das outras telas

    # Parcelas do contrato
    parcelas = contrato.parcelas.all().order_by('numero_parcela')

    # D32: pendentes e vencidas pela seleção compartilhada do saldo em aberto.
    stats_parcelas = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=_EM_ABERTO),
        vencidas=Count('id', filter=q_vencidas_em_aberto(hoje)),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=_EM_ABERTO),
    )

    # Intermediárias (se existirem)
    intermediarias = []
    if hasattr(contrato, 'intermediarias'):
        intermediarias = contrato.intermediarias.all().order_by('numero_sequencial')

    # Resumo financeiro
    resumo_financeiro = {}
    if hasattr(contrato, 'get_resumo_financeiro'):
        resumo_financeiro = contrato.get_resumo_financeiro()

    context = {
        'comprador': comprador,
        'contrato': contrato,
        'parcelas': parcelas,
        'stats_parcelas': stats_parcelas,
        'intermediarias': intermediarias,
        'resumo_financeiro': resumo_financeiro,
        'progresso': contrato.calcular_progresso() if hasattr(contrato, 'calcular_progresso') else 0,
        'hoje': hoje,
    }
    return render(request, 'portal_comprador/detalhe_contrato.html', context)


# =============================================================================
# BOLETOS
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_boletos(request):
    """
    Lista todos os boletos do comprador.

    Permite filtrar por:
    - Status (a pagar, pagos, vencidos)
    - Contrato
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    hoje = timezone.localdate()  # D32: mesma data de referência das outras telas

    # Filtros
    status_filtro = request.GET.get('status', 'todos')
    if status_filtro not in ('todos', 'a_pagar', 'vencidos', 'pagos'):
        status_filtro = 'todos'

    # Lista de contratos para o filtro (só os do comprador)
    contratos = list(
        Contrato.objects.filter(comprador_id__in=_cadastros_da_conta(request))
        .select_related('imovel').order_by('numero_contrato')
    )
    # HU-21: o filtro por contrato só aceita contrato do próprio comprador; um
    # valor inválido ou de outro comprador é ignorado (mostra todos os seus).
    contrato_id = None
    contrato_selecionado = None
    try:
        _cid = int(request.GET.get('contrato') or 0)
    except (TypeError, ValueError):
        _cid = 0
    for c in contratos:
        if c.pk == _cid:
            contrato_id, contrato_selecionado = c.pk, c
            break

    # Base queryset
    base = _parcelas_do_comprador(_cadastros_da_conta(request))
    if contrato_id:
        base = base.filter(contrato_id=contrato_id)

    # Aplicar filtro de status (a pagar e vencidos: o mais urgente primeiro)
    parcelas = base.order_by('-data_vencimento', 'contrato__numero_contrato')
    if status_filtro == 'a_pagar':
        parcelas = base.filter(_EM_ABERTO, data_vencimento__gte=hoje).order_by(
            'data_vencimento', 'contrato__numero_contrato')
    elif status_filtro == 'vencidos':
        parcelas = base.filter(_EM_ABERTO, data_vencimento__lt=hoje).order_by(
            'data_vencimento', 'contrato__numero_contrato')
    elif status_filtro == 'pagos':
        parcelas = base.filter(pago=True)

    # Estatísticas do recorte (contrato escolhido ou todos) em uma consulta
    _stats_qs = base.aggregate(
        total=Count('id'),
        a_pagar=Count('id', filter=_EM_ABERTO & Q(data_vencimento__gte=hoje)),
        vencidos=Count('id', filter=_EM_ABERTO & Q(data_vencimento__lt=hoje)),
        pagos=Count('id', filter=Q(pago=True)),
    )
    stats = {
        'total':  _stats_qs['total'] or 0,
        'a_pagar': _stats_qs['a_pagar'] or 0,
        'vencidos': _stats_qs['vencidos'] or 0,
        'pagos':  _stats_qs['pagos'] or 0,
    }

    paginator = Paginator(parcelas, 20)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    # HU-21: situação, meios de pagamento e o último comprovante de cada parcela
    page_obj.object_list = list(page_obj.object_list)
    _preparar_pagamento(page_obj.object_list, hoje)
    from .models import ComprovantePagamentoUpload
    ultimos = {}
    for comp in (
        ComprovantePagamentoUpload.objects
        .filter(parcela__in=[p.pk for p in page_obj.object_list],
                parcela__contrato__comprador_id__in=_cadastros_da_conta(request))
        .order_by('parcela_id', '-criado_em', '-pk')
    ):
        ultimos.setdefault(comp.parcela_id, comp)
    for p in page_obj.object_list:
        p.ultimo_comprovante = ultimos.get(p.pk)

    context = {
        'comprador': comprador,
        'parcelas': page_obj,
        'page_obj': page_obj,
        'contratos': contratos,
        'status_filtro': status_filtro,
        'contrato_id': contrato_id,
        'contrato_selecionado': contrato_selecionado,
        'stats': stats,
        'hoje': hoje,
    }
    return render(request, 'portal_comprador/meus_boletos.html', context)


def _servir_pdf_do_comprador(request, parcela_id, inline):
    """
    PDF do boleto de uma parcela do comprador autenticado (HU-21).
    - Só parcelas do próprio comprador (outra → 404).
    - Boleto pago, cancelado ou de contrato encerrado não é servido: evita um
      pagamento indevido (mesma regra do link público, HU-13).
    - O PDF guardado no banco vale tanto quanto o arquivo.
    """
    from financeiro.services.boleto_publico import situacao_publica

    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    parcela = get_object_or_404(
        Parcela.objects.select_related('contrato'),
        pk=parcela_id,
        contrato__comprador_id__in=_cadastros_da_conta(request)
    )

    situacao = situacao_publica(parcela)
    if not situacao['pode_pagar'] and situacao['codigo'] != 'NAO_EMITIDO':
        msg = f"{situacao['titulo']}. {situacao['mensagem']}"
        if inline:
            return HttpResponse(msg, status=410)
        messages.warning(request, msg)
        return redirect('portal_comprador:meus_boletos')

    conteudo = _pdf_do_boleto(parcela)
    if not conteudo:
        if inline:
            return HttpResponse('Boleto não disponível', status=404)
        messages.error(request, 'O PDF deste boleto ainda não está disponível. Tente mais tarde '
                                'ou fale com a imobiliária.')
        return redirect('portal_comprador:meus_boletos')

    if hasattr(request.user, 'acesso_comprador'):
        pagina = 'visualizar_boleto' if inline else 'download_boleto'
        registrar_log_acesso(request, request.user.acesso_comprador, f'{pagina}_{parcela_id}')

    response = HttpResponse(conteudo, content_type='application/pdf')
    if inline:
        response['Content-Disposition'] = 'inline'
    else:
        response['Content-Disposition'] = (
            f'attachment; filename="boleto_{parcela.contrato.numero_contrato}_'
            f'{parcela.numero_parcela}.pdf"'
        )
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required(login_url='portal_comprador:login')
def download_boleto(request, parcela_id):
    """Download do PDF do boleto"""
    return _servir_pdf_do_comprador(request, parcela_id, inline=False)


@login_required(login_url='portal_comprador:login')
def visualizar_boleto(request, parcela_id):
    """Visualização inline do boleto"""
    return _servir_pdf_do_comprador(request, parcela_id, inline=True)


# =============================================================================
# DADOS PESSOAIS
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_dados(request):
    """
    View para visualização e atualização de dados pessoais.

    O comprador pode atualizar apenas:
    - Endereço de correspondência
    - E-mail (com a senha atual; só vale depois da confirmação pelo link
      enviado ao novo endereço, e o endereço atual é avisado)
    - Telefone/Celular
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    if request.method == 'POST':
        form = DadosPessoaisForm(request.POST, instance=comprador, usuario=request.user)
        if form.is_valid():
            # Impedir alteração do nome (segurança extra)
            form.instance.nome = comprador.nome
            form.save()  # o e-mail gravado continua o atual (ver o formulário)
            if form.novo_email:
                acesso = request.user.acesso_comprador
                seguranca.enviar_confirmacao_troca_email(request, acesso, form.novo_email)
                seguranca.enviar_aviso_troca_email(request, acesso, form.novo_email)
                messages.success(
                    request,
                    'Dados atualizados. Para trocar o e-mail, abra o link de confirmação '
                    'que enviamos ao novo endereço; até lá o e-mail atual continua valendo.',
                )
            else:
                messages.success(request, 'Dados atualizados com sucesso!')
            return redirect('portal_comprador:meus_dados')
        else:
            messages.error(request, 'Corrija os erros abaixo.')
    else:
        form = DadosPessoaisForm(instance=comprador, usuario=request.user)

    context = {
        'comprador': comprador,
        'form': form,
    }
    return render(request, 'portal_comprador/meus_dados.html', context)


@login_required(login_url='portal_comprador:login')
def alterar_senha(request):
    """View para alteração de senha"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    if request.method == 'POST':
        form = AlterarSenhaCompradorForm(request.POST)
        if form.is_valid():
            user = request.user
            if user.check_password(form.cleaned_data['senha_atual']):
                user.set_password(form.cleaned_data['nova_senha'])
                user.save()
                update_session_auth_hash(request, user)  # Mantém logado
                messages.success(request, 'Senha alterada com sucesso!')
                return redirect('portal_comprador:meus_dados')
            else:
                messages.error(request, 'Senha atual incorreta.')
    else:
        form = AlterarSenhaCompradorForm()

    context = {
        'comprador': comprador,
        'form': form,
    }
    return render(request, 'portal_comprador/alterar_senha.html', context)


# =============================================================================
# RECUPERAÇÃO DE SENHA
# =============================================================================

MENSAGEM_ESQUECI_SENHA = (
    'Se este documento tiver conta no portal com e-mail cadastrado, você receberá '
    'as instruções para redefinir a senha. Se não receber, procure a imobiliária.'
)


def _acesso_do_documento(documento):
    """Conta do portal do documento (o usuário é ``comprador_<documento>``)."""
    return (
        AcessoComprador.objects.select_related('usuario', 'comprador')
        .filter(usuario__username=f'comprador_{documento}').first()
    )


def esqueci_senha(request):
    """
    Solicita redefinição de senha por CPF/CNPJ (envio só por POST).
    Envia ao e-mail do cadastro um link de uso único, válido por 1 hora.
    Resposta neutra; limite por IP real e por documento.
    """
    if request.user.is_authenticated and hasattr(request.user, 'acesso_comprador'):
        return redirect('portal_comprador:dashboard')

    from .forms import EsqueciSenhaForm
    if request.method == 'POST':
        if _limite('esqueci:ip', ip_do_cliente(request) or 'sem-ip', LIMITE_ESQUECI_IP):
            messages.error(request, MENSAGEM_MUITAS_TENTATIVAS)
            return render(request, 'portal_comprador/esqueci_senha.html',
                          {'form': EsqueciSenhaForm()})
        form = EsqueciSenhaForm(request.POST)
        if form.is_valid():
            acesso = form.cleaned_data.get('acesso')
            excedeu = _limite('esqueci:doc',
                              seguranca.chave_documento(form.cleaned_data['documento']),
                              LIMITE_ESQUECI_DOC)
            if acesso is not None and not excedeu:
                seguranca.enviar_redefinicao_senha(request, acesso)
            # HU-21: resposta única, exista ou não conta para o documento.
            messages.success(request, MENSAGEM_ESQUECI_SENHA)
            return redirect('portal_comprador:login')
    else:
        form = EsqueciSenhaForm()

    return render(request, 'portal_comprador/esqueci_senha.html', {'form': form})


def redefinir_senha(request, uidb64, token):
    """
    Define nova senha usando o link enviado por e-mail. O token (gerador do
    Django, sem a senha no link) expira em 1 hora e deixa de valer ao trocar
    a senha. Como o link foi ao e-mail do cadastro, também confirma a conta.
    """
    from django.utils.encoding import force_str
    from django.utils.http import urlsafe_base64_decode
    from .forms import RedefinirSenhaForm

    acesso = None
    try:
        uid = int(force_str(urlsafe_base64_decode(uidb64)))
        acesso = _acesso_do_usuario(uid)
    except (TypeError, ValueError, OverflowError):
        acesso = None
    if acesso is None or not seguranca.token_redefinicao.check_token(acesso.usuario, token):
        messages.error(request, 'Link inválido ou expirado. Solicite um novo link.')
        return redirect('portal_comprador:esqueci_senha')

    if request.method == 'POST':
        form = RedefinirSenhaForm(request.POST)
        if form.is_valid():
            acesso.usuario.set_password(form.cleaned_data['nova_senha'])
            acesso.usuario.save()
            if not acesso.email_verificado and (acesso.comprador.email or '').strip():
                seguranca.marcar_verificado(acesso)
            seguranca.limpar_falhas_login(seguranca.documento_da_conta(acesso))
            messages.success(request, 'Senha redefinida com sucesso! Faça login com a nova senha.')
            return redirect('portal_comprador:login')
    else:
        form = RedefinirSenhaForm()

    return render(request, 'portal_comprador/redefinir_senha.html', {
        'form': form,
    })


def _acesso_do_usuario(user_pk):
    return (
        AcessoComprador.objects.select_related('usuario', 'comprador')
        .filter(usuario_id=user_pk).first()
    )


# =============================================================================
# CONFIRMAÇÃO DA CONTA E DO E-MAIL
# =============================================================================

def verificar_email(request, token):
    """
    Confirma a conta criada no auto-cadastro pelo link enviado ao e-mail do
    cadastro (24 h, uso único). A confirmação pede a senha escolhida no
    cadastro: quem recebeu o link sem ter pedido a conta não ativa uma conta
    cuja senha um terceiro conhece. Confirmada, a conta entra logada.
    """
    acesso = seguranca.acesso_do_token_verificacao(token)
    if acesso is None or not acesso.ativo:
        messages.error(request, 'Link inválido, expirado ou já usado. Peça um novo link na '
                                'tela de entrada.')
        return redirect('portal_comprador:login')

    erro = None
    if request.method == 'POST':
        documento = seguranca.documento_da_conta(acesso)
        senha = request.POST.get('senha') or ''
        if seguranca.documento_bloqueado(documento):
            erro = MENSAGEM_LOGIN_BLOQUEADO
        elif not acesso.usuario.check_password(senha):
            seguranca.registrar_falha_login(documento)
            erro = 'Senha incorreta.'
        else:
            seguranca.marcar_verificado(acesso)
            seguranca.limpar_falhas_login(documento)
            if request.user.is_authenticated:
                logout(request)
            login(request, acesso.usuario,
                  backend='django.contrib.auth.backends.ModelBackend')
            acesso.registrar_acesso()
            registrar_log_acesso(request, acesso, 'confirmacao_conta')
            messages.success(request, 'Conta confirmada. Bem-vindo ao Portal do Comprador!')
            return redirect('portal_comprador:dashboard')

    return render(request, 'portal_comprador/confirmacao.html', {
        'titulo': 'Confirmar conta',
        'texto': 'Para ativar sua conta, informe a senha que você escolheu no cadastro. '
                 'Se você não pediu esta conta, apenas feche esta página.',
        'pede_senha': True,
        'botao': 'Confirmar e entrar',
        'erro': erro,
    })


def reenviar_verificacao(request):
    """
    Reenvia o link de confirmação da conta (só POST). Sem login, pelo CPF/CNPJ
    informado; resposta neutra; limite por IP real e por documento.
    """
    autenticado = request.user.is_authenticated and hasattr(request.user, 'acesso_comprador')
    destino = 'portal_comprador:dashboard' if autenticado else 'portal_comprador:login'
    if request.method != 'POST':
        return redirect(destino)

    if _limite('reenvio:ip', ip_do_cliente(request) or 'sem-ip', LIMITE_REENVIO_IP):
        messages.error(request, MENSAGEM_MUITAS_TENTATIVAS)
        return redirect(destino)

    if autenticado:
        acesso = request.user.acesso_comprador
        documento = seguranca.documento_da_conta(acesso)
        if acesso.email_verificado:
            messages.info(request, 'Seu e-mail já está verificado.')
            return redirect(destino)
    else:
        documento = seguranca.so_digitos(request.POST.get('documento'))
        if len(documento) not in (11, 14):
            messages.error(request, 'Informe um CPF ou CNPJ válido.')
            return redirect(destino)
        acesso = None

    if not _limite('reenvio:doc', seguranca.chave_documento(documento), LIMITE_REENVIO_DOC):
        if acesso is None:
            acesso = _acesso_do_documento(documento)
        if (acesso is not None and acesso.ativo and not acesso.email_verificado
                and (acesso.comprador.email or '').strip()):
            seguranca.enviar_confirmacao_conta(request, acesso)

    messages.info(request, MENSAGEM_REENVIO)
    return redirect(destino)


def confirmar_troca_email(request, token):
    """
    Aplica a troca de e-mail pedida em "Meus dados" quando o comprador abre o
    link enviado ao NOVO endereço (24 h; morto se o e-mail atual mudou depois
    do pedido). Atualiza ``Comprador.email`` e ``User.email`` juntos.
    """
    acesso, novo = seguranca.troca_do_token(token)
    destino = ('portal_comprador:meus_dados'
               if request.user.is_authenticated and hasattr(request.user, 'acesso_comprador')
               else 'portal_comprador:login')
    if acesso is None:
        messages.error(request, 'Link inválido, expirado ou já usado.')
        return redirect(destino)

    if request.method == 'POST':
        from django.db import transaction
        with transaction.atomic():
            comprador = acesso.comprador
            comprador.email = novo
            comprador.save(update_fields=['email'])
            usuario = acesso.usuario
            usuario.email = novo
            usuario.save(update_fields=['email'])
            if not acesso.email_verificado:
                seguranca.marcar_verificado(acesso)
        registrar_log_acesso(request, acesso, 'troca_email')
        messages.success(request, 'E-mail atualizado com sucesso.')
        return redirect(destino)

    from notificacoes.modo_teste import mascarar_email
    return render(request, 'portal_comprador/confirmacao.html', {
        'titulo': 'Confirmar novo e-mail',
        'texto': f'Confirme a troca do e-mail da sua conta para {mascarar_email(novo)}.',
        'pede_senha': False,
        'botao': 'Confirmar troca',
        'erro': None,
    })


# =============================================================================
# API
# =============================================================================

@login_required(login_url='portal_comprador:login')
def api_parcelas_contrato(request, contrato_id):
    """API para retornar parcelas de um contrato em JSON"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    contrato = get_object_or_404(
        Contrato,
        pk=contrato_id,
        comprador_id__in=_cadastros_da_conta(request)
    )

    hoje = timezone.localdate()  # D32: mesma data de referência das telas
    parcelas = contrato.parcelas.all().order_by('numero_parcela')

    data = []
    for parcela in parcelas:
        dias_atraso = 0
        if not parcela.pago and parcela.data_vencimento < hoje:
            dias_atraso = (hoje - parcela.data_vencimento).days

        data.append({
            'id': parcela.id,
            'numero_parcela': parcela.numero_parcela,
            'data_vencimento': parcela.data_vencimento.isoformat(),
            'valor': float(parcela.valor_atual),
            'pago': parcela.pago,
            'data_pagamento': parcela.data_pagamento.isoformat() if parcela.data_pagamento else None,
            'valor_pago': float(parcela.valor_pago) if parcela.valor_pago else None,
            'dias_atraso': dias_atraso,
            'tem_boleto': parcela.tem_boleto,
        })

    return JsonResponse({
        'sucesso': True,
        'parcelas': data,
        'total': len(data)
    })


@login_required(login_url='portal_comprador:login')
def api_resumo_financeiro(request):
    """API para retornar resumo financeiro do comprador"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    hoje = timezone.localdate()  # D32: mesma data de referência das telas

    parcelas = Parcela.objects.filter(contrato__comprador_id__in=_cadastros_da_conta(request))

    # D32: em aberto e vencidas pela seleção compartilhada do saldo em aberto.
    vencidas_q = q_vencidas_em_aberto(hoje)
    stats = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=_EM_ABERTO),
        vencidas=Count('id', filter=vencidas_q),
        valor_total=Sum('valor_atual'),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=_EM_ABERTO),
        valor_vencido=Sum('valor_atual', filter=vencidas_q),
    )
    # D32: vencido atualizado (principal + multa + juros em `hoje`), o mesmo
    # total do painel da imobiliária e da tela inicial do portal.
    from financeiro.services.valor_atualizado import parcelas_para_calculo
    va = valor_atualizado(parcelas_para_calculo(parcelas.filter(vencidas_q)).iterator(), hoje)
    stats.update({
        'vencido_principal': va.principal, 'vencido_multa': va.multa,
        'vencido_juros': va.juros, 'vencido_atualizado': va.total,
        'data_referencia': hoje.isoformat(),
    })

    # Converter Decimal para float
    for key, value in stats.items():
        if isinstance(value, Decimal):
            stats[key] = float(value) if value else 0

    return JsonResponse({
        'sucesso': True,
        'resumo': stats
    })


# =============================================================================
# FASE 9 — APIs P2 do Portal do Comprador
# =============================================================================

@login_required(login_url='portal_comprador:login')
def api_portal_vencimentos(request):
    """
    Lista vencimentos (parcelas pendentes/vencidas) do comprador logado.

    GET /portal/api/vencimentos/

    Filtros: status (pendente/vencido/a_vencer), data_inicio, data_fim,
             contrato (id), page, per_page
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    hoje = timezone.localdate()  # D32: mesma data de referência das telas
    qs = Parcela.objects.select_related(
        'contrato', 'contrato__comprador', 'contrato__imovel', 'contrato__imobiliaria'
    ).filter(contrato__comprador_id__in=_cadastros_da_conta(request))

    # Filtro por status — D32: pendente/vencido/a vencer pela seleção
    # compartilhada do saldo em aberto (contrato cancelado fica de fora).
    status = request.GET.get('status', '')
    if status == 'vencido':
        qs = qs.filter(q_vencidas_em_aberto(hoje))
    elif status == 'a_vencer':
        qs = qs.filter(_EM_ABERTO, data_vencimento__gte=hoje)
    elif status == 'pago':
        qs = qs.filter(pago=True)
    else:
        # 'pendente' e o padrão: o saldo em aberto
        qs = qs.filter(_EM_ABERTO)

    # Filtros de período
    data_inicio = request.GET.get('data_inicio', '')
    data_fim = request.GET.get('data_fim', '')
    if data_inicio:
        from datetime import datetime as dt
        qs = qs.filter(data_vencimento__gte=dt.strptime(data_inicio, '%Y-%m-%d').date())
    if data_fim:
        from datetime import datetime as dt
        qs = qs.filter(data_vencimento__lte=dt.strptime(data_fim, '%Y-%m-%d').date())

    contrato_id = request.GET.get('contrato')
    if contrato_id:
        qs = qs.filter(contrato_id=contrato_id)

    qs = qs.order_by('data_vencimento', 'numero_parcela')

    # Paginação
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 50))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 50
    totais = qs.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_atual'),
        vencidas=Count('id', filter=q_vencidas_em_aberto(hoje)),
    )
    total = totais['total'] or 0
    offset = (page - 1) * per_page
    parcelas_page = qs[offset:offset + per_page]

    parcelas_data = []
    for p in parcelas_page:
        dias_atraso = max(0, (hoje - p.data_vencimento).days) if not p.pago and p.data_vencimento < hoje else 0
        # D32: valor para pagar hoje da vencida, pelo cálculo compartilhado.
        va = (valor_atualizado_parcela(p, hoje)
              if compoe_saldo_em_aberto(p) and p.data_vencimento < hoje else None)
        parcelas_data.append({
            'valor_atualizado': float(va.total) if va else None,
            'valor_multa': float(va.multa) if va else None,
            'valor_juros': float(va.juros) if va else None,
            'id': p.id,
            'contrato': {
                'id': p.contrato.id,
                'numero': p.contrato.numero_contrato,
                'imovel': p.contrato.imovel.identificacao if p.contrato.imovel else '',
                'imobiliaria': p.contrato.imobiliaria.nome if p.contrato.imobiliaria_id else '',
            },
            'numero_parcela': p.numero_parcela,
            'total_parcelas': p.contrato.numero_parcelas,
            'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
            'valor_atual': float(p.valor_atual),
            'pago': p.pago,
            'data_pagamento': p.data_pagamento.strftime('%Y-%m-%d') if p.data_pagamento else None,
            'dias_atraso': dias_atraso,
            'tem_boleto': p.tem_boleto,
            'status_boleto': p.status_boleto,
            'linha_digitavel': p.linha_digitavel or '',
        })

    return JsonResponse({
        'sucesso': True,
        'parcelas': parcelas_data,
        'total': total,
        'page': page,
        'per_page': per_page,
        'totais': {
            'valor_total': float(totais['valor_total'] or 0),
            'quantidade_vencidas': totais['vencidas'] or 0,
        },
        'data_referencia': hoje.isoformat(),
    })


@login_required(login_url='portal_comprador:login')
def api_portal_boletos(request):
    """
    Lista boletos do comprador logado.

    GET /portal/api/boletos/

    Filtros: status_boleto (GERADO/REGISTRADO/PAGO/VENCIDO/CANCELADO),
             contrato (id), page, per_page
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    qs = Parcela.objects.select_related(
        'contrato', 'contrato__imovel', 'contrato__imobiliaria'
    ).filter(
        contrato__comprador_id__in=_cadastros_da_conta(request)
    ).exclude(status_boleto=StatusBoleto.NAO_GERADO)

    # Filtros
    status_boleto = request.GET.get('status_boleto', '')
    if status_boleto:
        qs = qs.filter(status_boleto=status_boleto.upper())

    contrato_id = request.GET.get('contrato')
    if contrato_id:
        qs = qs.filter(contrato_id=contrato_id)

    qs = qs.order_by('-data_vencimento', 'numero_parcela')

    # Paginação
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 50))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 50
    total = qs.count()
    offset = (page - 1) * per_page
    boletos_page = qs[offset:offset + per_page]

    boletos_data = []
    for p in boletos_page:
        boletos_data.append({
            'id': p.id,
            'contrato': {
                'id': p.contrato.id,
                'numero': p.contrato.numero_contrato,
                'imovel': p.contrato.imovel.identificacao if p.contrato.imovel else '',
                'imobiliaria': p.contrato.imobiliaria.nome if p.contrato.imobiliaria_id else '',
            },
            'numero_parcela': p.numero_parcela,
            'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
            'valor_atual': float(p.valor_atual),
            'pago': p.pago,
            'status_boleto': p.status_boleto,
            'nosso_numero': p.nosso_numero or '',
            'linha_digitavel': p.linha_digitavel or '',
            'url_visualizar': f'/portal/boletos/{p.id}/visualizar/',
            'url_download': f'/portal/boletos/{p.id}/download/',
        })

    return JsonResponse({
        'sucesso': True,
        'boletos': boletos_data,
        'total': total,
        'page': page,
        'per_page': per_page,
    })


# =============================================================================
# 4-P3-4 : POST /portal/api/boletos/segunda-via/
# =============================================================================

def _conta_da_segunda_via(parcela):
    """
    Conta bancária usada na 2ª via. A conta que EMITIU o boleto vem primeiro
    (a 2ª via precisa do mesmo banco/convênio do título original); depois a
    conta do contrato, a principal ativa e, por fim, qualquer conta ativa da
    imobiliária. Mesma ordem da 2ª via interna (financeiro).
    """
    conta = parcela.conta_efetiva()   # RN-11: parcela → contrato
    if conta:
        return conta
    return parcela.contrato.imobiliaria.contas_bancarias.filter(ativo=True).first()


def _parcela_segunda_via_do_comprador(cadastros, parcela_id):
    """
    Busca a parcela do comprador e valida se cabe 2ª via.
    Retorna (parcela, conta, erro, status_http).
    """
    try:
        parcela = Parcela.objects.select_related(
            'contrato', 'contrato__comprador', 'contrato__imobiliaria',
            'conta_bancaria',
        ).get(pk=parcela_id, contrato__comprador_id__in=cadastros)
    except Parcela.DoesNotExist:
        return None, None, 'Boleto não encontrado', 404

    if parcela.pago:
        return parcela, None, 'Parcela já paga', 400
    if parcela.contrato.status == StatusContrato.CANCELADO:
        # HU-21: contrato encerrado não é cobrado; a 2ª via levaria a um
        # pagamento indevido.
        return parcela, None, 'O contrato foi encerrado. Fale com a imobiliária', 400
    if not parcela.nosso_numero:
        return parcela, None, 'Boleto não foi gerado ainda', 400

    conta = _conta_da_segunda_via(parcela)
    if not conta:
        return parcela, None, 'Nenhuma conta bancária configurada para emissão da 2ª via', 400
    return parcela, conta, None, 200


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def api_portal_segunda_via(request, parcela_id):
    """
    Valida a 2ª via do boleto para o comprador autenticado e devolve o
    valor atualizado (juros/multa do dia) e a URL de download do PDF.

    POST /portal/api/boletos/<parcela_id>/segunda-via/
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Acesso não autorizado'},
            status=403
        )

    parcela, _conta, erro, status = _parcela_segunda_via_do_comprador(
        _cadastros_da_conta(request), parcela_id)
    if erro:
        return JsonResponse({'sucesso': False, 'erro': erro}, status=status)

    # D32: mesmo cálculo (e arredondamento) das telas do portal e do painel.
    from financeiro.services.valor_atualizado import valor_atualizado_parcela
    va = valor_atualizado_parcela(parcela, timezone.localdate())

    return JsonResponse({
        'sucesso': True,
        'nosso_numero': parcela.nosso_numero,
        'valor_original': float(va.principal),
        'valor_juros': float(va.juros),
        'valor_multa': float(va.multa),
        'valor_total': float(va.total),
        'url_download': reverse('portal_comprador:download_segunda_via', args=[parcela.pk]),
    })


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def api_portal_link_publico(request, parcela_id):
    """
    D33 — link de pagamento da parcela para o comprador compartilhar.

    Link no prazo: devolve o mesmo. Link vencido: gera um novo (registra o
    pedido). Só parcelas dos cadastros do comprador; parcela paga/cancelada ou
    contrato cancelado não ganham link.

    POST /portal/api/boletos/<parcela_id>/link/
    """
    from financeiro.services.boleto_publico import (
        ORIGEM_PORTAL, LinkNaoDisponivel, obter_link_publico)

    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'sucesso': False, 'erro': 'Acesso não autorizado'}, status=403)
    parcela = Parcela.objects.select_related('contrato').filter(
        pk=parcela_id, contrato__comprador_id__in=_cadastros_da_conta(request)).first()
    if parcela is None:
        return JsonResponse({'sucesso': False, 'erro': 'Boleto não encontrado'}, status=404)
    try:
        r = obter_link_publico(parcela, request, ORIGEM_PORTAL)
    except LinkNaoDisponivel as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    if hasattr(request.user, 'acesso_comprador'):
        registrar_log_acesso(request, request.user.acesso_comprador,
                             f'link_publico_{parcela_id}' + ('_novo' if r['renovado'] else ''))
    expira = r['expira_em']
    return JsonResponse({
        'sucesso': True,
        'renovado': r['renovado'],
        'link': request.build_absolute_uri(r['caminho']),
        'valido_ate': timezone.localtime(expira).strftime('%d/%m/%Y') if expira else '',
    })


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
def download_segunda_via(request, parcela_id):
    """
    Gera e baixa o PDF da 2ª via com juros/multa recalculados para hoje.

    GET /portal/boletos/<parcela_id>/segunda-via/
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    parcela, conta, erro, _status = _parcela_segunda_via_do_comprador(
        _cadastros_da_conta(request), parcela_id)
    if erro:
        messages.error(request, f'Não foi possível gerar a 2ª via: {erro}.')
        return redirect('portal_comprador:meus_boletos')

    if hasattr(request.user, 'acesso_comprador'):
        registrar_log_acesso(request, request.user.acesso_comprador, f'segunda_via_{parcela_id}')

    try:
        from financeiro.services.boleto_service import BoletoService
        resultado = BoletoService().gerar_segunda_via(
            parcela, conta, data_referencia=timezone.localdate()
        )
    except Exception as e:
        logger.exception("Erro segunda via parcela pk=%s: %s", parcela_id, e)
        resultado = {'sucesso': False}

    if resultado.get('sucesso') and resultado.get('pdf_content'):
        contrato = parcela.contrato
        fname = f'segunda_via_{contrato.numero_contrato}_parcela_{parcela.numero_parcela}.pdf'
        response = HttpResponse(resultado['pdf_content'], content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{fname}"'
        return response

    messages.error(request, 'Não foi possível gerar a 2ª via agora. Tente novamente mais tarde.')
    return redirect('portal_comprador:meus_boletos')


# =============================================================================
# 4-P3-5 : GET /portal/api/boletos/<id>/linha-digitavel/
# =============================================================================

@login_required(login_url='portal_comprador:login')
@require_GET
def api_portal_linha_digitavel(request, parcela_id):
    """
    Retorna a linha digitável do boleto para o comprador autenticado.

    GET /portal/api/boletos/<parcela_id>/linha-digitavel/
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Acesso não autorizado'},
            status=403
        )

    from financeiro.models import Parcela
    try:
        parcela = Parcela.objects.select_related('contrato').get(
            pk=parcela_id, contrato__comprador_id__in=_cadastros_da_conta(request)
        )
    except Parcela.DoesNotExist:
        return JsonResponse({'sucesso': False, 'erro': 'Boleto não encontrado'}, status=404)

    if not parcela.nosso_numero:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Boleto não gerado'},
            status=404
        )

    return JsonResponse({
        'sucesso': True,
        'parcela_id': parcela.pk,
        'numero_parcela': parcela.numero_parcela,
        'nosso_numero': parcela.nosso_numero,
        'linha_digitavel': parcela.linha_digitavel or '',
        'codigo_barras': parcela.codigo_barras or '',
        'valor': float(parcela.valor_atual),
        'data_vencimento': parcela.data_vencimento.isoformat(),
        'pago': parcela.pago,
    })


# =============================================================================
# 34.4 P2 — Portal expandido: upload de comprovante, histórico unificado e
# simulador de antecipação read-only
# =============================================================================


def upload_comprovante(request, parcela_id):
    """Permite ao comprador enviar comprovante de pagamento de uma parcela."""
    from financeiro.models import Parcela
    from .forms import ComprovanteUploadForm
    from .models import ComprovantePagamentoUpload

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    parcela = get_object_or_404(
        Parcela.objects.select_related('contrato', 'contrato__imovel', 'contrato__imobiliaria'),
        pk=parcela_id,
        contrato__comprador_id__in=_cadastros_da_conta(request),
        pago=False,
    )
    if parcela.contrato.status == StatusContrato.CANCELADO:
        # Contrato cancelado não é cobrado (D09): não recebe comprovante.
        messages.error(
            request, 'O contrato foi encerrado e não recebe comprovante. Fale com a imobiliária.'
        )
        return redirect('portal_comprador:meus_boletos')

    pendente_existente = ComprovantePagamentoUpload.objects.filter(
        parcela=parcela,
        status=ComprovantePagamentoUpload.STATUS_PENDENTE,
    ).first()

    if request.method == 'POST':
        form = ComprovanteUploadForm(request.POST, request.FILES)
        if form.is_valid():
            ComprovantePagamentoUpload.objects.create(
                parcela=parcela,
                acesso_comprador=getattr(request.user, 'acesso_comprador', None),
                comprovante=form.cleaned_data['comprovante'],
                valor_informado=form.cleaned_data['valor_informado'],
                data_pagamento_informada=form.cleaned_data['data_pagamento_informada'],
                forma_pagamento=form.cleaned_data['forma_pagamento'],
                observacoes_comprador=form.cleaned_data.get('observacoes_comprador', ''),
            )
            messages.success(
                request,
                'Comprovante enviado com sucesso. Aguarde a validação pela administração.'
            )
            return redirect('portal_comprador:meus_boletos')
    else:
        form = ComprovanteUploadForm(initial={
            'valor_informado': parcela.valor_total,
            'data_pagamento_informada': timezone.now().date(),
            'forma_pagamento': 'PIX',
        })

    return render(request, 'portal_comprador/upload_comprovante.html', {
        'comprador': comprador,
        'form': form,
        'parcela': parcela,
        'pendente_existente': pendente_existente,
    })


def historico_unificado(request):
    """
    Histórico unificado: pagamentos confirmados, comprovantes enviados e reajustes
    aplicados em todos os contratos do comprador.
    """
    from financeiro.models import HistoricoPagamento, Reajuste
    from .models import ComprovantePagamentoUpload

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    pagamentos = (
        HistoricoPagamento.objects
        .filter(parcela__contrato__comprador_id__in=_cadastros_da_conta(request))
        .select_related('parcela', 'parcela__contrato', 'parcela__contrato__imovel',
                        'parcela__contrato__imobiliaria')
        .order_by('-data_pagamento', '-criado_em')[:200]
    )

    comprovantes = (
        ComprovantePagamentoUpload.objects
        .filter(parcela__contrato__comprador_id__in=_cadastros_da_conta(request))
        .select_related('parcela', 'parcela__contrato', 'parcela__contrato__imobiliaria')
        .order_by('-criado_em')[:50]
    )

    reajustes = (
        Reajuste.objects
        .filter(contrato__comprador_id__in=_cadastros_da_conta(request))
        .select_related('contrato')
        .order_by('-data_reajuste')[:50]
    )

    return render(request, 'portal_comprador/historico_unificado.html', {
        'comprador': comprador,
        'pagamentos': pagamentos,
        'comprovantes': comprovantes,
        'reajustes': reajustes,
    })


def simulador_antecipacao_portal(request, contrato_id):
    """
    Roadmap 34.4: Simulador de antecipação read-only para o comprador.
    Permite calcular preview mas não aplica — solicitação efetiva fica com admin.
    """
    from contratos.models import Contrato
    from financeiro.models import Parcela, TipoParcela
    from decimal import Decimal

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador_id__in=_cadastros_da_conta(request))

    parcelas_disponiveis = (
        Parcela.objects.filter(
            contrato=contrato,
            pago=False,
            tipo_parcela=TipoParcela.NORMAL,
        ).order_by('numero_parcela')
    )

    preview = None
    parcelas_selecionadas_ids = []
    desconto_perc = Decimal('0')

    if request.method == 'POST':
        parcelas_selecionadas_ids = request.POST.getlist('parcelas')
        desconto_str = request.POST.get('desconto', '0').replace(',', '.')
        try:
            desconto_perc = Decimal(desconto_str)
        except Exception:
            desconto_perc = Decimal('0')
        desconto_perc = max(Decimal('0'), min(Decimal('100'), desconto_perc))

        parcelas_sel = list(
            parcelas_disponiveis.filter(id__in=parcelas_selecionadas_ids).order_by('numero_parcela')
        )
        itens = []
        total_original = Decimal('0')
        total_antecipado = Decimal('0')
        for p in parcelas_sel:
            vo = p.valor_atual
            dv = (vo * desconto_perc / 100).quantize(Decimal('0.01'))
            va = vo - dv
            itens.append({
                'parcela': p,
                'valor_original': vo,
                'desconto_valor': dv,
                'valor_antecipado': va,
            })
            total_original += vo
            total_antecipado += va
        preview = {
            'itens': itens,
            'total_original': total_original,
            'total_antecipado': total_antecipado,
            'economia': total_original - total_antecipado,
            'desconto_perc': desconto_perc,
            'qtd': len(itens),
        }

    return render(request, 'portal_comprador/simulador_antecipacao.html', {
        'comprador': comprador,
        'contrato': contrato,
        'parcelas_disponiveis': parcelas_disponiveis,
        'preview': preview,
        'parcelas_selecionadas_ids': [str(x) for x in parcelas_selecionadas_ids],
        'desconto_perc': desconto_perc,
    })


# =============================================================================
# 34.6 P3 — PWA: manifest, service worker, Web Push subscriptions
# =============================================================================

import json as _json_pwa  # noqa: E402


def portal_manifest(request):
    """
    34.6.1 — Serve o manifest.json do PWA do Portal do Comprador.
    """
    site_url = getattr(settings, 'SITE_URL', 'https://example.com')
    manifest = {
        'name': 'Portal do Comprador',
        'short_name': 'Portal GC',
        'description': 'Acesse seus contratos, boletos e histórico de pagamentos.',
        'start_url': '/portal/',
        'scope': '/portal/',
        'display': 'standalone',
        'orientation': 'portrait',
        'theme_color': '#0D1B4B',
        'background_color': '#F4F7FC',
        'lang': 'pt-BR',
        'icons': [
            {
                'src': '/static/img/icon-192.png',
                'sizes': '192x192',
                'type': 'image/png',
                'purpose': 'any maskable',
            },
            {
                'src': '/static/img/icon-512.png',
                'sizes': '512x512',
                'type': 'image/png',
                'purpose': 'any maskable',
            },
        ],
        'shortcuts': [
            {
                'name': 'Meus Boletos',
                'short_name': 'Boletos',
                'url': '/portal/boletos/',
                'icons': [{'src': '/static/img/icon-192.png', 'sizes': '192x192'}],
            },
            {
                'name': 'Meus Contratos',
                'short_name': 'Contratos',
                'url': '/portal/contratos/',
                'icons': [{'src': '/static/img/icon-192.png', 'sizes': '192x192'}],
            },
        ],
    }
    return HttpResponse(
        _json_pwa.dumps(manifest, ensure_ascii=False, indent=2),
        content_type='application/manifest+json',
    )


def portal_service_worker(request):
    """
    34.6.2 — Serve o service worker do Portal.
    Deve ser acessível no root do scope (/portal/sw.js).
    """
    import os

    sw_paths = [
        os.path.join(settings.BASE_DIR, 'static', 'js', 'portal-sw.js'),
        os.path.join(settings.BASE_DIR, 'staticfiles', 'js', 'portal-sw.js'),
    ]
    sw_content = None
    for path in sw_paths:
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                sw_content = f.read()
            break

    if sw_content is None:
        # Falha-fechado: não devolve SW vazio (browser cachearia e quebraria
        # silenciosamente a instalação do PWA).
        return HttpResponse(
            '// portal-sw.js não encontrado no servidor', status=404,
            content_type='application/javascript',
        )

    return HttpResponse(
        sw_content,
        content_type='application/javascript',
        headers={'Service-Worker-Allowed': '/portal/'},
    )


@require_POST
@login_required
def api_push_subscribe(request):
    """
    34.6.3 — Salva ou atualiza a assinatura Web Push do comprador.

    Body JSON:
        { "endpoint": "...", "keys": { "p256dh": "...", "auth": "..." } }
    """
    from .models import PushSubscriptionPortal, AcessoComprador

    try:
        acesso = request.user.acesso_comprador
    except AcessoComprador.DoesNotExist:
        return JsonResponse({'erro': 'Acesso de comprador não encontrado'}, status=403)

    try:
        payload = _json_pwa.loads(request.body)
        endpoint = payload['endpoint']
        keys = payload.get('keys', {})
        p256dh = keys['p256dh']
        auth = keys['auth']
    except (ValueError, KeyError):
        return JsonResponse({'erro': 'Payload inválido'}, status=400)

    sub, created = PushSubscriptionPortal.objects.update_or_create(
        acesso_comprador=acesso,
        endpoint=endpoint,
        defaults={
            'p256dh': p256dh,
            'auth': auth,
            'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200],
            'ativo': True,
        },
    )
    return JsonResponse({'sucesso': True, 'criado': created})


@require_POST
@login_required
def api_push_unsubscribe(request):
    """
    34.6.3 — Remove a assinatura Web Push do comprador.
    Body JSON: { "endpoint": "..." }
    """
    from .models import PushSubscriptionPortal, AcessoComprador

    try:
        acesso = request.user.acesso_comprador
    except AcessoComprador.DoesNotExist:
        return JsonResponse({'erro': 'Acesso não encontrado'}, status=403)

    try:
        payload = _json_pwa.loads(request.body)
        endpoint = payload['endpoint']
    except (ValueError, KeyError):
        return JsonResponse({'erro': 'Payload inválido'}, status=400)

    count, _ = PushSubscriptionPortal.objects.filter(
        acesso_comprador=acesso, endpoint=endpoint
    ).delete()
    return JsonResponse({'sucesso': True, 'removidas': count})


# =============================================================================
# 35.5 — Linha do Tempo por Contrato
# =============================================================================

def portal_timeline(request, contrato_id):
    from contratos.models import Contrato
    from financeiro.models import HistoricoPagamento, Reajuste
    from notificacoes.models import Notificacao

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador_id__in=_cadastros_da_conta(request))

    eventos = []

    for p in (HistoricoPagamento.objects
              .filter(parcela__contrato=contrato)
              .select_related('parcela')
              .order_by('data_pagamento')):
        eventos.append({
            'tipo': 'pagamento',
            'data': p.data_pagamento,
            'titulo': f'Parcela {p.parcela.numero_parcela} paga',
            'detalhe': f'R$ {p.valor_pago:,.2f}',
            'icone': 'fas fa-check-circle',
            'cor': '#2e7d32',
        })

    for r in (Reajuste.objects
              .filter(contrato=contrato)
              .order_by('data_reajuste')):
        eventos.append({
            'tipo': 'reajuste',
            'data': r.data_reajuste,
            'titulo': f'Reajuste {r.indice_tipo} aplicado',
            'detalhe': f'{r.percentual:+.2f}% — parcelas {r.parcela_inicial}–{r.parcela_final}',
            'icone': 'fas fa-chart-line',
            'cor': '#e65100',
        })

    for n in (Notificacao.objects
              .filter(parcela__contrato=contrato)
              .select_related('parcela')
              .order_by('criado_em')[:100]):
        eventos.append({
            'tipo': 'notificacao',
            'data': n.criado_em.date() if n.criado_em else None,
            'titulo': f'Notificação — {n.get_tipo_display() if hasattr(n, "get_tipo_display") else "Aviso"}',
            'detalhe': (n.assunto or '')[:80],
            'icone': 'fas fa-bell',
            'cor': '#1D4ED8',
        })

    eventos.sort(key=lambda e: e['data'] or __import__('datetime').date.min)

    return render(request, 'portal_comprador/timeline.html', {
        'comprador': comprador,
        'contrato': contrato,
        'eventos': eventos,
    })


def portal_timeline_pdf(request, contrato_id):
    from contratos.models import Contrato
    from financeiro.models import HistoricoPagamento, Reajuste
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    import io

    comprador = get_comprador_from_request(request)
    if not comprador:
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador_id__in=_cadastros_da_conta(request))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=50, bottomMargin=40)
    styles = getSampleStyleSheet()
    elementos = []

    imob = contrato.imobiliaria
    elementos.append(Paragraph(imob.nome if imob else 'Imobiliária', styles['Title']))
    elementos.append(Paragraph(f'Extrato do Contrato {contrato.numero_contrato}', styles['Heading2']))
    elementos.append(Paragraph(f'Comprador: {contrato.comprador.nome}', styles['Normal']))
    elementos.append(Spacer(1, 12))

    dados = [['Data', 'Tipo', 'Descrição', 'Valor / Detalhe']]

    for p in (HistoricoPagamento.objects
              .filter(parcela__contrato=contrato)
              .select_related('parcela')
              .order_by('data_pagamento')):
        dados.append([
            p.data_pagamento.strftime('%d/%m/%Y'),
            'Pagamento',
            f'Parcela {p.parcela.numero_parcela}',
            f'R$ {p.valor_pago:,.2f}',
        ])

    for r in (Reajuste.objects.filter(contrato=contrato).order_by('data_reajuste')):
        dados.append([
            r.data_reajuste.strftime('%d/%m/%Y'),
            'Reajuste',
            f'{r.indice_tipo}',
            f'{r.percentual:+.2f}%',
        ])

    dados.sort(key=lambda row: row[0] if row[0] != 'Data' else '')

    t = Table(dados, colWidths=[70, 70, 220, 100])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1D4ED8')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F4F7FC')]),
        ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#cccccc')),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))
    elementos.append(t)

    doc.build(elementos)
    buf.seek(0)
    nome_arquivo = f'extrato_{contrato.numero_contrato}.pdf'
    return HttpResponse(buf, content_type='application/pdf',
                        headers={'Content-Disposition': f'attachment; filename="{nome_arquivo}"'})
