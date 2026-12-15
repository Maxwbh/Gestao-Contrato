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
from django.core.mail import send_mail
from django.core import signing
from django.conf import settings
from django.urls import reverse
from django.db.models import Sum, Count, Q
from decimal import Decimal
from datetime import timedelta
import time
import logging

from contratos.models import Contrato, StatusContrato
from core.permissions import portal_rate_limit
from financeiro.models import Parcela, StatusBoleto

from .models import AcessoComprador, LogAcessoComprador
from .forms import (
    AutoCadastroForm, LoginCompradorForm,
    DadosPessoaisForm, AlterarSenhaCompradorForm
)

logger = logging.getLogger(__name__)


def get_client_ip(request):
    """Obtém o IP do cliente"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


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


# =============================================================================
# AUTENTICAÇÃO
# =============================================================================

def auto_cadastro(request):
    """
    View para auto-cadastro do comprador.

    O comprador informa CPF/CNPJ e e-mail para criar uma conta.
    """
    if request.user.is_authenticated:
        if hasattr(request.user, 'acesso_comprador'):
            return redirect('portal_comprador:dashboard')
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = AutoCadastroForm(request.POST)
        if form.is_valid():
            comprador = form.cleaned_data['comprador']
            documento = form.cleaned_data['documento']
            senha = form.cleaned_data['senha']

            # Criar usuário
            username = f'comprador_{documento}'
            user = User.objects.create_user(
                username=username,
                email=comprador.email,
                password=senha,
                first_name=comprador.nome.split()[0] if comprador.nome else '',
                last_name=' '.join(comprador.nome.split()[1:]) if comprador.nome else ''
            )

            verificacao_habilitada = getattr(settings, 'PORTAL_EMAIL_VERIFICACAO', False)

            # Criar acesso do comprador
            acesso = AcessoComprador.objects.create(
                comprador=comprador,
                usuario=user,
                # email_verificado=True quando feature desabilitada — sem pendência
                email_verificado=not verificacao_habilitada,
            )

            # Enviar e-mail de verificação apenas quando feature habilitada
            if verificacao_habilitada and comprador.email:
                token = signing.dumps(acesso.pk, salt='portal-email-verify')
                link = request.build_absolute_uri(
                    reverse('portal_comprador:verificar_email', kwargs={'token': token})
                )
                send_mail(
                    subject='Confirme seu e-mail — Portal do Comprador',
                    message=(
                        f'Bem-vindo ao Portal do Comprador, {comprador.nome}!\n\n'
                        f'Clique no link abaixo para verificar seu e-mail (válido por 24 horas):\n\n'
                        f'{link}'
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[comprador.email],
                    fail_silently=True,
                )

            # Fazer login
            login(request, user)

            # Registrar log de acesso
            registrar_log_acesso(request, acesso, 'auto_cadastro')

            messages.success(request, f'Bem-vindo ao Portal do Comprador, {comprador.nome}!')
            return redirect('portal_comprador:dashboard')
        else:
            for error in form.non_field_errors():
                messages.error(request, error)
    else:
        form = AutoCadastroForm()

    return render(request, 'portal_comprador/auto_cadastro.html', {'form': form})


def login_comprador(request):
    """
    View de login do comprador.
    """
    if request.user.is_authenticated:
        if hasattr(request.user, 'acesso_comprador'):
            return redirect('portal_comprador:dashboard')
        return redirect('core:dashboard')

    if request.method == 'POST':
        # Rate limit: 5 tentativas por minuto por IP
        ip = get_client_ip(request)
        rl_key = f'portal_login:{ip}:{int(time.time() // 60)}'
        attempts = cache.get(rl_key, 0)
        if attempts >= 5:
            messages.error(request, 'Muitas tentativas de login. Aguarde 1 minuto e tente novamente.')
            return render(request, 'portal_comprador/login.html', {'form': LoginCompradorForm()})

        form = LoginCompradorForm(request.POST)
        if form.is_valid():
            documento = form.cleaned_data['documento']
            senha = form.cleaned_data['senha']

            username = f'comprador_{documento}'
            user = authenticate(request, username=username, password=senha)

            if user is not None:
                if hasattr(user, 'acesso_comprador') and not user.acesso_comprador.ativo:
                    messages.error(request, 'Acesso ao portal foi desativado. Entre em contato com o suporte.')
                else:
                    login(request, user)
                    if hasattr(user, 'acesso_comprador'):
                        acesso = user.acesso_comprador
                        acesso.registrar_acesso()
                        registrar_log_acesso(request, acesso, 'login')
                    messages.success(request, 'Bem-vindo de volta!')
                    return redirect('portal_comprador:dashboard')
            else:
                # Incrementa contador apenas em falha
                cache.set(rl_key, attempts + 1, timeout=90)
                messages.error(request, 'CPF/CNPJ ou senha inválidos.')
    else:
        form = LoginCompradorForm()

    return render(request, 'portal_comprador/login.html', {'form': form})


def logout_comprador(request):
    """View de logout do comprador"""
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

    hoje = timezone.now().date()

    # Contratos do comprador
    contratos = Contrato.objects.filter(
        comprador=comprador,
        status=StatusContrato.ATIVO
    ).select_related('imovel', 'imobiliaria')

    # Estatísticas gerais
    stats_contratos = contratos.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_total'),
    )

    # Todas as parcelas do comprador
    parcelas = Parcela.objects.filter(
        contrato__comprador=comprador
    ).select_related('contrato', 'contrato__imovel')

    stats_parcelas = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual'),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    # Próximas parcelas a vencer (próximos 30 dias)
    proximas_parcelas = parcelas.filter(
        pago=False,
        data_vencimento__gte=hoje,
        data_vencimento__lte=hoje + timedelta(days=30)
    ).order_by('data_vencimento')[:5]

    # Parcelas em atraso
    parcelas_atrasadas = parcelas.filter(
        pago=False,
        data_vencimento__lt=hoje
    ).order_by('data_vencimento')[:10]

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
        'ultimos_pagamentos': ultimos_pagamentos,
        'hoje': hoje,
    }
    return render(request, 'portal_comprador/dashboard.html', context)


# =============================================================================
# CONTRATOS
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_contratos(request):
    """Lista todos os contratos do comprador"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contratos = Contrato.objects.filter(
        comprador=comprador
    ).select_related('imovel', 'imobiliaria').annotate(
        total_parcelas=Count('parcelas'),
        parcelas_pagas=Count('parcelas', filter=Q(parcelas__pago=True)),
    ).order_by('-data_contrato')

    context = {
        'comprador': comprador,
        'contratos': contratos,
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
        comprador=comprador
    )

    hoje = timezone.now().date()

    # Parcelas do contrato
    parcelas = contrato.parcelas.all().order_by('numero_parcela')

    stats_parcelas = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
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

    hoje = timezone.now().date()

    # Filtros
    status_filtro = request.GET.get('status', 'todos')
    contrato_id = request.GET.get('contrato')

    # Base queryset
    parcelas = Parcela.objects.filter(
        contrato__comprador=comprador
    ).select_related('contrato', 'contrato__imovel').order_by('-data_vencimento')

    # Aplicar filtro de contrato
    if contrato_id:
        parcelas = parcelas.filter(contrato_id=contrato_id)

    # Aplicar filtro de status
    if status_filtro == 'a_pagar':
        parcelas = parcelas.filter(pago=False, data_vencimento__gte=hoje)
    elif status_filtro == 'vencidos':
        parcelas = parcelas.filter(pago=False, data_vencimento__lt=hoje)
    elif status_filtro == 'pagos':
        parcelas = parcelas.filter(pago=True)

    # Lista de contratos para o filtro
    contratos = Contrato.objects.filter(comprador=comprador)

    # Estatísticas — single aggregate instead of 4 separate count() queries
    _stats_qs = Parcela.objects.filter(contrato__comprador=comprador).aggregate(
        total=Count('id'),
        a_pagar=Count('id', filter=Q(pago=False, data_vencimento__gte=hoje)),
        vencidos=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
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

    context = {
        'comprador': comprador,
        'parcelas': page_obj,
        'page_obj': page_obj,
        'contratos': contratos,
        'status_filtro': status_filtro,
        'contrato_id': contrato_id,
        'stats': stats,
        'hoje': hoje,
    }
    return render(request, 'portal_comprador/meus_boletos.html', context)


@login_required(login_url='portal_comprador:login')
def download_boleto(request, parcela_id):
    """Download do PDF do boleto"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    parcela = get_object_or_404(
        Parcela,
        pk=parcela_id,
        contrato__comprador=comprador
    )

    if not parcela.boleto_pdf:
        messages.error(request, 'Boleto não disponível para download.')
        return redirect('portal_comprador:meus_boletos')

    # Registrar log de acesso
    if hasattr(request.user, 'acesso_comprador'):
        registrar_log_acesso(request, request.user.acesso_comprador, f'download_boleto_{parcela_id}')

    # Retornar arquivo
    try:
        response = FileResponse(
            parcela.boleto_pdf.open('rb'),
            content_type='application/pdf'
        )
        response['Content-Disposition'] = f'attachment; filename="boleto_{parcela.contrato.numero_contrato}_{parcela.numero_parcela}.pdf"'
        return response
    except Exception as e:
        logger.exception("Erro ao abrir PDF do boleto parcela pk=%s: %s", parcela_id, e)
        messages.error(request, 'Erro ao acessar o arquivo do boleto.')
        return redirect('portal_comprador:meus_boletos')


@login_required(login_url='portal_comprador:login')
def visualizar_boleto(request, parcela_id):
    """Visualização inline do boleto"""
    comprador = get_comprador_from_request(request)
    if not comprador:
        return JsonResponse({'erro': 'Acesso não autorizado'}, status=403)

    parcela = get_object_or_404(
        Parcela,
        pk=parcela_id,
        contrato__comprador=comprador
    )

    if not parcela.boleto_pdf:
        return HttpResponse('Boleto não disponível', status=404)

    # Registrar log de acesso
    if hasattr(request.user, 'acesso_comprador'):
        registrar_log_acesso(request, request.user.acesso_comprador, f'visualizar_boleto_{parcela_id}')

    try:
        response = FileResponse(
            parcela.boleto_pdf.open('rb'),
            content_type='application/pdf'
        )
        response['Content-Disposition'] = 'inline'
        return response
    except Exception as e:
        logger.exception("Erro ao abrir PDF do boleto para visualização parcela pk=%s: %s", parcela_id, e)
        return HttpResponse('Erro ao acessar o arquivo do boleto.', status=500)


# =============================================================================
# DADOS PESSOAIS
# =============================================================================

@login_required(login_url='portal_comprador:login')
def meus_dados(request):
    """
    View para visualização e atualização de dados pessoais.

    O comprador pode atualizar apenas:
    - Endereço de correspondência
    - E-mail
    - Telefone/Celular
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    if request.method == 'POST':
        form = DadosPessoaisForm(request.POST, instance=comprador)
        if form.is_valid():
            # Impedir alteração do nome (segurança extra)
            form.instance.nome = comprador.nome
            form.save()
            messages.success(request, 'Dados atualizados com sucesso!')
            return redirect('portal_comprador:meus_dados')
        else:
            messages.error(request, 'Corrija os erros abaixo.')
    else:
        form = DadosPessoaisForm(instance=comprador)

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


def esqueci_senha(request):
    """
    Solicita redefinição de senha por CPF/CNPJ.
    Envia e-mail com link assinado (válido por 1 hora).
    """
    if request.user.is_authenticated and hasattr(request.user, 'acesso_comprador'):
        return redirect('portal_comprador:dashboard')

    from .forms import EsqueciSenhaForm
    if request.method == 'POST':
        form = EsqueciSenhaForm(request.POST)
        if form.is_valid():
            acesso = form.cleaned_data.get('acesso')
            if acesso is not None:
                # Token inclui hash da senha atual → invalida automaticamente após uso
                token = signing.dumps(
                    f'{acesso.pk}:{acesso.usuario.password}',
                    salt='portal-reset-senha',
                )
                link = request.build_absolute_uri(
                    reverse('portal_comprador:redefinir_senha', kwargs={'token': token})
                )
                send_mail(
                    subject='Redefinição de senha — Portal do Comprador',
                    message=(
                        f'Olá, {acesso.comprador.nome}!\n\n'
                        f'Clique no link abaixo para redefinir sua senha (válido por 1 hora):\n\n'
                        f'{link}\n\n'
                        f'Se não solicitou, ignore este e-mail.'
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[acesso.comprador.email],
                    fail_silently=True,
                )
            # HU-21: resposta única, exista ou não conta para o documento.
            messages.success(request, MENSAGEM_ESQUECI_SENHA)
            return redirect('portal_comprador:login')
    else:
        form = EsqueciSenhaForm()

    return render(request, 'portal_comprador/esqueci_senha.html', {'form': form})


def redefinir_senha(request, token):
    """
    Define nova senha usando o link enviado por e-mail.
    Token expira em 1 hora e é invalidado ao trocar a senha.
    """
    from .forms import RedefinirSenhaForm
    try:
        payload = signing.loads(token, salt='portal-reset-senha', max_age=3600)
        pk, senha_hash = payload.split(':', 1)
        acesso = AcessoComprador.objects.select_related('usuario', 'comprador').get(pk=pk)
        # Verifica que a senha não foi alterada desde que o token foi emitido
        if acesso.usuario.password != senha_hash:
            raise signing.BadSignature()
    except (signing.BadSignature, signing.SignatureExpired,
            AcessoComprador.DoesNotExist, ValueError):
        messages.error(request, 'Link inválido ou expirado. Solicite um novo link.')
        return redirect('portal_comprador:esqueci_senha')

    if request.method == 'POST':
        form = RedefinirSenhaForm(request.POST)
        if form.is_valid():
            acesso.usuario.set_password(form.cleaned_data['nova_senha'])
            acesso.usuario.save()
            messages.success(request, 'Senha redefinida com sucesso! Faça login com a nova senha.')
            return redirect('portal_comprador:login')
    else:
        form = RedefinirSenhaForm()

    return render(request, 'portal_comprador/redefinir_senha.html', {
        'form': form,
        'token': token,
    })


# =============================================================================
# VERIFICAÇÃO DE E-MAIL
# =============================================================================

def verificar_email(request, token):
    """
    Confirma o e-mail do comprador a partir do link enviado no cadastro.
    Token expira em 24 horas.
    """
    try:
        pk = signing.loads(token, salt='portal-email-verify', max_age=86400)
        acesso = AcessoComprador.objects.get(pk=pk)
    except (signing.BadSignature, signing.SignatureExpired, AcessoComprador.DoesNotExist):
        messages.error(request, 'Link inválido ou expirado. Solicite um novo e-mail de verificação.')
        return redirect('portal_comprador:login')

    if not acesso.email_verificado:
        acesso.email_verificado = True
        acesso.save(update_fields=['email_verificado'])
        messages.success(request, 'E-mail verificado com sucesso!')
    else:
        messages.info(request, 'Seu e-mail já estava verificado.')

    if request.user.is_authenticated:
        return redirect('portal_comprador:dashboard')
    return redirect('portal_comprador:login')


@login_required(login_url='portal_comprador:login')
def reenviar_verificacao(request):
    """Reenvia o e-mail de verificação para o comprador autenticado."""
    if not getattr(settings, 'PORTAL_EMAIL_VERIFICACAO', False):
        messages.info(request, 'Verificação de e-mail não está habilitada.')
        return redirect('portal_comprador:dashboard')

    comprador = get_comprador_from_request(request)
    if not comprador:
        return redirect('portal_comprador:login')

    acesso = request.user.acesso_comprador
    if acesso.email_verificado:
        messages.info(request, 'Seu e-mail já está verificado.')
        return redirect('portal_comprador:dashboard')

    if not comprador.email:
        messages.error(request, 'Nenhum e-mail cadastrado. Atualize seus dados primeiro.')
        return redirect('portal_comprador:meus_dados')

    token = signing.dumps(acesso.pk, salt='portal-email-verify')
    link = request.build_absolute_uri(
        reverse('portal_comprador:verificar_email', kwargs={'token': token})
    )
    send_mail(
        subject='Confirme seu e-mail — Portal do Comprador',
        message=(
            f'Olá, {comprador.nome}!\n\n'
            f'Clique no link abaixo para verificar seu e-mail (válido por 24 horas):\n\n'
            f'{link}'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[comprador.email],
        fail_silently=True,
    )
    messages.success(request, 'E-mail de verificação enviado!')
    return redirect('portal_comprador:dashboard')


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
        comprador=comprador
    )

    hoje = timezone.now().date()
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

    hoje = timezone.now().date()

    parcelas = Parcela.objects.filter(contrato__comprador=comprador)

    stats = parcelas.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual'),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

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

    hoje = timezone.now().date()
    qs = Parcela.objects.select_related(
        'contrato', 'contrato__comprador', 'contrato__imovel'
    ).filter(contrato__comprador=comprador)

    # Filtro por status
    status = request.GET.get('status', '')
    if status == 'pendente':
        qs = qs.filter(pago=False)
    elif status == 'vencido':
        qs = qs.filter(pago=False, data_vencimento__lt=hoje)
    elif status == 'a_vencer':
        qs = qs.filter(pago=False, data_vencimento__gte=hoje)
    elif status == 'pago':
        qs = qs.filter(pago=True)
    else:
        # Default: apenas pendentes (não pagas)
        qs = qs.filter(pago=False)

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
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )
    total = totais['total'] or 0
    offset = (page - 1) * per_page
    parcelas_page = qs[offset:offset + per_page]

    parcelas_data = []
    for p in parcelas_page:
        dias_atraso = max(0, (hoje - p.data_vencimento).days) if not p.pago and p.data_vencimento < hoje else 0
        parcelas_data.append({
            'id': p.id,
            'contrato': {
                'id': p.contrato.id,
                'numero': p.contrato.numero_contrato,
                'imovel': p.contrato.imovel.identificacao if p.contrato.imovel else '',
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
        'contrato', 'contrato__imovel'
    ).filter(
        contrato__comprador=comprador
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
    if parcela.conta_bancaria_id:
        return parcela.conta_bancaria
    contrato = parcela.contrato
    conta = contrato.get_conta_bancaria()
    if conta:
        return conta
    return contrato.imobiliaria.contas_bancarias.filter(ativo=True).first()


def _parcela_segunda_via_do_comprador(comprador, parcela_id):
    """
    Busca a parcela do comprador e valida se cabe 2ª via.
    Retorna (parcela, conta, erro, status_http).
    """
    try:
        parcela = Parcela.objects.select_related(
            'contrato', 'contrato__comprador', 'contrato__imobiliaria',
            'conta_bancaria',
        ).get(pk=parcela_id, contrato__comprador=comprador)
    except Parcela.DoesNotExist:
        return None, None, 'Boleto não encontrado', 404

    if parcela.pago:
        return parcela, None, 'Parcela já paga', 400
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

    parcela, _conta, erro, status = _parcela_segunda_via_do_comprador(comprador, parcela_id)
    if erro:
        return JsonResponse({'sucesso': False, 'erro': erro}, status=status)

    hoje = timezone.localdate()
    valor_juros = valor_multa = Decimal('0.00')
    if hoje > parcela.data_vencimento:
        valor_juros, valor_multa = parcela.calcular_juros_multa(hoje)
    valor_total = parcela.valor_atual + valor_juros + valor_multa

    return JsonResponse({
        'sucesso': True,
        'nosso_numero': parcela.nosso_numero,
        'valor_original': float(parcela.valor_atual),
        'valor_juros': float(valor_juros),
        'valor_multa': float(valor_multa),
        'valor_total': float(valor_total),
        'url_download': reverse('portal_comprador:download_segunda_via', args=[parcela.pk]),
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

    parcela, conta, erro, _status = _parcela_segunda_via_do_comprador(comprador, parcela_id)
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
            pk=parcela_id, contrato__comprador=comprador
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
        Parcela.objects.select_related('contrato', 'contrato__imovel'),
        pk=parcela_id,
        contrato__comprador=comprador,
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
        .filter(parcela__contrato__comprador=comprador)
        .select_related('parcela', 'parcela__contrato', 'parcela__contrato__imovel')
        .order_by('-data_pagamento', '-criado_em')[:200]
    )

    comprovantes = (
        ComprovantePagamentoUpload.objects
        .filter(parcela__contrato__comprador=comprador)
        .select_related('parcela', 'parcela__contrato')
        .order_by('-criado_em')[:50]
    )

    reajustes = (
        Reajuste.objects
        .filter(contrato__comprador=comprador)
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

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador=comprador)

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

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador=comprador)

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

    contrato = get_object_or_404(Contrato, pk=contrato_id, comprador=comprador)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=50, bottomMargin=40)
    styles = getSampleStyleSheet()
    elementos = []

    imob = contrato.imobiliaria
    elementos.append(Paragraph(imob.nome if imob else 'Imobiliária', styles['Title']))
    elementos.append(Paragraph(f'Extrato do Contrato {contrato.numero_contrato}', styles['Heading2']))
    elementos.append(Paragraph(f'Comprador: {comprador.nome}', styles['Normal']))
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
