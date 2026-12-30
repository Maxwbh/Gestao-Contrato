"""
Views do app Contratos

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from core.permissions import ExigeImobiliariaEditavelMixin, exige_imobiliaria_editavel
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.views import View
from django.views.generic import ListView, CreateView, UpdateView, DeleteView, DetailView
from django.urls import reverse_lazy, reverse
from django.contrib import messages
from django.db import models, transaction
from django.db.models import Q, Sum, Count
from .models import Contrato, StatusContrato, IndiceReajuste, PrestacaoIntermediaria, TabelaJurosContrato, TipoAmortizacao, TipoCorrecao
from .forms import ContratoForm, IndiceReajusteForm, RetificacaoIndiceForm
from core.mixins import PaginacaoMixin, TenantMixin, HashidMixin
from core.mixins import verificar_acesso_tenant
from core.hashids_utils import encode_id, decode_id as _decode_id
import requests
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
import json
import logging
from datetime import datetime
from decimal import Decimal

logger = logging.getLogger(__name__)


def _voltar_url(request, default):
    """Retorna o HTTP_REFERER se for da mesma origem, senão o default."""
    from urllib.parse import urlparse
    ref = request.META.get('HTTP_REFERER', '')
    if ref:
        p = urlparse(ref)
        if not p.netloc or p.netloc == request.get_host():
            return ref
    return default


class ContratoListView(LoginRequiredMixin, TenantMixin, PaginacaoMixin, ListView):
    """Lista todos os contratos"""
    model = Contrato
    template_name = 'contratos/contrato_list.html'
    context_object_name = 'contratos'
    paginate_by = 20

    _SORT_FIELDS = {
        'data_contrato': 'data_contrato',
        'numero':        'numero_contrato',
        'comprador':     'comprador__nome',
        'imovel':        'imovel__identificacao',
        'valor_total':   'valor_total',
        'status':        'status',
    }

    def get_queryset(self):
        queryset = super().get_queryset().select_related(
            'imovel', 'imovel__imobiliaria',
            'comprador',
            'imobiliaria'
        )

        sort_field = self.request.GET.get('sort', 'data_contrato')
        sort_order = self.request.GET.get('order', 'desc')
        db_field = self._SORT_FIELDS.get(sort_field, 'data_contrato')
        ordering = db_field if sort_order == 'asc' else f'-{db_field}'
        queryset = queryset.order_by(ordering)

        # Filtro de busca
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(numero_contrato__icontains=search) |
                Q(comprador__nome__icontains=search) |
                Q(imovel__identificacao__icontains=search) |
                Q(imovel__loteamento__icontains=search)
            )

        # Filtro de status
        status = self.request.GET.get('status')
        if status:
            queryset = queryset.filter(status=status)

        # Filtro de imobiliária
        imobiliaria = self.request.GET.get('imobiliaria')
        if imobiliaria:
            queryset = queryset.filter(imobiliaria_id=imobiliaria)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search'] = self.request.GET.get('search', '')
        context['status_filter'] = self.request.GET.get('status', '')
        context['imobiliaria_filter'] = self.request.GET.get('imobiliaria', '')
        context['sort_field'] = self.request.GET.get('sort', 'data_contrato')
        context['sort_order'] = self.request.GET.get('order', 'desc')
        context['status_choices'] = StatusContrato.choices
        qs_tenant = self.get_queryset()
        counts = qs_tenant.aggregate(
            total=Count('id'),
            ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
            quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
        )
        context['total_contratos'] = counts['total']
        context['contratos_ativos'] = counts['ativos']
        context['contratos_quitados'] = counts['quitados']

        # Lista de imobiliárias para filtro (apenas as acessíveis ao usuário)
        context['imobiliarias'] = self.get_imobiliarias_permitidas()

        # Contratos que precisam de reajuste no mês corrente
        context['contratos_reajuste'] = self._get_contratos_reajuste_pendente()

        from core.breadcrumbs import bc, bc_dashboard
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Contratos'),
        ]
        return context

    def _get_contratos_reajuste_pendente(self):
        """
        Retorna contratos que precisam de reajuste no mês corrente.
        Um contrato precisa de reajuste quando:
        1. Está ativo
        2. Tipo de correção não é FIXO
        3. Passou o prazo de reajuste desde a última atualização
        """
        from django.utils import timezone
        from dateutil.relativedelta import relativedelta

        hoje = timezone.now().date()
        contratos_pendentes = []

        imobs = self.get_imobiliarias_permitidas()
        contratos_ativos = Contrato.objects.filter(
            status=StatusContrato.ATIVO,
            imobiliaria__in=imobs
        ).exclude(
            tipo_correcao=TipoCorrecao.FIXO
        ).select_related('comprador', 'imovel', 'imobiliaria')

        for contrato in contratos_ativos:
            # Contrato 100% pago não recebe reajuste: não há saldo a corrigir.
            # (Antes o badge de reajuste aparecia até em contrato quitado.)
            if contrato.esta_totalmente_pago:
                continue

            # Data base para reajuste
            data_base = contrato.data_ultimo_reajuste or contrato.data_contrato

            # Calcular próxima data de reajuste
            proxima_data_reajuste = data_base + relativedelta(months=contrato.prazo_reajuste_meses)

            # Se a próxima data de reajuste é no mês corrente ou já passou
            if (proxima_data_reajuste.year < hoje.year
                    or (proxima_data_reajuste.year == hoje.year
                        and proxima_data_reajuste.month <= hoje.month)):

                # Calcular meses em atraso
                meses_atraso = (hoje.year - proxima_data_reajuste.year) * 12 + (hoje.month - proxima_data_reajuste.month)

                contratos_pendentes.append({
                    'contrato': contrato,
                    'data_ultimo_reajuste': contrato.data_ultimo_reajuste,
                    'proxima_data_reajuste': proxima_data_reajuste,
                    'meses_atraso': meses_atraso,
                    'tipo_correcao': contrato.get_tipo_correcao_display(),
                })

        # Ordenar por meses em atraso (mais atrasados primeiro)
        contratos_pendentes.sort(key=lambda x: x['meses_atraso'], reverse=True)

        return contratos_pendentes


class ContratoCreateView(LoginRequiredMixin, ExigeImobiliariaEditavelMixin, CreateView):
    """Cria um novo contrato (grupo C: só quem pode editar em alguma imobiliária)"""
    url_sem_edicao = 'contratos:listar'
    model = Contrato
    form_class = ContratoForm
    template_name = 'contratos/contrato_form.html'
    success_url = reverse_lazy('contratos:listar')

    def get_form_kwargs(self):
        # HU-01: limita imobiliária, imóvel e conta ao escopo do usuário.
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Contratos', 'contratos:listar'),
            bc('Novo'),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Contrato {form.instance.numero_contrato} criado com sucesso! Parcelas geradas automaticamente.')
        return super().form_valid(form)

    def form_invalid(self, form):
        # Monta mensagem de erro detalhada
        erros = []
        for campo, lista_erros in form.errors.items():
            nome_campo = form.fields[campo].label if campo in form.fields else campo
            for erro in lista_erros:
                erros.append(f'{nome_campo}: {erro}')

        if erros:
            messages.error(self.request, f'Erro ao criar contrato: {"; ".join(erros[:3])}')
        else:
            messages.error(self.request, 'Erro ao criar contrato. Verifique os dados.')
        return super().form_invalid(form)


class ContratoUpdateView(LoginRequiredMixin, HashidMixin, TenantMixin, UpdateView):
    """Atualiza um contrato existente"""
    model = Contrato
    form_class = ContratoForm
    template_name = 'contratos/contrato_form.html'
    success_url = reverse_lazy('contratos:listar')

    def get_form_kwargs(self):
        # HU-01: limita imobiliária, imóvel e conta ao escopo do usuário.
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        from core.templatetags.hashid_tags import hashid_filter
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Contratos', 'contratos:listar'),
            bc(self.object.numero_contrato, 'contratos:detalhe', hashid_filter(self.object.pk)),
            bc('Editar'),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Contrato {form.instance.numero_contrato} atualizado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        # Monta mensagem de erro detalhada
        erros = []
        for campo, lista_erros in form.errors.items():
            nome_campo = form.fields[campo].label if campo in form.fields else campo
            for erro in lista_erros:
                erros.append(f'{nome_campo}: {erro}')

        if erros:
            messages.error(self.request, f'Erro ao atualizar: {"; ".join(erros[:3])}')
        else:
            messages.error(self.request, 'Erro ao atualizar contrato. Verifique os dados.')
        return super().form_invalid(form)


class ContratoDetailView(LoginRequiredMixin, HashidMixin, TenantMixin, DetailView):
    """Exibe detalhes de um contrato"""
    model = Contrato
    template_name = 'contratos/contrato_detail.html'
    context_object_name = 'contrato'

    def get_queryset(self):
        from django.db.models import Prefetch
        from financeiro.models import Reajuste as _Reajuste
        return super().get_queryset().select_related(
            'imovel', 'imovel__imobiliaria',
            'comprador',
            'imobiliaria'
        ).prefetch_related(
            'parcelas',
            'intermediarias',
            Prefetch('reajustes', queryset=_Reajuste.objects.order_by('-data_reajuste'), to_attr='_reajustes_pre'),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        contrato = self.object
        from django.utils import timezone

        # Parcelas — compute from prefetch cache to avoid extra queries
        # Data local (a mesma de Parcela.esta_vencida), para o contador de
        # atrasadas e o selo "Vencida" da linha nunca discordarem.
        hoje = timezone.localdate()
        todas_parcelas = sorted(contrato.parcelas.all(), key=lambda p: p.numero_parcela)
        context['parcelas'] = todas_parcelas
        pagas = [p for p in todas_parcelas if p.pago]
        pendentes = [p for p in todas_parcelas if not p.pago]
        context['parcelas_pagas'] = len(pagas)
        context['parcelas_pendentes'] = len(pendentes)

        proximas = sorted((p for p in pendentes if p.data_vencimento >= hoje), key=lambda p: p.data_vencimento)
        context['proxima_parcela'] = proximas[0] if proximas else None
        context['proximas_parcelas'] = proximas[:3]
        context['total_boletos'] = sum(1 for p in todas_parcelas if p.tem_boleto)
        context['parcelas_atrasadas'] = sum(1 for p in pendentes if p.data_vencimento < hoje)

        # Computed from prefetch cache — avoids 5 extra DB queries
        total_p = len(todas_parcelas)
        context['progresso'] = (len(pagas) / total_p * 100) if total_p else 0
        valor_pago_parcelas = sum(p.valor_pago or Decimal('0') for p in pagas)
        context['valor_pago_parcelas'] = valor_pago_parcelas
        context['valor_pago'] = valor_pago_parcelas + contrato.valor_entrada

        # Inadimplência no valor de hoje: o cálculo compartilhado do D32
        # (principal + multa + juros, em centavos por parcela). Sem regra nova.
        from financeiro.services.valor_atualizado import (
            ValorAtualizado, valor_atualizado_parcela,
        )
        vencidas = [p for p in pendentes if p.data_vencimento < hoje]
        inadimplencia = ValorAtualizado(data_referencia=hoje)
        for p in vencidas:
            va = valor_atualizado_parcela(p, hoje)
            p.encargos_hoje = va.encargos
            p.total_hoje = va.total
            inadimplencia = inadimplencia + va
        context['inadimplencia'] = inadimplencia
        context['contagem_parcelas'] = {
            'todas': len(todas_parcelas),
            'abertas': len(pendentes),
            'vencidas': len(vencidas),
            'a_vencer': len(pendentes) - len(vencidas),
            'pagas': len(pagas),
        }
        from financeiro.models import TipoParcela as _TP
        from contratos.models import TipoAmortizacao as _TA
        pendentes_normais = [p for p in pendentes if p.tipo_parcela == _TP.NORMAL]
        if contrato.tipo_amortizacao == _TA.SAC:
            saldo = sum((p.amortizacao or p.valor_atual) for p in pendentes_normais)
        else:
            saldo = sum(p.valor_atual for p in pendentes_normais)
        context['saldo_devedor'] = saldo or Decimal('0.00')

        # Reajuste pendente no mês exato do aniversário (antecipacao_meses=0)
        from financeiro.models import Reajuste
        ciclo_pendente = Reajuste.calcular_ciclo_pendente(contrato, antecipacao_meses=0)
        if ciclo_pendente:
            prazo = contrato.prazo_reajuste_meses or 12
            context['reajuste_pendente_desde_parcela'] = (ciclo_pendente - 1) * prazo + 1
        else:
            context['reajuste_pendente_desde_parcela'] = None

        # Reajustes do contrato
        context['reajustes'] = getattr(contrato, '_reajustes_pre', None) or []

        # Índices disponíveis para reajuste manual
        context['indices_reajuste'] = IndiceReajuste.objects.filter(
            ano=timezone.now().year
        ).order_by('-mes').values('tipo_indice').distinct()

        # Tipos de índice únicos para o dropdown
        context['tipos_indice'] = [
            ('IPCA', 'IPCA - IBGE'),
            ('IGPM', 'IGP-M - FGV'),
            ('INCC', 'INCC - FGV'),
            ('INPC', 'INPC - IBGE'),
            ('SELIC', 'SELIC'),
            ('MANUAL', 'Percentual Manual'),
        ]

        # Conta bancária da imobiliária (usa a do contrato ou a principal da imobiliária)
        conta_bancaria = None
        if hasattr(contrato, 'get_conta_bancaria'):
            conta_bancaria = contrato.get_conta_bancaria()
        if not conta_bancaria:
            conta_bancaria = contrato.imobiliaria.contas_bancarias.filter(
                principal=True, ativo=True
            ).first()
        if not conta_bancaria:
            conta_bancaria = contrato.imobiliaria.contas_bancarias.filter(
                ativo=True
            ).first()
        context['conta_bancaria'] = conta_bancaria

        # =====================================================================
        # PRESTAÇÕES INTERMEDIÁRIAS
        # =====================================================================
        if hasattr(contrato, 'intermediarias'):
            from django.utils import timezone as tz
            from dateutil.relativedelta import relativedelta
            # Use prefetch cache — sort in Python to avoid extra queries
            todas_intermediarias = sorted(
                contrato.intermediarias.all(), key=lambda i: i.numero_sequencial
            )
            context['intermediarias'] = todas_intermediarias
            context['total_intermediarias'] = len(todas_intermediarias)
            context['intermediarias_pagas'] = sum(1 for i in todas_intermediarias if i.paga)
            context['intermediarias_pendentes'] = sum(1 for i in todas_intermediarias if not i.paga)
            # Intermediárias vencidas sem boleto gerado — filter in Python
            hoje_inter = tz.now().date()
            vencidas_sem_boleto = [
                inter for inter in todas_intermediarias
                if not inter.paga and inter.parcela_vinculada_id is None
                and (contrato.data_primeiro_vencimento + relativedelta(months=inter.mes_vencimento - 1)).replace(
                    day=min(contrato.dia_vencimento, 28)
                ) <= hoje_inter
            ]
            context['intermediarias_vencidas_sem_boleto'] = vencidas_sem_boleto
        else:
            context['intermediarias'] = []
            context['total_intermediarias'] = 0
            context['intermediarias_pagas'] = 0
            context['intermediarias_pendentes'] = 0
            context['intermediarias_vencidas_sem_boleto'] = []

        # =====================================================================
        # CONTROLE DE BLOQUEIO DE BOLETO POR REAJUSTE
        # =====================================================================
        # verificar_bloqueio_reajuste() retorna bool (True = bloqueado)
        _bloqueado = (
            contrato.verificar_bloqueio_reajuste()
            if hasattr(contrato, 'verificar_bloqueio_reajuste')
            else False
        )
        context['bloqueio_reajuste'] = {
            'bloqueado': bool(_bloqueado),
            'motivo': '',
            'ciclo_atual': 1,
            'ciclo_pendente': None,
        }

        # Verificar status de cada parcela para geração de boleto
        # Batch: prefetch applied reajuste cycles once to avoid N+1 queries
        parcelas_status_boleto = []
        if hasattr(contrato, 'pode_gerar_boleto'):
            from financeiro.models import Reajuste as ReajusteModel
            from django.utils import timezone as _tz
            from dateutil.relativedelta import relativedelta as _rdelta

            _hoje = _tz.now().date()
            _prazo = contrato.prazo_reajuste_meses or 12
            _fixo = contrato.tipo_correcao == TipoCorrecao.FIXO

            # Single query: all applied cycles for this contract
            _applied_cycles = set(
                ReajusteModel.objects.filter(contrato=contrato, aplicado=True)
                .values_list('ciclo', flat=True)
            )

            # Find first blocked cycle (done once, not per parcela)
            _blocked_cycle = None
            _blocked_msg = ''
            if not _fixo:
                for _c in range(2, 9999):
                    _data = contrato.data_contrato + _rdelta(months=(_c - 1) * _prazo)
                    if _hoje < _data:
                        break  # future cycle — stop
                    if _c not in _applied_cycles:
                        _blocked_cycle = _c
                        _blocked_msg = (
                            f"Reajuste do ciclo {_c} pendente desde "
                            f"{_data.strftime('%d/%m/%Y')}. "
                            f"Execute o reajuste antes de gerar boletos."
                        )
                        break

            for parcela in context['parcelas']:
                if _fixo:
                    pode_gerar, motivo = True, "Índice FIXO — sem necessidade de reajuste."
                else:
                    _ciclo_parcela = (parcela.numero_parcela - 1) // _prazo + 1
                    if _ciclo_parcela <= 1:
                        pode_gerar, motivo = True, "Primeiro ciclo — liberado."
                    elif _blocked_cycle is not None and _blocked_cycle <= _ciclo_parcela:
                        pode_gerar, motivo = False, _blocked_msg
                    else:
                        pode_gerar = True
                        motivo = f"Reajuste do ciclo {_ciclo_parcela} aplicado."
                parcelas_status_boleto.append({
                    'parcela': parcela,
                    'pode_gerar_boleto': pode_gerar,
                    'motivo_bloqueio': motivo if not pode_gerar else '',
                })
        else:
            for parcela in context['parcelas']:
                parcelas_status_boleto.append({
                    'parcela': parcela,
                    'pode_gerar_boleto': True,
                    'motivo_bloqueio': '',
                })
        context['parcelas_status_boleto'] = parcelas_status_boleto

        # =====================================================================
        # RESUMO FINANCEIRO DO CONTRATO
        # =====================================================================
        if hasattr(contrato, 'get_resumo_financeiro'):
            context['resumo_financeiro'] = contrato.get_resumo_financeiro()
        else:
            context['resumo_financeiro'] = {}

        # =====================================================================
        # INFORMAÇÕES DE CICLO DE REAJUSTE
        # =====================================================================
        context['ciclo_atual'] = getattr(contrato, 'ciclo_reajuste_atual', 1)
        context['prazo_reajuste'] = getattr(contrato, 'prazo_reajuste_meses', 12)
        context['ultimo_mes_boleto'] = getattr(contrato, 'ultimo_mes_boleto_gerado', 0)

        # =====================================================================
        # Q-04: TABELA DE JUROS ESCALANTES
        # =====================================================================
        context['tabela_juros'] = contrato.tabela_juros.all().order_by('ciclo_inicio')

        # =====================================================================
        # HISTÓRICO DE PAGAMENTOS (3.19)
        # =====================================================================
        from financeiro.models import HistoricoPagamento
        context['historico_pagamentos'] = (
            HistoricoPagamento.objects
            .filter(parcela__contrato=contrato)
            .select_related('parcela')
            .order_by('-data_pagamento')
        )

        # Botão Voltar dinâmico
        from django.urls import reverse
        context['voltar_url'] = _voltar_url(
            self.request, reverse('contratos:listar')
        )

        from core.breadcrumbs import bc, bc_dashboard
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Contratos', 'contratos:listar'),
            bc(contrato.numero_contrato),
        ]

        return context


class ContratoDeleteView(LoginRequiredMixin, HashidMixin, TenantMixin, DeleteView):
    """Cancela um contrato (soft delete via status)"""
    model = Contrato
    template_name = 'core/confirmar_exclusao.html'
    success_url = reverse_lazy('contratos:listar')

    def form_valid(self, form):
        self.object = self.get_object()

        # Verifica se tem parcelas pagas
        parcelas_pagas = self.object.parcelas.filter(pago=True).count()
        if parcelas_pagas > 0:
            messages.error(self.request, f'Não é possível cancelar o contrato. Existem {parcelas_pagas} parcela(s) já paga(s).')
            return redirect('contratos:detalhe', hid=encode_id(self.object.pk))

        # Soft delete - apenas muda o status para CANCELADO
        self.object.status = StatusContrato.CANCELADO
        self.object.save()

        # D33: contrato cancelado invalida na hora os links públicos de boleto.
        from financeiro.services.boleto_publico import invalidar_links_do_contrato
        invalidar_links_do_contrato(self.object)

        # Liberar o imóvel
        if self.object.imovel:
            self.object.imovel.disponivel = True
            self.object.imovel.save()

        messages.success(self.request, f'Contrato {self.object.numero_contrato} cancelado com sucesso!')
        return redirect(self.success_url)


# Views antigas mantidas para compatibilidade
@login_required
def listar_contratos(request):
    """Lista todos os contratos (view antiga)"""
    return ContratoListView.as_view()(request)


@login_required
def detalhe_contrato(request, pk):
    """Exibe detalhes de um contrato (view antiga)"""
    return ContratoDetailView.as_view()(request, pk=pk)


@login_required
def parcelas_contrato(request, hid):
    """Lista todas as parcelas de um contrato"""
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato.objects.select_related('imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, contrato.imobiliaria)
    parcelas = contrato.parcelas.all().order_by('numero_parcela')

    context = {
        'contrato': contrato,
        'parcelas': parcelas,
    }
    return render(request, 'contratos/parcelas.html', context)


@login_required
@require_http_methods(["POST"])
def api_completar_parcelas(request, hid):
    """
    Cria as parcelas faltantes de um contrato sem recriar as existentes.
    Útil após gerar_dados_teste (que cria só até o mês atual).
    """
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=pk)

    existentes = contrato.parcelas.count()
    if existentes >= contrato.numero_parcelas:
        return JsonResponse({
            'status': 'ok',
            'message': 'Nenhuma parcela faltando.',
            'criadas': 0,
        })

    try:
        criados = contrato.completar_parcelas_faltantes()
        messages.success(
            request,
            f'{len(criados)} parcela(s) criada(s) para {contrato.numero_contrato}.'
        )
        return JsonResponse({
            'status': 'ok',
            'message': f'{len(criados)} parcela(s) criada(s).',
            'criadas': len(criados),
            'numeros': criados,
        })
    except Exception as e:
        logger.exception("Erro ao completar parcelas do contrato %s: %s", pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# ==============================================================
# CRUD de Índices de Reajuste
# ==============================================================

# D14 (HU-15): cada operação sobre índices exige a permissão Django própria.
# Superusuário ativo tem todas (has_perm). As permissões são atribuídas por
# usuário (Admin do Django → Usuários → Permissões do usuário).
PERM_INDICE_VER = 'contratos.view_indicereajuste'
PERM_INDICE_ADICIONAR = 'contratos.add_indicereajuste'
PERM_INDICE_ALTERAR = 'contratos.change_indicereajuste'
PERM_INDICE_EXCLUIR = 'contratos.delete_indicereajuste'
PERM_INDICE_IMPORTAR = 'contratos.importar_indice'
PERM_INDICE_RETIFICAR = 'contratos.retificar_indice'


def permissoes_indices(user):
    """Mapa das operações de índices que o usuário pode executar (para a tela)."""
    return {
        'ver': user.has_perm(PERM_INDICE_VER),
        'adicionar': user.has_perm(PERM_INDICE_ADICIONAR),
        'alterar': user.has_perm(PERM_INDICE_ALTERAR),
        'excluir': user.has_perm(PERM_INDICE_EXCLUIR),
        'importar': user.has_perm(PERM_INDICE_IMPORTAR),
        'retificar': user.has_perm(PERM_INDICE_RETIFICAR),
    }


def pode_alterar_indices(user):
    """True se o usuário tem alguma permissão de gestão de índices
    (cadastrar, alterar, excluir, importar ou retificar)."""
    return user.has_perm(PERM_INDICE_VER) and any(
        user.has_perm(p) for p in (PERM_INDICE_ADICIONAR, PERM_INDICE_ALTERAR,
                                   PERM_INDICE_EXCLUIR, PERM_INDICE_IMPORTAR,
                                   PERM_INDICE_RETIFICAR))


class PermissaoIndiceMixin(PermissionRequiredMixin):
    """403 para quem não tem a permissão da operação (login vem antes)."""
    raise_exception = True


class IndiceReajusteListView(LoginRequiredMixin, PermissaoIndiceMixin, PaginacaoMixin, ListView):
    """Lista todos os índices de reajuste (D14: exige `view_indicereajuste`)."""
    model = IndiceReajuste
    template_name = 'contratos/indice_list.html'
    context_object_name = 'indices'
    paginate_by = 50
    permission_required = 'contratos.view_indicereajuste'

    def get_queryset(self):
        queryset = IndiceReajuste.objects.all().order_by('-ano', '-mes', 'tipo_indice')

        # Filtro por tipo
        tipo = self.request.GET.get('tipo')
        if tipo:
            queryset = queryset.filter(tipo_indice=tipo)

        # Filtro por ano
        ano = self.request.GET.get('ano')
        if ano:
            queryset = queryset.filter(ano=ano)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['tipo_filter'] = self.request.GET.get('tipo', '')
        context['pode_alterar_indices'] = pode_alterar_indices(self.request.user)
        context['perms_indices'] = permissoes_indices(self.request.user)
        context['indices_utilizados'] = _indices_utilizados_na_pagina(context.get('indices') or [])
        context['ano_filter'] = self.request.GET.get('ano', '')

        # Anos disponíveis para filtro
        context['anos_disponiveis'] = IndiceReajuste.objects.values_list(
            'ano', flat=True
        ).distinct().order_by('-ano')

        # Tipos de índice
        context['tipos_indice'] = [
            ('IPCA', 'IPCA'),
            ('IGPM', 'IGP-M'),
            ('INCC', 'INCC'),
            ('IGPDI', 'IGP-DI'),
            ('INPC', 'INPC'),
            ('TR', 'TR'),
            ('SELIC', 'SELIC'),
        ]

        # Total de índices
        context['total_indices'] = IndiceReajuste.objects.count()

        # Estatísticas por tipo — contagem agregada (1 query) + último de cada
        # tipo via índice (tipo_indice, ano, mes). Evita carregar TODOS os índices
        # como instâncias completas a cada render (lento conforme o histórico cresce).
        tipos = ['IPCA', 'IGPM', 'INCC', 'IGPDI', 'INPC', 'TR', 'SELIC']
        counts_por_tipo = dict(
            IndiceReajuste.objects.filter(tipo_indice__in=tipos)
            .values_list('tipo_indice')
            .annotate(total=Count('id'))
            .values_list('tipo_indice', 'total')
        )
        # HU-15: última tentativa de importação e contratos afetados por índice
        from .models import UltimaConsultaIndice
        tentativas = {t.tipo_indice: t for t in UltimaConsultaIndice.objects.filter(tipo_indice__in=tipos)}
        contratos_por_tipo = _contratos_ativos_por_indice(self.request.user, tipos)
        estatisticas_indices = []
        for tipo in tipos:
            total = counts_por_tipo.get(tipo, 0)
            tentativa = tentativas.get(tipo)
            afetados = contratos_por_tipo.get(tipo, 0)
            if not (total or tentativa or afetados):
                continue
            ultimo = (
                IndiceReajuste.objects
                .filter(tipo_indice=tipo)
                .order_by('-ano', '-mes')
                .only('tipo_indice', 'ano', 'mes', 'valor')
                .first()
            ) if total else None
            estatisticas_indices.append({
                'tipo': tipo, 'total': total, 'ultimo': ultimo,
                'tentativa': tentativa,
                'contratos_afetados': afetados,
                'competencia_aguardada': _competencia_seguinte(ultimo),
            })
        context['estatisticas_indices'] = estatisticas_indices

        # Contagem de registros fictícios (teste) por tipo — usado pela UI para
        # perguntar antes de substituir por dados reais (sem download redundante).
        context['ficticios_por_tipo'] = dict(
            IndiceReajuste.objects.filter(tipo_indice__in=tipos, fonte__icontains='teste')
            .values_list('tipo_indice')
            .annotate(total=Count('id'))
            .values_list('tipo_indice', 'total')
        )

        # Data do contrato mais antigo (para limite de importação)
        contrato_mais_antigo = Contrato.objects.order_by('data_contrato').first()
        if contrato_mais_antigo:
            context['data_contrato_mais_antigo'] = contrato_mais_antigo.data_contrato
        else:
            context['data_contrato_mais_antigo'] = None

        return context


def _competencia_seguinte(ultimo):
    """'MM/AAAA' do mês seguinte ao último índice gravado (o que a importação
    incremental aguarda), ou '' sem índice."""
    if not ultimo:
        return ''
    ano, mes = (ultimo.ano + 1, 1) if ultimo.mes == 12 else (ultimo.ano, ultimo.mes + 1)
    return f'{mes:02d}/{ano}'


def _contratos_ativos_por_indice(user, tipos):
    """{tipo: nº de contratos ativos corrigidos pelo índice}, no escopo das
    imobiliárias do usuário (todas para superusuário/staff)."""
    from core.models import get_imobiliarias_usuario
    qs = Contrato.objects.filter(status=StatusContrato.ATIVO, tipo_correcao__in=tipos)
    qs = qs.filter(imobiliaria__in=get_imobiliarias_usuario(user))
    return dict(qs.values_list('tipo_correcao').annotate(n=Count('id')).values_list('tipo_correcao', 'n'))


def _indices_utilizados_na_pagina(indices):
    """pks dos índices da página já utilizados em reajuste aplicado (mesma
    regra de `IndiceReajuste.reajustes_que_utilizam`, numa consulta só)."""
    from datetime import date
    from dateutil.relativedelta import relativedelta
    from financeiro.models import Reajuste
    indices = list(indices)
    if not indices:
        return set()
    grafia = {'IGP-M': 'IGPM', 'IGP-DI': 'IGPDI'}
    periodos = {}
    for tipo, ini, fim in (Reajuste.objects
                           .filter(aplicado=True, periodo_referencia_inicio__isnull=False,
                                   periodo_referencia_fim__isnull=False)
                           .values_list('indice_tipo', 'periodo_referencia_inicio',
                                        'periodo_referencia_fim')
                           .distinct()):
        periodos.setdefault(grafia.get(tipo, tipo), set()).add((ini, fim))
    usados = set()
    for idx in indices:
        mes = date(idx.ano, idx.mes, 1)
        limite = mes + relativedelta(months=2)
        if any(ini < limite and fim >= mes for ini, fim in periodos.get(idx.tipo_indice, ())):
            usados.add(idx.pk)
    return usados


def _url_lista_indices_do_tipo(tipo_indice):
    """URL da listagem filtrada pelo tipo — preserva a aba selecionada após
    criar/editar/excluir um índice (a seleção não é mais perdida)."""
    base = reverse('contratos:indices_listar')
    return f'{base}?tipo={tipo_indice}' if tipo_indice else base


def _descrever_reajustes(reajustes, limite=10):
    """'Contrato X (ciclo N), …' para mensagens e histórico."""
    itens = [f'{r.contrato.numero_contrato} (ciclo {r.ciclo})' for r in reajustes[:limite]]
    total = len(reajustes)
    if total > limite:
        itens.append(f'e mais {total - limite}')
    return ', '.join(itens)


def _separar_reajustes_visiveis(reajustes, user):
    """D30: (reajustes das imobiliárias do usuário, nº dos demais).

    A regra que bloqueia alterar/excluir índice utilizado é GLOBAL (conta
    todos os reajustes); a exibição de contrato, ciclo, percentual e data
    fica restrita às imobiliárias do usuário — o restante vira só contagem.
    """
    from core.models import get_imobiliarias_usuario
    if not reajustes:
        return [], 0
    permitidas = set(get_imobiliarias_usuario(user).values_list('pk', flat=True))
    visiveis = [r for r in reajustes if r.contrato.imobiliaria_id in permitidas]
    return visiveis, len(reajustes) - len(visiveis)


def _descrever_reajustes_para(reajustes, user):
    """`_descrever_reajustes` só com os contratos visíveis ao usuário; os de
    outras imobiliárias aparecem apenas como contagem."""
    visiveis, outros = _separar_reajustes_visiveis(reajustes, user)
    partes = [_descrever_reajustes(visiveis)] if visiveis else []
    if outros:
        partes.append(f'{"e " if visiveis else ""}{outros} contrato(s) de outras imobiliárias')
    return ' '.join(partes)


class BloqueioIndiceUtilizadoMixin:
    """D14: índice já utilizado em reajuste aplicado não pode ser alterado nem
    excluído pelo caminho comum. Redireciona à lista com a explicação."""
    acao_bloqueada = 'alterado'

    def dispatch(self, request, *args, **kwargs):
        indice = self.get_object()
        reajustes = list(indice.reajustes_que_utilizam())
        if reajustes:
            msg = (
                f'O índice {indice.tipo_indice} {indice.periodo} já foi utilizado em '
                f'{len(reajustes)} reajuste(s) aplicado(s) '
                f'({_descrever_reajustes_para(reajustes, request.user)}) '
                f'e não pode ser {self.acao_bloqueada} por aqui, para não perder o histórico '
                f'do valor usado.'
            )
            if self.acao_bloqueada == 'alterado':
                if request.user.has_perm(PERM_INDICE_RETIFICAR):
                    msg += ' Use "Retificar" para corrigir o valor com registro no histórico.'
                else:
                    msg += (' A correção exige a permissão de retificar índice; '
                            'peça ao administrador do sistema.')
            messages.error(request, msg)
            return redirect(_url_lista_indices_do_tipo(indice.tipo_indice))
        return super().dispatch(request, *args, **kwargs)


class IndiceReajusteCreateView(LoginRequiredMixin, PermissaoIndiceMixin, CreateView):
    """Cria um novo índice de reajuste"""
    model = IndiceReajuste
    form_class = IndiceReajusteForm
    template_name = 'contratos/indice_form.html'
    permission_required = PERM_INDICE_ADICIONAR

    def form_valid(self, form):
        messages.success(self.request, f'Índice {form.instance} cadastrado com sucesso!')
        return super().form_valid(form)

    def get_success_url(self):
        # Volta para a aba do tipo recém-criado (mantém a seleção).
        return _url_lista_indices_do_tipo(self.object.tipo_indice)


class IndiceReajusteUpdateView(LoginRequiredMixin, PermissaoIndiceMixin, HashidMixin,
                               BloqueioIndiceUtilizadoMixin, UpdateView):
    """Atualiza um índice de reajuste (só os ainda não utilizados em reajuste)."""
    model = IndiceReajuste
    form_class = IndiceReajusteForm
    template_name = 'contratos/indice_form.html'
    permission_required = PERM_INDICE_ALTERAR
    acao_bloqueada = 'alterado'

    def form_valid(self, form):
        messages.success(self.request, f'Índice {form.instance} atualizado com sucesso!')
        return super().form_valid(form)

    def get_success_url(self):
        # Mantém a aba do índice editado selecionada após salvar.
        return _url_lista_indices_do_tipo(self.object.tipo_indice)


class IndiceReajusteDeleteView(LoginRequiredMixin, PermissaoIndiceMixin, HashidMixin,
                               BloqueioIndiceUtilizadoMixin, DeleteView):
    """Exclui um índice de reajuste (só os ainda não utilizados em reajuste)."""
    model = IndiceReajuste
    template_name = 'core/confirmar_exclusao.html'
    success_url = reverse_lazy('contratos:indices_listar')
    permission_required = PERM_INDICE_EXCLUIR
    acao_bloqueada = 'excluído'

    def form_valid(self, form):
        label = str(self.object)
        # Captura o tipo antes da exclusão para voltar à mesma aba.
        self._tipo_excluido = self.object.tipo_indice
        response = super().form_valid(form)
        messages.success(self.request, f'Índice {label} excluído com sucesso!')
        return response

    def get_success_url(self):
        return _url_lista_indices_do_tipo(getattr(self, '_tipo_excluido', ''))


class IndiceReajusteRetificarView(LoginRequiredMixin, PermissaoIndiceMixin, HashidMixin, UpdateView):
    """D14: retifica índice já utilizado em reajuste, preservando o histórico.

    Registra valores antes/depois, quem e quando em `RetificacaoIndice`. NÃO
    recalcula parcelas: o recálculo segue o fluxo de reajuste existente
    (desfazer e reaplicar o reajuste, ou alterar o percentual dele).
    """
    model = IndiceReajuste
    form_class = RetificacaoIndiceForm
    template_name = 'contratos/indice_retificar.html'
    permission_required = (PERM_INDICE_VER, PERM_INDICE_RETIFICAR)

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        self.reajustes = list(obj.reajustes_que_utilizam())
        return obj

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not self.reajustes:
            return self._nao_utilizado()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not self.reajustes:
            return self._nao_utilizado()
        return super().post(request, *args, **kwargs)

    def _nao_utilizado(self):
        messages.info(
            self.request,
            f'O índice {self.object.tipo_indice} {self.object.periodo} ainda não foi utilizado '
            f'em reajuste. Corrija-o pela edição comum.')
        return redirect(_url_lista_indices_do_tipo(self.object.tipo_indice))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['reajustes'], ctx['reajustes_outras_imobiliarias'] = _separar_reajustes_visiveis(
            self.reajustes, self.request.user)
        ctx['total_reajustes'] = len(self.reajustes)
        ctx['historico'] = self.object.retificacoes.select_related('usuario')
        return ctx

    def form_valid(self, form):
        from .models import RetificacaoIndice

        campos = RetificacaoIndiceForm.CAMPOS_HISTORICO

        def _snap(obj):
            return {c: (str(getattr(obj, c)) if getattr(obj, c) is not None else None)
                    for c in campos}

        with transaction.atomic():
            anterior = IndiceReajuste.objects.select_for_update().get(pk=self.object.pk)
            dados_anteriores = _snap(anterior)
            self.object = form.save()
            RetificacaoIndice.objects.create(
                indice=self.object,
                tipo_indice=self.object.tipo_indice,
                ano=self.object.ano,
                mes=self.object.mes,
                valor_anterior=anterior.valor,
                valor_novo=self.object.valor,
                dados_anteriores=dados_anteriores,
                dados_novos=_snap(self.object),
                motivo=form.cleaned_data['motivo'],
                reajustes_afetados=_descrever_reajustes(self.reajustes, limite=200),
                usuario=self.request.user,
            )
        logger.info(
            'Índice %s %s retificado por %s: %s -> %s',
            self.object.tipo_indice, self.object.periodo, self.request.user.pk,
            anterior.valor, self.object.valor,
        )
        messages.success(
            self.request,
            f'Índice {self.object.tipo_indice} {self.object.periodo} retificado: '
            f'{anterior.valor}% → {self.object.valor}%. O histórico foi registrado.')
        messages.warning(
            self.request,
            f'As parcelas NÃO foram recalculadas. {len(self.reajustes)} reajuste(s) aplicado(s) '
            f'usaram o valor anterior ({_descrever_reajustes_para(self.reajustes, self.request.user)}). '
            f'Para refletir o '
            f'novo valor, desfaça e reaplique o reajuste ou altere o percentual dele na tela '
            f'de reajustes do contrato.')
        return redirect(_url_lista_indices_do_tipo(self.object.tipo_indice))


# ==============================================================
# APIs para buscar índices do IBGE/BCB
# ==============================================================

# As APIs oficiais (BCB/SGS e IBGE/SIDRA) às vezes respondem devagar a partir do
# Render — observado ReadTimeout em 30s. Usamos um timeout de leitura maior e uma
# retentativa, mantendo a soma abaixo do timeout do gunicorn (120s):
#   2 tentativas × 45s + 1s de espera ≈ 91s.
_INDICE_READ_TIMEOUT = 45
_INDICE_CONNECT_TIMEOUT = 10
_INDICE_TENTATIVAS = 2


def _http_get_indice(url):
    """
    GET resiliente para as APIs de índices: timeout de leitura folgado e uma
    retentativa em timeout/erro de conexão (a 1ª chamada à BCB costuma ser lenta).
    Levanta a última exceção se todas as tentativas falharem.
    """
    import time as _time
    ultimo_erro = None
    for tentativa in range(_INDICE_TENTATIVAS):
        try:
            resp = requests.get(
                url, timeout=(_INDICE_CONNECT_TIMEOUT, _INDICE_READ_TIMEOUT)
            )
            resp.raise_for_status()
            return resp
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            ultimo_erro = e
            logger.warning(
                "Índices: tentativa %d/%d falhou (%s) para %s",
                tentativa + 1, _INDICE_TENTATIVAS, e.__class__.__name__, url,
            )
            if tentativa < _INDICE_TENTATIVAS - 1:
                _time.sleep(1)
    raise ultimo_erro


def _series_por_variavel_sidra(data):
    """
    Indexa a resposta da SIDRA por id de variável → série {periodo: valor}.

    Mais robusto que acessar por posição (data[0], data[1]…): se o IBGE mudar a
    ordem das variáveis, continua correto.
    """
    out = {}
    for var in data or []:
        try:
            serie = var['resultados'][0]['series'][0]['serie']
        except (KeyError, IndexError, TypeError):
            serie = {}
        out[str(var.get('id'))] = serie
    return out


def _parse_valor_indice(valor):
    """
    Converte o valor bruto da API (IBGE/BCB) para float de forma robusta.

    Trata: None, marcadores de ausência ('-', '...', ''), número já numérico e
    string com vírgula ou ponto decimal. Retorna None quando não há valor válido
    (evita gravar 0,0000% por engano quando a API não publicou o mês).
    """
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip()
    if s in ('', '-', '...', 'NaN', 'null'):
        return None
    # API IBGE usa vírgula decimal; BCB usa ponto. Normaliza para ponto.
    s = s.replace(',', '.')
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _preencher_numero_indice(tipo_indice, indices):
    """
    Garante `numero_indice` em todos os meses, para o cálculo exato (Método 1 em
    IndiceReajuste.get_acumulado_periodo).

    - IBGE (IPCA/INPC) já traz o número-índice oficial → mantido.
    - Séries do BCB/FGV (IGP-M, IGP-DI, INCC, TR, SELIC) não publicam número-índice
      junto da variação → encadeamos a partir das variações mensais:
      C(t) = C(t-1) × (1 + valor/100). Como o cálculo de acumulado usa a RAZÃO
      C(fim)/C(início), a base é arbitrária e se cancela; semeamos com o
      número-índice do mês imediatamente anterior (continuidade com o histórico)
      ou 100 quando não houver.
    """
    from contratos.models import IndiceReajuste

    pendentes = [d for d in indices
                 if d.get('valor') is not None and d.get('numero_indice') is None]
    if not pendentes:
        return

    indices.sort(key=lambda d: (d['ano'], d['mes']))
    primeiro = next(d for d in indices if d.get('valor') is not None)
    pa, pm = (primeiro['ano'] - 1, 12) if primeiro['mes'] == 1 else (primeiro['ano'], primeiro['mes'] - 1)
    prev = IndiceReajuste.objects.filter(tipo_indice=tipo_indice, ano=pa, mes=pm).first()
    corrente = (
        float(prev.numero_indice)
        if prev and prev.numero_indice and prev.numero_indice > 0
        else 100.0
    )

    for d in indices:
        if d.get('valor') is None:
            continue
        if d.get('numero_indice') is not None:
            # Mês com número-índice oficial: ressincroniza o encadeamento.
            corrente = float(d['numero_indice'])
            continue
        corrente = corrente * (1 + d['valor'] / 100.0)
        d['numero_indice'] = round(corrente, 4)


def _preencher_acumulados(tipo_indice, indices):
    """
    Preenche `acumulado_ano` e `acumulado_12m` quando ausentes, derivando-os do
    número-índice (razão entre meses) — o IBGE já traz os oficiais, as séries do
    BCB não. Usa o número-índice dos próprios meses importados e dos já gravados:

        acum_ano(t)  = NI(t) / NI(dez ano anterior) − 1
        acum_12m(t)  = NI(t) / NI(mesmo mês ano anterior) − 1

    Meses sem o mês de referência disponível ficam sem acumulado (não há como
    calcular) — sem reprocessamento perpétuo.
    """
    from contratos.models import IndiceReajuste

    alvo = [d for d in indices
            if d.get('valor') is not None and d.get('numero_indice') is not None
            and (d.get('acumulado_ano') is None or d.get('acumulado_12m') is None)]
    if not alvo:
        return

    ni = {(d['ano'], d['mes']): float(d['numero_indice'])
          for d in indices if d.get('numero_indice') is not None}
    for ano, mes, num in (IndiceReajuste.objects
                          .filter(tipo_indice=tipo_indice, numero_indice__isnull=False)
                          .values_list('ano', 'mes', 'numero_indice')):
        ni.setdefault((ano, mes), float(num))

    for d in alvo:
        a, m, cur = d['ano'], d['mes'], float(d['numero_indice'])
        if d.get('acumulado_ano') is None:
            ref = ni.get((a - 1, 12))
            if ref and ref > 0:
                d['acumulado_ano'] = round((cur / ref - 1) * 100, 4)
        if d.get('acumulado_12m') is None:
            ref = ni.get((a - 1, m))
            if ref and ref > 0:
                d['acumulado_12m'] = round((cur / ref - 1) * 100, 4)


def _primeiro_mes_impreciso(tipo_indice):
    """
    (ano, mes) do registro REAL mais antigo SEM número-índice — dado impreciso
    que impede o cálculo exato. Usado para, na importação, voltar à fonte e
    enriquecer os meses já gravados sem número-índice. Retorna None se não houver.

    Critério deliberadamente restrito a `numero_indice` ausente (sempre
    recalculável); acumulados podem faltar legitimamente nos meses iniciais do
    histórico e não devem disparar reimportação a cada vez.
    """
    return (IndiceReajuste.objects
            .filter(tipo_indice=tipo_indice, numero_indice__isnull=True)
            .exclude(fonte__icontains='teste')
            .order_by('ano', 'mes')
            .values_list('ano', 'mes')
            .first())


def _periodo_base_importacao(tipo_indice, sobrescrever, ano_req, mes_req):
    """
    Determina (ano_inicio, mes_inicio) para a importação de índices.

    - Pedido explícito de período tem prioridade.
    - sobrescrever=True: busca desde o contrato mais antigo (cobre todo o
      histórico necessário) para regravar TODOS os meses com dados reais.
    - Dados imprecisos (meses reais sem número-índice): volta à fonte a partir do
      mês impreciso mais antigo para enriquecê-los (backfill).
    - Caso contrário (incremental): começa no mês seguinte ao último índice já
      cadastrado; se não houver nenhum, parte do contrato mais antigo.
    """
    if ano_req:
        return int(ano_req), int(mes_req or 1)

    contrato_mais_antigo = Contrato.objects.order_by('data_contrato').first()
    if contrato_mais_antigo:
        base_ano = contrato_mais_antigo.data_contrato.year
        base_mes = contrato_mais_antigo.data_contrato.month
    else:
        base_ano, base_mes = datetime.now().year - 5, 1

    if sobrescrever:
        return base_ano, base_mes

    # Backfill de dados imprecisos: reimporta desde o 1º mês sem número-índice.
    impreciso = _primeiro_mes_impreciso(tipo_indice)
    if impreciso:
        return impreciso[0], impreciso[1]

    ultimo_indice = IndiceReajuste.objects.filter(
        tipo_indice=tipo_indice
    ).order_by('-ano', '-mes').first()
    if ultimo_indice:
        ano_inicio = ultimo_indice.ano
        mes_inicio = ultimo_indice.mes + 1
        if mes_inicio > 12:
            mes_inicio = 1
            ano_inicio += 1
        return ano_inicio, mes_inicio
    return base_ano, base_mes


def _mudou_indice(antes, obj):
    """True se o mês reimportado difere do gravado (valor, acumulados,
    número-índice ou fonte), comparando com a precisão do banco (4 casas)."""
    def _q(v):
        if v is None:
            return None
        return Decimal(str(v)).quantize(Decimal('0.0001'))
    depois = (obj.valor, obj.valor_acumulado_ano, obj.valor_acumulado_12m,
              obj.numero_indice, obj.fonte)
    return any(
        (a != d) if i == 4 else (_q(a) != _q(d))
        for i, (a, d) in enumerate(zip(antes, depois))
    )


def _registrar_tentativa_indice(tipo_indice, situacao, usuario, competencia='', mensagem=''):
    """HU-15: guarda a última tentativa de importação do índice (para a tela
    mostrar quando foi e o que aconteceu). Falha aqui nunca derruba a importação."""
    from django.utils import timezone
    from .models import UltimaConsultaIndice
    try:
        UltimaConsultaIndice.objects.update_or_create(
            tipo_indice=tipo_indice,
            defaults={
                'data': timezone.now(),
                'situacao': situacao,
                'competencia_aguardada': competencia or '',
                'mensagem': (mensagem or '')[:1000],
                'usuario': usuario if getattr(usuario, 'is_authenticated', False) else None,
            },
        )
    except Exception:  # pragma: no cover - registro informativo
        logger.exception('Falha ao registrar tentativa de importação de %s', tipo_indice)


@login_required
@require_http_methods(["POST"])
def importar_indices_ibge(request):
    """
    Importa índices do IBGE (IPCA/INPC) e BCB (IGP-M, IGP-DI, INCC, TR, SELIC).
    API IBGE (SIDRA): https://servicodados.ibge.gov.br/api/docs/agregados
    API BCB: https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados

    Quando já existem índices do tipo e o cliente não confirmou (`sobrescrever`),
    retorna `requer_confirmacao=True` para que a UI pergunte antes de substituir
    os dados existentes (inclusive fictícios/teste) por dados reais.
    """
    if not request.user.has_perm(PERM_INDICE_IMPORTAR):
        return JsonResponse(
            {'success': False,
             'error': 'Você não tem permissão para importar índices. '
                      'Peça ao administrador do sistema.'},
            status=403,
        )
    try:
        data = json.loads(request.body)
        tipo_indice = data.get('tipo_indice', 'IPCA')
        ano_inicio = data.get('ano_inicio')
        mes_inicio = data.get('mes_inicio', 1)
        sobrescrever = bool(data.get('sobrescrever', False))

        if tipo_indice not in ('IPCA', 'IGPM', 'INCC', 'IGPDI', 'INPC', 'TR', 'SELIC'):
            return JsonResponse({'success': False, 'error': 'Tipo de índice inválido'}, status=400)

        # Confirmação só quando há dados FICTÍCIOS (teste) a substituir. Se os
        # dados existentes já são reais, não há nada a confirmar nem por que
        # rebaixar tudo — a importação apenas completa os meses faltantes
        # (incremental), sem re-download desnecessário do histórico.
        existentes_qs = IndiceReajuste.objects.filter(tipo_indice=tipo_indice)
        total_existente = existentes_qs.count()
        total_ficticios = existentes_qs.filter(fonte__icontains='teste').count()
        if total_ficticios > 0 and not sobrescrever and not ano_inicio:
            return JsonResponse({
                'success': False,
                'requer_confirmacao': True,
                'tipo_indice': tipo_indice,
                'total_existente': total_existente,
                'total_ficticios': total_ficticios,
                'message': (
                    f'Existem {total_ficticios} registro(s) fictício(s) (teste) de '
                    f'{tipo_indice}. Deseja substituí-los pelos dados reais das APIs '
                    'oficiais (IBGE/Banco Central)?'
                ),
            })

        # Determinar data de início (sobrescrever ⇒ histórico completo)
        ano_inicio, mes_inicio = _periodo_base_importacao(
            tipo_indice, sobrescrever, ano_inicio, mes_inicio
        )

        # Buscar dados da API. Falha de consulta (rede/timeout/HTTP/JSON) levanta
        # FalhaConsultaIndice — não se confunde com "nada novo publicado".
        try:
            indices = _buscar_indices_api(tipo_indice, ano_inicio, mes_inicio)
        except FalhaConsultaIndice as e:
            erro = (
                f'Erro de consulta: não foi possível consultar a fonte oficial '
                f'({e.fonte}) agora. Nenhum dado foi gravado. Isso não significa que '
                f'os índices estão atualizados — tente novamente em instantes.'
            )
            _registrar_tentativa_indice(tipo_indice, 'erro_consulta', request.user,
                                        f'{int(mes_inicio):02d}/{ano_inicio}', erro)
            return JsonResponse({
                'success': False,
                'situacao': 'erro_consulta',
                'pode_tentar_novamente': True,
                'error': erro,
            }, status=502)

        # Nenhum dado novo, mas a fonte respondeu: no modo incremental é
        # "publicação pendente" (o mês seguinte ainda não saiu), não erro. Fica
        # claro que a competência aguardada não chegou e a nova tentativa segue
        # disponível na tela.
        if not indices:
            incremental = (not sobrescrever) and total_existente > 0
            competencia = f'{int(mes_inicio):02d}/{ano_inicio}'
            if incremental:
                _registrar_tentativa_indice(
                    tipo_indice, 'publicacao_pendente', request.user, competencia,
                    f'A fonte oficial ainda não publicou o {tipo_indice} de {competencia}.')
                return JsonResponse({
                    'success': True,
                    'situacao': 'publicacao_pendente',
                    'pode_tentar_novamente': True,
                    'competencia_aguardada': competencia,
                    'message': (
                        f'Publicação pendente: a fonte oficial respondeu, mas ainda não '
                        f'publicou o {tipo_indice} a partir de {competencia}. Nenhum dado '
                        f'foi alterado. Tente novamente após a divulgação.'
                    ),
                    'created': 0, 'updated': 0, 'ignored': 0, 'total': 0,
                })
            _registrar_tentativa_indice(
                tipo_indice, 'sem_dados', request.user, competencia,
                f'A fonte oficial não retornou dados a partir de {competencia}.')
            return JsonResponse({
                'success': False,
                'situacao': 'sem_dados',
                'pode_tentar_novamente': True,
                'error': (
                    'A API oficial (IBGE/Banco Central) não retornou dados para o período '
                    f'a partir de {competencia}. Nenhum dado foi gravado — tente novamente '
                    'em instantes.'
                ),
            }, status=502)

        # Garante numero_indice em todos os meses (oficial do IBGE ou encadeado
        # nas séries do BCB/FGV) para o cálculo exato de acumulado (Método 1) e,
        # a partir dele, preenche os acumulados (ano/12m) onde faltarem.
        _preencher_numero_indice(tipo_indice, indices)
        _preencher_acumulados(tipo_indice, indices)

        # Salvar índices no banco usando bulk operations para melhor performance
        count_created = 0
        count_updated = 0

        # Buscar índices existentes para este tipo
        existing_indices = {
            (idx.ano, idx.mes): idx
            for idx in IndiceReajuste.objects.filter(tipo_indice=tipo_indice)
        }

        from django.utils import timezone
        to_create = []
        to_update = []
        count_ignorados = 0
        count_sem_mudanca = 0
        now = timezone.now()
        # D14: meses já utilizados em reajuste aplicado não são sobrescritos
        # pela importação — só recebem dados que estavam vazios. Valor
        # divergente da fonte é reportado para retificação (com histórico).
        utilizados = _indices_utilizados_na_pagina(existing_indices.values())
        divergentes = []

        for indice_data in indices:
            valor = indice_data.get('valor')
            if valor is None:
                # Mês sem valor real publicado: não grava (evita 0,0000% falso).
                count_ignorados += 1
                continue

            key = (indice_data['ano'], indice_data['mes'])

            if key in existing_indices and existing_indices[key].pk in utilizados:
                obj = existing_indices[key]
                if Decimal(str(round(valor, 4))) != obj.valor:
                    divergentes.append(obj.periodo)
                    continue
                preencheu = False
                for campo, chave in (('valor_acumulado_ano', 'acumulado_ano'),
                                     ('valor_acumulado_12m', 'acumulado_12m'),
                                     ('numero_indice', 'numero_indice')):
                    if getattr(obj, campo) is None and indice_data.get(chave) is not None:
                        setattr(obj, campo, indice_data.get(chave))
                        preencheu = True
                if preencheu:
                    obj.data_importacao = now
                    to_update.append(obj)
                    count_updated += 1
                continue

            if key in existing_indices:
                # Atualizar existente com dado real
                obj = existing_indices[key]
                # HU-15: "atualizados" conta só o que mudou de fato; mês reimportado
                # igual à fonte continua sendo regravado (data_importacao), mas não
                # infla a contagem.
                _antes = (obj.valor, obj.valor_acumulado_ano, obj.valor_acumulado_12m,
                          obj.numero_indice, obj.fonte)
                obj.valor = valor
                obj.valor_acumulado_ano = indice_data.get('acumulado_ano')
                obj.valor_acumulado_12m = indice_data.get('acumulado_12m')
                obj.fonte = indice_data.get('fonte', 'API')
                # Grava o número-índice de referência (oficial do IBGE ou
                # encadeado nas séries do BCB) para o cálculo exato (Método 1).
                obj.numero_indice = indice_data.get('numero_indice')
                obj.data_importacao = now
                to_update.append(obj)
                if _mudou_indice(_antes, obj):
                    count_updated += 1
                else:
                    count_sem_mudanca += 1
            else:
                # Criar novo
                to_create.append(IndiceReajuste(
                    tipo_indice=tipo_indice,
                    ano=indice_data['ano'],
                    mes=indice_data['mes'],
                    valor=valor,
                    valor_acumulado_ano=indice_data.get('acumulado_ano'),
                    valor_acumulado_12m=indice_data.get('acumulado_12m'),
                    numero_indice=indice_data.get('numero_indice'),
                    fonte=indice_data.get('fonte', 'API'),
                    data_importacao=now,
                ))
                count_created += 1

        # Bulk create novos registros
        if to_create:
            IndiceReajuste.objects.bulk_create(to_create, batch_size=100)

        # Bulk update registros existentes
        if to_update:
            IndiceReajuste.objects.bulk_update(
                to_update,
                ['valor', 'valor_acumulado_ano', 'valor_acumulado_12m',
                 'numero_indice', 'fonte', 'data_importacao'],
                batch_size=100
            )

        # Limpeza de itens inválidos após sobrescrita: numa importação completa,
        # qualquer registro NÃO atualizado por esta rodada (data_importacao != now)
        # que ainda seja fictício (teste) ou tenha valor zero é resíduo inválido
        # — remove para a base ficar só com dados reais e não-zerados.
        removidos_invalidos = 0
        if sobrescrever:
            invalidos_qs = (
                IndiceReajuste.objects
                .filter(tipo_indice=tipo_indice)
                .filter(Q(fonte__icontains='teste') | Q(valor=0))
                .exclude(data_importacao=now)
                .exclude(pk__in=utilizados)
            )
            removidos_invalidos = invalidos_qs.count()
            if removidos_invalidos:
                invalidos_qs.delete()

        msg = f'Importação concluída! {count_created} novos, {count_updated} atualizados.'
        if count_sem_mudanca:
            msg += f' {count_sem_mudanca} mês(es) conferido(s) sem alteração.'
        if count_ignorados:
            msg += f' {count_ignorados} mês(es) sem valor publicado foram ignorados.'
        if removidos_invalidos:
            msg += f' {removidos_invalidos} registro(s) inválido(s) (teste/zero) removidos.'
        if divergentes:
            msg += (
                f' {len(divergentes)} mês(es) já utilizado(s) em reajuste têm valor diferente '
                f'na fonte e NÃO foram alterados ({", ".join(divergentes[:12])}). '
                'Para corrigir, use "Retificar" (exige permissão de retificar índice).'
            )

        _registrar_tentativa_indice(tipo_indice, 'importado', request.user, '', msg)
        return JsonResponse({
            'success': True,
            'message': msg,
            'created': count_created,
            'updated': count_updated,
            'ignored': count_ignorados,
            'sem_mudanca': count_sem_mudanca,
            'removed_invalid': removidos_invalidos,
            'protegidos_divergentes': len(divergentes),
            'total': count_created + count_updated,
        })

    except Exception as e:
        logger.exception("Erro ao importar indices: %s", e)
        _tipo = locals().get('tipo_indice')
        if _tipo in ('IPCA', 'IGPM', 'INCC', 'IGPDI', 'INPC', 'TR', 'SELIC'):
            _registrar_tentativa_indice(_tipo, 'erro', request.user, '', str(e))
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


class FalhaConsultaIndice(Exception):
    """A consulta à fonte oficial falhou (rede, timeout, HTTP ou resposta
    inválida). Diferente de "a fonte respondeu e não há mês novo"."""

    def __init__(self, fonte, causa=None):
        self.fonte = fonte
        self.causa = causa
        super().__init__(f'Falha ao consultar {fonte}: {causa}')


def _buscar_indices_api(tipo_indice, ano_inicio, mes_inicio):
    """Despacha a busca para a fonte do índice. Levanta FalhaConsultaIndice."""
    buscadores = {
        'IPCA': _buscar_ipca_ibge,
        'IGPM': _buscar_igpm_bcb,
        'INCC': _buscar_incc_bcb,
        'IGPDI': _buscar_igpdi_bcb,
        'INPC': _buscar_inpc_ibge,
        'TR': _buscar_tr_bcb,
        'SELIC': _buscar_selic_bcb,
    }
    return buscadores[tipo_indice](ano_inicio, mes_inicio)


def _buscar_ipca_ibge(ano_inicio, mes_inicio):
    """
    Busca IPCA da API SIDRA do IBGE
    Tabela 1737 - IPCA - Variação mensal, acumulada no ano e acumulada em 12 meses
    """
    indices = []

    try:
        # API SIDRA - Tabela 1737 (IPCA)
        # Variáveis: 63 (var mensal), 69 (acum ano), 2265 (acum 12m),
        # 2266 (número-índice base dez/1993=100 — para cálculo exato, Método 1).
        url = "https://servicodados.ibge.gov.br/api/v3/agregados/1737/periodos/all/variaveis/63|69|2265|2266?localidades=N1[all]"

        response = _http_get_indice(url)
        data = response.json()

        if not data or len(data) == 0:
            return indices

        series_por_var = _series_por_variavel_sidra(data)
        var_mensal = series_por_var.get('63', {})
        var_acum_ano = series_por_var.get('69', {})
        var_acum_12m = series_por_var.get('2265', {})
        numero_indice = series_por_var.get('2266', {})

        for periodo, valor in var_mensal.items():
            valor_f = _parse_valor_indice(valor)
            if valor_f is None:
                continue

            # Período formato: 202401 (AAAAMM)
            ano = int(periodo[:4])
            mes = int(periodo[4:6])

            # Filtrar por data de início
            if ano < ano_inicio or (ano == ano_inicio and mes < mes_inicio):
                continue

            indices.append({
                'ano': ano,
                'mes': mes,
                'valor': valor_f,
                'acumulado_ano': _parse_valor_indice(var_acum_ano.get(periodo)),
                'acumulado_12m': _parse_valor_indice(var_acum_12m.get(periodo)),
                'numero_indice': _parse_valor_indice(numero_indice.get(periodo)),
                'fonte': 'IBGE/SIDRA'
            })

    except Exception as e:
        logger.exception("Erro ao buscar IPCA: %s", e)
        raise FalhaConsultaIndice('IBGE/SIDRA', e) from e

    return indices


def _buscar_serie_bcb(serie, ano_inicio, mes_inicio, fonte, nome_log):
    """
    Busca uma série mensal da API SGS do Banco Central e normaliza os registros.

    Parsing robusto de valor (vírgula/ponto/ausente) e de data (dd/mm/yyyy).
    Meses sem valor publicado são ignorados (não geram 0,0000% falso).
    """
    indices = []
    try:
        data_inicio = f"01/{mes_inicio:02d}/{ano_inicio}"
        url = (
            f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{serie}/dados"
            f"?formato=json&dataInicial={data_inicio}"
        )
        response = _http_get_indice(url)
        data = response.json()

        for item in data:
            valor_f = _parse_valor_indice(item.get('valor'))
            if valor_f is None:
                continue
            try:
                partes = str(item['data']).split('/')
                mes = int(partes[1])
                ano = int(partes[2])
            except (KeyError, IndexError, ValueError):
                continue

            indices.append({
                'ano': ano,
                'mes': mes,
                'valor': valor_f,
                'acumulado_ano': None,
                'acumulado_12m': None,
                'fonte': fonte,
            })
    except requests.exceptions.HTTPError as e:
        # O SGS responde 404 quando não há valor no intervalo pedido: é
        # "nada publicado ainda", não falha de consulta.
        if getattr(e.response, 'status_code', None) == 404:
            logger.info("BCB sem valores para %s a partir de %s", nome_log, data_inicio)
            return []
        logger.exception("Erro ao buscar %s: %s", nome_log, e)
        raise FalhaConsultaIndice('Banco Central', e) from e
    except Exception as e:
        logger.exception("Erro ao buscar %s: %s", nome_log, e)
        raise FalhaConsultaIndice('Banco Central', e) from e

    return indices


def _buscar_igpm_bcb(ano_inicio, mes_inicio):
    """Busca IGP-M da API do BCB — Série 189 (variação mensal)."""
    return _buscar_serie_bcb(189, ano_inicio, mes_inicio, 'BCB', 'IGP-M')


def _buscar_selic_bcb(ano_inicio, mes_inicio):
    """Busca SELIC da API do BCB — Série 4390 (acumulada no mês)."""
    return _buscar_serie_bcb(4390, ano_inicio, mes_inicio, 'BCB', 'SELIC')


def _buscar_incc_bcb(ano_inicio, mes_inicio):
    """Busca INCC da API do BCB — Série 192 (INCC-DI, variação mensal)."""
    return _buscar_serie_bcb(192, ano_inicio, mes_inicio, 'BCB/FGV', 'INCC')


def _buscar_igpdi_bcb(ano_inicio, mes_inicio):
    """Busca IGP-DI da API do BCB — Série 190 (variação mensal)."""
    return _buscar_serie_bcb(190, ano_inicio, mes_inicio, 'BCB/FGV', 'IGP-DI')


def _buscar_inpc_ibge(ano_inicio, mes_inicio):
    """
    Busca INPC da API SIDRA do IBGE.
    Tabela 1736 - INPC - Série histórica com número-índice e variação mensal.
    Variáveis: 44 (var mensal), 2289 (número-índice base dez/1993=100).
    """
    indices = []

    try:
        url = ("https://servicodados.ibge.gov.br/api/v3/agregados/1736/"
               "periodos/all/variaveis/44|2289?localidades=N1[all]")

        response = _http_get_indice(url)
        data = response.json()

        if not data or len(data) == 0:
            return indices

        series_por_var = _series_por_variavel_sidra(data)
        var_mensal = series_por_var.get('44', {})
        numero_indice = series_por_var.get('2289', {})

        for periodo, valor in var_mensal.items():
            valor_f = _parse_valor_indice(valor)
            if valor_f is None:
                continue

            ano = int(periodo[:4])
            mes = int(periodo[4:6])

            if ano < ano_inicio or (ano == ano_inicio and mes < mes_inicio):
                continue

            indices.append({
                'ano': ano,
                'mes': mes,
                'valor': valor_f,
                'numero_indice': _parse_valor_indice(numero_indice.get(periodo)),
                'acumulado_ano': None,
                'acumulado_12m': None,
                'fonte': 'IBGE/SIDRA'
            })

    except Exception as e:
        logger.exception("Erro ao buscar INPC: %s", e)
        raise FalhaConsultaIndice('IBGE/SIDRA', e) from e

    return indices


def _buscar_tr_bcb(ano_inicio, mes_inicio):
    """Busca TR (Taxa Referencial) da API do BCB — Série 226 (acumulada no mês)."""
    return _buscar_serie_bcb(226, ano_inicio, mes_inicio, 'BCB', 'TR')


# ==============================================================
# CRUD de Prestações Intermediárias
# ==============================================================


def _formas_pagamento_choices():
    """Choices de `HistoricoPagamento.forma_pagamento` (fonte única para o
    modal de pagamento de intermediária e a validação no servidor)."""
    from financeiro.models import HistoricoPagamento
    return HistoricoPagamento._meta.get_field('forma_pagamento').choices


class IntermediariasListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista todas as prestações intermediárias de um contrato"""
    model = PrestacaoIntermediaria
    template_name = 'contratos/intermediaria_list.html'
    context_object_name = 'intermediarias'
    paginate_by = 20

    def get_queryset(self):
        self.contrato = get_object_or_404(
            Contrato.objects.select_related('imobiliaria'), pk=_decode_id(self.kwargs['contrato_hid'])
        )
        verificar_acesso_tenant(self.request, self.contrato.imobiliaria)
        return PrestacaoIntermediaria.objects.filter(
            contrato=self.contrato
        ).select_related('contrato', 'parcela_vinculada').order_by('numero_sequencial')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['contrato'] = self.contrato

        # Estatísticas
        intermediarias = self.get_queryset()
        from django.db.models import Sum, Count, Q
        agg = intermediarias.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(paga=True)),
            pendentes=Count('id', filter=Q(paga=False)),
            valor_total=Sum('valor'),
            valor_pago=Sum('valor_pago', filter=Q(paga=True)),
            valor_pendente=Sum('valor', filter=Q(paga=False)),
        )
        context['total_intermediarias'] = agg['total'] or 0
        context['intermediarias_pagas'] = agg['pagas'] or 0
        context['intermediarias_pendentes'] = agg['pendentes'] or 0
        context['valor_total'] = agg['valor_total'] or Decimal('0.00')
        context['valor_pago'] = agg['valor_pago'] or Decimal('0.00')
        context['valor_pendente'] = agg['valor_pendente'] or Decimal('0.00')
        context['formas_pagamento'] = _formas_pagamento_choices()
        n = self.contrato.numero_parcelas
        context['texto_ajuda_mes'] = f'Nº do mês do contrato, de 1 a {n}. Ex.: 12 = junto com a 12ª prestação.'

        return context


class IntermediariasDetailView(LoginRequiredMixin, HashidMixin, TenantMixin, DetailView):
    """Exibe detalhes de uma prestação intermediária"""
    model = PrestacaoIntermediaria
    template_name = 'contratos/intermediaria_detail.html'
    context_object_name = 'intermediaria'
    tenant_field = 'contrato.imobiliaria'
    tenant_filter = 'contrato__imobiliaria__in'

    def get_queryset(self):
        return super().get_queryset().select_related(
            'contrato', 'contrato__comprador', 'contrato__imovel',
            'parcela_vinculada'
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['contrato'] = self.object.contrato

        # Verificar se pode gerar boleto
        if hasattr(self.object.contrato, 'pode_gerar_boleto'):
            pode_gerar, motivo = self.object.contrato.pode_gerar_boleto(
                self.object.mes_vencimento
            )
            context['pode_gerar_boleto'] = pode_gerar
            context['motivo_bloqueio'] = motivo if not pode_gerar else ''
        else:
            context['pode_gerar_boleto'] = True
            context['motivo_bloqueio'] = ''

        return context


def _recalcular_se_necessario(contrato, previa=False):
    """
    Recalcula amortização das parcelas NORMAL quando intermediarias_reduzem_pmt=True.

    Replica a lógica do wizard: base_pv = valor_financiado − Σ(valor de todas as
    intermediárias, pagas ou não), garantindo que mudanças posteriores nas
    intermediárias se reflitam nas parcelas mensais.

    Com `previa=True` devolve a prévia do recálculo sem gravar nas parcelas.
    Retorna o resumo do recálculo (ver Contrato.previa_recalculo_amortizacao)
    ou None quando o contrato não reduz o PMT pelas intermediárias.
    """
    if not contrato.intermediarias_reduzem_pmt:
        return None
    soma = contrato.intermediarias.aggregate(
        total=Sum('valor')
    )['total'] or Decimal('0')
    base_pv = max(contrato.valor_financiado - soma, Decimal('0.01'))
    if previa:
        return contrato.previa_recalculo_amortizacao(base_pv=base_pv)
    return contrato.recalcular_amortizacao(base_pv=base_pv)


def _quer_previa(data):
    """HU-14 / D15: `previa=true` no corpo pede só a prévia do recálculo."""
    return str(data.get('previa', '')).lower() in ('true', '1', 'on')


def _resposta_previa(recalculo, impacto=None):
    """
    Resposta JSON da prévia do recálculo das parcelas (nada foi gravado).
    `recalcula` é False quando o contrato não reduz o PMT pelas intermediárias.
    `impacto` (HU-14): efeito na prestação mensal e no saldo, para a tela.
    """
    return JsonResponse({
        'sucesso': True,
        'previa': True,
        'recalcula': recalculo is not None,
        'recalculo': recalculo,
        'impacto': impacto,
    })


def _soma_intermediarias(contrato):
    return contrato.intermediarias.aggregate(total=Sum('valor'))['total'] or Decimal('0')


def _impacto_reforcos(contrato, soma_antes, recalculo):
    """
    HU-14: efeito da inclusão, alteração ou exclusão de parcelas adicionais
    (intermediárias) na prestação mensal e no saldo, com os valores do mesmo
    recálculo que será gravado (`_recalcular_se_necessario`). Chamado dentro
    da transação da prévia, depois da mudança e antes do rollback.
    """
    from core.templatetags.format_filters import moeda
    from financeiro.models import TipoParcela

    soma_depois = _soma_intermediarias(contrato)
    reduz = bool(contrato.intermediarias_reduzem_pmt)
    financiado = contrato.valor_financiado

    def base(soma):
        return max(financiado - soma, Decimal('0.01')) if reduz else financiado

    numero = antes = depois = None
    if recalculo:
        for p in recalculo['parcelas']:
            if p['situacao'] in (Contrato.RECALC_ABERTA, Contrato.RECALC_REAJUSTADA):
                numero = p['numero_parcela']
                antes, depois = Decimal(p['valor_atual']), Decimal(p['valor_novo'])
                break
    else:
        proxima = contrato.parcelas.filter(
            tipo_parcela=TipoParcela.NORMAL, pago=False
        ).order_by('numero_parcela').first()
        if proxima:
            numero, antes, depois = proxima.numero_parcela, proxima.valor_atual, proxima.valor_atual

    if antes is None:
        efeito = 'sem_parcela'
    elif depois < antes:
        efeito = 'diminui'
    elif depois > antes:
        efeito = 'aumenta'
    else:
        efeito = 'igual'

    def par(valor):
        return (str(valor), moeda(valor)) if valor is not None else (None, None)

    impacto = {
        'reduzem_pmt': reduz,
        'efeito_prestacao': efeito,
        'parcela_referencia': numero,
        'parcelas_alteradas': recalculo['qtd_alteradas'] if recalculo else 0,
    }
    for nome, valor in (
        ('valor_financiado', financiado),
        ('reforcos_antes', soma_antes), ('reforcos_depois', soma_depois),
        ('base_prestacoes_antes', base(soma_antes)), ('base_prestacoes_depois', base(soma_depois)),
        ('prestacao_antes', antes), ('prestacao_depois', depois),
    ):
        impacto[nome], impacto[f'{nome}_fmt'] = par(valor)
    return impacto


def _mensagem_recalculo(mensagem, recalculo):
    """Acrescenta à mensagem o aviso de boletos que precisam de atualização bancária."""
    if recalculo and recalculo.get('parcelas_atualizacao_bancaria'):
        nums = ', '.join(str(n) for n in recalculo['parcelas_atualizacao_bancaria'])
        mensagem += (
            f'. Atenção: as parcelas {nums} têm boleto emitido e mudaram de valor — '
            'atualize ou reemita esses boletos no banco.'
        )
    return mensagem


def _erro_validacao(e):
    """Texto legível de um ValidationError (dict ou lista de mensagens)."""
    if hasattr(e, 'message_dict'):
        return '; '.join(m for msgs in e.message_dict.values() for m in msgs)
    return '; '.join(e.messages)


LIMITE_INTERMEDIARIAS = 30


@login_required
@require_http_methods(["POST"])
def criar_intermediaria(request, contrato_hid):
    """Cria uma nova prestação intermediária para um contrato"""
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from decimal import InvalidOperation
    contrato_id = _decode_id(contrato_hid)
    if contrato_id is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=contrato_id)
    verificar_acesso_tenant(request, contrato.imobiliaria)

    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST

        # HU-14: reforço único (padrão) ou série — anual (12), semestral (6)
        # ou outro intervalo — a partir do mês informado.
        mes_inicial = int(data.get('mes_vencimento', 12))
        valor = Decimal(str(data.get('valor', 0)))
        intervalo = int(data.get('intervalo_meses') or 0)
        if intervalo < 0:
            return JsonResponse({'sucesso': False,
                                 'erro': 'O intervalo entre as prestações deve ser um número '
                                         'inteiro positivo de meses.'}, status=400)
        ocorrencias = int(data.get('ocorrencias') or 1) if intervalo > 0 else 1
        if ocorrencias < 1:
            return JsonResponse({'sucesso': False, 'erro': 'Informe ao menos 1 ocorrência.'}, status=400)

        # Validar quantidade máxima de intermediárias ANTES de montar a lista
        # de meses (evita laço/memória com `ocorrencias` arbitrariamente grande).
        qtd_atual = contrato.intermediarias.count()
        disponiveis = max(LIMITE_INTERMEDIARIAS - qtd_atual, 0)
        if ocorrencias > disponiveis:
            if not disponiveis:
                return JsonResponse({
                    'sucesso': False,
                    'erro': f'Limite máximo de {LIMITE_INTERMEDIARIAS} prestações intermediárias '
                            f'atingido (o contrato já tem {qtd_atual}).'
                }, status=400)
            return JsonResponse({
                'sucesso': False,
                'erro': (f'Quantidade de ocorrências ({ocorrencias}) acima do disponível: '
                         f'o limite é {LIMITE_INTERMEDIARIAS} prestações intermediárias por '
                         f'contrato e o contrato já tem {qtd_atual}, restando {disponiveis}.')
            }, status=400)
        meses = [mes_inicial + i * intervalo for i in range(ocorrencias)]

        # Determinar próximo número sequencial
        ultimo_numero = contrato.intermediarias.aggregate(
            max_seq=models.Max('numero_sequencial')
        )['max_seq'] or 0
        proximo_numero = ultimo_numero + 1
        soma_antes = _soma_intermediarias(contrato)

        with transaction.atomic():
            # Criar a(s) intermediária(s)
            criadas = [
                PrestacaoIntermediaria.objects.create(
                    contrato=contrato,
                    numero_sequencial=proximo_numero + i,
                    mes_vencimento=mes,
                    valor=valor,
                    observacoes=data.get('observacoes', '')
                )
                for i, mes in enumerate(meses)
            ]
            intermediaria = criadas[0]

            # HU-14 RN-02: soma das intermediárias ≤ 80% do valor financiado
            validacao = contrato.validar_soma_intermediarias()
            if not validacao['valido']:
                transaction.set_rollback(True)
                return JsonResponse({'sucesso': False, 'erro': validacao['erro']}, status=400)

            # HU-14 / D15: prévia — calcula o recálculo e desfaz tudo
            if _quer_previa(data):
                recalculo = _recalcular_se_necessario(contrato, previa=True)
                impacto = _impacto_reforcos(contrato, soma_antes, recalculo)
                transaction.set_rollback(True)
                return _resposta_previa(recalculo, impacto)

            # Recalcular PMT das parcelas se a flag intermediarias_reduzem_pmt estiver ativa
            recalculo = _recalcular_se_necessario(contrato)

        if len(criadas) == 1:
            mensagem = f'Prestação intermediária #{proximo_numero} criada com sucesso'
        else:
            mensagem = (f'{len(criadas)} prestações intermediárias criadas com sucesso '
                        f'(#{proximo_numero} a #{criadas[-1].numero_sequencial})')
        return JsonResponse({
            'sucesso': True,
            'mensagem': _mensagem_recalculo(mensagem, recalculo),
            'intermediaria_id': intermediaria.id,
            'numero_sequencial': intermediaria.numero_sequencial,
            'quantidade_criada': len(criadas),
            'recalculo': recalculo,
        })

    except ValidationError as e:
        return JsonResponse({'sucesso': False, 'erro': _erro_validacao(e)}, status=400)
    except (ValueError, InvalidOperation) as e:
        return JsonResponse({
            'sucesso': False,
            'erro': f'Valor inválido: {str(e)}'
        }, status=400)
    except Exception as e:
        logger.exception("Erro ao criar intermediaria: %s", e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def atualizar_intermediaria(request, hid):
    """Atualiza uma prestação intermediária"""
    from django.core.exceptions import ValidationError
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    intermediaria = get_object_or_404(
        PrestacaoIntermediaria.objects.select_related('contrato__imobiliaria'), pk=pk
    )
    verificar_acesso_tenant(request, intermediaria.contrato.imobiliaria)

    if intermediaria.paga:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Não é possível alterar uma prestação já paga'
        }, status=400)

    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST

        if 'mes_vencimento' in data:
            intermediaria.mes_vencimento = int(data['mes_vencimento'])
        valor_alterado = False
        if 'valor' in data:
            novo_valor = Decimal(str(data['valor']))
            if novo_valor != intermediaria.valor:
                intermediaria.valor = novo_valor
                valor_alterado = True
        if 'observacoes' in data:
            intermediaria.observacoes = data['observacoes']

        contrato = intermediaria.contrato
        soma_antes = _soma_intermediarias(contrato)
        with transaction.atomic():
            intermediaria.save()

            # HU-14 RN-02: a edição também respeita o limite de 80% do financiado
            validacao = contrato.validar_soma_intermediarias()
            if not validacao['valido']:
                transaction.set_rollback(True)
                return JsonResponse({'sucesso': False, 'erro': validacao['erro']}, status=400)

            # Sincronizar parcela vinculada se o valor foi alterado e existe parcela
            if valor_alterado and intermediaria.parcela_vinculada:
                intermediaria.parcela_vinculada.valor_atual = intermediaria.valor_atual
                intermediaria.parcela_vinculada.save(update_fields=['valor_atual'])

            # HU-14 / D15: prévia — calcula o recálculo e desfaz tudo
            if _quer_previa(data):
                recalculo = _recalcular_se_necessario(contrato, previa=True)
                impacto = _impacto_reforcos(contrato, soma_antes, recalculo)
                transaction.set_rollback(True)
                return _resposta_previa(recalculo, impacto)

            # Recalcular PMT das parcelas se a flag intermediarias_reduzem_pmt estiver ativa
            recalculo = _recalcular_se_necessario(intermediaria.contrato)

        return JsonResponse({
            'sucesso': True,
            'mensagem': _mensagem_recalculo(
                'Prestação intermediária atualizada com sucesso', recalculo),
            'recalculo': recalculo,
        })

    except ValidationError as e:
        return JsonResponse({'sucesso': False, 'erro': _erro_validacao(e)}, status=400)
    except Exception as e:
        logger.exception("Erro ao atualizar intermediaria pk=%s: %s", pk, e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def excluir_intermediaria(request, hid):
    """Exclui uma prestação intermediária"""
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    intermediaria = get_object_or_404(
        PrestacaoIntermediaria.objects.select_related('contrato__imobiliaria'), pk=pk
    )
    verificar_acesso_tenant(request, intermediaria.contrato.imobiliaria)

    if intermediaria.paga:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Não é possível excluir uma prestação já paga'
        }, status=400)

    if intermediaria.parcela_vinculada:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Não é possível excluir uma prestação com parcela vinculada. Cancele o boleto primeiro.'
        }, status=400)

    try:
        try:
            data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
        except ValueError:
            data = {}
        contrato = intermediaria.contrato
        numero = intermediaria.numero_sequencial
        soma_antes = _soma_intermediarias(contrato)
        with transaction.atomic():
            intermediaria.delete()

            # HU-14 / D15: prévia — calcula o recálculo e desfaz tudo
            if _quer_previa(data):
                recalculo = _recalcular_se_necessario(contrato, previa=True)
                impacto = _impacto_reforcos(contrato, soma_antes, recalculo)
                transaction.set_rollback(True)
                return _resposta_previa(recalculo, impacto)

            # Recalcular PMT das parcelas se a flag intermediarias_reduzem_pmt estiver ativa
            recalculo = _recalcular_se_necessario(contrato)

        return JsonResponse({
            'sucesso': True,
            'mensagem': _mensagem_recalculo(
                f'Prestação intermediária #{numero} excluída com sucesso', recalculo),
            'redirect': f'/contratos/{contrato.pk}/intermediarias/',
            'recalculo': recalculo,
        })

    except Exception as e:
        logger.exception("Erro ao excluir intermediaria pk=%s: %s", pk, e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def pagar_intermediaria(request, hid):
    """
    Registra o pagamento de uma prestação intermediária.

    HU-14 RN-03/CT-05: o pagamento gera HistoricoPagamento (origem MANUAL, forma
    informada) na parcela vinculada — criada aqui se a intermediária ainda não
    tem parcela —, que fica paga com status_boleto coerente e quitação do
    contrato sincronizada. Tudo numa única transação.
    """
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.utils import timezone
    from decimal import InvalidOperation
    from financeiro.models import HistoricoPagamento

    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    intermediaria = get_object_or_404(
        PrestacaoIntermediaria.objects.select_related('contrato__imobiliaria'), pk=pk
    )
    verificar_acesso_tenant(request, intermediaria.contrato.imobiliaria)

    if intermediaria.paga:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Esta prestação já está paga'
        }, status=400)

    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST

        valor_pago = Decimal(str(data.get('valor_pago') or intermediaria.valor))
        data_pagamento_str = data.get('data_pagamento', '')

        if data_pagamento_str:
            data_pagamento = datetime.strptime(data_pagamento_str, '%Y-%m-%d').date()
        else:
            data_pagamento = timezone.localdate()

        # Forma de pagamento obrigatória: sem padrão silencioso (antes todo
        # pagamento ficava como DINHEIRO porque a tela não enviava o campo).
        forma_pagamento = (data.get('forma_pagamento') or '').strip()
        formas_validas = dict(_formas_pagamento_choices())
        if not forma_pagamento:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Informe a forma de pagamento.'
            }, status=400)
        if forma_pagamento not in formas_validas:
            return JsonResponse({
                'sucesso': False,
                'erro': f'Forma de pagamento inválida: {forma_pagamento}. '
                        f'Opções: {", ".join(formas_validas.values())}.'
            }, status=400)

        observacoes = data.get('observacoes', '')

        with transaction.atomic():
            intermediaria.paga = True
            intermediaria.valor_pago = valor_pago
            intermediaria.data_pagamento = data_pagamento
            if 'observacoes' in data:
                intermediaria.observacoes = observacoes
            intermediaria.save()

            # HistoricoPagamento exige parcela: usa a vinculada ou gera agora.
            parcela_vinc = intermediaria.gerar_parcela()
            if parcela_vinc.pago:
                raise ValidationError('A parcela vinculada a esta prestação já está paga.')

            # Mesmo caminho da baixa manual de parcela (HU-04): status_boleto
            # PAGO quando há boleto e quitação sincronizada.
            parcela_vinc.registrar_pagamento(
                valor_pago=valor_pago,
                data_pagamento=data_pagamento,
                observacoes=observacoes,
            )
            HistoricoPagamento.objects.create(
                parcela=parcela_vinc,
                data_pagamento=data_pagamento,
                valor_pago=valor_pago,
                valor_parcela=parcela_vinc.valor_atual,
                valor_juros=parcela_vinc.valor_juros or Decimal('0.00'),
                valor_multa=parcela_vinc.valor_multa or Decimal('0.00'),
                forma_pagamento=forma_pagamento,
                observacoes=observacoes,
                origem_pagamento='MANUAL',
            )

        return JsonResponse({
            'sucesso': True,
            'mensagem': f'Pagamento de R$ {valor_pago:,.2f} registrado com sucesso',
            'intermediaria_id': intermediaria.id,
            'parcela_id': parcela_vinc.id,
        })

    except ValidationError as e:
        return JsonResponse({'sucesso': False, 'erro': _erro_validacao(e)}, status=400)
    except (ValueError, InvalidOperation) as e:
        return JsonResponse({'sucesso': False, 'erro': f'Valor inválido: {e}'}, status=400)
    except Exception as e:
        logger.exception("Erro ao processar intermediaria pk=%s: %s", pk, e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_http_methods(["POST"])
def gerar_boleto_intermediaria(request, hid):
    """
    Gera boleto para uma prestação intermediária.

    A parcela vinculada é criada na mesma transação do boleto: se o boleto
    falhar (resposta sem sucesso ou exceção), nada fica gravado e a operação
    pode ser repetida. Uma parcela vinculada ainda sem boleto (ex.: criada
    antes sem conta bancária) é reaproveitada em vez de bloquear a tentativa.
    """
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.http import Http404
    pk = _decode_id(hid)
    if pk is None:
        raise Http404
    from financeiro.models import Parcela, TipoParcela, StatusBoleto
    from core.models import ContaBancaria

    intermediaria = get_object_or_404(
        PrestacaoIntermediaria.objects.select_related('contrato__imobiliaria'),
        pk=pk
    )
    verificar_acesso_tenant(request, intermediaria.contrato.imobiliaria)

    if intermediaria.paga:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Prestação já está paga'
        }, status=400)

    parcela_existente = intermediaria.parcela_vinculada
    if parcela_existente and (
        parcela_existente.pago
        or parcela_existente.nosso_numero
        or parcela_existente.status_boleto != StatusBoleto.NAO_GERADO
    ):
        return JsonResponse({
            'sucesso': False,
            'erro': 'Esta prestação já possui um boleto vinculado'
        }, status=400)

    contrato = intermediaria.contrato

    # Verificar bloqueio por reajuste (apenas quando intermediárias são reajustadas)
    force = request.POST.get('force', 'false').lower() == 'true'
    if not force and contrato.intermediarias_reajustadas and hasattr(contrato, 'pode_gerar_boleto'):
        pode_gerar, motivo = contrato.pode_gerar_boleto(intermediaria.mes_vencimento)
        if not pode_gerar:
            return JsonResponse({
                'sucesso': False,
                'erro': f'Boleto bloqueado: {motivo}',
                'bloqueado_reajuste': True
            }, status=400)

    # Conta bancária: só da imobiliária do contrato (id de outra → 404)
    conta_id = str(request.POST.get('conta_bancaria_id') or '').strip()
    if conta_id:
        if not conta_id.isdigit():
            raise Http404
        conta_bancaria = get_object_or_404(
            ContaBancaria, pk=int(conta_id), ativo=True, imobiliaria=contrato.imobiliaria)
    else:
        conta_bancaria = contrato.imobiliaria.contas_bancarias.filter(
            principal=True, ativo=True
        ).first()

    try:
        # Calcular data de vencimento baseada no mês da intermediária
        from dateutil.relativedelta import relativedelta
        data_base = contrato.data_primeiro_vencimento
        data_vencimento = data_base + relativedelta(months=intermediaria.mes_vencimento - 1)

        # Ajustar dia de vencimento
        dia_vencimento = contrato.dia_vencimento
        try:
            data_vencimento = data_vencimento.replace(day=dia_vencimento)
        except ValueError:
            # Dia não existe no mês (ex: 31 em fevereiro)
            import calendar
            ultimo_dia = calendar.monthrange(data_vencimento.year, data_vencimento.month)[1]
            data_vencimento = data_vencimento.replace(day=min(dia_vencimento, ultimo_dia))

        with transaction.atomic():
            if parcela_existente:
                parcela = parcela_existente
            else:
                # Criar parcela vinculada.
                # numero_parcela usa offset além das NORMAL para não conflitar com
                # unique_together = [['contrato', 'numero_parcela']] na model Parcela.
                numero_inter = contrato.numero_parcelas + intermediaria.numero_sequencial
                parcela = Parcela.objects.create(
                    contrato=contrato,
                    numero_parcela=numero_inter,
                    data_vencimento=data_vencimento,
                    valor_original=intermediaria.valor,
                    valor_atual=intermediaria.valor_reajustado or intermediaria.valor,
                    tipo_parcela=TipoParcela.INTERMEDIARIA,
                    ciclo_reajuste=contrato.calcular_ciclo_parcela(intermediaria.mes_vencimento) if hasattr(contrato, 'calcular_ciclo_parcela') else 1,
                )

                # Vincular parcela à intermediária
                intermediaria.parcela_vinculada = parcela
                intermediaria.save()

            if not conta_bancaria:
                return JsonResponse({
                    'sucesso': True,
                    'mensagem': 'Parcela criada. Configure uma conta bancária para gerar o boleto.',
                    'parcela_id': parcela.id
                })

            resultado = parcela.gerar_boleto(conta_bancaria)
            if not (resultado and resultado.get('sucesso')):
                # Boleto recusado: desfaz a parcela criada aqui para permitir nova tentativa
                transaction.set_rollback(True)
                return JsonResponse({
                    'sucesso': False,
                    'erro': resultado.get('erro') if resultado else 'Erro ao gerar boleto'
                }, status=400)

        return JsonResponse({
            'sucesso': True,
            'mensagem': 'Boleto gerado com sucesso',
            'parcela_id': parcela.id,
            'nosso_numero': resultado.get('nosso_numero', '')
        })

    except ValidationError as e:
        return JsonResponse({'sucesso': False, 'erro': _erro_validacao(e)}, status=400)
    except Exception as e:
        logger.exception("Erro ao gerar boleto intermediaria pk=%s: %s", pk, e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def api_intermediarias_contrato(request, contrato_hid):
    """API para retornar lista de intermediárias de um contrato em JSON"""
    contrato_id = _decode_id(contrato_hid)
    if contrato_id is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    intermediarias = PrestacaoIntermediaria.objects.filter(
        contrato=contrato
    ).select_related('parcela_vinculada').order_by('numero_sequencial')

    # Pre-fetch Reajuste aplicados para este contrato — 1 query em vez de N×M
    from financeiro.models import Reajuste as _ReajusteM
    from django.utils import timezone as _tz
    from dateutil.relativedelta import relativedelta
    _hoje = _tz.now().date()
    _prazo = contrato.prazo_reajuste_meses or 12
    _reajustes_aplicados = set(
        _ReajusteM.objects.filter(contrato=contrato, aplicado=True).values_list('ciclo', flat=True)
    )

    def _pode_gerar(mes_vencimento):
        if contrato.tipo_correcao == TipoCorrecao.FIXO:
            return True, ""
        ciclo_parcela = (mes_vencimento - 1) // _prazo + 1
        if ciclo_parcela <= 1:
            return True, ""
        for ciclo_check in range(2, ciclo_parcela + 1):
            data_reajuste = contrato.data_contrato + relativedelta(months=(ciclo_check - 1) * _prazo)
            if _hoje < data_reajuste:
                break
            if ciclo_check not in _reajustes_aplicados:
                return False, (
                    f"Reajuste do ciclo {ciclo_check} pendente desde "
                    f"{data_reajuste.strftime('%d/%m/%Y')}."
                )
        return True, ""

    data = []
    for inter in intermediarias:
        pode_gerar, motivo = _pode_gerar(inter.mes_vencimento)

        data.append({
            'id': inter.id,
            'numero_sequencial': inter.numero_sequencial,
            'mes_vencimento': inter.mes_vencimento,
            'valor': float(inter.valor),
            'valor_reajustado': float(inter.valor_reajustado) if inter.valor_reajustado else None,
            'paga': inter.paga,
            'data_pagamento': inter.data_pagamento.isoformat() if inter.data_pagamento else None,
            'valor_pago': float(inter.valor_pago) if inter.valor_pago else None,
            'tem_boleto': inter.parcela_vinculada is not None,
            'parcela_id': inter.parcela_vinculada_id,
            'pode_gerar_boleto': pode_gerar,
            'motivo_bloqueio': motivo if not pode_gerar else '',
            'observacoes': inter.observacoes,
        })

    return JsonResponse({
        'sucesso': True,
        'total': len(data),
        'intermediarias': data
    })


# =============================================================================
# Wizard — API: imóveis disponíveis por imobiliária
# =============================================================================

@login_required
def api_wizard_imoveis(request):
    """Retorna imóveis disponíveis pertencentes à imobiliária informada."""
    from core.models import Imovel as _Imovel, get_imobiliarias_usuario
    imobiliaria_id = request.GET.get('imobiliaria_id')
    if not imobiliaria_id or not str(imobiliaria_id).isdigit():
        return JsonResponse({'imoveis': []})
    qs = _Imovel.objects.filter(
        imobiliaria_id=imobiliaria_id,
        # HU-01: isolamento — imobiliária fora do escopo não lista imóveis
        imobiliaria__in=get_imobiliarias_usuario(request.user),
        disponivel=True,
        ativo=True,
    ).only('id', 'identificacao', 'loteamento', 'quadra', 'lote', 'complemento_lote')
    imoveis = [
        {
            'id': i.id,
            # D36: quadra/lote quando preenchidos, senão a identificação.
            'texto': f"{i.descricao_lote}{' — ' + i.loteamento if i.loteamento else ''}",
        }
        for i in qs
    ]
    return JsonResponse({'imoveis': imoveis})


# =============================================================================
# HU-08 — API Preview de Parcelas (projeção sem salvar)
# =============================================================================

@login_required
def api_preview_parcelas(request):
    """
    GET/POST: recebe dados do wizard (step1 + step2) e retorna projeção
    das primeiras N parcelas com marcação dos ciclos de reajuste.
    """
    from decimal import Decimal as D
    from dateutil.relativedelta import relativedelta
    import json

    try:
        if request.method == 'POST':
            payload = json.loads(request.body)
        else:
            payload = request.GET

        valor_total = D(str(payload.get('valor_total', 0)))
        valor_entrada = D(str(payload.get('valor_entrada', 0)))
        numero_parcelas = int(payload.get('numero_parcelas', 1))
        prazo_reajuste = int(payload.get('prazo_reajuste_meses', 12))
        reduzem_pmt = str(payload.get('intermediarias_reduzem_pmt', 'false')).lower() in ('true', '1')
        soma_inter = D(str(payload.get('soma_intermediarias', 0)))

        data_primeiro_vencimento = payload.get('data_primeiro_vencimento', '')
        dia_vencimento = int(payload.get('dia_vencimento', 1))

        from datetime import date
        try:
            from datetime import datetime
            data_base = datetime.strptime(data_primeiro_vencimento, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            data_base = date.today()

        tipo_amortizacao = str(payload.get('tipo_amortizacao', 'PRICE')).upper()

        valor_financiado = valor_total - valor_entrada
        if reduzem_pmt:
            base_pmt = max(valor_financiado - soma_inter, D('0.01'))
        else:
            base_pmt = valor_financiado

        # Juros por ciclo
        juros_rows = payload.get('juros', [])
        if isinstance(juros_rows, str):
            juros_rows = json.loads(juros_rows)

        def get_juros_ciclo(ciclo):
            for row in juros_rows:
                ci = int(row.get('ciclo_inicio', 1))
                cf = row.get('ciclo_fim')
                if cf:
                    if ci <= ciclo <= int(cf):
                        return D(str(row['juros_mensal']))
                else:
                    if ciclo >= ci:
                        return D(str(row['juros_mensal']))
            return D('0')

        # Intermediárias por mês
        inter_list = payload.get('intermediarias_lista', [])
        if isinstance(inter_list, str):
            inter_list = json.loads(inter_list)
        inter_mes = {int(r['mes_vencimento']): D(str(r['valor'])) for r in inter_list}

        # Gerar tabela de amortização para primeiros 24 períodos
        from financeiro.models import Reajuste as _P
        juros_ciclo1 = get_juros_ciclo(1)
        preview_count = min(numero_parcelas, 24)

        if tipo_amortizacao == TipoAmortizacao.SAC:
            # Pré-calcular tabela SAC completa para os primeiros 24
            tabela_full = _P._calcular_sac_tabela(base_pmt, juros_ciclo1, numero_parcelas)
            tabela_preview = tabela_full[:preview_count]
            pmt_ref = tabela_full[0][0] if tabela_full else D('0')
        else:
            # Price: PMT constante para ciclo 1
            pmt_ref = _P._calcular_pmt(base_pmt, juros_ciclo1, numero_parcelas)
            tabela_preview = None  # calculado inline

        parcelas = []
        for i in range(1, preview_count + 1):
            ciclo = (i - 1) // prazo_reajuste + 1
            juros_ciclo = get_juros_ciclo(ciclo)
            venc = data_base + relativedelta(months=i - 1)
            try:
                venc = venc.replace(day=dia_vencimento)
            except ValueError:
                import calendar
                ultimo = calendar.monthrange(venc.year, venc.month)[1]
                venc = venc.replace(day=min(dia_vencimento, ultimo))

            if tipo_amortizacao == TipoAmortizacao.SAC:
                pmt_k, amort_k, juros_k = tabela_preview[i - 1]
            else:
                # Para Price: recalcula PMT se ciclo mudar (projeção aproximada)
                pmt_k = _P._calcular_pmt(base_pmt, juros_ciclo, numero_parcelas - (i - 1))
                amort_k = None
                juros_k = None

            parcelas.append({
                'numero': i,
                'ciclo': ciclo,
                'vencimento': venc.strftime('%d/%m/%Y'),
                'valor': float(pmt_k),
                'juros_mensal': float(juros_ciclo),
                'inicio_ciclo': (i - 1) % prazo_reajuste == 0 and i > 1,
                'intermediaria': float(inter_mes[i]) if i in inter_mes else None,
                'amortizacao': float(amort_k) if amort_k is not None else None,
                'juros_embutido': float(juros_k) if juros_k is not None else None,
            })

        # HU-02: comparação Price × SAC com o mesmo cálculo da criação do
        # contrato (simulador do passo 1 e prévia do passo 4).
        from .services.comparativo_amortizacao import comparar_sistemas, comparativo_json
        comparativo = comparativo_json(comparar_sistemas(
            valor_financiado, valor_entrada, juros_ciclo1, numero_parcelas,
            soma_intermediarias=soma_inter, reduzem_pmt=reduzem_pmt,
            sistema_escolhido=tipo_amortizacao, incluir_tabela=False,
        ))

        return JsonResponse({
            'sucesso': True,
            'tipo_amortizacao': tipo_amortizacao,
            'pmt': float(pmt_ref),
            'valor_financiado': float(valor_financiado),
            'base_pmt': float(base_pmt),
            'total_parcelas': numero_parcelas,
            'preview_count': preview_count,
            'parcelas': parcelas,
            'comparativo': comparativo,
        })

    except Exception as e:
        logger.exception("Erro ao calcular preview de parcelas: %s", e)
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


# =============================================================================
# WIZARD — Contrato com Tabela Price + Intermediárias
# =============================================================================

def _gerar_numero_contrato():
    """Gera o próximo número de contrato no formato CTR-AAAA-NNNN."""
    from django.utils import timezone
    from contratos.models import Contrato
    ano = timezone.now().year
    prefix = f'CTR-{ano}-'
    ultimos = Contrato.objects.filter(
        numero_contrato__startswith=prefix
    ).values_list('numero_contrato', flat=True)
    seq = 1
    for n in ultimos:
        try:
            num = int(n[len(prefix):])
            if num >= seq:
                seq = num + 1
        except (ValueError, IndexError):
            pass
    return f'{prefix}{seq:04d}'


WIZARD_SESSION_KEY = 'wizard_contrato'
# HU-01: último contrato criado pelo assistente nesta sessão (token do envio
# → contrato), para que um segundo "Criar contrato" não crie outro.
WIZARD_CONCLUIDO_KEY = 'wizard_contrato_concluido'


def _reforcos_do_post(post, modo, numero_parcelas=None):
    """
    HU-01 / HU-14: parcelas adicionais (intermediárias) da etapa 3 do
    assistente → (lista, erros, padrao_form). `lista` é None quando o
    formulário do modo padrão é inválido (erros ficam no próprio form).
    Com `numero_parcelas`, recusa mês além do prazo (o modelo recusaria
    só ao criar o contrato).
    """
    from .forms import IntermediariaPadraoForm, IntermediariaManualForm
    lista, erros, padrao_form = [], [], None
    if modo == 'padrao':
        padrao_form = IntermediariaPadraoForm(post)
        if not padrao_form.is_valid():
            return None, [], padrao_form
        lista = padrao_form.gerar_intermediarias_serializable()
    elif modo == 'manual':
        try:
            count = max(0, int(post.get('inter_count', 0)))
        except (ValueError, TypeError):
            count = 0
        for i in range(count):
            f = IntermediariaManualForm({
                'numero_sequencial': post.get(f'inter_{i}_seq'),
                'mes_vencimento': post.get(f'inter_{i}_mes'),
                'valor': post.get(f'inter_{i}_valor'),
            })
            if f.is_valid():
                lista.append({
                    'numero_sequencial': f.cleaned_data['numero_sequencial'],
                    'mes_vencimento': f.cleaned_data['mes_vencimento'],
                    'valor': str(f.cleaned_data['valor']),
                })
            else:
                erros.extend(f.errors.as_text().splitlines())
    if numero_parcelas:
        fora = sorted({r['mes_vencimento'] for r in lista if r['mes_vencimento'] > int(numero_parcelas)})
        if fora:
            erros.append(
                f'Mês {", ".join(str(m) for m in fora)} passa do prazo do contrato '
                f'({numero_parcelas} parcelas). Ajuste o mês ou a quantidade de reforços.'
            )
    return lista, erros, padrao_form


def _erros_do_form(form):
    return [
        (f'{form.fields[campo].label}: {msg}' if campo in form.fields else msg)
        for campo, msgs in form.errors.items() for msg in msgs
    ]


@login_required
@require_http_methods(['POST'])
def api_wizard_previa_reforcos(request):
    """
    HU-14: prévia, na etapa 3 do assistente, do efeito das parcelas
    adicionais (reforços) na prestação mensal e no saldo — com o mesmo
    cálculo que gera as parcelas ao criar o contrato. Nada é gravado.
    """
    from django.core.exceptions import ValidationError
    from .services.previa_reforcos import previa_json, simular_reforcos, taxa_ciclo1_das_faixas
    from .validators import verificar_limite_intermediarias

    sess = request.session.get(WIZARD_SESSION_KEY) or {}
    basico = sess.get('basico')
    if not basico:
        return JsonResponse({
            'sucesso': False,
            'erros': ['Preencha primeiro a etapa "Cliente e imóvel".'],
        }, status=400)

    numero_parcelas = int(basico.get('numero_parcelas') or 0)
    modo = request.POST.get('modo', 'nenhuma')
    lista, erros, padrao_form = _reforcos_do_post(request.POST, modo, numero_parcelas)
    if lista is None:
        erros = _erros_do_form(padrao_form)
    if erros:
        return JsonResponse({'sucesso': False, 'erros': erros}, status=400)

    financiado = (Decimal(str(basico.get('valor_total') or 0))
                  - Decimal(str(basico.get('valor_entrada') or 0)))
    soma = sum((Decimal(str(r['valor'])) for r in lista), Decimal('0'))
    aviso_limite = None
    try:
        verificar_limite_intermediarias(soma, financiado)
    except ValidationError as e:
        aviso_limite = _erro_validacao(e)

    previa = simular_reforcos(
        financiado, numero_parcelas, taxa_ciclo1_das_faixas(sess.get('juros', [])),
        str(basico.get('tipo_amortizacao') or TipoAmortizacao.PRICE), lista,
        request.POST.get('intermediarias_reduzem_pmt') == 'on',
    )
    return JsonResponse({
        'sucesso': True,
        'previa': previa_json(previa),
        'meses': [r['mes_vencimento'] for r in lista],
        'aviso_limite': aviso_limite,
    })


@login_required
@require_http_methods(['POST'])
def api_wizard_comprador_rapido(request):
    """
    HU-01: cadastro rápido do comprador sem sair do assistente. Usa as
    regras do cadastro completo (CPF/CNPJ obrigatório, vínculo com a
    imobiliária do operador — D17) e devolve a opção para o seletor.
    """
    from .forms import CompradorRapidoForm
    form = CompradorRapidoForm(request.POST, user=request.user)
    if form.is_valid():
        with transaction.atomic():
            comprador = form.save()
        return JsonResponse({
            'sucesso': True,
            'comprador': {'id': comprador.pk, 'texto': str(comprador)},
            'mensagem': f'Comprador {comprador.nome} cadastrado e selecionado.',
        }, status=201)
    return JsonResponse({
        'sucesso': False,
        'erros': {campo: [str(m) for m in msgs] for campo, msgs in form.errors.items()},
    }, status=400)


class ContratoWizardView(LoginRequiredMixin, ExigeImobiliariaEditavelMixin, View):
    """
    Assistente de 4 etapas para criar contratos com TabelaJuros escalante
    e intermediárias parametrizadas.

    Etapas (HU-01):
      1. basico         — Cliente e imóvel (partes, valores e prazo)
      2. juros          — Condições de pagamento (faixas de TabelaJurosContrato)
      3. intermediarias — Parcelas adicionais (padrão, manual ou nenhuma)
      4. preview        — Revisar e criar
    """
    STEPS = ['basico', 'juros', 'intermediarias', 'preview']
    url_sem_edicao = 'contratos:listar'
    SESSION_KEY = WIZARD_SESSION_KEY

    def _session(self, request):
        return request.session.setdefault(self.SESSION_KEY, {})

    def _clear(self, request):
        request.session.pop(self.SESSION_KEY, None)
        request.session.modified = True

    def _marcar_salvo(self, request, sess):
        """HU-01: hora em que os dados da etapa ficaram guardados na sessão."""
        from django.utils import timezone
        sess['salvo_em'] = timezone.now().isoformat()
        request.session.modified = True

    def _render(self, request, template, contexto):
        """Render das etapas com a hora do último salvamento (HU-01)."""
        from django.utils.dateparse import parse_datetime
        sess = request.session.get(self.SESSION_KEY) or {}
        contexto.setdefault('wizard_salvo_em', parse_datetime(sess.get('salvo_em') or ''))
        return render(request, template, contexto)

    def get(self, request, step='basico'):
        from .forms import (
            ContratoWizardBasicoForm,
            IntermediariaPadraoForm,
        )
        sess = self._session(request)

        if step == 'basico':
            initial = sess.get('basico', {})
            if not initial.get('numero_contrato'):
                initial = dict(initial)
                initial['numero_contrato'] = _gerar_numero_contrato()
            form = ContratoWizardBasicoForm(initial=initial, user=request.user)
            return self._render(request, 'contratos/wizard/step1_basico.html', {
                'form': form, 'step': step, 'step_num': 1,
                'em_andamento': 'basico' in sess,
            })

        elif step == 'juros':
            if 'basico' not in sess:
                return redirect('contratos:wizard', step='basico')
            juros_data = sess.get('juros', [{'ciclo_inicio': 1, 'ciclo_fim': 1, 'juros_mensal': '0.0000', 'observacoes': 'Ciclo 1 — isenção'}])
            prazo = sess['basico'].get('prazo_reajuste_meses', 12)
            return self._render(request, 'contratos/wizard/step2_juros.html', {
                'juros_rows': juros_data, 'step': step, 'step_num': 2,
                'basico': sess['basico'],
                'prazo_reajuste_meses': prazo,
            })

        elif step == 'intermediarias':
            if 'basico' not in sess:
                return redirect('contratos:wizard', step='basico')
            padrao_form = IntermediariaPadraoForm(initial=sess.get('intermediarias_padrao_initial', {'intervalo_meses': 12, 'mes_inicio': 12}))
            # HU-01: sem escolha anterior, a etapa abre em "sem reforços";
            # ao voltar, mostra o que foi informado (inclusive a lista manual).
            modo = sess.get('intermediarias_modo', 'nenhuma')
            manual_rows = sess.get('intermediarias_lista', []) if modo == 'manual' else []
            return self._render(request, 'contratos/wizard/step3_intermediarias.html', {
                'padrao_form': padrao_form,
                'manual_rows': manual_rows,
                'modo': modo,
                'tipo_reforco': self._tipo_reforco(modo, sess.get('intermediarias_padrao_initial')),
                'step': step, 'step_num': 3,
                'basico': sess['basico'],
                'texto_ajuda_mes': self._texto_ajuda_mes(sess['basico']),
            })

        elif step == 'preview':
            if 'basico' not in sess:
                return redirect('contratos:wizard', step='basico')
            resumo = self._calcular_resumo(sess)
            # HU-01: identifica este envio; um segundo "Criar contrato" com o
            # mesmo token leva ao contrato já criado em vez de criar outro.
            if not sess.get('token_envio'):
                import uuid
                sess['token_envio'] = uuid.uuid4().hex
                request.session.modified = True
            return self._render(request, 'contratos/wizard/step4_preview.html', {
                'resumo': resumo, 'step': step, 'step_num': 4,
                'sess': sess, 'token_envio': sess['token_envio'],
                'partes': self._partes(request, sess['basico']),
            })

        return redirect('contratos:wizard', step='basico')

    @staticmethod
    def _partes(request, basico):
        """HU-01: comprador, imóvel e imobiliária para a revisão (no escopo do usuário)."""
        from core.models import Comprador, Imovel, compradores_visiveis, get_imobiliarias_usuario
        imobs = get_imobiliarias_usuario(request.user)
        return {
            'imobiliaria': imobs.filter(pk=basico.get('imobiliaria')).first(),
            'imovel': Imovel.objects.filter(pk=basico.get('imovel'), imobiliaria__in=imobs).first(),
            'comprador': compradores_visiveis(request.user, Comprador.objects.filter(pk=basico.get('comprador'))).first(),
        }

    @staticmethod
    def _tipo_reforco(modo, padrao):
        """Exemplo escolhido na etapa 3: anual, semestral, único ou personalizado."""
        if modo == 'manual':
            return 'personalizado'
        if modo != 'padrao' or not padrao:
            return 'anual'
        if int(padrao.get('numero_ocorrencias') or 0) == 1:
            return 'unico'
        intervalo = int(padrao.get('intervalo_meses') or 0)
        if intervalo == 6:
            return 'semestral'
        if intervalo in (0, 12):
            return 'anual'
        return 'outro'  # UX32: intervalo informado à mão

    @staticmethod
    def _texto_ajuda_mes(basico):
        """ⓘ do mês do reforço (etapa 3), com o prazo do contrato."""
        n = (basico or {}).get('numero_parcelas')
        faixa = f', de 1 a {n}' if n else ''
        return f'Nº do mês do contrato{faixa}. Ex.: 12 = junto com a 12ª prestação.'

    def post(self, request, step='basico'):
        from .forms import (
            ContratoWizardBasicoForm, TabelaJurosForm,
        )
        from django.db import transaction
        sess = self._session(request)

        if step == 'descartar':
            # HU-01: começar outro contrato descartando o que está em andamento
            self._clear(request)
            messages.info(request, 'O preenchimento anterior foi descartado. Nenhum contrato foi criado.')
            return redirect('contratos:wizard', step='basico')

        if step == 'basico':
            form = ContratoWizardBasicoForm(request.POST, user=request.user)
            if form.is_valid():
                comprador = form.cleaned_data.get('comprador')
                if comprador and comprador.bloqueio_credito:
                    if not request.user.is_superuser:
                        messages.error(
                            request,
                            f'{comprador.nome} possui bloqueio de crédito ativo. '
                            'Contate o administrador para desbloqueio antes de criar o contrato.',
                        )
                        return self._render(request, 'contratos/wizard/step1_basico.html', {
                            'form': form, 'step': step, 'step_num': 1,
                            'comprador_bloqueado': comprador,
                        })
                    elif not request.POST.get('confirmar_bloqueio'):
                        return self._render(request, 'contratos/wizard/step1_basico.html', {
                            'form': form, 'step': step, 'step_num': 1,
                            'comprador_bloqueado': comprador,
                        })
                # HU-01: voltar à etapa 1 e corrigir (ex.: a entrada) não apaga
                # as opções das parcelas adicionais escolhidas na etapa 3.
                anterior = sess.get('basico') or {}
                novo = form.cleaned_data_serializable()
                for chave in ('intermediarias_reduzem_pmt', 'intermediarias_reajustadas'):
                    if chave in anterior:
                        novo[chave] = anterior[chave]
                sess['basico'] = novo
                self._marcar_salvo(request, sess)
                return redirect('contratos:wizard', step='juros')
            return self._render(request, 'contratos/wizard/step1_basico.html', {
                'form': form, 'step': step, 'step_num': 1,
            })

        elif step == 'juros':
            # Parse juros rows from POST
            juros_rows = []
            errors = []
            try:
                count = max(0, int(request.POST.get('juros_count', 0)))
            except (ValueError, TypeError):
                count = 0
            for i in range(count):
                f = TabelaJurosForm({
                    'ciclo_inicio': request.POST.get(f'juros_{i}_ciclo_inicio'),
                    'ciclo_fim': request.POST.get(f'juros_{i}_ciclo_fim'),
                    'juros_mensal': request.POST.get(f'juros_{i}_juros_mensal'),
                    'observacoes': request.POST.get(f'juros_{i}_observacoes', ''),
                })
                if f.is_valid():
                    juros_rows.append({
                        'ciclo_inicio': f.cleaned_data['ciclo_inicio'],
                        'ciclo_fim': f.cleaned_data['ciclo_fim'],
                        'juros_mensal': str(f.cleaned_data['juros_mensal']),
                        'observacoes': f.cleaned_data['observacoes'],
                    })
                else:
                    errors.extend(f.errors.as_text().splitlines())

            if errors:
                messages.error(request, f'Erros nas faixas de juros: {"; ".join(errors[:3])}')
                return redirect('contratos:wizard', step='juros')

            sess['juros'] = juros_rows
            self._marcar_salvo(request, sess)
            return redirect('contratos:wizard', step='intermediarias')

        elif step == 'intermediarias':
            modo = request.POST.get('modo', 'padrao')
            sess['intermediarias_modo'] = modo

            # Salva configuração de intermediárias na seção basico da sessão
            if 'basico' in sess:
                sess['basico']['intermediarias_reduzem_pmt'] = request.POST.get('intermediarias_reduzem_pmt') == 'on'
                sess['basico']['intermediarias_reajustadas'] = request.POST.get('intermediarias_reajustadas') == 'on'

            numero_parcelas = (sess.get('basico') or {}).get('numero_parcelas')
            if modo in ('padrao', 'manual'):
                lista, errors, padrao_form = _reforcos_do_post(request.POST, modo, numero_parcelas)
                if modo == 'padrao' and padrao_form.is_valid():
                    sess['intermediarias_padrao_initial'] = {
                        'valor': str(padrao_form.cleaned_data['valor']),
                        'intervalo_meses': padrao_form.cleaned_data['intervalo_meses'],
                        'numero_ocorrencias': padrao_form.cleaned_data['numero_ocorrencias'],
                        'mes_inicio': padrao_form.cleaned_data['mes_inicio'],
                    }
                    request.session.modified = True
                if lista is None:
                    return self._render(request, 'contratos/wizard/step3_intermediarias.html', {
                        'padrao_form': padrao_form, 'manual_rows': [],
                        'modo': modo, 'tipo_reforco': request.POST.get('tipo_reforco') or 'anual',
                        'step': step, 'step_num': 3, 'basico': sess.get('basico', {}),
                        'texto_ajuda_mes': self._texto_ajuda_mes(sess.get('basico', {})),
                    })
                if errors:
                    messages.error(request, f'Erros nas parcelas adicionais: {"; ".join(errors[:3])}')
                    request.session.modified = True
                    return redirect('contratos:wizard', step='intermediarias')

                if not self._lista_dentro_do_limite(request, sess, lista):
                    return redirect('contratos:wizard', step='intermediarias')

                sess['intermediarias_lista'] = lista
                self._marcar_salvo(request, sess)
                return redirect('contratos:wizard', step='preview')

            elif modo == 'nenhuma':
                sess['intermediarias_lista'] = []
                self._marcar_salvo(request, sess)
                return redirect('contratos:wizard', step='preview')

        elif step == 'salvar':
            token = request.POST.get('token_envio') or ''
            concluido = request.session.get(WIZARD_CONCLUIDO_KEY) or {}
            if token and concluido.get('token') == token:
                # HU-01: o mesmo envio chegou de novo (duplo clique, voltar e
                # reenviar): leva ao contrato já criado, sem criar outro.
                return self._ja_criado(request, concluido.get('contrato_id'))

            if 'basico' not in sess:
                return redirect('contratos:wizard', step='basico')

            existente = self._contrato_do_envio(request, sess['basico'])
            if existente:
                return self._concluir(request, existente, token, ja_existia=True)

            try:
                with transaction.atomic():
                    contrato = self._salvar_contrato(request, sess)
            except Exception as e:
                # Envio simultâneo: o outro pedido criou o contrato primeiro.
                existente = self._contrato_do_envio(request, sess['basico'])
                if existente:
                    return self._concluir(request, existente, token, ja_existia=True)
                logger.exception('Erro ao salvar wizard: %s', e)
                from django.core.exceptions import ValidationError
                detalhe = _erro_validacao(e) if isinstance(e, ValidationError) else str(e)
                messages.error(
                    request,
                    f'O contrato não foi criado: {detalhe} '
                    'Os dados preenchidos foram mantidos; corrija a etapa indicada e tente de novo.',
                )
                return redirect('contratos:wizard', step='preview')
            return self._concluir(request, contrato, token)

        return redirect('contratos:wizard', step='basico')

    def _contrato_do_envio(self, request, basico):
        """
        Contrato que este envio do assistente já criou: mesmo número, mesma
        imobiliária, imóvel e comprador, dentro do escopo do usuário.
        """
        from core.models import get_imobiliarias_usuario
        if not basico.get('numero_contrato'):
            return None
        return Contrato.objects.filter(
            numero_contrato=basico['numero_contrato'],
            imobiliaria_id=basico.get('imobiliaria'),
            imovel_id=basico.get('imovel'),
            comprador_id=basico.get('comprador'),
            imobiliaria__in=get_imobiliarias_usuario(request.user),
        ).first()

    def _concluir(self, request, contrato, token, ja_existia=False):
        self._clear(request)
        request.session[WIZARD_CONCLUIDO_KEY] = {'token': token, 'contrato_id': contrato.pk}
        if ja_existia:
            messages.info(
                request,
                f'O contrato {contrato.numero_contrato} já tinha sido criado por um envio anterior. '
                'Nenhum contrato novo foi criado.',
            )
        else:
            messages.success(
                request,
                f'Contrato {contrato.numero_contrato} criado com sucesso! '
                f'{contrato.numero_parcelas} parcelas geradas.'
            )
        return redirect('contratos:detalhe', hid=encode_id(contrato.pk))

    def _ja_criado(self, request, contrato_id):
        from core.models import get_imobiliarias_usuario
        contrato = Contrato.objects.filter(
            pk=contrato_id, imobiliaria__in=get_imobiliarias_usuario(request.user)
        ).first()
        if not contrato:
            return redirect('contratos:wizard', step='basico')
        messages.info(
            request,
            f'O contrato {contrato.numero_contrato} já foi criado. Nenhum contrato novo foi criado.',
        )
        return redirect('contratos:detalhe', hid=encode_id(contrato.pk))

    def _lista_dentro_do_limite(self, request, sess, lista):
        """
        HU-01 RN-03: soma das intermediárias ≤ 80% do valor financiado
        (valor_total − valor_entrada da etapa básica). Fora do limite, registra
        a mensagem, descarta a lista anterior da sessão e retorna False.
        """
        from django.core.exceptions import ValidationError
        from .validators import verificar_limite_intermediarias
        basico = sess.get('basico', {})
        try:
            valor_financiado = (Decimal(str(basico.get('valor_total') or 0))
                                - Decimal(str(basico.get('valor_entrada') or 0)))
            soma = sum((Decimal(str(r['valor'])) for r in lista), Decimal('0'))
            verificar_limite_intermediarias(soma, valor_financiado)
        except ValidationError as e:
            messages.error(request, _erro_validacao(e))
            sess.pop('intermediarias_lista', None)
            request.session.modified = True
            return False
        return True

    def _calcular_resumo(self, sess):
        """Calcula o resumo financeiro do wizard para o step de preview"""
        from decimal import Decimal as D
        import json as _json

        def to_dec(val, default=0):
            if val is None:
                return D(str(default))
            try:
                return D(str(val))
            except Exception:
                return D(str(default))

        basico = sess.get('basico', {})
        juros_rows = sess.get('juros', [])
        intermediarias = sess.get('intermediarias_lista', [])

        valor_total = to_dec(basico.get('valor_total'), 0)
        valor_entrada = to_dec(basico.get('valor_entrada'), 0)
        numero_parcelas = int(basico.get('numero_parcelas') or 1)
        valor_financiado = valor_total - valor_entrada

        soma_intermediarias = sum(D(str(r['valor'])) for r in intermediarias)
        reduzem_pmt = basico.get('intermediarias_reduzem_pmt', False)
        tipo_amortizacao = basico.get('tipo_amortizacao', 'PRICE')

        # Usar taxa do ciclo 1 se definida
        taxa_ciclo1 = D('0')
        for row in juros_rows:
            if int(row.get('ciclo_inicio') or 999) == 1:
                taxa_ciclo1 = to_dec(row.get('juros_mensal'), 0)
                break

        # HU-02: Price × SAC com as mesmas tabelas que `_salvar_contrato` grava
        # (recalcular_amortizacao com a taxa do ciclo 1). A última prestação
        # já inclui o ajuste de centavos que zera o saldo.
        from .services.comparativo_amortizacao import comparar_sistemas
        comparativo = comparar_sistemas(
            valor_financiado, valor_entrada, taxa_ciclo1, numero_parcelas,
            soma_intermediarias=soma_intermediarias, reduzem_pmt=reduzem_pmt,
            sistema_escolhido=tipo_amortizacao,
        )
        escolhido = comparativo['por_sistema'][comparativo['sistema_escolhido']] if comparativo else None
        pmt_ciclo1 = escolhido['primeira'] if escolhido else D('0')
        pmt_ultimo = escolhido['ultima'] if escolhido else D('0')
        taxas_outros_ciclos = sorted({
            to_dec(row.get('juros_mensal'), 0) for row in juros_rows
            if int(row.get('ciclo_inicio') or 1) > 1
        } - {taxa_ciclo1})

        intermediarias_preview = intermediarias[:12]
        return {
            'comparativo': comparativo,
            'taxas_outros_ciclos': taxas_outros_ciclos,
            'valor_total': valor_total,
            'valor_entrada': valor_entrada,
            'valor_financiado': valor_financiado,
            'numero_parcelas': numero_parcelas,
            'pmt_ciclo1': pmt_ciclo1,
            'pmt_ultimo': pmt_ultimo,
            'taxa_ciclo1': taxa_ciclo1,
            'tipo_amortizacao': tipo_amortizacao,
            'soma_intermediarias': soma_intermediarias,
            'n_intermediarias': len(intermediarias),
            'juros_rows': juros_rows,
            'intermediarias': intermediarias_preview,
            'intermediarias_total': len(intermediarias),
            'basico': basico,
            'reduzem_pmt': reduzem_pmt,
            'reajustadas': basico.get('intermediarias_reajustadas', True),
            # Payload do preview de parcelas, serializado no template com
            # |json_script (escape seguro dentro de <script>): json.dumps cru
            # interpolado no JS vira &quot; pelo autoescape e quebra o parse
            # ("Uncaught SyntaxError: Unexpected token '&'").
            'preview_payload': {
                'valor_total': str(valor_total),
                'valor_entrada': str(valor_entrada),
                'numero_parcelas': numero_parcelas,
                'prazo_reajuste_meses': basico.get('prazo_reajuste_meses') or 12,
                'dia_vencimento': basico.get('dia_vencimento') or 1,
                'data_primeiro_vencimento': str(basico.get('data_primeiro_vencimento') or ''),
                'tipo_amortizacao': str(tipo_amortizacao or 'PRICE'),
                'intermediarias_reduzem_pmt': bool(reduzem_pmt),
                'soma_intermediarias': str(soma_intermediarias),
                'juros': juros_rows,
                'intermediarias_lista': intermediarias_preview,
            },
        }

    def _salvar_contrato(self, request, sess):
        """Cria o contrato com TabelaJuros e intermediárias em uma única transação"""
        from decimal import Decimal as D
        from contratos.models import TabelaJurosContrato, PrestacaoIntermediaria

        basico = sess['basico']
        # Reconstruct form from session data
        contrato = self._criar_contrato_from_session(basico)

        # TabelaJuros rows
        TabelaJurosContrato.objects.bulk_create([
            TabelaJurosContrato(
                contrato=contrato,
                ciclo_inicio=row['ciclo_inicio'],
                ciclo_fim=row.get('ciclo_fim'),
                juros_mensal=D(str(row['juros_mensal'])),
                observacoes=row.get('observacoes', ''),
            )
            for row in sess.get('juros', [])
        ])

        # Intermediárias
        PrestacaoIntermediaria.objects.bulk_create([
            PrestacaoIntermediaria(
                contrato=contrato,
                numero_sequencial=row['numero_sequencial'],
                mes_vencimento=row['mes_vencimento'],
                valor=D(str(row['valor'])),
            )
            for row in sess.get('intermediarias_lista', [])
        ])

        # HU-01 RN-03: revalida o limite de 80% com o contrato gravado (a etapa
        # básica pode ter mudado depois das intermediárias). Desfaz a transação.
        validacao = contrato.validar_soma_intermediarias()
        if not validacao['valido']:
            raise ValueError(validacao['erro'])

        # Recalcula amortização (Price ou SAC) com base na TabelaJuros recém-criada.
        # Também trata intermediarias_reduzem_pmt.
        from django.db.models import Sum
        base_pv = contrato.valor_financiado
        if contrato.intermediarias_reduzem_pmt:
            soma = contrato.intermediarias.aggregate(total=Sum('valor'))['total'] or D('0')
            base_pv = max(base_pv - soma, D('0.01'))

        contrato.recalcular_amortizacao(base_pv=base_pv)

        return contrato

    def _criar_contrato_from_session(self, basico):
        """Creates a Contrato object from session data dict"""
        from contratos.models import Contrato
        from decimal import Decimal as D
        from datetime import date

        def to_date(v):
            if isinstance(v, date):
                return v
            if isinstance(v, str):
                from datetime import datetime
                for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
                    try:
                        return datetime.strptime(v, fmt).date()
                    except ValueError:
                        pass
            return v

        def to_dec(v):
            return D(str(v)) if v not in (None, '', 'None') else None

        contrato = Contrato.objects.create(
            imobiliaria_id=basico['imobiliaria'],
            imovel_id=basico['imovel'],
            comprador_id=basico['comprador'],
            numero_contrato=basico['numero_contrato'],
            data_contrato=to_date(basico['data_contrato']),
            data_primeiro_vencimento=to_date(basico['data_primeiro_vencimento']),
            valor_total=to_dec(basico['valor_total']),
            valor_entrada=to_dec(basico['valor_entrada']) or D('0'),
            numero_parcelas=int(basico['numero_parcelas']),
            dia_vencimento=int(basico['dia_vencimento']),
            percentual_juros_mora=to_dec(basico.get('percentual_juros_mora', '1.00')),
            percentual_multa=to_dec(basico.get('percentual_multa', '2.00')),
            tipo_correcao=basico.get('tipo_correcao', TipoCorrecao.IPCA),
            prazo_reajuste_meses=int(basico.get('prazo_reajuste_meses', 12)),
            tipo_correcao_fallback=basico.get('tipo_correcao_fallback', ''),
            spread_reajuste=to_dec(basico.get('spread_reajuste')),
            reajuste_piso=to_dec(basico.get('reajuste_piso')),
            reajuste_teto=to_dec(basico.get('reajuste_teto')),
            tipo_amortizacao=basico.get('tipo_amortizacao', TipoAmortizacao.PRICE),
            intermediarias_reduzem_pmt=bool(basico.get('intermediarias_reduzem_pmt', False)),
            intermediarias_reajustadas=bool(basico.get('intermediarias_reajustadas', True)),
            percentual_fruicao=to_dec(basico.get('percentual_fruicao', '0.5000')),
            percentual_multa_rescisao_penal=to_dec(basico.get('percentual_multa_rescisao_penal', '10.0000')),
            percentual_multa_rescisao_adm=to_dec(basico.get('percentual_multa_rescisao_adm', '12.0000')),
            percentual_cessao=to_dec(basico.get('percentual_cessao', '3.0000')),
            status=basico.get('status', StatusContrato.ATIVO),
            observacoes=basico.get('observacoes', ''),
        )
        return contrato


# =============================================================================
# G-11: Cálculo de Rescisão
# =============================================================================

@login_required
def calcular_rescisao_view(request, hid):
    """
    Simula o valor de devolução em caso de rescisão pelo comprador.
    GET: exibe formulário com data de rescisão.
    POST: processa a simulação e exibe o resultado.

    HU-11 (UX): é só simulação — nada é gravado e o contrato continua como
    está. Não existe efetivação de rescisão no sistema (decisão funcional
    pendente); a tela e a impressão dizem isso explicitamente.
    """
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato.objects.select_related('imobiliaria', 'comprador'), pk=pk)
    verificar_acesso_tenant(request, contrato.imobiliaria)

    from datetime import date as date_type
    resultado = None
    data_rescisao = None

    if request.method == 'POST':
        data_str = request.POST.get('data_rescisao', '')
        try:
            data_rescisao = date_type.fromisoformat(data_str) if data_str else date_type.today()
        except ValueError:
            data_rescisao = date_type.today()
        resultado = contrato.calcular_rescisao(data_rescisao)

    return render(request, 'contratos/calcular_rescisao.html', {
        'contrato': contrato,
        'resultado': resultado,
        'data_rescisao': data_rescisao,
        **_contexto_simulacao(contrato, resultado),
    })


def _contexto_simulacao(contrato, resultado):
    """
    HU-11/12 (UX): dados comuns às telas de simulação de rescisão e cessão.

    - `calculado_em`: momento da simulação — pagamentos e saldo são os desta
      posição (o cálculo do modelo usa o estado atual das parcelas);
    - `contrato_nao_ativo`: a simulação abre para qualquer status, mas a HU
      pressupõe contrato ATIVO — a tela avisa;
    - `situacao_parcelas`: contagens das parcelas pagas e em aberto, com o
      mesmo filtro do saldo devedor (parcelas NORMAL não pagas).
    """
    from django.utils import timezone as tz
    from financeiro.models import TipoParcela

    agg = contrato.parcelas.aggregate(
        pagas=Count('pk', filter=Q(pago=True)),
        abertas_normais=Count('pk', filter=Q(pago=False, tipo_parcela=TipoParcela.NORMAL)),
        abertas_outras=Count('pk', filter=Q(pago=False) & ~Q(tipo_parcela=TipoParcela.NORMAL)),
    )
    return {
        'calculado_em': tz.localtime() if resultado is not None else None,
        'contrato_nao_ativo': contrato.status != StatusContrato.ATIVO,
        'situacao_parcelas': agg,
    }


# =============================================================================
# G-12: Cálculo de Cessão de Direitos
# =============================================================================

@login_required
def calcular_cessao_view(request, hid):
    """
    Simula a taxa de cessão de direitos.
    GET: exibe formulário com data de cessão.
    POST: processa a simulação e exibe o resultado.

    HU-12 (UX): calcular a taxa não muda a titularidade nem gera cobrança.
    O quadro "O que falta para transferir" é só informativo — não existe
    efetivação de cessão no sistema (decisão funcional pendente).
    """
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato.objects.select_related('imobiliaria', 'comprador'), pk=pk)
    verificar_acesso_tenant(request, contrato.imobiliaria)

    from datetime import date as date_type
    resultado = None
    data_cessao = None

    if request.method == 'POST':
        data_str = request.POST.get('data_cessao', '')
        try:
            data_cessao = date_type.fromisoformat(data_str) if data_str else date_type.today()
        except ValueError:
            data_cessao = date_type.today()
        resultado = contrato.calcular_cessao(data_cessao)

    return render(request, 'contratos/calcular_cessao.html', {
        'contrato': contrato,
        'resultado': resultado,
        'data_cessao': data_cessao,
        **_contexto_simulacao(contrato, resultado),
    })


# =============================================================================
# 34.2 P1: Quadro-Resumo (Lei 6.766 art. 26) e Minutas de Contrato
# =============================================================================


@login_required
def quadro_resumo_view(request, hid):
    """Exibe o quadro-resumo do contrato conforme Lei 6.766/79 art. 26."""
    from django.utils import timezone as tz
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(
        Contrato.objects.select_related('imobiliaria', 'comprador', 'imovel'),
        pk=pk,
    )
    saldo_financiado = (contrato.valor_total or Decimal('0')) - (contrato.valor_entrada or Decimal('0'))
    return render(request, 'contratos/quadro_resumo.html', {
        'contrato': contrato,
        'saldo_financiado': saldo_financiado,
        'hoje': tz.now().date(),
    })


@login_required
def minutas_listar(request, hid):
    """Lista todas as minutas registradas para um contrato."""
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=pk)
    from .models import MinutaContrato
    minutas = MinutaContrato.objects.filter(contrato=contrato).order_by('-criado_em')
    return render(request, 'contratos/minutas_list.html', {
        'contrato': contrato,
        'minutas': minutas,
    })


@login_required
def minutas_criar(request, hid):
    """Cria uma nova minuta para um contrato."""
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=pk)
    from .models import MinutaContrato
    from django.contrib import messages

    errors = {}
    form_data = {'ativa': True}

    if request.method == 'POST':
        versao = request.POST.get('versao', '').strip()
        titulo = request.POST.get('titulo', '').strip()
        conteudo = request.POST.get('conteudo', '').strip()
        ativa = 'ativa' in request.POST
        form_data = {'versao': versao, 'titulo': titulo, 'conteudo': conteudo, 'ativa': ativa}

        if not versao:
            errors['versao'] = 'Versão é obrigatória.'
        elif MinutaContrato.objects.filter(contrato=contrato, versao=versao).exists():
            errors['versao'] = f'Já existe uma minuta com versão "{versao}" para este contrato.'
        if not titulo:
            errors['titulo'] = 'Título é obrigatório.'
        if not conteudo:
            errors['conteudo'] = 'Conteúdo é obrigatório.'

        if not errors:
            MinutaContrato.objects.create(
                contrato=contrato,
                versao=versao,
                titulo=titulo,
                conteudo=conteudo,
                ativa=ativa,
            )
            messages.success(request, f'Minuta {versao} registrada com sucesso.')
            from django.shortcuts import redirect
            from core.hashids_utils import encode_id
            return redirect('contratos:minutas_listar', hid=encode_id(contrato.pk))

    return render(request, 'contratos/minuta_form.html', {
        'contrato': contrato,
        'minuta': None,
        'form_data': form_data,
        'errors': errors,
    })


@login_required
def minutas_editar(request, hid):
    """Edita uma minuta existente."""
    from .models import MinutaContrato
    from django.contrib import messages
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    minuta = get_object_or_404(MinutaContrato.objects.select_related('contrato'), pk=pk)
    contrato = minuta.contrato

    errors = {}
    form_data = {
        'versao': minuta.versao,
        'titulo': minuta.titulo,
        'conteudo': minuta.conteudo,
        'ativa': minuta.ativa,
    }

    if request.method == 'POST':
        versao = request.POST.get('versao', '').strip()
        titulo = request.POST.get('titulo', '').strip()
        conteudo = request.POST.get('conteudo', '').strip()
        ativa = 'ativa' in request.POST
        form_data = {'versao': versao, 'titulo': titulo, 'conteudo': conteudo, 'ativa': ativa}

        if not versao:
            errors['versao'] = 'Versão é obrigatória.'
        elif (MinutaContrato.objects.filter(contrato=contrato, versao=versao)
                                    .exclude(pk=minuta.pk).exists()):
            errors['versao'] = f'Já existe uma minuta com versão "{versao}" para este contrato.'
        if not titulo:
            errors['titulo'] = 'Título é obrigatório.'
        if not conteudo:
            errors['conteudo'] = 'Conteúdo é obrigatório.'

        if not errors:
            minuta.versao = versao
            minuta.titulo = titulo
            minuta.conteudo = conteudo
            minuta.ativa = ativa
            minuta.save()
            messages.success(request, f'Minuta {versao} atualizada com sucesso.')
            from django.shortcuts import redirect
            from core.hashids_utils import encode_id
            return redirect('contratos:minutas_listar', hid=encode_id(contrato.pk))

    return render(request, 'contratos/minuta_form.html', {
        'contrato': contrato,
        'minuta': minuta,
        'form_data': form_data,
        'errors': errors,
    })


@login_required
@require_http_methods(["POST"])
def minutas_excluir(request, hid):
    """Exclui uma minuta."""
    from .models import MinutaContrato
    from django.contrib import messages
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    minuta = get_object_or_404(MinutaContrato.objects.select_related('contrato'), pk=pk)
    contrato = minuta.contrato
    versao = minuta.versao
    minuta.delete()
    messages.success(request, f'Minuta {versao} excluída.')
    from django.shortcuts import redirect
    from core.hashids_utils import encode_id
    return redirect('contratos:minutas_listar', hid=encode_id(contrato.pk))


# =============================================================================
# TabelaJurosContrato — CRUD inline (Q-04 / HU-360)
# Permite gerenciar juros escalantes diretamente na tela do contrato.
# =============================================================================


@login_required
@require_http_methods(["GET", "POST"])
def api_tabela_juros_contrato(request, hid):
    """
    GET  → retorna lista JSON das faixas de juros do contrato.
    POST → cria uma nova faixa (ciclo_inicio, ciclo_fim opcional, juros_mensal, observacoes).
    """
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    contrato = get_object_or_404(Contrato, pk=pk)

    if request.method == 'GET':
        rows = list(
            contrato.tabela_juros.order_by('ciclo_inicio').values(
                'id', 'ciclo_inicio', 'ciclo_fim', 'juros_mensal', 'observacoes'
            )
        )
        for r in rows:
            r['juros_mensal'] = str(r['juros_mensal'])
        return JsonResponse({'sucesso': True, 'tabela': rows})

    # POST
    import json
    try:
        data = json.loads(request.body)
    except Exception:
        data = request.POST

    try:
        ciclo_inicio = int(data.get('ciclo_inicio', 0))
        ciclo_fim_raw = data.get('ciclo_fim') or None
        ciclo_fim = int(ciclo_fim_raw) if ciclo_fim_raw else None
        from decimal import Decimal as D
        juros_mensal = D(str(data.get('juros_mensal', '0')))
        observacoes = str(data.get('observacoes', ''))[:200]
    except Exception as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)

    if ciclo_inicio < 1:
        return JsonResponse({'sucesso': False, 'erro': 'ciclo_inicio deve ser >= 1'}, status=400)
    if ciclo_fim and ciclo_fim < ciclo_inicio:
        return JsonResponse({'sucesso': False, 'erro': 'ciclo_fim deve ser >= ciclo_inicio'}, status=400)

    entry = TabelaJurosContrato.objects.create(
        contrato=contrato,
        ciclo_inicio=ciclo_inicio,
        ciclo_fim=ciclo_fim,
        juros_mensal=juros_mensal,
        observacoes=observacoes,
    )
    return JsonResponse({
        'sucesso': True,
        'entry': {
            'id': entry.pk,
            'ciclo_inicio': entry.ciclo_inicio,
            'ciclo_fim': entry.ciclo_fim,
            'juros_mensal': str(entry.juros_mensal),
            'observacoes': entry.observacoes,
        }
    }, status=201)


@login_required
@require_http_methods(["DELETE"])
def api_tabela_juros_delete(request, hid):
    """DELETE → remove uma faixa de juros pelo ID.

    Recalcula amortização das parcelas após a remoção para manter
    consistência entre TabelaJurosContrato e valores das parcelas.
    Bloqueia se o contrato já possui reajustes aplicados (parcelas
    reajustadas não devem ser recalculadas retroativamente).
    """
    pk = _decode_id(hid)
    if pk is None:
        from django.http import Http404
        raise Http404
    from financeiro.models import Reajuste
    entry = get_object_or_404(TabelaJurosContrato, pk=pk)
    contrato = entry.contrato

    # Guard: impede exclusão se reajuste já foi aplicado no contrato.
    # Recalcular amortização após reajustes aplicados corromperia os valores.
    if Reajuste.objects.filter(contrato=contrato, aplicado=True).exists():
        return JsonResponse({
            'sucesso': False,
            'erro': (
                'Não é possível excluir faixas de juros após reajustes terem sido aplicados. '
                'Os valores das parcelas já foram corrigidos e não podem ser recalculados retroativamente.'
            )
        }, status=400)

    entry.delete()

    # Recalcula amortização: se ainda há faixas, aplica PMT pela nova tabela;
    # se removeu todas as faixas, `get_juros_para_ciclo` retorna None e
    # recalcular_amortizacao() usa taxa=0 (amortização linear).
    if contrato.parcelas.exists():
        base_pv = contrato.valor_financiado
        if contrato.intermediarias_reduzem_pmt:
            soma = contrato.intermediarias.aggregate(
                total=Sum('valor')
            )['total'] or Decimal('0')
            base_pv = max(base_pv - soma, Decimal('0.01'))
        contrato.recalcular_amortizacao(base_pv=base_pv)

    return JsonResponse({'sucesso': True})


# =============================================================================
# U-05: Compat redirects — PKs inteiros → hashids (manter por 30 dias)
# =============================================================================

@login_required
def contrato_pk_compat(request, pk):
    """Redireciona /contratos/<int:pk>/ → /contratos/<hid>/"""
    hid = encode_id(pk)
    return redirect('contratos:detalhe', hid=hid, permanent=True)


@login_required
def contrato_pk_compat_editar(request, pk):
    hid = encode_id(pk)
    return redirect('contratos:editar', hid=hid, permanent=True)


@login_required
def contrato_pk_compat_excluir(request, pk):
    hid = encode_id(pk)
    return redirect('contratos:excluir', hid=hid, permanent=True)


@login_required
def contrato_pk_compat_parcelas(request, pk):
    hid = encode_id(pk)
    return redirect('contratos:parcelas', hid=hid, permanent=True)


# ─────────────────────────────────────────────────────────────────────────────
# Importação de Contratos via IA
# ─────────────────────────────────────────────────────────────────────────────

_TIPOS_PERMITIDOS = {
    'application/pdf': 'pdf',
    'image/jpeg': 'imagem',
    'image/jpg': 'imagem',
    'image/png': 'imagem',
    'image/webp': 'imagem',
}
_MAX_ARQUIVO_MB = 20


@login_required
@exige_imobiliaria_editavel('contratos:listar')
def upload_importacao(request):
    from contratos.models import ContratoImportacao
    from contratos.services.importacao_ia import ImportacaoIA
    from core.models import get_imobiliarias_usuario

    imobiliarias = get_imobiliarias_usuario(request.user)

    if request.method == 'GET':
        return render(request, 'contratos/importar_pdf.html', {'imobiliarias': imobiliarias})

    arquivos = request.FILES.getlist('arquivo')
    if not arquivos:
        messages.error(request, 'Nenhum arquivo enviado.')
        return render(request, 'contratos/importar_pdf.html', {'imobiliarias': imobiliarias})

    # Valida tipos e tamanhos
    for f in arquivos:
        ct = f.content_type or ''
        if ct not in _TIPOS_PERMITIDOS and not f.name.lower().endswith(('.pdf', '.jpg', '.jpeg', '.png', '.webp')):
            messages.error(request, f'Tipo de arquivo não suportado: {f.name}')
            return render(request, 'contratos/importar_pdf.html', {'imobiliarias': imobiliarias})
        if f.size > _MAX_ARQUIVO_MB * 1024 * 1024:
            messages.error(request, f'Arquivo muito grande (máx {_MAX_ARQUIVO_MB} MB): {f.name}')
            return render(request, 'contratos/importar_pdf.html', {'imobiliarias': imobiliarias})

    # Lê bytes antes de criar o registro (FileField substituído por BinaryField — sem disco)
    primeiro = arquivos[0]
    ct_primeiro = primeiro.content_type or ''
    primeiro_bytes = primeiro.read()

    importacao = ContratoImportacao.objects.create(
        arquivo_bytes=primeiro_bytes,
        arquivo_nome=primeiro.name,
        status='EXTRAINDO',
        criado_por=request.user,
    )

    try:
        ia = ImportacaoIA(usuario=request.user, contrato_importacao=importacao)

        if ct_primeiro == 'application/pdf' or primeiro.name.lower().endswith('.pdf'):
            dados = ia.extrair_de_pdf(primeiro_bytes)
        else:
            # Múltiplas imagens: lê restantes (primeiro já foi lido)
            pares = [(primeiro_bytes, ct_primeiro if ct_primeiro.startswith('image/') else 'image/jpeg')]
            for f in arquivos[1:]:
                ct = f.content_type or 'image/jpeg'
                if not ct.startswith('image/'):
                    ct = 'image/jpeg'
                pares.append((f.read(), ct))
            dados = ia.extrair_de_imagens(pares)

        importacao.dados_extraidos = dados
        importacao.status = 'REVISAO'
        importacao.save(update_fields=['dados_extraidos', 'status'])
        return redirect('contratos:revisao_importacao', pk=importacao.pk)

    except Exception as exc:
        logger.exception('Erro na extração IA para importacao #%s', importacao.pk)
        importacao.status = 'ERRO'
        importacao.erros_extracao = str(exc)
        importacao.save(update_fields=['status', 'erros_extracao'])
        messages.error(request, f'Erro ao extrair dados do documento: {exc}')
        return redirect('contratos:upload_importacao')


@login_required
@exige_imobiliaria_editavel('contratos:listar')
def revisao_importacao(request, pk):
    from contratos.models import ContratoImportacao, TipoCorrecao
    from contratos.services.importacao_ia import ProcessadorImportacao
    from core.models import TipoImovel

    importacao = get_object_or_404(ContratoImportacao, pk=pk, criado_por=request.user)
    if importacao.status == 'CONCLUIDO':
        messages.info(request, 'Esta importação já foi concluída.')
        return redirect('contratos:detalhe', hid=encode_id(importacao.contrato_criado_id))

    dados = importacao.dados_extraidos or {}
    matches = ProcessadorImportacao().processar(dados, request.user)

    return render(request, 'contratos/revisao_importacao.html', {
        'importacao': importacao,
        'dados': dados,
        'matches': matches,
        'tipo_correcao_choices': TipoCorrecao.choices,
        'tipo_imovel_choices': TipoImovel.choices,
        'campos_incertos': set((dados.get('confianca') or {}).get('campos_incertos') or []),
    })


@login_required
@exige_imobiliaria_editavel('contratos:listar')
@require_http_methods(['POST'])
def confirmar_importacao(request, pk):
    from contratos.models import ContratoImportacao
    from contratos.services.importacao_ia import confirmar_importacao as _confirmar
    from django.core.exceptions import ValidationError

    importacao = get_object_or_404(ContratoImportacao, pk=pk, criado_por=request.user)
    if importacao.status == 'CONCLUIDO':
        messages.warning(request, 'Esta importação já foi concluída.')
        return redirect('contratos:detalhe', hid=encode_id(importacao.contrato_criado_id))

    try:
        contrato = _confirmar(importacao, request.POST, request.user)
        messages.success(request, f'Contrato {contrato.numero_contrato} importado com sucesso!')
        return redirect('contratos:detalhe', hid=encode_id(contrato.pk))
    except ValueError as exc:
        # Recusa prevista (imobiliária, imóvel, documento): mensagem como está.
        messages.error(request, str(exc))
        return redirect('contratos:revisao_importacao', pk=pk)
    except ValidationError as exc:
        messages.error(request, 'Não foi possível criar o contrato: ' + ' '.join(exc.messages))
        return redirect('contratos:revisao_importacao', pk=pk)
    except Exception as exc:
        logger.exception('Erro ao confirmar importacao #%s', pk)
        messages.error(request, f'Erro ao criar contrato: {exc}')
        return redirect('contratos:revisao_importacao', pk=pk)
