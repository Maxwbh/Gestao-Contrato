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
from django.http import JsonResponse, HttpResponse, FileResponse, Http404
from django.views.decorators.http import require_POST, require_GET
from django.utils import timezone
from django.core.paginator import Paginator
from django.core.cache import cache
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.urls import reverse
from django.db.models import Sum, Count, Q
from decimal import Decimal
from datetime import timedelta
import logging
import time

from contratos.models import Contrato, StatusContrato
from core.permissions import portal_rate_limit
from core.templatetags.format_filters import moeda, percentual
from core.utils.rede import ip_do_cliente
from . import seguranca
from . import sessao
from financeiro.models import Parcela, StatusBoleto, StatusCobranca, TipoParcela
from financeiro.services.valor_atualizado import (
    centavos, compoe_saldo_em_aberto, q_saldo_em_aberto, q_vencidas_em_aberto,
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


def _escopo_da_conta(request):
    """
    D34: o que a conta enxerga — o cadastro com que foi criada e os cadastros
    de outras imobiliárias com vínculo VERIFICADO vigente. Um vínculo aprovado
    pelo administrador de uma imobiliária libera só os contratos dela (13c).
    Pendente, recusado ou revogado não entra; a coincidência de CPF/CNPJ
    sozinha não libera nada. Calculado uma vez por requisição.
    """
    escopo = getattr(request, '_portal_escopo', None)
    if escopo is None:
        from .vinculos import escopo_da_conta
        acesso = getattr(request.user, 'acesso_comprador', None) if request.user.is_authenticated else None
        escopo = escopo_da_conta(acesso)
        request._portal_escopo = escopo
    return escopo


def _cadastros_da_conta(request):
    """IDs dos cadastros com algum contrato visível (ver ``_escopo_da_conta``)."""
    inteiros, parciais = _escopo_da_conta(request)
    return list(inteiros) + [c for c in parciais if c not in inteiros]


def _q_contratos(request, prefixo=''):
    """
    Q dos contratos visíveis para a conta. ``prefixo``: '' (Contrato),
    'contrato__' (Parcela) ou 'parcela__contrato__' (comprovante, pagamento).
    """
    from .vinculos import q_do_escopo
    return q_do_escopo(_escopo_da_conta(request), prefixo)


# HU-21: parcela de contrato cancelado não é cobrada pela operação. No portal ela
# não aparece como obrigação (atraso, a vencer) nem oferece meios de pagamento.
# D32: é a seleção compartilhada do saldo em aberto (painel, listagem,
# relatório, WhatsApp): parcela não paga de contrato não cancelado; o estado
# do boleto não tira a parcela.
_EM_ABERTO = q_saldo_em_aberto()


def _parcelas_do_comprador(q_contratos):
    """
    Parcelas de todos os contratos do comprador (e só dele). O PDF guardado no
    banco não é carregado: basta saber se existe.
    """
    from django.db.models import BooleanField, ExpressionWrapper
    return (
        Parcela.objects.filter(q_contratos)
        .select_related('contrato', 'contrato__imovel', 'contrato__imobiliaria',
                        'intermediaria_origem')
        .defer('boleto_pdf_db')
        .annotate(tem_pdf_db=ExpressionWrapper(
            Q(boleto_pdf_db__isnull=False), output_field=BooleanField()))
    )


def _materializar_intermediarias(request):
    """
    D37: a intermediária em aberto aparece no portal como as parcelas mensais.

    A intermediária (`PrestacaoIntermediaria`) só vira `Parcela` quando a
    imobiliária gera o boleto ou registra o pagamento; até lá o portal, que
    trabalha com parcelas, não a via (nem nos totais). Aqui cada intermediária
    não paga, de contrato não cancelado e visível para a conta (escopo D34),
    ganha a sua parcela pelo método de sempre (`gerar_parcela`, o mesmo da
    geração da HU-24 e da baixa manual), ainda sem boleto. Daí em diante valem
    as mesmas regras da parcela mensal: saldo, contadores, valor atualizado
    (D32), 2ª via, comprovante e bloqueios de pagamento.

    Uma vez por requisição; a linha da intermediária é travada para dois
    acessos simultâneos não criarem duas parcelas. Falha numa intermediária
    (dado antigo inválido) fica no log e não derruba a tela.
    """
    if getattr(request, '_portal_intermediarias_ok', False):
        return
    request._portal_intermediarias_ok = True
    from contratos.models import PrestacaoIntermediaria
    pendentes = list(
        PrestacaoIntermediaria.objects
        .filter(_q_contratos(request, 'contrato__'), paga=False, parcela_vinculada__isnull=True)
        .exclude(contrato__status=StatusContrato.CANCELADO)
        .values_list('pk', flat=True)
    )
    for pk in pendentes:
        try:
            with transaction.atomic():
                it = (PrestacaoIntermediaria.objects.select_for_update(of=('self',))
                      .select_related('contrato').get(pk=pk))
                if it.paga or it.parcela_vinculada_id:
                    continue
                it.gerar_parcela()
        except Exception as e:
            logger.exception('Portal: intermediária pk=%s não entrou no portal: %s', pk, e)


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
    whatsapp = []  # D35: consultado uma vez, só se alguma parcela precisar de contato
    for p in parcelas:
        p.situacao = situacao_publica(p, hoje)
        if p.situacao['pode_pagar'] and p.status_boleto == StatusBoleto.PROTESTADO:
            # Boleto protestado: o título saiu da cobrança simples; o portal não
            # oferece código de pagamento nem 2ª via (mesma regra das APIs).
            p.situacao = dict(_SITUACAO_PROTESTADO)
        p.valor_atualizado = _valor_atualizado_portal(p, hoje)
        p.tem_pdf = bool(getattr(p, 'tem_pdf_db', False)) or bool(p.boleto_pdf)
        # D40: boleto registrado no banco — sem 2ª via local; a tela oferece o
        # próprio título (PDF, linha digitável, Pix) e o valor de hoje como informação.
        p.registrado = p.situacao['codigo'] in ('VENCIDO', 'EM_ABERTO') and _registrado_por_api(p)
        p.consultar_pdf_registrado = p.registrado and not p.tem_pdf and bool(p.cobranca_id)
        # D38: parcela sem boleto — o portal gera o boleto ou diz por que não.
        p.emissao_portal = None
        if p.situacao['codigo'] == 'NAO_EMITIDO':
            impedimento = _impedimento_gerar_boleto(p, hoje)
            vencida = p.data_vencimento < hoje
            if not whatsapp:
                whatsapp.append(_whatsapp_atendimento())
            conta = _conta_da_segunda_via(p) if impedimento is None else None
            p.emissao_portal = {
                'pode': impedimento is None,
                'codigo': impedimento[0] if impedimento else '',
                'mensagem': impedimento[1] if impedimento else '',
                'vencida': vencida,
                'contato': _contato_imobiliaria(p.contrato.imobiliaria, whatsapp[0]),
                # D40: conta com cobrança registrada emite o título no banco;
                # vencida, o banco soma multa e juros no pagamento.
                'registrado': conta is not None and _registrado_por_api(p, conta),
            }
            if vencida:
                p.situacao = dict(p.situacao, rotulo='Vencida, sem boleto', cor='danger',
                                  icone='fa-triangle-exclamation',
                                  titulo='Parcela vencida sem boleto emitido')
            elif impedimento is None:
                p.situacao = dict(p.situacao, rotulo='Sem boleto')
    return parcelas


def _aquecer_cobranca_api(parcelas):
    """
    Render Free: com algo a pagar na tela (ou "Gerar boleto"), acorda em
    segundo plano o Cobrança_API que o clique vai usar (offline ou
    registrado, pela conta de cada parcela). No máximo um disparo por host a
    cada ~4 min; nunca bloqueia nem derruba a página.
    """
    try:
        alvo = [
            p for p in parcelas
            if getattr(p, 'situacao', {}).get('pode_pagar')
            or (getattr(p, 'emissao_portal', None) or {}).get('pode')
        ]
        if alvo:
            from financeiro.services.aquecimento_cobranca_api import aquecer_para_parcelas
            aquecer_para_parcelas(alvo)
    except Exception as e:  # noqa: BLE001
        logger.warning('Portal: warm-up do Cobrança_API não disparado: %s', e)


# Filtros de situação de "Meus boletos"; sem escolha, abre em "em_aberto".
STATUS_MEUS_BOLETOS = ('em_aberto', 'todos', 'a_pagar', 'vencidos', 'pagos')

# "Já paguei: enviar comprovante" vale para parcela vencida ou que vence em até
# 30 dias (regra simples: um comprovante de parcela de anos à frente é engano).
DIAS_ANTECEDENCIA_COMPROVANTE = 30

# Limite de envios de comprovante por conta: 10 por hora (janela que começa no
# primeiro envio; não depende da hora do relógio). Usa o limitador do portal
# (seguranca.limite_excedido); cada envio (POST) conta.
LIMITE_COMPROVANTES_POR_HORA = 10
JANELA_LIMITE_COMPROVANTES = 3600


def _pode_enviar_comprovante(parcela, hoje):
    """Parcela em aberto, de contrato não cancelado, vencida ou a vencer em até 30 dias."""
    return (
        not parcela.pago
        and parcela.contrato.status != StatusContrato.CANCELADO
        and parcela.data_vencimento <= hoje + timedelta(days=DIAS_ANTECEDENCIA_COMPROVANTE)
    )


_SITUACAO_PROTESTADO = {
    'codigo': 'PROTESTADO', 'rotulo': 'Protestado', 'cor': 'secondary', 'icone': 'fa-ban',
    'titulo': 'Este boleto foi protestado e não deve ser pago por aqui',
    'mensagem': 'Fale com a imobiliária para saber como regularizar esta parcela.',
    'pode_pagar': False,
}

# D40: boleto registrado no banco — o comprador paga o próprio título; o valor
# de hoje aparece só como informação.
MSG_INFO_BOLETO_REGISTRADO = (
    'Este boleto está registrado no banco e continua valendo depois do vencimento. '
    'Pague por ele: o banco acrescenta a multa e os juros no momento do pagamento. '
    'O valor atualizado mostrado aqui é só informativo.'
)

MSG_SEM_PAGAMENTO_BOLETO = (
    'Este boleto foi cancelado, baixado ou protestado e não pode ser pago. '
    'Fale com a imobiliária para receber um boleto novo.'
)


def _valor_atualizado_portal(parcela, hoje):
    """
    D32: valor de hoje (principal + multa + juros) da parcela vencida do saldo
    em aberto, pelo cálculo compartilhado; None quando a parcela não está
    vencida ou não compõe o saldo (paga ou de contrato cancelado).
    """
    if compoe_saldo_em_aberto(parcela) and parcela.data_vencimento < hoje:
        return valor_atualizado_parcela(parcela, hoje)
    return None


def _valores_parcela_json(parcela, hoje):
    """
    Valores da parcela para as APIs do portal: `valor_original` (valor da
    parcela) e `valor_atualizado` (valor de hoje com multa e juros, só para a
    vencida em aberto; senão igual ao original quando em aberto, None quando
    não há o que pagar). Campos novos: os antigos mantêm o significado.
    """
    va = _valor_atualizado_portal(parcela, hoje)
    original = float(parcela.valor_atual)
    if va is not None:
        atualizado = float(va.total)
    elif compoe_saldo_em_aberto(parcela):
        atualizado = original
    else:
        atualizado = None
    return {
        'valor_original': original,
        'valor_atualizado': atualizado,
        'valor_multa': float(va.multa) if va else None,
        'valor_juros': float(va.juros) if va else None,
    }


def motivo_sem_pagamento(parcela):
    """
    Motivo, em linguagem do comprador, pelo qual o portal não entrega meio de
    pagamento (linha digitável, código de barras, Pix, PDF ou 2ª via) desta
    parcela; None quando pode entregar.

    Mesma regra do PDF original bloqueado (HU-13/HU-21): parcela paga, contrato
    cancelado e boleto cancelado/baixado; e também boleto protestado.
    """
    from financeiro.services.boleto_publico import (
        boleto_esta_cancelado, contrato_encerrado, parcela_esta_paga)
    if parcela_esta_paga(parcela):
        return 'Esta parcela já está paga. Não é necessário pagar novamente.'
    if contrato_encerrado(parcela):
        return ('O contrato desta parcela foi encerrado. Fale com a imobiliária antes '
                'de fazer qualquer pagamento.')
    if boleto_esta_cancelado(parcela) or parcela.status_boleto == StatusBoleto.PROTESTADO:
        return MSG_SEM_PAGAMENTO_BOLETO
    return None


# D38: "Gerar boleto atualizado" para a parcela em aberto sem boleto, vencida ou
# que vence em até 30 dias (a mesma janela do "Já paguei"). Mais longe que isso,
# o boleto segue a emissão da imobiliária.
DIAS_ANTECEDENCIA_GERAR_BOLETO = 30


def _whatsapp_atendimento():
    """
    D35: endereço wa.me do WhatsApp de atendimento (a configuração ativa, a
    mesma do robô), onde o comprador pede um atendente; None se não houver.
    """
    import re
    from notificacoes.models import ConfiguracaoWhatsApp
    cfg = ConfiguracaoWhatsApp.objects.filter(ativo=True).first()
    digitos = re.sub(r'\D', '', (cfg.numero_remetente or '') if cfg else '')
    if len(digitos) < 10:
        return None
    if len(digitos) <= 11:  # número nacional, sem o código do país
        digitos = '55' + digitos
    return f'https://wa.me/{digitos}'


def _contato_imobiliaria(imobiliaria, whatsapp_url=None):
    """Contatos da imobiliária mostrados quando o portal não pode gerar o boleto."""
    if imobiliaria is None:
        return {'nome': '', 'telefone': '', 'email': '', 'whatsapp_url': whatsapp_url}
    return {
        'nome': imobiliaria.nome or '',
        'telefone': imobiliaria.telefone or '',
        'email': imobiliaria.email or '',
        'whatsapp_url': whatsapp_url,
    }


def _texto_contato(imobiliaria):
    """Os mesmos contatos em uma frase, para as mensagens de erro em JSON."""
    c = _contato_imobiliaria(imobiliaria, _whatsapp_atendimento())
    partes = [p for p in (c['telefone'], c['email']) if p]
    if c['whatsapp_url']:
        partes.append(f'WhatsApp {c["whatsapp_url"]} (digite "atendente")')
    if not partes:
        return ''
    return f' Contato da imobiliária {c["nome"]}: ' + ', '.join(partes) + '.'


def _bloqueio_reajuste_da_parcela(parcela):
    """
    HU-06: (ciclo, desde) do reajuste pendente que bloqueia o boleto desta
    parcela, ou None — a mesma cascata da geração pela imobiliária
    (`Contrato.pode_gerar_boleto`). A intermediária é conferida pelo mês dela
    e só quando o contrato reajusta as intermediárias; com valor fixo, o
    reajuste não muda o boleto (a geração da HU-24 não a bloqueia).
    """
    contrato = parcela.contrato
    numero = parcela.numero_parcela
    if parcela.tipo_parcela == TipoParcela.INTERMEDIARIA:
        try:
            inter = parcela.intermediaria_origem
        except ObjectDoesNotExist:
            inter = None
        if inter is None or not contrato.intermediarias_reajustadas:
            return None
        numero = inter.mes_vencimento
    return contrato.ciclo_reajuste_bloqueante(numero)


def _impedimento_gerar_boleto(parcela, hoje):
    """
    D38: (código, mensagem) pelo qual o portal não gera o boleto desta parcela;
    None quando pode. Mantém as regras de pagamento do portal (parcela paga,
    contrato cancelado, boleto cancelado/baixado/protestado), o bloqueio por
    reajuste (HU-06) e a conta bancária da emissão (RN-11).
    """
    motivo = motivo_sem_pagamento(parcela)
    if motivo:
        return 'sem_pagamento', motivo
    if parcela.tem_boleto:
        return 'tem_boleto', ('Esta parcela já tem boleto. Atualize a página para ver as '
                              'formas de pagamento.')
    if parcela.status_cobranca == StatusCobranca.AGUARDANDO_CIP:
        return 'aguardando_banco', ('O banco ainda está registrando o boleto desta parcela. '
                                    'Tente de novo mais tarde ou fale com a imobiliária.')
    if parcela.data_vencimento > hoje + timedelta(days=DIAS_ANTECEDENCIA_GERAR_BOLETO):
        return 'fora_da_janela', (
            f'O boleto pode ser gerado aqui a partir de {DIAS_ANTECEDENCIA_GERAR_BOLETO} dias '
            'antes do vencimento.')
    if _bloqueio_reajuste_da_parcela(parcela):
        return 'reajuste', ('O boleto desta parcela aguarda o reajuste anual do contrato, que '
                            'a imobiliária ainda não aplicou. Fale com a imobiliária para '
                            'receber o boleto.')
    if _conta_da_segunda_via(parcela) is None:
        return 'sem_conta', ('A imobiliária ainda não configurou a conta bancária para emitir '
                             'boletos. Fale com a imobiliária para receber o boleto.')
    return None


class ParametroInvalido(ValueError):
    """Parâmetro de consulta inválido numa API do portal (responde 400)."""


def _param_int(request, nome, padrao=None, minimo=None):
    """Inteiro da query string; valor inválido → ParametroInvalido."""
    bruto = request.GET.get(nome, '')
    if bruto in ('', None):
        return padrao
    try:
        valor = int(bruto)
    except (TypeError, ValueError):
        raise ParametroInvalido(f'O parâmetro "{nome}" deve ser um número inteiro.')
    if minimo is not None and valor < minimo:
        raise ParametroInvalido(f'O parâmetro "{nome}" deve ser maior ou igual a {minimo}.')
    return valor


def _param_data(request, nome):
    """Data AAAA-MM-DD da query string; valor inválido → ParametroInvalido."""
    from datetime import datetime as dt
    bruto = request.GET.get(nome, '')
    if not bruto:
        return None
    try:
        return dt.strptime(bruto, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        raise ParametroInvalido(f'O parâmetro "{nome}" deve ser uma data no formato AAAA-MM-DD.')


def _erro_parametro(exc):
    return JsonResponse({'sucesso': False, 'erro': str(exc)}, status=400)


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
    - conta com e-mail não confirmado não entra (oferece reenviar o link);
    - depois de entrar, vai para o ``next`` quando é uma tela do portal deste
      site (link de e-mail/WhatsApp); senão, para o painel.
    """
    destino = sessao.destino_pos_login(request)
    if request.user.is_authenticated:
        if hasattr(request.user, 'acesso_comprador'):
            return redirect(destino)
        return redirect('core:dashboard')

    # Mantém o destino válido no formulário (campo oculto).
    contexto = {'next': '' if destino == reverse('portal_comprador:dashboard') else destino}
    if request.method == 'POST':
        # Rate limit: 5 falhas por IP numa janela de 60 s contada da primeira
        # falha (janela fixa por relógio deixaria até 10 seguidas na virada
        # do minuto).
        ip = get_client_ip(request) or 'sem-ip'
        rl_nome = f'portal_login_ip:{ip}'
        if seguranca.tentativas(rl_nome) >= 5:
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
                    sessao.iniciar_sessao_portal(request)
                    seguranca.limpar_falhas_login(documento)
                    if acesso is not None:
                        acesso.registrar_acesso()
                        registrar_log_acesso(request, acesso, 'login')
                    messages.success(request, 'Bem-vindo de volta!')
                    return redirect(destino)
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
    """
    Logout do comprador: só por POST (com CSRF). GET volta ao painel.

    A resposta pede ao navegador que apague o cache e o armazenamento do site
    (``Clear-Site-Data``): nada do comprador fica para quem usar o mesmo
    aparelho depois.
    """
    if request.method != 'POST':
        return redirect('portal_comprador:dashboard')
    logout(request)
    messages.info(request, 'Você saiu do portal.')
    resposta = redirect('portal_comprador:login')
    resposta['Clear-Site-Data'] = sessao.CLEAR_SITE_DATA
    return resposta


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
    _materializar_intermediarias(request)  # D37

    # Contadores do painel com um único escopo: os contratos da conta que não
    # foram cancelados (ativos, suspensos e quitados). Contratos, pagas, a
    # vencer e vencidas contam o mesmo conjunto de contratos. "A vencer" e
    # "Vencidas" usam a mesma regra dos filtros de Meus boletos (D32).
    contratos = Contrato.objects.filter(
        _q_contratos(request),
    ).exclude(status=StatusContrato.CANCELADO).select_related('imovel', 'imobiliaria')

    # Estatísticas gerais
    stats_contratos = contratos.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_total'),
    )

    # Todas as parcelas do comprador
    parcelas = _parcelas_do_comprador(_q_contratos(request, 'contrato__'))

    # HU-21: pendentes e vencidas contam só contratos que continuam cobrados.
    _no_escopo = ~Q(contrato__status=StatusContrato.CANCELADO)
    stats_parcelas = parcelas.aggregate(
        total=Count('id', filter=_no_escopo),
        pagas=Count('id', filter=Q(pago=True) & _no_escopo),
        pendentes=Count('id', filter=_EM_ABERTO),
        a_vencer=Count('id', filter=_EM_ABERTO & Q(data_vencimento__gte=hoje)),
        vencidas=Count('id', filter=_EM_ABERTO & Q(data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual', filter=_no_escopo),
        valor_pago=Sum('valor_pago', filter=Q(pago=True) & _no_escopo),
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
    proximas_parcelas = _preparar_pagamento(list(abertas.filter(
        data_vencimento__gte=hoje,
        data_vencimento__lte=hoje + timedelta(days=30)
    ).order_by('data_vencimento', 'contrato__numero_contrato')[:5]), hoje)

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
    _aquecer_cobranca_api(
        list(parcelas_atrasadas) + list(proximas_parcelas)
        + ([proxima_obrigacao] if proxima_obrigacao is not None else []))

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

    _materializar_intermediarias(request)  # D37: o progresso conta as intermediárias
    todos = Contrato.objects.filter(
        _q_contratos(request)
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
        Contrato.objects.select_related('imovel', 'imobiliaria').filter(_q_contratos(request)),
        pk=contrato_id,
    )

    hoje = timezone.localdate()  # D32: mesma data de referência das outras telas
    _materializar_intermediarias(request)  # D37

    # Parcelas do contrato, pelo vencimento: as intermediárias (D37) ficam no
    # mês em que vencem, entre as mensais.
    parcelas_qs = contrato.parcelas.all().order_by('data_vencimento', 'numero_parcela')

    # D32: pendentes e vencidas pela seleção compartilhada do saldo em aberto.
    stats_parcelas = parcelas_qs.aggregate(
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

    # Contrato cancelado não é cobrado (D32: sai inteiro do saldo em aberto):
    # o saldo devedor mostrado é zero, coerente com "Pendentes 0".
    contrato_encerrado = contrato.status == StatusContrato.CANCELADO
    if contrato_encerrado and resumo_financeiro:
        resumo_financeiro = dict(resumo_financeiro, saldo_devedor=Decimal('0.00'))

    # D32: a parcela vencida mostra o valor atualizado (com o original ao lado),
    # o mesmo número do painel e de Meus boletos.
    parcelas = list(parcelas_qs.select_related('contrato', 'intermediaria_origem'))
    for p in parcelas:
        p.valor_atualizado = _valor_atualizado_portal(p, hoje)

    context = {
        'comprador': comprador,
        'contrato': contrato,
        'parcelas': parcelas,
        'stats_parcelas': stats_parcelas,
        'intermediarias': intermediarias,
        'resumo_financeiro': resumo_financeiro,
        'contrato_encerrado': contrato_encerrado,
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
    _materializar_intermediarias(request)  # D37

    # Filtros. Sem filtro escolhido, a tela abre no que falta pagar ("Em
    # aberto"): vencidas primeiro (da mais antiga), depois as a vencer.
    status_escolhido = request.GET.get('status')
    status_filtro = status_escolhido or 'em_aberto'
    if status_filtro not in STATUS_MEUS_BOLETOS:
        status_filtro = 'em_aberto'

    # Lista de contratos para o filtro (só os do comprador)
    contratos = list(
        Contrato.objects.filter(_q_contratos(request))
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
    base = _parcelas_do_comprador(_q_contratos(request, 'contrato__'))
    if contrato_id:
        base = base.filter(contrato_id=contrato_id)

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
    stats['em_aberto'] = stats['a_pagar'] + stats['vencidos']

    # Sem filtro escolhido e nada em aberto: mostra todos (evita tela vazia).
    if not status_escolhido and status_filtro == 'em_aberto' and not stats['em_aberto']:
        status_filtro = 'todos'

    # Aplicar filtro de status (em aberto, a vencer e vencidos: o mais urgente
    # primeiro — vencimento crescente põe as vencidas antes das a vencer)
    parcelas = base.order_by('-data_vencimento', 'contrato__numero_contrato')
    if status_filtro == 'em_aberto':
        parcelas = base.filter(_EM_ABERTO).order_by(
            'data_vencimento', 'contrato__numero_contrato', 'numero_parcela')
    elif status_filtro == 'a_pagar':
        parcelas = base.filter(_EM_ABERTO, data_vencimento__gte=hoje).order_by(
            'data_vencimento', 'contrato__numero_contrato')
    elif status_filtro == 'vencidos':
        parcelas = base.filter(_EM_ABERTO, data_vencimento__lt=hoje).order_by(
            'data_vencimento', 'contrato__numero_contrato')
    elif status_filtro == 'pagos':
        parcelas = base.filter(pago=True).order_by('-data_vencimento', 'contrato__numero_contrato')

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
        .filter(_q_contratos(request, 'parcela__contrato__'),
                parcela__in=[p.pk for p in page_obj.object_list])
        .order_by('parcela_id', '-criado_em', '-pk')
    ):
        ultimos.setdefault(comp.parcela_id, comp)
    for p in page_obj.object_list:
        p.ultimo_comprovante = ultimos.get(p.pk)
        p.pode_enviar_comprovante = _pode_enviar_comprovante(p, hoje)
    _aquecer_cobranca_api(page_obj.object_list)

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
        Parcela.objects.select_related('contrato').filter(_q_contratos(request, 'contrato__')),
        pk=parcela_id,
    )

    situacao = situacao_publica(parcela)
    if situacao['pode_pagar'] and parcela.status_boleto == StatusBoleto.PROTESTADO:
        situacao = _SITUACAO_PROTESTADO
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

    # Aviso na tela: o formulário altera só o cadastro da conta (o principal),
    # na imobiliária em que ele foi feito; cadastros vinculados (D34) não mudam.
    imobiliarias_cadastro = list(
        Contrato.objects.filter(comprador=comprador)
        .values_list('imobiliaria__nome', flat=True).distinct().order_by('imobiliaria__nome')
    )
    context = {
        'comprador': comprador,
        'form': form,
        'imobiliarias_cadastro': [nome for nome in imobiliarias_cadastro if nome],
        'outros_cadastros': max(len(_cadastros_da_conta(request)) - 1, 0),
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
            sessao.iniciar_sessao_portal(request)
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
        Contrato.objects.filter(_q_contratos(request)),
        pk=contrato_id,
    )

    hoje = timezone.localdate()  # D32: mesma data de referência das telas
    _materializar_intermediarias(request)  # D37
    parcelas = contrato.parcelas.select_related('contrato').order_by('numero_parcela')

    data = []
    for parcela in parcelas:
        dias_atraso = 0
        if not parcela.pago and parcela.data_vencimento < hoje:
            dias_atraso = (hoje - parcela.data_vencimento).days

        data.append({
            'id': parcela.id,
            'numero_parcela': parcela.numero_parcela,
            'tipo_parcela': parcela.tipo_parcela,  # D37: INTERMEDIARIA identifica a intermediária
            'data_vencimento': parcela.data_vencimento.isoformat(),
            # `valor` segue sendo o valor da parcela (original); o valor de
            # hoje da vencida vem em `valor_atualizado` (D32).
            'valor': float(parcela.valor_atual),
            **_valores_parcela_json(parcela, hoje),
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
    _materializar_intermediarias(request)  # D37

    parcelas = Parcela.objects.filter(_q_contratos(request, 'contrato__'))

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
    _materializar_intermediarias(request)  # D37
    qs = Parcela.objects.select_related(
        'contrato', 'contrato__comprador', 'contrato__imovel', 'contrato__imobiliaria'
    ).filter(_q_contratos(request, 'contrato__'))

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

    # Filtros de período, contrato e paginação (valor inválido → 400)
    try:
        data_inicio = _param_data(request, 'data_inicio')
        data_fim = _param_data(request, 'data_fim')
        contrato_id = _param_int(request, 'contrato')
        page = _param_int(request, 'page', 1, minimo=1)
        per_page = min(_param_int(request, 'per_page', 50, minimo=1), 100)
    except ParametroInvalido as exc:
        return _erro_parametro(exc)
    if data_inicio:
        qs = qs.filter(data_vencimento__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data_vencimento__lte=data_fim)
    if contrato_id:
        qs = qs.filter(contrato_id=contrato_id)

    qs = qs.order_by('data_vencimento', 'numero_parcela')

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
        va = _valor_atualizado_portal(p, hoje)
        # Código de pagamento só quando o boleto pode ser pago (item 4).
        pode_pagar = motivo_sem_pagamento(p) is None
        parcelas_data.append({
            'valor_atualizado': float(va.total) if va else None,
            'valor_original': float(p.valor_atual),
            'valor_multa': float(va.multa) if va else None,
            'valor_juros': float(va.juros) if va else None,
            'pode_pagar': pode_pagar,
            'id': p.id,
            'contrato': {
                'id': p.contrato.id,
                'numero': p.contrato.numero_contrato,
                'imovel': p.contrato.imovel.identificacao if p.contrato.imovel else '',
                'imobiliaria': p.contrato.imobiliaria.nome if p.contrato.imobiliaria_id else '',
            },
            'numero_parcela': p.numero_parcela,
            'tipo_parcela': p.tipo_parcela,  # D37
            'total_parcelas': p.contrato.numero_parcelas,
            'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
            'valor_atual': float(p.valor_atual),
            'pago': p.pago,
            'data_pagamento': p.data_pagamento.strftime('%Y-%m-%d') if p.data_pagamento else None,
            'dias_atraso': dias_atraso,
            'tem_boleto': p.tem_boleto,
            'status_boleto': p.status_boleto,
            'linha_digitavel': (p.linha_digitavel or '') if pode_pagar else '',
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
        _q_contratos(request, 'contrato__')
    ).exclude(status_boleto=StatusBoleto.NAO_GERADO)

    # Filtros e paginação (valor inválido → 400)
    status_boleto = (request.GET.get('status_boleto', '') or '').upper()
    if status_boleto and status_boleto not in StatusBoleto.values:
        return _erro_parametro(ParametroInvalido(
            'O parâmetro "status_boleto" deve ser um destes: '
            + ', '.join(StatusBoleto.values) + '.'))
    try:
        contrato_id = _param_int(request, 'contrato')
        page = _param_int(request, 'page', 1, minimo=1)
        per_page = min(_param_int(request, 'per_page', 50, minimo=1), 100)
    except ParametroInvalido as exc:
        return _erro_parametro(exc)
    if status_boleto:
        qs = qs.filter(status_boleto=status_boleto)
    if contrato_id:
        qs = qs.filter(contrato_id=contrato_id)

    qs = qs.order_by('-data_vencimento', 'numero_parcela')

    total = qs.count()
    offset = (page - 1) * per_page
    boletos_page = qs[offset:offset + per_page]

    hoje = timezone.localdate()  # D32: mesma data de referência das telas
    boletos_data = []
    for p in boletos_page:
        # Item 4: boleto cancelado/baixado/protestado, parcela paga ou contrato
        # cancelado não devolve código de pagamento nem link do PDF.
        pode_pagar = motivo_sem_pagamento(p) is None
        boletos_data.append({
            **_valores_parcela_json(p, hoje),
            'pode_pagar': pode_pagar,
            'id': p.id,
            'contrato': {
                'id': p.contrato.id,
                'numero': p.contrato.numero_contrato,
                'imovel': p.contrato.imovel.identificacao if p.contrato.imovel else '',
                'imobiliaria': p.contrato.imobiliaria.nome if p.contrato.imobiliaria_id else '',
            },
            'numero_parcela': p.numero_parcela,
            'tipo_parcela': p.tipo_parcela,  # D37
            'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
            'valor_atual': float(p.valor_atual),
            'pago': p.pago,
            'status_boleto': p.status_boleto,
            'nosso_numero': p.nosso_numero or '',
            'linha_digitavel': (p.linha_digitavel or '') if pode_pagar else '',
            'url_visualizar': f'/portal/boletos/{p.id}/visualizar/' if pode_pagar else '',
            'url_download': f'/portal/boletos/{p.id}/download/' if pode_pagar else '',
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


def _parcela_segunda_via_do_comprador(q_contratos, parcela_id):
    """
    Busca a parcela do comprador e valida se cabe 2ª via.
    Retorna (parcela, conta, erro, status_http).
    """
    try:
        parcela = Parcela.objects.select_related(
            'contrato', 'contrato__comprador', 'contrato__imobiliaria',
            'conta_bancaria',
        ).get(q_contratos, pk=parcela_id)
    except Parcela.DoesNotExist:
        return None, None, 'Boleto não encontrado', 404

    if parcela.pago:
        return parcela, None, 'Parcela já paga', 400
    if parcela.contrato.status == StatusContrato.CANCELADO:
        # HU-21: contrato encerrado não é cobrado; a 2ª via levaria a um
        # pagamento indevido.
        return parcela, None, 'O contrato foi encerrado. Fale com a imobiliária', 400
    motivo = motivo_sem_pagamento(parcela)
    if motivo:
        # Boleto cancelado/baixado/protestado: mesma regra do PDF original
        # bloqueado; a 2ª via sairia com o mesmo nosso número de um título que
        # não vale mais (pagamento não reconhecido ou em dobro).
        return parcela, None, motivo, 400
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
        _q_contratos(request, 'contrato__'), parcela_id)
    if erro:
        return JsonResponse({'sucesso': False, 'erro': erro}, status=status)

    # D32: mesmo cálculo (e arredondamento) das telas do portal e do painel.
    from financeiro.services.valor_atualizado import valor_atualizado_parcela
    va = valor_atualizado_parcela(parcela, timezone.localdate())

    dados = {
        'sucesso': True,
        'nosso_numero': parcela.nosso_numero,
        'valor_original': float(va.principal),
        'valor_juros': float(va.juros),
        'valor_multa': float(va.multa),
        'valor_total': float(va.total),
        'url_download': reverse('portal_comprador:download_segunda_via', args=[parcela.pk]),
        'registrado': False,
    }
    if _registrado_por_api(parcela):
        # D40: sem 2ª via local; o download entrega o título registrado e o
        # valor de hoje é só informativo (o banco soma multa e juros no pagamento).
        dados.update({
            'registrado': True,
            'linha_digitavel': parcela.linha_digitavel or '',
            'pix_copia_cola': parcela.pix_copia_cola or '',
            'observacao': MSG_INFO_BOLETO_REGISTRADO,
        })
    return JsonResponse(dados)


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
        _q_contratos(request, 'contrato__'), pk=parcela_id).first()
    if parcela is None:
        return JsonResponse({'sucesso': False, 'erro': 'Boleto não encontrado'}, status=404)
    if parcela.status_boleto == StatusBoleto.PROTESTADO:
        # Item 4: boleto protestado não ganha link de pagamento no portal.
        return JsonResponse({'sucesso': False, 'erro': MSG_SEM_PAGAMENTO_BOLETO}, status=400)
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


# Item 7: limites da geração da 2ª via no portal (Render Free). O gunicorn
# corta a requisição em 120 s; o Cobrança_API, também no plano gratuito, dorme
# depois de ~15 min e leva ~50–60 s para acordar (o warm-up do painel e de
# "Meus boletos" costuma acordá-lo antes do clique).
#
# Offline (pyCobrança, BoletoService): pior caso = 1ª chamada (20 s, o Render
# segura o pedido enquanto o serviço acorda) + espera do serviço acordar
# (60 s, consultando /api/health) + 2ª chamada (20 s) = 100 s < 120 s.
# Cobertura do cold start: 20 + 60 = 80 s. Serviço acordado: o PDF sai em
# poucos segundos na 1ª chamada.
SEGUNDA_VIA_TIMEOUT = 20          # segundos por chamada ao motor offline
SEGUNDA_VIA_TENTATIVAS = 2
SEGUNDA_VIA_ESPERA_ACORDAR = 60   # segundos esperando o serviço sair do cold start
# D38: PDF com o valor de hoje logo depois de emitir, na mesma requisição: o
# serviço acabou de responder (acordado); 1 chamada de até 10 s, limitada ao
# que resta do orçamento. Pior caso: 100 s (emissão) + 10 s = 110 s < 120 s.
SEGUNDA_VIA_TIMEOUT_DEPOIS_DA_EMISSAO = 10
# Registrado (Cobrança_API → banco, BoletoApiClient): o padrão do settings
# (30 s × 3 tentativas + backoff) passa de 120 s com o recadastro de
# credencial. No portal: 45 s por chamada, 2 tentativas, 2 s entre elas e,
# acima de tudo, um teto de 100 s somando TODAS as chamadas da requisição
# (credencial, emissão e consulta do PDF): pior caso = 100 s < 120 s.
# Cobertura do cold start: 45 + 2 + 53 = 100 s. Os mesmos tempos valem para o
# robô do WhatsApp (financeiro.services.boleto_registrado).
from financeiro.services.boleto_registrado import (  # noqa: E402
    API_INTERATIVA_DELAY as BOLETO_API_PORTAL_DELAY,
    API_INTERATIVA_LIMITE_TOTAL as BOLETO_API_PORTAL_LIMITE_TOTAL,
    API_INTERATIVA_TENTATIVAS as BOLETO_API_PORTAL_TENTATIVAS,
    API_INTERATIVA_TIMEOUT as BOLETO_API_PORTAL_TIMEOUT,
)
# Orçamento da requisição do portal (folga de 10 s para banco e resposta
# dentro dos 120 s do gunicorn).
ORCAMENTO_PORTAL_SEGUNDOS = 110
# Abaixo disto, não vale começar mais uma chamada ao motor na mesma requisição.
MINIMO_PARA_NOVA_CHAMADA = 5
# A trava por parcela expira sozinha depois do limite do gunicorn (processo morto
# não deixa a parcela travada para sempre).
SEGUNDA_VIA_TRAVA_SEGUNDOS = 150

MSG_SEGUNDA_VIA_EM_ANDAMENTO = (
    'A 2ª via desta parcela já está sendo gerada. Aguarde alguns instantes; '
    'o download começa assim que ficar pronta.'
)
MSG_SEGUNDA_VIA_FALHOU = (
    'Não foi possível gerar a 2ª via agora: o serviço de boletos do banco não '
    'respondeu. Tente de novo em alguns minutos. Se o problema continuar, fale '
    'com a imobiliária.'
)


def _chave_trava_segunda_via(parcela_id):
    return f'portal:segunda_via:trava:{parcela_id}'


def _quer_json(request):
    """O botão da tela pede a 2ª via por fetch e quer erros em JSON."""
    return 'application/json' in request.headers.get('Accept', '')


def _url_meus_boletos(request):
    """
    Volta para "Meus boletos" no filtro e na página em que o comprador estava
    (status, contrato e página vêm do formulário; valores fora do esperado são
    ignorados).
    """
    from urllib.parse import urlencode
    dados = request.POST
    params = {}
    status = dados.get('status', '')
    if status in STATUS_MEUS_BOLETOS:
        params['status'] = status
    for nome in ('contrato', 'page'):
        valor = (dados.get(nome) or '').strip()
        if valor.isdigit():
            params[nome] = valor
    url = reverse('portal_comprador:meus_boletos')
    return f'{url}?{urlencode(params)}' if params else url


def _falha_segunda_via(request, mensagem, status):
    if _quer_json(request):
        return JsonResponse({'sucesso': False, 'erro': mensagem}, status=status)
    messages.error(request, mensagem)
    return redirect(_url_meus_boletos(request))


def _servico_boletos_portal(tentativas=SEGUNDA_VIA_TENTATIVAS,
                            espera_acordar=SEGUNDA_VIA_ESPERA_ACORDAR,
                            timeout=SEGUNDA_VIA_TIMEOUT):
    """Motor offline (pyCobrança) com os limites de tempo do portal (sem Celery)."""
    from financeiro.services.boleto_service import BoletoService
    servico = BoletoService()
    servico.timeout = timeout
    servico.max_tentativas = tentativas
    servico.cold_start_wait = espera_acordar
    return servico


def _cliente_api_portal():
    """Cliente do Cobrança_API registrado com os limites de tempo do portal."""
    from financeiro.services.boleto_registrado import cliente_api_interativo
    return cliente_api_interativo()


def _gerar_pdf_segunda_via(parcela, conta, depois_da_emissao=False, restante=None):
    """
    PDF da 2ª via com o valor de hoje (só contas offline; D40).
    `depois_da_emissao` (D38): logo depois de emitir o boleto na mesma
    requisição o serviço já está acordado; uma tentativa curta, limitada ao
    que resta do orçamento (`restante`), para as duas chamadas caberem no
    limite do gunicorn. Sem tempo para mais uma chamada, devolve {}.
    """
    if depois_da_emissao:
        timeout = SEGUNDA_VIA_TIMEOUT_DEPOIS_DA_EMISSAO
        if restante is not None:
            if restante < MINIMO_PARA_NOVA_CHAMADA:
                logger.warning('Portal: sem tempo para o PDF atualizado da parcela pk=%s '
                               '(restam %.0f s)', parcela.pk, restante)
                return {}
            timeout = min(timeout, restante)
        servico = _servico_boletos_portal(tentativas=1, espera_acordar=0, timeout=timeout)
    else:
        servico = _servico_boletos_portal()
    return servico.gerar_segunda_via(parcela, conta, data_referencia=timezone.localdate())


def _travar_parcela(chave, usuario_pk):
    """
    Trava "uma geração por parcela de cada vez" (cache compartilhado). Sem
    cache (Redis fora do ar), deixa passar e registra no log: melhor gerar
    duas vezes do que não entregar o boleto.
    """
    try:
        return bool(cache.add(chave, usuario_pk, timeout=SEGUNDA_VIA_TRAVA_SEGUNDOS))
    except Exception as e:  # noqa: BLE001
        logger.warning('Portal: cache indisponível na trava %s (%s); seguindo sem trava.', chave, e)
        return True


def _destravar_parcela(chave):
    try:
        cache.delete(chave)
    except Exception as e:  # noqa: BLE001
        logger.warning('Portal: cache indisponível ao soltar a trava %s (%s).', chave, e)


def _registrado_por_api(parcela, conta=None):
    """D40: boleto registrado no banco pelo Cobrança_API (sem 2ª via local)."""
    from financeiro.services.boleto_registrado import boleto_registrado_por_api
    return boleto_registrado_por_api(parcela, conta)


def _pdf_registrado_portal(parcela, conta):
    """D40: PDF do título registrado (guardado ou consultado com os tempos do portal)."""
    from financeiro.services.boleto_registrado import pdf_boleto_registrado
    return pdf_boleto_registrado(parcela, conta, cliente=_cliente_api_portal())


MSG_BOLETO_REGISTRADO_SEM_PDF = (
    'Não foi possível obter o PDF do boleto registrado no banco agora. Use a linha '
    'digitável ou o Pix desta parcela, ou tente de novo em alguns minutos. Se o '
    'problema continuar, fale com a imobiliária.'
)


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def download_segunda_via(request, parcela_id):
    """
    Gera e baixa o PDF da 2ª via com juros/multa recalculados para hoje.
    D40: boleto registrado no banco (C6/Sicoob/Inter) não tem 2ª via local —
    baixa o PDF do próprio título registrado (guardado ou consultado no
    Cobrança_API com os tempos do portal).

    POST /portal/boletos/<parcela_id>/segunda-via/ (com CSRF): gerar a 2ª via
    chama o banco, então não acontece num GET. Uma geração por parcela de cada
    vez: o segundo pedido simultâneo recebe "já está sendo gerada, aguarde".
    Erros voltam em JSON para o botão da tela (Accept: application/json) ou
    como mensagem em "Meus boletos", no mesmo filtro e página.
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    parcela, conta, erro, status = _parcela_segunda_via_do_comprador(
        _q_contratos(request, 'contrato__'), parcela_id)
    if erro:
        return _falha_segunda_via(
            request, f'Não foi possível gerar a 2ª via: {erro.rstrip(".")}.', status)

    chave = _chave_trava_segunda_via(parcela.pk)
    if not _travar_parcela(chave, request.user.pk):
        return _falha_segunda_via(request, MSG_SEGUNDA_VIA_EM_ANDAMENTO, 409)

    registrado = _registrado_por_api(parcela)
    try:
        if hasattr(request.user, 'acesso_comprador'):
            pagina = 'boleto_registrado' if registrado else 'segunda_via'
            registrar_log_acesso(request, request.user.acesso_comprador, f'{pagina}_{parcela_id}')
        if registrado:
            # D40: boleto registrado no banco — entrega o PDF do próprio título
            # (o banco cobra a multa e os juros registrados); sem 2ª via local.
            try:
                pdf = _pdf_registrado_portal(parcela, conta)
            except Exception as e:
                logger.exception('Portal: erro no PDF registrado da parcela pk=%s: %s', parcela.pk, e)
                pdf = None
            resultado = {'sucesso': bool(pdf), 'pdf_content': pdf,
                         'erro': '' if pdf else 'PDF do título registrado indisponível'}
        else:
            try:
                resultado = _gerar_pdf_segunda_via(parcela, conta) or {}
            except Exception as e:
                logger.exception('Portal: erro ao gerar 2ª via da parcela pk=%s: %s', parcela.pk, e)
                resultado = {'sucesso': False}
    finally:
        _destravar_parcela(chave)

    if registrado:
        if resultado.get('sucesso'):
            contrato = parcela.contrato
            return _resposta_pdf(
                resultado['pdf_content'],
                f'boleto_{contrato.numero_contrato}_{parcela.numero_parcela}.pdf')
        logger.warning('Portal: PDF registrado da parcela pk=%s indisponível', parcela.pk)
        return _falha_segunda_via(request, MSG_BOLETO_REGISTRADO_SEM_PDF, 503)

    if resultado.get('sucesso') and resultado.get('pdf_content'):
        contrato = parcela.contrato
        fname = f'segunda_via_{contrato.numero_contrato}_parcela_{parcela.numero_parcela}.pdf'
        response = HttpResponse(resultado['pdf_content'], content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{fname}"'
        response['Cache-Control'] = 'private, no-store'
        return response

    # O detalhe técnico fica no log; o comprador recebe uma mensagem simples.
    logger.warning('Portal: 2ª via da parcela pk=%s não gerada: %s',
                   parcela.pk, resultado.get('erro') or 'sem PDF na resposta')
    return _falha_segunda_via(request, MSG_SEGUNDA_VIA_FALHOU, 503)


# =============================================================================
# D38 : POST /portal/boletos/<id>/gerar-boleto/ — parcela em aberto sem boleto
# =============================================================================

MSG_GERAR_BOLETO_EM_ANDAMENTO = (
    'O boleto desta parcela já está sendo gerado. Aguarde alguns instantes; '
    'o download começa assim que ficar pronto.'
)
MSG_GERAR_BOLETO_FALHOU = (
    'Não foi possível gerar o boleto agora: o serviço de boletos do banco não '
    'respondeu. Tente de novo em alguns minutos. Se o problema continuar, fale '
    'com a imobiliária.'
)
MSG_GERAR_BOLETO_AGUARDANDO_BANCO = (
    'O banco ainda está registrando o boleto desta parcela. Tente de novo mais '
    'tarde ou fale com a imobiliária.'
)
MSG_BOLETO_GERADO_SEM_PDF = (
    'O boleto foi gerado, mas o PDF ainda não ficou pronto. Atualize a página: '
    'as formas de pagamento aparecem na parcela.'
)
MSG_BOLETO_GERADO_SEM_PDF_ATUALIZADO = (
    'O boleto foi gerado, mas o PDF com o valor de hoje ainda não ficou pronto. '
    'Atualize a página e use “Gerar 2ª via atualizada”.'
)


def _falha_gerar_boleto(request, mensagem, status, imobiliaria=None, **extra):
    """Erro da geração: JSON para o botão (com os contatos, quando cabem) ou mensagem."""
    if imobiliaria is not None:
        mensagem = mensagem + _texto_contato(imobiliaria)
    if _quer_json(request):
        return JsonResponse({'sucesso': False, 'erro': mensagem, **extra}, status=status)
    messages.error(request, mensagem)
    return redirect(_url_meus_boletos(request))


def _resposta_pdf(conteudo, nome):
    response = HttpResponse(conteudo, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{nome}"'
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required(login_url='portal_comprador:login')
@portal_rate_limit
@require_POST
def gerar_boleto_portal(request, parcela_id):
    """
    D38: gera o boleto da parcela em aberto que ainda não tem boleto (vencida
    ou a vencer em até 30 dias) e baixa o PDF.

    Mesmo fluxo da 2ª via: só POST com CSRF, uma geração por parcela de cada
    vez (a mesma trava da 2ª via), tempos do BRCobrança do portal e erros em
    JSON para o botão ou como mensagem em "Meus boletos". A emissão é a da
    imobiliária (`Parcela.gerar_boleto`, conta efetiva da parcela, auditoria
    BOLETO_GERADO); para a parcela vencida de conta offline, o PDF entregue é
    o da 2ª via, com o valor de hoje (D32), como na 2ª via do portal. Conta
    com cobrança registrada (D40): o PDF é o do título registrado.
    """
    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    hoje = timezone.localdate()
    parcela = (
        Parcela.objects.select_related(
            'contrato', 'contrato__comprador', 'contrato__imobiliaria', 'contrato__imovel',
            'conta_bancaria', 'intermediaria_origem',
        )
        .filter(_q_contratos(request, 'contrato__'), pk=parcela_id)
        .first()
    )
    if parcela is None:
        return _falha_gerar_boleto(
            request, 'Não foi possível gerar o boleto: parcela não encontrada.', 404)

    impedimento = _impedimento_gerar_boleto(parcela, hoje)
    if impedimento:
        codigo, mensagem = impedimento
        contato = parcela.contrato.imobiliaria if codigo in ('reajuste', 'sem_conta') else None
        return _falha_gerar_boleto(request, mensagem, 409 if codigo == 'tem_boleto' else 400,
                                   contato, motivo=codigo)

    chave = _chave_trava_segunda_via(parcela.pk)
    if not _travar_parcela(chave, request.user.pk):
        return _falha_gerar_boleto(request, MSG_GERAR_BOLETO_EM_ANDAMENTO, 409)

    inicio = time.monotonic()
    try:
        # Dentro da trava, de novo: outro pedido pode ter acabado de gerar.
        parcela.refresh_from_db()
        impedimento = _impedimento_gerar_boleto(parcela, hoje)
        if impedimento:
            return _falha_gerar_boleto(request, impedimento[1], 409, motivo=impedimento[0])
        conta = _conta_da_segunda_via(parcela)

        if hasattr(request.user, 'acesso_comprador'):
            registrar_log_acesso(request, request.user.acesso_comprador,
                                 f'gerar_boleto_{parcela.pk}')
        # Um cliente só para a emissão registrada e a consulta do PDF: o teto
        # de tempo do portal vale para as duas juntas.
        cliente_api = _cliente_api_portal()
        try:
            resultado = parcela.gerar_boleto(
                conta_bancaria=conta, enviar_email=False,
                servico=_servico_boletos_portal(), cliente_api=cliente_api) or {}
        except Exception as e:
            logger.exception('Portal: erro ao gerar o boleto da parcela pk=%s: %s', parcela.pk, e)
            resultado = {'sucesso': False}

        if not resultado.get('sucesso'):
            logger.warning('Portal: boleto da parcela pk=%s não gerado: %s',
                           parcela.pk, resultado.get('erro') or 'sem resposta')
            if resultado.get('aguardando_confirmacao'):
                return _falha_gerar_boleto(request, MSG_GERAR_BOLETO_AGUARDANDO_BANCO, 409)
            return _falha_gerar_boleto(request, MSG_GERAR_BOLETO_FALHOU, 503,
                                       parcela.contrato.imobiliaria)

        # Como na geração pela imobiliária: auditoria e último mês com boleto
        # (só das mensais; o número da intermediária vem depois do prazo).
        from core.models import registrar_auditoria
        registrar_auditoria(
            request, 'BOLETO_GERADO', 'Parcela', parcela.pk,
            f'Portal do comprador. Nosso número: {parcela.nosso_numero}')
        contrato = parcela.contrato
        if (parcela.tipo_parcela == TipoParcela.NORMAL
                and parcela.numero_parcela > (contrato.ultimo_mes_boleto_gerado or 0)):
            contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela
            contrato.save(update_fields=['ultimo_mes_boleto_gerado'])

        if _registrado_por_api(parcela, conta):
            # D40: boleto registrado — o PDF é o do próprio título (o banco
            # cobra a multa e os juros registrados no pagamento), vencido ou não.
            from financeiro.services.boleto_registrado import pdf_boleto_registrado
            conteudo = resultado.get('pdf_content') or pdf_boleto_registrado(
                parcela, conta, cliente=cliente_api)
            sem_pdf = MSG_BOLETO_GERADO_SEM_PDF
            nome = f'boleto_{contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
        elif parcela.data_vencimento < hoje:
            restante = ORCAMENTO_PORTAL_SEGUNDOS - (time.monotonic() - inicio)
            try:
                pdf = _gerar_pdf_segunda_via(parcela, conta, depois_da_emissao=True,
                                             restante=restante) or {}
            except Exception as e:
                logger.exception('Portal: erro no PDF atualizado da parcela pk=%s: %s',
                                 parcela.pk, e)
                pdf = {}
            conteudo = pdf.get('pdf_content') if pdf.get('sucesso') else None
            sem_pdf = MSG_BOLETO_GERADO_SEM_PDF_ATUALIZADO
            nome = f'segunda_via_{contrato.numero_contrato}_parcela_{parcela.numero_parcela}.pdf'
        else:
            conteudo = resultado.get('pdf_content') or _pdf_do_boleto(parcela)
            sem_pdf = MSG_BOLETO_GERADO_SEM_PDF
            nome = f'boleto_{contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
    finally:
        _destravar_parcela(chave)

    if conteudo:
        return _resposta_pdf(conteudo, nome)
    logger.warning('Portal: boleto da parcela pk=%s gerado sem PDF para baixar', parcela.pk)
    return _falha_gerar_boleto(request, sem_pdf, 503, gerado=True)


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
            _q_contratos(request, 'contrato__'), pk=parcela_id
        )
    except Parcela.DoesNotExist:
        return JsonResponse({'sucesso': False, 'erro': 'Boleto não encontrado'}, status=404)

    if not parcela.nosso_numero:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Boleto não gerado'},
            status=404
        )

    # Item 4: sem código de pagamento para parcela paga, contrato cancelado ou
    # boleto cancelado/baixado/protestado.
    motivo = motivo_sem_pagamento(parcela)
    if motivo:
        return JsonResponse({'sucesso': False, 'erro': motivo, 'pago': parcela.pago}, status=400)

    hoje = timezone.localdate()
    return JsonResponse({
        'sucesso': True,
        'parcela_id': parcela.pk,
        'numero_parcela': parcela.numero_parcela,
        'nosso_numero': parcela.nosso_numero,
        'linha_digitavel': parcela.linha_digitavel or '',
        'codigo_barras': parcela.codigo_barras or '',
        # `valor` segue sendo o valor da parcela; o de hoje vem em `valor_atualizado`.
        'valor': float(parcela.valor_atual),
        **_valores_parcela_json(parcela, hoje),
        'data_vencimento': parcela.data_vencimento.isoformat(),
        'pago': parcela.pago,
    })


# =============================================================================
# 34.4 P2 — Portal expandido: upload de comprovante, histórico unificado e
# simulador de antecipação read-only
# =============================================================================


@login_required(login_url='portal_comprador:login')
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
        Parcela.objects.select_related('contrato', 'contrato__imovel', 'contrato__imobiliaria')
        .filter(_q_contratos(request, 'contrato__')),
        pk=parcela_id,
        pago=False,
    )
    if parcela.contrato.status == StatusContrato.CANCELADO:
        # Contrato cancelado não é cobrado (D09): não recebe comprovante.
        messages.error(
            request, 'O contrato foi encerrado e não recebe comprovante. Fale com a imobiliária.'
        )
        return redirect('portal_comprador:meus_boletos')

    hoje = timezone.localdate()  # data local (não UTC), como nas outras telas
    if not _pode_enviar_comprovante(parcela, hoje):
        # "Já paguei" só para parcela vencida ou que vence em até 30 dias.
        messages.info(
            request,
            f'O envio de comprovante fica disponível a partir de {DIAS_ANTECEDENCIA_COMPROVANTE} '
            'dias antes do vencimento da parcela.'
        )
        return redirect('portal_comprador:meus_boletos')

    pendente_existente = ComprovantePagamentoUpload.objects.filter(
        parcela=parcela,
        status=ComprovantePagamentoUpload.STATUS_PENDENTE,
    ).first()

    # D32: o valor sugerido é o de hoje (com multa e juros) quando vencida.
    valor_atualizado_hoje = _valor_atualizado_portal(parcela, hoje)
    valor_sugerido = (valor_atualizado_hoje.total if valor_atualizado_hoje
                      else centavos(parcela.valor_atual))

    if request.method == 'POST' and seguranca.limite_excedido(
            chave_limite_comprovantes(request.user), LIMITE_COMPROVANTES_POR_HORA,
            JANELA_LIMITE_COMPROVANTES):
        messages.warning(
            request,
            'Você já enviou muitos comprovantes na última hora. Aguarde um pouco e '
            'tente de novo; se precisar, fale com a imobiliária.'
        )
        return redirect('portal_comprador:meus_boletos')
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
            'valor_informado': valor_sugerido,
            'data_pagamento_informada': hoje,
            'forma_pagamento': 'PIX',
        })

    return render(request, 'portal_comprador/upload_comprovante.html', {
        'comprador': comprador,
        'form': form,
        'parcela': parcela,
        'pendente_existente': pendente_existente,
        'valor_atualizado': valor_atualizado_hoje,
        'hoje': hoje,
    })


def chave_limite_comprovantes(usuario):
    """Chave do limite de envios de comprovante da conta (seguranca.limite_excedido)."""
    return f'comprovante:usuario:{usuario.pk}'


LIMITE_HISTORICO = 200  # pagamentos mais recentes mostrados no histórico


@login_required(login_url='portal_comprador:login')
def historico_unificado(request):
    """
    Histórico unificado: pagamentos confirmados, comprovantes enviados e reajustes
    aplicados em todos os contratos do comprador.

    D32: a parcela é a referência. Os pagamentos são os registros de pagamento
    e também as parcelas pagas sem registro (baixa por outro caminho), para o
    histórico nunca dizer "nenhum pagamento" quando há parcelas pagas.
    Reajuste ainda não aplicado não entra.
    """
    from financeiro.models import HistoricoPagamento, Reajuste
    from .models import ComprovantePagamentoUpload

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    q_pagamentos = _q_contratos(request, 'parcela__contrato__')
    q_parcelas = _q_contratos(request, 'contrato__')
    # Registros de pagamento + parcelas pagas sem registro (baixa por retorno,
    # conciliação ou outro caminho que não grava o registro de pagamento).
    registros_qs = (
        HistoricoPagamento.objects
        .filter(q_pagamentos)
        .select_related('parcela', 'parcela__contrato', 'parcela__contrato__imovel',
                        'parcela__contrato__imobiliaria')
    )
    com_registro = HistoricoPagamento.objects.filter(q_pagamentos).values('parcela_id')
    pagas_sem_registro_qs = (
        Parcela.objects
        .filter(q_parcelas, pago=True)
        .exclude(pk__in=com_registro)
        .select_related('contrato', 'contrato__imovel', 'contrato__imobiliaria')
        .defer('boleto_pdf_db')
    )
    total_pagamentos = registros_qs.count() + pagas_sem_registro_qs.count()
    pagamentos = [
        {'parcela': h.parcela, 'data_pagamento': h.data_pagamento, 'valor_pago': h.valor_pago,
         'forma_pagamento': h.get_forma_pagamento_display() or h.forma_pagamento}
        for h in registros_qs.order_by('-data_pagamento', '-criado_em')[:LIMITE_HISTORICO]
    ] + [
        {'parcela': p, 'data_pagamento': p.data_pagamento,
         'valor_pago': p.valor_pago if p.valor_pago is not None else p.valor_atual,
         'forma_pagamento': ''}
        for p in pagas_sem_registro_qs.order_by('-data_pagamento', '-pk')[:LIMITE_HISTORICO]
    ]
    from datetime import date as _date
    pagamentos.sort(key=lambda x: x['data_pagamento'] or _date.min, reverse=True)
    pagamentos = pagamentos[:LIMITE_HISTORICO]

    comprovantes = (
        ComprovantePagamentoUpload.objects
        .filter(q_pagamentos)
        .select_related('parcela', 'parcela__contrato', 'parcela__contrato__imobiliaria')
        .order_by('-criado_em')[:50]
    )

    reajustes = (
        Reajuste.objects
        .filter(q_parcelas, aplicado=True)
        .select_related('contrato')
        .order_by('-data_reajuste')[:50]
    )

    return render(request, 'portal_comprador/historico_unificado.html', {
        'comprador': comprador,
        'pagamentos': pagamentos,
        'total_pagamentos': total_pagamentos,
        'comprovantes': comprovantes,
        'reajustes': reajustes,
    })


def _simulador_ativo(view):
    """
    D39: o simulador de antecipação do portal está desativado
    (`PORTAL_SIMULADOR_ATIVO = False`): a rota responde 404 para todos, antes
    mesmo do login. O código fica para uso futuro.
    """
    from functools import wraps

    @wraps(view)
    def _view(request, *args, **kwargs):
        if not getattr(settings, 'PORTAL_SIMULADOR_ATIVO', False):
            raise Http404('Simulador de antecipação indisponível.')
        return view(request, *args, **kwargs)
    return _view


@_simulador_ativo
@login_required(login_url='portal_comprador:login')
def simulador_antecipacao_portal(request, contrato_id):
    """
    Roadmap 34.4: Simulador de antecipação read-only para o comprador.
    Permite calcular preview mas não aplica — solicitação efetiva fica com admin.
    Desativado pela D39 (ver `_simulador_ativo`).
    """
    from contratos.models import Contrato
    from financeiro.models import Parcela, TipoParcela
    from decimal import Decimal

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato.objects.filter(_q_contratos(request)), pk=contrato_id)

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

def _data_reajuste_aplicado(r):
    """Data mostrada do reajuste aplicado: a da aplicação (local) ou a de referência."""
    if r.data_aplicacao:
        return timezone.localdate(r.data_aplicacao) if timezone.is_aware(r.data_aplicacao) \
            else r.data_aplicacao.date()
    return r.data_reajuste


def _reajustes_aplicados(contrato):
    """Só reajustes efetivamente aplicados nas parcelas (campo `aplicado`)."""
    from financeiro.models import Reajuste
    return Reajuste.objects.filter(contrato=contrato, aplicado=True)


# Limite de notificações na linha do tempo (as mais recentes).
LIMITE_NOTIFICACOES_TIMELINE = 100


@login_required(login_url='portal_comprador:login')
def portal_timeline(request, contrato_id):
    """
    Linha do tempo do contrato, em ordem cronológica: pagamentos, reajustes
    aplicados e notificações efetivamente entregues (enviadas). O limite das
    notificações vale depois de ordenar da mais recente para a mais antiga,
    então as últimas nunca ficam de fora.
    """
    from contratos.models import Contrato
    from financeiro.models import HistoricoPagamento
    from notificacoes.models import Notificacao, StatusNotificacao

    comprador = get_comprador_from_request(request)
    if not comprador:
        messages.error(request, 'Acesso não autorizado.')
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato.objects.filter(_q_contratos(request)), pk=contrato_id)

    eventos = []

    for p in (HistoricoPagamento.objects
              .filter(parcela__contrato=contrato)
              .select_related('parcela')
              .order_by('-data_pagamento')):
        eventos.append({
            'tipo': 'pagamento',
            'data': p.data_pagamento,
            'titulo': f'Parcela {p.parcela.numero_parcela} paga',
            'detalhe': moeda(p.valor_pago),
            'icone': 'fas fa-check-circle',
            'cor': '#2e7d32',
        })

    for r in _reajustes_aplicados(contrato).order_by('-data_reajuste'):
        eventos.append({
            'tipo': 'reajuste',
            'data': _data_reajuste_aplicado(r),
            'titulo': f'Reajuste {r.indice_tipo} aplicado',
            'detalhe': f'{percentual(r.percentual)} — parcelas {r.parcela_inicial}–{r.parcela_final}',
            'icone': 'fas fa-chart-line',
            'cor': '#e65100',
        })

    for n in (Notificacao.objects
              .filter(parcela__contrato=contrato, status=StatusNotificacao.ENVIADA)
              .select_related('parcela')
              .order_by('-data_envio', '-criado_em', '-pk')[:LIMITE_NOTIFICACOES_TIMELINE]):
        quando = n.data_envio or n.criado_em
        eventos.append({
            'tipo': 'notificacao',
            'data': timezone.localdate(quando) if quando else None,
            'titulo': f'Notificação — {n.get_tipo_display() if hasattr(n, "get_tipo_display") else "Aviso"}',
            'detalhe': (n.assunto or '')[:80],
            'icone': 'fas fa-bell',
            'cor': '#1D4ED8',
        })

    from datetime import date as _date
    # Exibição em ordem cronológica (a seleção acima já garantiu as mais recentes).
    eventos.sort(key=lambda e: e['data'] or _date.min)

    return render(request, 'portal_comprador/timeline.html', {
        'comprador': comprador,
        'contrato': contrato,
        'eventos': eventos,
    })


@login_required(login_url='portal_comprador:login')
def portal_timeline_pdf(request, contrato_id):
    """Extrato do contrato em PDF, em ordem cronológica pela data completa."""
    from contratos.models import Contrato
    from financeiro.models import HistoricoPagamento
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    import io

    comprador = get_comprador_from_request(request)
    if not comprador:
        return redirect('portal_comprador:login')

    contrato = get_object_or_404(Contrato.objects.filter(_q_contratos(request)), pk=contrato_id)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=50, bottomMargin=40)
    styles = getSampleStyleSheet()
    elementos = []

    imob = contrato.imobiliaria
    elementos.append(Paragraph(imob.nome if imob else 'Imobiliária', styles['Title']))
    elementos.append(Paragraph(f'Extrato do Contrato {contrato.numero_contrato}', styles['Heading2']))
    elementos.append(Paragraph(f'Comprador: {contrato.comprador.nome}', styles['Normal']))
    elementos.append(Spacer(1, 12))

    # (data, ordem do tipo, linha): ordena pela data completa, não pelo texto
    # "dd/mm/aaaa" (que punha o dia do mês na frente do ano).
    linhas = []
    for p in (HistoricoPagamento.objects
              .filter(parcela__contrato=contrato)
              .select_related('parcela')):
        linhas.append((p.data_pagamento, 0, [
            p.data_pagamento.strftime('%d/%m/%Y'),
            'Pagamento',
            f'Parcela {p.parcela.numero_parcela}',
            moeda(p.valor_pago),
        ]))

    for r in _reajustes_aplicados(contrato):
        quando = _data_reajuste_aplicado(r)
        linhas.append((quando, 1, [
            quando.strftime('%d/%m/%Y'),
            'Reajuste',
            f'{r.indice_tipo}',
            percentual(r.percentual),
        ]))

    linhas.sort(key=lambda item: (item[0], item[1]))
    dados = [['Data', 'Tipo', 'Descrição', 'Valor / Detalhe']] + [linha for _, _, linha in linhas]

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
