"""
Views do app Financeiro

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, FileResponse
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum, Count, Q, F, Exists, OuterRef
from django.db.models.functions import TruncMonth
from django.views.generic import TemplateView
from django.views.decorators.http import require_POST, require_GET
from django.core.paginator import Paginator
from django.views.decorators.clickjacking import xframe_options_sameorigin
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from decimal import Decimal
import logging
import time

from django.core.cache import cache
from .models import Parcela, Reajuste, StatusBoleto, HistoricoPagamento, TipoParcela
from core.models import Imobiliaria, ContaBancaria, get_imobiliarias_usuario, usuario_tem_permissao_total, registrar_auditoria
from core.mixins import verificar_acesso_tenant
from core.utils.rede import ip_do_cliente
from core.hashids_utils import encode_id as _encode_id
from contratos.models import Contrato, StatusContrato, TipoCorrecao


def _imobs_para_usuario(user):
    """Retorna queryset de imobiliárias acessíveis ao usuário (todas só para o superusuário — D30)."""
    if usuario_tem_permissao_total(user):
        return Imobiliaria.objects.filter(ativo=True)
    return get_imobiliarias_usuario(user)


def _imob_ids_restritos(user):
    """Ids das imobiliárias do usuário para filtrar relatórios; None = sem restrição (admin)."""
    if usuario_tem_permissao_total(user):
        return None
    return list(get_imobiliarias_usuario(user).values_list('id', flat=True))


def _contratos_do_usuario(user):
    """Contratos das imobiliárias do usuário (todos só para o superusuário — D30)."""
    qs = Contrato.objects.all()
    imob_ids = _imob_ids_restritos(user)
    if imob_ids is not None:
        qs = qs.filter(imobiliaria_id__in=imob_ids)
    return qs


def _parcelas_do_usuario(user, queryset=None):
    """Parcelas de contratos das imobiliárias do usuário (todas só para o superusuário)."""
    qs = Parcela.objects.all() if queryset is None else queryset
    imob_ids = _imob_ids_restritos(user)
    if imob_ids is not None:
        qs = qs.filter(contrato__imobiliaria_id__in=imob_ids)
    return qs


def _imob_ids_editaveis(user):
    """Ids das imobiliárias em que o usuário pode editar; None = sem restrição (superusuário)."""
    if usuario_tem_permissao_total(user):
        return None
    from core.models import get_imobiliarias_editaveis
    return list(get_imobiliarias_editaveis(user).values_list('id', flat=True))


def _imob_ids_so_leitura(user, imobs):
    """P2 (permissão mista): ids das imobiliárias visíveis em que o usuário só lê.

    Os painéis de lote (gerar boletos, remessa, retorno, OFX) mostram esses
    itens em cinza e dizem o que fica de fora; o servidor já os recusa ou
    deixa de fora com a mesma regra (`_imob_ids_editaveis`).
    """
    ids = _imob_ids_editaveis(user)
    if ids is None:
        return set()
    return set(imobs.exclude(pk__in=ids).values_list('pk', flat=True))


def _resumo_fora(itens):
    """Texto do aviso: [(nome_imobiliaria, quantidade, valor)] → dict para o template."""
    itens = [i for i in itens if i[1]]
    if not itens:
        return None
    nomes = sorted({i[0] for i in itens})
    return {
        'quantidade': sum(i[1] for i in itens),
        'valor': sum((i[2] for i in itens), Decimal('0.00')),
        'imobiliarias': nomes,
    }


def _parcelas_fora_da_edicao(user, parcela_ids) -> bool:
    """True se alguma das parcelas é de imobiliária em que o usuário não pode editar."""
    ids = _imob_ids_editaveis(user)
    if ids is None:
        return False
    return Parcela.objects.filter(pk__in=parcela_ids).exclude(contrato__imobiliaria_id__in=ids).exists()


def _carne_emitiria(parcelas) -> bool:
    """True se o carnê emitiria boleto (alguma parcela ainda sem boleto) — isso grava."""
    return any(not p.tem_boleto for p in parcelas)


def _contratos_fora_da_edicao(user, contrato_ids) -> bool:
    """True se algum dos contratos é de imobiliária em que o usuário não pode editar."""
    ids = _imob_ids_editaveis(user)
    if ids is None:
        return False
    return Contrato.objects.filter(pk__in=contrato_ids).exclude(imobiliaria_id__in=ids).exists()


def _imob_fora_da_edicao(user, imobiliaria_id) -> bool:
    ids = _imob_ids_editaveis(user)
    return ids is not None and imobiliaria_id not in ids


def _conta_fora_da_edicao(user, conta) -> bool:
    return _imob_fora_da_edicao(user, conta.imobiliaria_id)


_MSG_SEM_EDICAO = 'Você não tem permissão para alterar dados desta imobiliária.'


def _negar_edicao_json(request, motivo):
    """403 em JSON para escrita fora das imobiliárias editáveis do usuário (registrado no log)."""
    logger.warning('Escrita negada: %s (usuário %s, %s %s)', motivo, request.user.pk,
                   request.method, request.path)
    return JsonResponse({'sucesso': False, 'erro': _MSG_SEM_EDICAO}, status=403)


def _origem_baixa(event):
    """
    Origem da baixa no painel de conciliação Boleto-API, a partir de
    EventoCobrancaApi.event. O webhook grava o nome do evento do gateway
    (liquidado, pago, pix.recebido…); as conciliações gravam
    'conciliacao.<origem>' (polling-sicoob / pix / manual). Agrega em 4 origens.
    """
    ev = (event or '').lower()
    if ev == 'conciliacao.manual':
        return 'Baixa manual'
    if ev.startswith('conciliacao.polling'):
        return 'Polling Sicoob'
    if ev.startswith('conciliacao.'):
        return 'Conciliação Pix'
    return 'Webhook'


def _calcular_bloqueio_reajuste(contrato, reajustes_set, hoje):
    """
    Replica verificar_bloqueio_reajuste() sem tocar no banco.
    reajustes_set: set of (contrato_id, ciclo) pre-fetched from Reajuste(aplicado=True).
    """
    if contrato.tipo_correcao == TipoCorrecao.FIXO:
        return False
    proxima_parcela = contrato.ultimo_mes_boleto_gerado + 1
    if proxima_parcela > contrato.numero_parcelas:
        return False
    prazo = contrato.prazo_reajuste_meses or 12
    ciclo_proxima = (proxima_parcela - 1) // prazo + 1
    if ciclo_proxima <= 1:
        return False
    for ciclo_check in range(2, ciclo_proxima + 1):
        data_reajuste = contrato.data_contrato + relativedelta(months=(ciclo_check - 1) * prazo)
        if hoje < data_reajuste:
            break
        if (contrato.id, ciclo_check) not in reajustes_set:
            return True
    return False


def _hid_to_pk(hid: str) -> int:
    """U-03: decodifica hashid → pk inteiro; levanta Http404 se inválido."""
    from django.http import Http404
    from core.hashids_utils import decode_id
    pk = decode_id(hid)
    if pk is None:
        raise Http404
    return pk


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


def _voltar_interno(request, url):
    """
    HU-18: endereço de retorno vindo da querystring (`?voltar=`), aceito só
    se for caminho interno deste site; senão, ''.
    """
    from django.utils.http import url_has_allowed_host_and_scheme
    if not url or not url.startswith('/') or url.startswith('//'):
        return ''
    if not url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        return ''
    return url


# D32: a regra da seleção em texto, para os indicadores do painel.
_TEXTO_SELECAO_D32 = (
    ' Entram as parcelas não pagas de contratos não cancelados, com ou sem '
    'boleto (cancelado ou ainda não emitido); cada parcela conta uma vez.'
)


class DashboardFinanceiroView(LoginRequiredMixin, TemplateView):
    """Dashboard Financeiro por Imobiliária"""
    template_name = 'financeiro/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # D32: data de referência única (data local de hoje), a mesma da
        # listagem, do portal e da carteira.
        hoje = timezone.localdate()

        # Filtro por imobiliária — HU-18: só as imobiliárias do usuário
        # (staff/superuser veem todas); `?imobiliaria=` de outra é ignorado.
        imobiliaria_id = self.request.GET.get('imobiliaria')
        imobiliarias = _imobs_para_usuario(self.request.user)
        imob_ids = _imob_ids_restritos(self.request.user)
        imobiliaria_selecionada = None

        if imobiliaria_id:
            try:
                imobiliaria_selecionada = imobiliarias.get(pk=imobiliaria_id)
            except (Imobiliaria.DoesNotExist, ValueError):
                pass

        # Base queryset de contratos
        contratos_qs = Contrato.objects.all()
        if imob_ids is not None:
            contratos_qs = contratos_qs.filter(imobiliaria_id__in=imob_ids)
        if imobiliaria_selecionada:
            contratos_qs = contratos_qs.filter(imobiliaria=imobiliaria_selecionada)

        # Base queryset de parcelas
        parcelas_qs = Parcela.objects.all()
        if imob_ids is not None:
            parcelas_qs = parcelas_qs.filter(contrato__imobiliaria_id__in=imob_ids)
        if imobiliaria_selecionada:
            parcelas_qs = parcelas_qs.filter(contrato__imobiliaria=imobiliaria_selecionada)

        # K-01: Lotes — 1 aggregate em vez de 3 counts
        from core.models import Imovel
        imoveis_qs = Imovel.objects.all()
        if imob_ids is not None:
            imoveis_qs = imoveis_qs.filter(imobiliaria_id__in=imob_ids)
        if imobiliaria_selecionada:
            imoveis_qs = imoveis_qs.filter(imobiliaria=imobiliaria_selecionada)
        imovel_counts = imoveis_qs.aggregate(
            total=Count('id'),
            disponiveis=Count('id', filter=Q(disponivel=True)),
            vendidos=Count('id', filter=Q(disponivel=False)),
        )
        context['total_lotes'] = imovel_counts['total']
        context['lotes_disponiveis'] = imovel_counts['disponiveis']
        context['lotes_vendidos'] = imovel_counts['vendidos']

        # K-06: Reajustes pendentes
        contratos_nao_fixo = contratos_qs.filter(
            status=StatusContrato.ATIVO
        ).exclude(tipo_correcao=TipoCorrecao.FIXO).only(
            'tipo_correcao', 'prazo_reajuste_meses', 'data_contrato', 'ciclo_reajuste_atual'
        )
        reajustes_pendentes = sum(
            1 for c in contratos_nao_fixo
            if Reajuste.calcular_ciclo_pendente(c) is not None
        )
        context['reajustes_pendentes'] = reajustes_pendentes

        # Estatísticas de Contratos — 1 aggregate em vez de 5 queries
        contrato_agg = contratos_qs.aggregate(
            total=Count('id'),
            ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
            quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
            cancelados=Count('id', filter=Q(status=StatusContrato.CANCELADO)),
            valor_total=Sum('valor_total'),
        )
        context['total_contratos'] = contrato_agg['total']
        context['contratos_ativos'] = contrato_agg['ativos']
        context['contratos_quitados'] = contrato_agg['quitados']
        context['contratos_cancelados'] = contrato_agg['cancelados']
        context['valor_total_contratos'] = contrato_agg['valor_total'] or Decimal('0.00')

        # Estatísticas de Parcelas — 1 aggregate em vez de 7 queries.
        # D32: pendentes/vencidas pela seleção compartilhada do saldo em aberto
        # (parcela não paga de contrato não cancelado; o boleto não importa).
        from .services.valor_atualizado import q_saldo_em_aberto, q_vencidas_em_aberto
        em_aberto_q = q_saldo_em_aberto()
        vencidas_q = q_vencidas_em_aberto(hoje)
        parcela_agg = parcelas_qs.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
            pendentes=Count('id', filter=em_aberto_q),
            vencidas=Count('id', filter=vencidas_q),
            valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
            valor_a_receber=Sum('valor_atual', filter=em_aberto_q),
            valor_em_atraso=Sum('valor_atual', filter=vencidas_q),
        )
        context['total_parcelas'] = parcela_agg['total']
        context['parcelas_pagas'] = parcela_agg['pagas']
        context['parcelas_pendentes'] = parcela_agg['pendentes']
        context['parcelas_vencidas'] = parcela_agg['vencidas']
        context['valor_recebido'] = parcela_agg['valor_recebido'] or Decimal('0.00')
        context['valor_a_receber'] = parcela_agg['valor_a_receber'] or Decimal('0.00')
        context['valor_em_atraso'] = parcela_agg['valor_em_atraso'] or Decimal('0.00')

        # HU-18 (revisão de UX): competência = mês de VENCIMENTO dos títulos
        # (mesma regra da cobrança/conciliação, `resolver_competencia`), mês
        # inteiro. Sem `mes`/`ano`, a competência atual.
        from .services.geracao_boletos_service import CompetenciaInvalida, resolver_competencia
        try:
            mes_comp, ano_comp = resolver_competencia(
                self.request.GET.get('mes'), self.request.GET.get('ano'), hoje=hoje)
        except CompetenciaInvalida as exc:
            context['erro_competencia'] = str(exc)
            mes_comp, ano_comp = hoje.month, hoje.year
        primeiro_dia_mes = hoje.replace(year=ano_comp, month=mes_comp, day=1)
        ultimo_dia_mes = primeiro_dia_mes + relativedelta(months=1) - timedelta(days=1)
        ultimo_dia_mes_passado = primeiro_dia_mes - timedelta(days=1)
        primeiro_dia_mes_passado = ultimo_dia_mes_passado.replace(day=1)
        seis_meses_atras = hoje - relativedelta(months=6)
        primeiro_dia_ano = hoje.replace(month=1, day=1)

        # Títulos da competência selecionada (mês inteiro)
        context['parcelas_mes_atual'] = self._get_estatisticas_periodo(
            parcelas_qs, primeiro_dia_mes, ultimo_dia_mes
        )

        # D32: vencido atualizado (principal + multa + juros até hoje), pelo
        # cálculo compartilhado com a listagem, o portal e a carteira.
        # A seleção é a mesma da listagem, do portal e do relatório (D32).
        from .services.valor_atualizado import (
            ValorAtualizado, parcelas_para_calculo, parcelas_vencidas_em_aberto,
            valor_atualizado_parcela,
        )
        venc_carteira = ValorAtualizado(data_referencia=hoje)
        venc_competencia = ValorAtualizado(data_referencia=hoje)
        vencidas_qs = parcelas_para_calculo(parcelas_vencidas_em_aberto(parcelas_qs, hoje))
        for p in vencidas_qs.iterator(chunk_size=2000):
            v = valor_atualizado_parcela(p, hoje)
            venc_carteira += v
            if primeiro_dia_mes <= p.data_vencimento <= ultimo_dia_mes:
                venc_competencia += v
        context['vencido_atualizado'] = venc_carteira
        context['vencido_competencia_atualizado'] = venc_competencia

        # Competência anterior
        context['parcelas_mes_passado'] = self._get_estatisticas_periodo(
            parcelas_qs, primeiro_dia_mes_passado, ultimo_dia_mes_passado
        )
        context['periodos'] = {
            'competencia': (primeiro_dia_mes, ultimo_dia_mes),
            'anterior': (primeiro_dia_mes_passado, ultimo_dia_mes_passado),
            'seis_meses': (seis_meses_atras, hoje),
            'ano': (primeiro_dia_ano, hoje),
        }

        # Parcelas últimos 6 meses
        context['parcelas_6_meses'] = self._get_estatisticas_periodo(
            parcelas_qs, seis_meses_atras, hoje
        )

        # Parcelas do ano
        context['parcelas_ano'] = self._get_estatisticas_periodo(
            parcelas_qs, primeiro_dia_ano, hoje
        )

        # F3-02: MoM variação — % de valor_recebido e pagas vs mês anterior
        rec_atual = context['parcelas_mes_atual']['valor_recebido']
        rec_passado = context['parcelas_mes_passado']['valor_recebido']
        pag_atual = context['parcelas_mes_atual']['pagas']
        pag_passado = context['parcelas_mes_passado']['pagas']

        def _mom_pct(atual, anterior):
            if not anterior:
                return None
            delta = float(atual - anterior) / float(anterior) * 100
            return round(delta, 1)

        context['mom_recebido'] = _mom_pct(rec_atual, rec_passado)
        context['mom_pagas'] = _mom_pct(pag_atual, pag_passado)

        # Top 10 contratos com mais atraso
        # D32: pelo total atualizado, com a mesma seleção e cálculo dos cards.
        context['contratos_mais_atraso'] = self._get_contratos_mais_atraso(
            parcelas_qs, hoje, limite=10
        )

        # D-04: Parcelas vencendo esta semana
        fim_semana = hoje + timedelta(days=7)
        context['parcelas_semana'] = (
            parcelas_qs.filter(
                pago=False,
                data_vencimento__gte=hoje,
                data_vencimento__lte=fim_semana,
                tipo_parcela=TipoParcela.NORMAL,
            )
            .select_related('contrato__comprador', 'contrato__imovel')
            .order_by('data_vencimento')[:20]
        )

        # G-05: Top 5 contratos com maior saldo devedor estimado (soma valor_atual parcelas NORMAL não pagas)
        context['top5_saldo_devedor'] = (
            contratos_qs.filter(status=StatusContrato.ATIVO)
            .annotate(
                saldo_est=Sum(
                    'parcelas__valor_atual',
                    filter=Q(parcelas__pago=False, parcelas__tipo_parcela=TipoParcela.NORMAL)
                )
            )
            .filter(saldo_est__isnull=False)
            .select_related('comprador', 'imovel')
            .order_by('-saldo_est')[:5]
        )

        # Imobiliárias e selecionada
        context['imobiliarias'] = imobiliarias
        context['imobiliaria_selecionada'] = imobiliaria_selecionada

        # HU-18 (revisão de UX): filtros, data do cálculo e indicadores com
        # fórmula, data de corte e link para as parcelas de origem.
        context['competencia'] = {
            'mes': mes_comp, 'ano': ano_comp,
            'texto': f'{mes_comp:02d}/{ano_comp}',
            'inicio': primeiro_dia_mes, 'fim': ultimo_dia_mes,
        }
        context['meses_opcoes'] = [(m, f'{m:02d}') for m in range(1, 13)]
        context['anos_opcoes'] = list(range(hoje.year - 5, hoje.year + 3))
        context['calculado_em'] = timezone.localtime()
        context['indicadores'] = self._indicadores(
            context, imobiliaria_selecionada, hoje, primeiro_dia_mes, ultimo_dia_mes)

        return context

    def _indicadores(self, ctx, imobiliaria, hoje, inicio, fim):
        """
        HU-18: valores financeiros com a mesma base das listas de detalhe.

        Cada link abre a lista de parcelas com os mesmos filtros (imobiliária,
        situação e período de vencimento) e leva `voltar` com o endereço deste
        painel, para retornar à mesma imobiliária e competência. Nos cards de
        vencido o valor é o atualizado (D32: principal + multa + juros na data
        de hoje), o mesmo total que a lista mostra; nos demais, a soma do valor
        atual das parcelas.
        """
        from urllib.parse import urlencode
        from django.urls import reverse

        base = reverse('financeiro:listar_parcelas')
        voltar = self.request.get_full_path()

        def link(**filtros):
            params = {k: v for k, v in filtros.items() if v}
            if imobiliaria:
                params['imobiliaria'] = imobiliaria.pk
            params['voltar'] = voltar
            return f'{base}?{urlencode(params)}'

        periodo = {'data_inicio': inicio.isoformat(), 'data_fim': fim.isoformat()}
        comp = ctx['parcelas_mes_atual']
        comp_txt = ctx['competencia']['texto']
        hoje_txt = hoje.strftime('%d/%m/%Y')
        return [
            {
                # D32: valor atualizado, com a composição visível no card.
                'chave': 'vencido_carteira', 'tom': 'danger',
                'titulo': 'Vencido em aberto (carteira)',
                'valor': ctx['vencido_atualizado'].total,
                'composicao': ctx['vencido_atualizado'],
                'detalhe': f"{ctx['parcelas_vencidas']} parcela(s) vencida(s) sem pagamento",
                'corte': f'Vencimento antes de {hoje_txt}',
                'formula': 'Valor atualizado: principal em aberto das parcelas não pagas '
                           f'com vencimento antes de hoje, mais multa e juros até {hoje_txt}.'
                           + _TEXTO_SELECAO_D32,
                'link': link(status='vencidas'),
            },
            {
                'chave': 'vencido_competencia', 'tom': 'danger',
                'titulo': f'Vencido da competência {comp_txt}',
                'valor': ctx['vencido_competencia_atualizado'].total,
                'composicao': ctx['vencido_competencia_atualizado'],
                'detalhe': f"{comp['vencidas']} parcela(s) vencida(s) sem pagamento",
                'corte': f'Vencimento de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y} e antes de {hoje_txt}',
                'formula': 'Valor atualizado: principal em aberto das parcelas não pagas '
                           'da competência já vencidas, mais multa e juros até '
                           f'{hoje_txt}.' + _TEXTO_SELECAO_D32,
                'link': link(status='vencidas', **periodo),
            },
            {
                'chave': 'esperado_competencia', 'tom': 'primary',
                'titulo': f'Previsto na competência {comp_txt}',
                'valor': comp['valor_esperado'],
                'detalhe': f"{comp['total']} parcela(s), {comp['pagas']} paga(s)",
                'corte': f'Vencimento de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}',
                'formula': 'Soma do valor atual de todas as parcelas com vencimento '
                           'na competência, pagas ou não.',
                'link': link(**periodo),
            },
            {
                'chave': 'recebido_competencia', 'tom': 'success',
                'titulo': f'Recebido dos títulos de {comp_txt}',
                'valor': comp['valor_recebido'],
                'detalhe': f"{comp['pagas']} parcela(s) paga(s)",
                'corte': f'Vencimento de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}, pagamentos até {hoje_txt}',
                'formula': 'Soma do valor pago das parcelas da competência já pagas. '
                           'Não é o recebido no mês: um título de outra competência pago '
                           'neste mês fica de fora.',
                'link': link(status='pagas', **periodo),
            },
            {
                'chave': 'saldo_carteira', 'tom': 'warning',
                'titulo': 'Em aberto (carteira)',
                'valor': ctx['valor_a_receber'],
                'detalhe': f"{ctx['parcelas_pendentes']} parcela(s) sem pagamento",
                'corte': f'Situação em {hoje_txt}',
                'formula': 'Soma do valor atual de todas as parcelas não pagas, '
                           'vencidas ou a vencer.' + _TEXTO_SELECAO_D32,
                'link': link(status='pendentes'),
            },
        ]

    def _get_estatisticas_periodo(self, parcelas_qs, data_inicio, data_fim):
        """Retorna estatísticas de parcelas em um período — 1 aggregate em vez de 6 queries"""
        from .services.valor_atualizado import q_saldo_em_aberto, q_vencidas_em_aberto
        hoje = timezone.localdate()
        resultado = parcelas_qs.filter(
            data_vencimento__gte=data_inicio,
            data_vencimento__lte=data_fim,
        ).aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
            # D32: em aberto e vencidas pela seleção compartilhada.
            pendentes=Count('id', filter=q_saldo_em_aberto()),
            vencidas=Count('id', filter=q_vencidas_em_aberto(hoje)),
            valor_esperado=Sum('valor_atual'),
            valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
            valor_vencido=Sum('valor_atual', filter=q_vencidas_em_aberto(hoje)),
        )
        return {
            'total': resultado['total'],
            'pagas': resultado['pagas'],
            'pendentes': resultado['pendentes'],
            'vencidas': resultado['vencidas'],
            'valor_esperado': resultado['valor_esperado'] or Decimal('0.00'),
            'valor_recebido': resultado['valor_recebido'] or Decimal('0.00'),
            'valor_vencido': resultado['valor_vencido'] or Decimal('0.00'),
        }

    def _get_contratos_mais_atraso(self, parcelas_qs, hoje, limite=10):
        """
        Contratos com maior atraso (D32): total atualizado das parcelas
        vencidas (principal + multa + juros em `hoje`), pela seleção e pelo
        cálculo compartilhados (`services.valor_atualizado`).
        """
        from .services.valor_atualizado import contratos_com_maior_atraso
        return contratos_com_maior_atraso(parcelas_qs, hoje, limite=limite)


@login_required
def api_dashboard_dados(request):
    """API para retornar dados do dashboard em JSON (para gráficos)"""
    from .services.valor_atualizado import q_saldo_em_aberto, q_vencidas_em_aberto
    hoje = timezone.localdate()  # D32: data local, a mesma das outras telas

    # Filtro por imobiliária
    imobiliaria_id = request.GET.get('imobiliaria') or ''

    # HU-18: escopo do usuário (None = staff/superuser, sem restrição)
    imob_ids = _imob_ids_restritos(request.user)
    escopo_cache = 'todas' if imob_ids is None else (','.join(map(str, sorted(imob_ids))) or 'nenhuma')

    # Cache por data + escopo + imobiliária (5 minutos) — evita múltiplas queries pesadas
    cache_key = f'dashboard:dados:{hoje.isoformat()}:{escopo_cache}:{imobiliaria_id}'
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse(cached)

    parcelas_qs = Parcela.objects.all()
    contratos_qs = Contrato.objects.all()
    if imob_ids is not None:
        parcelas_qs = parcelas_qs.filter(contrato__imobiliaria_id__in=imob_ids)
        contratos_qs = contratos_qs.filter(imobiliaria_id__in=imob_ids)

    if imobiliaria_id:
        parcelas_qs = parcelas_qs.filter(contrato__imobiliaria_id=imobiliaria_id)
        contratos_qs = contratos_qs.filter(imobiliaria_id=imobiliaria_id)

    # Dados para gráficos de pizza — 2 aggregates em vez de 7 queries
    p_counts = parcelas_qs.aggregate(
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=q_saldo_em_aberto() & Q(data_vencimento__gte=hoje)),
        vencidas=Count('id', filter=q_vencidas_em_aberto(hoje)),
    )
    status_parcelas = {
        'labels': ['Pagas', 'Pendentes', 'Vencidas'],
        'data': [p_counts['pagas'], p_counts['pendentes'], p_counts['vencidas']],
        'colors': ['#047857', '#ffc107', '#B42318'],
    }

    c_counts = contratos_qs.aggregate(
        ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
        quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
        cancelados=Count('id', filter=Q(status=StatusContrato.CANCELADO)),
        suspensos=Count('id', filter=Q(status=StatusContrato.SUSPENSO)),
    )
    status_contratos = {
        'labels': ['Ativos', 'Quitados', 'Cancelados', 'Suspensos'],
        'data': [c_counts['ativos'], c_counts['quitados'], c_counts['cancelados'], c_counts['suspensos']],
        'colors': ['#1D4ED8', '#047857', '#B42318', '#5F6C88'],
    }

    # Dados para gráfico de barras - Recebimentos por mês (últimos 12 meses)
    # 1 query com TruncMonth em vez de 2 queries × 12 meses
    meses = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
    inicio_12m = (hoje - relativedelta(months=11)).replace(day=1)
    receb_por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(
            data_vencimento__gte=inicio_12m,
            data_vencimento__lte=hoje,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            recebido=Sum('valor_pago', filter=Q(pago=True)),
            esperado=Sum('valor_atual'),
        ).order_by('mes')
    }

    recebimentos_mensais = {'labels': [], 'recebido': [], 'esperado': []}
    for i in range(11, -1, -1):
        data = hoje - relativedelta(months=i)
        chave = data.replace(day=1)
        row = receb_por_mes.get(chave, {})
        recebimentos_mensais['labels'].append(f"{meses[data.month-1]}/{data.year % 100}")
        recebimentos_mensais['recebido'].append(float(row.get('recebido') or 0))
        recebimentos_mensais['esperado'].append(float(row.get('esperado') or 0))

    # Dados para gráfico de linha - Inadimplência por mês
    # 1 query com TruncMonth em vez de 1 query × 12 meses
    inad_por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(
            q_vencidas_em_aberto(hoje),
            data_vencimento__gte=inicio_12m,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            total=Sum('valor_atual'),
            quantidade=Count('id'),
        ).order_by('mes')
    }

    inadimplencia_mensal = {'labels': [], 'valores': [], 'quantidades': []}
    for i in range(11, -1, -1):
        data = hoje - relativedelta(months=i)
        chave = data.replace(day=1)
        row = inad_por_mes.get(chave, {})
        inadimplencia_mensal['labels'].append(f"{meses[data.month-1]}/{data.year % 100}")
        inadimplencia_mensal['valores'].append(float(row.get('total') or 0))
        inadimplencia_mensal['quantidades'].append(row.get('quantidade') or 0)

    # Tabela vencimentos consolidados - próximos 3 meses — 1 query com TruncMonth
    inicio_3m = hoje.replace(day=1)
    fim_3m = (inicio_3m + relativedelta(months=3)) - timedelta(days=1)
    venc_por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(
            q_saldo_em_aberto(),
            data_vencimento__gte=inicio_3m,
            data_vencimento__lte=fim_3m,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            total_valor=Sum('valor_atual'),
            quantidade=Count('id'),
        ).order_by('mes')
    }
    vencimentos_proximos = []
    for i in range(3):
        data = hoje + relativedelta(months=i)
        chave = data.replace(day=1)
        row = venc_por_mes.get(chave, {})
        vencimentos_proximos.append({
            'mes': f"{meses[data.month - 1]}/{data.year}",
            'quantidade': row.get('quantidade') or 0,
            'valor_total': float(row.get('total_valor') or 0),
        })

    # G-02: Inadimplência por faixa de atraso — 1 aggregate em vez de 4 queries
    faixas_agg = parcelas_qs.filter(q_vencidas_em_aberto(hoje)).aggregate(
        f30=Count('id', filter=Q(data_vencimento__gte=hoje - timedelta(days=30))),
        f60=Count('id', filter=Q(
            data_vencimento__gte=hoje - timedelta(days=60),
            data_vencimento__lt=hoje - timedelta(days=30),
        )),
        f90=Count('id', filter=Q(
            data_vencimento__gte=hoje - timedelta(days=90),
            data_vencimento__lt=hoje - timedelta(days=60),
        )),
        f90plus=Count('id', filter=Q(data_vencimento__lt=hoje - timedelta(days=90))),
    )
    inadimplencia_faixas = {
        'labels': ['1–30 dias', '31–60 dias', '61–90 dias', '90+ dias'],
        'data': [faixas_agg['f30'], faixas_agg['f60'], faixas_agg['f90'], faixas_agg['f90plus']],
        'colors': ['#ffc107', '#fd7e14', '#B42318', '#6f1212'],
    }

    # G-03: Fluxo de caixa previsto vs. realizado — 1 query com TruncMonth (12 queries → 1)
    inicio_fluxo = (hoje - relativedelta(months=5)).replace(day=1)
    fim_fluxo = (hoje + relativedelta(months=6, day=1)) - timedelta(days=1)
    fluxo_por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(
            data_vencimento__gte=inicio_fluxo,
            data_vencimento__lte=fim_fluxo,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            previsto=Sum('valor_atual'),
            realizado=Sum('valor_pago', filter=Q(pago=True)),
        ).order_by('mes')
    }
    fluxo_caixa = {'labels': [], 'realizado': [], 'previsto': [], 'is_future': []}
    for i in range(-5, 7):
        ref = hoje + relativedelta(months=i)
        chave = ref.replace(day=1)
        row = fluxo_por_mes.get(chave, {})
        fluxo_caixa['labels'].append(f"{meses[ref.month - 1]}/{ref.year % 100}")
        fluxo_caixa['previsto'].append(float(row.get('previsto') or 0))
        fluxo_caixa['realizado'].append(float(row.get('realizado') or 0) if i <= 0 else None)
        fluxo_caixa['is_future'].append(i > 0)

    data = {
        'status_parcelas': status_parcelas,
        'status_contratos': status_contratos,
        'recebimentos_mensais': recebimentos_mensais,
        'inadimplencia_mensal': inadimplencia_mensal,
        'inadimplencia_faixas': inadimplencia_faixas,
        'vencimentos_proximos': vencimentos_proximos,
        'fluxo_caixa': fluxo_caixa,
    }
    cache.set(cache_key, data, timeout=300)  # 5 minutos
    return JsonResponse(data)


@login_required
def listar_parcelas(request):
    """
    Lista todas as parcelas com filtros avançados.

    Filtros disponíveis:
    - status: pagas, pendentes, vencidas, a_vencer
    - imobiliaria: ID da imobiliária
    - comprador: ID do comprador
    - contrato: número do contrato
    - data_inicio: data de vencimento inicial
    - data_fim: data de vencimento final
    - q: busca textual
    """
    from core.models import Comprador

    _SORT_FIELDS = {
        'vencimento':   'data_vencimento',
        'contrato':     'contrato__numero_contrato',
        'comprador':    'contrato__comprador__nome',
        'numero_parcela': 'numero_parcela',
        'valor_atual':  'valor_atual',
        'status_boleto':'status_boleto',
        'pago':         'pago',
    }
    sort_field = request.GET.get('sort', 'vencimento')
    sort_order = request.GET.get('order', 'desc')
    db_field = _SORT_FIELDS.get(sort_field, 'data_vencimento')
    ordering = db_field if sort_order == 'asc' else f'-{db_field}'

    parcelas = Parcela.objects.select_related(
        'contrato',
        'contrato__comprador',
        'contrato__imovel',
        'contrato__imovel__imobiliaria'
    ).order_by(ordering)

    # Dados para os filtros — HU-18: só o escopo do usuário (staff/superuser veem tudo)
    imobiliarias = _imobs_para_usuario(request.user).order_by('nome')
    # D17: compradores do filtro pelo escopo único (vínculo ou contrato).
    from core.models import compradores_visiveis
    compradores = compradores_visiveis(request.user, Comprador.objects.filter(ativo=True)).order_by('nome')
    contas_bancarias = ContaBancaria.objects.filter(ativo=True).select_related('imobiliaria').order_by('imobiliaria__nome', 'banco')
    imob_ids = _imob_ids_restritos(request.user)
    if imob_ids is not None:
        parcelas = parcelas.filter(contrato__imobiliaria_id__in=imob_ids)
        contas_bancarias = contas_bancarias.filter(imobiliaria_id__in=imob_ids)

    # D32: data de referência única (data local de hoje), a mesma do painel,
    # do portal e da carteira — situação e valor atualizado usam esta data.
    hoje = timezone.localdate()

    # Filtro por Status de Pagamento
    # D32: "pendentes" e "vencidas" são o saldo em aberto — mesma seleção do
    # painel, do portal e do relatório (contrato cancelado fica de fora; o
    # estado do boleto não tira a parcela).
    from .services.valor_atualizado import q_saldo_em_aberto, q_vencidas_em_aberto
    status = request.GET.get('status', '')
    if status == 'pagas':
        parcelas = parcelas.filter(pago=True)
    elif status == 'pendentes':
        parcelas = parcelas.filter(q_saldo_em_aberto())
    elif status == 'vencidas':
        parcelas = parcelas.filter(q_vencidas_em_aberto(hoje))
    elif status == 'a_vencer':
        parcelas = parcelas.filter(q_saldo_em_aberto(), data_vencimento__gte=hoje)

    # Filtro por Status do Boleto
    status_boleto_filtro = request.GET.get('status_boleto', '')
    # Quando vem do menu (?status_boleto=NAO_GERADO sem filtro_manual),
    # aplica regra de negócio: só parcelas a gerar no mês.
    # Quando vem do formulário da tela (filtro_manual=1), comportamento normal.
    from_form = bool(request.GET.get('filtro_manual'))
    if status_boleto_filtro == StatusBoleto.NAO_GERADO and not from_form:
        hoje = timezone.localdate()
        parcela_anterior_gerada = Parcela.objects.filter(
            contrato_id=OuterRef('contrato_id'),
            numero_parcela=OuterRef('_numero_anterior'),
        ).exclude(status_boleto=StatusBoleto.NAO_GERADO)

        parcelas = parcelas.filter(
            status_boleto=StatusBoleto.NAO_GERADO,
            pago=False,
            data_vencimento__year=hoje.year,
            data_vencimento__month=hoje.month,
        ).annotate(
            _numero_anterior=F('numero_parcela') - 1,
            _anterior_gerada=Exists(parcela_anterior_gerada),
        ).filter(
            Q(numero_parcela=1) | Q(_anterior_gerada=True)
        )
    elif status_boleto_filtro:
        parcelas = parcelas.filter(status_boleto=status_boleto_filtro)

    # Filtro por Imobiliária
    imobiliaria_id = request.GET.get('imobiliaria', '')
    if imobiliaria_id:
        # HU-18: mesma base do painel e dos relatórios (imobiliária do contrato)
        parcelas = parcelas.filter(contrato__imobiliaria_id=_int_ou_none(imobiliaria_id))

    # Filtro por Comprador
    comprador_id = request.GET.get('comprador', '')
    if comprador_id:
        parcelas = parcelas.filter(contrato__comprador_id=comprador_id)

    # Filtro por Número do Contrato ou ID
    contrato_param = request.GET.get('contrato', '').strip()
    if contrato_param:
        # Se for número, filtra por ID do contrato
        if contrato_param.isdigit():
            parcelas = parcelas.filter(contrato_id=contrato_param)
        else:
            # Senão, filtra por número do contrato
            parcelas = parcelas.filter(contrato__numero_contrato__icontains=contrato_param)

    # Filtro por Período de Vencimento
    data_inicio = request.GET.get('data_inicio', '')
    data_fim = request.GET.get('data_fim', '')
    if data_inicio:
        parcelas = parcelas.filter(data_vencimento__gte=data_inicio)
    if data_fim:
        parcelas = parcelas.filter(data_vencimento__lte=data_fim)

    # Busca textual (nome do comprador ou identificação do imóvel)
    busca = request.GET.get('q', '').strip()
    if busca:
        parcelas = parcelas.filter(
            Q(contrato__comprador__nome__icontains=busca) |
            Q(contrato__imovel__identificacao__icontains=busca) |
            Q(contrato__numero_contrato__icontains=busca)
        )

    # Estatísticas — 1 aggregate em vez de 3 queries
    parcela_stats = parcelas.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_atual'),
        vencidas=Count('id', filter=q_vencidas_em_aberto(hoje)),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
    )
    total_parcelas = parcela_stats['total']
    valor_total = parcela_stats['valor_total'] or Decimal('0.00')
    parcelas_vencidas_count = parcela_stats['vencidas']
    # HU-18: soma conferível com o painel; `voltar` traz de volta ao painel
    # com a mesma imobiliária e competência (só endereço interno).
    valor_pago_total = parcela_stats['valor_pago'] or Decimal('0.00')
    voltar_painel = _voltar_interno(request, request.GET.get('voltar', ''))

    # D32: valor atualizado das vencidas da lista filtrada (principal + multa
    # + juros em `hoje`), pelo cálculo compartilhado com o painel. Só quando a
    # lista é de vencidas: é o total que o card do painel mostra.
    from .services.valor_atualizado import (
        parcelas_para_calculo, valor_atualizado, valor_atualizado_parcela,
    )
    vencidas_atualizado = None
    if status == 'vencidas':
        vencidas_atualizado = valor_atualizado(
            parcelas_para_calculo(parcelas.order_by()).iterator(chunk_size=2000), hoje)

    # Paginação
    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(parcelas, per_page)
    page_number = request.GET.get('page', 1)
    try:
        page_obj = paginator.get_page(page_number)
    except Exception:
        page_obj = paginator.get_page(1)

    # Juros/multa do dia das vencidas não pagas da página atual — D32: mesmo
    # cálculo (e arredondamento) do painel, do portal e da carteira.
    for p in page_obj:
        if not p.pago and p.data_vencimento < hoje:
            va = valor_atualizado_parcela(p, hoje)
            p.valor_atualizado = va
            p.juros_dinamico = va.juros
            p.multa_dinamico = va.multa
            p.total_com_encargos = va.total
        else:
            p.valor_atualizado = None
            p.juros_dinamico = None
            p.multa_dinamico = None
            p.total_com_encargos = None

    # HU-06: bloqueio por reajuste visível na lista, antes de tentar gerar —
    # ciclo pendente por parcela e, por contrato, quem pode liberar.
    from financeiro.services import bloqueio_reajuste as _br
    _ciclos = _br.ciclos_aplicados_por_contrato({p.contrato_id for p in page_obj if not p.pago})
    _cache_perm = _br.nova_cache(request.user)
    orientacoes_bloqueio = {}
    for p in page_obj:
        p.orientacao_bloqueio = _br.orientacao_parcela(
            request.user, p, _ciclos.get(p.contrato_id, set()), cache=_cache_perm)
        if p.orientacao_bloqueio:
            orientacoes_bloqueio.setdefault(
                (p.contrato_id, p.orientacao_bloqueio['ciclo']), p.orientacao_bloqueio)

    context = {
        'orientacoes_bloqueio': list(orientacoes_bloqueio.values()),
        'parcelas': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'imobiliarias': imobiliarias,
        'compradores': compradores,
        'contas_bancarias': contas_bancarias,
        # Valores atuais dos filtros
        'filtro_status': status,
        'filtro_status_boleto': status_boleto_filtro,
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_comprador': comprador_id,
        'filtro_contrato': contrato_param,
        'filtro_data_inicio': data_inicio,
        'filtro_data_fim': data_fim,
        'filtro_busca': busca,
        # Estatísticas
        'total_parcelas': total_parcelas,
        'valor_total': valor_total,
        'vencidas_atualizado': vencidas_atualizado,
        'parcelas_vencidas_count': parcelas_vencidas_count,
        'valor_pago_total': valor_pago_total,
        'voltar_painel': voltar_painel,
        'sort_field': sort_field,
        'sort_order': sort_order,
    }
    from core.breadcrumbs import bc, bc_dashboard
    context['breadcrumb'] = [
        bc_dashboard(),
        bc('Financeiro'),
        bc('Parcelas'),
    ]
    return render(request, 'financeiro/listar_parcelas.html', context)


@login_required
def detalhe_parcela(request, hid):
    """Exibe detalhes de uma parcela específica"""
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(
        Parcela.objects.select_related(
            'contrato',
            'contrato__imobiliaria',
            'contrato__comprador',
            'contrato__imovel'
        ),
        pk=pk
    )
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    # Atualizar juros e multa se estiver vencida
    if parcela.esta_vencida and not parcela.pago:
        parcela.atualizar_juros_multa()

    # HU-06: expor o bloqueio por reajuste ANTES de qualquer clique — o
    # operador vê o aviso (com link p/ resolução) sem esperar a API de boletos
    bloqueado_reajuste = False
    motivo_bloqueio = ''
    if not parcela.pago and hasattr(parcela.contrato, 'pode_gerar_boleto'):
        _pode, _motivo = parcela.contrato.pode_gerar_boleto(parcela.numero_parcela)
        if not _pode:
            bloqueado_reajuste = True
            motivo_bloqueio = _motivo

    from django.urls import reverse
    from core.breadcrumbs import bc, bc_dashboard
    # HU-04: link para o recibo do último pagamento registrado
    ultimo_pagamento = (parcela.historico_pagamentos.order_by('-data_pagamento', '-pk').first()
                        if parcela.pago else None)

    context = {
        'parcela': parcela,
        'ultimo_pagamento': ultimo_pagamento,
        'bloqueado_reajuste': bloqueado_reajuste,
        'motivo_bloqueio': motivo_bloqueio,
        'voltar_url': _voltar_url(request, reverse('financeiro:listar_parcelas')),
        'breadcrumb': [
            bc_dashboard(),
            bc('Financeiro'),
            bc('Parcelas', 'financeiro:listar_parcelas'),
            bc(f'Parcela {parcela.numero_parcela}/{parcela.contrato.numero_parcelas}'),
        ],
    }
    # HU-03: situação do boleto (gerado, aguardando o banco, registrado, recusado)
    from financeiro.services.situacao_boleto import situacao_boleto
    context['situacao_boleto'] = situacao_boleto(parcela)
    # HU-06: ciclo pendente, quem pode liberar e o que continua disponível
    if bloqueado_reajuste:
        from financeiro.services.bloqueio_reajuste import orientacao_parcela
        context['orientacao_bloqueio'] = orientacao_parcela(request.user, parcela)
    return render(request, 'financeiro/detalhe_parcela.html', context)


@login_required
@require_GET
def api_parcela_quickview(request, hid):
    """F3-01: Retorna HTML parcial para o modal de quick-view da parcela."""
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(
        Parcela.objects.select_related(
            'contrato', 'contrato__imobiliaria', 'contrato__comprador', 'contrato__imovel'
        ),
        pk=pk
    )
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    from notificacoes.models import Notificacao
    notificacoes = (
        Notificacao.objects
        .filter(parcela=parcela)
        .order_by('-data_agendamento')[:5]
    )

    context = {
        'parcela': parcela,
        'notificacoes': notificacoes,
    }
    return render(request, 'financeiro/parcela_quickview_partial.html', context)


@login_required
@require_POST
def notificar_inadimplente(request, hid):
    """
    3.25 — Envia notificação de inadimplência manualmente para o comprador de uma parcela.
    Retorna JSON {sucesso, mensagem/erro}.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if parcela.pago:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela já paga — notificação não aplicável.'}, status=400)

    from datetime import date as _date
    hoje = _date.today()
    if parcela.data_vencimento > hoje:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela ainda não vencida.'}, status=400)

    try:
        from core.tasks import (
            _notificacao_ja_enviada_hoje,
            _registrar_notificacao,
            _enviar_pelo_canal,
        )
        from notificacoes.models import TipoNotificacao

        comprador = parcela.contrato.comprador
        dias_atraso = (hoje - parcela.data_vencimento).days
        imob_nome = getattr(parcela.contrato.imobiliaria, 'nome', 'Gestão de Contratos')

        PREFIXO = '[INADIMPLENCIA-MANUAL]'

        canais_enviados = []

        # Email
        email = getattr(comprador, 'email', None)
        if email:
            if not _notificacao_ja_enviada_hoje(parcela, PREFIXO):
                assunto = (
                    f"{PREFIXO} Parcela {parcela.numero_parcela} em atraso há {dias_atraso} dia(s)"
                )
                mensagem = (
                    f"Olá {comprador.nome},\n\n"
                    f"Verificamos que a parcela {parcela.numero_parcela}/{parcela.contrato.numero_parcelas} "
                    f"do contrato {parcela.contrato.numero_contrato} encontra-se em atraso.\n\n"
                    f"Vencimento: {parcela.data_vencimento.strftime('%d/%m/%Y')} ({dias_atraso} dia(s) em atraso)\n"
                    f"Valor: R$ {parcela.valor_atual:,.2f}\n\n"
                    f"Regularize sua situação para evitar acréscimo de juros e multa.\n\n"
                    f"Atenciosamente,\n{imob_nome}"
                )
                notif = _registrar_notificacao(parcela, TipoNotificacao.EMAIL, email, assunto, mensagem)
                enviado = _enviar_pelo_canal(TipoNotificacao.EMAIL, email, assunto, mensagem)
                if enviado and notif:
                    from notificacoes.models import StatusNotificacao
                    notif.status = StatusNotificacao.ENVIADO
                    notif.save(update_fields=['status'])
                    canais_enviados.append('email')

        # WhatsApp
        celular = getattr(comprador, 'celular', None)
        if celular:
            msg_wa = (
                f"Olá {comprador.nome}! Sua parcela {parcela.numero_parcela} do contrato "
                f"{parcela.contrato.numero_contrato} está {dias_atraso} dia(s) em atraso "
                f"(venc. {parcela.data_vencimento.strftime('%d/%m/%Y')}). "
                f"Valor: R$ {parcela.valor_atual:,.2f}. Entre em contato para regularizar."
            )
            notif_wa = _registrar_notificacao(parcela, TipoNotificacao.WHATSAPP, celular, 'Inadimplência', msg_wa)
            enviado_wa = _enviar_pelo_canal(TipoNotificacao.WHATSAPP, celular, 'Inadimplência', msg_wa)
            if enviado_wa and notif_wa:
                from notificacoes.models import StatusNotificacao
                notif_wa.status = StatusNotificacao.ENVIADO
                notif_wa.save(update_fields=['status'])
                canais_enviados.append('WhatsApp')

        if canais_enviados:
            return JsonResponse({
                'sucesso': True,
                'mensagem': f'Notificação enviada via {", ".join(canais_enviados)}.'
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Nenhum canal de notificação disponível para este comprador (sem e-mail ou celular configurado).'
            }, status=400)

    except Exception as e:
        logger.exception(f'Erro ao notificar inadimplente (parcela {pk}): {e}')
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


def _diferenca_pagamento(valor_pago, total_devido):
    """
    HU-04: diferença entre o valor informado e o total devido, com o texto que
    a tela mostra antes da gravação ("R$ 25,00 abaixo do devido").

    Só informa: o tratamento de pagamento parcial ou de crédito é da HU-29.
    """
    from core.templatetags.format_filters import moeda
    if valor_pago is None:
        return None, ''
    diferenca = valor_pago - total_devido
    if diferenca < 0:
        return diferenca, f'{moeda(-diferenca)} abaixo do devido'
    if diferenca > 0:
        return diferenca, f'{moeda(diferenca)} acima do devido'
    return diferenca, 'Igual ao total devido'


def _parse_decimal_br(valor_str):
    """'1.025,50' / '1025,50' / '1025.50' → Decimal; levanta ValueError se inválido."""
    from decimal import InvalidOperation
    s = (valor_str or '').strip().replace('R$', '').replace(' ', '')
    if ',' in s:
        s = s.replace('.', '').replace(',', '.')
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError('Valor pago inválido.')


FORMAS_PAGAMENTO = [
    ('DINHEIRO', 'Dinheiro'),
    ('PIX', 'PIX'),
    ('TRANSFERENCIA', 'Transferência Bancária'),
    ('BOLETO', 'Boleto'),
    ('CARTAO_CREDITO', 'Cartão de Crédito'),
    ('CARTAO_DEBITO', 'Cartão de Débito'),
    ('CHEQUE', 'Cheque'),
]


@login_required
def registrar_pagamento(request, hid):
    """
    Registra o pagamento de uma parcela.

    HU-04: a composição (valor original, juros, multa, desconto e total devido)
    vem de `Parcela.composicao_pagamento`, a mesma conta usada na gravação; a
    tela a atualiza pelo endpoint `api_calcular_encargos` ao mudar a data. O
    formulário envia o total que o operador viu (`total_previsto`): se o total
    recalculado na gravação for outro, nada é gravado e a tela pede nova
    confirmação com a composição atualizada. Depois de gravar, abre o recibo.
    """
    pk = _hid_to_pk(hid)
    from datetime import datetime

    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if request.method == 'POST' and parcela.pago:
        # HU-04: parcela paga não recebe segundo pagamento (evita histórico duplicado)
        messages.warning(request, f'Parcela {parcela.numero_parcela} já está paga.')
        return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

    hoje = timezone.localdate()
    # Bug 15 (parte): a data padrão nunca é futura. Para parcela a vencer, o
    # padrão é hoje (pagamento antecipado); antes, o vencimento futuro fazia o
    # envio padrão ser recusado como "data futura".
    data_padrao = min(parcela.data_vencimento, hoje)
    composicao = parcela.composicao_pagamento(data_padrao)
    form_dados = {
        'data_pagamento': data_padrao.isoformat(),
        'valor_pago': f"{composicao['total_devido']:.2f}",
        'forma_pagamento': 'DINHEIRO',
        'observacoes': '',
        'total_previsto': f"{composicao['total_devido']:.2f}",
    }
    total_mudou = None

    if request.method == 'POST':
        valor_pago_str = request.POST.get('valor_pago', '0')
        data_pagamento_str = request.POST.get('data_pagamento', '')
        observacoes = request.POST.get('observacoes', '')
        forma_pagamento = request.POST.get('forma_pagamento', 'DINHEIRO')
        total_previsto_str = request.POST.get('total_previsto', '').strip()
        comprovante = request.FILES.get('comprovante')
        # Preserva o que foi preenchido se a tela for reexibida
        form_dados.update({
            'data_pagamento': data_pagamento_str or form_dados['data_pagamento'],
            'valor_pago': valor_pago_str,
            'forma_pagamento': forma_pagamento,
            'observacoes': observacoes,
        })

        try:
            valor_pago = _parse_decimal_br(valor_pago_str)

            if data_pagamento_str:
                data_pagamento = datetime.strptime(data_pagamento_str, '%Y-%m-%d').date()
            else:
                data_pagamento = hoje
            if data_pagamento > hoje:
                # HU-04 RN-01: data de pagamento não pode ser futura
                raise ValueError('A data de pagamento não pode ser futura.')

            composicao = parcela.composicao_pagamento(data_pagamento)
            form_dados['total_previsto'] = f"{composicao['total_devido']:.2f}"

            # HU-04: o total mudou entre a prévia e a gravação → não grava um
            # valor diferente do que o operador viu; pede nova confirmação.
            if total_previsto_str:
                try:
                    total_previsto = _parse_decimal_br(total_previsto_str)
                except ValueError:
                    total_previsto = None
                if total_previsto != composicao['total_devido']:
                    total_mudou = {'antes': total_previsto, 'depois': composicao['total_devido']}

            if total_mudou is None:
                # Parcela + histórico na mesma transação: sem parcela paga sem histórico.
                with transaction.atomic():
                    parcela.registrar_pagamento(
                        valor_pago=valor_pago,
                        data_pagamento=data_pagamento,
                        observacoes=observacoes
                    )

                    # Histórico com a mesma composição mostrada na prévia
                    historico = HistoricoPagamento.objects.create(
                        parcela=parcela,
                        data_pagamento=data_pagamento,
                        valor_pago=valor_pago,
                        valor_parcela=composicao['valor_atual'],
                        valor_juros=composicao['juros'],
                        valor_multa=composicao['multa'],
                        valor_desconto=composicao['desconto'],
                        forma_pagamento=forma_pagamento,
                        observacoes=observacoes,
                        origem_pagamento='MANUAL',
                    )
                    if comprovante:
                        historico.comprovante = comprovante
                        historico.save(update_fields=['comprovante'])

                registrar_auditoria(
                    request, 'PAGAMENTO', 'Parcela', parcela.pk,
                    f'Valor: R${valor_pago}'
                )
                from core.templatetags.format_filters import moeda
                messages.success(
                    request,
                    f'Pagamento de {moeda(valor_pago)} registrado na parcela '
                    f'{parcela.numero_parcela}/{parcela.contrato.numero_parcelas}.'
                )
                return redirect('financeiro:recibo_pagamento',
                                hid=_encode_id(pk), pagamento_hid=_encode_id(historico.pk))
        except Exception as e:
            logger.exception("Erro ao registrar pagamento parcela pk=%s: %s", pk, e)
            messages.error(request, f'Pagamento não registrado: {str(e)}')
            parcela.refresh_from_db()  # descarta o estado em memória da transação desfeita

    try:
        valor_informado = _parse_decimal_br(form_dados['valor_pago'])
    except ValueError:
        valor_informado = None
    diferenca, diferenca_texto = _diferenca_pagamento(valor_informado, composicao['total_devido'])

    context = {
        'parcela': parcela,
        'formas_pagamento': FORMAS_PAGAMENTO,
        'composicao': composicao,
        'form_dados': form_dados,
        'diferenca': diferenca,
        'diferenca_texto': diferenca_texto,
        'valor_informado': valor_informado,
        # valor para o <input type="number"> (ponto decimal, sem localização)
        'valor_input': f'{valor_informado:.2f}' if valor_informado is not None else '',
        'total_mudou': total_mudou,
        'hoje': hoje,
    }
    return render(request, 'financeiro/registrar_pagamento.html', context)


@login_required
def recibo_pagamento(request, hid, pagamento_hid):
    """
    HU-04: recibo de um pagamento registrado, com a composição gravada e o
    saldo do contrato. Página para imprimir ou salvar em PDF pelo navegador.
    """
    from django.http import Http404
    from core.hashids_utils import decode_id
    parcela = get_object_or_404(
        Parcela.objects.select_related('contrato__imobiliaria', 'contrato__comprador', 'contrato__imovel'),
        pk=_hid_to_pk(hid),
    )
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)
    pagamento_pk = decode_id(pagamento_hid)
    if pagamento_pk is None:
        raise Http404
    pagamento = get_object_or_404(HistoricoPagamento, pk=pagamento_pk, parcela=parcela)

    total_devido = (pagamento.valor_parcela + pagamento.valor_juros
                    + pagamento.valor_multa - pagamento.valor_desconto)
    diferenca, diferenca_texto = _diferenca_pagamento(pagamento.valor_pago, total_devido)
    contrato = parcela.contrato
    em_aberto = contrato.parcelas.filter(pago=False)

    from core.breadcrumbs import bc, bc_dashboard
    context = {
        'parcela': parcela,
        'contrato': contrato,
        'pagamento': pagamento,
        'total_devido': total_devido,
        'diferenca': diferenca,
        'diferenca_texto': diferenca_texto,
        'saldo_devedor': contrato.calcular_saldo_devedor(),
        'parcelas_em_aberto': em_aberto.count(),
        'valor_em_aberto': em_aberto.aggregate(t=Sum('valor_atual'))['t'] or Decimal('0.00'),
        'breadcrumb': [
            bc_dashboard(),
            bc('Financeiro'),
            bc('Parcelas', 'financeiro:listar_parcelas'),
            bc(f'Recibo — parcela {parcela.numero_parcela}/{contrato.numero_parcelas}'),
        ],
    }
    return render(request, 'financeiro/recibo_pagamento.html', context)


@login_required
def listar_reajustes(request):
    """Lista os reajustes das imobiliárias do usuário (todos para staff/superuser)."""
    reajustes = Reajuste.objects.select_related('contrato', 'usuario').order_by('-data_reajuste')
    imob_ids = _imob_ids_restritos(request.user)
    if imob_ids is not None:
        reajustes = reajustes.filter(contrato__imobiliaria_id__in=imob_ids)

    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(reajustes, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    from core.breadcrumbs import bc, bc_dashboard
    context = {
        'reajustes': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'breadcrumb': [
            bc_dashboard(),
            bc('Financeiro'),
            bc('Reajustes'),
        ],
    }
    return render(request, 'financeiro/listar_reajustes.html', context)


# =============================================================================
# GESTÃO DE PARCELAS POR IMOBILIÁRIA
# =============================================================================

@login_required
def parcelas_mes_atual(request):
    """
    Lista parcelas que vencem no mês atual, agrupadas por imobiliária.
    """
    hoje = timezone.now().date()
    primeiro_dia_mes = hoje.replace(day=1)

    # Último dia do mês
    if hoje.month == 12:
        ultimo_dia_mes = hoje.replace(day=31)
    else:
        ultimo_dia_mes = hoje.replace(month=hoje.month + 1, day=1) - timedelta(days=1)

    # Filtro por imobiliária — HU-18: só o escopo do usuário
    imobiliaria_id = request.GET.get('imobiliaria', '')
    imobiliarias = _imobs_para_usuario(request.user).order_by('nome')

    # Base queryset
    parcelas = Parcela.objects.select_related(
        'contrato',
        'contrato__comprador',
        'contrato__imovel',
        'contrato__imovel__imobiliaria'
    ).filter(
        data_vencimento__gte=primeiro_dia_mes,
        data_vencimento__lte=ultimo_dia_mes
    ).order_by('data_vencimento', 'contrato__imovel__imobiliaria__nome')
    imob_ids = _imob_ids_restritos(request.user)
    if imob_ids is not None:
        parcelas = parcelas.filter(contrato__imobiliaria_id__in=imob_ids)

    if imobiliaria_id:
        parcelas = parcelas.filter(contrato__imovel__imobiliaria_id=imobiliaria_id)

    # Filtro por status
    status = request.GET.get('status', '')
    if status == 'pagas':
        parcelas = parcelas.filter(pago=True)
    elif status == 'pendentes':
        parcelas = parcelas.filter(pago=False)
    elif status == 'vencidas':
        parcelas = parcelas.filter(pago=False, data_vencimento__lt=hoje)

    # Estatísticas do mês
    stats = parcelas.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_atual'),
        pagas=Count('id', filter=Q(pago=True)),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    # Resumo por imobiliária — 1 GROUP BY query em vez de iterar todas as parcelas
    parcelas_por_imobiliaria_raw = parcelas.values(
        'contrato__imovel__imobiliaria__nome'
    ).annotate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        valor_total=Sum('valor_atual'),
        valor_pago_total=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
    ).order_by('contrato__imovel__imobiliaria__nome')
    parcelas_por_imobiliaria = {
        (row['contrato__imovel__imobiliaria__nome'] or 'Sem Imobiliária'): {
            'total': row['total'],
            'pagas': row['pagas'],
            'pendentes': row['pendentes'],
            'valor_total': row['valor_total'] or Decimal('0.00'),
            'valor_pago': row['valor_pago_total'] or Decimal('0.00'),
            'valor_pendente': row['valor_pendente'] or Decimal('0.00'),
        }
        for row in parcelas_por_imobiliaria_raw
    }

    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(parcelas, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'parcelas': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'imobiliarias': imobiliarias,
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_status': status,
        'mes_atual': hoje.strftime('%B/%Y'),
        'primeiro_dia': primeiro_dia_mes,
        'ultimo_dia': ultimo_dia_mes,
        'stats': stats,
        'parcelas_por_imobiliaria': parcelas_por_imobiliaria,
    }
    return render(request, 'financeiro/parcelas_mes.html', context)


@login_required
def dashboard_imobiliaria(request, imobiliaria_id):
    """
    Dashboard financeiro detalhado para uma imobiliária específica.

    Inclui:
    - Estatísticas gerais de parcelas e contratos
    - Contratos com reajuste pendente
    - Parcelas bloqueadas por reajuste
    - Prestações intermediárias
    - Top 10 compradores com mais atraso
    """
    # Isolamento: só imobiliárias acessíveis ao usuário (as demais respondem 404)
    imobiliaria = get_object_or_404(_imobs_para_usuario(request.user), pk=imobiliaria_id, ativo=True)
    hoje = timezone.now().date()

    # Período do mês atual
    primeiro_dia_mes = hoje.replace(day=1)
    if hoje.month == 12:
        ultimo_dia_mes = hoje.replace(day=31)
    else:
        ultimo_dia_mes = hoje.replace(month=hoje.month + 1, day=1) - timedelta(days=1)

    # Todas as parcelas da imobiliária
    parcelas_imob = Parcela.objects.select_related(
        'contrato',
        'contrato__comprador',
        'contrato__imovel'
    ).filter(
        contrato__imovel__imobiliaria=imobiliaria
    )

    # Estatísticas gerais
    stats_geral = parcelas_imob.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual'),
        valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    # Parcelas do mês atual
    parcelas_mes = parcelas_imob.filter(
        data_vencimento__gte=primeiro_dia_mes,
        data_vencimento__lte=ultimo_dia_mes
    )

    stats_mes = parcelas_mes.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_total=Sum('valor_atual'),
        valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
    )

    # Parcelas vencidas (não pagas e data < hoje)
    parcelas_vencidas = parcelas_imob.filter(
        pago=False,
        data_vencimento__lt=hoje
    ).order_by('data_vencimento')[:20]

    # Próximas parcelas a vencer (próximos 30 dias)
    proximas_parcelas = parcelas_imob.filter(
        pago=False,
        data_vencimento__gte=hoje,
        data_vencimento__lte=hoje + timedelta(days=30)
    ).order_by('data_vencimento')[:20]

    # Contratos da imobiliária
    contratos = Contrato.objects.filter(
        imovel__imobiliaria=imobiliaria
    ).select_related('comprador', 'imovel')

    stats_contratos = contratos.aggregate(
        total=Count('id'),
        ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
        quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
        valor_total=Sum('valor_total'),
    )

    # =========================================================================
    # CONTRATOS COM REAJUSTE PENDENTE
    # =========================================================================
    contratos_reajuste_pendente = []
    contratos_com_boleto_bloqueado = []

    # Pre-fetch active contratos + Reajuste records — 2 queries instead of N×M+N
    _contratos_ativos = list(contratos.filter(status=StatusContrato.ATIVO))
    _reajustes_set = set(
        Reajuste.objects.filter(
            contrato__in=_contratos_ativos,
            aplicado=True,
        ).values_list('contrato_id', 'ciclo')
    )
    _contratos_bloqueio_upd = []

    for contrato in _contratos_ativos:
        bloqueado = _calcular_bloqueio_reajuste(contrato, _reajustes_set, hoje)
        if contrato.bloqueio_boleto_reajuste != bloqueado:
            contrato.bloqueio_boleto_reajuste = bloqueado
            _contratos_bloqueio_upd.append(contrato)
        if bloqueado:
            contratos_com_boleto_bloqueado.append({
                'contrato': contrato,
                'ciclo_atual': 1,
                'ciclo_pendente': None,
                'motivo': '',
            })

        # Verificar reajuste pendente
        if hasattr(contrato, 'data_ultimo_reajuste') and hasattr(contrato, 'prazo_reajuste_meses'):
            data_base = contrato.data_ultimo_reajuste or contrato.data_contrato
            proxima_data_reajuste = data_base + relativedelta(months=contrato.prazo_reajuste_meses)

            if proxima_data_reajuste <= hoje:
                meses_atraso = (hoje.year - proxima_data_reajuste.year) * 12 + (hoje.month - proxima_data_reajuste.month)
                contratos_reajuste_pendente.append({
                    'contrato': contrato,
                    'data_ultimo_reajuste': contrato.data_ultimo_reajuste,
                    'proxima_data_reajuste': proxima_data_reajuste,
                    'meses_atraso': meses_atraso,
                    'tipo_correcao': contrato.get_tipo_correcao_display() if hasattr(contrato, 'get_tipo_correcao_display') else 'N/A',
                })

    if _contratos_bloqueio_upd:
        Contrato.objects.bulk_update(_contratos_bloqueio_upd, ['bloqueio_boleto_reajuste'])

    # Ordenar por meses em atraso
    contratos_reajuste_pendente.sort(key=lambda x: x['meses_atraso'], reverse=True)

    # =========================================================================
    # PRESTAÇÕES INTERMEDIÁRIAS
    # =========================================================================
    from contratos.models import PrestacaoIntermediaria

    intermediarias_pendentes = PrestacaoIntermediaria.objects.filter(
        contrato__imovel__imobiliaria=imobiliaria,
        paga=False
    ).select_related('contrato', 'contrato__comprador').order_by('mes_vencimento')[:10]

    stats_intermediarias = PrestacaoIntermediaria.objects.filter(
        contrato__imovel__imobiliaria=imobiliaria
    ).aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(paga=True)),
        pendentes=Count('id', filter=Q(paga=False)),
        valor_total=Sum('valor'),
        valor_pago=Sum('valor_pago', filter=Q(paga=True)),
        valor_pendente=Sum('valor', filter=Q(paga=False)),
    )

    # Top 10 compradores com mais atraso — D32: mesma seleção e mesmo cálculo
    # do painel (total atualizado das vencidas, na data local de hoje).
    from .services.valor_atualizado import contratos_com_maior_atraso
    compradores_atraso = [
        {
            'comprador': item['contrato'].comprador,
            'contrato': item['contrato'],
            'qtd_parcelas': item['parcelas_atraso'],
            'valor_atraso': item['valor_atraso'],
            'dias_atraso': item['dias_atraso'],
        }
        for item in contratos_com_maior_atraso(parcelas_imob, timezone.localdate(), limite=10)
    ]

    context = {
        'imobiliaria': imobiliaria,
        'stats_geral': stats_geral,
        'stats_mes': stats_mes,
        'stats_contratos': stats_contratos,
        'parcelas_vencidas': parcelas_vencidas,
        'proximas_parcelas': proximas_parcelas,
        'compradores_atraso': compradores_atraso[:10],
        'mes_atual': hoje.strftime('%B/%Y'),
        # Novos campos
        'contratos_reajuste_pendente': contratos_reajuste_pendente[:10],
        'contratos_com_boleto_bloqueado': contratos_com_boleto_bloqueado[:10],
        'total_contratos_bloqueados': len(contratos_com_boleto_bloqueado),
        'total_contratos_reajuste_pendente': len(contratos_reajuste_pendente),
        'intermediarias_pendentes': intermediarias_pendentes,
        'stats_intermediarias': stats_intermediarias,
    }
    return render(request, 'financeiro/dashboard_imobiliaria.html', context)


# =============================================================================
# VIEWS DE BOLETO BANCÁRIO
# =============================================================================

@login_required
@require_POST
def gerar_boleto_parcela(request, hid):
    """
    Gera boleto para uma parcela específica.

    IMPORTANTE: Verifica se a parcela pode ter boleto gerado considerando
    o ciclo de reajuste. Boletos após o 12º mês só podem ser gerados
    após aplicação do reajuste correspondente.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if parcela.pago:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Parcela já está paga'
        }, status=400)

    # =========================================================================
    # VERIFICAÇÃO DE BLOQUEIO POR REAJUSTE
    # =========================================================================
    contrato = parcela.contrato
    force = request.POST.get('force', 'false').lower() == 'true'

    # Só verifica bloqueio se não for forçado (force=true ignora o bloqueio)
    if not force and hasattr(contrato, 'pode_gerar_boleto'):
        pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
        if not pode_gerar:
            return JsonResponse({
                'sucesso': False,
                'erro': f'Boleto bloqueado: {motivo}',
                'bloqueado_reajuste': True,
                'ciclo_atual': getattr(contrato, 'ciclo_reajuste_atual', 1),
                'numero_parcela': parcela.numero_parcela
            }, status=400)

    # Obter conta bancária (pode vir do request ou usar a padrão)
    conta_id = request.POST.get('conta_bancaria_id')
    conta_bancaria = None

    if conta_id:
        # A conta informada precisa ser da imobiliária do contrato (isolamento)
        conta_bancaria = get_object_or_404(
            ContaBancaria, pk=conta_id, ativo=True,
            imobiliaria=parcela.contrato.imobiliaria,
        )
    else:
        # Usar conta principal da imobiliária
        imobiliaria = parcela.contrato.imovel.imobiliaria
        conta_bancaria = imobiliaria.contas_bancarias.filter(
            principal=True, ativo=True
        ).first()

    if not conta_bancaria:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Nenhuma conta bancária configurada'
        }, status=400)

    try:
        resultado = parcela.gerar_boleto(conta_bancaria, force=force)

        if resultado and resultado.get('sucesso'):
            # Atualizar último mês com boleto gerado no contrato
            if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
                if parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                    contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela
                    contrato.save(update_fields=['ultimo_mes_boleto_gerado'])

            # D33: prazo do link (e troca do token na reemissão) é aplicado por
            # Parcela.gerar_boleto, igual para todas as origens.

            registrar_auditoria(
                request, 'BOLETO_GERADO', 'Parcela', parcela.pk,
                f'Nosso número: {parcela.nosso_numero}'
            )
            return JsonResponse({
                'sucesso': True,
                'parcela_id': parcela.id,
                'nosso_numero': resultado.get('nosso_numero', ''),
                'linha_digitavel': resultado.get('linha_digitavel', ''),
                'codigo_barras': resultado.get('codigo_barras', ''),
                'tem_pdf': parcela.boleto_pdf.name if parcela.boleto_pdf else False,
                'token_publico': str(parcela.token_publico),
                'mensagem': 'Boleto gerado com sucesso'
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': resultado.get('erro', 'Erro ao gerar boleto') if resultado else 'Erro desconhecido',
                # HU-03: pedido em processamento no banco — a tela oferece a consulta
                'aguardando_confirmacao': bool(resultado and resultado.get('aguardando_confirmacao')),
            }, status=400)

    except Exception as e:
        logger.exception(f"Erro ao gerar boleto: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_POST
def gerar_boletos_contrato(request, contrato_id):
    """
    Gera boletos para todas as parcelas pendentes de um contrato.

    IMPORTANTE: Verifica o bloqueio por reajuste antes de gerar cada boleto.
    Parcelas de ciclos não reajustados serão marcadas como bloqueadas.
    """
    contrato = get_object_or_404(Contrato.objects.select_related('imobiliaria'), pk=contrato_id)
    verificar_acesso_tenant(request, contrato.imobiliaria)

    # Obter conta bancária
    conta_id = request.POST.get('conta_bancaria_id')
    conta_bancaria = None
    force = request.POST.get('force', 'false').lower() == 'true'

    if conta_id:
        # A conta informada precisa ser da imobiliária do contrato (isolamento)
        conta_bancaria = get_object_or_404(
            ContaBancaria, pk=conta_id, ativo=True, imobiliaria=contrato.imobiliaria,
        )

    try:
        # =====================================================================
        # VERIFICAÇÃO DE BLOQUEIO POR REAJUSTE
        # =====================================================================
        parcelas_pendentes = contrato.parcelas.filter(pago=False).order_by('numero_parcela')

        if not parcelas_pendentes.exists():
            return JsonResponse({
                'sucesso': False,
                'erro': 'Não há parcelas pendentes para gerar boletos'
            }, status=400)

        resultados = []
        gerados = 0
        bloqueados = 0
        erros = 0

        for parcela in parcelas_pendentes:
            # Verificar bloqueio por reajuste
            if not force and hasattr(contrato, 'pode_gerar_boleto'):
                pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
                if not pode_gerar:
                    resultados.append({
                        'parcela_id': parcela.id,
                        'numero_parcela': parcela.numero_parcela,
                        'sucesso': False,
                        'bloqueado_reajuste': True,
                        'erro': motivo
                    })
                    bloqueados += 1
                    continue

            # Verificar se já tem boleto
            if parcela.tem_boleto and not force:
                resultados.append({
                    'parcela_id': parcela.id,
                    'numero_parcela': parcela.numero_parcela,
                    'sucesso': True,
                    'mensagem': 'Boleto já existente'
                })
                continue

            # Gerar boleto
            try:
                resultado = parcela.gerar_boleto(conta_bancaria, force=force)
                if resultado and resultado.get('sucesso'):
                    gerados += 1
                    resultados.append({
                        'parcela_id': parcela.id,
                        'numero_parcela': parcela.numero_parcela,
                        'sucesso': True,
                        'nosso_numero': resultado.get('nosso_numero')
                    })

                    # Atualizar último mês com boleto gerado
                    if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
                        if parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                            contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela
                else:
                    erros += 1
                    resultados.append({
                        'parcela_id': parcela.id,
                        'numero_parcela': parcela.numero_parcela,
                        'sucesso': False,
                        'erro': resultado.get('erro') if resultado else 'Erro desconhecido'
                    })
            except Exception as e:
                logger.exception('Erro ao gerar boleto parcela pk=%s: %s', parcela.id, e)
                erros += 1
                resultados.append({
                    'parcela_id': parcela.id,
                    'numero_parcela': parcela.numero_parcela,
                    'sucesso': False,
                    'erro': str(e)
                })

        # Salvar atualização do último mês com boleto gerado
        if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
            contrato.save(update_fields=['ultimo_mes_boleto_gerado'])

        total = len(resultados)

        return JsonResponse({
            'sucesso': True,
            'total': total,
            'gerados': gerados,
            'bloqueados': bloqueados,
            'erros': erros,
            'resultados': resultados,
            'mensagem': f'{gerados} boletos gerados, {bloqueados} bloqueados por reajuste, {erros} erros'
        })

    except Exception as e:
        logger.exception(f"Erro ao gerar boletos do contrato: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_GET
def download_boleto(request, hid):
    """
    Download do PDF do boleto.
    Regenera automaticamente se o arquivo não existir (storage efêmero no Render).
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if not parcela.boleto_pdf:
        # HU-07: carnê/lote grava o PDF só em boleto_pdf_db (sem arquivo)
        if parcela.boleto_pdf_db:
            filename = f'boleto_{parcela.contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
            response = HttpResponse(bytes(parcela.boleto_pdf_db), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response
        messages.error(request, 'Boleto não disponível para download.')
        return redirect('financeiro:detalhe_parcela', hid=hid)

    # Se o arquivo não existir no disco (storage efêmero do Render), serve do banco de dados
    if not parcela.boleto_pdf.storage.exists(parcela.boleto_pdf.name):
        logger.warning(
            "Arquivo de boleto ausente no storage (%s), buscando do banco de dados...",
            parcela.boleto_pdf.name
        )
        if parcela.boleto_pdf_db:
            filename = f'boleto_{parcela.contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
            response = HttpResponse(bytes(parcela.boleto_pdf_db), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        # Sem cópia em DB: tenta regenerar via BRCobrança (usa Parcela.gerar_boleto para
        # resolver conta_bancaria automaticamente e não exigir parâmetro extra)
        logger.warning("Sem cópia em DB para pk=%s, tentando regenerar...", pk)
        try:
            resultado = parcela.gerar_boleto(force=True, enviar_email=False)
            if resultado and resultado.get('sucesso'):
                parcela.refresh_from_db()
                logger.info("Boleto regenerado com sucesso para parcela pk=%s", pk)
            else:
                logger.error("Falha ao regenerar boleto pk=%s: %s", pk, resultado.get('erro'))
                messages.error(
                    request,
                    'O arquivo do boleto foi perdido. Clique em "Gerar Boleto" para criar um novo.'
                )
                return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))
        except Exception as e:
            logger.exception("Erro ao regenerar boleto pk=%s: %s", pk, e)
            messages.error(request, 'Não foi possível recuperar o boleto. Gere novamente.')
            return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

    try:
        response = FileResponse(
            parcela.boleto_pdf.open('rb'),
            as_attachment=True,
            filename=f'boleto_{parcela.contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
        )
        response['Content-Type'] = 'application/pdf'
        return response
    except Exception as e:
        logger.exception(f"Erro ao fazer download do boleto: {e}")
        messages.error(request, 'Erro ao baixar o boleto.')
        return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))


@login_required
def download_zip_boletos(request, contrato_id):
    """
    Download em ZIP de todos os boletos com PDF de um contrato.
    POST opcionalmente com lista de parcela_ids para filtrar.
    """
    from contratos.models import Contrato
    contrato = get_object_or_404(Contrato.objects.select_related('imobiliaria'), pk=contrato_id)
    verificar_acesso_tenant(request, contrato.imobiliaria)

    # HU-07: o carnê grava o PDF só em boleto_pdf_db — também entra no ZIP.
    parcelas = Parcela.objects.filter(contrato=contrato)
    if request.method == 'POST':
        ids_raw = request.POST.getlist('parcela_ids')
        if ids_raw:
            parcelas = parcelas.filter(id__in=[int(i) for i in ids_raw if i.isdigit()])

    parcelas = [p for p in parcelas.order_by('numero_parcela') if p.boleto_pdf or p.boleto_pdf_db]

    if not parcelas:
        messages.error(request, 'Nenhum boleto disponível para download neste contrato.')
        return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

    # Bug 44: cada arquivo do ZIP é o boleto da própria parcela (não o PDF do
    # lote/carnê inteiro gravado em boleto_pdf_db pela geração em lote).
    from financeiro.services.carne_service import CarneIndisponivel, montar_zip_boletos
    try:
        conteudo, _, _ = montar_zip_boletos(parcelas)
    except CarneIndisponivel as e:
        messages.error(request, str(e))
        return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

    zip_name = f'boletos_{contrato.numero_contrato}.zip'
    response = HttpResponse(conteudo, content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{zip_name}"'
    return response


@login_required
def segunda_via_boleto(request, hid):
    """
    Segunda via de boleto com juros/multa atualizados para hoje.
    GET → página de preview com valores atualizados.
    GET ?download=1 → gera PDF fresco via BRCobrança e retorna download.
    D40: boleto registrado no banco (C6/Sicoob/Inter) não tem 2ª via local —
    o download entrega o PDF do título registrado e o valor de hoje é só
    informativo (o banco cobra a multa e os juros no pagamento).
    """
    pk = _hid_to_pk(hid)
    from financeiro.services.boleto_service import BoletoService

    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)
    contrato = parcela.contrato
    hoje = timezone.localdate()

    if parcela.pago:
        messages.info(request, f'Parcela {parcela.numero_parcela} já foi paga em {parcela.data_pagamento}.')
        return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

    # D32: juros, multa e total pelo cálculo compartilhado (o mesmo do PDF da
    # 2ª via, do painel, do portal e do WhatsApp), na data local de hoje.
    from .services.valor_atualizado import valor_atualizado_parcela
    va = valor_atualizado_parcela(parcela, hoje)
    valor_juros, valor_multa, valor_total = va.juros, va.multa, va.total

    if request.GET.get('download') == '1':
        # Obter conta bancária — a que EMITIU o boleto vem primeiro (a 2ª via
        # precisa do mesmo banco/convênio do título original)
        conta_bancaria = parcela.conta_efetiva()   # RN-11: parcela → contrato
        if not conta_bancaria:
            conta_bancaria = contrato.imobiliaria.contas_bancarias.filter(ativo=True).first()

        if not conta_bancaria:
            messages.error(request, 'Nenhuma conta bancária configurada para esta imobiliária.')
            return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

        from .services.boleto_registrado import boleto_registrado_por_api, pdf_boleto_registrado
        if boleto_registrado_por_api(parcela):
            # D40: boleto registrado no banco — sem 2ª via local; entrega o PDF
            # do próprio título (o banco cobra a multa e os juros registrados).
            pdf = pdf_boleto_registrado(parcela, conta_bancaria) if parcela.tem_boleto else None
            if pdf:
                fname = f'boleto_{contrato.numero_contrato}_{parcela.numero_parcela}.pdf'
                response = HttpResponse(pdf, content_type='application/pdf')
                response['Content-Disposition'] = f'attachment; filename="{fname}"'
                return response
            messages.error(
                request,
                'Não foi possível obter o PDF do boleto registrado no banco. Tente de novo em '
                'alguns minutos ou consulte a situação do título na página da parcela.')
            return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

        servico = BoletoService()
        resultado = servico.gerar_segunda_via(parcela, conta_bancaria, data_referencia=hoje)

        if resultado.get('sucesso') and resultado.get('pdf_content'):
            fname = f'segunda_via_{contrato.numero_contrato}_parcela_{parcela.numero_parcela}.pdf'
            response = HttpResponse(resultado['pdf_content'], content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{fname}"'
            return response
        else:
            messages.error(request, f"Erro ao gerar segunda via: {resultado.get('erro', 'Erro desconhecido')}")
            return redirect('financeiro:detalhe_parcela', hid=_encode_id(pk))

    context = {
        'parcela': parcela,
        'contrato': contrato,
        'hoje': hoje,
        'valor_juros': valor_juros,
        'valor_multa': valor_multa,
        'valor_total': valor_total,
        'dias_atraso': (hoje - parcela.data_vencimento).days if hoje > parcela.data_vencimento else 0,
        'mudancas': _mudancas_segunda_via(parcela, valor_total),
    }
    return render(request, 'financeiro/segunda_via_boleto.html', context)


def _mudancas_segunda_via(parcela, valor_total):
    """
    HU-08: o que a 2ª via muda em relação ao boleto emitido, segundo o que
    `BoletoService.gerar_segunda_via` faz hoje: mesmo nosso número (o mesmo
    título, sem consumir a sequência da conta), mesmo vencimento impresso e
    valor atualizado para hoje. Nada é enviado ao banco: não há substituição
    bancária (decisão funcional pendente), então o boleto anterior continua
    válido enquanto o título não for cancelado ou baixado.
    """
    from .services.boleto_registrado import boleto_registrado_por_api
    valor_anterior = parcela.valor_boleto or parcela.valor_atual
    anterior_valido = parcela.tem_boleto and parcela.status_boleto in (
        StatusBoleto.GERADO, StatusBoleto.REGISTRADO, StatusBoleto.VENCIDO,
    )
    registrado_por_api = boleto_registrado_por_api(parcela)
    return {
        'tem_boleto': parcela.tem_boleto,
        'nosso_numero': parcela.nosso_numero,
        'mesmo_titulo': True,
        'substitui_no_banco': False,
        'muda_vencimento': False,
        'valor_anterior': valor_anterior,
        'valor_novo': valor_total,
        'muda_valor': valor_total != valor_anterior,
        'anterior_valido': anterior_valido,
        'situacao_anterior': parcela.get_status_boleto_display(),
        'registrado_por_api': registrado_por_api,
    }


@login_required
@require_GET
@xframe_options_sameorigin
def visualizar_boleto(request, hid):
    """
    Exibe página com dados do boleto de uma parcela.
    Permite carregamento em iframe do mesmo domínio.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if not parcela.tem_boleto:
        messages.warning(request, 'Boleto ainda não foi gerado para esta parcela.')
        return redirect('financeiro:detalhe_parcela', hid=hid)

    contrato = parcela.contrato
    comprador = contrato.comprador
    imobiliaria = contrato.imobiliaria

    # Calcular valores para hoje
    valores_hoje = parcela.calcular_valores_hoje()

    # Verificar se e popup (sem navbar) - verificando se tem parametro popup ou se nao tem referer
    popup = request.GET.get('popup', 'false').lower() == 'true' or not request.META.get('HTTP_REFERER')

    from django.urls import reverse
    link_publico = request.build_absolute_uri(parcela.get_link_publico())
    context = {
        'parcela': parcela,
        'contrato': contrato,
        'comprador': comprador,
        'imobiliaria': imobiliaria,
        'valores_hoje': valores_hoje,
        'popup': popup,
        'link_publico': link_publico,
        # D33: link vencido não é oferecido para cópia; a tela mostra "Gerar novo link".
        'link_publico_vencido': parcela.link_publico_vencido,
        'voltar_url': _voltar_url(
            request, reverse('financeiro:detalhe_parcela', args=[parcela.pk])
        ),
    }

    return render(request, 'financeiro/visualizar_boleto.html', context)


@login_required
@require_POST
def gerar_novo_link_publico(request, hid):
    """
    D33 — novo link público quando o anterior venceu (2ª via simples).

    Link no prazo é mantido (devolve o mesmo). Parcela paga/cancelada ou
    contrato cancelado não ganham link. Exige acesso à imobiliária da parcela
    (outra imobiliária → 404) e permissão de edição; registra quem pediu.
    """
    from core.models import usuario_pode_editar
    from .services.boleto_publico import ORIGEM_EQUIPE, LinkNaoDisponivel, obter_link_publico

    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(
        Parcela.objects.select_related('contrato__imobiliaria'),
        pk=pk, contrato__imobiliaria__in=_imobs_para_usuario(request.user))
    if not usuario_pode_editar(request.user, parcela.contrato.imobiliaria):
        return JsonResponse({'sucesso': False,
                             'erro': 'Você não tem permissão para gerar links desta imobiliária.'},
                            status=403)
    try:
        r = obter_link_publico(parcela, request, ORIGEM_EQUIPE)
    except LinkNaoDisponivel as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    expira = r['expira_em']
    return JsonResponse({
        'sucesso': True,
        'renovado': r['renovado'],
        'link': request.build_absolute_uri(r['caminho']),
        'token_publico': str(r['parcela'].token_publico),
        'valido_ate': timezone.localtime(expira).strftime('%d/%m/%Y') if expira else '',
    })


@login_required
@require_POST
def cancelar_boleto(request, hid):
    """
    Cancela um boleto.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if parcela.status_boleto in [StatusBoleto.NAO_GERADO, StatusBoleto.CANCELADO]:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Boleto não pode ser cancelado'
        }, status=400)

    if parcela.pago:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Não é possível cancelar boleto de parcela paga'
        }, status=400)

    motivo = request.POST.get('motivo', '')

    try:
        parcela.cancelar_boleto(motivo)
        return JsonResponse({
            'sucesso': True,
            'mensagem': 'Boleto cancelado com sucesso'
        })
    except Exception as e:
        logger.exception(f"Erro ao cancelar boleto: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def api_status_boleto(request, hid):
    """
    Retorna o status do boleto de uma parcela (para atualização via AJAX).

    HU-03: inclui a situação em linguagem do operador (`situacao`: gerado,
    aguardando confirmação do banco, registrado, recusado...). Com `?banco=1`,
    também lê a cobrança no gateway (C6/Sicoob) — só leitura: a consulta não
    grava nada nem emite outro título.
    """
    from financeiro.services.situacao_boleto import consultar_no_banco, situacao_boleto
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    # HU-06 CA-7: o status também informa se a geração está bloqueada e o motivo
    bloqueado = False
    motivo_bloqueio = ''
    if not parcela.pago and hasattr(parcela.contrato, 'pode_gerar_boleto'):
        _pode, _motivo = parcela.contrato.pode_gerar_boleto(parcela.numero_parcela)
        if not _pode:
            bloqueado = True
            motivo_bloqueio = _motivo

    situacao = situacao_boleto(parcela)
    quando = situacao.pop('quando', None)
    situacao['quando'] = timezone.localtime(quando).strftime('%d/%m/%Y %H:%M') if quando else ''
    consulta_banco = consultar_no_banco(parcela) if request.GET.get('banco') == '1' else None

    return JsonResponse({
        'situacao': situacao,
        'consulta_banco': consulta_banco,
        'parcela_id': parcela.id,
        'status': parcela.status_boleto,
        'status_display': parcela.get_status_boleto_display(),
        'tem_boleto': parcela.tem_boleto,
        'nosso_numero': parcela.nosso_numero,
        'linha_digitavel': parcela.linha_digitavel,
        'tem_pdf': bool(parcela.boleto_pdf),
        'data_geracao': parcela.data_geracao_boleto.isoformat() if parcela.data_geracao_boleto else None,
        'bloqueado_reajuste': bloqueado,
        'motivo_bloqueio': motivo_bloqueio,
    })


# =============================================================================
# VIEWS CNAB - ARQUIVOS DE REMESSA E RETORNO
# =============================================================================

@login_required
def listar_arquivos_remessa(request):
    """Lista todos os arquivos de remessa"""
    from .models import ArquivoRemessa
    from .services.cnab_service import CNABService

    imobs = _imobs_para_usuario(request.user)
    arquivos = ArquivoRemessa.objects.select_related(
        'conta_bancaria', 'conta_bancaria__imobiliaria'
    ).filter(
        conta_bancaria__imobiliaria__in=imobs
    ).order_by('-data_geracao')

    # Filtros
    conta_id = request.GET.get('conta')
    status = request.GET.get('status')
    imobiliaria_id = request.GET.get('imobiliaria')

    if conta_id:
        arquivos = arquivos.filter(conta_bancaria_id=conta_id)
    if status:
        arquivos = arquivos.filter(status=status)
    if imobiliaria_id:
        arquivos = arquivos.filter(conta_bancaria__imobiliaria_id=imobiliaria_id)

    contas = ContaBancaria.objects.filter(ativo=True, imobiliaria__in=imobs).select_related('imobiliaria')
    imobiliarias = imobs.order_by('nome')

    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(arquivos, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    # Contador de boletos disponíveis para nova remessa
    boletos_pendentes_count = len(CNABService().obter_boletos_sem_remessa(imobiliaria_ids=_imob_ids_restritos(request.user)))

    context = {
        'arquivos': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'contas_bancarias': contas,
        'imobiliarias': imobiliarias,
        'filtro_conta': conta_id,
        'filtro_status': status,
        'filtro_imobiliaria': imobiliaria_id,
        'boletos_pendentes_count': boletos_pendentes_count,
    }
    return render(request, 'financeiro/cnab/listar_remessas.html', context)


@login_required
def detalhe_arquivo_remessa(request, hid):
    """Exibe detalhes de um arquivo de remessa"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa

    arquivo = get_object_or_404(
        ArquivoRemessa.objects.select_related(
            'conta_bancaria', 'conta_bancaria__imobiliaria'
        ).prefetch_related(
            'itens', 'itens__parcela', 'itens__parcela__contrato',
            'itens__parcela__contrato__comprador'
        ),
        pk=pk
    )
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    context = {
        'arquivo': arquivo,
        'itens': arquivo.itens.all(),
    }
    return render(request, 'financeiro/cnab/detalhe_remessa.html', context)


@login_required
def gerar_arquivo_remessa(request):
    """
    View para gerar novo arquivo de remessa.

    GET: Exibe boletos disponíveis com filtros por escopo
         Escopos: tudo | imobiliaria | contrato | conta
    POST: Gera 1 arquivo de remessa por conta bancária a partir
          das parcelas selecionadas (auto-split por conta).
    """
    from .services.cnab_service import CNABService

    service = CNABService()
    # Revisão de acesso A2: filtros, opções e boletos só das imobiliárias do usuário.
    imobs_usuario = _imobs_para_usuario(request.user)
    imob_ids_escopo = _imob_ids_restritos(request.user)
    imobiliarias = imobs_usuario.order_by('nome')
    contas = ContaBancaria.objects.filter(ativo=True, imobiliaria__in=imobs_usuario).select_related('imobiliaria')
    contratos = _contratos_do_usuario(request.user).filter(
        status=StatusContrato.ATIVO
    ).select_related('comprador', 'imobiliaria').order_by('numero_contrato')

    if request.method == 'POST':
        layout = request.POST.get('layout', 'CNAB_240')
        parcela_ids = [int(x) for x in request.POST.getlist('parcelas') if x.isdigit()]

        if not parcela_ids:
            messages.error(request, 'Selecione pelo menos uma parcela.')
            return redirect('financeiro:gerar_remessa')

        if _parcelas_fora_da_edicao(request.user, parcela_ids):
            logger.warning('Remessa negada: parcela fora do escopo (usuário %s)', request.user.pk)
            messages.error(request, _MSG_SEM_EDICAO)
            return redirect('financeiro:gerar_remessa')

        # Verificar conflito de layout CNAB entre as contas selecionadas
        # e se o layout escolhido é suportado por cada banco na BRCobrança
        from .models import Parcela as _Parcela
        from .services import bancos as _bancos
        contas_selecionadas = (
            _Parcela.objects.filter(pk__in=parcela_ids)
            .select_related('conta_bancaria')
            .values_list('conta_bancaria__banco', flat=True)
            .distinct()
        )
        codigos_banco = [b or '000' for b in contas_selecionadas]

        # 1. Bancos que não suportam o layout escolhido na BRCobrança
        incompativeis = [
            c for c in codigos_banco if not _bancos.suporta_cnab(c, layout)
        ]
        if incompativeis:
            nomes_inc = ', '.join(_bancos.nome(c) for c in incompativeis)
            messages.error(
                request,
                f"{nomes_inc} não suporta {layout.replace('_', ' ')} na BRCobrança. "
                "Altere o layout ou gere os CNAB's separadamente."
            )
            return redirect('financeiro:gerar_remessa')

        # 2. Contas configuradas com layouts diferentes entre si
        layouts_config = (
            _Parcela.objects.filter(pk__in=parcela_ids)
            .values_list('conta_bancaria__layout_cnab', 'conta_bancaria__banco')
            .distinct()
        )
        layouts_por_banco = {}
        for lay, banco in layouts_config:
            layouts_por_banco.setdefault(lay, set()).add(banco or '000')
        if len(layouts_por_banco) > 1:
            partes = []
            for lay, bancos in layouts_por_banco.items():
                nomes = ', '.join(_bancos.nome(b) for b in sorted(bancos))
                partes.append(f"{nomes} ({lay.replace('_', ' ')})")
            messages.error(
                request,
                f"{' e '.join(partes)} não usam o mesmo padrão de CNAB. "
                "Gere os CNAB's separadamente."
            )
            return redirect('financeiro:gerar_remessa')

        # Verificar se há parcelas pagas na seleção — informar ao usuário
        pagas_selecionadas = _Parcela.objects.filter(pk__in=parcela_ids, pago=True).count()
        if pagas_selecionadas:
            messages.warning(
                request,
                f'{pagas_selecionadas} parcela(s) PAGA(S) foram ignoradas — '
                'parcelas pagas não entram em arquivo de remessa.'
            )

        try:
            resultado = service.gerar_remessas_por_escopo(parcela_ids, layout)

            remessas = resultado['remessas_geradas']
            erros = resultado['erros']

            for r in remessas:
                arq = r['arquivo_remessa']
                aviso = f" ({r['aviso']})" if r.get('aviso') else ''
                messages.success(
                    request,
                    f"Remessa #{arq.numero_remessa} — {arq.conta_bancaria}: "
                    f"{r['quantidade_boletos']} boleto(s), "
                    f"R$ {r['valor_total']:,.2f}{aviso}"
                )

            for erro in erros:
                messages.warning(request, erro)

            if not remessas:
                messages.error(request, 'Nenhuma remessa foi gerada.')
                return redirect('financeiro:gerar_remessa')

            # Se gerou apenas 1, vai direto para o detalhe
            if len(remessas) == 1:
                return redirect('financeiro:detalhe_remessa', hid=_encode_id(remessas[0]['arquivo_remessa'].pk))

            return redirect('financeiro:listar_remessas')

        except Exception as e:
            logger.exception(f"Erro ao gerar remessa(s): {e}")
            messages.error(request, f"Erro ao gerar remessa: {str(e)}")
            return redirect('financeiro:gerar_remessa')

    # GET — filtros de escopo
    escopo = request.GET.get('escopo', 'tudo')
    imobiliaria_id = request.GET.get('imobiliaria') or None
    contrato_id = request.GET.get('contrato') or None
    conta_id = request.GET.get('conta') or None

    conta_obj = None
    if conta_id:
        conta_obj = contas.filter(pk=conta_id).first()

    # Parcelas disponíveis (sem remessa)
    boletos_disponiveis = service.obter_boletos_sem_remessa(
        conta_bancaria=conta_obj,
        imobiliaria_id=imobiliaria_id,
        contrato_id=contrato_id,
        imobiliaria_ids=imob_ids_escopo,
    )

    # Parcelas em remessa pendente (já em GERADO, não enviada) — para aviso
    boletos_pendentes = service.obter_boletos_em_remessa_pendente(
        conta_bancaria=conta_obj,
        imobiliaria_id=imobiliaria_id,
        contrato_id=contrato_id,
        imobiliaria_ids=imob_ids_escopo,
    )

    # Agrupar disponíveis por conta_bancaria para exibição
    from collections import defaultdict
    from .services import bancos as _bancos
    import json as _json
    grupos_conta = defaultdict(list)
    for p in boletos_disponiveis:
        grupos_conta[p.conta_bancaria].append(p)

    # Mapa banco_cod → layouts suportados (JSON p/ template JS)
    bancos_cnab_js = {
        cod: list(spec['layouts_cnab'])
        for cod, spec in _bancos.BANCOS_SUPORTADOS.items()
    }

    context = {
        'contas_bancarias': contas,
        'imobiliarias': imobiliarias,
        'contratos': contratos,
        'escopo': escopo,
        'filtro_conta': conta_id,
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_contrato': contrato_id,
        'grupos_conta': dict(grupos_conta),  # {ContaBancaria: [Parcela, ...]}
        'boletos_disponiveis': boletos_disponiveis,
        'boletos_pendentes': boletos_pendentes,
        'total_disponivel': len(boletos_disponiveis),
        'today': timezone.localdate(),
        'bancos_cnab_js': _json.dumps(bancos_cnab_js),
    }
    return render(request, 'financeiro/cnab/gerar_remessa.html', context)


@login_required
@require_POST
def regenerar_arquivo_remessa(request, hid):
    """Regenera um arquivo de remessa existente"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa
    from .services.cnab_service import CNABService

    arquivo = get_object_or_404(ArquivoRemessa.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if not arquivo.pode_reenviar:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Este arquivo nao pode ser regenerado'
        }, status=400)

    try:
        service = CNABService()
        resultado = service.regenerar_remessa(arquivo)

        if resultado.get('sucesso'):
            return JsonResponse({
                'sucesso': True,
                'mensagem': 'Remessa regenerada com sucesso',
                'redirect': f"/financeiro/cnab/remessa/{resultado.get('arquivo_remessa').pk}/"
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': resultado.get('erro')
            }, status=400)

    except Exception as e:
        logger.exception(f"Erro ao regenerar remessa: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_POST
def marcar_remessa_enviada(request, hid):
    """Marca um arquivo de remessa como enviado ao banco"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa

    from .models import StatusArquivoRemessa
    arquivo = get_object_or_404(ArquivoRemessa.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if arquivo.status != StatusArquivoRemessa.GERADO:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Apenas arquivos com status GERADO podem ser marcados como enviados'
        }, status=400)

    arquivo.marcar_enviado(usuario=request.user)
    # HU-23: o "enviado" é uma marcação manual do operador — fica auditada.
    conta = arquivo.conta_bancaria
    registrar_auditoria(
        request, 'REMESSA_ENVIADA', 'ArquivoRemessa', arquivo.pk,
        f'Arquivo {arquivo.nome_arquivo} (remessa {arquivo.numero_remessa}, '
        f'{arquivo.quantidade_boletos} boleto(s)) marcado como enviado ao banco '
        f'{conta.banco_nome}, conta {conta.agencia}/{conta.conta}.',
        dados={
            'imobiliaria_id': conta.imobiliaria_id,
            'antes': {'status': 'GERADO'},
            'depois': {'status': arquivo.status},
        },
    )
    return JsonResponse({
        'sucesso': True,
        'mensagem': 'Arquivo marcado como enviado ao banco.',
        'status': arquivo.status,
    })


@login_required
@require_POST
def excluir_arquivo_remessa(request, hid):
    """
    Exclui um arquivo de remessa que ainda não foi enviado ao banco.
    Parcelas associadas retornam automaticamente ao pool de disponíveis para remessa.
    """
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa, StatusArquivoRemessa

    arquivo = get_object_or_404(ArquivoRemessa.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if arquivo.status in [StatusArquivoRemessa.ENVIADO, StatusArquivoRemessa.PROCESSADO]:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Remessa já enviada ao banco não pode ser excluída.'
        }, status=400)

    try:
        from django.db import transaction
        with transaction.atomic():
            # HU-23 RN-14: boletos da remessa excluída voltam ao pool (REGISTRADO → GERADO),
            # exceto os que já estão (item ATIVO) em outra remessa válida.
            # Itens REJEITADO e remessas com ERRO não seguram o boleto (RN-18).
            parcela_ids = list(arquivo.itens.values_list('parcela_id', flat=True))
            arquivo.delete()
            if parcela_ids:
                from .models import ItemRemessa
                em_outra = set(ItemRemessa.objects.filter(
                    parcela_id__in=parcela_ids,
                    status=ItemRemessa.Status.ATIVO,
                    arquivo_remessa__status__in=[
                        StatusArquivoRemessa.GERADO,
                        StatusArquivoRemessa.ENVIADO,
                        StatusArquivoRemessa.PROCESSADO,
                    ],
                ).values_list('parcela_id', flat=True))
                Parcela.objects.filter(
                    pk__in=[i for i in parcela_ids if i not in em_outra],
                    status_boleto=StatusBoleto.REGISTRADO, pago=False,
                    cobranca_id='',
                ).update(status_boleto=StatusBoleto.GERADO)
        return JsonResponse({'sucesso': True, 'mensagem': 'Remessa excluída com sucesso.'})
    except Exception as e:
        logger.exception("Erro ao excluir remessa pk=%s: %s", pk, e)
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
def download_arquivo_remessa(request, hid):
    """Download do arquivo de remessa"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa

    arquivo = get_object_or_404(ArquivoRemessa.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if not arquivo.arquivo:
        messages.error(request, 'Arquivo nao disponivel para download.')
        return redirect('financeiro:detalhe_remessa', hid=_encode_id(pk))

    try:
        # HU-23: registra o 1º download (habilita o estado BAIXADO)
        arquivo.registrar_download()
        response = FileResponse(
            arquivo.arquivo.open('rb'),
            as_attachment=True,
            filename=arquivo.nome_arquivo
        )
        response['Content-Type'] = 'text/plain'
        return response
    except Exception as e:
        logger.exception(f"Erro ao fazer download da remessa: {e}")
        messages.error(request, 'Erro ao baixar o arquivo.')
        return redirect('financeiro:detalhe_remessa', hid=_encode_id(pk))


# =============================================================================
# HU-23 — PAINEL DE REMESSA MENSAL (FLUXO DA CONTADORA)
# =============================================================================

@login_required
def remessa_painel(request):
    """
    HU-23: wizard simplificado de envio de remessa.

    Exibe Resumo Executivo (KPIs), boletos elegíveis agrupados por conta
    bancária (1 arquivo = 1 conta) e o histórico recente de arquivos gerados.
    """
    from collections import defaultdict
    from datetime import date
    from .models import ArquivoRemessa, StatusArquivoRemessa
    from .services.cnab_service import CNABService

    imobs = _imobs_para_usuario(request.user)
    service = CNABService()
    hoje = date.today()

    # Filtros opcionais (competência + imobiliária). Sem mês/ano a lista mostra
    # todos os boletos pendentes de remessa (inclusive os adiantados); mês/ano
    # inválidos mostram erro e nenhuma lista — nunca "sem filtro" (D06).
    from .services.geracao_boletos_service import (
        CompetenciaInvalida, resolver_competencia,
    )
    imobiliaria_id = request.GET.get('imobiliaria') or None
    mes = request.GET.get('mes') or None
    ano = request.GET.get('ano') or None
    try:
        # Competência do aviso de conclusão: a filtrada, ou a atual.
        mes_comp, ano_comp = resolver_competencia(mes, ano, hoje=hoje)
        if mes or ano:
            mes, ano = mes_comp, ano_comp
    except CompetenciaInvalida as e:
        ctx = _competencia_erro_ctx(request, imobs, e)
        ctx.update({'grupos': [], 'arquivos_recentes': [], 'hoje': hoje})
        return render(request, 'financeiro/cnab/remessa_painel.html', ctx)

    elegiveis = service.obter_boletos_elegiveis_painel(
        imobiliarias=imobs,
        imobiliaria_id=imobiliaria_id,
        mes=mes,
        ano=ano,
        hoje=hoje,
    )

    # Boletos GERADO cortados da remessa por vencimento no passado (RN-01).
    # Sem esta contagem o corte é silencioso: o operador gera N boletos no
    # Passo 1, chega aqui e vê zero sem nenhuma explicação.
    _ids_imobs = set(imobs.values_list('id', flat=True))
    boletos_vencidos_fora = 0
    for p in service.obter_boletos_sem_remessa(imobiliaria_id=imobiliaria_id):
        cb = p.conta_bancaria
        if not cb or cb.imobiliaria_id not in _ids_imobs:
            continue
        if not getattr(cb, 'cobranca_registrada', True):
            continue
        if p.data_vencimento >= hoje:
            continue  # elegível — já contado
        if mes and ano and not (
            p.data_vencimento.month == int(mes) and p.data_vencimento.year == int(ano)
        ):
            continue
        boletos_vencidos_fora += 1

    # Agrupar por conta bancária (invariante: 1 arquivo = 1 conta)
    grupos_map = defaultdict(list)
    for p in elegiveis:
        grupos_map[p.conta_bancaria].append(p)

    grupos = []
    valor_total_geral = Decimal('0.00')
    vencendo_hoje = 0
    for conta, ps in grupos_map.items():
        valor = sum(((x.valor_boleto or x.valor_atual) for x in ps), Decimal('0.00'))
        venc_hoje_grp = sum(1 for x in ps if x.data_vencimento == hoje)
        # RN-15: boletos cujo vencimento está a menos de 1 dia útil
        venc_proximo_grp = sum(
            1 for x in ps if service._dias_uteis_ate(hoje, x.data_vencimento) < 1
        )
        valor_total_geral += valor
        vencendo_hoje += venc_hoje_grp
        grupos.append({
            'conta': conta,
            'imobiliaria': conta.imobiliaria,
            'banco': conta.banco,
            'banco_nome': conta.banco_nome,
            'layout': conta.layout_cnab,
            'quantidade': len(ps),
            'valor_total': valor,
            'vencendo_hoje': venc_hoje_grp,
            'vencimento_proximo': venc_proximo_grp,
        })
    grupos.sort(key=lambda g: (g['imobiliaria'].nome, g['banco_nome']))

    # P2: contas de imobiliária só de leitura ficam em cinza e fora do "Gerar todos"
    # (o servidor as deixa de fora no escopo "todos" e recusa o alvo direto).
    _so_leitura = _imob_ids_so_leitura(request.user, imobs)
    for g in grupos:
        g['somente_leitura'] = g['imobiliaria'].pk in _so_leitura
    grupos_gravaveis = [g for g in grupos if not g['somente_leitura']]
    fora_da_edicao = _resumo_fora(
        [(g['imobiliaria'].nome, g['quantidade'], g['valor_total']) for g in grupos if g['somente_leitura']])

    # CT-21 / RN-15: validação determinística pré-geração (resumo p/ banner)
    validacao = service.validar_boletos_para_remessa(elegiveis, hoje=hoje)

    # KPIs do Resumo Executivo (envios no mês corrente, no filtro de imobiliária)
    enviadas_qs = ArquivoRemessa.objects.filter(
        conta_bancaria__imobiliaria__in=imobs,
        status__in=[StatusArquivoRemessa.ENVIADO, StatusArquivoRemessa.PROCESSADO],
        data_envio__year=hoje.year,
        data_envio__month=hoje.month,
    )
    if imobiliaria_id:
        enviadas_qs = enviadas_qs.filter(conta_bancaria__imobiliaria_id=imobiliaria_id)
    remessas_enviadas_mes = enviadas_qs.count()

    # CT-07: banner de conclusão da competência (filtrada ou atual) no filtro
    # de imobiliária — nada pendente de remessa, nenhuma remessa gerada e
    # ainda não enviada, e ao menos uma enviada com boletos da competência.
    # Mesma regra de competência do Passo 2 do hub (D08).
    elegiveis_comp = [
        p for p in elegiveis
        if p.data_vencimento.month == mes_comp and p.data_vencimento.year == ano_comp
    ]
    enviadas_comp = _remessas_da_competencia(
        imobs, imobiliaria_id, mes_comp, ano_comp,
        [StatusArquivoRemessa.ENVIADO, StatusArquivoRemessa.PROCESSADO],
    )
    nao_enviadas_comp = _remessas_da_competencia(
        imobs, imobiliaria_id, mes_comp, ano_comp, [StatusArquivoRemessa.GERADO],
    ).count()
    remessas_enviadas_comp = enviadas_comp.count()
    bancos_enviados = (
        ArquivoRemessa.objects.filter(pk__in=enviadas_comp.values('pk'))
        .values_list('conta_bancaria__banco', flat=True).distinct().count()
    )
    mes_concluido = (
        not elegiveis_comp and nao_enviadas_comp == 0 and remessas_enviadas_comp > 0
    )
    from datetime import date as _date
    competencia_aviso = _date(ano_comp, mes_comp, 1)

    # HU-23: situação por conta na competência (pendências agrupadas: a
    # preparar, gerados e não enviados, aguardando resposta, recusados).
    contas_situacao, contas_sem_movimento = _progresso_por_conta(
        imobs, imobiliaria_id, mes_comp, ano_comp, elegiveis_comp,
    )

    # Histórico recente (com a confirmação do banco por arquivo)
    arquivos_recentes = _anotar_confirmacao(ArquivoRemessa.objects.select_related(
        'conta_bancaria', 'conta_bancaria__imobiliaria'
    ).filter(conta_bancaria__imobiliaria__in=imobs)).order_by('-data_geracao')[:10]

    contratos_ativos = Contrato.objects.filter(
        status=StatusContrato.ATIVO, imobiliaria__in=imobs
    ).count()

    # Boleto-API (C6/Sicoob): cobrança registrada concilia por webhook e NÃO
    # entra na remessa CNAB. Contar para informar o usuário (exclusão não é
    # silenciosa — o total visto na geração pode diferir do pendente aqui).
    from .services.cnab_service import PROVIDERS_BOLETO_API
    boleto_api_qs = Parcela.objects.filter(
        status_boleto=StatusBoleto.GERADO,
        pago=False,
        conta_bancaria__provider__in=PROVIDERS_BOLETO_API,
        conta_bancaria__imobiliaria__in=imobs,
    )
    if imobiliaria_id:
        boleto_api_qs = boleto_api_qs.filter(contrato__imobiliaria_id=imobiliaria_id)
    if mes and ano:
        boleto_api_qs = boleto_api_qs.filter(
            data_vencimento__month=int(mes), data_vencimento__year=int(ano)
        )
    boleto_api_count = boleto_api_qs.count()

    context = {
        'grupos': grupos,
        'arquivos_recentes': arquivos_recentes,
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_mes': mes,
        'filtro_ano': ano,
        # KPIs
        'kpi_total_pendente': len(elegiveis),
        'kpi_valor_total': valor_total_geral,
        'kpi_bancos_ativos': len(grupos),
        'kpi_vencendo_hoje': vencendo_hoje,
        'kpi_remessas_enviadas': remessas_enviadas_mes,
        'contratos_ativos': contratos_ativos,
        'hoje': hoje,
        # Validação pré-geração (CT-21 / RN-15)
        'validacao_total': validacao['total_alertas'],
        'validacao_por_tipo': validacao['por_tipo'],
        # Banner de conclusão (CT-07)
        'mes_concluido': mes_concluido,
        'bancos_enviados': bancos_enviados,
        'remessas_enviadas_comp': remessas_enviadas_comp,
        'competencia_aviso': competencia_aviso,
        'contas_situacao': contas_situacao,
        'contas_sem_movimento': contas_sem_movimento,
        # Boleto-API: registrados via gateway, conciliação por webhook (fora do CNAB)
        'boleto_api_count': boleto_api_count,
        # RN-01: gerados com vencimento no passado — fora da remessa (explicar!)
        'boletos_vencidos_fora': boletos_vencidos_fora,
        # P2: permissão mista
        'fora_da_edicao': fora_da_edicao,
        'gerar_arquivos': len(grupos_gravaveis),
        'gerar_boletos': sum(g['quantidade'] for g in grupos_gravaveis),
    }
    return render(request, 'financeiro/cnab/remessa_painel.html', context)


@login_required
@require_POST
def remessa_painel_gerar(request):
    """
    HU-23: geração dirigida por escopo (todos / imobiliaria / conta / boleto).
    Sempre gera 1 arquivo por conta bancária e responde em lista.
    """
    import json as _json
    from .services.cnab_service import CNABService

    try:
        payload = _json.loads(request.body or '{}')
    except (ValueError, TypeError):
        payload = request.POST

    escopo = payload.get('escopo', 'todos')
    imobs = _imobs_para_usuario(request.user)
    service = CNABService()

    resol = service.resolver_parcela_ids_por_escopo(
        escopo=escopo,
        imobiliarias=imobs,
        conta_bancaria_id=payload.get('conta_bancaria_id'),
        imobiliaria_id=payload.get('imobiliaria_id'),
        parcela_id=payload.get('parcela_id'),
        mes=payload.get('mes'),
        ano=payload.get('ano'),
    )
    if resol['erro']:
        return JsonResponse({'sucesso': False, 'erro': resol['erro']}, status=400)

    parcela_ids = resol['parcela_ids']
    # Grupo C: remessa só leva boletos de imobiliárias em que o usuário pode
    # editar. "Todos" fica com as editáveis; um alvo específico fora delas é 403.
    if parcela_ids and _parcelas_fora_da_edicao(request.user, parcela_ids):
        if escopo != 'todos':
            return _negar_edicao_json(request, 'gerar remessa (painel) sem pode_editar')
        parcela_ids = list(Parcela.objects.filter(
            pk__in=parcela_ids, contrato__imobiliaria_id__in=_imob_ids_editaveis(request.user),
        ).values_list('pk', flat=True))
    if not parcela_ids:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Nenhum boleto elegível para o escopo selecionado.'},
            status=400,
        )

    resultado = service.gerar_remessas_por_escopo(
        parcela_ids, layout=None, usuario=request.user, transicionar_registrado=True,
    )

    arquivos = []
    for r in resultado['remessas_geradas']:
        arq = r['arquivo_remessa']
        conta = r['conta_bancaria']
        arquivos.append({
            'arquivo_id': arq.pk,
            'conta_bancaria_id': conta.pk,
            'banco': conta.banco,
            'imobiliaria': conta.imobiliaria.nome,
            'total_boletos': r['quantidade_boletos'],
            'valor_total': str(r['valor_total']),
            'numero_remessa': r['numero_remessa'],
            'download_url': f"/financeiro/cnab/remessa/{_encode_id(arq.pk)}/download/",
        })

    resp = {
        'sucesso': len(arquivos) > 0,
        'arquivos': arquivos,
        'erros': resultado['erros'],
        'total_gerados': len(arquivos),
        'total_falhas': len(resultado['erros']),
    }
    # Quando nada foi gerado, expõe o motivo (singular) para a UI/clients
    if not arquivos and resultado['erros']:
        resp['erro'] = ' | '.join(resultado['erros'])
    if len(arquivos) > 1:
        hids = ','.join(_encode_id(a['arquivo_id']) for a in arquivos)
        resp['download_lote_url'] = f"/financeiro/cnab/remessa/download-lote/?ids={hids}"
    status_code = 200 if arquivos else 400
    return JsonResponse(resp, status=status_code)


@login_required
@require_GET
def api_remessa_validar(request):
    """
    HU-23 (CT-21 / RN-15): validação determinística pré-geração dos boletos
    elegíveis no escopo atual (mesmos filtros do painel). Base da "Sugestão de
    Conciliação". Não gera nada — apenas reporta inconsistências.
    """
    from .services.cnab_service import CNABService

    imobs = _imobs_para_usuario(request.user)
    service = CNABService()
    elegiveis = service.obter_boletos_elegiveis_painel(
        imobiliarias=imobs,
        imobiliaria_id=request.GET.get('imobiliaria') or None,
        mes=request.GET.get('mes') or None,
        ano=request.GET.get('ano') or None,
    )
    resultado = service.validar_boletos_para_remessa(elegiveis)
    return JsonResponse({
        'total_elegiveis': len(elegiveis),
        'total_alertas': resultado['total_alertas'],
        'por_tipo': resultado['por_tipo'],
        'alertas': resultado['alertas'],
    })


@login_required
def remessa_download_lote(request):
    """HU-23: download em lote (ZIP) de vários arquivos de remessa (?ids=hid1,hid2)."""
    import io
    import zipfile
    from core.hashids_utils import decode_id
    from .models import ArquivoRemessa

    pks = []
    for tok in (request.GET.get('ids', '') or '').split(','):
        tok = tok.strip()
        if not tok:
            continue
        pk = decode_id(tok)
        if pk:
            pks.append(pk)

    imobs = _imobs_para_usuario(request.user)
    arquivos = ArquivoRemessa.objects.select_related(
        'conta_bancaria__imobiliaria'
    ).filter(pk__in=pks, conta_bancaria__imobiliaria__in=imobs)

    if not arquivos:
        messages.error(request, 'Nenhum arquivo disponível para download.')
        return redirect('financeiro:remessa_painel')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for arq in arquivos:
            if arq.arquivo:
                zf.writestr(arq.nome_arquivo, arq.arquivo.read())
                arq.registrar_download()
    buf.seek(0)
    response = HttpResponse(buf.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = (
        f'attachment; filename="remessas_{timezone.now():%Y%m%d_%H%M}.zip"'
    )
    return response


@login_required
@require_POST
def remessa_cancelar_envio(request, hid):
    """HU-23 (RN-07): reverte uma remessa ENVIADO → GERADO para correção."""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRemessa

    arquivo = get_object_or_404(
        ArquivoRemessa.objects.select_related('conta_bancaria__imobiliaria'), pk=pk
    )
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if arquivo.cancelar_envio():
        return JsonResponse({'sucesso': True, 'status': 'GERADO'})
    return JsonResponse(
        {'sucesso': False, 'erro': 'Só é possível cancelar o envio de uma remessa ENVIADA.'},
        status=400,
    )


@login_required
def retorno_painel(request):
    """
    HU-23 Passo 5: tela dedicada de Processamento de Retorno Bancário.
    GET /financeiro/retorno/
    KPIs mensais, cards de upload por conta com ENVIADO e histórico de retornos.
    """
    from datetime import date
    from .models import (
        ArquivoRemessa, ArquivoRetorno, StatusArquivoRemessa, ItemRetorno,
    )

    imobs = _imobs_para_usuario(request.user)
    hoje = date.today()

    mes_str = request.GET.get('mes') or None
    ano_str = request.GET.get('ano') or None
    try:
        mes = int(mes_str) if mes_str else hoje.month
        ano = int(ano_str) if ano_str else hoje.year
    except (ValueError, TypeError):
        mes, ano = hoje.month, hoje.year

    imobiliaria_id = request.GET.get('imobiliaria') or None

    retornos_qs = ArquivoRetorno.objects.filter(
        conta_bancaria__imobiliaria__in=imobs,
        data_upload__year=ano,
        data_upload__month=mes,
    )
    if imobiliaria_id:
        retornos_qs = retornos_qs.filter(conta_bancaria__imobiliaria_id=imobiliaria_id)

    # KPIs — mesma contagem da lista, da exportação e dos totais do arquivo
    from .services.retorno_situacao import anotar_contadores, contar_situacoes
    contagem = contar_situacoes(ItemRetorno.objects.filter(arquivo_retorno__in=retornos_qs))
    kpi_total_processados = retornos_qs.count()
    kpi_boletos_liquidados = contagem['PAGAMENTO_RECEBIDO']
    kpi_taxa_sucesso = contagem['percentual_sem_pendencia']
    kpi_valor_total_pago = contagem['valor_recebido']
    kpi_rejeicoes = contagem['RECUSADO']
    kpi_divergencias = contagem['AGUARDANDO_ESCOLHA']
    kpi_pendencias = contagem['pendencias']

    # Contas com remessas ENVIADO (elegíveis para receber retorno)
    contas_enviadas_ids = ArquivoRemessa.objects.filter(
        conta_bancaria__imobiliaria__in=imobs,
        status=StatusArquivoRemessa.ENVIADO,
    ).values_list('conta_bancaria_id', flat=True).distinct()
    if imobiliaria_id:
        contas_enviadas_ids = contas_enviadas_ids.filter(
            conta_bancaria__imobiliaria_id=imobiliaria_id
        )
    contas_com_enviado = ContaBancaria.objects.filter(
        pk__in=contas_enviadas_ids
    ).select_related('imobiliaria').order_by('imobiliaria__nome', 'banco')
    # P2: contas de imobiliária só de leitura: importar em cinza e aviso do que fica de fora
    _so_leitura = _imob_ids_so_leitura(request.user, imobs)
    contas_com_enviado = list(contas_com_enviado)
    fora_da_edicao = _resumo_fora(
        [(c.imobiliaria.nome, 1, Decimal('0.00')) for c in contas_com_enviado if c.imobiliaria_id in _so_leitura])

    # Histórico de retornos
    historico = anotar_contadores(retornos_qs.select_related(
        'conta_bancaria', 'conta_bancaria__imobiliaria', 'processado_por'
    )).order_by('-data_upload')[:30]

    context = {
        'kpi_total_processados': kpi_total_processados,
        'kpi_boletos_liquidados': kpi_boletos_liquidados,
        'kpi_taxa_sucesso': kpi_taxa_sucesso,
        'kpi_valor_total_pago': kpi_valor_total_pago,
        'kpi_rejeicoes': kpi_rejeicoes,
        'kpi_divergencias': kpi_divergencias,
        'kpi_pendencias': kpi_pendencias,
        'kpi_total_registros': contagem['total'],
        'contas_com_enviado': contas_com_enviado,
        'contas_so_leitura': _so_leitura,
        'fora_da_edicao': fora_da_edicao,
        'historico': historico,
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_mes': mes,
        'filtro_ano': ano,
        'hoje': hoje,
    }
    return render(request, 'financeiro/cnab/retorno_painel.html', context)


@login_required
@require_POST
def remessa_painel_retorno_upload(request):
    """
    HU-23 Passo 5: upload + processamento automático de retorno bancário via painel simplificado.
    POST /financeiro/remessa/retorno/upload/
    Cria ArquivoRetorno e processa imediatamente via CNABService.processar_retorno().
    """
    from django.urls import reverse
    from .models import ArquivoRetorno
    from .services.cnab_service import CNABService

    imobs = _imobs_para_usuario(request.user)
    conta_id = request.POST.get('conta_bancaria_id')
    arquivo_upload = request.FILES.get('arquivo')

    if not conta_id or not arquivo_upload:
        return JsonResponse({'erro': 'Conta bancária e arquivo são obrigatórios.'}, status=400)

    conta = get_object_or_404(ContaBancaria, pk=conta_id, imobiliaria__in=imobs)
    if _conta_fora_da_edicao(request.user, conta):
        return _negar_edicao_json(request, 'upload de retorno (painel) sem pode_editar')

    try:
        arquivo_retorno = ArquivoRetorno.objects.create(
            conta_bancaria=conta,
            nome_arquivo=arquivo_upload.name,
        )
        arquivo_retorno.arquivo.save(arquivo_upload.name, arquivo_upload)

        service = CNABService()
        resultado = service.processar_retorno(arquivo_retorno, request.user)

        if not resultado.get('sucesso'):
            return JsonResponse({'erro': resultado.get('erro', 'Erro ao processar retorno.')}, status=400)

        from .services.retorno_situacao import contar_situacoes
        contagem = contar_situacoes(arquivo_retorno.itens.all())

        return JsonResponse({
            'sucesso': True,
            'arquivo_id': arquivo_retorno.pk,
            'total_registros': resultado['total_registros'],
            'registros_processados': resultado['registros_processados'],
            'registros_erro': resultado['registros_erro'],
            'pagamentos_recebidos': contagem['PAGAMENTO_RECEBIDO'],
            'rejeicoes': contagem['RECUSADO'],
            'divergencias': contagem['AGUARDANDO_ESCOLHA'],
            'valor_divergente': contagem['VALOR_DIVERGENTE'],
            'aviso': resultado.get('aviso', ''),
            'valor_total_pago': str(resultado['valor_total_pago']),
            'detalhe_url': reverse('financeiro:detalhe_retorno', kwargs={'hid': _encode_id(arquivo_retorno.pk)}),
        })

    except Exception as e:
        logger.exception("Erro ao processar retorno pelo painel: %s", e)
        return JsonResponse({'erro': str(e)}, status=500)


# =============================================================================
# HU-24 — GERAÇÃO MENSAL DE BOLETOS (FLUXO DA CONTADORA)
# =============================================================================

@login_required
def boletos_painel(request):
    """
    HU-24: tela dedicada de Geração de Boletos do Mês.
    Resumo executivo (KPIs) + conferência agrupada por imobiliária → contrato.
    """
    from .services.geracao_boletos_service import (
        GeracaoBoletosService, CompetenciaInvalida, resolver_competencia,
    )

    imobs = _imobs_para_usuario(request.user)
    service = GeracaoBoletosService()

    imobiliaria_id = request.GET.get('imobiliaria') or None
    try:
        quantidade = max(1, int(request.GET.get('quantidade') or 1))
    except (ValueError, TypeError):
        quantidade = 1

    # RN-08 / D06: ausente → competência atual; inválida → erro na tela
    # (sem prévia), nunca "sem filtro".
    competencia_erro = None
    try:
        mes, ano = resolver_competencia(request.GET.get('mes'), request.GET.get('ano'))
    except CompetenciaInvalida as e:
        competencia_erro = str(e)
        mes, ano = request.GET.get('mes') or '', request.GET.get('ano') or ''
        conf = {'grupos': [], 'kpis': {}}
    else:
        conf = service.obter_conferencia(
            imobiliarias=imobs,
            imobiliaria_id=imobiliaria_id,
            quantidade=quantidade,
            incluir_intermediarias=True,
            mes=mes, ano=ano,
        )

    # Estimativa de tempo para a barra de progresso (front): pacing entre chamadas
    # + tempo médio de resposta da API por boleto. Apenas indicativo.
    _delay_s = getattr(_settings, 'BRCOBRANCA_INTER_BOLETO_DELAY_MS', 100) / 1000
    _tempo_por_boleto = round(_delay_s + getattr(_settings, 'BRCOBRANCA_TEMPO_API_BOLETO_S', 1.8), 2)

    # Contas com cobrança registrada via Boleto-API (C6/Sicoob): os boletos
    # dessas contas são registrados online e NÃO passam pela remessa CNAB —
    # informar aqui evita surpresa no Passo 2.
    from .services.cnab_service import PROVIDERS_BOLETO_API
    contas_boleto_api = list(
        ContaBancaria.objects.filter(
            imobiliaria__in=imobs,
            provider__in=PROVIDERS_BOLETO_API,
            ativo=True,
        ).select_related('imobiliaria')
    )

    # RN-11 / bug 27: contas para filtrar o lote (parcelas cuja conta efetiva
    # é a escolhida). Sem escolha, o lote é agrupado por conta.
    contas_geracao = ContaBancaria.objects.filter(
        imobiliaria__in=imobs, ativo=True,
    ).select_related('imobiliaria').order_by('imobiliaria__nome', '-principal', 'banco')
    if imobiliaria_id:
        contas_geracao = contas_geracao.filter(imobiliaria_id=imobiliaria_id)

    # P2: imobiliárias só de leitura em cinza e fora da geração (o servidor gera só
    # nas editáveis e a prévia já as exclui); o aviso diz quanto fica de fora.
    _so_leitura = _imob_ids_so_leitura(request.user, imobs)
    fora = []
    for g in conf['grupos']:
        g['somente_leitura'] = g['imobiliaria'].pk in _so_leitura
        if g['somente_leitura']:
            fora.append((
                g['imobiliaria'].nome,
                sum((r.get('elegiveis') or 0) + (r.get('intermediarias') or 0) for r in g['contratos']),
                sum((r.get('valor') or Decimal('0.00') for r in g['contratos']), Decimal('0.00')),
            ))
    fora_da_edicao = _resumo_fora(fora)
    todos_so_leitura = bool(conf['grupos']) and all(g['somente_leitura'] for g in conf['grupos'])

    context = {
        'fora_da_edicao': fora_da_edicao,
        'todos_so_leitura': todos_so_leitura,
        'contas_geracao': list(contas_geracao),
        'grupos': conf['grupos'],
        'kpis': conf['kpis'],
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': imobiliaria_id,
        'filtro_mes': mes,
        'filtro_ano': ano,
        'filtro_quantidade': quantidade,
        'competencia_erro': competencia_erro,
        'hoje': timezone.localdate(),
        'tempo_por_boleto_s': _tempo_por_boleto,
        'contas_boleto_api': contas_boleto_api,
    }
    return render(request, 'financeiro/boletos/geracao_painel.html', context)


@login_required
@require_POST
def boletos_painel_gerar(request):
    """
    HU-24: endpoint único de geração dirigido por `escopo`.
    Escopos: todos / imobiliaria / contratos / parcela / intermediaria.
    Respeita o bloqueio por reajuste (HU-06) e consolida a notificação (RN-14).
    """
    import json
    from django.urls import reverse
    from collections import defaultdict
    from .models import Parcela, StatusBoleto
    from .services.geracao_boletos_service import (
        GeracaoBoletosService, ESCOPOS_VALIDOS, janela_competencia, CompetenciaInvalida,
    )

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)

    escopo = (data.get('escopo') or '').strip()
    if escopo not in ESCOPOS_VALIDOS:
        return JsonResponse({'sucesso': False, 'erro': f'Escopo inválido: {escopo!r}'}, status=400)

    try:
        quantidade = max(1, int(data.get('quantidade') or 1))
    except (ValueError, TypeError):
        quantidade = 1
    tipo = (data.get('tipo') or 'folha').strip().lower()
    if tipo not in ('folha', 'carne'):
        tipo = 'folha'
    incluir_intermediarias = bool(data.get('incluir_intermediarias', True))
    # RN-08 / D06 / D08: competência (mês/ano) recorta os escopos amplos com a
    # mesma regra da prévia. Ausente → competência atual; inválida → 400.
    try:
        venc_inicio, venc_fim, venc_fim_mes = janela_competencia(
            data.get('mes'), data.get('ano'), quantidade,
        )
    except CompetenciaInvalida as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)

    imobs = _imobs_para_usuario(request.user)
    # Grupo C: gerar boletos (e a prévia, que precisa bater com a geração) só
    # nas imobiliárias em que o usuário pode editar. Alvo explícito fora delas → 403.
    _edit_ids = _imob_ids_editaveis(request.user)
    if _edit_ids is not None:
        _imob_alvo = str(data.get('imobiliaria_id') or '')
        if escopo == 'imobiliaria' and _imob_alvo.isdigit() and int(_imob_alvo) not in _edit_ids \
                and imobs.filter(pk=int(_imob_alvo)).exists():
            return _negar_edicao_json(request, 'gerar boletos (painel) sem pode_editar')
        if escopo == 'contratos' and _contratos_fora_da_edicao(
                request.user, [c for c in (data.get('contrato_ids') or []) if str(c).isdigit()]):
            return _negar_edicao_json(request, 'gerar boletos (painel) sem pode_editar')
        imobs = imobs.filter(pk__in=_edit_ids)
    service = GeracaoBoletosService()

    # ----- Resolver alvos por escopo (com validação de acesso — RN-10) -----
    contratos_alvo = []          # lista de (contrato, conta, [parcelas], [intermediarias])
    bloqueados = []              # [{parcela_id, contrato, motivo}]

    try:
        if escopo in ('todos', 'imobiliaria', 'contratos'):
            # D07/D08: mesma seleção da prévia (normais + intermediárias pelo
            # vencimento efetivo, no intervalo coberto). HU-24: a prévia e a
            # confirmação usam o mesmo lote.
            # RN-11 / bug 27: a conta escolhida na tela filtra o lote às
            # parcelas cuja conta efetiva é essa; conta fora do acesso → 404.
            conta_filtro = None
            if data.get('conta_id'):
                conta_filtro = get_object_or_404(
                    ContaBancaria.objects.select_related('imobiliaria'),
                    pk=data.get('conta_id'), imobiliaria__in=imobs,
                )
            lote = service.montar_lote(
                escopo, imobs,
                imobiliaria_id=data.get('imobiliaria_id'),
                contrato_ids=data.get('contrato_ids'),
                quantidade=quantidade,
                incluir_intermediarias=incluir_intermediarias,
                mes=data.get('mes'), ano=data.get('ano'),
                conta=conta_filtro,
            )
            if data.get('modo') == 'previa':
                # Só calcula: nada é gerado nem gravado.
                return JsonResponse({'sucesso': True, 'modo': 'previa',
                                     'previa': service.lote_para_json(lote)})
            if 'previa' in data:
                # HU-24: revalida o lote no servidor. Se algo mudou desde a
                # prévia, não gera: devolve a diferença e a nova prévia.
                diferenca = service.comparar_lote(data.get('previa'), lote)
                if diferenca:
                    return JsonResponse({
                        'sucesso': False,
                        'lote_alterado': True,
                        'erro': 'O lote mudou desde a prévia. Nada foi gerado. '
                                'Confira a diferença e confirme de novo.',
                        'diferenca': diferenca,
                        'previa': service.lote_para_json(lote),
                    }, status=409)
            for contrato, p, motivo in lote['bloqueados']:
                bloqueados.append({'parcela_id': p.pk, 'contrato': contrato.numero_contrato, 'motivo': motivo})
            contratos_alvo.extend(lote['alvos'])

        elif escopo == 'parcela':
            parcela = get_object_or_404(
                Parcela.objects.select_related('contrato__imobiliaria', 'contrato__comprador'),
                pk=data.get('parcela_id'),
            )
            verificar_acesso_tenant(request, parcela.contrato.imobiliaria)
            if _edit_ids is not None and parcela.contrato.imobiliaria_id not in _edit_ids:
                return _negar_edicao_json(request, 'gerar boleto (painel) sem pode_editar')
            contrato = parcela.contrato
            pode, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
            if not pode:
                bloqueados.append({'parcela_id': parcela.pk, 'contrato': contrato.numero_contrato, 'motivo': motivo})
            elif parcela.pago or parcela.status_boleto != StatusBoleto.NAO_GERADO:
                return JsonResponse({'sucesso': False, 'erro': 'Parcela não elegível (paga ou já gerada).'}, status=400)
            else:
                contratos_alvo.append(
                    (contrato, service.conta_do_item(contrato, parcela=parcela), [parcela], []))

        elif escopo == 'intermediaria':
            from contratos.models import PrestacaoIntermediaria
            inter = get_object_or_404(
                PrestacaoIntermediaria.objects.select_related('contrato__imobiliaria', 'contrato__comprador'),
                pk=data.get('intermediaria_id'),
            )
            verificar_acesso_tenant(request, inter.contrato.imobiliaria)
            if _edit_ids is not None and inter.contrato.imobiliaria_id not in _edit_ids:
                return _negar_edicao_json(request, 'gerar boleto (painel) sem pode_editar')
            if inter.paga:
                return JsonResponse({'sucesso': False, 'erro': 'Intermediária já paga.'}, status=400)
            contratos_alvo.append((inter.contrato,
                                   service.conta_do_item(inter.contrato, intermediaria=inter),
                                   [], [inter]))
    except ValueError as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)

    # ----- Gerar (tolerante a falhas parciais — RN-06) -----
    total_gerados = 0
    total_erros = 0
    erros = []
    carnes = []
    boletos_gerados = []
    por_imob = defaultdict(lambda: {'gerados': 0, 'bloqueados': 0, 'erros': 0})

    # Pacing: intervalo mínimo entre chamadas individuais à API para evitar 429 no Render free tier.
    # Configurável via BRCOBRANCA_INTER_BOLETO_DELAY_MS (padrão 100 ms).
    from django.conf import settings as _dj_settings
    _inter_delay = getattr(_dj_settings, 'BRCOBRANCA_INTER_BOLETO_DELAY_MS', 100) / 1000
    _rate_limit_abort = False
    _total_boleto_calls = 0
    # Feature "multi boletos" do gateway: contas CNAB acumulam aqui e geram em
    # lote via POST /api/boleto/multi (1 chamada a cada 15 boletos) — menos
    # requisições e sem estourar rate limit. C6/Sicoob (cobrança registrada)
    # seguem no caminho individual (registro no banco via gateway).
    pares_cnab_lote = []   # [(parcela, conta, contrato)]

    # Notificação consolidada por contrato (RN-14): um contrato pode ter
    # parcelas em mais de uma conta (vários grupos), mas o comprador recebe
    # uma só mensagem.
    geradas_por_contrato: dict = {}

    for contrato, conta_bancaria, parcelas, intermediarias in contratos_alvo:
        imob_nome = contrato.imobiliaria.nome
        ultimo_mes_atualizado = False

        # RN-11 / bug 27: conta efetiva do grupo (parcela, depois contrato), a
        # mesma mostrada na prévia. Sem conta, nada é gerado.
        if not conta_bancaria:
            total_erros += 1
            por_imob[imob_nome]['erros'] += 1
            erros.append({
                'parcela_id': None,
                'contrato': contrato.numero_contrato,
                'erro': 'Nenhuma conta bancária na parcela nem no contrato.',
            })
            continue

        # Materializa parcelas das intermediárias
        alvos = list(parcelas)
        for it in intermediarias:
            try:
                alvos.append(it.gerar_parcela())
            except Exception as e:
                total_erros += 1
                por_imob[imob_nome]['erros'] += 1
                erros.append({'parcela_id': None, 'contrato': contrato.numero_contrato,
                              'erro': f'Intermediária {it.pk}: {e}'})

        # Conta CNAB → acumula para o lote /api/boleto/multi (gera após o loop).
        _provider_conta = getattr(conta_bancaria, 'provider', 'pycobranca') or 'pycobranca'
        if _provider_conta == 'pycobranca':
            for parcela in alvos:
                pares_cnab_lote.append((parcela, conta_bancaria, contrato))
            continue

        for parcela in alvos:
            if _total_boleto_calls > 0 and _inter_delay > 0:
                time.sleep(_inter_delay)
            _total_boleto_calls += 1
            try:
                resultado = parcela.gerar_boleto(conta_bancaria=conta_bancaria, enviar_email=False)
                if resultado and resultado.get('sucesso'):
                    total_gerados += 1
                    por_imob[imob_nome]['gerados'] += 1
                    geradas_por_contrato.setdefault(contrato, []).append(parcela)

                    # D33: prazo do link aplicado por Parcela.gerar_boleto.

                    registrar_auditoria(
                        request, 'BOLETO_GERADO', 'Parcela', parcela.pk,
                        f'Nosso número: {parcela.nosso_numero}'
                    )

                    # Atualizar último mês com boleto gerado
                    if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
                        if parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                            contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela
                            ultimo_mes_atualizado = True

                    boletos_gerados.append({
                        'parcela_id': parcela.pk,
                        'contrato': contrato.numero_contrato,
                        'nosso_numero': resultado.get('nosso_numero', ''),
                        'token_publico': str(parcela.token_publico),
                    })
                else:
                    # Rate limit esgotado: abortar as demais gerações desta rodada.
                    # Os boletos já gerados são preservados; o usuário pode tentar
                    # novamente em instantes para as parcelas restantes.
                    if resultado and resultado.get('rate_limited'):
                        _rate_limit_abort = True
                        break
                    total_erros += 1
                    por_imob[imob_nome]['erros'] += 1
                    erros.append({'parcela_id': parcela.pk, 'contrato': contrato.numero_contrato,
                                  'erro': (resultado or {}).get('erro', 'Erro desconhecido')})
            except Exception as e:
                logger.exception('HU-24: erro ao gerar boleto parcela pk=%s: %s', parcela.pk, e)
                total_erros += 1
                por_imob[imob_nome]['erros'] += 1
                erros.append({'parcela_id': parcela.pk, 'contrato': contrato.numero_contrato, 'erro': str(e)})

        if _rate_limit_abort:
            break

        if ultimo_mes_atualizado:
            contrato.save(update_fields=['ultimo_mes_boleto_gerado'])

    # ----- Geração em massa CNAB via /api/boleto/multi (feature multi boletos) -----
    # gerar_boletos_lote agrupa por (banco, conta): um lote (PDF) por conta.
    if pares_cnab_lote and not _rate_limit_abort:
        from .services.boleto_service import BoletoService
        # tamanho do lote vem de BOLETO_MULTI_TAMANHO_LOTE (padrão 200 —
        # mesmo teto LOTE_MAX_ITENS do gateway cobranca-api)
        resultado_lote = BoletoService().gerar_boletos_lote(
            [(p, c) for p, c, _ in pares_cnab_lote])
        _erros_lote = resultado_lote.get('erros') or []

        for parcela, conta, contrato in pares_cnab_lote:
            imob_nome = contrato.imobiliaria.nome
            parcela.refresh_from_db()
            if parcela.status_boleto == StatusBoleto.GERADO:
                total_gerados += 1
                por_imob[imob_nome]['gerados'] += 1
                # D33: prazo do link aplicado por BoletoService.gerar_boletos_lote.
                registrar_auditoria(
                    request, 'BOLETO_GERADO', 'Parcela', parcela.pk,
                    f'Nosso número: {parcela.nosso_numero} (lote multi)'
                )
                if hasattr(contrato, 'ultimo_mes_boleto_gerado') and \
                        parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                    contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela
                    contrato.save(update_fields=['ultimo_mes_boleto_gerado'])
                boletos_gerados.append({
                    'parcela_id': parcela.pk,
                    'contrato': contrato.numero_contrato,
                    'nosso_numero': parcela.nosso_numero,
                    'token_publico': str(parcela.token_publico),
                })
                geradas_por_contrato.setdefault(contrato, []).append(parcela)
            else:
                total_erros += 1
                por_imob[imob_nome]['erros'] += 1
                erros.append({
                    'parcela_id': parcela.pk, 'contrato': contrato.numero_contrato,
                    'erro': (resultado_lote.get('erros_por_parcela') or {}).get(parcela.pk)
                    or (_erros_lote[0] if _erros_lote else 'Falha ao gerar o lote de boletos'),
                })

    # Notificação consolidada por contrato (RN-14) + carnê (RN-13)
    for contrato, geradas in geradas_por_contrato.items():
        try:
            service.notificar_lote(contrato, geradas)
        except Exception:
            logger.exception('HU-24: falha ao notificar lote do contrato %s', contrato.pk)
        if tipo == 'carne':
            carnes.append({
                'contrato': contrato.numero_contrato,
                'carne_url': reverse('financeiro:download_carne_pdf', kwargs={'contrato_id': contrato.id}),
            })

    return JsonResponse({
        'sucesso': True,
        'total_gerados': total_gerados,
        'total_bloqueados': len(bloqueados),
        'total_erros': total_erros,
        'por_imobiliaria': [{'imobiliaria': k, **v} for k, v in por_imob.items()],
        'bloqueados': bloqueados,
        'erros': erros,
        'tipo': tipo,
        'carnes': carnes,
        'boletos': boletos_gerados,
        'rate_limit_abort': _rate_limit_abort,
    })


# =============================================================================
# HU-25 — HUB "COBRANÇA DO MÊS" (assistente de ciclo mensal — orquestração)
# =============================================================================

def _cobranca_filtros(request):
    """
    Resolve imobiliária + competência (mês/ano) compartilhados do hub.

    D06/D08: mesma regra de competência da geração — ausente → competência
    atual; inválida → CompetenciaInvalida (a tela mostra o erro, a API
    responde 400; nunca cai em "sem filtro").
    """
    from .services.geracao_boletos_service import resolver_competencia
    hoje = timezone.localdate()
    imobiliaria_id = request.GET.get('imobiliaria') or None
    mes, ano = resolver_competencia(request.GET.get('mes'), request.GET.get('ano'), hoje=hoje)
    return imobiliaria_id, mes, ano, hoje


def _q_vencimento_competencia(mes, ano, prefixo=''):
    """D08: vencimento dentro da competência (mês/ano já validados)."""
    from django.db.models import Q
    from .services.geracao_boletos_service import limites_competencia
    inicio, fim = limites_competencia(mes, ano)
    return Q(**{f'{prefixo}data_vencimento__range': (inicio, fim)})


def _remessas_da_competencia(imobs, imobiliaria_id, mes, ano, status):
    """
    D08: remessas (nos `status` dados) com item ativo de boleto que vence na
    competência, no escopo do usuário e da imobiliária filtrada.
    """
    from .models import ArquivoRemessa, ItemRemessa
    qs = ArquivoRemessa.objects.filter(
        _q_vencimento_competencia(mes, ano, 'itens__parcela__'),
        conta_bancaria__imobiliaria__in=imobs, status__in=status,
        itens__status=ItemRemessa.Status.ATIVO,
    )
    if imobiliaria_id:
        qs = qs.filter(conta_bancaria__imobiliaria_id=imobiliaria_id)
    return qs.distinct()


def _anotar_confirmacao(qs):
    """HU-23: anota total de títulos e respondidos pelo banco (estado_ui/confirmacao)."""
    from django.db.models import Count, Q
    return qs.annotate(
        _n_itens=Count('itens', distinct=True),
        _n_respondidos=Count('itens', filter=Q(itens__processado=True), distinct=True),
    )


def _progresso_por_conta(imobs, imobiliaria_id, mes, ano, elegiveis_remessa):
    """
    HU-25 / HU-23: progresso da competência por conta bancária.

    Contas integradas por API (C6/Sicoob) têm confirmação automática e não
    passam por arquivo; as demais mostram as etapas do arquivo para enviar ao
    banco e da resposta do banco. `elegiveis_remessa` é a lista do passo 2
    (boletos prontos para entrar num arquivo), já calculada por quem chama.
    Retorna (linhas, contas_sem_movimento).
    """
    from collections import Counter
    from django.db.models import Count, Q
    from .models import ArquivoRemessa, ItemRemessa, Parcela, StatusArquivoRemessa, StatusBoleto
    from .services.cnab_service import PROVIDERS_BOLETO_API

    contas = ContaBancaria.objects.filter(imobiliaria__in=imobs, ativo=True).select_related('imobiliaria')
    if imobiliaria_id:
        contas = contas.filter(imobiliaria_id=imobiliaria_id)
    contas = list(contas.order_by('imobiliaria__nome', 'banco', 'descricao'))
    ids = [c.pk for c in contas]
    q_mes = _q_vencimento_competencia(mes, ano)

    a_preparar = Counter(p.conta_bancaria_id for p in elegiveis_remessa)
    boletos = {
        r['conta_bancaria_id']: r for r in
        Parcela.objects.filter(q_mes, conta_bancaria_id__in=ids)
        .exclude(status_boleto=StatusBoleto.NAO_GERADO)
        .values('conta_bancaria_id')
        .annotate(
            total=Count('id'),
            pagos=Count('id', filter=Q(pago=True)),
            aguardando_pgto=Count('id', filter=Q(pago=False, status_boleto=StatusBoleto.REGISTRADO)),
        )
    }
    remessas_ids = _remessas_da_competencia(
        imobs, imobiliaria_id, mes, ano,
        [StatusArquivoRemessa.GERADO, StatusArquivoRemessa.ENVIADO, StatusArquivoRemessa.PROCESSADO],
    ).values('pk')
    remessas = {}
    for arq in _anotar_confirmacao(ArquivoRemessa.objects.filter(pk__in=remessas_ids)):
        remessas.setdefault(arq.conta_bancaria_id, []).append(arq)
    recusados = Counter(
        ItemRemessa.objects.filter(
            _q_vencimento_competencia(mes, ano, 'parcela__'),
            status=ItemRemessa.Status.REJEITADO,
            arquivo_remessa__conta_bancaria_id__in=ids,
        ).values_list('arquivo_remessa__conta_bancaria_id', flat=True)
    )

    linhas, sem_movimento = [], 0
    for conta in contas:
        b = boletos.get(conta.pk, {})
        arqs = remessas.get(conta.pk, [])
        api = conta.provider in PROVIDERS_BOLETO_API
        nao_enviados = [a for a in arqs if a.status == StatusArquivoRemessa.GERADO]
        aguardando = [a for a in arqs if a.status == StatusArquivoRemessa.ENVIADO]
        confirmados = [a for a in arqs if a.status == StatusArquivoRemessa.PROCESSADO]
        n_preparar = a_preparar.get(conta.pk, 0)
        n_recusados = recusados.get(conta.pk, 0)
        if not (b or arqs or n_preparar or n_recusados):
            sem_movimento += 1
            continue

        pendencias = []
        if api:
            etapa, passo = 'Integrada por API: confirmação automática', None
            if b.get('aguardando_pgto'):
                pendencias.append(f"{b['aguardando_pgto']} boleto(s) registrados aguardando pagamento")
        elif n_preparar:
            etapa, passo = 'Gerar o arquivo para enviar ao banco', 2
        elif nao_enviados:
            baixados = sum(1 for a in nao_enviados if a.data_download)
            etapa, passo = 'Enviar o arquivo ao banco e marcar como enviado', 2
            if baixados:
                pendencias.append(f'{baixados} arquivo(s) baixado(s), falta marcar como enviado')
        elif aguardando:
            etapa, passo = 'Importar a resposta do banco', 3
        else:
            etapa, passo = 'Concluída', None
        if n_preparar:
            pendencias.append(f'{n_preparar} boleto(s) prontos para entrar num arquivo')
        if nao_enviados:
            pendencias.append(f'{len(nao_enviados)} arquivo(s) gerado(s) e não enviado(s)')
        for a in aguardando:
            resp, total = a.confirmacao
            if resp:
                pendencias.append(
                    f'Arquivo {a.numero_remessa}: parcialmente confirmado ({resp} de {total})')
            else:
                pendencias.append(f'Arquivo {a.numero_remessa}: aguardando resposta do banco ({total} títulos)')
        if n_recusados:
            pendencias.append(f'{n_recusados} título(s) recusado(s) pelo banco')
        linhas.append({
            'conta': conta,
            'imobiliaria': conta.imobiliaria.nome,
            'banco_nome': conta.banco_nome,
            'tipo': 'api' if api else 'arquivo',
            'boletos_mes': b.get('total', 0),
            'pagos': b.get('pagos', 0),
            'a_preparar': n_preparar,
            'arquivos_nao_enviados': len(nao_enviados),
            'arquivos_aguardando': len(aguardando),
            'arquivos_confirmados': len(confirmados),
            'recusados': n_recusados,
            'etapa': etapa,
            'passo': passo,
            'pendencias': pendencias,
            'concluida': passo is None,
        })
    linhas.sort(key=lambda x: (x['concluida'], x['imobiliaria'], x['banco_nome']))
    return linhas, sem_movimento


def _competencia_erro_ctx(request, imobs, erro):
    """Contexto mínimo das telas do ciclo quando a competência é inválida."""
    return {
        'competencia_erro': str(erro),
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': request.GET.get('imobiliaria') or '',
        'filtro_mes': request.GET.get('mes') or '',
        'filtro_ano': request.GET.get('ano') or '',
        'hoje': timezone.localdate(),
    }


def _cobranca_estado(request):
    """
    HU-25: estado derivado dos 3 passos + KPIs do ciclo (não persistido).
    Passo 1 = Gerar Boletos (HU-24) · Passo 2 = Gerar Remessa (HU-23/1) ·
    Passo 3 = Receber Retorno (HU-23/2).
    """
    from .services.geracao_boletos_service import GeracaoBoletosService
    from .services.cnab_service import CNABService
    from .models import ArquivoRemessa, StatusArquivoRemessa, Parcela, StatusBoleto

    imobs = _imobs_para_usuario(request.user)
    imobiliaria_id, mes, ano, hoje = _cobranca_filtros(request)

    # Passo 1 — Gerar Boletos (D08: mesma seleção por competência da prévia e
    # da geração — quantidade 1, só o mês selecionado).
    try:
        conf = GeracaoBoletosService().obter_conferencia(
            imobiliarias=imobs, imobiliaria_id=imobiliaria_id,
            quantidade=1, incluir_intermediarias=True,
            mes=mes, ano=ano,
        )
        kpi = conf.get('kpis', {})
        a_gerar = (kpi.get('a_gerar') or 0) + (kpi.get('intermediarias') or 0)
        valor_gerar = kpi.get('valor_total') or Decimal('0.00')
        bloqueados = kpi.get('bloqueados') or 0
        contratos_pend = kpi.get('contratos') or 0
    except Exception:
        logger.exception('HU-25: falha ao obter conferência (passo 1)')
        a_gerar, valor_gerar, bloqueados, contratos_pend = 0, Decimal('0.00'), 0, 0

    # Passo 2 — Gerar Remessa
    elegiveis = []
    try:
        elegiveis = CNABService().obter_boletos_elegiveis_painel(
            imobiliarias=imobs, imobiliaria_id=imobiliaria_id, mes=mes, ano=ano, hoje=hoje,
        )
        a_enviar_boletos = len(elegiveis)
        a_enviar_contas = len({p.conta_bancaria_id for p in elegiveis})
    except Exception:
        logger.exception('HU-25: falha ao obter elegíveis de remessa (passo 2)')
        a_enviar_boletos, a_enviar_contas = 0, 0

    # Passo 2 só conclui quando as remessas da competência foram enviadas:
    # remessa GERADO (ainda não enviada ao banco) com boletos vencendo no mês.
    remessas_nao_enviadas = _remessas_da_competencia(
        imobs, imobiliaria_id, mes, ano, [StatusArquivoRemessa.GERADO],
    ).count()

    # Passo 3 — Receber Retorno (D08: só remessas e boletos da competência)
    a_conciliar_arquivos = _remessas_da_competencia(
        imobs, imobiliaria_id, mes, ano, [StatusArquivoRemessa.ENVIADO],
    ).count()

    qs_conc = Parcela.objects.filter(
        _q_vencimento_competencia(mes, ano),
        status_boleto=StatusBoleto.REGISTRADO, pago=False, contrato__imobiliaria__in=imobs,
    )
    if imobiliaria_id:
        qs_conc = qs_conc.filter(contrato__imobiliaria_id=imobiliaria_id)
    # Cobrança registrada (C6/Sicoob) não passa por retorno CNAB — concilia por
    # webhook/polling. Sai do contador do Passo 3 e vira um contador próprio.
    from .services.cnab_service import PROVIDERS_BOLETO_API
    qs_conc_api = qs_conc.filter(conta_bancaria__provider__in=PROVIDERS_BOLETO_API)
    a_conciliar_api = qs_conc_api.count()
    a_conciliar_boletos = qs_conc.count() - a_conciliar_api

    # Estados derivados (cascata). Um passo só é "concluído" quando os anteriores
    # também estão; se não há o que fazer porque o passo anterior ainda não terminou,
    # fica "aguardando" (em vez de falsamente "concluído").
    p1 = 'concluido' if a_gerar == 0 else 'pendente'
    if a_enviar_boletos > 0:
        p2 = 'pendente'
    elif remessas_nao_enviadas > 0:
        p2 = 'aguardando'  # remessa gerada, falta enviar ao banco
    else:
        p2 = 'concluido' if p1 == 'concluido' else 'aguardando'
    if a_conciliar_arquivos > 0:
        p3 = 'pendente'
    else:
        p3 = 'concluido' if (p1 == 'concluido' and p2 == 'concluido') else 'aguardando'
    estados = [p1, p2, p3]
    recomendado = next((i + 1 for i, e in enumerate(estados) if e == 'pendente'), None)
    concluidos = sum(1 for e in estados if e == 'concluido')

    # HU-25: "Continuar cobrança do mês" leva à primeira etapa não concluída
    # (inclusive "aguardando envio", que não é 'pendente' mas exige ação).
    # Com as 3 concluídas, o próximo passo é o fechamento (passo 4).
    proximo = next((i + 1 for i, e in enumerate(estados) if e != 'concluido'), 4)
    comp = f'{mes:02d}/{ano}'
    if proximo == 1:
        proxima_tarefa = f'Gerar {a_gerar} boleto(s) da competência {comp}.'
    elif proximo == 2 and a_enviar_boletos:
        proxima_tarefa = (f'Gerar {a_enviar_contas} arquivo(s) para enviar ao banco '
                          f'({a_enviar_boletos} boleto(s)).')
    elif proximo == 2:
        proxima_tarefa = (f'Enviar ao banco {remessas_nao_enviadas} arquivo(s) já gerado(s) '
                          f'e marcar como enviado.')
    elif proximo == 3:
        proxima_tarefa = (f'Importar a resposta do banco de {a_conciliar_arquivos} '
                          f'arquivo(s) enviado(s).')
    else:
        proxima_tarefa = f'Conferir o fechamento de {comp}.'

    contas_progresso, contas_sem_movimento = [], 0
    try:
        contas_progresso, contas_sem_movimento = _progresso_por_conta(
            imobs, imobiliaria_id, mes, ano, elegiveis,
        )
    except Exception:
        logger.exception('HU-25: falha ao montar o progresso por conta')

    return {
        'proximo': proximo,
        'proxima_tarefa': proxima_tarefa,
        'contas': contas_progresso,
        'contas_sem_movimento': contas_sem_movimento,
        'contas_exigem_resposta': sum(
            1 for c in contas_progresso if c['tipo'] == 'arquivo' and c['arquivos_aguardando']),
        'mes': mes, 'ano': ano,
        'passo1': p1, 'passo2': p2, 'passo3': p3,
        'recomendado': recomendado,
        'percentual': round(concluidos / 3 * 100),
        'ciclo_concluido': concluidos == 3,
        'a_gerar': a_gerar, 'valor_gerar': valor_gerar,
        'bloqueados': bloqueados, 'contratos_pend': contratos_pend,
        'a_enviar_boletos': a_enviar_boletos, 'a_enviar_contas': a_enviar_contas,
        'a_conciliar_arquivos': a_conciliar_arquivos, 'a_conciliar_boletos': a_conciliar_boletos,
        'a_conciliar_api': a_conciliar_api,
        'remessas_nao_enviadas': remessas_nao_enviadas,
    }


@login_required
def cobranca_hub(request):
    """
    HU-25: Hub "Cobrança do Mês" — assistente de ciclo mensal (passo a passo).
    Orquestra HU-24 → HU-23/1 → HU-23/2 sem regra de negócio própria.
    """
    from .services.geracao_boletos_service import CompetenciaInvalida
    imobs = _imobs_para_usuario(request.user)
    try:
        estado = _cobranca_estado(request)
    except CompetenciaInvalida as e:
        return render(request, 'financeiro/cobranca/hub.html',
                      _competencia_erro_ctx(request, imobs, e))
    context = {
        'estado': estado,
        'proximo_url': _cobranca_url_passo(
            estado['proximo'], request.GET.get('imobiliaria') or '', estado['mes'], estado['ano']),
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': request.GET.get('imobiliaria') or '',
        'filtro_mes': estado['mes'],
        'filtro_ano': estado['ano'],
        'hoje': timezone.localdate(),
    }
    return render(request, 'financeiro/cobranca/hub.html', context)


def _cobranca_url_passo(passo, imobiliaria_id, mes, ano):
    """URL da tela de um passo do ciclo, com a imobiliária e a competência."""
    from urllib.parse import urlencode
    from django.urls import reverse
    nomes = {
        1: 'financeiro:boletos_painel',
        2: 'financeiro:remessa_painel',
        3: 'financeiro:retorno_painel',
        4: 'financeiro:painel_conciliacao_saude',
    }
    q = urlencode({'imobiliaria': imobiliaria_id or '', 'mes': mes, 'ano': ano})
    return f'{reverse(nomes[passo])}?{q}'


@login_required
def api_cobranca_estado(request):
    """HU-25: estado derivado dos 3 passos + KPIs do ciclo (JSON)."""
    from .services.geracao_boletos_service import CompetenciaInvalida
    try:
        estado = dict(_cobranca_estado(request))
    except CompetenciaInvalida as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    estado['valor_gerar'] = float(estado.get('valor_gerar') or 0)
    estado['proximo_url'] = _cobranca_url_passo(
        estado['proximo'], request.GET.get('imobiliaria') or '', estado['mes'], estado['ano'])
    estado['contas'] = [
        dict({k: v for k, v in c.items() if k != 'conta'},
             conta_id=c['conta'].pk, conta_descricao=c['conta'].descricao)
        for c in estado['contas']
    ]
    return JsonResponse({'sucesso': True, 'estado': estado})


# =============================================================================
# HU-26 — PAINEL DE CONCILIAÇÃO & SAÚDE DA COBRANÇA
# =============================================================================

def _titulos_competencia(imobs, imobiliaria_id, mes, ano, hoje):
    """
    HU-26, RN-02: títulos da competência (mês de vencimento) e data de corte.

    Devolve (queryset dos títulos, data de corte, Q de liquidado). É a base
    do percentual e da lista de parcelas de origem do "Fechamento mensal".
    """
    import calendar
    from datetime import date
    from django.db.models import Q
    from contratos.models import StatusContrato
    from .models import Parcela

    try:
        ultimo_dia = date(ano, mes, calendar.monthrange(ano, mes)[1])
    except (ValueError, calendar.IllegalMonthError):
        ultimo_dia = hoje
    corte = min(ultimo_dia, hoje)

    titulos = Parcela.objects.filter(
        contrato__imobiliaria__in=imobs,
        data_vencimento__year=ano, data_vencimento__month=mes,
    ).exclude(
        # D32: boleto cancelado não tira a parcela da competência (a parcela
        # segue devida). Contrato cancelado: o que ficou em aberto deixou de
        # ser cobrável.
        Q(contrato__status=StatusContrato.CANCELADO) & Q(pago=False),
    )
    if imobiliaria_id:
        titulos = titulos.filter(contrato__imobiliaria_id=imobiliaria_id)
    return titulos, corte, Q(pago=True, data_pagamento__lte=corte)


def _conciliacao_competencia(imobs, imobiliaria_id, mes, ano, hoje):
    """
    HU-26, RN-02: liquidação da competência (mês de vencimento).

    Títulos com vencimento no mês, exceto os em aberto de contrato cancelado
    (D32: boleto cancelado não tira a parcela). Liquidado = pago até a
    data de corte (último dia do mês ou hoje, o que vier primeiro), o que
    inclui antecipações; um estorno desfaz a baixa e devolve o título ao
    aberto. Liquidado e aberto usam a mesma base de valor (valor_atual), então
    o percentual não mistura fluxo de caixa nem carteira de outros meses.
    """
    from django.db.models import Count, Sum

    titulos, corte, liquidado_q = _titulos_competencia(imobs, imobiliaria_id, mes, ano, hoje)
    zero = Decimal('0.00')
    agg = titulos.aggregate(
        total_qtd=Count('id'),
        total_valor=Sum('valor_atual'),
        liquidado_qtd=Count('id', filter=liquidado_q),
        liquidado_valor=Sum('valor_atual', filter=liquidado_q),
    )
    total_valor = agg['total_valor'] or zero
    liquidado_valor = agg['liquidado_valor'] or zero
    total_qtd = agg['total_qtd'] or 0
    liquidado_qtd = agg['liquidado_qtd'] or 0

    sem_titulos = total_valor <= 0
    pct = 0 if sem_titulos else round(liquidado_valor / total_valor * 100)

    return {
        'corte': corte,
        'sem_titulos': sem_titulos,
        'pct_conciliado': pct,
        'total_valor': total_valor, 'total_qtd': total_qtd,
        'liquidado_valor': liquidado_valor, 'liquidado_qtd': liquidado_qtd,
        'aberto_valor': total_valor - liquidado_valor,
        'aberto_qtd': total_qtd - liquidado_qtd,
        # Base dos números acima, para a lista de parcelas de origem.
        '_titulos': titulos, '_liquidado_q': liquidado_q,
    }


# D09: boleto emitido e ainda válido no banco (BAIXADO = retirado do banco
# sem pagamento: a obrigação continua na carteira, mas sem boleto a vencer).
STATUS_BOLETO_EMITIDO = (
    StatusBoleto.GERADO, StatusBoleto.REGISTRADO,
    StatusBoleto.VENCIDO, StatusBoleto.PROTESTADO,
)
FAIXAS_ATRASO = ('a_vencer', 'd1_30', 'd31_60', 'd60_mais')
# HU-26: rótulos explícitos e sem sobreposição (0 dias = a vencer; 30 fecha a
# primeira faixa; 31 abre a segunda; 60 fecha a segunda; 61 abre a última).
ROTULOS_FAIXA = {
    'a_vencer': 'A vencer (vence hoje ou depois)',
    'd1_30': '1 a 30 dias de atraso',
    'd31_60': '31 a 60 dias de atraso',
    'd60_mais': '61 dias ou mais de atraso',
    'vencidas': 'Vencidas (1 dia ou mais de atraso)',
    'boletos_a_vencer': 'Boletos a vencer (com boleto emitido)',
}
# Recortes da carteira que só valem para quem já tem boleto emitido.
FAIXAS_SO_COM_BOLETO = {'boletos_a_vencer': 'a_vencer'}


def _faixa_atraso(vencimento, hoje):
    dias = (hoje - vencimento).days
    if dias <= 0:
        return 'a_vencer'
    if dias <= 30:
        return 'd1_30'
    if dias <= 60:
        return 'd31_60'
    return 'd60_mais'


def _encargos_em_centavos(parcela, data_ref):
    """Juros + multa até `data_ref`, cada um arredondado a centavos (meio para
    cima), como no registro do pagamento. Assim a soma da carteira bate,
    centavo a centavo, com o total que a tela de pagamento mostra."""
    from .services.valor_atualizado import encargos_em_centavos
    return encargos_em_centavos(parcela, data_ref)


class _LinhaIntermediaria:
    """
    D09: intermediária em aberto que ainda não virou parcela (sem boleto).
    Expõe os mesmos atributos que a tabela de pendências lê de uma Parcela.
    """
    eh_intermediaria_sem_parcela = True
    provider = ''
    pk = None

    def __init__(self, it, hoje):
        self.intermediaria = it
        self.contrato = it.contrato
        self.data_vencimento = it.data_vencimento_efetiva
        self.valor_atual = it.valor_atual
        self.dias_atraso = max(0, (hoje - self.data_vencimento).days)
        # Decisão 7: mesmo cálculo de juros e multa da parcela (RN-04), sobre
        # uma parcela transitória com o valor e o vencimento da intermediária.
        self.valor_encargos = _encargos_em_centavos(Parcela(
            contrato=it.contrato, valor_atual=it.valor_atual,
            data_vencimento=self.data_vencimento, pago=False,
        ), hoje)
        self.total_devido = self.valor_atual + self.valor_encargos

    def get_status_boleto_display(self):
        return 'Intermediária sem boleto'


class _CarteiraEmAberto:
    """D09: carteira em aberto (parcelas + intermediárias ainda sem parcela)."""

    def __init__(self, parcelas, intermediarias, hoje):
        self.parcelas = parcelas
        self.intermediarias = sorted(intermediarias, key=lambda r: r.data_vencimento)
        self.hoje = hoje
        self._vencidas = None

    def _intervalo(self, faixa):
        h = self.hoje
        d30, d60 = h - timedelta(days=30), h - timedelta(days=60)
        return {
            'a_vencer': (h, None),
            'vencidas': (None, h),
            'd1_30': (d30, h),
            'd31_60': (d60, d30),
            'd60_mais': (None, d60),
        }.get(faixa, (None, None))

    def filtrar(self, faixa=None, so_com_boleto=False):
        """(queryset de parcelas, lista de intermediárias) na faixa; None = tudo.
        Intervalo [desde, ate): `desde` incluso, `ate` excluso.
        `so_com_boleto`: só parcelas com boleto emitido (a intermediária sem
        parcela ainda não tem boleto). Uma faixa de FAIXAS_SO_COM_BOLETO
        aplica esse recorte sobre a faixa de base."""
        if faixa in FAIXAS_SO_COM_BOLETO:
            faixa, so_com_boleto = FAIXAS_SO_COM_BOLETO[faixa], True
        desde, ate = self._intervalo(faixa)
        qs, inters = self.parcelas, self.intermediarias
        if so_com_boleto:
            qs = qs.filter(status_boleto__in=STATUS_BOLETO_EMITIDO)
            inters = []
        if desde is not None:
            qs = qs.filter(data_vencimento__gte=desde)
            inters = [r for r in inters if r.data_vencimento >= desde]
        if ate is not None:
            qs = qs.filter(data_vencimento__lt=ate)
            inters = [r for r in inters if r.data_vencimento < ate]
        return qs, inters

    def vencidas_com_encargos(self):
        """
        Decisão 7 (RN-04): vencidas e faixas de atraso pelo valor total devido,
        com juros e multa até a data de corte (`hoje`), pelo MESMO cálculo do
        registro de pagamento (`Parcela.calcular_juros_multa`).

        Uma única consulta (parcela + percentuais do contrato) e a soma em
        Python; o resultado fica em cache. Devolve {faixa: {qtd, valor_atual,
        encargos, valor}} para 'vencidas' e cada faixa de atraso.
        """
        if self._vencidas is not None:
            return self._vencidas
        zero = Decimal('0.00')
        res = {f: {'qtd': 0, 'valor_atual': zero, 'encargos': zero, 'valor': zero}
               for f in ('vencidas', 'd1_30', 'd31_60', 'd60_mais')}

        def _somar(faixa, valor_atual, encargos):
            for chave in ('vencidas', faixa):
                d = res[chave]
                d['qtd'] += 1
                d['valor_atual'] += valor_atual
                d['encargos'] += encargos
                d['valor'] += valor_atual + encargos

        qs, inters = self.filtrar('vencidas')
        qs = qs.select_related('contrato').only(
            'pk', 'valor_atual', 'data_vencimento', 'pago', 'contrato_id',
            'contrato__percentual_multa', 'contrato__percentual_juros_mora',
        )
        for p in qs.iterator(chunk_size=2000):
            _somar(_faixa_atraso(p.data_vencimento, self.hoje), p.valor_atual,
                   _encargos_em_centavos(p, self.hoje))
        for r in inters:
            _somar(_faixa_atraso(r.data_vencimento, self.hoje), r.valor_atual, r.valor_encargos)
        self._vencidas = res
        return res

    def linhas(self, faixa=None, limite=None):
        """Linhas ordenadas por vencimento: (lista, total). Sem limite = todas."""
        import heapq
        qs, inters = self.filtrar(faixa)
        qs = qs.select_related('contrato', 'contrato__comprador').order_by('data_vencimento', 'pk')
        total = qs.count() + len(inters)
        fonte_qs = qs[:limite] if limite else qs.iterator()
        linhas = heapq.merge(fonte_qs, inters, key=lambda r: r.data_vencimento)
        lista = []
        for r in linhas:
            if limite and len(lista) >= limite:
                break
            r.bucket = _faixa_atraso(r.data_vencimento, self.hoje)
            if not getattr(r, 'eh_intermediaria_sem_parcela', False):
                # Decisão 7: a linha mostra o mesmo valor que soma na faixa.
                r.valor_encargos = _encargos_em_centavos(r, self.hoje)
                r.total_devido = r.valor_atual + r.valor_encargos
            lista.append(r)
        return lista, total


def _carteira_em_aberto(imobs, imobiliaria_id, hoje):
    """
    D09: obrigações em aberto da carteira, com ou sem boleto.

    Entra toda parcela não paga, exceto de contrato cancelado (D32: a parcela
    é a referência; boleto cancelado ou não emitido não tira a obrigação da
    carteira). Entram também as intermediárias não pagas que ainda não
    viraram parcela, pelo vencimento efetivo.
    """
    from contratos.models import PrestacaoIntermediaria
    from .services.valor_atualizado import parcelas_em_aberto
    parcelas = parcelas_em_aberto(Parcela.objects.filter(
        contrato__imobiliaria__in=imobs,
    ))
    inters = PrestacaoIntermediaria.objects.filter(
        paga=False, parcela_vinculada__isnull=True, contrato__imobiliaria__in=imobs,
    ).exclude(contrato__status=StatusContrato.CANCELADO).select_related(
        'contrato', 'contrato__comprador',
    )
    if imobiliaria_id:
        parcelas = parcelas.filter(contrato__imobiliaria_id=imobiliaria_id)
        inters = inters.filter(contrato__imobiliaria_id=imobiliaria_id)
    return _CarteiraEmAberto(parcelas, [_LinhaIntermediaria(it, hoje) for it in inters], hoje)


def _conciliacao_saude(request):
    """
    HU-26: consolida a saúde da cobrança no período (KPIs, recebido por origem,
    aging) a partir de HistoricoPagamento, Parcela e ItemRemessa. Somente leitura.
    """
    from django.db.models import Count, Sum
    from .models import Parcela, HistoricoPagamento, StatusBoleto, ItemRemessa

    imobs = _imobs_para_usuario(request.user)
    imobiliaria_id, mes, ano, hoje = _cobranca_filtros(request)

    # ── Recebido no mês (HistoricoPagamento) ──────────────────────────────────
    hist = HistoricoPagamento.objects.filter(
        data_pagamento__year=ano, data_pagamento__month=mes,
        parcela__contrato__imobiliaria__in=imobs,
    )
    if imobiliaria_id:
        hist = hist.filter(parcela__contrato__imobiliaria_id=imobiliaria_id)
    rec_agg = hist.aggregate(total=Count('id'), valor=Sum('valor_pago'))
    recebido_valor = rec_agg['valor'] or Decimal('0.00')
    recebido_qtd = rec_agg['total'] or 0

    # Recebido por origem (PIX = PIX_WEBHOOK; BOLETO_API = cobrança registrada
    # C6/Sicoob; MANUAL agrega manual/antecipação/portal/sistema)
    origem = {'CNAB': Decimal('0.00'), 'PIX': Decimal('0.00'),
              'BOLETO_API': Decimal('0.00'),
              'OFX': Decimal('0.00'), 'MANUAL': Decimal('0.00')}
    for row in hist.values('origem_pagamento').annotate(v=Sum('valor_pago')):
        v = row['v'] or Decimal('0.00')
        o = row['origem_pagamento']
        if o == 'CNAB':
            origem['CNAB'] += v
        elif o == 'PIX_WEBHOOK':
            origem['PIX'] += v
        elif o == 'BOLETO_API':
            origem['BOLETO_API'] += v
        elif o == 'OFX':
            origem['OFX'] += v
        else:
            origem['MANUAL'] += v

    # ── Carteira em aberto (D09) ──────────────────────────────────────────────
    # Visão da carteira: toda obrigação com saldo, com ou sem boleto emitido.
    # A vencer = vencimento hoje ou depois; vencida = antes de hoje. A vencer
    # usa o valor em aberto atual (valor_atual — sem pagamento parcial nesta
    # versão); vencidas e faixas de atraso usam o valor total devido, com
    # juros e multa até hoje (decisão 7, RN-04). Pagas e canceladas ficam de
    # fora.
    from django.db.models import Q
    carteira = _carteira_em_aberto(imobs, imobiliaria_id, hoje)
    zero = Decimal('0.00')

    def _soma(faixa=None, so_com_boleto=False):
        qs, inters = carteira.filtrar(faixa, so_com_boleto=so_com_boleto)
        a = qs.aggregate(total=Count('id'), valor=Sum('valor_atual'))
        return {
            'qtd': (a['total'] or 0) + len(inters),
            'valor': (a['valor'] or zero) + sum((r.valor_atual for r in inters), zero),
        }

    a_vencer = _soma('a_vencer')
    boletos_a_vencer = _soma('a_vencer', so_com_boleto=True)
    vencidas = carteira.vencidas_com_encargos()['vencidas']
    # Total da carteira = a vencer + vencidas (estas com juros e multa,
    # decisão 7), para o total bater com a soma dos dois indicadores.
    total_aberto = {
        'qtd': a_vencer['qtd'] + vencidas['qtd'],
        'valor': a_vencer['valor'] + vencidas['valor'],
    }

    # Aguardando geração (D08/D09): obrigações elegíveis sem boleto da
    # competência, pela MESMA seleção do Passo 1 e da prévia da geração.
    from .services.geracao_boletos_service import GeracaoBoletosService
    kpi_ger = GeracaoBoletosService().obter_conferencia(
        imobiliarias=imobs, imobiliaria_id=imobiliaria_id,
        quantidade=1, incluir_intermediarias=True, mes=mes, ano=ano,
    )['kpis']
    aguardando = {
        'qtd': (kpi_ger.get('a_gerar') or 0) + (kpi_ger.get('intermediarias') or 0),
        'valor': kpi_ger.get('valor_total') or zero,
    }

    competencia = _conciliacao_competencia(imobs, imobiliaria_id, mes, ano, hoje)

    # ── Tempo de atraso (faixas) — mesma base da tabela de pendências ────────
    # A vencer pelo valor da parcela (ainda sem encargos); as faixas vencidas
    # pelo valor com juros e multa (decisão 7) — somam o total de "Vencidas".
    por_faixa = carteira.vencidas_com_encargos()
    aging = {faixa: (_soma(faixa) if faixa == 'a_vencer' else por_faixa[faixa])
             for faixa in FAIXAS_ATRASO}

    # ── Rejeitados (ItemRemessa REJEITADO) ────────────────────────────────────
    # Só os que ainda pedem ação: parcela não paga e sem item mais novo
    # (reinclusão ATIVA em remessa válida, ou nova rejeição que o substitui).
    from django.db.models import Exists, OuterRef
    from .models import StatusArquivoRemessa
    item_mais_novo = ItemRemessa.objects.filter(
        parcela_id=OuterRef('parcela_id'), pk__gt=OuterRef('pk'),
    ).filter(
        Q(status=ItemRemessa.Status.REJEITADO)
        | Q(status=ItemRemessa.Status.ATIVO, arquivo_remessa__status__in=[
            StatusArquivoRemessa.GERADO,
            StatusArquivoRemessa.ENVIADO,
            StatusArquivoRemessa.PROCESSADO,
        ])
    )
    rejeitados_qs = ItemRemessa.objects.filter(
        status=ItemRemessa.Status.REJEITADO,
        parcela__pago=False,
        parcela__contrato__imobiliaria__in=imobs,
    ).filter(~Exists(item_mais_novo)).select_related('parcela', 'parcela__contrato', 'parcela__contrato__comprador')
    if imobiliaria_id:
        rejeitados_qs = rejeitados_qs.filter(parcela__contrato__imobiliaria_id=imobiliaria_id)
    rejeitados_qtd = rejeitados_qs.count()

    return {
        'mes': mes, 'ano': ano, 'hoje': hoje,
        # Liquidação da competência (RN-02): numerador e denominador.
        'competencia': competencia,
        'pct_conciliado': competencia['pct_conciliado'],
        'sem_titulos': competencia['sem_titulos'],
        'pendente_valor': competencia['aberto_valor'],
        'pendente_qtd': competencia['aberto_qtd'],
        # Fluxo de caixa: recebimentos com data de pagamento no mês.
        'recebido_valor': recebido_valor, 'recebido_qtd': recebido_qtd,
        # Carteira em aberto (D09), todos os vencimentos, posição de hoje.
        'carteira_valor': total_aberto['valor'], 'carteira_qtd': total_aberto['qtd'],
        'carteira_a_vencer': a_vencer,
        'boletos_a_vencer': boletos_a_vencer,
        'aguardando_geracao': aguardando,
        'vencido_valor': vencidas['valor'], 'vencido_qtd': vencidas['qtd'],
        'vencido_valor_atual': vencidas['valor_atual'],
        'vencido_encargos': vencidas['encargos'],
        'rejeitados_qtd': rejeitados_qtd,
        'origem': origem,
        'aging': aging,
        '_carteira': carteira, '_hist_qs': hist, '_rejeitados_qs': rejeitados_qs,
    }


LISTAS_ORIGEM = {
    'competencia': 'Títulos da competência',
    'competencia_liquidados': 'Títulos da competência liquidados até a data de corte',
    'competencia_em_aberto': 'Títulos da competência em aberto na data de corte',
    'recebidos': 'Pagamentos recebidos no período (pela data de pagamento)',
}


def _linhas_origem(s, lista):
    """
    HU-26: linhas de origem de um indicador do fechamento mensal ou da
    movimentação, a partir dos MESMOS querysets que geraram os números.
    Devolve (linhas até LIMITE_PENDENCIAS_TELA, total).
    """
    from django.db.models import BooleanField, Case, Value, When
    if not lista:
        return [], 0
    mes, ano = s['mes'], s['ano']
    if lista == 'recebidos':
        qs = s['_hist_qs'].select_related(
            'parcela', 'parcela__contrato', 'parcela__contrato__comprador',
        ).order_by('data_pagamento', 'id')
        linhas = list(qs[:LIMITE_PENDENCIAS_TELA])
        for h in linhas:
            venc = h.parcela.data_vencimento
            h.outra_competencia = (venc.year, venc.month) != (ano, mes)
        return linhas, qs.count()

    comp = s['competencia']
    titulos, liquidado_q = comp['_titulos'], comp['_liquidado_q']
    if lista == 'competencia_liquidados':
        titulos = titulos.filter(liquidado_q)
    elif lista == 'competencia_em_aberto':
        titulos = titulos.exclude(liquidado_q)
    qs = titulos.annotate(
        liquidado_no_corte=Case(When(liquidado_q, then=Value(True)),
                                default=Value(False), output_field=BooleanField()),
    ).select_related('contrato', 'contrato__comprador').order_by('data_vencimento', 'pk')
    return list(qs[:LIMITE_PENDENCIAS_TELA]), qs.count()


def _qtd_txt(n, singular, plural):
    return f'{n} {singular if n == 1 else plural}'


def _indicadores_conciliacao(s, qs_base):
    """
    HU-26: indicadores da tela, em três blocos (fechamento mensal,
    movimentação financeira e carteira em aberto), cada um com a data de
    corte, a fórmula em texto e o link para as parcelas de origem.

    Só apresenta os números calculados em `_conciliacao_saude` — não refaz
    nenhuma conta.
    """
    from django.urls import reverse
    from core.templatetags.format_filters import moeda
    from .services.geracao_boletos_service import limites_competencia

    mes, ano, hoje = s['mes'], s['ano'], s['hoje']
    comp = s['competencia']
    ini, fim = limites_competencia(mes, ano)
    competencia_txt = f'{mes:02d}/{ano}'
    corte_txt = comp['corte'].strftime('%d/%m/%Y')
    hoje_txt = hoje.strftime('%d/%m/%Y')
    periodo_txt = f'{ini:%d/%m/%Y} a {fim:%d/%m/%Y}'
    url = reverse('financeiro:painel_conciliacao_saude') + qs_base

    def _lista(nome):
        return f'{url}&lista={nome}#pendencias'

    def _faixa(nome):
        return f'{url}&faixa={nome}#pendencias'

    total, liq, aberto = comp['total_valor'], comp['liquidado_valor'], comp['aberto_valor']
    if s['sem_titulos']:
        pct_ind = {
            'titulo': '% liquidado', 'valor': '—', 'tom': 'muted',
            'detalhe': 'Não há títulos nesta competência',
            'formula': f'Nenhum título vence em {competencia_txt}; o percentual não se aplica '
                       '(não é o mesmo que 0% liquidado).',
        }
    else:
        pct_ind = {
            'titulo': '% liquidado', 'valor': f"{s['pct_conciliado']}%", 'tom': 'primary',
            'detalhe': f"{_qtd_txt(comp['liquidado_qtd'], 'título liquidado', 'títulos liquidados')} "
                       f"de {comp['total_qtd']}",
            'formula': f'Liquidado ÷ total da competência = {moeda(liq)} ÷ {moeda(total)} '
                       f"= {s['pct_conciliado']}%",
            'progresso': s['pct_conciliado'],
        }
    pct_ind.update(corte=f'Pagamentos até {corte_txt}', link=_lista('competencia'))

    fechamento = [
        pct_ind,
        {
            'titulo': 'Títulos da competência', 'valor': moeda(total), 'tom': '',
            'detalhe': _qtd_txt(comp['total_qtd'], 'título', 'títulos'),
            'corte': f'Vencimento de {periodo_txt}',
            'formula': f'Soma dos títulos com vencimento de {periodo_txt}, exceto os em aberto de contrato cancelado '
                       f'= {moeda(total)}',
            'link': _lista('competencia'),
        },
        {
            'titulo': 'Liquidados', 'valor': moeda(liq), 'tom': 'success',
            'detalhe': _qtd_txt(comp['liquidado_qtd'], 'título', 'títulos'),
            'corte': f'Pagamentos até {corte_txt}',
            'formula': f'Títulos da competência pagos até {corte_txt}, inclusive antecipados '
                       f'= {moeda(liq)}',
            'link': _lista('competencia_liquidados'),
        },
        {
            'titulo': 'Em aberto', 'valor': moeda(aberto), 'tom': '',
            'detalhe': _qtd_txt(comp['aberto_qtd'], 'título', 'títulos'),
            'corte': f'Posição em {corte_txt}',
            'formula': f'Total da competência − liquidado = {moeda(total)} − {moeda(liq)} '
                       f'= {moeda(aberto)}',
            'link': _lista('competencia_em_aberto'),
        },
    ]

    recebido = {
        'titulo': 'Recebido no mês', 'valor': moeda(s['recebido_valor']), 'tom': 'success',
        'detalhe': _qtd_txt(s['recebido_qtd'], 'pagamento registrado', 'pagamentos registrados'),
        'corte': f'Data de pagamento de {periodo_txt}',
        'formula': f'Soma dos pagamentos com data de {periodo_txt}, de qualquer competência '
                   f"= {moeda(s['recebido_valor'])}",
        'link': _lista('recebidos'),
    }

    av, bav = s['carteira_a_vencer'], s['boletos_a_vencer']
    ag = s['aguardando_geracao']
    corte_carteira = f'Posição de hoje, {hoje_txt}'
    carteira = [
        {
            'titulo': 'Carteira a vencer', 'valor': moeda(av['valor']), 'tom': '',
            'detalhe': _qtd_txt(av['qtd'], 'obrigação', 'obrigações') + ', com ou sem boleto',
            'corte': corte_carteira,
            'formula': f'Soma das obrigações em aberto com vencimento em {hoje_txt} ou depois '
                       f"= {moeda(av['valor'])}",
            'link': _faixa('a_vencer'),
        },
        {
            'titulo': 'Boletos a vencer', 'valor': moeda(bav['valor']), 'tom': '',
            'detalhe': _qtd_txt(bav['qtd'], 'obrigação', 'obrigações') + ' com boleto emitido',
            'corte': corte_carteira,
            'formula': f"Carteira a vencer com boleto emitido = {moeda(bav['valor'])} "
                       f"de {moeda(av['valor'])}",
            'link': _faixa('boletos_a_vencer'),
        },
        {
            'titulo': 'Aguardando geração', 'valor': moeda(ag['valor']), 'tom': '',
            'detalhe': _qtd_txt(ag['qtd'], 'obrigação elegível', 'obrigações elegíveis')
                       + ' sem boleto',
            'corte': f'Competência {competencia_txt}',
            'formula': f'Obrigações da competência {competencia_txt} elegíveis para boleto e '
                       f"ainda sem boleto = {moeda(ag['valor'])}",
            'link': reverse('financeiro:boletos_painel') + qs_base,
            'link_rotulo': 'Ver na Geração de boletos',
        },
        {
            'titulo': 'Vencidas', 'valor': moeda(s['vencido_valor']), 'tom': 'danger',
            'detalhe': _qtd_txt(s['vencido_qtd'], 'obrigação', 'obrigações') + ' com saldo',
            'corte': corte_carteira,
            'formula': f'Soma do valor com juros e multa até {hoje_txt} das obrigações em '
                       f'aberto com vencimento antes de {hoje_txt} = valor atual '
                       f"{moeda(s['vencido_valor_atual'])} + juros e multa "
                       f"{moeda(s['vencido_encargos'])} = {moeda(s['vencido_valor'])}",
            'link': _faixa('vencidas'),
        },
        dict(recebido, formula='O mesmo valor de "Recebido no mês" em Movimentação '
                               f"financeira = {moeda(s['recebido_valor'])}"),
    ]
    return {
        'indicadores_fechamento': fechamento,
        'indicador_recebido': recebido,
        'indicadores_carteira': carteira,
        'periodo_txt': periodo_txt, 'competencia_txt': competencia_txt,
    }


@login_required
def painel_conciliacao_saude(request):
    """
    HU-26: Painel de Conciliação & Saúde da Cobrança.
    KPIs de saúde, recebido por origem, aging, pendências, rejeitados e
    recém-conciliados — somente leitura, reusando as HUs de baixa.
    """
    from urllib.parse import urlencode
    from .services.geracao_boletos_service import CompetenciaInvalida
    imobs = _imobs_para_usuario(request.user)
    try:
        s = _conciliacao_saude(request)
    except CompetenciaInvalida as e:
        return render(request, 'financeiro/cobranca/conciliacao_saude.html',
                      _competencia_erro_ctx(request, imobs, e))

    # Pendências da carteira: mesma base das faixas de atraso (D09), filtrada
    # no servidor pela faixa clicada — o contador e as linhas batem.
    faixa = request.GET.get('faixa') or None
    if faixa not in ROTULOS_FAIXA:
        faixa = None
    carteira = s['_carteira']
    if request.GET.get('formato') == 'csv':
        return _csv_pendencias_carteira(carteira, faixa, s['mes'], s['ano'])

    # Parcelas de origem de um indicador do fechamento ou da movimentação:
    # mesmos querysets que produziram os números (contador = linhas).
    lista = request.GET.get('lista') or None
    if lista not in LISTAS_ORIGEM:
        lista = None
    origem_linhas, origem_total = _linhas_origem(s, lista)
    if lista:
        faixa = None
        pendencias, pendencias_total = [], 0
    else:
        pendencias, pendencias_total = carteira.linhas(faixa, limite=LIMITE_PENDENCIAS_TELA)
    qs_base = '?' + urlencode({
        'imobiliaria': request.GET.get('imobiliaria') or '',
        'mes': s['mes'], 'ano': s['ano'],
    })

    recem = list(
        s['_hist_qs'].select_related(
            'parcela', 'parcela__contrato', 'parcela__contrato__comprador'
        ).order_by('-data_pagamento', '-id')[:12]
    )
    rejeitados = list(s['_rejeitados_qs'].order_by('-id')[:20])

    origem_rows = [
        ('Resposta do banco (CNAB)', s['origem']['CNAB'], '#1D4ED8'),
        ('PIX (webhook)', s['origem']['PIX'], '#22c55e'),
        ('Boleto-API (C6/Sicoob)', s['origem']['BOLETO_API'], '#06B6D4'),
        ('OFX (extrato)', s['origem']['OFX'], '#f59e0b'),
        ('Manual', s['origem']['MANUAL'], '#091426'),
    ]

    context = {
        'imobiliarias': imobs.order_by('nome'),
        'filtro_imobiliaria': request.GET.get('imobiliaria') or '',
        'filtro_mes': s['mes'], 'filtro_ano': s['ano'],
        'hoje': s['hoje'],
        'pct_conciliado': s['pct_conciliado'], 'sem_titulos': s['sem_titulos'],
        'competencia': s['competencia'],
        'recebido_valor': s['recebido_valor'], 'recebido_qtd': s['recebido_qtd'],
        'pendente_valor': s['pendente_valor'], 'pendente_qtd': s['pendente_qtd'],
        'carteira_valor': s['carteira_valor'], 'carteira_qtd': s['carteira_qtd'],
        'carteira_a_vencer': s['carteira_a_vencer'],
        'boletos_a_vencer': s['boletos_a_vencer'],
        'aguardando_geracao': s['aguardando_geracao'],
        'vencido_valor': s['vencido_valor'], 'vencido_qtd': s['vencido_qtd'],
        'rejeitados_qtd': s['rejeitados_qtd'],
        'origem': s['origem'], 'origem_rows': origem_rows, 'aging': s['aging'],
        'pendencias': pendencias, 'pendencias_total': pendencias_total,
        'filtro_faixa': faixa or '', 'rotulo_faixa': ROTULOS_FAIXA.get(faixa, ''),
        'rotulos_faixa': ROTULOS_FAIXA,
        # HU-26: parcelas de origem de um indicador (fechamento/movimentação).
        'lista': lista or '', 'rotulo_lista': LISTAS_ORIGEM.get(lista, ''),
        'origem_linhas': origem_linhas, 'origem_total': origem_total,
        # HU-26: indicadores por bloco, com data de corte, fórmula e link.
        **_indicadores_conciliacao(s, qs_base),
        # D08: querystring da competência/imobiliária para os links da tela.
        'qs_base': qs_base,
        'recem': recem, 'rejeitados': rejeitados,
    }
    return render(request, 'financeiro/cobranca/conciliacao_saude.html', context)


LIMITE_PENDENCIAS_TELA = 200


def _csv_pendencias_carteira(carteira, faixa, mes, ano):
    """CSV de TODAS as pendências da faixa (sem o limite da tela)."""
    import csv
    linhas, _ = carteira.linhas(faixa)
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    sufixo = f'_{faixa}' if faixa else ''
    resp['Content-Disposition'] = (
        f'attachment; filename="pendencias_{mes:02d}-{ano}{sufixo}.csv"'
    )
    resp.write('﻿')
    w = csv.writer(resp, delimiter=';')
    # Decisão 7: valor atual, encargos (juros e multa até hoje) e total.
    w.writerow(['Contrato', 'Comprador', 'Vencimento', 'Atraso (dias)', 'Valor atual',
                'Encargos (juros e multa)', 'Valor total', 'Estado'])

    def _br(v):
        return f'{v:.2f}'.replace('.', ',')
    for r in linhas:
        w.writerow([
            r.contrato.numero_contrato,
            getattr(r.contrato.comprador, 'nome', ''),
            r.data_vencimento.strftime('%d/%m/%Y'),
            r.dias_atraso,
            _br(r.valor_atual), _br(r.valor_encargos), _br(r.total_devido),
            r.get_status_boleto_display(),
        ])
    return resp


@login_required
def api_conciliacao_saude(request):
    """HU-26: KPIs + recebido por origem + buckets de aging (JSON)."""
    from .services.geracao_boletos_service import CompetenciaInvalida
    try:
        s = _conciliacao_saude(request)
    except CompetenciaInvalida as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    comp = s['competencia']

    def _ind(d):
        return {'qtd': d['qtd'], 'valor': float(d['valor'])}
    return JsonResponse({
        'sucesso': True,
        'pct_conciliado': s['pct_conciliado'], 'sem_titulos': s['sem_titulos'],
        'competencia': {
            'corte': comp['corte'].isoformat(),
            'total': float(comp['total_valor']), 'total_qtd': comp['total_qtd'],
            'liquidado': float(comp['liquidado_valor']),
            'liquidado_qtd': comp['liquidado_qtd'],
            'aberto': float(comp['aberto_valor']), 'aberto_qtd': comp['aberto_qtd'],
        },
        'recebido': float(s['recebido_valor']), 'recebido_qtd': s['recebido_qtd'],
        'pendente': float(s['pendente_valor']), 'pendente_qtd': s['pendente_qtd'],
        'carteira': float(s['carteira_valor']), 'carteira_qtd': s['carteira_qtd'],
        'vencido': float(s['vencido_valor']), 'vencido_qtd': s['vencido_qtd'],
        # D09: indicadores separados.
        'indicadores': {
            'carteira_a_vencer': _ind(s['carteira_a_vencer']),
            'boletos_a_vencer': _ind(s['boletos_a_vencer']),
            'aguardando_geracao': _ind(s['aguardando_geracao']),
            'vencidas': {'qtd': s['vencido_qtd'], 'valor': float(s['vencido_valor'])},
            'recebido': {'qtd': s['recebido_qtd'], 'valor': float(s['recebido_valor'])},
        },
        'rejeitados': s['rejeitados_qtd'],
        'origem': {k: float(v) for k, v in s['origem'].items()},
        'aging': {k: {'qtd': b['qtd'], 'valor': float(b['valor'])}
                  for k, b in s['aging'].items()},
    })


# =============================================================================
# DASHBOARD DE CONCILIAÇÃO BANCÁRIA
# =============================================================================

@login_required
def dashboard_conciliacao(request):
    """
    Hub de conciliação bancária — reúne os 3 métodos de baixa:
      1. Retorno CNAB (arquivo do banco)
      2. Extrato OFX
      3. Baixa manual

    Exibe KPIs, fila de boletos pendentes de conciliação e histórico recente.
    """
    from django.db.models import Count, Sum
    from .models import (
        Parcela, HistoricoPagamento, ArquivoRetorno, StatusBoleto,
        ItemRetorno,
    )
    from core.models import Imobiliaria

    # HU-27: só o escopo do usuário (None = staff/superuser, sem restrição)
    imobiliarias = _imobs_para_usuario(request.user).order_by('nome')
    imob_ids = _imob_ids_restritos(request.user)
    imob_id = request.GET.get('imobiliaria')
    periodo = request.GET.get('periodo', '30')  # dias
    try:
        dias = int(periodo)
    except ValueError:
        dias = 30

    desde = timezone.now().date() - timezone.timedelta(days=dias)

    # ── Boletos aguardando conciliação ────────────────────────────────────────
    qs_pendentes = Parcela.objects.filter(
        status_boleto__in=[StatusBoleto.GERADO, StatusBoleto.REGISTRADO, StatusBoleto.VENCIDO],
        pago=False,
    ).select_related('contrato', 'contrato__comprador', 'contrato__imobiliaria', 'conta_bancaria')
    if imob_ids is not None:
        qs_pendentes = qs_pendentes.filter(contrato__imobiliaria_id__in=imob_ids)

    if imob_id:
        qs_pendentes = qs_pendentes.filter(contrato__imobiliaria_id=imob_id)

    _pend_agg = qs_pendentes.aggregate(total=Count('id'), s=Sum('valor_boleto'))
    total_pendentes = _pend_agg['total']
    valor_pendente = _pend_agg['s'] or 0

    # ── Histórico de conciliações (últimos N dias) ────────────────────────────
    qs_hist = HistoricoPagamento.objects.filter(
        data_pagamento__gte=desde,
    ).select_related('parcela', 'parcela__contrato', 'parcela__contrato__comprador')
    if imob_ids is not None:
        qs_hist = qs_hist.filter(parcela__contrato__imobiliaria_id__in=imob_ids)

    if imob_id:
        qs_hist = qs_hist.filter(parcela__contrato__imobiliaria_id=imob_id)

    hist_por_origem = (
        qs_hist.values('origem_pagamento')
        .annotate(total=Count('id'), valor=Sum('valor_pago'))
        .order_by('origem_pagamento')
    )
    # normaliza em dict para template
    origem_stats = {
        'CNAB':      {'total': 0, 'valor': 0},
        'OFX':       {'total': 0, 'valor': 0},
        'MANUAL':    {'total': 0, 'valor': 0},
        'ANTECIPACAO': {'total': 0, 'valor': 0},
    }
    for row in hist_por_origem:
        key = row['origem_pagamento']
        if key in origem_stats:
            origem_stats[key] = {'total': row['total'], 'valor': float(row['valor'] or 0)}

    historico_recente = qs_hist.order_by('-data_pagamento', '-id')[:50]

    # ── Arquivos de retorno CNAB recentes ─────────────────────────────────────
    arquivos_retorno = ArquivoRetorno.objects.filter(
        data_upload__date__gte=desde
    ).select_related('conta_bancaria', 'conta_bancaria__imobiliaria', 'processado_por')
    if imob_ids is not None:
        arquivos_retorno = arquivos_retorno.filter(conta_bancaria__imobiliaria_id__in=imob_ids)
    arquivos_retorno = arquivos_retorno.order_by('-data_upload')[:10]

    # ── ItemRetornos com erro (não processados) ───────────────────────────────
    itens_erro = ItemRetorno.objects.filter(
        processado=False,
        parcela__isnull=False,
    ).exclude(erro_processamento='').select_related(
        'arquivo_retorno', 'parcela', 'parcela__contrato'
    )
    if imob_ids is not None:
        itens_erro = itens_erro.filter(parcela__contrato__imobiliaria_id__in=imob_ids)
    itens_erro = itens_erro.order_by('-id')[:20]

    context = {
        'total_pendentes': total_pendentes,
        'valor_pendente': valor_pendente,
        'origem_stats': origem_stats,
        'historico_recente': historico_recente,
        'arquivos_retorno': arquivos_retorno,
        'itens_erro': itens_erro,
        'imobiliarias': imobiliarias,
        'imob_id': imob_id or '',
        'periodo': str(dias),
        'parcelas_pendentes': qs_pendentes.order_by('data_vencimento')[:100],
        'today': timezone.localdate(),
    }
    return render(request, 'financeiro/conciliacao/dashboard.html', context)


# =============================================================================
# VIEWS DE ARQUIVO DE RETORNO
# =============================================================================

@login_required
def listar_arquivos_retorno(request):
    """
    Lista os arquivos de resposta do banco (retorno CNAB), com filtro por conta,
    banco, status e pendência, e o contador de recusas e divergências de cada um.
    """
    from .models import ArquivoRetorno
    from .services import bancos as _bancos
    from .services.retorno_situacao import anotar_contadores

    imobs = _imobs_para_usuario(request.user)
    arquivos = anotar_contadores(ArquivoRetorno.objects.select_related(
        'conta_bancaria', 'conta_bancaria__imobiliaria', 'processado_por'
    ).filter(
        conta_bancaria__imobiliaria__in=imobs
    )).order_by('-data_upload')

    # Filtros
    conta_id = (request.GET.get('conta') or '').strip()
    banco = (request.GET.get('banco') or '').strip()
    status = (request.GET.get('status') or '').strip()
    pendencia = (request.GET.get('pendencia') or '').strip()

    if conta_id.isdigit():
        arquivos = arquivos.filter(conta_bancaria_id=int(conta_id))
    if banco:
        arquivos = arquivos.filter(conta_bancaria__banco=banco)
    if status:
        arquivos = arquivos.filter(status=status)
    if pendencia == 'recusas':
        arquivos = arquivos.filter(n_recusados__gt=0)
    elif pendencia == 'divergencias':
        arquivos = arquivos.filter(n_divergencias__gt=0)
    elif pendencia == 'valor_divergente':
        arquivos = arquivos.filter(n_valor_divergente__gt=0)

    contas = ContaBancaria.objects.filter(
        imobiliaria__in=imobs, arquivos_retorno__isnull=False,
    ).select_related('imobiliaria').distinct().order_by('imobiliaria__nome', 'banco', 'descricao')
    bancos_disponiveis = sorted(
        {c.banco for c in contas if c.banco},
    )
    bancos_opcoes = [(cod, f'{cod} — {_bancos.nome(cod)}') for cod in bancos_disponiveis]

    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(arquivos, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'arquivos': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'contas_bancarias': contas,
        'bancos_opcoes': bancos_opcoes,
        'filtro_conta': conta_id,
        'filtro_banco': banco,
        'filtro_status': status,
        'filtro_pendencia': pendencia,
        'filtros_ativos': bool(conta_id or banco or status or pendencia),
    }
    return render(request, 'financeiro/cnab/listar_retornos.html', context)


@login_required
def detalhe_arquivo_retorno(request, hid):
    """Exibe detalhes de um arquivo de retorno"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRetorno

    arquivo = get_object_or_404(
        ArquivoRetorno.objects.select_related(
            'conta_bancaria', 'conta_bancaria__imobiliaria', 'processado_por'
        ).prefetch_related(
            'itens', 'itens__parcela', 'itens__parcela__contrato',
            'itens__parcela__contrato__comprador',
            'itens__parcelas_candidatas', 'itens__parcelas_candidatas__contrato',
            'itens__parcelas_candidatas__contrato__comprador',
        ),
        pk=pk
    )
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    from .services.retorno_situacao import (
        ALERTA_VALOR_DIVERGENTE, SITUACOES, VALOR_DIVERGENTE, contar_situacoes, orientar_item,
    )

    # Situação de cada registro, com o motivo e a ação indicada
    todos = list(arquivo.itens.all())
    registros = [(item, orientar_item(item)) for item in todos]
    contagem = contar_situacoes(arquivo.itens.all())
    situacao = (request.GET.get('situacao') or '').strip().upper()
    if situacao not in SITUACOES and situacao != VALOR_DIVERGENTE:
        situacao = ''
    if situacao == VALOR_DIVERGENTE:
        # Decisão 6: alerta, não situação — o registro mantém a sua situação.
        registros = [(i, o) for i, o in registros if o['alerta_valor']]
    elif situacao:
        registros = [(i, o) for i, o in registros if o['situacao'] == situacao]
    filtros_situacao = [
        {'chave': k, 'rotulo': v['rotulo'], 'cor': v['cor'], 'icone': v['icone'], 'quantidade': contagem[k]}
        for k, v in SITUACOES.items() if contagem[k]
    ]
    if contagem[VALOR_DIVERGENTE]:
        filtros_situacao.append({
            'chave': VALOR_DIVERGENTE, 'rotulo': ALERTA_VALOR_DIVERGENTE['rotulo'],
            'cor': ALERTA_VALOR_DIVERGENTE['cor'], 'icone': ALERTA_VALOR_DIVERGENTE['icone'],
            'quantidade': contagem[VALOR_DIVERGENTE],
        })
    if situacao == VALOR_DIVERGENTE:
        filtro_situacao_rotulo = ALERTA_VALOR_DIVERGENTE['rotulo']
    else:
        filtro_situacao_rotulo = SITUACOES[situacao]['rotulo'] if situacao else ''

    context = {
        'arquivo': arquivo,
        'itens': todos,
        'registros': registros,
        'contagem': contagem,
        'filtros_situacao': filtros_situacao,
        'filtro_situacao': situacao,
        'filtro_situacao_rotulo': filtro_situacao_rotulo,
        'itens_aguardando_conciliacao': [i for i in todos if i.aguardando_conciliacao],
    }
    return render(request, 'financeiro/cnab/detalhe_retorno.html', context)


@login_required
@require_POST
def conciliar_item_retorno(request, item_id):
    """
    D16 — conciliação manual de um registro de retorno com nosso número ambíguo.

    POST parcela_id: um dos boletos candidatos do registro. Registro ou boleto
    fora das imobiliárias do usuário → 404. A ocorrência do registro é aplicada
    só no boleto escolhido, com LogAuditoria; uma segunda confirmação não
    altera nada (409).
    """
    from .models import ItemRetorno
    from .services.cnab_service import ConciliacaoRetornoErro, conciliar_item_retorno_manual

    imobs = _imobs_para_usuario(request.user)
    item = get_object_or_404(
        ItemRetorno.objects.select_related('arquivo_retorno__conta_bancaria'),
        pk=item_id, arquivo_retorno__conta_bancaria__imobiliaria__in=imobs,
    )
    parcela_id = (request.POST.get('parcela_id') or '').strip()
    if not parcela_id.isdigit():
        return JsonResponse({'sucesso': False, 'erro': 'Selecione o boleto correspondente.'}, status=400)
    parcela = get_object_or_404(
        Parcela.objects.select_related('contrato'),
        pk=int(parcela_id),
        contrato__imobiliaria__in=imobs,
        conta_bancaria_id=item.arquivo_retorno.conta_bancaria_id,
    )
    if _conta_fora_da_edicao(request.user, item.arquivo_retorno.conta_bancaria):
        return _negar_edicao_json(request, 'conciliar item de retorno sem pode_editar')

    ip = ip_do_cliente(request)
    try:
        conciliar_item_retorno_manual(
            item_id=item.pk, parcela_id=parcela.pk, usuario=request.user, ip=ip,
        )
    except ConciliacaoRetornoErro as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=409)
    except Exception:
        logger.exception('Retorno CNAB: falha na conciliação manual do item pk=%s', item.pk)
        return JsonResponse(
            {'sucesso': False, 'erro': 'Não foi possível concluir a conciliação. Nada foi gravado.'},
            status=500)

    return JsonResponse({
        'sucesso': True,
        'mensagem': (f'Ocorrência aplicada na parcela {parcela.numero_parcela} do contrato '
                     f'{parcela.contrato.numero_contrato}.'),
    })


@login_required
def upload_arquivo_retorno(request):
    """Upload de arquivo de retorno para processamento"""
    from .models import ArquivoRetorno

    # Só contas das imobiliárias em que o usuário pode editar (grupo C):
    # o retorno dá baixa em boletos.
    from core.models import get_imobiliarias_editaveis
    contas = ContaBancaria.objects.filter(
        ativo=True, imobiliaria__in=get_imobiliarias_editaveis(request.user),
    ).select_related('imobiliaria')

    if request.method == 'POST':
        conta_id = request.POST.get('conta_bancaria')
        arquivo_upload = request.FILES.get('arquivo')

        if not conta_id:
            messages.error(request, 'Selecione uma conta bancaria.')
            return redirect('financeiro:upload_retorno')

        if not arquivo_upload:
            messages.error(request, 'Selecione um arquivo para upload.')
            return redirect('financeiro:upload_retorno')

        if not str(conta_id).isdigit():
            from django.http import Http404
            raise Http404
        conta = get_object_or_404(contas, pk=int(conta_id))

        try:
            arquivo_retorno = ArquivoRetorno.objects.create(
                conta_bancaria=conta,
                nome_arquivo=arquivo_upload.name,
            )
            arquivo_retorno.arquivo.save(arquivo_upload.name, arquivo_upload)

            messages.success(
                request,
                f"Arquivo '{arquivo_upload.name}' carregado com sucesso! "
                f"Clique em 'Processar' para realizar a baixa dos boletos."
            )
            return redirect('financeiro:detalhe_retorno', hid=_encode_id(arquivo_retorno.pk))

        except Exception as e:
            logger.exception(f"Erro ao fazer upload do retorno: {e}")
            messages.error(request, f"Erro ao fazer upload: {str(e)}")

        return redirect('financeiro:upload_retorno')

    context = {
        'contas_bancarias': contas,
    }
    return render(request, 'financeiro/cnab/upload_retorno.html', context)


@login_required
@require_POST
def processar_arquivo_retorno(request, hid):
    """Processa um arquivo de retorno (realiza as baixas)"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRetorno
    from .services.cnab_service import CNABService

    arquivo = get_object_or_404(ArquivoRetorno.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if not arquivo.pode_reprocessar:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Todos os registros deste arquivo já foram processados. Nada foi alterado.'
        }, status=400)

    try:
        service = CNABService()
        resultado = service.processar_retorno(arquivo, request.user)

        if resultado.get('sucesso'):
            from .services.retorno_situacao import contar_situacoes
            contagem = contar_situacoes(arquivo.itens.all())
            if resultado.get('registros_erro'):
                mensagem = (f'{resultado.get("registros_processados")} registro(s) aplicados. '
                            f'{resultado.get("registros_erro")} continuam pendentes: veja o que fazer '
                            f'em cada um.')
            else:
                mensagem = 'Todos os registros foram aplicados.'
            return JsonResponse({
                'sucesso': True,
                'mensagem': mensagem,
                'pagamentos_recebidos': contagem['PAGAMENTO_RECEBIDO'],
                'rejeicoes': contagem['RECUSADO'],
                'divergencias': contagem['AGUARDANDO_ESCOLHA'],
                'valor_divergente': contagem['VALOR_DIVERGENTE'],
                'aviso': resultado.get('aviso', ''),
                'total_registros': resultado.get('total_registros'),
                'registros_processados': resultado.get('registros_processados'),
                'registros_erro': resultado.get('registros_erro'),
                'valor_total_pago': str(resultado.get('valor_total_pago')),
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': resultado.get('erro')
            }, status=400)

    except Exception as e:
        logger.exception(f"Erro ao processar retorno: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def download_arquivo_retorno(request, hid):
    """Download do arquivo de retorno"""
    pk = _hid_to_pk(hid)
    from .models import ArquivoRetorno

    arquivo = get_object_or_404(ArquivoRetorno.objects.select_related('conta_bancaria__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, arquivo.conta_bancaria.imobiliaria)

    if not arquivo.arquivo:
        messages.error(request, 'Arquivo nao disponivel para download.')
        return redirect('financeiro:detalhe_retorno', hid=_encode_id(pk))

    try:
        response = FileResponse(
            arquivo.arquivo.open('rb'),
            as_attachment=True,
            filename=arquivo.nome_arquivo
        )
        response['Content-Type'] = 'text/plain'
        return response
    except Exception as e:
        logger.exception(f"Erro ao fazer download do retorno: {e}")
        messages.error(request, 'Erro ao baixar o arquivo.')
        return redirect('financeiro:detalhe_retorno', hid=_encode_id(pk))


# =============================================================================
# VIEWS DE PAGAMENTO E CARNE
# =============================================================================

@login_required
@require_POST
def pagar_parcela_ajax(request, hid):
    """
    Registra o pagamento de uma parcela via AJAX.
    Permite editar juros, multa e desconto manualmente.
    """
    pk = _hid_to_pk(hid)
    from .models import HistoricoPagamento

    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=pk)
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)

    if parcela.pago:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Esta parcela ja esta paga'
        }, status=400)

    try:
        from datetime import date as _date
        # Aceita formulário e corpo JSON (antes o JSON era ignorado e a parcela
        # era baixada com valor R$ 0,00).
        dados = request.POST
        if (request.content_type or '').startswith('application/json'):
            import json as _json
            try:
                dados = _json.loads(request.body or b'{}')
            except ValueError:
                return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)
        data_pagamento_str = str(dados.get('data_pagamento') or '').strip()
        try:
            data_pagamento = _date.fromisoformat(data_pagamento_str) if data_pagamento_str else timezone.localdate()
        except ValueError:
            data_pagamento = timezone.localdate()
        if data_pagamento > timezone.localdate():
            # HU-04 RN-01: data de pagamento não pode ser futura
            return JsonResponse({
                'sucesso': False,
                'erro': 'A data de pagamento não pode ser futura.'
            }, status=400)
        valor_pago = Decimal(str(dados.get('valor_pago') or 0))
        if valor_pago <= 0:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Informe um valor pago válido.'
            }, status=400)
        valor_juros = Decimal(str(dados.get('valor_juros') or 0))
        valor_multa = Decimal(str(dados.get('valor_multa') or 0))
        valor_desconto = Decimal(str(dados.get('valor_desconto') or 0))
        forma_pagamento = dados.get('forma_pagamento') or 'DINHEIRO'
        observacoes = dados.get('observacoes') or ''

        # Atualizar parcela
        parcela.valor_juros = valor_juros
        parcela.valor_multa = valor_multa
        parcela.valor_desconto = valor_desconto
        parcela.pago = True
        parcela.data_pagamento = data_pagamento
        parcela.valor_pago = valor_pago

        if observacoes:
            parcela.observacoes = observacoes

        # Atualizar status do boleto se houver
        if parcela.tem_boleto:
            parcela.status_boleto = StatusBoleto.PAGO
            parcela.data_pagamento_boleto = timezone.now()
            parcela.valor_pago_boleto = valor_pago

        # D33: parcela paga invalida o link público na hora.
        from .services.boleto_publico import invalidar_link
        invalidar_link(parcela)

        # Parcela + histórico + quitação na mesma transação (como no formulário).
        with transaction.atomic():
            parcela.save()
            # Cobrança registrada (Boleto-API): mesma transição para LIQUIDADA
            # da baixa manual pelo formulário (Parcela.registrar_pagamento).
            parcela.liquidar_cobranca_manual(valor_pago)

            # Registrar historico
            HistoricoPagamento.objects.create(
                parcela=parcela,
                data_pagamento=data_pagamento,
                valor_pago=valor_pago,
                valor_parcela=parcela.valor_atual,
                valor_juros=valor_juros,
                valor_multa=valor_multa,
                valor_desconto=valor_desconto,
                forma_pagamento=forma_pagamento,
                observacoes=observacoes,
                origem_pagamento='MANUAL',
            )

            # HU-04: última parcela paga → contrato QUITADO
            parcela.contrato.sincronizar_quitacao()

        return JsonResponse({
            'sucesso': True,
            'mensagem': 'Pagamento registrado com sucesso',
            'parcela_id': parcela.id
        })

    except Exception as e:
        logger.exception(f"Erro ao registrar pagamento: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
@require_GET
def api_calcular_encargos(request, hid):
    """
    Retorna juros, multa e valor total calculados para uma parcela em uma data de pagamento.
    GET /financeiro/parcelas/<hid>/calcular-encargos/?data=YYYY-MM-DD[&valor=1025.00]

    HU-04: é a prévia do registro de pagamento. A composição vem de
    `Parcela.composicao_pagamento`, a mesma conta usada na gravação. Com
    `valor`, devolve também a diferença para o total devido.
    """
    from core.templatetags.format_filters import moeda
    parcela = get_object_or_404(Parcela.objects.select_related('contrato__imobiliaria'), pk=_hid_to_pk(hid))
    verificar_acesso_tenant(request, parcela.contrato.imobiliaria)
    data_str = request.GET.get('data', '')
    try:
        from datetime import date as _date
        if data_str:
            data_ref = _date.fromisoformat(data_str)
        else:
            data_ref = timezone.localdate()
    except ValueError:
        return JsonResponse({'erro': 'Data inválida. Use YYYY-MM-DD.'}, status=400)

    comp = parcela.composicao_pagamento(data_ref)
    resposta = {
        'valor_original': float(parcela.valor_original),
        'valor_atual': float(comp['valor_atual']),
        'data_vencimento': parcela.data_vencimento.isoformat(),
        'juros': float(comp['juros']),
        'multa': float(comp['multa']),
        # Mantido sem o desconto, como o modal da lista de parcelas espera
        'valor_total': float(comp['valor_atual'] + comp['juros'] + comp['multa']),
        'desconto': float(comp['desconto']),
        'total_devido': f"{comp['total_devido']:.2f}",
        'data_futura': data_ref > timezone.localdate(),
        'formatado': {
            'valor_original': moeda(comp['valor_original']),
            'valor_atual': moeda(comp['valor_atual']),
            'juros': moeda(comp['juros']),
            'multa': moeda(comp['multa']),
            'desconto': moeda(comp['desconto']),
            'total_devido': moeda(comp['total_devido']),
        },
    }
    valor_str = request.GET.get('valor', '').strip()
    if valor_str:
        try:
            valor = _parse_decimal_br(valor_str)
        except ValueError:
            valor = None
        diferenca, texto = _diferenca_pagamento(valor, comp['total_devido'])
        resposta.update({
            'valor_informado': moeda(valor) if valor is not None else '',
            'diferenca': f'{diferenca:.2f}' if diferenca is not None else None,
            'diferenca_texto': texto,
        })
    return JsonResponse(resposta)


@login_required
@require_POST
def gerar_carne(request, contrato_id):
    """
    Gera boletos para multiplas parcelas de um contrato (carne).

    IMPORTANTE: Utiliza o método pode_gerar_boleto() do contrato para
    verificar bloqueio por reajuste. Boletos de parcelas de ciclos
    sem reajuste aplicado serão bloqueados.
    """
    import json
    from core.models import ProviderBoleto, PROVIDER_OFFLINE_LEGADO
    from core.templatetags.format_filters import moeda
    from financeiro.models import StatusCobranca
    from financeiro.services.boleto_service import BoletoService

    contrato = get_object_or_404(_contratos_do_usuario(request.user), pk=contrato_id)

    try:
        data = json.loads(request.body)
        parcela_ids = data.get('parcelas', [])
        force = data.get('force', False)
        # HU-07: prévia — mesma classificação da geração, sem emitir nada
        previa = bool(data.get('previa', False))

        if not parcela_ids:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Nenhuma parcela selecionada'
            }, status=400)

        # Buscar parcelas
        parcelas = Parcela.objects.filter(
            pk__in=parcela_ids,
            contrato=contrato,
            pago=False
        ).select_related(
            'contrato',
            'contrato__comprador',
            'contrato__imovel__imobiliaria',
            'contrato__imobiliaria',
            'conta_bancaria',
        ).order_by('numero_parcela')

        if not parcelas.exists():
            return JsonResponse({
                'sucesso': False,
                'erro': 'Nenhuma parcela valida encontrada'
            }, status=400)

        # HU-07: cada parcela sai com uma situação — gerada, existente,
        # bloqueada, aguardando (banco ainda não confirmou) ou erro; na prévia,
        # "a_gerar". Vencimento e valor acompanham para "Ver detalhes".
        resultados = []

        def _item(parcela, situacao, **extra):
            item = {
                'parcela_id': parcela.id,
                'numero_parcela': parcela.numero_parcela,
                'vencimento': parcela.data_vencimento.strftime('%d/%m/%Y'),
                'valor': f'{parcela.valor_atual:.2f}',
                'situacao': situacao,
                'sucesso': situacao in ('gerada', 'existente', 'a_gerar'),
            }
            item.update(extra)
            return item

        def _conta_da_parcela(parcela):
            """Conta da parcela ou a principal ativa da imobiliária."""
            conta = parcela.conta_bancaria
            if not conta:
                imob = contrato.imovel.imobiliaria
                conta = (imob.contas_bancarias.filter(principal=True, ativo=True).first()
                         or imob.contas_bancarias.filter(ativo=True).first())
            return conta

        def _e_offline(conta):
            """Conta que emite pelo motor offline (pyCobrança/CNAB), não pelo gateway."""
            prov = getattr(conta, 'provider', '') or ProviderBoleto.PYCOBRANCA
            return prov in (ProviderBoleto.PYCOBRANCA, PROVIDER_OFFLINE_LEGADO)

        def _registrar_sucesso(parcela, nosso_numero):
            resultados.append(_item(parcela, 'gerada', nosso_numero=nosso_numero))
            if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
                if parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                    contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela

        def _registrar_erro(parcela, motivo):
            resultados.append(_item(parcela, 'erro', erro=motivo))

        # =====================================================================
        # FASE 1 — filtrar elegíveis.
        # BLOQUEIO POR REAJUSTE — fonte única: contrato.pode_gerar_boleto()
        # (mesma regra de HU-03/HU-24). Política do carnê: gera a sequência de
        # parcelas liberadas e PÁRA na primeira bloqueada — as seguintes também
        # estariam bloqueadas por cascata e não são processadas (HU-07: entram no
        # resultado como bloqueadas, para o operador saber o que ficou de fora).
        # `force=True` ignora o bloqueio.
        # =====================================================================
        pares_offline = []   # [(parcela, conta)] → emitidos em 1 lote (/api/boleto/multi)
        pares_registrados = []  # [(parcela, conta)] → gateway Boleto-API, individual
        primeira_bloqueada = None
        for parcela in parcelas:
            existente = parcela.tem_boleto and not force
            if primeira_bloqueada is not None:
                if existente:
                    resultados.append(_item(parcela, 'existente', mensagem='Boleto ja existente',
                                            nosso_numero=parcela.nosso_numero))
                else:
                    resultados.append(_item(
                        parcela, 'bloqueada', bloqueado_reajuste=True,
                        erro=(f'Não processada: a parcela {primeira_bloqueada} está bloqueada '
                              'por reajuste e as seguintes dependem dela.'),
                    ))
                continue

            if not force and hasattr(contrato, 'pode_gerar_boleto'):
                pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
                if not pode_gerar:
                    resultados.append(_item(parcela, 'bloqueada', bloqueado_reajuste=True,
                                            erro=f'Boleto bloqueado: {motivo}'))
                    primeira_bloqueada = parcela.numero_parcela
                    continue  # as próximas entram como bloqueadas (cascata)

            if existente:
                resultados.append(_item(parcela, 'existente', mensagem='Boleto ja existente',
                                        nosso_numero=parcela.nosso_numero))
                continue

            # HU-03: pedido de registro em processamento no banco — não emite de novo
            if parcela.status_cobranca == StatusCobranca.AGUARDANDO_CIP and not force:
                resultados.append(_item(
                    parcela, 'aguardando',
                    erro=('O banco ainda não confirmou o registro deste boleto. '
                          'Consulte a situação na parcela antes de tentar novamente.'),
                ))
                continue

            conta = _conta_da_parcela(parcela)
            if not conta:
                _registrar_erro(parcela, 'Nenhuma conta bancária disponível para gerar boleto')
                continue
            (pares_offline if _e_offline(conta) else pares_registrados).append((parcela, conta))

        if previa:
            a_gerar = sorted((p for p, _ in pares_offline + pares_registrados),
                             key=lambda p: p.numero_parcela)
            itens = sorted(resultados + [_item(p, 'a_gerar') for p in a_gerar],
                           key=lambda r: r['numero_parcela'])
            valor_total = sum((p.valor_atual for p in a_gerar), Decimal('0.00'))
            return JsonResponse({
                'sucesso': True,
                'previa': True,
                'mensagem': 'Prévia: nenhum boleto foi gerado.',
                'quantidade': len(a_gerar),
                'valor_total': f'{valor_total:.2f}',
                'valor_total_formatado': moeda(valor_total),
                'intervalo': {
                    'primeira': a_gerar[0].numero_parcela,
                    'ultima': a_gerar[-1].numero_parcela,
                    'primeiro_vencimento': a_gerar[0].data_vencimento.strftime('%d/%m/%Y'),
                    'ultimo_vencimento': a_gerar[-1].data_vencimento.strftime('%d/%m/%Y'),
                } if a_gerar else None,
                'contagem': {
                    s: sum(1 for r in itens if r['situacao'] == s)
                    for s in ('a_gerar', 'existente', 'bloqueada', 'aguardando', 'erro')
                },
                'resultados': itens,
            })

        # =====================================================================
        # FASE 2a — OFFLINE: o carnê inteiro em UMA chamada /api/boleto/multi
        # (1 requisição para o lote, em vez de N boletos individuais).
        # =====================================================================
        if pares_offline:
            try:
                lote = BoletoService().gerar_boletos_lote(pares_offline)
                ok = set(lote.get('parcelas_ok', []))
                motivos = lote.get('erros_por_parcela') or {}
                for e in lote.get('erros', []):
                    logger.warning('gerar_carne (lote): %s', e)
                for parcela, _conta in pares_offline:
                    if parcela.pk in ok:
                        _registrar_sucesso(parcela, parcela.nosso_numero)
                    else:
                        _registrar_erro(parcela, motivos.get(parcela.pk) or 'Falha ao gerar boleto no lote')
            except Exception as e:
                logger.exception('Erro ao gerar carnê em lote (contrato pk=%s): %s', contrato.pk, e)
                for parcela, _conta in pares_offline:
                    _registrar_erro(parcela, str(e))

        # =====================================================================
        # FASE 2b — REGISTRADO (C6/Sicoob via gateway): individual, cada boleto
        # é registrado no banco (POST /cobranca) — não há emissão em lote.
        # =====================================================================
        for parcela, conta in pares_registrados:
            try:
                resultado = parcela.gerar_boleto(conta_bancaria=conta, force=force, enviar_email=False)
                if resultado and resultado.get('sucesso'):
                    _registrar_sucesso(parcela, resultado.get('nosso_numero'))
                elif resultado and resultado.get('aguardando_confirmacao'):
                    resultados.append(_item(parcela, 'aguardando', erro=resultado.get('erro', '')))
                else:
                    _registrar_erro(parcela, resultado.get('erro') if resultado else 'Erro desconhecido')
            except Exception as e:
                logger.exception('Erro ao gerar boleto parcela pk=%s: %s', parcela.id, e)
                _registrar_erro(parcela, str(e))

        # Salvar atualização do último mês com boleto gerado
        if hasattr(contrato, 'ultimo_mes_boleto_gerado'):
            contrato.save(update_fields=['ultimo_mes_boleto_gerado'])

        resultados.sort(key=lambda r: r['numero_parcela'])
        contagem = {
            s: sum(1 for r in resultados if r['situacao'] == s)
            for s in ('gerada', 'existente', 'bloqueada', 'aguardando', 'erro')
        }
        partes = [f"{contagem['gerada']} boleto(s) gerado(s)"]
        for chave, texto in (('existente', 'já existente(s)'), ('bloqueada', 'bloqueado(s) por reajuste'),
                             ('aguardando', 'aguardando confirmação do banco'), ('erro', 'com erro')):
            if contagem[chave]:
                partes.append(f'{contagem[chave]} {texto}')

        return JsonResponse({
            'sucesso': True,
            'gerados': contagem['gerada'],
            'existentes': contagem['existente'],
            'bloqueados': contagem['bloqueada'],
            'aguardando': contagem['aguardando'],
            'erros': contagem['erro'],
            'total': len(parcela_ids),
            'resultados': resultados,
            # "Repetir falhas": só as parcelas com erro. As existentes não são
            # reenviadas, as bloqueadas dependem do reajuste e as que aguardam
            # dependem da confirmação do banco.
            'parcelas_com_erro': [r['parcela_id'] for r in resultados if r['situacao'] == 'erro'],
            'mensagem': ', '.join(partes) + '.',
        })

    except json.JSONDecodeError:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Dados invalidos'
        }, status=400)
    except Exception as e:
        logger.exception(f"Erro ao gerar carne: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


def _resposta_carne_indisponivel(exc):
    """D19: carnê não montado e nenhuma cobrança nova — oferece o ZIP."""
    return JsonResponse({
        'sucesso': False,
        'erro': str(exc),
        'contingencia_zip': exc.contingencia_zip,
        'parcelas_com_problema': exc.parcelas,
    }, status=409)


@login_required
def download_carne_pdf(request, contrato_id):
    """
    Gera e baixa o carnê em PDF para um contrato.

    POST body JSON:
        parcela_ids: list[int]  — IDs das parcelas a incluir no carnê
        apenas_com_boleto: bool — se True, inclui só parcelas com boleto gerado (padrão False)
        formato: 'pdf' (padrão) | 'zip' — D19: 'zip' é a contingência com os
            PDFs individuais dos boletos já emitidos (não emite nada)

    GET:  retorna JSON com parcelas disponíveis para carnê

    Retorna: application/pdf (ou application/zip) como anexo. Se o carnê não
    puder ser montado sem efeito bancário (pypdf ausente, PDF inválido de uma
    parcela), responde 409 com `contingencia_zip` e as parcelas com problema.
    """
    import json as _json
    from financeiro.services.carne_service import (
        CarneIndisponivel, gerar_carne_pdf, montar_zip_carne,
    )

    contrato = get_object_or_404(_contratos_do_usuario(request.user), pk=contrato_id)

    if request.method == 'GET':
        # Lista parcelas elegíveis
        parcelas = (
            Parcela.objects.filter(contrato=contrato, pago=False, tipo_parcela=TipoParcela.NORMAL)
            .order_by('numero_parcela')
            .values('id', 'numero_parcela', 'data_vencimento', 'valor_atual',
                    'nosso_numero', 'linha_digitavel', 'status_boleto')
        )
        return JsonResponse({
            'parcelas': [
                {
                    **p,
                    'data_vencimento': str(p['data_vencimento']),
                    'valor_atual': str(p['valor_atual']),
                    'tem_boleto': bool(p['nosso_numero']),
                }
                for p in parcelas
            ]
        })

    # POST — gerar PDF
    try:
        body = _json.loads(request.body)
    except _json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido'}, status=400)

    parcela_ids = body.get('parcela_ids', [])
    apenas_com_boleto = body.get('apenas_com_boleto', False)

    if not parcela_ids:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela selecionada'}, status=400)

    if len(parcela_ids) > 60:
        return JsonResponse({'sucesso': False, 'erro': 'Máximo de 60 parcelas por carnê'}, status=400)

    qs = Parcela.objects.filter(
        pk__in=parcela_ids,
        contrato=contrato,
        tipo_parcela=TipoParcela.NORMAL,
    ).select_related('contrato__comprador', 'contrato__imovel', 'contrato__imobiliaria').order_by('numero_parcela')

    if apenas_com_boleto:
        qs = qs.exclude(nosso_numero='')

    parcelas = list(qs)
    if not parcelas:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela válida encontrada'}, status=400)

    # Grupo C: reimprimir é leitura; emitir boleto de parcela sem boleto exige pode_editar.
    if body.get('formato') != 'zip' and _carne_emitiria(parcelas) \
            and _contratos_fora_da_edicao(request.user, [contrato.pk]):
        return _negar_edicao_json(request, 'carnê com emissão sem pode_editar')

    if body.get('formato') == 'zip':
        try:
            conteudo, _, _ = montar_zip_carne(parcelas, contrato)
        except CarneIndisponivel as e:
            return JsonResponse({'sucesso': False, 'erro': str(e)}, status=409)
        response = HttpResponse(conteudo, content_type='application/zip')
        response['Content-Disposition'] = (
            f'attachment; filename="boletos_{contrato.numero_contrato}.zip"'
        )
        return response

    try:
        pdf_bytes = gerar_carne_pdf(parcelas, contrato)
    except CarneIndisponivel as e:
        logger.warning('Carnê PDF contrato %s não montado: %s', contrato_id, e)
        return _resposta_carne_indisponivel(e)
    except Exception as e:
        logger.exception('Erro ao gerar carnê PDF contrato %s: %s', contrato_id, e)
        return JsonResponse({'sucesso': False, 'erro': f'Erro ao gerar PDF: {e}'}, status=500)

    filename = f"carne_{contrato.numero_contrato}_{len(parcelas)}parcelas.pdf"
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_POST
def download_carne_pdf_multiplos(request):
    """
    Gera carnê PDF consolidado para múltiplos contratos.

    POST body JSON:
        contratos: list[{contrato_id: int, parcela_ids: list[int]}]

    Retorna: application/pdf com todos os carnês concatenados; com
    `formato: 'zip'`, os PDFs individuais em ZIP (D19, contingência).
    """
    import json as _json
    from financeiro.services.carne_service import (
        CarneIndisponivel, gerar_carne_multiplos_contratos, montar_zip_carne,
    )

    try:
        body = _json.loads(request.body)
    except _json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido'}, status=400)

    contratos_data = body.get('contratos', [])
    if not contratos_data:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhum contrato informado'}, status=400)

    if len(contratos_data) > 50:
        return JsonResponse({'sucesso': False, 'erro': 'Máximo de 50 contratos por vez'}, status=400)

    # Isolamento: só contratos das imobiliárias do usuário; os demais são
    # tratados como inexistentes (ignorados).
    contratos_qs = Contrato.objects.select_related('comprador', 'imovel', 'imobiliaria')
    imob_ids = _imob_ids_restritos(request.user)
    if imob_ids is not None:
        contratos_qs = contratos_qs.filter(imobiliaria_id__in=imob_ids)

    contratos_parcelas = []
    for item in contratos_data:
        cid = item.get('contrato_id')
        pids = item.get('parcela_ids', [])
        if not cid or not pids:
            continue
        try:
            contrato = contratos_qs.get(pk=cid)
        except Contrato.DoesNotExist:
            continue
        parcelas = Parcela.objects.filter(
            pk__in=pids, contrato=contrato, tipo_parcela=TipoParcela.NORMAL
        ).order_by('numero_parcela')
        contratos_parcelas.append({'contrato': contrato, 'parcelas': parcelas})

    if not contratos_parcelas:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhum dado válido encontrado'}, status=400)

    # Grupo C: emitir boleto (parcela sem boleto) só em contrato editável.
    if body.get('formato') != 'zip':
        emitem = [c['contrato'].pk for c in contratos_parcelas if _carne_emitiria(c['parcelas'])]
        if emitem and _contratos_fora_da_edicao(request.user, emitem):
            return _negar_edicao_json(request, 'carnê múltiplo com emissão sem pode_editar')

    if body.get('formato') == 'zip':
        try:
            conteudo, _, _ = montar_zip_carne(
                [p for c in contratos_parcelas for p in c['parcelas']])
        except CarneIndisponivel as e:
            return JsonResponse({'sucesso': False, 'erro': str(e)}, status=409)
        response = HttpResponse(conteudo, content_type='application/zip')
        response['Content-Disposition'] = (
            f'attachment; filename="boletos_{len(contratos_parcelas)}contratos.zip"'
        )
        return response

    try:
        pdf_bytes = gerar_carne_multiplos_contratos(contratos_parcelas)
    except CarneIndisponivel as e:
        logger.warning('Carnê múltiplos não montado: %s', e)
        return _resposta_carne_indisponivel(e)
    except Exception as e:
        logger.exception('Erro ao gerar carnê multiplos: %s', e)
        return JsonResponse({'sucesso': False, 'erro': f'Erro ao gerar PDF: {e}'}, status=500)

    total = sum(len(list(c['parcelas'])) for c in contratos_parcelas)
    filename = f"carnes_{len(contratos_parcelas)}contratos_{total}parcelas.pdf"
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def api_parcelas_elegibilidade(request, contrato_id):
    """
    Retorna informacoes sobre elegibilidade de geracao de boletos para parcelas.

    Regras de elegibilidade por ciclo de reajuste:
    - Ciclo 1 (parcelas 1-12 para prazo_reajuste_meses=12): Sempre liberado
    - Ciclo 2+ (parcelas 13+): Requer reajuste aplicado para o ciclo
    - tipo_correcao='FIXO': Todas as parcelas liberadas (sem reajuste necessario)

    Retorna lista de parcelas com status de elegibilidade e informacoes do ciclo.
    """
    try:
        return _api_parcelas_elegibilidade_logic(request, contrato_id)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception('api_parcelas_elegibilidade erro contrato_id=%s', contrato_id)
        return JsonResponse({'sucesso': False, 'erro': str(exc)}, status=500)


def _api_parcelas_elegibilidade_logic(request, contrato_id):
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    # Obter todas as parcelas nao pagas
    parcelas = contrato.parcelas.filter(pago=False).order_by('numero_parcela')

    # Verificar se o tipo de correcao e FIXO (sem reajuste necessario)
    tipo_correcao_fixo = contrato.tipo_correcao == TipoCorrecao.FIXO

    # Informacoes do ciclo atual
    prazo_reajuste = contrato.prazo_reajuste_meses or 12
    ciclo_atual = contrato.ciclo_reajuste_atual or 1

    # Reajustes aplicados
    from financeiro.models import Reajuste
    reajustes_aplicados = set(
        Reajuste.objects.filter(contrato=contrato, aplicado=True)
        .values_list('ciclo', flat=True)
    )

    # Calcular maximo de parcelas disponiveis para geracao
    parcelas_disponiveis = []
    primeiro_ciclo_bloqueado = None
    total_disponiveis = 0
    total_bloqueadas = 0

    for parcela in parcelas:
        ciclo_parcela = contrato.calcular_ciclo_parcela(parcela.numero_parcela)

        # Elegibilidade — FONTE ÚNICA: contrato.pode_gerar_boleto() (mesma regra
        # de HU-03/HU-24 e do gerar_carne). NÃO recalcular aqui: ciclos futuros
        # ainda não vencidos são liberados; só bloqueia reajuste efetivamente
        # pendente (cascata). Garante que o preview concorde com a geração.
        pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
        if not pode_gerar and primeiro_ciclo_bloqueado is None:
            primeiro_ciclo_bloqueado = ciclo_parcela

        if pode_gerar:
            total_disponiveis += 1
        else:
            total_bloqueadas += 1

        parcelas_disponiveis.append({
            'id': parcela.id,
            'numero_parcela': parcela.numero_parcela,
            'data_vencimento': parcela.data_vencimento.strftime('%d/%m/%Y'),
            'valor_atual': float(parcela.valor_atual),
            'ciclo': ciclo_parcela,
            'pode_gerar': pode_gerar,
            'tem_boleto': parcela.tem_boleto,
            'motivo': motivo
        })

    # Calcular informacoes do proximo ciclo de reajuste
    proximo_ciclo_reajuste = None
    if primeiro_ciclo_bloqueado:
        parcela_inicio_ciclo = ((primeiro_ciclo_bloqueado - 1) * prazo_reajuste) + 1
        parcela_fim_ciclo = primeiro_ciclo_bloqueado * prazo_reajuste
        proximo_ciclo_reajuste = {
            'ciclo': primeiro_ciclo_bloqueado,
            'parcela_inicial': parcela_inicio_ciclo,
            'parcela_final': min(parcela_fim_ciclo, contrato.numero_parcelas),
            'mensagem': f"Aplique o reajuste para liberar as parcelas {parcela_inicio_ciclo} a {min(parcela_fim_ciclo, contrato.numero_parcelas)}"
        }

    return JsonResponse({
        'sucesso': True,
        'contrato_id': contrato.id,
        'tipo_correcao': contrato.tipo_correcao,
        'tipo_correcao_fixo': tipo_correcao_fixo,
        'prazo_reajuste_meses': prazo_reajuste,
        'ciclo_atual': ciclo_atual,
        'reajustes_aplicados': list(reajustes_aplicados),
        'total_parcelas_pendentes': parcelas.count(),
        'total_disponiveis': total_disponiveis,
        'total_bloqueadas': total_bloqueadas,
        'proximo_ciclo_reajuste': proximo_ciclo_reajuste,
        'parcelas': parcelas_disponiveis
    })


@login_required
@require_POST
def api_gerar_boletos_parcelas(request):
    """
    Gera boletos para uma lista de parcelas selecionadas individualmente.

    POST JSON: {"parcela_ids": [1, 2, 3], "force": false}
    """
    import json
    try:
        data = json.loads(request.body)
        parcela_ids = [int(x) for x in data.get('parcela_ids', []) if str(x).isdigit()]
        force = bool(data.get('force', False))
    except (ValueError, json.JSONDecodeError) as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)

    if not parcela_ids:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela selecionada'}, status=400)
    if _parcelas_fora_da_edicao(request.user, parcela_ids):
        return _negar_edicao_json(request, 'gerar boletos de parcelas sem pode_editar')

    gerados, bloqueados, erros = 0, 0, 0
    detalhes = []

    # Pre-fetch todas as parcelas em 1 query em vez de N .get() individuais.
    # Isolamento: parcela de outra imobiliária é tratada como inexistente.
    _parcelas_map = {
        p.id: p for p in Parcela.objects.select_related(
            'contrato', 'contrato__imovel', 'contrato__imovel__imobiliaria'
        ).filter(pk__in=parcela_ids, contrato__in=_contratos_do_usuario(request.user))
    }

    for parcela_id in parcela_ids:
        parcela = _parcelas_map.get(parcela_id)
        if parcela is None:
            erros += 1
            detalhes.append({'parcela_id': parcela_id, 'sucesso': False, 'erro': 'Parcela não encontrada'})
            continue

        if parcela.pago:
            detalhes.append({'parcela_id': parcela_id, 'sucesso': False, 'erro': 'Parcela já paga'})
            erros += 1
            continue

        contrato = parcela.contrato
        if not force and hasattr(contrato, 'pode_gerar_boleto'):
            pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
            if not pode_gerar:
                bloqueados += 1
                detalhes.append({'parcela_id': parcela_id, 'sucesso': False, 'bloqueado': True, 'erro': motivo})
                continue

        # Obter conta bancária
        conta_bancaria = None
        try:
            imobiliaria = contrato.imovel.imobiliaria
            conta_bancaria = imobiliaria.contas_bancarias.filter(principal=True, ativo=True).first()
        except Exception:
            pass

        if not conta_bancaria:
            erros += 1
            detalhes.append({'parcela_id': parcela_id, 'sucesso': False, 'erro': 'Nenhuma conta bancária principal configurada'})
            continue

        try:
            resultado = parcela.gerar_boleto(conta_bancaria, force=force, enviar_email=True)
            if resultado and resultado.get('sucesso'):
                gerados += 1
                detalhes.append({
                    'parcela_id': parcela_id,
                    'sucesso': True,
                    'nosso_numero': resultado.get('nosso_numero', ''),
                })
            else:
                erros += 1
                detalhes.append({
                    'parcela_id': parcela_id, 'sucesso': False,
                    'erro': resultado.get('erro', 'Erro desconhecido') if resultado else 'Sem resposta'})
        except Exception as e:
            erros += 1
            logger.exception("Erro ao gerar boleto parcela %s: %s", parcela_id, e)
            detalhes.append({'parcela_id': parcela_id, 'sucesso': False, 'erro': str(e)})

    return JsonResponse({
        'sucesso': True,
        'gerados': gerados,
        'bloqueados': bloqueados,
        'erros': erros,
        'detalhes': detalhes,
    })


@login_required
@require_POST
def api_gerar_boletos_lote(request):
    """
    Gera boletos em lote para multiplos contratos.

    Recebe:
    - contratos: lista de IDs de contratos
    - quantidade: quantidade de boletos por contrato (opcional, padrao=1)
    - force: ignorar bloqueio de reajuste (opcional, padrao=False)

    Respeita a logica de reajuste:
    - Gera apenas parcelas cujo ciclo ja teve reajuste aplicado
    - tipo_correcao='FIXO' permite gerar todas as parcelas
    """
    import json

    try:
        data = json.loads(request.body)
        contrato_ids = data.get('contratos', [])
        quantidade = int(data.get('quantidade', 1))
        force = data.get('force', False)

        if not contrato_ids:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Nenhum contrato selecionado'
            }, status=400)

        if quantidade < 1:
            quantidade = 1
        if _contratos_fora_da_edicao(request.user, [c for c in contrato_ids if str(c).isdigit()]):
            return _negar_edicao_json(request, 'gerar boletos em lote sem pode_editar')

        resultados = []
        total_gerados = 0
        total_bloqueados = 0
        total_erros = 0

        # Pre-fetch todos os contratos ativos em 1 query em vez de N .get() individuais.
        # Isolamento: contrato de outra imobiliária é tratado como inexistente.
        _contratos_map = {
            c.id: c for c in _contratos_do_usuario(request.user).filter(
                pk__in=contrato_ids, status=StatusContrato.ATIVO
            )
        }
        _contratos_to_save = []

        for contrato_id in contrato_ids:
            contrato = _contratos_map.get(contrato_id)
            if contrato is None:
                resultados.append({
                    'contrato_id': contrato_id,
                    'sucesso': False,
                    'erro': 'Contrato nao encontrado ou inativo'
                })
                total_erros += 1
                continue

            # Obter parcelas elegiveis (nao pagas, sem boleto, elegíveis por reajuste)
            parcelas = contrato.parcelas.filter(
                pago=False,
                status_boleto=StatusBoleto.NAO_GERADO
            ).select_related(
                'contrato__comprador',
                'contrato__imovel__imobiliaria',
                'contrato__imobiliaria',
                'conta_bancaria',
            ).order_by('numero_parcela')

            gerados_contrato = 0
            bloqueados_contrato = 0
            parcelas_resultado = []

            for parcela in parcelas[:quantidade + 10]:  # Pegar algumas extras caso algumas sejam bloqueadas
                if gerados_contrato >= quantidade:
                    break

                # Verificar elegibilidade por reajuste
                if not force:
                    pode_gerar, motivo = contrato.pode_gerar_boleto(parcela.numero_parcela)
                    if not pode_gerar:
                        bloqueados_contrato += 1
                        parcelas_resultado.append({
                            'parcela_id': parcela.id,
                            'numero_parcela': parcela.numero_parcela,
                            'sucesso': False,
                            'bloqueado': True,
                            'motivo': motivo
                        })
                        continue

                # Gerar boleto
                try:
                    resultado = parcela.gerar_boleto(enviar_email=False)
                    if resultado and resultado.get('sucesso'):
                        gerados_contrato += 1
                        total_gerados += 1

                        # Atualizar ultimo mes com boleto gerado
                        if parcela.numero_parcela > contrato.ultimo_mes_boleto_gerado:
                            contrato.ultimo_mes_boleto_gerado = parcela.numero_parcela

                        parcelas_resultado.append({
                            'parcela_id': parcela.id,
                            'numero_parcela': parcela.numero_parcela,
                            'sucesso': True,
                            'nosso_numero': resultado.get('nosso_numero')
                        })
                    else:
                        total_erros += 1
                        parcelas_resultado.append({
                            'parcela_id': parcela.id,
                            'numero_parcela': parcela.numero_parcela,
                            'sucesso': False,
                            'erro': resultado.get('erro') if resultado else 'Erro desconhecido'
                        })
                except Exception as e:
                    logger.exception('Erro ao gerar boleto parcela pk=%s em lote: %s', parcela.id, e)
                    total_erros += 1
                    parcelas_resultado.append({
                        'parcela_id': parcela.id,
                        'numero_parcela': parcela.numero_parcela,
                        'sucesso': False,
                        'erro': str(e)
                    })

            # Salvar atualizacao do contrato (acumular para bulk_update ao final)
            if gerados_contrato > 0:
                _contratos_to_save.append(contrato)

            total_bloqueados += bloqueados_contrato

            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': gerados_contrato > 0,
                'gerados': gerados_contrato,
                'bloqueados': bloqueados_contrato,
                'parcelas': parcelas_resultado
            })

        if _contratos_to_save:
            Contrato.objects.bulk_update(_contratos_to_save, ['ultimo_mes_boleto_gerado'])

        return JsonResponse({
            'sucesso': True,
            'total_contratos': len(contrato_ids),
            'total_gerados': total_gerados,
            'total_bloqueados': total_bloqueados,
            'total_erros': total_erros,
            'resultados': resultados,
            'mensagem': f'{total_gerados} boletos gerados em {len(contrato_ids)} contrato(s)'
        })

    except json.JSONDecodeError:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Dados invalidos'
        }, status=400)
    except Exception as e:
        logger.exception(f"Erro ao gerar boletos em lote: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


# =============================================================================
# REAJUSTES DE CONTRATO
# =============================================================================

@login_required
def preview_reajuste_contrato(request, contrato_id):
    """
    Dry-run: calcula o reajuste para o ciclo pendente sem persistir nada.

    GET  → retorna ciclo pendente, índice, período de referência, % acumulado
           e tabela detalhada por parcela (valor atual → valor novo).

    Parâmetros GET opcionais:
      - ciclo              : forçar ciclo específico (padrão: ciclo pendente)
      - desconto_percentual: desconto em p.p. sobre o índice
      - desconto_valor     : desconto fixo em R$ por parcela
    """
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    try:
        ciclo = request.GET.get('ciclo')
        if ciclo:
            ciclo = int(ciclo)
        else:
            ciclo = Reajuste.calcular_ciclo_pendente(contrato)

        if not ciclo:
            return JsonResponse({
                'sucesso': False,
                'ciclo_pendente': None,
                'mensagem': 'Nenhum reajuste pendente para este contrato.',
            })

        desconto_percentual = request.GET.get('desconto_percentual') or None
        desconto_valor = request.GET.get('desconto_valor') or None

        resultado = Reajuste.preview_reajuste(
            contrato, ciclo,
            desconto_percentual=desconto_percentual,
            desconto_valor=desconto_valor,
        )

        if 'erro' in resultado:
            return JsonResponse({
                'sucesso': False,
                'ciclo_pendente': ciclo,
                'erro': resultado['erro'],
                'indice_tipo': resultado.get('indice_tipo', ''),
                'periodo_referencia_inicio': resultado.get('periodo_referencia_inicio', ''),
                'periodo_referencia_fim': resultado.get('periodo_referencia_fim', ''),
                'parcela_inicial': resultado.get('parcela_inicial', ''),
                'parcela_final': resultado.get('parcela_final', ''),
            })

        # Serializar datas e Decimals para JSON
        parcelas_json = []
        for p in resultado['parcelas']:
            parcelas_json.append({
                'numero_parcela': p['numero_parcela'],
                'data_vencimento': p['data_vencimento'].strftime('%d/%m/%Y'),
                'valor_atual': float(p['valor_atual']),
                'valor_novo': float(p['valor_novo']),
                'diferenca': float(p['diferenca']),
                'tem_boleto': p['tem_boleto'],
            })

        return JsonResponse({
            'sucesso': True,
            'ciclo_pendente': ciclo,
            'indice_tipo': resultado['indice_tipo'],
            'periodo_referencia_inicio': resultado['periodo_referencia_inicio'].strftime('%b/%Y'),
            'periodo_referencia_fim': resultado['periodo_referencia_fim'].strftime('%b/%Y'),
            'percentual_bruto': float(resultado['percentual_bruto']),
            'spread': float(resultado['spread']),
            'percentual_bruto_com_spread': float(resultado['percentual_bruto_com_spread']),
            'desconto_percentual': float(resultado['desconto_percentual']),
            'desconto_valor': float(resultado['desconto_valor']),
            'percentual_liquido': float(resultado['percentual_liquido']),
            'percentual_final': float(resultado['percentual_final']),
            'piso': float(resultado['piso']) if resultado['piso'] is not None else None,
            'teto': float(resultado['teto']) if resultado['teto'] is not None else None,
            'piso_ativado': resultado['piso_ativado'],
            'teto_ativado': resultado['teto_ativado'],
            'parcela_inicial': resultado['parcela_inicial'],
            'parcela_final': resultado['parcela_final'],
            'parcelas': parcelas_json,
            'total_parcelas': resultado['total_parcelas'],
            'valor_anterior_total': float(resultado['valor_anterior_total']),
            'valor_novo_total': float(resultado['valor_novo_total']),
            'diferenca_total': float(resultado['diferenca_total']),
            'boletos_emitidos': resultado['boletos_emitidos'],
            'boletos_a_cancelar': [b['numero_parcela'] for b in resultado['boletos_a_cancelar']],
            'ajuste_manual': resultado['ajuste_manual'],
        })

    except Exception as e:
        logger.exception(f"Erro no preview de reajuste: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


def _resumo_impacto_reajuste(preview):
    """
    Impacto consolidado da prévia (HU-05), com o rótulo conforme o sinal.

    Os valores vêm do próprio `preview_reajuste` — a mesma conta que a
    aplicação grava; aqui só se escolhe o texto ("Acréscimo"/"Redução").
    """
    if not preview or 'erro' in preview:
        return None

    def _variacao(valor):
        if valor > 0:
            return {'rotulo': 'Acréscimo', 'valor': valor, 'sinal': '+'}
        if valor < 0:
            return {'rotulo': 'Redução', 'valor': -valor, 'sinal': '−'}
        return {'rotulo': 'Variação', 'valor': Decimal('0'), 'sinal': ''}

    parcelas = _variacao(preview['diferenca_total'])
    inter = _variacao(preview.get('diferenca_inter_total') or Decimal('0'))
    total = _variacao(
        preview['diferenca_total'] + (preview.get('diferenca_inter_total') or Decimal('0')))
    valores_novos = {p['valor_novo'] for p in preview['parcelas']}
    return {
        'parcelas': parcelas,
        'intermediarias': inter,
        'total': total,
        'soma_antes': preview['valor_anterior_total'] + (preview.get('valor_inter_anterior_total') or 0),
        'soma_depois': preview['valor_novo_total'] + (preview.get('valor_inter_novo_total') or 0),
        # Valor por parcela quando todas ficam iguais (ex.: 36 × R$ 1.045,00)
        'valor_unico': valores_novos.pop() if len(valores_novos) == 1 else None,
    }


def _composicao_reajuste(contrato, ciclo, preview):
    """
    Explica como o percentual da prévia foi formado (HU-05): ajuste manual
    em relação ao índice e o percentual que valeria sem ele.
    """
    if not preview or 'erro' in preview:
        return None

    def _ajuste(valor):
        if not valor:
            return None
        # `desconto_*` positivo reduz; negativo acrescenta (regra do modelo)
        return {'tipo': 'desconto' if valor > 0 else 'acréscimo', 'valor': abs(valor)}

    percentual_sem_ajuste = None
    if preview.get('ajuste_manual'):
        percentual_sem_ajuste = Reajuste.calcular_percentual_ciclo(
            contrato, ciclo)['percentual_final']
    return {
        'ajuste_pp': _ajuste(preview['desconto_percentual']),
        'ajuste_rs': _ajuste(preview['desconto_valor']),
        'percentual_sem_ajuste': percentual_sem_ajuste,
        'percentual_mudou': (
            percentual_sem_ajuste is not None
            and percentual_sem_ajuste != preview['percentual_final']
        ),
    }


@login_required
def aplicar_reajuste_pagina(request, contrato_id):
    """
    Página dedicada para aplicar reajuste em um contrato.

    GET  → calcula o preview server-side e exibe o formulário.
           Query params opcionais: desconto_percentual, desconto_valor, modal=1
    POST → aplica o reajuste e redireciona para o detalhe do contrato.
           Se modal=1 ou X-Requested-With=XMLHttpRequest → retorna JSON.
    """
    contrato = get_object_or_404(_contratos_do_usuario(request.user), pk=contrato_id)
    is_modal = (
        request.GET.get('modal') == '1'
        or request.POST.get('modal') == '1'
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )

    def get_client_ip(req):
        return ip_do_cliente(req)

    if request.method == 'POST':
        ciclo_param = request.POST.get('ciclo')
        desconto_percentual = request.POST.get('desconto_percentual') or None
        desconto_valor = request.POST.get('desconto_valor') or None
        observacoes = request.POST.get('observacoes', '')

        try:
            if not ciclo_param:
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': 'Ciclo de reajuste não informado.'}, status=400)
                messages.error(request, 'Ciclo de reajuste não informado.')
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)

            ciclo = int(ciclo_param)

            # V-09: Validar sequência obrigatória de ciclos (2.9 — não pular ciclos)
            ciclo_esperado = Reajuste.calcular_ciclo_pendente(contrato)
            if ciclo_esperado is None:
                erro_seq = 'Não há ciclos de reajuste pendentes para este contrato.'
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': erro_seq}, status=400)
                messages.error(request, erro_seq)
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)
            if ciclo > ciclo_esperado:
                erro_seq = (
                    f'Sequência incorreta: o ciclo {ciclo_esperado} ainda não foi aplicado. '
                    f'Execute os reajustes em ordem — aplique o ciclo {ciclo_esperado} antes do {ciclo}.'
                )
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': erro_seq}, status=400)
                messages.error(request, erro_seq)
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)
            if ciclo < ciclo_esperado:
                erro_seq = f'Ciclo {ciclo} já foi aplicado anteriormente.'
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': erro_seq}, status=400)
                messages.error(request, erro_seq)
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)

            preview = Reajuste.preview_reajuste(
                contrato, ciclo,
                desconto_percentual=desconto_percentual,
                desconto_valor=desconto_valor,
            )

            if 'erro' in preview:
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': preview['erro']}, status=400)
                messages.error(request, preview['erro'])
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)

            if not contrato.parcelas.filter(
                numero_parcela__gte=preview['parcela_inicial'],
                numero_parcela__lte=preview['parcela_final'],
                pago=False,
            ).exists():
                if is_modal:
                    return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela pendente no intervalo selecionado.'}, status=400)
                messages.error(request, 'Nenhuma parcela pendente no intervalo selecionado.')
                return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)

            reajuste = Reajuste.objects.create(
                contrato=contrato,
                data_reajuste=timezone.now().date(),
                indice_tipo=preview['indice_tipo'],
                percentual=preview['percentual_final'],
                percentual_bruto=preview['percentual_bruto'],
                spread_aplicado=preview['spread'] if preview.get('spread') else None,
                desconto_percentual=Decimal(str(desconto_percentual)) if desconto_percentual else None,
                desconto_valor=Decimal(str(desconto_valor)) if desconto_valor else None,
                piso_aplicado=preview.get('piso'),
                teto_aplicado=preview.get('teto'),
                parcela_inicial=preview['parcela_inicial'],
                parcela_final=preview['parcela_final'],
                ciclo=ciclo,
                periodo_referencia_inicio=preview['periodo_referencia_inicio'],
                periodo_referencia_fim=preview['periodo_referencia_fim'],
                aplicado_manual=True,
                usuario=request.user,
                ip_address=get_client_ip(request),
                observacoes=observacoes,
            )

            resultado = reajuste.aplicar_reajuste()
            registrar_auditoria(
                request, 'REAJUSTE_APLICADO', 'Contrato', contrato.pk,
                f'Ciclo {ciclo}'
            )
            msg = (
                f'Reajuste do ciclo {ciclo} ({preview["percentual_final"]:,.4f}%) '
                f'aplicado em {resultado["parcelas_reajustadas"]} parcela(s).'
            )
            if is_modal:
                return JsonResponse({'sucesso': True, 'mensagem': msg})
            messages.success(request, msg)
            return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

        except Exception as e:
            logger.exception(f'Erro ao aplicar reajuste: {e}')
            if is_modal:
                return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
            messages.error(request, f'Erro ao aplicar reajuste: {e}')
            return redirect('financeiro:aplicar_reajuste', contrato_id=contrato_id)

    # ── GET ──────────────────────────────────────────────────────────────────
    ciclo = Reajuste.calcular_ciclo_pendente(contrato)

    if not ciclo:
        # Verificar se o contrato sequer tem parcelas no ciclo 2
        prazo = contrato.prazo_reajuste_meses or 12
        reajuste_nao_aplicavel = (
            contrato.tipo_correcao != TipoCorrecao.FIXO
            and (contrato.numero_parcelas or 0) <= prazo
        )
        context = {
            'contrato': contrato,
            'sem_pendente': True,
            'reajuste_nao_aplicavel': reajuste_nao_aplicavel,
            'proximo_reajuste': contrato.data_proximo_reajuste,
        }
        tpl = 'financeiro/aplicar_reajuste_partial.html' if is_modal else 'financeiro/aplicar_reajuste.html'
        return render(request, tpl, context)

    desconto_percentual = request.GET.get('desconto_percentual') or None
    desconto_valor = request.GET.get('desconto_valor') or None

    preview = Reajuste.preview_reajuste(
        contrato, ciclo,
        desconto_percentual=desconto_percentual,
        desconto_valor=desconto_valor,
    )

    # Calcular histórico de reajustes já aplicados
    reajustes_anteriores = Reajuste.objects.filter(
        contrato=contrato, aplicado=True
    ).order_by('ciclo')

    context = {
        'contrato': contrato,
        'ciclo': ciclo,
        'preview': preview,
        'impacto': _resumo_impacto_reajuste(preview),
        'composicao': _composicao_reajuste(contrato, ciclo, preview),
        'desconto_percentual': desconto_percentual or '',
        'desconto_valor': desconto_valor or '',
        'reajustes_anteriores': reajustes_anteriores,
        'sem_pendente': False,
        'tem_erro': 'erro' in preview,
        'is_modal': is_modal,
    }
    tpl = 'financeiro/aplicar_reajuste_partial.html' if is_modal else 'financeiro/aplicar_reajuste.html'
    return render(request, tpl, context)


@login_required
@require_POST
def aplicar_reajuste_contrato(request, contrato_id):
    """
    Aplica o reajuste nas parcelas de um contrato.

    Modo automático (recomendado): passa apenas ciclo + desconto opcionais.
      O sistema determina índice, período de referência, % acumulado e parcelas.

    Modo manual (legado): passa indice_tipo + percentual + parcela_inicial/final.

    JSON body:
      - ciclo              : ciclo a aplicar (se omitido, usa o ciclo pendente)
      - desconto_percentual: desconto em p.p. sobre o índice (opcional)
      - desconto_valor     : desconto fixo em R$ por parcela (opcional)
      - observacoes        : texto livre
      --- parâmetros manuais (só usados se ciclo não for informado) ---
      - indice_tipo, percentual, parcela_inicial, parcela_final
    """
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    # V-08: Contratos FIXO não têm reajuste periódico
    if contrato.tipo_correcao == TipoCorrecao.FIXO:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Contratos com índice FIXO são pré-fixados e não possuem reajuste periódico.'
        }, status=400)

    # Capturar IP do usuário
    def get_client_ip(req):
        return ip_do_cliente(req)

    try:
        import json
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST

        observacoes = data.get('observacoes', '')
        desconto_percentual = data.get('desconto_percentual') or None
        desconto_valor = data.get('desconto_valor') or None

        ciclo_param = data.get('ciclo')

        # ── Modo automático ──────────────────────────────────────────────────
        if ciclo_param:
            ciclo = int(ciclo_param)
            # HU-05 RN-03: ciclos em ordem, sem repetir nem pular (mesma regra da tela)
            # (a API permite antecipar o ciclo; por isso valida a sequência
            # pelos reajustes já aplicados, não pela data.)
            aplicados = set(Reajuste.objects.filter(
                contrato=contrato, aplicado=True).values_list('ciclo', flat=True))
            if ciclo < 2:
                return JsonResponse({
                    'sucesso': False,
                    'erro': 'O ciclo 1 não possui reajuste.',
                }, status=400)
            if ciclo in aplicados:
                return JsonResponse({
                    'sucesso': False,
                    'erro': f'Ciclo {ciclo} já foi aplicado anteriormente.',
                }, status=400)
            faltando = [c for c in range(2, ciclo) if c not in aplicados]
            if faltando:
                return JsonResponse({
                    'sucesso': False,
                    'erro': (f'Sequência incorreta: aplique o ciclo {faltando[0]} '
                             f'antes do {ciclo}.'),
                }, status=400)
            preview = Reajuste.preview_reajuste(
                contrato, ciclo,
                desconto_percentual=desconto_percentual,
                desconto_valor=desconto_valor,
            )
            if 'erro' in preview:
                return JsonResponse({'sucesso': False, 'erro': preview['erro']}, status=400)

            reajuste = Reajuste.objects.create(
                contrato=contrato,
                data_reajuste=timezone.now().date(),
                indice_tipo=preview['indice_tipo'],
                percentual=preview['percentual_final'],
                percentual_bruto=preview['percentual_bruto'],
                spread_aplicado=preview['spread'] if preview['spread'] else None,
                desconto_percentual=Decimal(str(desconto_percentual)) if desconto_percentual else None,
                desconto_valor=Decimal(str(desconto_valor)) if desconto_valor else None,
                piso_aplicado=preview['piso'],
                teto_aplicado=preview['teto'],
                parcela_inicial=preview['parcela_inicial'],
                parcela_final=preview['parcela_final'],
                ciclo=ciclo,
                periodo_referencia_inicio=preview['periodo_referencia_inicio'],
                periodo_referencia_fim=preview['periodo_referencia_fim'],
                aplicado_manual=True,
                usuario=request.user,
                ip_address=get_client_ip(request),
                observacoes=observacoes,
            )

        # ── Modo manual (legado) ─────────────────────────────────────────────
        else:
            indice_tipo = data.get('indice_tipo', 'MANUAL')
            percentual = Decimal(str(data.get('percentual', 0)))
            parcela_inicial = int(data.get('parcela_inicial', 1))
            parcela_final = int(data.get('parcela_final', contrato.numero_parcelas))

            if percentual == 0:
                return JsonResponse({'sucesso': False, 'erro': 'O percentual de reajuste nao pode ser zero'}, status=400)
            if parcela_inicial < 1 or parcela_final > contrato.numero_parcelas:
                return JsonResponse({'sucesso': False, 'erro': 'Numeros de parcela invalidos'}, status=400)
            if parcela_inicial > parcela_final:
                return JsonResponse({'sucesso': False, 'erro': 'Parcela inicial deve ser menor ou igual a parcela final'}, status=400)

            ciclo = contrato.ciclo_reajuste_atual + 1

            # `percentual` é gravado líquido (bruto − desconto em p.p.)
            percentual_liq = percentual
            if desconto_percentual:
                percentual_liq = max(Decimal('0'), percentual - Decimal(str(desconto_percentual)))

            reajuste = Reajuste.objects.create(
                contrato=contrato,
                data_reajuste=timezone.now().date(),
                indice_tipo=indice_tipo,
                percentual=percentual_liq,
                percentual_bruto=percentual,
                desconto_percentual=Decimal(str(desconto_percentual)) if desconto_percentual else None,
                desconto_valor=Decimal(str(desconto_valor)) if desconto_valor else None,
                parcela_inicial=parcela_inicial,
                parcela_final=parcela_final,
                ciclo=ciclo,
                aplicado_manual=True,
                usuario=request.user,
                ip_address=get_client_ip(request),
                observacoes=observacoes,
            )

        if not contrato.parcelas.filter(
            numero_parcela__gte=reajuste.parcela_inicial,
            numero_parcela__lte=reajuste.parcela_final,
            pago=False,
        ).exists():
            reajuste.delete()
            return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela pendente no intervalo selecionado'}, status=400)

        resultado = reajuste.aplicar_reajuste()

        return JsonResponse({
            'sucesso': True,
            'mensagem': (
                f'Reajuste de {reajuste.percentual}% aplicado com sucesso em '
                f'{resultado["parcelas_reajustadas"]} parcela(s)'
            ),
            'reajuste_id': reajuste.id,
            'parcelas_afetadas': resultado['parcelas_reajustadas'],
            'ciclo': reajuste.ciclo,
            'percentual_bruto': float(reajuste.percentual_bruto or reajuste.percentual),
            'percentual_liquido': float(reajuste.percentual),
        })

    except ValueError as e:
        return JsonResponse({'sucesso': False, 'erro': f'Valor invalido: {str(e)}'}, status=400)
    except Exception as e:
        logger.exception(f"Erro ao aplicar reajuste: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
def reajustes_pendentes(request):
    """
    Lista todos os contratos ativos com ciclo de reajuste pendente.

    Detecção mês-a-mês (não por dia exato): exibe contratos a partir de
    1 mês antes do aniversário, permitindo aplicar o reajuste assim que
    o índice de referência estiver disponível.

    Para cada contrato calcula: percentual do índice, prestação atual do
    ciclo e estimativa da prestação nova.
    """
    from contratos.models import Contrato as ContratoModel

    contratos_ativos = ContratoModel.objects.filter(
        status=StatusContrato.ATIVO
    ).select_related('comprador', 'imobiliaria', 'imovel').order_by(
        'imobiliaria__nome', 'data_contrato'
    )
    # Isolamento: só contratos das imobiliárias do usuário
    imob_ids = _imob_ids_restritos(request.user)
    if imob_ids is not None:
        contratos_ativos = contratos_ativos.filter(imobiliaria_id__in=imob_ids)

    pendentes = []
    for contrato in contratos_ativos:
        ciclo = Reajuste.calcular_ciclo_pendente(contrato)
        if ciclo is None:
            continue

        prazo = contrato.prazo_reajuste_meses
        parcela_inicial = (ciclo - 1) * prazo + 1
        parcela_final = min(ciclo * prazo, contrato.numero_parcelas)

        # Mesma regra da prévia (índice, spread, piso e teto) — bug 47: a grade
        # somava a taxa da Tabela Price ao índice e tratava piso/teto 0 como
        # "sem limite", divergindo do percentual que a prévia aplica.
        perc = Reajuste.calcular_percentual_ciclo(contrato, ciclo)
        inicio_ref = perc['periodo_referencia_inicio']
        fim_ref = perc['periodo_referencia_fim']
        indice_tipo = perc['indice_tipo']
        percentual = perc['percentual_bruto']
        percentual_final = perc['percentual_final']
        usa_price = perc['usa_tabela_price']
        spread = perc['spread']

        # Prestação atual: valor_atual da 1ª parcela NORMAL do ciclo; a nova
        # vem da prévia, calculada só para a página exibida (abaixo).
        from financeiro.models import Parcela as ParcelaModel  # evita circular
        parcela_ref = ParcelaModel.objects.filter(
            contrato=contrato,
            numero_parcela=parcela_inicial,
            tipo_parcela=TipoParcela.NORMAL,
        ).values('valor_atual').first()
        prestacao_atual = parcela_ref['valor_atual'] if parcela_ref else None
        prestacao_nova = None

        pendentes.append({
            'contrato': contrato,
            'ciclo': ciclo,
            'parcela_inicial': parcela_inicial,
            'parcela_final': parcela_final,
            'periodo_referencia_inicio': inicio_ref,
            'periodo_referencia_fim': fim_ref,
            'indice_tipo': indice_tipo,
            'percentual': percentual_final,        # None = sem dados ainda
            'percentual_bruto': percentual,        # acumulado puro do índice
            'spread': spread,
            'piso': contrato.reajuste_piso,
            'teto': contrato.reajuste_teto,
            'prestacao_atual': prestacao_atual,
            'prestacao_nova': prestacao_nova,
            'usa_price': usa_price,
            'dados_disponiveis': percentual_final is not None,
        })

    # Paginação
    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(pendentes, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    # Prestação nova pelo mesmo cálculo da prévia/aplicação (inclui Price e
    # SAC); só para os contratos da página, porque percorre as parcelas.
    for item in page_obj:
        if not item['dados_disponiveis']:
            continue
        prev = Reajuste.preview_reajuste(item['contrato'], item['ciclo'])
        detalhes = prev.get('parcelas') or []
        if not detalhes:
            continue
        ref = next(
            (d for d in detalhes if d['numero_parcela'] == item['parcela_inicial']),
            detalhes[0],
        )
        item['prestacao_atual'] = ref['valor_atual']
        item['prestacao_nova'] = ref['valor_novo']

    from itertools import groupby
    pendentes_agrupados = []
    for imob_nome, grupo in groupby(list(page_obj), key=lambda x: x['contrato'].imobiliaria.nome):
        pendentes_agrupados.append({
            'imobiliaria': imob_nome,
            'contratos': list(grupo),
        })

    context = {
        'pendentes_agrupados': pendentes_agrupados,
        'total_pendentes': len(pendentes),
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
    }
    return render(request, 'financeiro/reajustes_pendentes.html', context)


@login_required
@require_POST
def aplicar_reajuste_lote(request):
    """
    Aplica reajuste automático em múltiplos contratos de uma vez.

    Corpo JSON:
      - contrato_ids: lista de IDs de contratos (int[])
      - desconto_percentual: desconto em p.p. aplicado a todos (opcional)
      - desconto_valor: desconto em R$ por parcela aplicado a todos (opcional)
      - observacoes: texto livre (opcional)

    Retorna JSON com resumo por contrato: sucesso, erro, parcelas_reajustadas.
    """
    import json

    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
    except (json.JSONDecodeError, Exception):
        return JsonResponse({'sucesso': False, 'erro': 'Corpo da requisição inválido'}, status=400)

    contrato_ids = data.get('contrato_ids', [])
    if not contrato_ids:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhum contrato selecionado'}, status=400)

    desconto_percentual = data.get('desconto_percentual') or None
    desconto_valor = data.get('desconto_valor') or None
    observacoes = data.get('observacoes', 'Reajuste em lote')

    def get_client_ip(req):
        return ip_do_cliente(req)

    # Pre-fetch contratos em 1 query
    _ids_validos = []
    for cid in contrato_ids:
        try:
            _ids_validos.append(int(cid))
        except (ValueError, TypeError):
            pass
    # Isolamento: contrato de outra imobiliária é tratado como não encontrado
    _qs_lote = Contrato.objects.filter(pk__in=_ids_validos)
    _imob_ids_lote = _imob_ids_restritos(request.user)
    if _imob_ids_lote is not None:
        _qs_lote = _qs_lote.filter(imobiliaria_id__in=_imob_ids_lote)
    _contratos_map_lote = {c.id: c for c in _qs_lote}

    resultados = []
    total_ok = 0
    total_erro = 0

    for contrato_id in contrato_ids:
        try:
            _cid_int = int(contrato_id)
        except (ValueError, TypeError):
            resultados.append({'contrato_id': contrato_id, 'sucesso': False, 'erro': 'Contrato não encontrado'})
            total_erro += 1
            continue
        contrato = _contratos_map_lote.get(_cid_int)
        if contrato is None:
            resultados.append({'contrato_id': contrato_id, 'sucesso': False, 'erro': 'Contrato não encontrado'})
            total_erro += 1
            continue

        ciclo = Reajuste.calcular_ciclo_pendente(contrato)
        if ciclo is None:
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': False,
                'erro': 'Nenhum ciclo pendente',
            })
            total_erro += 1
            continue

        try:
            preview = Reajuste.preview_reajuste(
                contrato, ciclo,
                desconto_percentual=desconto_percentual,
                desconto_valor=desconto_valor,
            )
        except Exception as e:
            logger.exception('Erro no preview reajuste contrato %s: %s', contrato_id, e)
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': False,
                'erro': f'Erro no preview: {e}',
            })
            total_erro += 1
            continue

        if 'erro' in preview:
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': False,
                'erro': preview['erro'],
            })
            total_erro += 1
            continue

        if not contrato.parcelas.filter(
            numero_parcela__gte=preview['parcela_inicial'],
            numero_parcela__lte=preview['parcela_final'],
            pago=False,
        ).exists():
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': False,
                'erro': 'Sem parcelas pendentes no intervalo',
            })
            total_erro += 1
            continue

        try:
            reajuste = Reajuste.objects.create(
                contrato=contrato,
                data_reajuste=timezone.now().date(),
                indice_tipo=preview['indice_tipo'],
                percentual=preview['percentual_final'],
                percentual_bruto=preview['percentual_bruto'],
                spread_aplicado=preview['spread'] if preview['spread'] else None,
                desconto_percentual=Decimal(str(desconto_percentual)) if desconto_percentual else None,
                desconto_valor=Decimal(str(desconto_valor)) if desconto_valor else None,
                piso_aplicado=preview['piso'],
                teto_aplicado=preview['teto'],
                parcela_inicial=preview['parcela_inicial'],
                parcela_final=preview['parcela_final'],
                ciclo=ciclo,
                periodo_referencia_inicio=preview['periodo_referencia_inicio'],
                periodo_referencia_fim=preview['periodo_referencia_fim'],
                aplicado_manual=True,
                usuario=request.user,
                ip_address=get_client_ip(request),
                observacoes=observacoes,
            )
            resultado = reajuste.aplicar_reajuste()
            registrar_auditoria(
                request, 'REAJUSTE_APLICADO', 'Contrato', contrato.pk,
                f'Lote ciclo {ciclo}'
            )
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': True,
                'ciclo': ciclo,
                'percentual': float(preview['percentual_final']),
                'parcelas_reajustadas': resultado.get('parcelas_reajustadas', 0),
            })
            total_ok += 1
        except Exception as e:
            logger.exception(f"Erro ao aplicar reajuste em lote no contrato {contrato_id}: {e}")
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': getattr(contrato, 'numero_contrato', str(contrato_id)),
                'sucesso': False,
                'erro': str(e),
            })
            total_erro += 1

    return JsonResponse({
        'sucesso': True,
        'total_processados': len(resultados),
        'total_ok': total_ok,
        'total_erro': total_erro,
        'resultados': resultados,
    })


@login_required
@require_POST
def aplicar_reajuste_informado_lote(request):
    """
    Aplica um percentual INFORMADO pelo usuário em múltiplos contratos.

    Diferente de aplicar_reajuste_lote (que usa o índice calculado),
    este endpoint recebe um percentual_informado fixo e o aplica a todos
    os contratos selecionados — útil para acordos, arredondamentos ou
    quando o índice ainda não está disponível.

    Corpo JSON:
      - contrato_ids: lista de IDs de contratos (int[])
      - percentual_informado: percentual a aplicar (Decimal)
      - desconto_percentual: desconto em p.p. (opcional)
      - desconto_valor: desconto em R$/parcela (opcional)
      - observacoes: texto livre (opcional)
    """
    import json

    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
    except (json.JSONDecodeError, Exception):
        return JsonResponse({'sucesso': False, 'erro': 'Corpo da requisição inválido'}, status=400)

    contrato_ids = data.get('contrato_ids', [])
    if not contrato_ids:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhum contrato selecionado'}, status=400)

    try:
        percentual_informado = Decimal(str(data.get('percentual_informado', '')))
    except Exception:
        return JsonResponse({'sucesso': False, 'erro': 'percentual_informado inválido'}, status=400)

    desconto_percentual = data.get('desconto_percentual') or None
    desconto_valor = data.get('desconto_valor') or None
    observacoes = data.get('observacoes', 'Reajuste informado em lote')

    def get_client_ip(req):
        return ip_do_cliente(req)

    # Pre-fetch contratos em 1 query
    _ids_v2 = []
    for cid in contrato_ids:
        try:
            _ids_v2.append(int(cid))
        except (ValueError, TypeError):
            pass
    # Isolamento: contrato de outra imobiliária é tratado como não encontrado
    _qs_v2 = Contrato.objects.filter(pk__in=_ids_v2)
    _imob_ids_v2 = _imob_ids_restritos(request.user)
    if _imob_ids_v2 is not None:
        _qs_v2 = _qs_v2.filter(imobiliaria_id__in=_imob_ids_v2)
    _contratos_map_v2 = {c.id: c for c in _qs_v2}

    resultados = []
    total_ok = 0
    total_erro = 0

    for contrato_id in contrato_ids:
        try:
            _cid2 = int(contrato_id)
        except (ValueError, TypeError):
            resultados.append({'contrato_id': contrato_id, 'sucesso': False, 'erro': 'Contrato não encontrado'})
            total_erro += 1
            continue
        contrato = _contratos_map_v2.get(_cid2)
        if contrato is None:
            resultados.append({'contrato_id': contrato_id, 'sucesso': False, 'erro': 'Contrato não encontrado'})
            total_erro += 1
            continue

        ciclo = Reajuste.calcular_ciclo_pendente(contrato)
        if ciclo is None:
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': False,
                'erro': 'Nenhum ciclo pendente',
            })
            total_erro += 1
            continue

        inicio_ref, fim_ref = Reajuste.calcular_periodo_referencia(contrato, ciclo)
        prazo = contrato.prazo_reajuste_meses
        parcela_inicial = (ciclo - 1) * prazo + 1
        parcela_final = min(ciclo * prazo, contrato.numero_parcelas)

        # Aplica piso/teto ao percentual informado
        piso = contrato.reajuste_piso if contrato.reajuste_piso is not None else Decimal('-100')
        teto = contrato.reajuste_teto if contrato.reajuste_teto is not None else Decimal('999')
        perc_final = max(piso, min(teto, percentual_informado))

        # Desconto
        desc_pct = Decimal(str(desconto_percentual)) if desconto_percentual else Decimal('0')
        desc_val = Decimal(str(desconto_valor)) if desconto_valor else None
        perc_final = max(piso, perc_final - desc_pct)

        try:
            with transaction.atomic():
                reajuste = Reajuste.objects.create(
                    contrato=contrato,
                    data_reajuste=timezone.now().date(),
                    indice_tipo=contrato.tipo_correcao,
                    percentual=perc_final,
                    percentual_bruto=percentual_informado,
                    desconto_percentual=Decimal(str(desconto_percentual)) if desconto_percentual else None,
                    desconto_valor=desc_val,
                    piso_aplicado=piso if piso != Decimal('-100') else None,
                    teto_aplicado=teto if teto != Decimal('999') else None,
                    parcela_inicial=parcela_inicial,
                    parcela_final=parcela_final,
                    ciclo=ciclo,
                    periodo_referencia_inicio=inicio_ref,
                    periodo_referencia_fim=fim_ref,
                    aplicado_manual=True,
                    usuario=request.user,
                    ip_address=get_client_ip(request),
                    observacoes=observacoes,
                )
                resultado = reajuste.aplicar_reajuste()
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': contrato.numero_contrato,
                'sucesso': True,
                'ciclo': ciclo,
                'percentual': float(perc_final),
                'parcelas_reajustadas': resultado.get('parcelas_reajustadas', 0),
            })
            total_ok += 1
        except Exception as e:
            logger.exception('Erro ao aplicar reajuste informado no contrato %s: %s', contrato_id, e)
            resultados.append({
                'contrato_id': contrato_id,
                'numero_contrato': getattr(contrato, 'numero_contrato', str(contrato_id)),
                'sucesso': False,
                'erro': str(e),
            })
            total_erro += 1

    return JsonResponse({
        'sucesso': True,
        'total_processados': len(resultados),
        'total_ok': total_ok,
        'total_erro': total_erro,
        'resultados': resultados,
    })


@login_required
@require_POST
def excluir_reajuste(request, hid):
    """
    Exclui um reajuste e reverte os valores das parcelas.
    """
    pk = _hid_to_pk(hid)
    reajuste = get_object_or_404(Reajuste, pk=pk)

    try:
        with transaction.atomic():
            contrato = reajuste.contrato

            # Calcular o fator efetivamente aplicado (percentual já inclui teto/piso)
            perc_aplicado = reajuste.percentual
            fator_reajuste = 1 + (perc_aplicado / 100)

            parcelas = contrato.parcelas.filter(
                numero_parcela__gte=reajuste.parcela_inicial,
                numero_parcela__lte=reajuste.parcela_final,
                pago=False
            )

            from contratos.models import PrestacaoIntermediaria
            parcelas_list = list(parcelas)
            if fator_reajuste != 0:
                for parcela in parcelas_list:
                    parcela.valor_atual = (parcela.valor_atual / fator_reajuste).quantize(Decimal('0.01'))
            Parcela.objects.bulk_update(parcelas_list, ['valor_atual'])

            # Reverter intermediárias
            intermediarias = list(contrato.intermediarias.filter(
                paga=False,
                mes_vencimento__gte=reajuste.parcela_inicial,
                mes_vencimento__lte=reajuste.parcela_final,
            ))
            if fator_reajuste != 0:
                for inter in intermediarias:
                    inter.valor_atual = (inter.valor_atual / fator_reajuste).quantize(Decimal('0.01'))
            PrestacaoIntermediaria.objects.bulk_update(intermediarias, ['valor_atual'])

            # Restaurar ciclo_reajuste_atual do contrato
            if contrato.ciclo_reajuste_atual >= reajuste.ciclo:
                contrato.ciclo_reajuste_atual = reajuste.ciclo - 1
                contrato.save(update_fields=['ciclo_reajuste_atual'])

            # Excluir o registro de reajuste
            reajuste.delete()

        return JsonResponse({
            'sucesso': True,
            'mensagem': 'Reajuste excluido e valores revertidos com sucesso'
        })

    except Exception as e:
        logger.exception(f"Erro ao excluir reajuste: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def api_reajuste_detail(request, hid):
    """Retorna JSON completo de um reajuste para os modais Visualizar/Alterar."""
    pk = _hid_to_pk(hid)
    reajuste = get_object_or_404(Reajuste, pk=pk)
    contrato = reajuste.contrato

    parcelas_no_range = contrato.parcelas.filter(
        numero_parcela__gte=reajuste.parcela_inicial,
        numero_parcela__lte=reajuste.parcela_final,
    )
    # 5 queries → 2: aggregate + first
    _range_agg = parcelas_no_range.aggregate(
        total=Count('id'),
        abertas=Count('id', filter=Q(pago=False)),
        valor_original_total=Sum('valor_original', filter=Q(pago=False)),
        valor_atual_total=Sum('valor_atual', filter=Q(pago=False)),
    )
    total_parcelas = _range_agg['total']
    qtd_parcelas_abertas = _range_agg['abertas']
    valor_original_total = _range_agg['valor_original_total'] or Decimal('0')
    valor_atual_total = _range_agg['valor_atual_total'] or Decimal('0')

    primeira_aberta = parcelas_no_range.filter(pago=False).order_by('numero_parcela').first()
    prestacao_atual = float(primeira_aberta.valor_atual) if primeira_aberta else None

    # Ciclos afetados — determina pelo range de parcelas e prazo_reajuste_meses
    prazo = contrato.prazo_reajuste_meses or 12
    ciclo_inicial = ((reajuste.parcela_inicial - 1) // prazo) + 1
    ciclo_final = ((reajuste.parcela_final - 1) // prazo) + 1
    afeta_multiplos_ciclos = ciclo_final > ciclo_inicial

    # Se afeta >1 ciclo: pega a 1ª parcela de cada ciclo afetado dentro do range
    parcelas_por_ciclo = []
    if afeta_multiplos_ciclos:
        for c in range(ciclo_inicial, ciclo_final + 1):
            primeira_num = max(reajuste.parcela_inicial, (c - 1) * prazo + 1)
            if primeira_num > reajuste.parcela_final:
                break
            p = contrato.parcelas.filter(numero_parcela=primeira_num).values(
                'numero_parcela', 'valor_original', 'valor_atual', 'pago', 'data_vencimento'
            ).first()
            if p:
                p['ciclo'] = c
                p['data_vencimento'] = p['data_vencimento'].strftime('%d/%m/%Y') if p['data_vencimento'] else None
                p['valor_original'] = float(p['valor_original']) if p['valor_original'] else None
                p['valor_atual'] = float(p['valor_atual']) if p['valor_atual'] else None
                parcelas_por_ciclo.append(p)

    return JsonResponse({
        'pk': reajuste.pk,
        'contrato': contrato.numero_contrato,
        'contrato_pk': contrato.pk,
        'contrato_hid': _encode_id(contrato.pk),
        'comprador': contrato.comprador.nome,
        'data_reajuste': reajuste.data_reajuste.strftime('%d/%m/%Y'),
        'ciclo': reajuste.ciclo,
        'indice_tipo': reajuste.indice_tipo,
        'percentual_bruto': float(reajuste.percentual_bruto) if reajuste.percentual_bruto is not None else None,
        'percentual': float(reajuste.percentual),
        'spread_aplicado': float(reajuste.spread_aplicado) if reajuste.spread_aplicado else 0,
        'desconto_percentual': float(reajuste.desconto_percentual) if reajuste.desconto_percentual else 0,
        'desconto_valor': float(reajuste.desconto_valor) if reajuste.desconto_valor else 0,
        'piso_aplicado': float(reajuste.piso_aplicado) if reajuste.piso_aplicado is not None else None,
        'teto_aplicado': float(reajuste.teto_aplicado) if reajuste.teto_aplicado is not None else None,
        'parcela_inicial': reajuste.parcela_inicial,
        'parcela_final': reajuste.parcela_final,
        'periodo_referencia_inicio': reajuste.periodo_referencia_inicio.strftime('%m/%Y') if reajuste.periodo_referencia_inicio else None,
        'periodo_referencia_fim': reajuste.periodo_referencia_fim.strftime('%m/%Y') if reajuste.periodo_referencia_fim else None,
        'aplicado': reajuste.aplicado,
        'aplicado_manual': reajuste.aplicado_manual,
        'data_aplicacao': reajuste.data_aplicacao.strftime('%d/%m/%Y %H:%M') if reajuste.data_aplicacao else None,
        'usuario': (reajuste.usuario.get_full_name() or reajuste.usuario.username) if reajuste.usuario else None,
        'observacoes': reajuste.observacoes or '',
        'total_parcelas': total_parcelas,
        'qtd_parcelas_abertas': qtd_parcelas_abertas,
        'prestacao_atual': prestacao_atual,
        'valor_original_total': float(valor_original_total),
        'valor_atual_total': float(valor_atual_total),
        'diferenca_total': float(valor_atual_total - valor_original_total),
        # Resumo por ciclo
        'afeta_multiplos_ciclos': afeta_multiplos_ciclos,
        'ciclo_inicial': ciclo_inicial,
        'ciclo_final': ciclo_final,
        'num_ciclos_afetados': ciclo_final - ciclo_inicial + 1,
        'parcelas_por_ciclo': parcelas_por_ciclo,
    })


@login_required
@require_POST
def alterar_indice_reajuste(request, hid):
    """
    Altera o percentual de um reajuste (entrada manual). O tipo de índice é preservado.
    Se o reajuste já foi aplicado, reverte o fator antigo nas parcelas não pagas
    e reaplica automaticamente com o novo percentual.
    """
    pk = _hid_to_pk(hid)
    import json

    try:
        body = json.loads(request.body)
        novo_perc_raw = body.get('percentual')
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)

    reajuste = get_object_or_404(Reajuste, pk=pk)

    if novo_perc_raw is None or novo_perc_raw == '':
        return JsonResponse({'sucesso': False, 'erro': 'Informe o novo percentual.'}, status=400)

    try:
        novo_percentual = Decimal(str(novo_perc_raw).replace(',', '.'))
    except Exception:
        return JsonResponse({'sucesso': False, 'erro': 'Percentual inválido.'}, status=400)

    if novo_percentual <= Decimal('-100'):
        return JsonResponse({'sucesso': False, 'erro': 'Percentual deve ser maior que -100%.'}, status=400)

    if novo_percentual == reajuste.percentual:
        return JsonResponse({'sucesso': False, 'erro': 'O percentual informado é igual ao atual.'}, status=400)

    try:
        with transaction.atomic():
            contrato = reajuste.contrato

            if reajuste.aplicado:
                # Reverter o fator antigo nas parcelas não pagas do intervalo
                from contratos.models import PrestacaoIntermediaria
                fator_antigo = 1 + (reajuste.percentual / 100)
                parcelas_list = list(contrato.parcelas.filter(
                    numero_parcela__gte=reajuste.parcela_inicial,
                    numero_parcela__lte=reajuste.parcela_final,
                    pago=False,
                ))
                if fator_antigo != 0:
                    for p in parcelas_list:
                        p.valor_atual = (p.valor_atual / fator_antigo).quantize(Decimal('0.01'))
                Parcela.objects.bulk_update(parcelas_list, ['valor_atual'])

                intermediarias = list(contrato.intermediarias.filter(
                    paga=False,
                    mes_vencimento__gte=reajuste.parcela_inicial,
                    mes_vencimento__lte=reajuste.parcela_final,
                ))
                if fator_antigo != 0:
                    for inter in intermediarias:
                        inter.valor_atual = (inter.valor_atual / fator_antigo).quantize(Decimal('0.01'))
                PrestacaoIntermediaria.objects.bulk_update(intermediarias, ['valor_atual'])

                # Atualiza só o percentual (índice preservado) e reaplica
                reajuste.percentual = novo_percentual
                reajuste.percentual_bruto = novo_percentual  # entrada manual: bruto = final
                reajuste.aplicado_manual = True
                reajuste.usuario = request.user
                reajuste.aplicado = False
                reajuste.save()

                resultado = reajuste.aplicar_reajuste()
                if not resultado.get('sucesso'):
                    raise Exception(resultado.get('erro', 'Erro ao reaplicar reajuste.'))
            else:
                reajuste.percentual = novo_percentual
                reajuste.percentual_bruto = novo_percentual
                reajuste.aplicado_manual = True
                reajuste.usuario = request.user
                reajuste.save()

    except Exception as e:
        logger.exception(f"Erro ao alterar reajuste {pk}: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)

    return JsonResponse({
        'sucesso': True,
        'mensagem': f'Percentual atualizado para {float(novo_percentual):+.4f}% (índice {reajuste.indice_tipo} preservado).',
        'novo_indice_tipo': reajuste.indice_tipo,
        'novo_percentual_bruto': float(reajuste.percentual_bruto),
        'novo_percentual': float(reajuste.percentual),
    })


@login_required
def obter_indice_reajuste(request):
    """
    Retorna o percentual do indice de reajuste para um tipo e periodo.
    Parametros GET: tipo_indice, ano, mes
    """
    from contratos.models import IndiceReajuste

    tipo_indice = request.GET.get('tipo_indice', '')
    ano = request.GET.get('ano', timezone.now().year)
    mes = request.GET.get('mes', timezone.now().month)

    try:
        ano = int(ano)
        mes = int(mes)

        indice = IndiceReajuste.objects.filter(
            tipo_indice=tipo_indice,
            ano=ano,
            mes=mes
        ).first()

        if indice:
            return JsonResponse({
                'sucesso': True,
                'percentual': float(indice.valor),  # Campo correto e 'valor', nao 'percentual'
                'valor': float(indice.valor),
                'tipo_indice': indice.tipo_indice,
                'ano': indice.ano,
                'mes': indice.mes,
                'valor_acumulado_12m': float(indice.valor_acumulado_12m) if indice.valor_acumulado_12m else None,
                'valor_acumulado_ano': float(indice.valor_acumulado_ano) if indice.valor_acumulado_ano else None,
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': f'Indice {tipo_indice} nao encontrado para {mes}/{ano}'
            }, status=404)

    except Exception as e:
        logger.exception("Erro ao obter indice reajuste: %s", e)
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def calcular_reajuste_proporcional(request, contrato_id):
    """
    Calcula o percentual de reajuste acumulado proporcional para um contrato.

    O calculo considera:
    - Primeiro mes: proporcional aos dias restantes do mes
    - Meses intermediarios: indice completo
    - Ultimo mes: proporcional aos dias do mes ate a data final

    Parametros GET: tipo_indice (opcional, usa o indice do contrato se nao informado)
    """
    from contratos.models import IndiceReajuste
    from calendar import monthrange

    contrato = get_object_or_404(Contrato, pk=contrato_id)

    try:
        tipo_indice = request.GET.get('tipo_indice', contrato.get_tipo_correcao_display())

        # Determinar periodo do reajuste
        if contrato.data_ultimo_reajuste:
            data_inicio = contrato.data_ultimo_reajuste
        else:
            data_inicio = contrato.data_contrato

        data_fim = timezone.now().date()

        # Se nao passou prazo minimo, retornar 0
        meses_desde = (data_fim.year - data_inicio.year) * 12 + (data_fim.month - data_inicio.month)
        if meses_desde < contrato.prazo_reajuste_meses:
            return JsonResponse({
                'sucesso': False,
                'erro': f'Reajuste ainda nao e necessario. Proximo reajuste em {contrato.prazo_reajuste_meses - meses_desde} mese(s).'
            })

        # Calcular reajuste proporcional
        fator_acumulado = Decimal('1.0')
        detalhes_meses = []

        # Iterar pelos meses do periodo
        mes_atual = data_inicio.month
        ano_atual = data_inicio.year

        while (ano_atual < data_fim.year) or (ano_atual == data_fim.year and mes_atual <= data_fim.month):
            # Buscar indice do mes
            indice = IndiceReajuste.objects.filter(
                tipo_indice=tipo_indice,
                ano=ano_atual,
                mes=mes_atual
            ).first()

            if indice:
                percentual_mes = indice.valor  # Campo correto e 'valor', nao 'percentual'
            else:
                percentual_mes = Decimal('0')

            # Calcular dias do mes
            dias_no_mes = monthrange(ano_atual, mes_atual)[1]

            # Primeiro mes - proporcional
            if ano_atual == data_inicio.year and mes_atual == data_inicio.month:
                dias_considerados = dias_no_mes - data_inicio.day + 1
                proporcao = Decimal(dias_considerados) / Decimal(dias_no_mes)
            # Ultimo mes - proporcional
            elif ano_atual == data_fim.year and mes_atual == data_fim.month:
                dias_considerados = data_fim.day
                proporcao = Decimal(dias_considerados) / Decimal(dias_no_mes)
            # Meses intermediarios - completo
            else:
                dias_considerados = dias_no_mes
                proporcao = Decimal('1.0')

            # Aplicar proporcao ao indice
            percentual_proporcional = percentual_mes * proporcao
            fator_mes = 1 + (percentual_proporcional / 100)
            fator_acumulado *= fator_mes

            detalhes_meses.append({
                'mes': mes_atual,
                'ano': ano_atual,
                'indice_original': float(percentual_mes),
                'dias_considerados': dias_considerados,
                'dias_mes': dias_no_mes,
                'proporcao': float(proporcao),
                'indice_proporcional': float(percentual_proporcional)
            })

            # Avancar para proximo mes
            mes_atual += 1
            if mes_atual > 12:
                mes_atual = 1
                ano_atual += 1

        # Calcular percentual total
        percentual_total = (fator_acumulado - 1) * 100

        return JsonResponse({
            'sucesso': True,
            'percentual_acumulado': float(percentual_total),
            'fator_acumulado': float(fator_acumulado),
            'data_inicio': data_inicio.strftime('%d/%m/%Y'),
            'data_fim': data_fim.strftime('%d/%m/%Y'),
            'tipo_indice': tipo_indice,
            'meses_detalhes': detalhes_meses,
            'total_meses': len(detalhes_meses)
        })

    except Exception as e:
        logger.exception(f"Erro ao calcular reajuste proporcional: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


@login_required
def api_calcular_indice_acumulado(request):
    """
    API para calcular o índice acumulado com detalhes completos.

    Metodologia Cálculo Exato (calculoexato.com.br):
    - Fator = produto de (1 + índice_mensal/100) para cada mês
    - Percentual acumulado = (Fator - 1) * 100
    - Valor atualizado = Valor original * Fator

    Parâmetros GET:
        tipo_indice: Tipo do índice (IPCA, IGPM, etc.)
        ano_inicio: Ano inicial
        mes_inicio: Mês inicial
        ano_fim: Ano final
        mes_fim: Mês final
        proporcional: Se 'true', calcula pro-rata para primeiro/último mês
        valor_original: Valor para simular atualização (opcional)

    Retorno:
        JSON com detalhes completos do cálculo incluindo:
        - fator_acumulado: Fator multiplicador
        - percentual_acumulado: Percentual de correção
        - meses: Lista com detalhes de cada mês
        - calculo_detalhado: Fórmula textual do cálculo
        - valor_atualizado: Se valor_original informado
    """
    from financeiro.services.reajuste_service import ReajusteService
    from datetime import date

    try:
        tipo_indice = request.GET.get('tipo_indice', 'IPCA')
        ano_inicio = int(request.GET.get('ano_inicio', timezone.now().year - 1))
        mes_inicio = int(request.GET.get('mes_inicio', 1))
        ano_fim = int(request.GET.get('ano_fim', timezone.now().year))
        mes_fim = int(request.GET.get('mes_fim', timezone.now().month))
        proporcional = request.GET.get('proporcional', 'false').lower() == 'true'
        valor_original_str = request.GET.get('valor_original', '')

        # Criar datas
        data_inicio = date(ano_inicio, mes_inicio, 1)
        data_fim = date(ano_fim, mes_fim, 1)

        # Validar datas
        if data_inicio > data_fim:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Data inicial deve ser anterior ou igual à data final'
            }, status=400)

        # Calcular usando o serviço
        service = ReajusteService()
        resultado = service.calcular_indice_acumulado_detalhado(
            tipo_indice=tipo_indice,
            data_inicio=data_inicio,
            data_fim=data_fim,
            proporcional=proporcional
        )

        # Se valor original informado, calcular valor atualizado
        if valor_original_str:
            try:
                valor_original = Decimal(valor_original_str.replace(',', '.'))
                fator = Decimal(str(resultado['fator_acumulado']))
                valor_atualizado = valor_original * fator
                resultado['valor_original'] = float(valor_original)
                resultado['valor_atualizado'] = float(valor_atualizado)
                resultado['diferenca'] = float(valor_atualizado - valor_original)
            except (ValueError, TypeError):
                pass

        return JsonResponse(resultado)

    except ValueError as e:
        return JsonResponse({
            'sucesso': False,
            'erro': f'Valor inválido: {str(e)}'
        }, status=400)
    except Exception as e:
        logger.exception(f"Erro ao calcular índice acumulado: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


# =============================================================================
# DASHBOARD CONSOLIDADO DA CONTABILIDADE
# =============================================================================

class DashboardContabilidadeView(LoginRequiredMixin, TemplateView):
    """
    Dashboard consolidado para a Contabilidade.

    Apresenta visão geral de todas as imobiliárias sob gestão,
    com estatísticas consolidadas e alertas importantes.
    """
    template_name = 'financeiro/dashboard_contabilidade.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from core.models import Contabilidade
        from contratos.models import PrestacaoIntermediaria

        hoje = timezone.now().date()

        # Filtro por contabilidade (se usuário tiver acesso restrito)
        contabilidade_id = self.request.GET.get('contabilidade')
        contabilidade_selecionada = None

        # Revisão de acesso B: só as contabilidades e imobiliárias do usuário.
        from core.models import get_contabilidades_usuario
        user = self.request.user
        contabilidades = get_contabilidades_usuario(user)
        if contabilidade_id:
            contabilidade_selecionada = contabilidades.filter(pk=contabilidade_id).first()

        context['contabilidades'] = contabilidades
        context['contabilidade_selecionada'] = contabilidade_selecionada

        # Base querysets
        imobiliarias = _imobs_para_usuario(user)
        if contabilidade_selecionada:
            imobiliarias = imobiliarias.filter(contabilidade=contabilidade_selecionada)

        imobiliaria_ids = imobiliarias.values_list('id', flat=True)

        contratos_qs = Contrato.objects.filter(imobiliaria__in=imobiliaria_ids)
        parcelas_qs = Parcela.objects.filter(contrato__imobiliaria__in=imobiliaria_ids)

        # =========================================================================
        # ESTATÍSTICAS GERAIS
        # =========================================================================
        context['total_imobiliarias'] = imobiliarias.count()

        # Estatísticas de contratos
        stats_contratos = contratos_qs.aggregate(
            total=Count('id'),
            ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
            quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
            cancelados=Count('id', filter=Q(status=StatusContrato.CANCELADO)),
            valor_total=Sum('valor_total'),
        )
        context['stats_contratos'] = stats_contratos

        # Estatísticas de parcelas
        stats_parcelas = parcelas_qs.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
            pendentes=Count('id', filter=Q(pago=False)),
            vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
            valor_total=Sum('valor_atual'),
            valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
            valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
            valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
        )
        context['stats_parcelas'] = stats_parcelas

        # =========================================================================
        # ESTATÍSTICAS POR IMOBILIÁRIA
        # =========================================================================
        # Pre-compute per-imobiliária contract and parcel stats in 2 GROUP BY queries
        contrato_por_imob = {
            row['imobiliaria_id']: row
            for row in contratos_qs.values('imobiliaria_id').annotate(
                total=Count('id'),
                ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
            )
        }
        parcela_por_imob = {
            row['contrato__imobiliaria_id']: row
            for row in parcelas_qs.values('contrato__imobiliaria_id').annotate(
                pendentes=Count('id', filter=Q(pago=False)),
                vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
                valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
                valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
            )
        }

        # Pre-fetch all active contratos + Reajuste records — 2 queries instead of N×M+N
        _todos_ativos = list(contratos_qs.filter(status=StatusContrato.ATIVO))
        _reaj_set = set(
            Reajuste.objects.filter(
                contrato__in=_todos_ativos,
                aplicado=True,
            ).values_list('contrato_id', 'ciclo')
        )
        _bloqueados_por_imob: dict = {}
        _upd_contratos = []
        for _c in _todos_ativos:
            _bloq = _calcular_bloqueio_reajuste(_c, _reaj_set, hoje)
            if _c.bloqueio_boleto_reajuste != _bloq:
                _c.bloqueio_boleto_reajuste = _bloq
                _upd_contratos.append(_c)
            if _bloq:
                _bloqueados_por_imob[_c.imobiliaria_id] = _bloqueados_por_imob.get(_c.imobiliaria_id, 0) + 1
        if _upd_contratos:
            Contrato.objects.bulk_update(_upd_contratos, ['bloqueio_boleto_reajuste'])

        stats_por_imobiliaria = []
        for imob in imobiliarias:
            c = contrato_por_imob.get(imob.id, {})
            p = parcela_por_imob.get(imob.id, {})

            contratos_bloqueados = _bloqueados_por_imob.get(imob.id, 0)

            stats = {
                'imobiliaria': imob,
                'total_contratos': c.get('total', 0),
                'contratos_ativos': c.get('ativos', 0),
                'contratos_bloqueados': contratos_bloqueados,
                'parcelas_pendentes': p.get('pendentes', 0),
                'parcelas_vencidas': p.get('vencidas', 0),
                'valor_pendente': p.get('valor_pendente') or Decimal('0.00'),
                'valor_vencido': p.get('valor_vencido') or Decimal('0.00'),
            }
            stats_por_imobiliaria.append(stats)

        # Ordenar por valor vencido (mais críticos primeiro)
        stats_por_imobiliaria.sort(key=lambda x: x['valor_vencido'], reverse=True)
        context['stats_por_imobiliaria'] = stats_por_imobiliaria

        # =========================================================================
        # CONTRATOS COM REAJUSTE PENDENTE (TODAS IMOBILIÁRIAS)
        # =========================================================================
        contratos_reajuste_pendente = []
        for contrato in contratos_qs.filter(status=StatusContrato.ATIVO):
            if hasattr(contrato, 'data_ultimo_reajuste') and hasattr(contrato, 'prazo_reajuste_meses'):
                data_base = contrato.data_ultimo_reajuste or contrato.data_contrato
                proxima_data_reajuste = data_base + relativedelta(months=contrato.prazo_reajuste_meses)

                if proxima_data_reajuste <= hoje:
                    meses_atraso = (hoje.year - proxima_data_reajuste.year) * 12 + (hoje.month - proxima_data_reajuste.month)
                    contratos_reajuste_pendente.append({
                        'contrato': contrato,
                        'imobiliaria': contrato.imobiliaria,
                        'data_ultimo_reajuste': contrato.data_ultimo_reajuste,
                        'proxima_data_reajuste': proxima_data_reajuste,
                        'meses_atraso': meses_atraso,
                        'tipo_correcao': contrato.get_tipo_correcao_display() if hasattr(contrato, 'get_tipo_correcao_display') else 'N/A',
                    })

        contratos_reajuste_pendente.sort(key=lambda x: x['meses_atraso'], reverse=True)
        context['contratos_reajuste_pendente'] = contratos_reajuste_pendente[:20]
        context['total_reajustes_pendentes'] = len(contratos_reajuste_pendente)

        # =========================================================================
        # ALERTAS E INDICADORES
        # =========================================================================
        # Inadimplência (parcelas vencidas há mais de 30 dias)
        parcelas_inadimplentes = parcelas_qs.filter(
            pago=False,
            data_vencimento__lt=hoje - timedelta(days=30)
        ).count()
        context['parcelas_inadimplentes'] = parcelas_inadimplentes

        # Taxa de inadimplência
        total_parcelas = stats_parcelas['total'] or 1
        taxa_inadimplencia = (parcelas_inadimplentes / total_parcelas) * 100
        context['taxa_inadimplencia'] = round(taxa_inadimplencia, 2)

        # Receita prevista para os próximos 30 dias
        receita_prevista = parcelas_qs.filter(
            pago=False,
            data_vencimento__gte=hoje,
            data_vencimento__lte=hoje + timedelta(days=30)
        ).aggregate(total=Sum('valor_atual'))['total'] or Decimal('0.00')
        context['receita_prevista_30d'] = receita_prevista

        # =========================================================================
        # PRESTAÇÕES INTERMEDIÁRIAS
        # =========================================================================
        intermediarias_qs = PrestacaoIntermediaria.objects.filter(
            contrato__imobiliaria__in=imobiliaria_ids
        )
        stats_intermediarias = intermediarias_qs.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(paga=True)),
            pendentes=Count('id', filter=Q(paga=False)),
            valor_total=Sum('valor'),
            valor_pago=Sum('valor_pago', filter=Q(paga=True)),
            valor_pendente=Sum('valor', filter=Q(paga=False)),
        )
        context['stats_intermediarias'] = stats_intermediarias

        # =========================================================================
        # PERÍODO DO MÊS ATUAL
        # =========================================================================
        primeiro_dia_mes = hoje.replace(day=1)
        if hoje.month == 12:
            ultimo_dia_mes = hoje.replace(day=31)
        else:
            ultimo_dia_mes = hoje.replace(month=hoje.month + 1, day=1) - timedelta(days=1)

        parcelas_mes = parcelas_qs.filter(
            data_vencimento__gte=primeiro_dia_mes,
            data_vencimento__lte=ultimo_dia_mes
        )
        stats_mes = parcelas_mes.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
            pendentes=Count('id', filter=Q(pago=False)),
            valor_total=Sum('valor_atual'),
            valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
            valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        )
        context['stats_mes'] = stats_mes
        context['mes_atual'] = hoje.strftime('%B/%Y')

        return context


@login_required
def api_dashboard_contabilidade(request):
    """
    API para retornar dados do dashboard de contabilidade em JSON.
    Usado para gráficos e atualizações via AJAX.
    """

    hoje = timezone.now().date()

    # Filtro por contabilidade
    contabilidade_id = request.GET.get('contabilidade')
    imobiliarias = _imobs_para_usuario(request.user)  # escopo do usuário (revisão B)
    if contabilidade_id:
        imobiliarias = imobiliarias.filter(contabilidade_id=contabilidade_id)

    imobiliaria_ids = imobiliarias.values_list('id', flat=True)
    parcelas_qs = Parcela.objects.filter(contrato__imobiliaria__in=imobiliaria_ids)
    contratos_qs = Contrato.objects.filter(imobiliaria__in=imobiliaria_ids)

    # Dados para gráficos
    meses = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']

    # Recebimentos por mês (últimos 12 meses) — 1 query com TruncMonth
    inicio_12m = (hoje - relativedelta(months=11)).replace(day=1)
    recebimentos_por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(data_vencimento__gte=inicio_12m).annotate(
            mes=TruncMonth('data_vencimento')
        ).values('mes').annotate(
            recebido=Sum('valor_pago', filter=Q(pago=True)),
            esperado=Sum('valor_atual'),
        ).order_by('mes')
    }
    recebimentos_mensais = {'labels': [], 'recebido': [], 'esperado': []}
    for i in range(11, -1, -1):
        data = hoje - relativedelta(months=i)
        chave = data.replace(day=1)
        row = recebimentos_por_mes.get(chave) or {}
        recebimentos_mensais['labels'].append(f"{meses[data.month-1]}/{data.year % 100}")
        recebimentos_mensais['recebido'].append(float(row.get('recebido') or 0))
        recebimentos_mensais['esperado'].append(float(row.get('esperado') or 0))

    # Distribuição por imobiliária — 1 query com GROUP BY
    cores = ['#1D4ED8', '#047857', '#B42318', '#ffc107', '#0891B2', '#5F6C88', '#fd7e14', '#6610f2']
    imobs_list = list(imobiliarias[:8])
    imob_ids_top8 = [im.id for im in imobs_list]
    dist_por_imob = {
        row['contrato__imobiliaria']: row['total']
        for row in parcelas_qs.filter(
            contrato__imobiliaria__in=imob_ids_top8, pago=False
        ).values('contrato__imobiliaria').annotate(total=Sum('valor_atual'))
    }
    distribuicao_imobiliarias = {'labels': [], 'valores': [], 'cores': []}
    for i, imob in enumerate(imobs_list):
        distribuicao_imobiliarias['labels'].append(imob.nome_fantasia or imob.razao_social[:20])
        distribuicao_imobiliarias['valores'].append(float(dist_por_imob.get(imob.id) or 0))
        distribuicao_imobiliarias['cores'].append(cores[i % len(cores)])

    # Status dos contratos — 1 aggregate em vez de 4 counts
    contrato_counts = contratos_qs.aggregate(
        ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
        quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
        cancelados=Count('id', filter=Q(status=StatusContrato.CANCELADO)),
        suspensos=Count('id', filter=Q(status=StatusContrato.SUSPENSO)),
    )
    status_contratos = {
        'labels': ['Ativos', 'Quitados', 'Cancelados', 'Suspensos'],
        'data': [
            contrato_counts['ativos'],
            contrato_counts['quitados'],
            contrato_counts['cancelados'],
            contrato_counts['suspensos'],
        ],
        'cores': ['#047857', '#1D4ED8', '#B42318', '#5F6C88']
    }

    return JsonResponse({
        'recebimentos_mensais': recebimentos_mensais,
        'distribuicao_imobiliarias': distribuicao_imobiliarias,
        'status_contratos': status_contratos,
    })


# =============================================================================
# VIEWS DE RELATÓRIOS AVANÇADOS
# =============================================================================

def _int_ou_none(valor):
    """Converte um parâmetro de filtro em int; valor inválido vira None (sem filtro)."""
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _dias_previsao_reajustes(valor, padrao=60):
    """
    HU-18: horizonte (dias) do relatório de previsão de reajustes.
    Valor ausente ou inválido usa o padrão; limita a 1..3650 dias.
    """
    dias = _int_ou_none(valor)
    if dias is None:
        return padrao
    return max(1, min(dias, 3650))


def _status_relatorio_a_pagar(request):
    """
    HU-18: situação do relatório "a pagar" (`status=vencidas|a_vencer`; o antigo
    `apenas_vencidas=true` equivale a vencidas). Mesmo valor na tela e na exportação.
    """
    from .services import StatusParcela
    status = (request.GET.get('status') or '').strip()
    if request.GET.get('apenas_vencidas') == 'true':
        status = 'vencidas'
    try:
        return StatusParcela(status)
    except ValueError:
        return StatusParcela.TODAS


def _querystring_filtros(filtros):
    """HU-18: querystring da exportação a partir dos filtros ativos da tela."""
    from urllib.parse import urlencode
    nomes = {'contrato_id': 'contrato', 'imobiliaria_id': 'imobiliaria'}
    return urlencode({nomes.get(k, k): v for k, v in filtros.items() if v not in (None, '', False)})


def _filtrar_posicao_por_status(relatorio, status):
    """
    HU-18: filtro de situação da posição de contratos, igual na tela e na
    exportação; os totais são refeitos sobre as linhas que ficaram.
    """
    from .services import RelatorioService
    if status:
        relatorio['itens'] = [i for i in relatorio['itens'] if i.get('status') == status]
        relatorio['totalizadores'] = RelatorioService.totalizar_posicao(relatorio['itens'])
        relatorio['quantidade_itens'] = len(relatorio['itens'])
    return relatorio


def _filtrar_previsao_por_imobiliaria(relatorio, imobiliaria_id):
    """HU-18: filtro de imobiliária da previsão de reajustes (tela e exportação)."""
    from .services import RelatorioService
    if imobiliaria_id:
        relatorio['itens'] = [i for i in relatorio['itens']
                              if str(i.get('imobiliaria_id')) == str(imobiliaria_id)]
        relatorio['totalizadores'] = RelatorioService.totalizar_previsao(relatorio['itens'])
        relatorio['quantidade_itens'] = len(relatorio['itens'])
    return relatorio


def _filtros_relatorio_escopo(user):
    """HU-18: listas dos filtros dos relatórios restritas ao escopo do usuário."""
    imobiliarias = _imobs_para_usuario(user)
    contratos = Contrato.objects.all()
    imob_ids = _imob_ids_restritos(user)
    if imob_ids is not None:
        contratos = contratos.filter(imobiliaria_id__in=imob_ids)
    return imobiliarias, contratos


def _paginar_itens_relatorio(request, itens, per_page_default=25):
    """
    HU-18: pagina a lista de itens de um relatório (tabela paginada).

    Usa os params `page`/`per_page` (mesmos do include
    includes/pagination_perpage.html, que preserva os filtros da querystring).
    Retorna dict pronto para o contexto: page_obj, paginator, is_paginated.
    """
    from django.core.paginator import Paginator

    try:
        per_page = int(request.GET.get('per_page') or per_page_default)
    except (TypeError, ValueError):
        per_page = per_page_default
    per_page = max(5, min(per_page, 100))

    paginator = Paginator(itens, per_page)
    page_obj = paginator.get_page(request.GET.get('page'))
    return {
        'paginator': paginator,
        'page_obj': page_obj,
        'is_paginated': page_obj.has_other_pages(),
    }


class RelatorioPrestacoesAPagarView(LoginRequiredMixin, TemplateView):
    """
    Relatório de prestações a pagar.
    Permite filtrar por contrato, período, imobiliária e status.
    """
    template_name = 'financeiro/relatorios/prestacoes_a_pagar.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .services import RelatorioService, FiltroRelatorio

        # Obter parâmetros de filtro
        contrato_id = self.request.GET.get('contrato')
        imobiliaria_id = self.request.GET.get('imobiliaria')
        data_inicio = self.request.GET.get('data_inicio')
        data_fim = self.request.GET.get('data_fim')

        # Criar filtro
        filtro = FiltroRelatorio()
        filtro.imobiliaria_ids = _imob_ids_restritos(self.request.user)
        # HU-18: situação (vencidas / a vencer) — antes lida e ignorada
        filtro.status = _status_relatorio_a_pagar(self.request)
        if contrato_id:
            filtro.contrato_id = _int_ou_none(contrato_id)
        if imobiliaria_id:
            filtro.imobiliaria_id = _int_ou_none(imobiliaria_id)
        if data_inicio:
            try:
                from datetime import datetime
                filtro.data_inicio = datetime.strptime(data_inicio, '%Y-%m-%d').date()
            except ValueError:
                pass
        if data_fim:
            try:
                from datetime import datetime
                filtro.data_fim = datetime.strptime(data_fim, '%Y-%m-%d').date()
            except ValueError:
                pass

        # Gerar relatório
        service = RelatorioService()
        relatorio = service.gerar_relatorio_prestacoes_a_pagar(filtro)

        context['relatorio'] = relatorio
        # HU-18: tabela paginada (totais permanecem sobre o conjunto completo)
        context.update(_paginar_itens_relatorio(self.request, relatorio.get('itens') or []))
        context['filtros'] = {
            'contrato_id': contrato_id,
            'imobiliaria_id': imobiliaria_id,
            'data_inicio': data_inicio,
            'data_fim': data_fim,
            'status': '' if filtro.status.value == 'todas' else filtro.status.value,
        }
        # HU-18: a exportação recebe exatamente os filtros da tela
        context['filtros_qs'] = _querystring_filtros(context['filtros'])

        # Listas para os filtros (restritas ao escopo do usuário)
        imobiliarias, contratos = _filtros_relatorio_escopo(self.request.user)
        context['imobiliarias'] = imobiliarias
        context['contratos'] = contratos.filter(status=StatusContrato.ATIVO)

        return context


class RelatorioPrestacoesPageasView(LoginRequiredMixin, TemplateView):
    """
    Relatório de prestações pagas.
    Permite filtrar por período de pagamento, contrato e imobiliária.
    """
    template_name = 'financeiro/relatorios/prestacoes_pagas.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .services import RelatorioService, FiltroRelatorio

        # Obter parâmetros de filtro
        contrato_id = self.request.GET.get('contrato')
        imobiliaria_id = self.request.GET.get('imobiliaria')
        data_inicio = self.request.GET.get('data_inicio')
        data_fim = self.request.GET.get('data_fim')

        # Criar filtro
        filtro = FiltroRelatorio()
        filtro.imobiliaria_ids = _imob_ids_restritos(self.request.user)
        if contrato_id:
            filtro.contrato_id = _int_ou_none(contrato_id)
        if imobiliaria_id:
            filtro.imobiliaria_id = _int_ou_none(imobiliaria_id)
        if data_inicio:
            try:
                from datetime import datetime
                filtro.data_inicio = datetime.strptime(data_inicio, '%Y-%m-%d').date()
            except ValueError:
                pass
        if data_fim:
            try:
                from datetime import datetime
                filtro.data_fim = datetime.strptime(data_fim, '%Y-%m-%d').date()
            except ValueError:
                pass

        # Gerar relatório
        service = RelatorioService()
        relatorio = service.gerar_relatorio_prestacoes_pagas(filtro)

        context['relatorio'] = relatorio
        # HU-18: tabela paginada
        context.update(_paginar_itens_relatorio(self.request, relatorio.get('itens') or []))
        context['filtros'] = {
            'contrato_id': contrato_id,
            'imobiliaria_id': imobiliaria_id,
            'data_inicio': data_inicio,
            'data_fim': data_fim,
        }
        context['filtros_qs'] = _querystring_filtros(context['filtros'])

        # Listas para os filtros (restritas ao escopo do usuário)
        imobiliarias, contratos = _filtros_relatorio_escopo(self.request.user)
        context['imobiliarias'] = imobiliarias
        context['contratos'] = contratos

        return context


class RelatorioPosicaoContratosView(LoginRequiredMixin, TemplateView):
    """
    Relatório de posição de contratos.
    Mostra resumo de cada contrato com saldo devedor, progresso, etc.
    """
    template_name = 'financeiro/relatorios/posicao_contratos.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .services import RelatorioService, FiltroRelatorio

        # Obter parâmetros de filtro
        imobiliaria_id = self.request.GET.get('imobiliaria')
        status = self.request.GET.get('status')

        # Criar filtro
        filtro = FiltroRelatorio()
        filtro.imobiliaria_ids = _imob_ids_restritos(self.request.user)
        if imobiliaria_id:
            filtro.imobiliaria_id = _int_ou_none(imobiliaria_id)

        # Gerar relatório
        service = RelatorioService()
        relatorio = service.gerar_relatorio_posicao_contratos(filtro)

        # Filtrar por status se necessário (mesma regra da exportação)
        _filtrar_posicao_por_status(relatorio, status)

        context['relatorio'] = relatorio
        # HU-18: tabela paginada
        context.update(_paginar_itens_relatorio(self.request, relatorio.get('itens') or []))
        context['filtros'] = {
            'imobiliaria_id': imobiliaria_id,
            'status': status,
        }

        # Listas para os filtros (restritas ao escopo do usuário)
        context['imobiliarias'] = _imobs_para_usuario(self.request.user)
        context['status_choices'] = StatusContrato.choices

        return context


class RelatorioPrevisaoReajustesView(LoginRequiredMixin, TemplateView):
    """
    Relatório de previsão de reajustes.
    Mostra contratos que precisarão de reajuste nos próximos dias.
    """
    template_name = 'financeiro/relatorios/previsao_reajustes.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .services import RelatorioService

        # Obter parâmetros
        dias_antecedencia = _dias_previsao_reajustes(self.request.GET.get('dias'))
        imobiliaria_id = self.request.GET.get('imobiliaria')

        # Gerar relatório
        service = RelatorioService()
        relatorio = service.gerar_relatorio_previsao_reajustes(
            dias_antecedencia, imobiliaria_ids=_imob_ids_restritos(self.request.user))

        # Filtrar por imobiliária se necessário (mesma regra da exportação)
        _filtrar_previsao_por_imobiliaria(relatorio, imobiliaria_id)

        context['relatorio'] = relatorio
        # HU-18: tabela paginada
        context.update(_paginar_itens_relatorio(self.request, relatorio.get('itens') or []))
        context['filtros'] = {
            'dias': dias_antecedencia,
            'imobiliaria_id': imobiliaria_id,
        }

        # Listas para os filtros (restritas ao escopo do usuário)
        context['imobiliarias'] = _imobs_para_usuario(self.request.user)

        return context


@login_required
def exportar_relatorio(request, tipo):
    """
    Exporta um relatório para CSV ou JSON.

    Tipos disponíveis:
    - prestacoes_a_pagar
    - prestacoes_pagas
    - posicao_contratos
    - previsao_reajustes

    Formatos: csv, json
    """
    from .services import RelatorioService, FiltroRelatorio

    formato = request.GET.get('formato', 'csv')

    # Criar filtro com base nos parâmetros
    filtro = FiltroRelatorio()
    filtro.imobiliaria_ids = _imob_ids_restritos(request.user)
    contrato_id = request.GET.get('contrato')
    imobiliaria_id = request.GET.get('imobiliaria')
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')

    if contrato_id:
        filtro.contrato_id = _int_ou_none(contrato_id)
    if imobiliaria_id:
        filtro.imobiliaria_id = _int_ou_none(imobiliaria_id)
    if data_inicio:
        try:
            from datetime import datetime
            filtro.data_inicio = datetime.strptime(data_inicio, '%Y-%m-%d').date()
        except ValueError:
            pass
    if data_fim:
        try:
            from datetime import datetime
            filtro.data_fim = datetime.strptime(data_fim, '%Y-%m-%d').date()
        except ValueError:
            pass

    # Gerar relatório
    service = RelatorioService()

    # HU-18: os mesmos filtros da tela (situação do "a pagar", situação da
    # posição e imobiliária da previsão), para a exportação bater com a tela.
    if tipo == 'prestacoes_a_pagar':
        filtro.status = _status_relatorio_a_pagar(request)
        relatorio = service.gerar_relatorio_prestacoes_a_pagar(filtro)
    elif tipo == 'prestacoes_pagas':
        relatorio = service.gerar_relatorio_prestacoes_pagas(filtro)
    elif tipo == 'posicao_contratos':
        relatorio = _filtrar_posicao_por_status(
            service.gerar_relatorio_posicao_contratos(filtro), request.GET.get('status'))
    elif tipo == 'previsao_reajustes':
        dias = _dias_previsao_reajustes(request.GET.get('dias'))
        relatorio = _filtrar_previsao_por_imobiliaria(
            service.gerar_relatorio_previsao_reajustes(
                dias, imobiliaria_ids=_imob_ids_restritos(request.user)),
            imobiliaria_id)
    else:
        return HttpResponse('Tipo de relatório inválido', status=400)

    # Exportar
    from django.utils import timezone
    timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')

    if formato == 'json':
        conteudo = service.exportar_para_json(relatorio)
        content_type = 'application/json'
        extensao = 'json'
    elif formato == 'excel' or formato == 'xlsx':
        try:
            conteudo = service.exportar_para_excel(relatorio)
            content_type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            extensao = 'xlsx'
        except ImportError as e:
            logger.exception("Biblioteca openpyxl não disponível para exportação Excel: %s", e)
            return HttpResponse(str(e), status=500)
    elif formato == 'pdf':
        try:
            conteudo = service.exportar_para_pdf(relatorio)
            content_type = 'application/pdf'
            extensao = 'pdf'
        except ImportError as e:
            logger.exception("Biblioteca reportlab não disponível para exportação PDF: %s", e)
            return HttpResponse(str(e), status=500)
    else:
        conteudo = service.exportar_para_csv(relatorio)
        content_type = 'text/csv'
        extensao = 'csv'

    # Criar response
    filename = f'relatorio_{tipo}_{timestamp}.{extensao}'

    response = HttpResponse(conteudo, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    return response


@login_required
def exportar_relatorio_consolidado(request):
    """
    3.21 — Exporta relatório consolidado (multi-abas) em Excel ou PDF.

    Combina em um único arquivo:
    - Aba 1: Prestações a pagar (próximos 90 dias)
    - Aba 2: Prestações pagas (últimos 90 dias)
    - Aba 3: Posição dos contratos

    GET params:
      formato (xlsx|pdf, default xlsx)
      imobiliaria (opcional)
      data_inicio / data_fim (opcional, YYYY-MM-DD)
    """
    from .services import RelatorioService, FiltroRelatorio
    from django.utils import timezone as tz

    formato = request.GET.get('formato', 'xlsx')
    imobiliaria_id = request.GET.get('imobiliaria')
    data_inicio_str = request.GET.get('data_inicio')
    data_fim_str = request.GET.get('data_fim')

    hoje = tz.now().date()

    filtro = FiltroRelatorio()
    filtro.imobiliaria_ids = _imob_ids_restritos(request.user)
    if imobiliaria_id:
        try:
            filtro.imobiliaria_id = int(imobiliaria_id)
        except (ValueError, TypeError):
            pass

    if data_inicio_str:
        try:
            from datetime import datetime
            filtro.data_inicio = datetime.strptime(data_inicio_str, '%Y-%m-%d').date()
        except ValueError:
            filtro.data_inicio = hoje - timedelta(days=90)
    else:
        filtro.data_inicio = hoje - timedelta(days=90)

    if data_fim_str:
        try:
            from datetime import datetime
            filtro.data_fim = datetime.strptime(data_fim_str, '%Y-%m-%d').date()
        except ValueError:
            filtro.data_fim = hoje + timedelta(days=90)
    else:
        filtro.data_fim = hoje + timedelta(days=90)

    service = RelatorioService()

    filtro_pagar = FiltroRelatorio()
    filtro_pagar.imobiliaria_ids = _imob_ids_restritos(request.user)
    if imobiliaria_id:
        try:
            filtro_pagar.imobiliaria_id = int(imobiliaria_id)
        except (ValueError, TypeError):
            pass
    filtro_pagar.data_inicio = hoje
    filtro_pagar.data_fim = hoje + timedelta(days=90)

    rel_a_pagar = service.gerar_relatorio_prestacoes_a_pagar(filtro_pagar)
    rel_pagas = service.gerar_relatorio_prestacoes_pagas(filtro)
    rel_posicao = service.gerar_relatorio_posicao_contratos(filtro)

    timestamp = tz.now().strftime('%Y%m%d_%H%M%S')

    if formato == 'pdf':
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.lib import colors
            from io import BytesIO

            buf = BytesIO()
            doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=40, bottomMargin=40)
            styles = getSampleStyleSheet()
            elements = []

            def _relatorio_para_elementos(relatorio, titulo):
                elements.append(Paragraph(titulo, styles['Heading2']))
                elements.append(Spacer(1, 6))
                itens = relatorio.get('itens', [])
                if not itens:
                    elements.append(Paragraph('Nenhum item encontrado.', styles['Normal']))
                    elements.append(PageBreak())
                    return
                # Usar exportar_para_csv para extrair dados
                csv_str = service.exportar_para_csv(relatorio)
                rows = [line.split(',') for line in csv_str.strip().split('\n')]
                if rows:
                    data = [rows[0]] + rows[1:51]  # cabeçalho + até 50 linhas
                    tbl = Table(data, repeatRows=1)
                    tbl.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4472C4')),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('FONTSIZE', (0, 0), (-1, -1), 7),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F2F2F2')]),
                    ]))
                    elements.append(tbl)
                elements.append(PageBreak())

            _relatorio_para_elementos(rel_a_pagar, 'Prestações a Pagar (próximos 90 dias)')
            _relatorio_para_elementos(rel_pagas, 'Prestações Pagas (últimos 90 dias)')
            _relatorio_para_elementos(rel_posicao, 'Posição dos Contratos')

            doc.build(elements)
            conteudo = buf.getvalue()
            content_type = 'application/pdf'
            extensao = 'pdf'
        except Exception as e:
            logger.exception("Erro ao gerar relatório consolidado PDF: %s", e)
            return HttpResponse(f'Erro ao gerar PDF: {e}', status=500)
    else:
        # Excel com múltiplas abas
        try:
            from openpyxl import Workbook
            from io import BytesIO

            wb = Workbook()
            wb.remove(wb.active)  # remove aba padrão

            for relatorio, sheet_title in [
                (rel_a_pagar, 'A Pagar (90d)'),
                (rel_pagas, 'Pagas (90d)'),
                (rel_posicao, 'Posição Contratos'),
            ]:
                xlsx_bytes = service.exportar_para_excel(relatorio)
                import openpyxl
                wb_tmp = openpyxl.load_workbook(BytesIO(xlsx_bytes))
                ws_tmp = wb_tmp.active
                ws_new = wb.create_sheet(title=sheet_title)
                for row in ws_tmp.iter_rows(values_only=True):
                    ws_new.append(list(row) if row else [])

            buf = BytesIO()
            wb.save(buf)
            conteudo = buf.getvalue()
            content_type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            extensao = 'xlsx'
        except Exception as e:
            logger.exception("Erro ao gerar relatório consolidado Excel: %s", e)
            return HttpResponse(f'Erro ao gerar Excel: {e}', status=500)

    filename = f'relatorio_consolidado_{timestamp}.{extensao}'
    response = HttpResponse(conteudo, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def api_relatorio_resumo(request):
    """
    API para retornar resumo de relatórios em JSON.
    Útil para widgets e dashboards.
    """
    from .services import RelatorioService, FiltroRelatorio

    hoje = timezone.now().date()

    # Filtro por imobiliária
    imobiliaria_id = request.GET.get('imobiliaria')
    filtro = FiltroRelatorio()
    filtro.imobiliaria_ids = _imob_ids_restritos(request.user)
    if imobiliaria_id:
        filtro.imobiliaria_id = int(imobiliaria_id)

    service = RelatorioService()

    # Prestações a pagar (próximos 30 dias)
    filtro.data_inicio = hoje
    filtro.data_fim = hoje + timedelta(days=30)
    relatorio_a_pagar = service.gerar_relatorio_prestacoes_a_pagar(filtro)

    # Prestações pagas (últimos 30 dias)
    filtro.data_inicio = hoje - timedelta(days=30)
    filtro.data_fim = hoje
    relatorio_pagas = service.gerar_relatorio_prestacoes_pagas(filtro)

    # Previsão de reajustes
    relatorio_reajustes = service.gerar_relatorio_previsao_reajustes(
        60, imobiliaria_ids=_imob_ids_restritos(request.user))

    return JsonResponse({
        'a_pagar': {
            'total_parcelas': relatorio_a_pagar['totalizador'].total_parcelas if hasattr(relatorio_a_pagar['totalizador'], 'total_parcelas') else 0,
            'valor_total': float(relatorio_a_pagar['totalizador'].valor_total) if hasattr(relatorio_a_pagar['totalizador'], 'valor_total') else 0,
        },
        'pagas': {
            'total_parcelas': relatorio_pagas['totalizador'].total_parcelas if hasattr(relatorio_pagas['totalizador'], 'total_parcelas') else 0,
            'valor_total': float(relatorio_pagas['totalizador'].valor_total) if hasattr(relatorio_pagas['totalizador'], 'valor_total') else 0,
        },
        'reajustes_pendentes': len(relatorio_reajustes.get('itens', [])),
    })


# =============================================================================
# APIs REST - IMOBILIÁRIAS
# =============================================================================

@login_required
@require_GET
def api_imobiliarias_lista(request):
    """
    API para listar imobiliárias da contabilidade.

    GET /api/contabilidade/imobiliarias/

    Parâmetros:
        - contabilidade: ID da contabilidade (opcional)
        - ativo: true/false (opcional)
    """
    contabilidade_id = request.GET.get('contabilidade')
    ativo = request.GET.get('ativo', 'true').lower() == 'true'

    # Escopo do usuário (revisão de acesso B); só o superusuário vê todas.
    if usuario_tem_permissao_total(request.user):
        queryset = Imobiliaria.objects.all()
    else:
        queryset = Imobiliaria.objects.filter(pk__in=get_imobiliarias_usuario(request.user).values('pk'))

    if contabilidade_id:
        queryset = queryset.filter(contabilidade_id=contabilidade_id)

    if ativo is not None:
        queryset = queryset.filter(ativo=ativo)

    imob_ids = list(queryset.values_list('id', flat=True))

    # Pre-compute per-imobiliária stats in 2 queries instead of 2N
    contratos_ativos_map = {
        row['imobiliaria_id']: row['total']
        for row in Contrato.objects.filter(
            imobiliaria_id__in=imob_ids, status=StatusContrato.ATIVO
        ).values('imobiliaria_id').annotate(total=Count('id'))
    }
    valor_a_receber_map = {
        row['contrato__imobiliaria_id']: row['total']
        for row in Parcela.objects.filter(
            contrato__imobiliaria_id__in=imob_ids, pago=False
        ).values('contrato__imobiliaria_id').annotate(total=Sum('valor_atual'))
    }

    imobiliarias = []
    for imob in queryset.select_related('contabilidade'):
        imobiliarias.append({
            'id': imob.id,
            'razao_social': imob.razao_social,
            'nome_fantasia': imob.nome_fantasia,
            'cnpj': imob.cnpj,
            'email': imob.email,
            'telefone': imob.telefone,
            'ativo': imob.ativo,
            'contabilidade': {
                'id': imob.contabilidade.id,
                'nome': imob.contabilidade.razao_social,
            } if imob.contabilidade else None,
            'contratos_ativos': contratos_ativos_map.get(imob.id, 0),
            'valor_a_receber': float(valor_a_receber_map.get(imob.id) or 0),
        })

    return JsonResponse({
        'sucesso': True,
        'imobiliarias': imobiliarias,
        'total': len(imobiliarias),
    })


@login_required
@require_GET
def api_imobiliaria_dashboard(request, imobiliaria_id):
    """
    API para dados do dashboard de uma imobiliária específica.

    GET /api/imobiliaria/{id}/dashboard/
    """
    imobiliaria = get_object_or_404(Imobiliaria, pk=imobiliaria_id)
    hoje = timezone.now().date()

    # Contratos
    contratos_qs = Contrato.objects.filter(imobiliaria=imobiliaria)
    parcelas_qs = Parcela.objects.filter(contrato__imobiliaria=imobiliaria)

    stats_contratos = contratos_qs.aggregate(
        total=Count('id'),
        ativos=Count('id', filter=Q(status=StatusContrato.ATIVO)),
        quitados=Count('id', filter=Q(status=StatusContrato.QUITADO)),
        cancelados=Count('id', filter=Q(status=StatusContrato.CANCELADO)),
        valor_total=Sum('valor_total'),
    )

    stats_parcelas = parcelas_qs.aggregate(
        total=Count('id'),
        pagas=Count('id', filter=Q(pago=True)),
        pendentes=Count('id', filter=Q(pago=False)),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        valor_recebido=Sum('valor_pago', filter=Q(pago=True)),
        valor_pendente=Sum('valor_atual', filter=Q(pago=False)),
        valor_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    # Próximas parcelas a vencer
    proximas_parcelas = parcelas_qs.filter(
        pago=False,
        data_vencimento__gte=hoje
    ).order_by('data_vencimento')[:10]

    proximas = [{
        'id': p.id,
        'contrato': p.contrato.numero_contrato,
        'comprador': p.contrato.comprador.nome,
        'numero_parcela': p.numero_parcela,
        'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
        'valor': float(p.valor_atual),
        'status_boleto': p.status_boleto,
    } for p in proximas_parcelas]

    # Parcelas vencidas
    parcelas_vencidas = parcelas_qs.filter(
        pago=False,
        data_vencimento__lt=hoje
    ).order_by('-data_vencimento')[:10]

    vencidas = [{
        'id': p.id,
        'contrato': p.contrato.numero_contrato,
        'comprador': p.contrato.comprador.nome,
        'numero_parcela': p.numero_parcela,
        'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
        'dias_atraso': (hoje - p.data_vencimento).days,
        'valor': float(p.valor_atual),
    } for p in parcelas_vencidas]

    # Contratos com reajuste pendente
    contratos_reajuste = []
    for contrato in contratos_qs.filter(status=StatusContrato.ATIVO):
        if hasattr(contrato, 'verificar_reajuste_necessario'):
            if contrato.verificar_reajuste_necessario():
                contratos_reajuste.append({
                    'id': contrato.id,
                    'numero': contrato.numero_contrato,
                    'comprador': contrato.comprador.nome,
                    'tipo_correcao': contrato.tipo_correcao,
                    'data_proximo_reajuste': contrato.data_proximo_reajuste.strftime('%Y-%m-%d') if contrato.data_proximo_reajuste else None,
                })

    return JsonResponse({
        'sucesso': True,
        'imobiliaria': {
            'id': imobiliaria.id,
            'nome': imobiliaria.nome_fantasia or imobiliaria.razao_social,
        },
        'contratos': stats_contratos,
        'parcelas': stats_parcelas,
        'proximas_parcelas': proximas,
        'parcelas_vencidas': vencidas,
        'reajustes_pendentes': contratos_reajuste,
    })


# =============================================================================
# APIs REST - CONTRATOS
# =============================================================================

@login_required
@require_GET
def api_contratos_lista(request):
    """
    API para listar contratos com filtros.

    GET /api/contratos/

    Parâmetros:
        - imobiliaria: ID da imobiliária (opcional)
        - status: Status do contrato (opcional)
        - comprador: ID do comprador (opcional)
        - page: Página (default 1)
        - per_page: Itens por página (default 20)
    """
    imobiliaria_id = request.GET.get('imobiliaria')
    status = request.GET.get('status')
    comprador_id = request.GET.get('comprador')
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 20))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 20

    queryset = _contratos_do_usuario(request.user).select_related(
        'imobiliaria', 'comprador', 'imovel'
    )

    if imobiliaria_id:
        queryset = queryset.filter(imobiliaria_id=imobiliaria_id)
    if status:
        queryset = queryset.filter(status=status)
    if comprador_id:
        queryset = queryset.filter(comprador_id=comprador_id)

    total = queryset.count()
    offset = (page - 1) * per_page
    contratos_page = queryset.order_by('-data_contrato')[offset:offset + per_page]

    contratos = []
    for c in contratos_page:
        saldo_devedor = c.calcular_saldo_devedor()
        progresso = c.calcular_progresso()

        contratos.append({
            'id': c.id,
            'numero_contrato': c.numero_contrato,
            'data_contrato': c.data_contrato.strftime('%Y-%m-%d'),
            'status': c.status,
            'imobiliaria': {
                'id': c.imobiliaria.id,
                'nome': c.imobiliaria.nome_fantasia or c.imobiliaria.razao_social,
            },
            'comprador': {
                'id': c.comprador.id,
                'nome': c.comprador.nome,
                'documento': c.comprador.cpf or c.comprador.cnpj,
            },
            'imovel': {
                'id': c.imovel.id,
                'identificacao': c.imovel.identificacao,
            },
            'valor_total': float(c.valor_total),
            'valor_entrada': float(c.valor_entrada),
            'numero_parcelas': c.numero_parcelas,
            'saldo_devedor': float(saldo_devedor),
            'progresso': round(progresso, 2),
            'tipo_correcao': c.tipo_correcao,
        })

    return JsonResponse({
        'sucesso': True,
        'contratos': contratos,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': (total + per_page - 1) // per_page,
    })


@login_required
@require_GET
def api_contrato_detalhe(request, contrato_id):
    """
    API para detalhes de um contrato específico.

    GET /api/contratos/{id}/
    """
    contrato = get_object_or_404(
        Contrato.objects.select_related('imobiliaria', 'comprador', 'imovel'),
        pk=contrato_id
    )

    resumo = contrato.get_resumo_financeiro()

    return JsonResponse({
        'sucesso': True,
        'contrato': {
            'id': contrato.id,
            'numero_contrato': contrato.numero_contrato,
            'data_contrato': contrato.data_contrato.strftime('%Y-%m-%d'),
            'data_primeiro_vencimento': contrato.data_primeiro_vencimento.strftime('%Y-%m-%d'),
            'status': contrato.status,
            'imobiliaria': {
                'id': contrato.imobiliaria.id,
                'nome': contrato.imobiliaria.nome_fantasia or contrato.imobiliaria.razao_social,
                'cnpj': contrato.imobiliaria.cnpj,
            },
            'comprador': {
                'id': contrato.comprador.id,
                'nome': contrato.comprador.nome,
                'documento': contrato.comprador.cpf or contrato.comprador.cnpj,
                'email': contrato.comprador.email,
                'telefone': contrato.comprador.telefone,
            },
            'imovel': {
                'id': contrato.imovel.id,
                'identificacao': contrato.imovel.identificacao,
                'endereco': contrato.imovel.endereco,
            },
            'valores': {
                'total': float(contrato.valor_total),
                'entrada': float(contrato.valor_entrada),
                'financiado': float(contrato.valor_financiado),
                'parcela_original': float(contrato.valor_parcela_original),
            },
            'parcelas': {
                'numero_total': contrato.numero_parcelas,
                'dia_vencimento': contrato.dia_vencimento,
            },
            'reajuste': {
                'tipo_correcao': contrato.tipo_correcao,
                'prazo_meses': contrato.prazo_reajuste_meses,
                'data_ultimo': contrato.data_ultimo_reajuste.strftime('%Y-%m-%d') if contrato.data_ultimo_reajuste else None,
                'data_proximo': contrato.data_proximo_reajuste.strftime('%Y-%m-%d') if contrato.data_proximo_reajuste else None,
                'ciclo_atual': contrato.ciclo_reajuste_atual,
                'bloqueio_ativo': contrato.bloqueio_boleto_reajuste,
            },
            'encargos': {
                'juros_mora': float(contrato.percentual_juros_mora),
                'multa': float(contrato.percentual_multa),
            },
            'resumo_financeiro': {
                'valor_pago': float(resumo.get('total_pago', 0)),
                'valor_a_pagar': float(resumo.get('total_a_pagar', 0)),
                'valor_vencido': float(resumo.get('total_vencido', 0)),
                'parcelas_pagas': resumo.get('parcelas_pagas', 0),
                'parcelas_a_pagar': resumo.get('parcelas_a_pagar', 0),
                'parcelas_vencidas': resumo.get('parcelas_vencidas', 0),
                'saldo_devedor': float(resumo.get('saldo_devedor', 0)),
                'progresso': round(resumo.get('progresso_percentual', 0), 2),
            },
        },
    })


@login_required
@require_GET
def api_contrato_parcelas(request, contrato_id):
    """
    API para listar parcelas de um contrato.

    GET /api/contratos/{id}/parcelas/

    Parâmetros:
        - status: pago, pendente, vencido (opcional)
        - page: Página (default 1)
        - per_page: Itens por página (default 50)
    """
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    status_filter = request.GET.get('status')
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 50))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 50
    hoje = timezone.now().date()

    queryset = contrato.parcelas.all()

    if status_filter == 'pago':
        queryset = queryset.filter(pago=True)
    elif status_filter == 'pendente':
        queryset = queryset.filter(pago=False, data_vencimento__gte=hoje)
    elif status_filter == 'vencido':
        queryset = queryset.filter(pago=False, data_vencimento__lt=hoje)

    total = queryset.count()
    offset = (page - 1) * per_page
    parcelas_page = queryset.order_by('numero_parcela')[offset:offset + per_page]

    parcelas = []
    for p in parcelas_page:
        parcelas.append({
            'id': p.id,
            'numero_parcela': p.numero_parcela,
            'tipo': p.tipo_parcela,
            'ciclo_reajuste': p.ciclo_reajuste,
            'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
            'valor_original': float(p.valor_original),
            'valor_atual': float(p.valor_atual),
            'valor_juros': float(p.valor_juros),
            'valor_multa': float(p.valor_multa),
            'valor_desconto': float(p.valor_desconto),
            'valor_total': float(p.valor_total),
            'pago': p.pago,
            'data_pagamento': p.data_pagamento.strftime('%Y-%m-%d') if p.data_pagamento else None,
            'valor_pago': float(p.valor_pago) if p.valor_pago else None,
            'dias_atraso': p.dias_atraso,
            'vencida': p.esta_vencida,
            'boleto': {
                'status': p.status_boleto,
                'nosso_numero': p.nosso_numero,
                'tem_boleto': p.tem_boleto,
            },
        })

    return JsonResponse({
        'sucesso': True,
        'contrato_id': contrato.id,
        'parcelas': parcelas,
        'total': total,
        'page': page,
        'per_page': per_page,
    })


@login_required
@require_GET
def api_contrato_reajustes(request, contrato_id):
    """
    API para listar histórico de reajustes de um contrato.

    GET /api/contratos/{id}/reajustes/
    """
    contrato = get_object_or_404(Contrato, pk=contrato_id)

    reajustes = Reajuste.objects.filter(contrato=contrato).order_by('-data_reajuste')

    lista_reajustes = [{
        'id': r.id,
        'data_reajuste': r.data_reajuste.strftime('%Y-%m-%d'),
        'indice_tipo': r.indice_tipo,
        'percentual': float(r.percentual),
        'ciclo': r.ciclo,
        'parcela_inicial': r.parcela_inicial,
        'parcela_final': r.parcela_final,
        'aplicado': r.aplicado,
        'data_aplicacao': r.data_aplicacao.strftime('%Y-%m-%d %H:%M') if r.data_aplicacao else None,
        'aplicado_manual': r.aplicado_manual,
        'observacoes': r.observacoes,
    } for r in reajustes]

    # Informações de reajuste pendente
    reajuste_pendente = None
    if contrato.verificar_reajuste_necessario():
        reajuste_pendente = {
            'tipo_correcao': contrato.tipo_correcao,
            'ciclo_atual': contrato.ciclo_reajuste_atual,
            'data_proximo': contrato.data_proximo_reajuste.strftime('%Y-%m-%d') if contrato.data_proximo_reajuste else None,
            'bloqueio_ativo': contrato.bloqueio_boleto_reajuste,
        }

    return JsonResponse({
        'sucesso': True,
        'contrato_id': contrato.id,
        'reajustes': lista_reajustes,
        'total': len(lista_reajustes),
        'reajuste_pendente': reajuste_pendente,
    })


# =============================================================================
# APIs REST - PARCELAS
# =============================================================================

@login_required
@require_GET
def api_parcelas_lista(request):
    """
    API para listar parcelas com filtros avançados.

    GET /api/parcelas/

    Parâmetros:
        - imobiliaria: ID da imobiliária (opcional)
        - contrato: ID do contrato (opcional)
        - status: pago, pendente, vencido (opcional)
        - data_inicio: Data inicial de vencimento (YYYY-MM-DD)
        - data_fim: Data final de vencimento (YYYY-MM-DD)
        - page: Página (default 1)
        - per_page: Itens por página (default 50)
    """
    imobiliaria_id = request.GET.get('imobiliaria')
    contrato_id = request.GET.get('contrato')
    status_filter = request.GET.get('status')
    data_inicio = request.GET.get('data_inicio')
    data_fim = request.GET.get('data_fim')
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 50))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 50

    hoje = timezone.now().date()
    queryset = _parcelas_do_usuario(request.user).select_related(
        'contrato', 'contrato__comprador', 'contrato__imobiliaria'
    )

    if imobiliaria_id:
        queryset = queryset.filter(contrato__imobiliaria_id=imobiliaria_id)
    if contrato_id:
        queryset = queryset.filter(contrato_id=contrato_id)

    if status_filter == 'pago':
        queryset = queryset.filter(pago=True)
    elif status_filter == 'pendente':
        queryset = queryset.filter(pago=False, data_vencimento__gte=hoje)
    elif status_filter == 'vencido':
        queryset = queryset.filter(pago=False, data_vencimento__lt=hoje)

    if data_inicio:
        try:
            from datetime import datetime
            queryset = queryset.filter(
                data_vencimento__gte=datetime.strptime(data_inicio, '%Y-%m-%d').date()
            )
        except ValueError:
            pass
    if data_fim:
        try:
            from datetime import datetime
            queryset = queryset.filter(
                data_vencimento__lte=datetime.strptime(data_fim, '%Y-%m-%d').date()
            )
        except ValueError:
            pass

    # Totalizadores + count em 1 query
    totais = queryset.aggregate(
        total=Count('id'),
        valor_total=Sum('valor_atual'),
        valor_pago=Sum('valor_pago', filter=Q(pago=True)),
    )
    total = totais['total']
    offset = (page - 1) * per_page
    parcelas_page = queryset.order_by('data_vencimento')[offset:offset + per_page]

    parcelas = [{
        'id': p.id,
        'contrato': {
            'id': p.contrato.id,
            'numero': p.contrato.numero_contrato,
        },
        'comprador': p.contrato.comprador.nome,
        'imobiliaria': p.contrato.imobiliaria.nome_fantasia or p.contrato.imobiliaria.razao_social,
        'numero_parcela': p.numero_parcela,
        'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
        'valor_atual': float(p.valor_atual),
        'valor_total': float(p.valor_total),
        'pago': p.pago,
        'data_pagamento': p.data_pagamento.strftime('%Y-%m-%d') if p.data_pagamento else None,
        'dias_atraso': p.dias_atraso,
        'status_boleto': p.status_boleto,
    } for p in parcelas_page]

    return JsonResponse({
        'sucesso': True,
        'parcelas': parcelas,
        'total': total,
        'page': page,
        'per_page': per_page,
        'totais': {
            'valor_total': float(totais['valor_total'] or 0),
            'valor_pago': float(totais['valor_pago'] or 0),
        },
    })


@login_required
@require_POST
def api_parcela_registrar_pagamento(request, parcela_id):
    """
    API para registrar pagamento de uma parcela.

    POST /api/parcelas/{id}/pagamento/

    Body JSON:
        - valor_pago: Valor pago (obrigatório)
        - data_pagamento: Data do pagamento (opcional, default hoje)
        - forma_pagamento: Forma de pagamento (opcional)
        - observacoes: Observações (opcional)
    """
    import json
    parcela = get_object_or_404(Parcela, pk=parcela_id)

    if parcela.pago:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Esta parcela já está paga.'
        }, status=400)

    try:
        data = json.loads(request.body)

        valor_pago = Decimal(str(data.get('valor_pago', 0)))
        if valor_pago <= 0:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Informe um valor pago válido.'
            }, status=400)

        data_pagamento = data.get('data_pagamento')
        if data_pagamento:
            from datetime import datetime
            data_pagamento = datetime.strptime(data_pagamento, '%Y-%m-%d').date()
        else:
            data_pagamento = timezone.localdate()
        if data_pagamento > timezone.localdate():
            # HU-04 RN-01: data de pagamento não pode ser futura
            return JsonResponse({
                'sucesso': False,
                'erro': 'A data de pagamento não pode ser futura.'
            }, status=400)

        observacoes = data.get('observacoes', '')
        forma_pagamento = data.get('forma_pagamento', 'DINHEIRO')

        # Registrar pagamento
        parcela.registrar_pagamento(
            valor_pago=valor_pago,
            data_pagamento=data_pagamento,
            observacoes=observacoes
        )

        # Criar histórico
        from financeiro.models import HistoricoPagamento
        HistoricoPagamento.objects.create(
            parcela=parcela,
            data_pagamento=data_pagamento,
            valor_pago=valor_pago,
            valor_parcela=parcela.valor_atual,
            valor_juros=parcela.valor_juros,
            valor_multa=parcela.valor_multa,
            valor_desconto=parcela.valor_desconto,
            forma_pagamento=forma_pagamento,
            observacoes=observacoes,
            origem_pagamento='MANUAL',
        )

        return JsonResponse({
            'sucesso': True,
            'mensagem': f'Pagamento de R$ {valor_pago} registrado com sucesso.',
            'parcela': {
                'id': parcela.id,
                'numero_parcela': parcela.numero_parcela,
                'pago': parcela.pago,
                'data_pagamento': parcela.data_pagamento.strftime('%Y-%m-%d'),
                'valor_pago': float(parcela.valor_pago),
            }
        })

    except json.JSONDecodeError:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Dados inválidos.'
        }, status=400)
    except Exception as e:
        logger.exception(f"Erro ao registrar pagamento: {e}")
        return JsonResponse({
            'sucesso': False,
            'erro': str(e)
        }, status=500)


# =============================================================================
# APIs REST - BOLETO E CNAB
# =============================================================================

@login_required
def api_boleto_gerar(request, parcela_id):
    """
    API para gerar boleto de uma parcela.

    POST /api/boletos/{parcela_id}/gerar/

    Body JSON (opcional):
        - conta_bancaria_id: ID da conta bancária (usa padrão se não informado)
        - force: Força regeneração mesmo se já existe (default: false)
        - enviar_email: Envia email ao comprador (default: true)

    Returns:
        - sucesso: boolean
        - boleto: dados do boleto gerado
        - erro: mensagem de erro (se houver)
    """
    import json

    parcela = get_object_or_404(Parcela, pk=parcela_id)

    if request.method != 'POST':
        return JsonResponse({
            'sucesso': False,
            'erro': 'Método não permitido. Use POST.'
        }, status=405)

    try:
        data = json.loads(request.body) if request.body else {}

        conta_bancaria_id = data.get('conta_bancaria_id')
        force = data.get('force', False)
        enviar_email = data.get('enviar_email', True)

        if parcela.pago:
            return JsonResponse({
                'sucesso': False,
                'erro': 'Parcela já está paga.'
            }, status=400)

        pode_gerar, motivo = parcela.pode_gerar_boleto()
        if not pode_gerar and not force:
            return JsonResponse({
                'sucesso': False,
                'erro': motivo,
                'bloqueado_reajuste': True
            }, status=400)

        if parcela.tem_boleto and not force:
            return JsonResponse({
                'sucesso': True,
                'mensagem': 'Boleto já existe.',
                'boleto': {
                    'parcela_id': parcela.id,
                    'nosso_numero': parcela.nosso_numero,
                    'linha_digitavel': parcela.linha_digitavel,
                    'codigo_barras': parcela.codigo_barras,
                    'valor': float(parcela.valor_boleto or parcela.valor_atual),
                    'data_vencimento': parcela.data_vencimento.strftime('%Y-%m-%d'),
                    'status': parcela.status_boleto,
                    'tem_pdf': bool(parcela.boleto_pdf),
                }
            })

        conta_bancaria = None
        if conta_bancaria_id:
            # A conta informada precisa ser da imobiliária do contrato (isolamento)
            conta_bancaria = ContaBancaria.objects.filter(
                pk=conta_bancaria_id, ativo=True,
                imobiliaria_id=parcela.contrato.imobiliaria_id,
            ).first()
            if conta_bancaria is None:
                return JsonResponse({
                    'sucesso': False, 'erro': 'Conta bancária não encontrada.'
                }, status=404)

        resultado = parcela.gerar_boleto(
            conta_bancaria=conta_bancaria,
            force=force,
            enviar_email=enviar_email
        )

        if resultado and resultado.get('sucesso'):
            parcela.refresh_from_db()
            return JsonResponse({
                'sucesso': True,
                'mensagem': 'Boleto gerado com sucesso.',
                'boleto': {
                    'parcela_id': parcela.id,
                    'nosso_numero': parcela.nosso_numero,
                    'linha_digitavel': parcela.linha_digitavel,
                    'codigo_barras': parcela.codigo_barras,
                    'valor': float(parcela.valor_boleto or parcela.valor_atual),
                    'data_vencimento': parcela.data_vencimento.strftime('%Y-%m-%d'),
                    'status': parcela.status_boleto,
                    'tem_pdf': bool(parcela.boleto_pdf),
                    'pix_copia_cola': parcela.pix_copia_cola or None,
                }
            })
        else:
            return JsonResponse({
                'sucesso': False,
                'erro': resultado.get('erro') if resultado else 'Erro ao gerar boleto.'
            }, status=400)

    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)
    except Exception as e:
        logger.exception(f"Erro ao gerar boleto via API: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
def api_boleto_detalhe(request, parcela_id):
    """
    API para obter detalhes do boleto de uma parcela.
    GET /api/boletos/{parcela_id}/
    """
    parcela = get_object_or_404(Parcela, pk=parcela_id)

    if not parcela.tem_boleto:
        return JsonResponse({
            'sucesso': False,
            'erro': 'Esta parcela não possui boleto gerado.'
        }, status=404)

    return JsonResponse({
        'sucesso': True,
        'boleto': {
            'parcela_id': parcela.id,
            'contrato_id': parcela.contrato_id,
            'numero_parcela': parcela.numero_parcela,
            'nosso_numero': parcela.nosso_numero,
            'numero_documento': parcela.numero_documento,
            'linha_digitavel': parcela.linha_digitavel,
            'codigo_barras': parcela.codigo_barras,
            'valor': float(parcela.valor_boleto or parcela.valor_atual),
            'valor_original': float(parcela.valor_original),
            'data_vencimento': parcela.data_vencimento.strftime('%Y-%m-%d'),
            'status': parcela.status_boleto,
            'status_display': parcela.get_status_boleto_display(),
            'pago': parcela.pago,
            'data_pagamento': parcela.data_pagamento.strftime('%Y-%m-%d') if parcela.data_pagamento else None,
            'valor_pago': float(parcela.valor_pago) if parcela.valor_pago else None,
            'data_geracao': parcela.data_geracao_boleto.isoformat() if parcela.data_geracao_boleto else None,
            'tem_pdf': bool(parcela.boleto_pdf),
            'boleto_url': parcela.boleto_url or None,
            'pix_copia_cola': parcela.pix_copia_cola or None,
            'comprador': {
                'nome': parcela.contrato.comprador.nome,
                'documento': parcela.contrato.comprador.cpf or parcela.contrato.comprador.cnpj,
            }
        }
    })


@login_required
@require_POST
def api_boleto_cancelar(request, parcela_id):
    """
    API para cancelar boleto de uma parcela.
    POST /api/boletos/{parcela_id}/cancelar/
    Body: {"motivo": "texto"}
    """
    import json
    parcela = get_object_or_404(Parcela, pk=parcela_id)

    if not parcela.tem_boleto:
        return JsonResponse({'sucesso': False, 'erro': 'Sem boleto para cancelar.'}, status=400)
    if parcela.pago:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela já paga.'}, status=400)

    try:
        data = json.loads(request.body) if request.body else {}
        motivo = data.get('motivo', '')
        if not motivo:
            return JsonResponse({'sucesso': False, 'erro': 'Informe o motivo.'}, status=400)

        parcela.cancelar_boleto(motivo=motivo)
        return JsonResponse({'sucesso': True, 'mensagem': 'Boleto cancelado.'})

    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)
    except Exception as e:
        logger.exception(f"Erro ao cancelar boleto: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
def api_boletos_lote(request):
    """
    API para gerar boletos em lote.
    POST /api/boletos/lote/
    Body: {"parcela_ids": [1,2,3], "conta_bancaria_id": 1, "force": false}
    """
    import json

    if request.method != 'POST':
        return JsonResponse({'sucesso': False, 'erro': 'Use POST.'}, status=405)

    try:
        data = json.loads(request.body)
        parcela_ids = data.get('parcela_ids', [])
        conta_bancaria_id = data.get('conta_bancaria_id')
        force = data.get('force', False)
        enviar_email = data.get('enviar_email', False)

        if not parcela_ids:
            return JsonResponse({'sucesso': False, 'erro': 'Informe parcelas.'}, status=400)

        # Revisão de acesso A1: parcelas e conta precisam ser de imobiliárias
        # em que o usuário pode editar, e a conta da mesma imobiliária das parcelas.
        if _parcelas_fora_da_edicao(request.user, parcela_ids):
            return _negar_edicao_json(request, 'boletos em lote: parcela fora do escopo')

        parcelas = Parcela.objects.filter(pk__in=parcela_ids, pago=False)
        if not parcelas.exists():
            return JsonResponse({'sucesso': False, 'erro': 'Nenhuma parcela válida.'}, status=400)

        conta_bancaria = None
        if conta_bancaria_id:
            conta_bancaria = get_object_or_404(ContaBancaria, pk=conta_bancaria_id, ativo=True)
            if _conta_fora_da_edicao(request.user, conta_bancaria):
                return _negar_edicao_json(request, f'boletos em lote: conta {conta_bancaria.pk} fora do escopo')
            if parcelas.exclude(contrato__imobiliaria_id=conta_bancaria.imobiliaria_id).exists():
                return JsonResponse({'sucesso': False, 'erro': (
                    'A conta bancária escolhida não é da imobiliária destas parcelas.')}, status=400)

        resultados = []
        gerados = erros = bloqueados = 0

        for parcela in parcelas:
            pode, motivo = parcela.pode_gerar_boleto()
            if not pode and not force:
                resultados.append({'parcela_id': parcela.id, 'sucesso': False, 'bloqueado': True, 'erro': motivo})
                bloqueados += 1
                continue

            if parcela.tem_boleto and not force:
                resultados.append({'parcela_id': parcela.id, 'sucesso': True, 'ja_existe': True})
                continue

            try:
                res = parcela.gerar_boleto(conta_bancaria=conta_bancaria, force=force, enviar_email=enviar_email)
                if res and res.get('sucesso'):
                    gerados += 1
                    resultados.append({'parcela_id': parcela.id, 'sucesso': True, 'nosso_numero': res.get('nosso_numero')})
                else:
                    erros += 1
                    resultados.append({'parcela_id': parcela.id, 'sucesso': False, 'erro': res.get('erro') if res else 'Erro'})
            except Exception as e:
                logger.exception('Erro ao gerar boleto parcela pk=%s: %s', parcela.id, e)
                erros += 1
                resultados.append({'parcela_id': parcela.id, 'sucesso': False, 'erro': str(e)})

        return JsonResponse({'sucesso': True, 'gerados': gerados, 'erros': erros, 'bloqueados': bloqueados, 'resultados': resultados})

    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)
    except Exception as e:
        logger.exception(f"Erro em lote: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


# =============================================================================
# APIs REST - REVALIDAR BOLETOS
# =============================================================================

@login_required
@require_POST
def api_boletos_revalidar(request):
    """
    Revalida boletos com status GERADO, verificando se todos os dados
    necessários ainda estão presentes e consistentes.

    POST /api/boletos/revalidar/
    Body: {"parcela_ids": [1,2,3]}  -- se vazio, revalida todos com status GERADO
    """
    import json

    CAMPOS_OBRIG_BANCO = {
        '001': ['convenio'],
        '033': ['convenio'],
        '104': ['convenio'],
        '748': ['posto', 'byte_idt'],
        '756': [],
    }

    NOMES_BANCO = {
        '001': 'Banco do Brasil',
        '033': 'Santander',
        '104': 'Caixa Econômica',
        '237': 'Bradesco',
        '341': 'Itaú',
        '748': 'Sicredi',
        '756': 'Sicoob',
    }

    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)

    parcela_ids = data.get('parcela_ids', [])

    qs = _parcelas_do_usuario(request.user, Parcela.objects.filter(
        status_boleto=StatusBoleto.GERADO
    )).select_related(
        'conta_bancaria',
        'contrato',
        'contrato__comprador',
        'contrato__imovel',
        'contrato__imovel__imobiliaria',
    )

    if parcela_ids:
        qs = qs.filter(pk__in=parcela_ids)

    resultados = []
    validos = invalidos = 0

    for parcela in qs:
        erros_parcela = []

        # 1. Nosso número
        if not parcela.nosso_numero:
            erros_parcela.append('Sem nosso_numero')

        # 2. Conta bancária
        conta = parcela.conta_bancaria
        if not conta:
            erros_parcela.append('Sem conta bancária associada')
        else:
            banco = conta.banco
            nome_banco = NOMES_BANCO.get(banco, f'Banco {banco}')

            # Campos obrigatórios por banco
            campos_obrig = CAMPOS_OBRIG_BANCO.get(banco, [])
            for campo in campos_obrig:
                valor = getattr(conta, campo, '') or ''
                if not valor.strip():
                    erros_parcela.append(f'{nome_banco}: campo "{campo}" obrigatório ausente na conta bancária')

            # Agência e conta corrente básicos
            if not (conta.agencia or '').strip():
                erros_parcela.append('Agência bancária ausente')
            if not (conta.conta or '').strip():
                erros_parcela.append('Conta corrente ausente')

            # CNPJ da imobiliária
            imobiliaria = getattr(conta, 'imobiliaria', None)
            if imobiliaria and not (imobiliaria.cnpj or '').strip():
                erros_parcela.append('CNPJ da imobiliária ausente')

        # 3. Dados do comprador
        comprador = parcela.contrato.comprador if parcela.contrato_id else None
        if comprador:
            doc = (comprador.cpf or '') or (getattr(comprador, 'cnpj', '') or '')
            if not doc.strip():
                erros_parcela.append('Comprador sem CPF/CNPJ')
        else:
            erros_parcela.append('Sem comprador no contrato')

        if erros_parcela:
            invalidos += 1
            resultados.append({
                'parcela_id': parcela.id,
                'valido': False,
                'erros': erros_parcela,
                'contrato': parcela.contrato.numero_contrato if parcela.contrato_id else '-',
                'nosso_numero': parcela.nosso_numero or '-',
            })
        else:
            validos += 1
            resultados.append({
                'parcela_id': parcela.id,
                'valido': True,
                'erros': [],
                'contrato': parcela.contrato.numero_contrato if parcela.contrato_id else '-',
                'nosso_numero': parcela.nosso_numero,
            })

    total = validos + invalidos
    return JsonResponse({
        'sucesso': True,
        'total': total,
        'validos': validos,
        'invalidos': invalidos,
        'resultados': resultados,
    })



# =============================================================================
# APIs REST - CNAB REMESSA
# =============================================================================

@login_required
def api_cnab_remessa_listar(request):
    """API para listar remessas CNAB. GET /api/cnab/remessas/"""
    from .models import ArquivoRemessa

    qs = ArquivoRemessa.objects.select_related('conta_bancaria', 'conta_bancaria__imobiliaria').filter(
        conta_bancaria__imobiliaria__in=_imobs_para_usuario(request.user)).order_by('-data_geracao')

    if request.GET.get('conta_bancaria_id'):
        qs = qs.filter(conta_bancaria_id=request.GET['conta_bancaria_id'])
    if request.GET.get('status'):
        qs = qs.filter(status=request.GET['status'])

    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 20))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 20
    total = qs.count()
    arquivos = qs[(page-1)*per_page:page*per_page]

    remessas = [{
        'id': a.id, 'numero_remessa': a.numero_remessa, 'layout': a.layout,
        'nome_arquivo': a.nome_arquivo, 'status': a.status,
        'data_geracao': a.data_geracao.isoformat() if a.data_geracao else None,
        'quantidade_boletos': a.quantidade_boletos, 'valor_total': float(a.valor_total),
        'conta_bancaria': {'id': a.conta_bancaria.id, 'banco': a.conta_bancaria.banco},
    } for a in arquivos]

    return JsonResponse({'sucesso': True, 'remessas': remessas, 'total': total, 'page': page})


@login_required
def api_cnab_remessa_detalhe(request, remessa_id):
    """API para detalhes de remessa. GET /api/cnab/remessas/{id}/"""
    from .models import ArquivoRemessa

    arq = get_object_or_404(ArquivoRemessa.objects.select_related('conta_bancaria').prefetch_related('itens', 'itens__parcela'), pk=remessa_id)

    itens = [{'id': i.id, 'parcela_id': i.parcela_id, 'nosso_numero': i.nosso_numero,
              'valor': float(i.valor), 'data_vencimento': i.data_vencimento.strftime('%Y-%m-%d')} for i in arq.itens.all()]

    return JsonResponse({
        'sucesso': True,
        'remessa': {
            'id': arq.id, 'numero_remessa': arq.numero_remessa, 'layout': arq.layout,
            'nome_arquivo': arq.nome_arquivo, 'status': arq.status,
            'quantidade_boletos': arq.quantidade_boletos, 'valor_total': float(arq.valor_total),
            'pode_reenviar': arq.pode_reenviar,
        },
        'itens': itens
    })


@login_required
@require_POST
def api_cnab_remessa_gerar(request):
    """
    API para gerar remessa CNAB.
    POST /api/cnab/remessas/gerar/
    Body: {"conta_bancaria_id": 1, "parcela_ids": [1,2,3], "layout": "CNAB_240"}
    """
    import json
    from .models import StatusBoleto
    from .services.cnab_service import CNABService

    try:
        data = json.loads(request.body)
        conta_id = data.get('conta_bancaria_id')
        parcela_ids = data.get('parcela_ids', [])
        layout = data.get('layout', 'CNAB_240')

        if not conta_id:
            return JsonResponse({'sucesso': False, 'erro': 'Informe conta bancária.'}, status=400)
        if not parcela_ids:
            return JsonResponse({'sucesso': False, 'erro': 'Informe parcelas.'}, status=400)

        conta = get_object_or_404(ContaBancaria, pk=conta_id, ativo=True)

        # Revisão de acesso A2: conta e parcelas de imobiliárias em que o usuário
        # pode editar; a remessa nunca mistura parcelas de outra imobiliária.
        if _conta_fora_da_edicao(request.user, conta):
            return _negar_edicao_json(request, f'remessa: conta {conta.pk} fora do escopo')
        if _parcelas_fora_da_edicao(request.user, parcela_ids):
            return _negar_edicao_json(request, 'remessa: parcela fora do escopo')
        if Parcela.objects.filter(pk__in=parcela_ids).exclude(
                contrato__imobiliaria_id=conta.imobiliaria_id).exists():
            return JsonResponse({'sucesso': False, 'erro': (
                'Há parcelas de outra imobiliária: a remessa só leva parcelas da imobiliária da conta.')},
                status=400)

        # Contar pagas para informar ao chamador
        pagas_count = Parcela.objects.filter(pk__in=parcela_ids, pago=True).count()

        parcelas = Parcela.objects.filter(pk__in=parcela_ids, status_boleto=StatusBoleto.GERADO, pago=False)

        if not parcelas.exists():
            msg = 'Nenhuma parcela válida.'
            if pagas_count:
                msg = f'Todas as {pagas_count} parcela(s) selecionada(s) estão PAGAS. Parcelas pagas não entram em remessa.'
            return JsonResponse({'sucesso': False, 'erro': msg}, status=400)

        service = CNABService()
        resultado = service.gerar_remessa(list(parcelas), conta, layout)

        if resultado.get('sucesso'):
            arq = resultado['arquivo_remessa']
            return JsonResponse({
                'sucesso': True,
                'remessa': {
                    'id': arq.id, 'numero_remessa': arq.numero_remessa, 'nome_arquivo': arq.nome_arquivo,
                    'quantidade_boletos': resultado.get('quantidade_boletos'),
                    'valor_total': float(resultado.get('valor_total', 0))}
            })
        return JsonResponse({'sucesso': False, 'erro': resultado.get('erro')}, status=400)

    except json.JSONDecodeError:
        return JsonResponse({'sucesso': False, 'erro': 'JSON inválido.'}, status=400)
    except Exception as e:
        logger.exception(f"Erro ao gerar remessa: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
@require_GET
def api_cnab_boletos_pendentes_count(request):
    """Contagem rápida de boletos disponíveis para nova remessa (badge navbar)."""
    try:
        from .services.cnab_service import CNABService
        count = len(CNABService().obter_boletos_sem_remessa(imobiliaria_ids=_imob_ids_restritos(request.user)))
        return JsonResponse({'count': count})
    except Exception as e:
        logger.exception("Erro em api_cnab_boletos_pendentes_count: %s", e)
        return JsonResponse({'count': 0})


@login_required
def api_cnab_boletos_disponiveis(request):
    """
    API para listar boletos disponíveis para remessa.
    GET /api/cnab/boletos-disponiveis/
    Params: conta_bancaria_id, imobiliaria_id, contrato_id (todos opcionais)
    """
    from .services.cnab_service import CNABService

    conta_id = request.GET.get('conta_bancaria_id')
    imobiliaria_id = request.GET.get('imobiliaria_id') or None
    contrato_id = request.GET.get('contrato_id') or None

    conta = None
    if conta_id:
        conta = get_object_or_404(ContaBancaria, pk=conta_id, ativo=True,
                                  imobiliaria__in=_imobs_para_usuario(request.user))

    service = CNABService()
    boletos = service.obter_boletos_sem_remessa(
        conta_bancaria=conta,
        imobiliaria_id=imobiliaria_id,
        contrato_id=contrato_id,
        imobiliaria_ids=_imob_ids_restritos(request.user),
    )

    data = [{
        'parcela_id': p.id,
        'numero_contrato': p.contrato.numero_contrato,
        'numero_parcela': p.numero_parcela,
        'nosso_numero': p.nosso_numero,
        'valor': float(p.valor_boleto or p.valor_atual),
        'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
        'comprador': p.contrato.comprador.nome,
        'conta_bancaria_id': p.conta_bancaria_id,
        'conta_bancaria': str(p.conta_bancaria) if p.conta_bancaria else None,
    } for p in boletos]

    return JsonResponse({'sucesso': True, 'boletos': data, 'total': len(data)})


# =============================================================================
# APIs REST - CNAB RETORNO
# =============================================================================

@login_required
def api_cnab_retorno_listar(request):
    """API para listar retornos CNAB. GET /api/cnab/retornos/"""
    from .models import ArquivoRetorno
    from .services.retorno_situacao import anotar_contadores

    qs = anotar_contadores(ArquivoRetorno.objects.select_related('conta_bancaria').filter(
        conta_bancaria__imobiliaria__in=_imobs_para_usuario(request.user),
    )).order_by('-data_upload')

    if request.GET.get('conta_bancaria_id'):
        qs = qs.filter(conta_bancaria_id=request.GET['conta_bancaria_id'])
    if request.GET.get('status'):
        qs = qs.filter(status=request.GET['status'])

    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 20))), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 20
    total = qs.count()
    arquivos = qs[(page-1)*per_page:page*per_page]

    retornos = [{
        'id': a.id, 'nome_arquivo': a.nome_arquivo, 'layout': a.layout, 'status': a.status,
        'data_upload': a.data_upload.isoformat() if a.data_upload else None,
        'total_registros': a.total_registros, 'registros_processados': a.registros_processados,
        'registros_erro': a.registros_erro,
        'pagamentos_recebidos': a.n_pagamentos, 'recusados': a.n_recusados,
        'divergencias': a.n_divergencias,
        'valor_total_pago': float(a.valor_total_pago),
    } for a in arquivos]

    return JsonResponse({'sucesso': True, 'retornos': retornos, 'total': total, 'page': page})


@login_required
def api_cnab_retorno_detalhe(request, retorno_id):
    """API para detalhes de retorno. GET /api/cnab/retornos/{id}/"""
    from .models import ArquivoRetorno
    from .services.retorno_situacao import contar_situacoes, situacao_item

    arq = get_object_or_404(ArquivoRetorno.objects.select_related('conta_bancaria').prefetch_related('itens'), pk=retorno_id)

    itens = [{'id': i.id, 'nosso_numero': i.nosso_numero, 'codigo_ocorrencia': i.codigo_ocorrencia,
              'tipo_ocorrencia': i.tipo_ocorrencia, 'situacao': situacao_item(i),
              'motivo_ocorrencia': i.motivo_ocorrencia,
              'valor_pago': float(i.valor_pago) if i.valor_pago else None,
              'data_credito': i.data_credito.strftime('%Y-%m-%d') if i.data_credito else None, 'processado': i.processado} for i in arq.itens.all()]
    contagem = contar_situacoes(arq.itens.all())

    return JsonResponse({
        'sucesso': True,
        'retorno': {
            'id': arq.id, 'nome_arquivo': arq.nome_arquivo, 'layout': arq.layout, 'status': arq.status,
            'total_registros': arq.total_registros, 'registros_processados': arq.registros_processados,
            'registros_erro': arq.registros_erro, 'valor_total_pago': float(arq.valor_total_pago),
            'pagamentos_recebidos': contagem['PAGAMENTO_RECEBIDO'], 'recusados': contagem['RECUSADO'],
            'divergencias': contagem['AGUARDANDO_ESCOLHA'],
        },
        'itens': itens
    })


@login_required
@require_POST
def api_cnab_retorno_processar(request, retorno_id):
    """API para processar retorno CNAB. POST /api/cnab/retornos/{id}/processar/"""
    from .models import ArquivoRetorno, StatusArquivoRetorno
    from .services.cnab_service import CNABService

    arquivo = get_object_or_404(ArquivoRetorno, pk=retorno_id)

    if arquivo.status == StatusArquivoRetorno.PROCESSADO:
        return JsonResponse({'sucesso': False, 'erro': 'Já processado.'}, status=400)

    try:
        service = CNABService()
        resultado = service.processar_retorno(arquivo)

        if resultado.get('sucesso'):
            return JsonResponse({
                'sucesso': True, 'total_registros': resultado.get('total_registros', 0),
                'processados': resultado.get('processados', 0), 'liquidacoes': resultado.get('liquidacoes', 0),
            })
        return JsonResponse({'sucesso': False, 'erro': resultado.get('erro')}, status=400)

    except Exception as e:
        logger.exception(f"Erro ao processar retorno: {e}")
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
@login_required
@require_POST
def api_brcobranca_solicitar(request):
    """
    Fase 1 do mecanismo de fila para geração de boletos.

    Verifica rapidamente se o brcobranca-api está no ar (timeout=2s).
    - Se sim  → {"status": "pronto",   "wait": 0}   (cliente gera imediatamente)
    - Se não  → {"status": "acordando","wait": 60}  (cliente aguarda countdown)
      e dispara warm-up assíncrono em background thread.
    """
    from financeiro.services.boleto_service import BoletoService
    service = BoletoService()
    if service.verificar_api_rapido():
        return JsonResponse({'status': 'pronto', 'wait': 0})
    service.acordar_async()
    from django.conf import settings as _s
    wait = getattr(_s, 'BRCOBRANCA_COLD_START_WAIT', 60)
    return JsonResponse({'status': 'acordando', 'wait': wait})


@login_required
def api_contas_bancarias(request):
    """API para listar contas bancárias. GET /api/contas-bancarias/

    Requer login e é limitada às imobiliárias do usuário (dados sensíveis:
    agência/conta/convênio).
    """
    imobs = _imobs_para_usuario(request.user)
    qs = (ContaBancaria.objects.filter(ativo=True, imobiliaria__in=imobs)
          .select_related('imobiliaria'))

    if request.GET.get('imobiliaria_id'):
        qs = qs.filter(imobiliaria_id=request.GET['imobiliaria_id'])

    contas = [{
        'id': c.id, 'banco': c.banco, 'descricao': c.descricao, 'agencia': c.agencia, 'conta': c.conta,
        'convenio': c.convenio, 'carteira': c.carteira, 'layout_cnab': c.layout_cnab, 'principal': c.principal,
        'imobiliaria': {'id': c.imobiliaria.id, 'nome': c.imobiliaria.nome}
    } for c in qs]

    return JsonResponse({'sucesso': True, 'contas': contas})


# ==========================================================================
# API - NOTIFICAÇÕES
# ==========================================================================

@login_required
@require_GET
def api_reajustes_pendentes_count(request):
    """Retorna contagem de contratos ativos com reajuste pendente (badge navbar).

    Usa prefetch_related para evitar N×M queries: 2 queries no total
    em vez de uma por ciclo por contrato.
    """
    try:
        from contratos.models import TipoCorrecao
        from django.db.models import Prefetch

        hoje = timezone.localdate()

        contratos_ativos = _contratos_do_usuario(request.user).filter(
            status=StatusContrato.ATIVO
        ).exclude(tipo_correcao=TipoCorrecao.FIXO).only(
            'pk', 'data_contrato', 'numero_parcelas', 'prazo_reajuste_meses', 'tipo_correcao'
        ).prefetch_related(
            Prefetch(
                'reajustes',
                queryset=Reajuste.objects.filter(aplicado=True).only('contrato_id', 'ciclo'),
                to_attr='reajustes_aplicados_cache',
            )
        )

        count = 0
        for contrato in contratos_ativos:
            # Pular contratos com dados incompletos
            if not contrato.data_contrato or not contrato.numero_parcelas:
                continue

            ciclos_aplicados = {r.ciclo for r in contrato.reajustes_aplicados_cache}
            prazo = contrato.prazo_reajuste_meses or 12
            total_ciclos = (contrato.numero_parcelas - 1) // prazo + 1

            for ciclo in range(2, total_ciclos + 1):
                data_reajuste = contrato.data_contrato + relativedelta(months=(ciclo - 1) * prazo)
                if hoje < data_reajuste:
                    break
                if ciclo not in ciclos_aplicados:
                    count += 1
                    break

        return JsonResponse({'count': count})
    except Exception as e:
        logger.exception("Erro em api_reajustes_pendentes_count: %s", e)
        return JsonResponse({'count': 0})


@login_required
@require_GET
def api_sidebar_pendencias(request):
    """Retorna todos os contadores de pendências para a sidebar em uma única chamada."""
    from contratos.models import TipoCorrecao
    from django.db.models import Prefetch
    from .services.cnab_service import CNABService

    hoje = timezone.localdate()

    # 1+2. Parcelas vencidas e boletos não gerados — 1 aggregate em vez de 2 counts
    try:
        _prazo = hoje + relativedelta(days=30)
        _p_agg = _parcelas_do_usuario(request.user, Parcela.objects.filter(pago=False)).aggregate(
            vencidas=Count('id', filter=Q(data_vencimento__lt=hoje)),
            sem_boleto=Count('id', filter=Q(boleto_gerado=False, data_vencimento__lte=_prazo)),
        )
        parcelas_vencidas = _p_agg['vencidas']
        boletos_nao_gerados = _p_agg['sem_boleto']
    except Exception:
        parcelas_vencidas = 0
        boletos_nao_gerados = 0

    # 3. Boletos aguardando remessa CNAB
    try:
        boletos_sem_remessa = len(CNABService().obter_boletos_sem_remessa(imobiliaria_ids=_imob_ids_restritos(request.user)))
    except Exception:
        boletos_sem_remessa = 0

    # 4. Reajustes pendentes
    try:
        contratos_ativos = _contratos_do_usuario(request.user).filter(
            status=StatusContrato.ATIVO
        ).exclude(tipo_correcao=TipoCorrecao.FIXO).only(
            'pk', 'data_contrato', 'numero_parcelas', 'prazo_reajuste_meses', 'tipo_correcao'
        ).prefetch_related(
            Prefetch(
                'reajustes',
                queryset=Reajuste.objects.filter(aplicado=True).only('contrato_id', 'ciclo'),
                to_attr='_reaj_cache',
            )
        )
        reajustes_pendentes = 0
        for contrato in contratos_ativos:
            if not contrato.data_contrato or not contrato.numero_parcelas:
                continue
            ciclos_aplicados = {r.ciclo for r in contrato._reaj_cache}
            prazo = contrato.prazo_reajuste_meses or 12
            total_ciclos = (contrato.numero_parcelas - 1) // prazo + 1
            for ciclo in range(2, total_ciclos + 1):
                data_reajuste = contrato.data_contrato + relativedelta(months=(ciclo - 1) * prazo)
                if hoje < data_reajuste:
                    break
                if ciclo not in ciclos_aplicados:
                    reajustes_pendentes += 1
                    break
    except Exception:
        reajustes_pendentes = 0

    return JsonResponse({
        'parcelas_vencidas': parcelas_vencidas,
        'boletos_nao_gerados': boletos_nao_gerados,
        'boletos_sem_remessa': boletos_sem_remessa,
        'reajustes_pendentes': reajustes_pendentes,
    })


# ==========================================================================
# FASE 9 — APIs P2
# ==========================================================================

def _serializar_parcela(p, hoje):
    """Serializa uma parcela para JSON (helper compartilhado)."""
    return {
        'id': p.id,
        'contrato': {
            'id': p.contrato.id,
            'numero': p.contrato.numero_contrato,
        },
        'comprador': p.contrato.comprador.nome,
        'imobiliaria': {
            'id': p.contrato.imobiliaria_id,
            'nome': p.contrato.imobiliaria.nome_fantasia or p.contrato.imobiliaria.razao_social,
        },
        'numero_parcela': p.numero_parcela,
        'total_parcelas': p.contrato.numero_parcelas,
        'data_vencimento': p.data_vencimento.strftime('%Y-%m-%d'),
        'valor_atual': float(p.valor_atual),
        'pago': p.pago,
        'data_pagamento': p.data_pagamento.strftime('%Y-%m-%d') if p.data_pagamento else None,
        'dias_atraso': max(0, (hoje - p.data_vencimento).days) if not p.pago and p.data_vencimento < hoje else 0,
        'status_boleto': p.status_boleto,
        'tem_boleto': p.tem_boleto,
        'linha_digitavel': p.linha_digitavel or '',
    }


def _filtrar_parcelas_periodo(qs, request, hoje):
    """Aplica filtros comuns de período e status."""
    status = request.GET.get('status', '')
    data_inicio = request.GET.get('data_inicio', '')
    data_fim = request.GET.get('data_fim', '')

    if status == 'pago':
        qs = qs.filter(pago=True)
    elif status == 'pendente':
        qs = qs.filter(pago=False, data_vencimento__gte=hoje)
    elif status == 'vencido':
        qs = qs.filter(pago=False, data_vencimento__lt=hoje)
    elif status == 'a_vencer':
        qs = qs.filter(pago=False, data_vencimento__gte=hoje)

    if data_inicio:
        try:
            from datetime import datetime as dt
            qs = qs.filter(data_vencimento__gte=dt.strptime(data_inicio, '%Y-%m-%d').date())
        except ValueError:
            pass  # Invalid date format — ignore filter
    if data_fim:
        try:
            from datetime import datetime as dt
            qs = qs.filter(data_vencimento__lte=dt.strptime(data_fim, '%Y-%m-%d').date())
        except ValueError:
            pass  # Invalid date format — ignore filter
    return qs


def _paginar(qs, request):
    """Retorna (items, total, page, per_page)."""
    try:
        page = max(1, int(request.GET.get('page', 1)))
        per_page = min(max(1, int(request.GET.get('per_page', 50))), 200)
    except (ValueError, TypeError):
        page, per_page = 1, 50
    total = qs.count()
    offset = (page - 1) * per_page
    return qs[offset:offset + per_page], total, page, per_page


# --------------------------------------------------------------------------
# 4-P2-1 : GET /financeiro/api/contabilidade/vencimentos/
# --------------------------------------------------------------------------

@login_required
@require_GET
def api_contabilidade_vencimentos(request):
    """
    Lista vencimentos consolidados para a Contabilidade.

    Filtros: imobiliaria, status, data_inicio, data_fim, comprador, page, per_page
    """
    hoje = timezone.now().date()

    qs = _parcelas_do_usuario(request.user).select_related(
        'contrato', 'contrato__comprador', 'contrato__imobiliaria'
    )

    imobiliaria_id = request.GET.get('imobiliaria')
    if imobiliaria_id:
        qs = qs.filter(contrato__imobiliaria_id=imobiliaria_id)

    comprador_id = request.GET.get('comprador')
    if comprador_id:
        qs = qs.filter(contrato__comprador_id=comprador_id)

    qs = _filtrar_parcelas_periodo(qs, request, hoje)
    qs = qs.order_by('data_vencimento', 'contrato_id', 'numero_parcela')

    totais = qs.aggregate(
        total_valor=Sum('valor_atual'),
        total_pago=Sum('valor_pago', filter=Q(pago=True)),
        quantidade=Count('id'),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    page_qs, total, page, per_page = _paginar(qs, request)
    parcelas = [_serializar_parcela(p, hoje) for p in page_qs]

    return JsonResponse({
        'sucesso': True,
        'parcelas': parcelas,
        'total': total,
        'page': page,
        'per_page': per_page,
        'totais': {
            'quantidade': totais['quantidade'] or 0,
            'valor_total': float(totais['total_valor'] or 0),
            'valor_pago': float(totais['total_pago'] or 0),
            'quantidade_vencidas': totais['vencidas'] or 0,
        },
    })


# --------------------------------------------------------------------------
# 4-P2-2 : POST /financeiro/api/contabilidade/boletos/gerar/massa/
# --------------------------------------------------------------------------
# Re-usa api_gerar_boletos_lote (registrado como alias na urls.py)

api_contabilidade_boletos_massa = api_gerar_boletos_lote


# --------------------------------------------------------------------------
# 4-P2-3 : GET /financeiro/api/imobiliaria/<id>/vencimentos/
# --------------------------------------------------------------------------

@login_required
@require_GET
def api_imobiliaria_vencimentos(request, imobiliaria_id):
    """
    Lista vencimentos de uma imobiliária específica.

    Filtros: status, data_inicio, data_fim, comprador, page, per_page
    """
    imobiliaria = get_object_or_404(Imobiliaria, pk=imobiliaria_id)
    hoje = timezone.now().date()

    qs = Parcela.objects.select_related(
        'contrato', 'contrato__comprador', 'contrato__imobiliaria'
    ).filter(contrato__imobiliaria=imobiliaria)

    comprador_id = request.GET.get('comprador')
    if comprador_id:
        qs = qs.filter(contrato__comprador_id=comprador_id)

    qs = _filtrar_parcelas_periodo(qs, request, hoje)
    qs = qs.order_by('data_vencimento', 'numero_parcela')

    totais = qs.aggregate(
        total_valor=Sum('valor_atual'),
        total_pago=Sum('valor_pago', filter=Q(pago=True)),
        quantidade=Count('id'),
        vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )

    page_qs, total, page, per_page = _paginar(qs, request)
    parcelas = [_serializar_parcela(p, hoje) for p in page_qs]

    return JsonResponse({
        'sucesso': True,
        'imobiliaria': {
            'id': imobiliaria.id,
            'nome': imobiliaria.nome_fantasia or imobiliaria.razao_social,
        },
        'parcelas': parcelas,
        'total': total,
        'page': page,
        'per_page': per_page,
        'totais': {
            'quantidade': totais['quantidade'] or 0,
            'valor_total': float(totais['total_valor'] or 0),
            'valor_pago': float(totais['total_pago'] or 0),
            'quantidade_vencidas': totais['vencidas'] or 0,
        },
    })


# --------------------------------------------------------------------------
# 4-P2-4 : GET /financeiro/api/imobiliaria/<id>/fluxo-caixa/
# --------------------------------------------------------------------------

@login_required
@require_GET
def api_imobiliaria_fluxo_caixa(request, imobiliaria_id):
    """
    Fluxo de caixa mensal previsto vs realizado para uma imobiliária.

    Retorna os últimos 6 meses + próximos 6 meses.
    """
    imobiliaria = get_object_or_404(Imobiliaria, pk=imobiliaria_id)
    hoje = timezone.now().date()
    meses_nomes = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']

    base_qs = Parcela.objects.filter(contrato__imobiliaria=imobiliaria)

    # 1 query com TruncMonth em vez de 12 aggregates individuais
    inicio_fluxo = (hoje - relativedelta(months=5)).replace(day=1)
    fim_fluxo = (hoje + relativedelta(months=6, day=1)) - timedelta(days=1)
    fluxo_por_mes = {
        row['mes']: row
        for row in base_qs.filter(
            data_vencimento__gte=inicio_fluxo,
            data_vencimento__lte=fim_fluxo,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            esperado=Sum('valor_atual'),
            recebido=Sum('valor_pago', filter=Q(pago=True)),
            qtd_total=Count('id'),
            qtd_pago=Count('id', filter=Q(pago=True)),
            qtd_vencido=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
        ).order_by('mes')
    }

    meses = []
    for i in range(-5, 7):
        ref = hoje + relativedelta(months=i)
        chave = ref.replace(day=1)
        row = fluxo_por_mes.get(chave, {})
        esp = row.get('esperado') or 0
        rec = row.get('recebido') or 0
        meses.append({
            'mes': f"{meses_nomes[ref.month - 1]}/{ref.year}",
            'ano_mes': ref.strftime('%Y-%m'),
            'passado': i < 0,
            'corrente': i == 0,
            'futuro': i > 0,
            'esperado': float(esp),
            'recebido': float(rec),
            'pendente': float(esp - rec),
            'qtd_total': row.get('qtd_total') or 0,
            'qtd_pago': row.get('qtd_pago') or 0,
            'qtd_vencido': row.get('qtd_vencido') or 0,
        })

    return JsonResponse({
        'sucesso': True,
        'imobiliaria': {
            'id': imobiliaria.id,
            'nome': imobiliaria.nome_fantasia or imobiliaria.razao_social,
        },
        'meses': meses,
    })


# =============================================================================
# OFX — Importação de Extrato Bancário para Quitação de Parcelas
# =============================================================================

@login_required
def upload_ofx(request):
    """
    GET  → página de upload do extrato OFX
    POST → processa o arquivo OFX e retorna JSON com resultado da reconciliação
    """
    from financeiro.services.ofx_service import processar_ofx_upload

    if request.method == 'GET':
        # Só as imobiliárias do usuário (multi-tenant)
        imobs = _imobs_para_usuario(request.user)
        imobiliarias = imobs.order_by('razao_social')
        return render(request, 'financeiro/ofx_upload.html', {
            'imobiliarias': imobiliarias,
            # P2: nessas, só simular (o servidor recusa importar e conciliar)
            'imobs_so_leitura': _imob_ids_so_leitura(request.user, imobs),
        })

    # POST — processa arquivo
    arquivo = request.FILES.get('arquivo_ofx')
    if not arquivo:
        return JsonResponse({'sucesso': False, 'erro': 'Nenhum arquivo enviado'}, status=400)

    if not arquivo.name.lower().endswith('.ofx'):
        return JsonResponse({'sucesso': False, 'erro': 'Arquivo deve ter extensão .ofx'}, status=400)

    # Limite de tamanho: 5 MB
    if arquivo.size > 5 * 1024 * 1024:
        return JsonResponse({'sucesso': False, 'erro': 'Arquivo muito grande (máximo 5 MB)'}, status=400)

    # Imobiliária obrigatória e do escopo do usuário: sem ela a conciliação
    # alcançaria parcelas de todos os tenants.
    imobiliaria_id = (request.POST.get('imobiliaria_id') or '').strip()
    if not imobiliaria_id:
        return JsonResponse({'sucesso': False, 'erro': 'Selecione a imobiliária'}, status=400)
    if not imobiliaria_id.isdigit():
        from django.http import Http404
        raise Http404
    imobiliaria = get_object_or_404(_imobs_para_usuario(request.user), pk=int(imobiliaria_id))

    dry_run = request.POST.get('dry_run', '').lower() in ('1', 'true', 'yes', 'on')
    # Grupo C: a simulação (dry_run) é leitura; conciliar de verdade dá baixa → pode_editar.
    if not dry_run and _imob_fora_da_edicao(request.user, imobiliaria.pk):
        return _negar_edicao_json(request, 'importar OFX sem pode_editar')

    try:
        conteudo = arquivo.read()
        resultado = processar_ofx_upload(
            conteudo,
            imobiliaria=imobiliaria,
            dry_run=dry_run,
        )
    except Exception as e:
        logger.exception('OFX upload: erro ao processar arquivo')
        return JsonResponse({'sucesso': False, 'erro': f'Erro ao processar arquivo: {e}'}, status=500)

    return JsonResponse(_ofx_resultado_json(resultado, request.user, imobiliaria))


def _ofx_parcela_json(parcela, data_credito=None, valor_credito=None):
    """
    Dados de uma parcela para a tela de conciliação OFX (escolha manual).

    Com a data e o valor do crédito, inclui as diferenças usadas na comparação
    lado a lado dos candidatos (HU-10):
      - dif_dias: dias corridos do vencimento até o crédito (positivo = crédito
        depois do vencimento; negativo = antes);
      - dif_valor: valor do crédito menos o valor atual da parcela.
    """
    contrato = parcela.contrato
    comprador = getattr(contrato, 'comprador', None)
    dados = {
        'id': parcela.pk,
        'numero_parcela': parcela.numero_parcela,
        'total_parcelas': contrato.numero_parcelas,
        'nosso_numero': parcela.nosso_numero,
        'contrato_id': parcela.contrato_id,
        'numero_contrato': contrato.numero_contrato,
        'comprador': getattr(comprador, 'nome', '') or '',
        'vencimento': parcela.data_vencimento.isoformat() if parcela.data_vencimento else None,
        'valor': str(parcela.valor_atual),
        'dif_dias': None,
        'dif_valor': None,
    }
    if data_credito and parcela.data_vencimento:
        dados['dif_dias'] = (data_credito - parcela.data_vencimento).days
    if valor_credito is not None:
        dados['dif_valor'] = str(Decimal(valor_credito) - parcela.valor_atual)
    return dados


# HU-10: grupos do resultado da importação, na ordem em que aparecem na tela.
OFX_GRUPOS = (
    ('IDENTIFICADO', 'Identificado'),
    ('CONFERENCIA', 'Conferência necessária'),
    ('DIVERGENTE', 'Divergente'),
    ('SEM_CORRESPONDENCIA', 'Sem correspondência'),
    ('JA_REGISTRADO', 'Já registrado'),
    ('DEBITO', 'Débitos ignorados'),
)


def _ofx_grupo(rec):
    """
    Grupo do resultado (HU-10), derivado da situação devolvida pelo serviço:
      - Identificado: baixa automática (critérios 1 e 2), feita ou simulada;
      - Conferência necessária: mais de uma parcela candidata (AMBIGUA) ou
        falha ao baixar a parcela identificada (ERRO);
      - Divergente: uma parcela encontrada, mas valor, vencimento ou histórico
        não batem o suficiente para baixar sozinho (SUGERIDA);
      - Sem correspondência: crédito sem parcela compatível;
      - Já registrado: FITID já importado ou nosso número de parcela já paga;
      - Débitos ignorados: lançamentos de saída do extrato.
    """
    if rec.reconciliada:
        return 'IDENTIFICADO'
    situacao = rec.confianca
    if situacao in ('AMBIGUA', 'ERRO'):
        return 'CONFERENCIA'
    if situacao == 'SUGERIDA':
        return 'DIVERGENTE'
    if situacao in ('DUPLICADA', 'JA_PAGA'):
        return 'JA_REGISTRADO'
    if rec.transacao.valor <= 0:
        return 'DEBITO'
    return 'SEM_CORRESPONDENCIA'


def _ofx_resultado_json(resultado, usuario, imobiliaria):
    """Serializa o resultado da importação OFX, com o token da escolha manual."""
    from financeiro.services.ofx_service import SITUACOES_ESCOLHA_MANUAL, assinar_escolha

    dry_run = bool(resultado.get('dry_run'))
    resultados_json = []
    grupos = {chave: 0 for chave, _ in OFX_GRUPOS}
    for rec in resultado.get('resultados', []):
        tx = rec.transacao
        grupo = _ofx_grupo(rec)
        grupos[grupo] += 1
        item = {
            'fitid': tx.fitid,
            'data': str(tx.data) if tx.data else None,
            'valor': str(tx.valor),
            'memo': tx.memo,
            'reconciliada': rec.reconciliada,
            'simulada': rec.simulada,
            'confianca': rec.confianca,
            'criterio': rec.criterio,
            'motivo': rec.motivo,
            'candidatos': rec.candidatos,
            'candidatas': [_ofx_parcela_json(p, tx.data, tx.valor) for p in rec.parcelas_candidatas],
            'token_escolha': None,
            'grupo': grupo,
        }
        if rec.parcela:
            item['parcela'] = _ofx_parcela_json(rec.parcela, tx.data, tx.valor)
        # Escolha manual (D05): só créditos não baixados, com FITID, fora da simulação
        if (not dry_run and not rec.reconciliada and tx.valor > 0 and tx.fitid
                and rec.confianca in SITUACOES_ESCOLHA_MANUAL):
            item['token_escolha'] = assinar_escolha(rec, usuario, imobiliaria)
        resultados_json.append(item)

    return {
        'sucesso': True,
        'dry_run': dry_run,
        'imobiliaria_id': imobiliaria.pk,
        'total_transacoes': resultado['total_transacoes'],
        'reconciliadas': resultado['reconciliadas'],
        'nao_reconciliadas': resultado['nao_reconciliadas'],
        'sugeridas': resultado.get('sugeridas', 0),
        'ambiguas': resultado.get('ambiguas', 0),
        'pendentes': resultado.get('pendentes', 0),
        'duplicadas': resultado.get('duplicadas', 0),
        'ja_pagas': resultado.get('ja_pagas', 0),
        'parcelas_quitadas': [p.pk for p in resultado.get('parcelas_quitadas', [])],
        'grupos': grupos,
        'grupos_rotulos': dict(OFX_GRUPOS),
        'resultados': resultados_json,
        'parser': resultado.get('parser', 'python'),
    }


@login_required
@require_GET
def ofx_buscar_parcelas(request):
    """
    Pesquisa parcelas em aberto para a escolha manual da conciliação OFX (D05),
    só na imobiliária informada e dentro do escopo do usuário.

    GET ?imobiliaria_id=&q= (número do contrato ou nome do comprador)
    """
    from django.http import Http404
    imobiliaria_id = (request.GET.get('imobiliaria_id') or '').strip()
    if not imobiliaria_id.isdigit():
        raise Http404
    imobiliaria = get_object_or_404(_imobs_para_usuario(request.user), pk=int(imobiliaria_id))

    termo = (request.GET.get('q') or '').strip()
    if len(termo) < 2:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Digite ao menos 2 caracteres para pesquisar.'},
            status=400)

    qs = (Parcela.objects
          .filter(contrato__imobiliaria=imobiliaria, pago=False, tipo_parcela=TipoParcela.NORMAL)
          .filter(Q(contrato__numero_contrato__icontains=termo)
                  | Q(contrato__comprador__nome__icontains=termo))
          .select_related('contrato', 'contrato__comprador')
          .order_by('data_vencimento', 'contrato__numero_contrato', 'numero_parcela'))
    limite = 30
    parcelas = list(qs[:limite + 1])

    # Com o token da escolha, as parcelas pesquisadas trazem as diferenças de
    # dias e de valor em relação ao crédito, como as candidatas (HU-10).
    data_credito = valor_credito = None
    token = request.GET.get('token')
    if token:
        from financeiro.services.ofx_service import ConciliacaoManualErro, ler_escolha
        try:
            dados = ler_escolha(token)
        except ConciliacaoManualErro:
            dados = {}
        if dados.get('u') == request.user.pk and dados.get('i') == imobiliaria.pk:
            from datetime import date as _date
            data_credito = _date.fromisoformat(dados['d']) if dados.get('d') else None
            valor_credito = dados.get('v')
    return JsonResponse({
        'sucesso': True,
        'parcelas': [_ofx_parcela_json(p, data_credito, valor_credito) for p in parcelas[:limite]],
        'mais_resultados': len(parcelas) > limite,
    })


@login_required
@require_POST
def ofx_conciliar_manual(request):
    """
    Confirma a escolha manual da parcela para um crédito do extrato OFX (D05).

    POST token (devolvido pela importação) + parcela_id. A parcela precisa ser
    da imobiliária da importação e do escopo do usuário (senão 404). A baixa
    segue o mesmo caminho da conciliação automática, grava o FITID e registra a
    escolha em LogAuditoria, tudo numa única transação.
    """
    from django.http import Http404
    from financeiro.services.ofx_service import (
        ConciliacaoManualErro, conciliar_manual, ler_escolha,
    )

    try:
        dados = ler_escolha(request.POST.get('token'))
    except ConciliacaoManualErro as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)

    # O token é pessoal: outro usuário não confirma a importação de alguém.
    if dados.get('u') != request.user.pk:
        raise Http404
    imobiliaria = get_object_or_404(_imobs_para_usuario(request.user), pk=dados.get('i'))
    if _imob_fora_da_edicao(request.user, imobiliaria.pk):
        return _negar_edicao_json(request, 'conciliar OFX manualmente sem pode_editar')

    parcela_id = (request.POST.get('parcela_id') or '').strip()
    if not parcela_id.isdigit():
        return JsonResponse({'sucesso': False, 'erro': 'Selecione uma parcela.'}, status=400)
    get_object_or_404(Parcela, pk=int(parcela_id), contrato__imobiliaria=imobiliaria)

    ip = ip_do_cliente(request)
    try:
        parcela = conciliar_manual(
            parcela_id=int(parcela_id), imobiliaria=imobiliaria, dados=dados,
            usuario=request.user, ip=ip,
        )
    except ConciliacaoManualErro as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=409)
    except Exception:
        logger.exception('OFX escolha manual: falha ao baixar parcela pk=%s', parcela_id)
        return JsonResponse(
            {'sucesso': False, 'erro': 'Não foi possível baixar a parcela. Nada foi gravado.'},
            status=500)

    parcela = Parcela.objects.select_related('contrato', 'contrato__comprador').get(pk=parcela.pk)
    return JsonResponse({
        'sucesso': True,
        'mensagem': (f'Parcela {parcela.numero_parcela} do contrato '
                     f'{parcela.contrato.numero_contrato} baixada com o crédito do extrato.'),
        'parcela': _ofx_parcela_json(parcela, parcela.data_pagamento, dados.get('v')),
    })


# =============================================================================
# WhatsApp / SMS — Envio de Boleto via Twilio
# =============================================================================

@login_required
@require_POST
def _telefone_para_envio(request, parcela):
    """Extrai o telefone do body (JSON/form) com fallback para o comprador."""
    import json as _json
    telefone = None
    try:
        body = _json.loads(request.body) if request.body else {}
        telefone = body.get('telefone')
    except (_json.JSONDecodeError, ValueError):
        telefone = request.POST.get('telefone')
    if not telefone:
        telefone = (
            getattr(parcela.contrato.comprador, 'celular', '')
            or getattr(parcela.contrato.comprador, 'telefone', '')
        )
    return telefone


def _valor_para_envio(parcela):
    """
    D32: valor da parcela nas mensagens de boleto (WhatsApp/SMS).

    Parcela vencida e em aberto (vencimento antes de hoje, data local) vai com
    o total atualizado (principal + multa + juros) — o mesmo da 2ª via e do
    link público. Parcela a vencer vai com o valor nominal.
    """
    hoje = timezone.localdate()
    if not parcela.pago and parcela.data_vencimento and parcela.data_vencimento < hoje:
        from .services.valor_atualizado import valor_atualizado_parcela
        return valor_atualizado_parcela(parcela, hoje).total
    return parcela.valor_atual


def _link_publico_boleto(parcela):
    """Link público completo do boleto (SITE_URL + token), '' se indisponível.

    D33: link vencido ou invalidado não vai na mensagem (levaria a uma página
    indisponível); a equipe gera um novo pela tela da parcela.
    """
    from django.conf import settings
    from .services.boleto_publico import link_publico_valido
    base = getattr(settings, 'SITE_URL', '')
    if base and parcela.tem_boleto and link_publico_valido(parcela):
        return f"{base}{parcela.get_link_publico()}"
    return ''


def _registrar_notificacao_direta(parcela, tipo, destinatario, assunto, mensagem, sucesso,
                                  external_id='', erro=None):
    """
    Registra o envio direto em Notificacao para rastreamento unificado.
    Bloqueio do modo de teste (``erro`` EnvioBloqueadoModoTeste) vira BLOQUEADA.
    """
    try:
        from notificacoes.models import Notificacao, OrigemNotificacao, StatusNotificacao
        from notificacoes.modo_teste import EnvioBloqueadoModoTeste, destino_para_registro
        from django.utils import timezone as _tz
        if isinstance(erro, EnvioBloqueadoModoTeste):
            status = StatusNotificacao.BLOQUEADA
            modo_teste, destino_efetivo = True, ''
        else:
            status = StatusNotificacao.ENVIADA if sucesso else StatusNotificacao.ERRO
            modo_teste, destino_efetivo = destino_para_registro(tipo, destinatario)
            if not sucesso:
                destino_efetivo = ''
        Notificacao.objects.create(
            parcela=parcela,
            origem=OrigemNotificacao.PARCELA,
            tipo=tipo,
            destinatario=destinatario,
            assunto=assunto,
            mensagem=mensagem,
            status=status,
            data_envio=_tz.now() if sucesso else None,
            external_id=external_id or '',
            erro_mensagem=str(erro) if erro else '',
            modo_teste=modo_teste,
            destino_efetivo=destino_efetivo,
        )
    except Exception:
        logger.exception('Falha ao registrar notificação direta (parcela pk=%s)', parcela.pk)


@login_required
@require_POST
def enviar_boleto_email(request, hid):
    """
    POST /financeiro/parcelas/<pk>/boleto/email/

    Envio simplificado por e-mail: usa o template padrão BOLETO_CRIADO
    (HTML com PIX + botão), anexa o PDF e registra em Notificacao.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela, pk=pk)

    if not parcela.tem_boleto:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela não possui boleto gerado'}, status=400)

    from notificacoes.boleto_notificacao import BoletoNotificacaoService
    from notificacoes.models import TipoTemplate

    resultado = BoletoNotificacaoService().enviar_email_boleto(
        parcela, TipoTemplate.BOLETO_CRIADO
    )
    if resultado.get('sucesso'):
        logger.info('E-mail boleto enviado: parcela pk=%s', pk)
        # Destino efetivo: em modo de teste, o destinatário de teste
        return JsonResponse({
            'sucesso': True,
            'destinatario': resultado.get('destinatario') or parcela.contrato.comprador.email,
        })
    return JsonResponse(
        {'sucesso': False, 'erro': resultado.get('erro', 'Falha no envio')}, status=400
    )


@login_required
@require_POST
def enviar_boleto_whatsapp(request, hid):
    """
    POST /financeiro/parcelas/<pk>/boleto/whatsapp/

    Envia o boleto por WhatsApp: PIX copia-e-cola (quando disponível),
    linha digitável e link público. Registra em Notificacao.
    Campos opcionais no body (JSON ou form):
      - telefone: destinatário (ex: +5511999999999). Se omitido, usa o do comprador.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela, pk=pk)

    if not parcela.tem_boleto:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela não possui boleto gerado'}, status=400)

    telefone = _telefone_para_envio(request, parcela)
    if not telefone:
        return JsonResponse({'sucesso': False, 'erro': 'Telefone não informado e comprador sem telefone cadastrado'}, status=400)

    vencimento = parcela.data_vencimento.strftime('%d/%m/%Y') if parcela.data_vencimento else '—'
    valor = f"R$ {_valor_para_envio(parcela):,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
    nome = getattr(parcela.contrato.comprador, 'nome', 'Cliente')
    imob = parcela.contrato.imovel.imobiliaria.nome
    link = _link_publico_boleto(parcela)
    pix = getattr(parcela, 'pix_copia_cola', '') or ''

    partes = [
        f"*{imob}* — Boleto disponível\n",
        f"Olá {nome}!",
        f"Parcela: {parcela.numero_parcela}/{parcela.contrato.numero_parcelas}",
        f"Valor: {valor}",
        f"Vencimento: {vencimento}\n",
    ]
    if pix:
        partes.append(f"⚡ *Pague na hora com PIX* (copia e cola):\n{pix}\n")
    if parcela.linha_digitavel:
        partes.append(f"Linha digitável:\n{parcela.linha_digitavel}\n")
    if link:
        partes.append(f"Ver boleto: {link}")
    mensagem = '\n'.join(partes)

    from notificacoes.services import ServicoWhatsApp
    from notificacoes.models import TipoNotificacao
    from notificacoes.modo_teste import EnvioBloqueadoModoTeste, destino_para_registro
    try:
        resultado = ServicoWhatsApp.enviar(telefone, mensagem)
        ok, external_id = resultado if isinstance(resultado, tuple) else (bool(resultado), '')
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.WHATSAPP, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, ok, external_id,
        )
        logger.info('WhatsApp boleto enviado: parcela pk=%s', pk)
        _, destino_efetivo = destino_para_registro(TipoNotificacao.WHATSAPP, telefone)
        return JsonResponse({'sucesso': True, 'destinatario': destino_efetivo})
    except EnvioBloqueadoModoTeste as e:
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.WHATSAPP, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, False, erro=e,
        )
        return JsonResponse({'sucesso': False, 'bloqueado': True, 'erro': str(e)}, status=409)
    except Exception as e:
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.WHATSAPP, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, False,
        )
        logger.exception('WhatsApp boleto erro: parcela pk=%s → %s', pk, e)
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


@login_required
@require_POST
def enviar_boleto_sms(request, hid):
    """
    POST /financeiro/parcelas/<pk>/boleto/sms/

    Envia dados do boleto (linha digitável + vencimento) por SMS via Twilio.
    Campos opcionais no body (JSON ou form):
      - telefone: destinatário (ex: +5511999999999). Se omitido, usa comprador.telefone.
    """
    pk = _hid_to_pk(hid)
    parcela = get_object_or_404(Parcela, pk=pk)

    if not parcela.tem_boleto:
        return JsonResponse({'sucesso': False, 'erro': 'Parcela não possui boleto gerado'}, status=400)

    telefone = _telefone_para_envio(request, parcela)
    if not telefone:
        return JsonResponse({'sucesso': False, 'erro': 'Telefone não informado e comprador sem telefone cadastrado'}, status=400)

    # SMS curto com link público (a linha digitável de 47 dígitos não cabe
    # em 160 chars com contexto — o link abre a página com PIX, linha e PDF)
    vencimento = parcela.data_vencimento.strftime('%d/%m/%Y') if parcela.data_vencimento else '—'
    valor = f"R${_valor_para_envio(parcela):.2f}"
    imob = parcela.contrato.imovel.imobiliaria.nome
    link = _link_publico_boleto(parcela)
    if link:
        mensagem = (
            f"{imob}: Boleto parcela {parcela.numero_parcela} ({valor}) "
            f"vence {vencimento}. Pague em: {link}"
        )[:160]
    else:
        mensagem = (
            f"{imob}: Boleto parcela {parcela.numero_parcela} ({valor}) "
            f"vence {vencimento}. Linha: {parcela.linha_digitavel or 'indisponivel'}"
        )[:160]

    from notificacoes.services import ServicoSMS
    from notificacoes.models import TipoNotificacao
    from notificacoes.modo_teste import EnvioBloqueadoModoTeste, destino_para_registro
    try:
        resultado = ServicoSMS.enviar(telefone, mensagem)
        ok, external_id = resultado if isinstance(resultado, tuple) else (bool(resultado), '')
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.SMS, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, ok, external_id,
        )
        logger.info('SMS boleto enviado: parcela pk=%s', pk)
        _, destino_efetivo = destino_para_registro(TipoNotificacao.SMS, telefone)
        return JsonResponse({'sucesso': True, 'destinatario': destino_efetivo})
    except EnvioBloqueadoModoTeste as e:
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.SMS, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, False, erro=e,
        )
        return JsonResponse({'sucesso': False, 'bloqueado': True, 'erro': str(e)}, status=409)
    except Exception as e:
        _registrar_notificacao_direta(
            parcela, TipoNotificacao.SMS, telefone,
            f'Boleto parcela {parcela.numero_parcela}', mensagem, False,
        )
        logger.exception('SMS boleto erro: parcela pk=%s → %s', pk, e)
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=500)


# =============================================================================
# SEÇÃO 18 — SIMULADOR DE ANTECIPAÇÃO / RENEGOCIAÇÃO
# =============================================================================

def _ler_desconto_antecipacao(valor):
    """
    HU-09 CT-04: lê o percentual de desconto da antecipação.

    Retorna (Decimal, None) quando válido ou (None, mensagem) quando o valor
    não é número ou está fora de 0 a 100%. Nada é truncado: o operador vê o
    erro e corrige antes de qualquer prévia ou gravação.
    """
    from decimal import InvalidOperation
    texto = (valor or '').replace('%', '').strip().replace(',', '.') or '0'
    try:
        desconto = Decimal(texto)
    except (InvalidOperation, ValueError):
        desconto = None
    if desconto is None or not desconto.is_finite():
        return None, 'Informe o desconto como número, de 0 a 100%.'
    if desconto < 0 or desconto > 100:
        return None, (
            f'O desconto deve ficar entre 0% e 100% (informado: {texto.replace(".", ",")}%). '
            'Nada foi calculado nem gravado.'
        )
    return desconto.quantize(Decimal('0.01')), None


def _previa_antecipacao(contrato, parcelas_disponiveis, ids_selecionados, desconto_perc):
    """
    HU-09: cálculo único da antecipação. A prévia da tela, a prévia em JSON
    (tabela da esquerda) e a gravação usam este mesmo resultado, então o
    valor do botão "Registrar pagamento de R$ X" é o valor gravado.
    Nada é persistido aqui.
    """
    ids_validos = set()
    for x in ids_selecionados:
        try:
            ids_validos.add(int(x))
        except (TypeError, ValueError):
            pass
    parcelas_sel = list(
        parcelas_disponiveis.filter(id__in=ids_validos).order_by('numero_parcela')
    )
    # Ids enviados que não estão mais disponíveis (pagos entre a prévia e a
    # confirmação, de outro contrato ou de outro tipo).
    indisponiveis = len(set(map(str, ids_selecionados))) - len(parcelas_sel)

    itens = []
    total_original = Decimal('0')
    total_antecipado = Decimal('0')
    for p in parcelas_sel:
        valor_original = p.valor_atual
        desconto_valor = (valor_original * desconto_perc / 100).quantize(Decimal('0.01'))
        valor_antecipado = valor_original - desconto_valor
        itens.append({
            'parcela': p,
            'valor_original': valor_original,
            'desconto_valor': desconto_valor,
            'valor_antecipado': valor_antecipado,
        })
        total_original += valor_original
        total_antecipado += valor_antecipado

    # Saldo restante: parcelas do contrato (todos os tipos) que continuam em
    # aberto depois do pagamento, pelo valor atual (sem desconto).
    restantes = contrato.parcelas.filter(pago=False).exclude(id__in=[p.id for p in parcelas_sel])
    agg = restantes.aggregate(qtd=Count('id'), total=Sum('valor_atual'))
    agora = timezone.localtime()

    return {
        'itens': itens,
        'total_original': total_original,
        'total_antecipado': total_antecipado,
        'economia': total_original - total_antecipado,
        'desconto_perc': desconto_perc,
        'qtd': len(itens),
        'indisponiveis': indisponiveis,
        'saldo_restante_qtd': agg['qtd'] or 0,
        'saldo_restante_valor': agg['total'] or Decimal('0'),
        'calculado_em': agora,
        # O pagamento é registrado com a data de hoje: a simulação vale para hoje.
        'data_simulacao': agora.date(),
    }


def _previa_antecipacao_json(preview):
    from core.templatetags.format_filters import moeda

    return {
        'sucesso': True,
        'desconto_perc': str(preview['desconto_perc']),
        'qtd': preview['qtd'],
        'itens': [
            {
                'id': i['parcela'].id,
                'numero_parcela': i['parcela'].numero_parcela,
                'valor_original': str(i['valor_original']),
                'desconto_valor': str(i['desconto_valor']),
                'valor_antecipado': str(i['valor_antecipado']),
                'valor_original_fmt': moeda(i['valor_original']),
                'desconto_valor_fmt': moeda(i['desconto_valor']),
                'valor_antecipado_fmt': moeda(i['valor_antecipado']),
            }
            for i in preview['itens']
        ],
        'total_original': str(preview['total_original']),
        'total_antecipado': str(preview['total_antecipado']),
        'economia': str(preview['economia']),
        'total_original_fmt': moeda(preview['total_original']),
        'total_antecipado_fmt': moeda(preview['total_antecipado']),
        'economia_fmt': moeda(preview['economia']),
    }


@login_required
def simulador_antecipacao(request, contrato_id):
    """
    R-01: Tela simulador de antecipação de parcelas com desconto.
    R-02: Preview do valor original vs. antecipado (economia).
    R-03: Aplicar antecipação — cria HistoricoPagamento com antecipado=True.

    GET  → formulário: lista parcelas NORMAL não pagas + campo % desconto
    POST action=preview → prévia sem persistir ("Calcular antecipação");
         com formato=json devolve a mesma prévia em JSON (tabela da esquerda)
    POST action=aplicar → quita as parcelas selecionadas com desconto, só se
         o total e a quantidade conferem com a prévia mostrada (HU-09)
    """
    from contratos.models import Contrato
    from core.templatetags.format_filters import moeda
    from .models import HistoricoPagamento

    contrato = get_object_or_404(Contrato, pk=contrato_id)

    parcelas_disponiveis = (
        Parcela.objects.filter(
            contrato=contrato,
            pago=False,
            tipo_parcela=TipoParcela.NORMAL,
        )
        .order_by('numero_parcela')
    )

    preview = None
    parcelas_selecionadas_ids = []
    desconto_perc = Decimal('0')
    desconto_informado = None
    erro_desconto = None
    aviso_divergencia = None

    if request.method == 'POST':
        action = request.POST.get('action', 'preview')
        formato_json = request.POST.get('formato') == 'json'
        parcelas_selecionadas_ids = request.POST.getlist('parcelas')
        desconto_informado = request.POST.get('desconto', '0')
        desconto_lido, erro_desconto = _ler_desconto_antecipacao(desconto_informado)

        if erro_desconto:
            if formato_json:
                return JsonResponse({'sucesso': False, 'erro': erro_desconto}, status=400)
        else:
            desconto_perc = desconto_lido
            preview = _previa_antecipacao(
                contrato, parcelas_disponiveis, parcelas_selecionadas_ids, desconto_perc)

            if formato_json:
                return JsonResponse(_previa_antecipacao_json(preview))

            if action == 'aplicar' and preview['itens']:
                aviso_divergencia = _divergencia_previa_antecipacao(request.POST, preview)

            if action == 'aplicar' and preview['itens'] and not aviso_divergencia:
                itens = preview['itens']
                data_pagamento = timezone.now().date()
                obs = f'Antecipação com {desconto_perc}% de desconto'
                from .services.boleto_publico import invalidar_link
                with transaction.atomic():
                    historicos = []
                    for item in itens:
                        p = item['parcela']
                        p.pago = True
                        p.data_pagamento = data_pagamento
                        p.valor_pago = item['valor_antecipado']
                        p.valor_desconto = item['desconto_valor']
                        if p.tem_boleto:
                            p.status_boleto = StatusBoleto.PAGO
                            p.data_pagamento_boleto = timezone.now()
                            p.valor_pago_boleto = item['valor_antecipado']
                        # D33: parcela paga invalida o link público na hora.
                        invalidar_link(p)
                        historicos.append(HistoricoPagamento(
                            parcela=p,
                            data_pagamento=data_pagamento,
                            valor_pago=item['valor_antecipado'],
                            valor_parcela=item['valor_original'],
                            valor_desconto=item['desconto_valor'],
                            forma_pagamento='DINHEIRO',
                            antecipado=True,
                            observacoes=obs,
                            origem_pagamento='ANTECIPACAO',
                        ))

                    Parcela.objects.bulk_update(
                        [item['parcela'] for item in itens],
                        ['pago', 'data_pagamento', 'valor_pago', 'valor_desconto',
                         'status_boleto', 'data_pagamento_boleto', 'valor_pago_boleto',
                         'token_publico'],
                    )
                    HistoricoPagamento.objects.bulk_create(historicos)
                    # Cobrança registrada (Boleto-API) também vai a LIQUIDADA,
                    # como na baixa manual (registrar_pagamento).
                    for item in itens:
                        item['parcela'].liquidar_cobranca_manual(item['valor_antecipado'])
                    # HU-09: antecipação que zera o saldo quita o contrato
                    contrato.sincronizar_quitacao()

                messages.success(
                    request,
                    f'Pagamento de {moeda(preview["total_antecipado"])} registrado: '
                    f'{len(itens)} parcela(s) antecipada(s), economia de '
                    f'{moeda(preview["economia"])}. '
                    f'Continuam em aberto {preview["saldo_restante_qtd"]} parcela(s), '
                    f'somando {moeda(preview["saldo_restante_valor"])}.'
                )
                return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

    return render(request, 'financeiro/simulador_antecipacao.html', {
        'contrato': contrato,
        'parcelas_disponiveis': parcelas_disponiveis,
        'preview': preview,
        'parcelas_selecionadas_ids': [str(x) for x in parcelas_selecionadas_ids],
        'desconto_perc': desconto_perc,
        'desconto_informado': desconto_informado if erro_desconto else None,
        'erro_desconto': erro_desconto,
        'aviso_divergencia': aviso_divergencia,
    })


def _divergencia_previa_antecipacao(post, preview):
    """
    HU-09: a gravação só acontece se o que será gravado é o que a prévia
    mostrou (mesmo total, mesma quantidade, simulação do mesmo dia).
    Retorna a mensagem de divergência ou None.
    """
    from decimal import InvalidOperation
    from core.templatetags.format_filters import moeda

    try:
        total_previsto = Decimal(post.get('total_previsto', ''))
        qtd_prevista = int(post.get('qtd_prevista', ''))
    except (InvalidOperation, TypeError, ValueError):
        return ('Calcule a antecipação antes de registrar o pagamento. '
                'Nada foi gravado.')

    if post.get('data_simulacao') != preview['data_simulacao'].isoformat():
        return ('A simulação era de outro dia e o pagamento é registrado com a data de hoje. '
                'Confira a nova prévia abaixo antes de registrar. Nada foi gravado.')
    if preview['indisponiveis'] or qtd_prevista != preview['qtd']:
        return ('Alguma parcela selecionada já foi paga ou não está mais disponível. '
                'Confira a nova prévia abaixo antes de registrar. Nada foi gravado.')
    if total_previsto != preview['total_antecipado']:
        return (f'Os valores mudaram desde a simulação: era {moeda(total_previsto)}, '
                f'agora é {moeda(preview["total_antecipado"])}. '
                'Confira a nova prévia abaixo antes de registrar. Nada foi gravado.')
    return None


@login_required
def download_recibo_antecipacao(request, contrato_id):
    """
    R-05: Gera e baixa o recibo PDF de quitação antecipada.

    GET ?historico_ids=1,2,3  → PDF com os IDs informados
    GET (sem params)           → PDF com as antecipações mais recentes do contrato
    """
    from contratos.models import Contrato
    from .models import HistoricoPagamento
    from .services.recibo_service import gerar_recibo_antecipacao_pdf

    contrato = get_object_or_404(Contrato, pk=contrato_id)

    ids_param = request.GET.get('historico_ids', '')
    if ids_param:
        try:
            ids = [int(x) for x in ids_param.split(',') if x.strip()]
        except ValueError:
            ids = []
    else:
        ids = []

    if ids:
        historicos = HistoricoPagamento.objects.filter(
            pk__in=ids,
            parcela__contrato=contrato,
            antecipado=True,
        ).select_related('parcela').order_by('parcela__numero_parcela')
    else:
        historicos = HistoricoPagamento.objects.filter(
            parcela__contrato=contrato,
            antecipado=True,
        ).select_related('parcela').order_by('-data_pagamento', 'parcela__numero_parcela')[:20]

    if not historicos.exists():
        messages.error(request, 'Nenhuma antecipação encontrada para este contrato.')
        return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

    try:
        pdf_bytes = gerar_recibo_antecipacao_pdf(contrato, historicos)
    except Exception as e:
        messages.error(request, f'Erro ao gerar recibo: {e}')
        return redirect('contratos:detalhe', hid=_encode_id(contrato_id))

    filename = f'recibo_antecipacao_{contrato.numero_contrato}.pdf'
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# =============================================================================
# R-04: Renegociação de Parcelas em Atraso
# =============================================================================

_STATUS_BOLETO_ATIVO = (
    StatusBoleto.GERADO, StatusBoleto.REGISTRADO, StatusBoleto.VENCIDO, StatusBoleto.PROTESTADO,
)


def _linhas_renegociacao(parcelas, post, hoje):
    """
    HU-17: monta, para cada parcela em atraso, a linha da tela e o efeito da
    renegociação, a partir do que foi preenchido (vazio no GET).

    É a mesma conta usada na prévia e na gravação: encargos dispensados são os
    juros e a multa calculados para hoje (`Parcela.composicao_pagamento`), não
    os campos gravados na parcela, que podem estar desatualizados.

    Retorna (linhas, erros). Cada linha tem `alterada=True` quando a parcela
    está selecionada e tem nova data e/ou novo valor válidos.
    """
    from datetime import datetime
    selecionadas = set(post.getlist('parcela_ids')) if post is not None else set()
    linhas, erros = [], []
    for p in parcelas:
        pk = str(p.pk)
        comp = p.composicao_pagamento(hoje)
        boleto_ativo = p.tem_boleto and p.status_boleto in _STATUS_BOLETO_ATIVO
        linha = {
            'parcela': p,
            'selecionada': pk in selecionadas,
            'nova_data_str': (post.get(f'nova_data_{pk}', '') if post is not None else '').strip(),
            'novo_valor_str': (post.get(f'novo_valor_{pk}', '') if post is not None else '').strip(),
            'juros': comp['juros'],
            'multa': comp['multa'],
            'dispensado': comp['juros'] + comp['multa'],
            'total_antes': comp['total_devido'],
            'valor_antes': comp['valor_atual'],
            'venc_antes': p.data_vencimento,
            'boleto_ativo': boleto_ativo,
            'erro': '',
            'alterada': False,
        }
        linhas.append(linha)
        if not linha['selecionada']:
            continue

        nova_data, novo_valor = None, None
        if linha['nova_data_str']:
            try:
                nova_data = datetime.strptime(linha['nova_data_str'], '%Y-%m-%d').date()
            except ValueError:
                linha['erro'] = 'Data inválida.'
            else:
                if nova_data <= hoje:
                    # Bug 41: a regra é data posterior a hoje (o formulário
                    # agora usa o mesmo limite: amanhã).
                    linha['erro'] = (f'A nova data deve ser posterior a hoje '
                                     f'({hoje.strftime("%d/%m/%Y")}).')
        if not linha['erro'] and linha['novo_valor_str']:
            try:
                novo_valor = _parse_decimal_br(linha['novo_valor_str']).quantize(Decimal('0.01'))
            except ValueError:
                linha['erro'] = 'Valor inválido.'
            else:
                if novo_valor <= 0:
                    linha['erro'] = 'O novo valor deve ser maior que zero.'
        if linha['erro']:
            erros.append(f'Parcela {p.numero_parcela}: {linha["erro"]}')
            continue
        if nova_data is None and novo_valor is None:
            continue

        valor_depois = novo_valor if novo_valor is not None else comp['valor_atual']
        linha.update({
            'alterada': True,
            'nova_data': nova_data,
            'novo_valor': novo_valor,
            'venc_depois': nova_data or p.data_vencimento,
            'valor_depois': valor_depois,
            # Depois da renegociação juros e multa ficam zerados na parcela
            'total_depois': valor_depois - comp['desconto'],
            'mantem_vencimento': nova_data is None,
        })
    return linhas, erros


def _resumo_renegociacao(contrato, linhas):
    """HU-17: comparação antes × depois para a prévia."""
    alteradas = [ln for ln in linhas if ln['alterada']]
    total_antes = sum((ln['total_antes'] for ln in alteradas), Decimal('0.00'))
    total_depois = sum((ln['total_depois'] for ln in alteradas), Decimal('0.00'))
    dispensado = sum((ln['dispensado'] for ln in alteradas), Decimal('0.00'))
    em_atraso_antes = len(linhas)
    em_atraso_depois = em_atraso_antes - sum(1 for ln in alteradas if not ln['mantem_vencimento'])
    return {
        'alteradas': alteradas,
        'qtd': len(alteradas),
        'juros': sum((ln['juros'] for ln in alteradas), Decimal('0.00')),
        'multa': sum((ln['multa'] for ln in alteradas), Decimal('0.00')),
        'dispensado': dispensado,
        # Assinatura da prévia: total dispensado e total depois, para detectar
        # mudança entre a prévia e a confirmação
        'assinatura': f'{dispensado:.2f}|{total_depois:.2f}',
        'total_antes': total_antes,
        'total_depois': total_depois,
        'diferenca_total': total_depois - total_antes,
        'parcelas_contrato': contrato.parcelas.count(),
        'em_atraso_antes': em_atraso_antes,
        'em_atraso_depois': em_atraso_depois,
        'boletos_afetados': [ln for ln in alteradas if ln['boleto_ativo']],
        'mantem_vencimento': [ln for ln in alteradas if ln['mantem_vencimento']],
    }


@login_required
def renegociar_parcelas(request, contrato_id):
    """
    R-04 / HU-17: renegociação de parcelas em atraso (não pagas e vencidas):
    nova data de vencimento e/ou novo valor, com juros e multa zerados.

    GET                       → formulário com as parcelas elegíveis
    POST acao=previa (padrão) → valida e mostra a prévia (antes × depois,
                                encargos dispensados, boletos afetados);
                                nada é gravado
    POST acao=editar          → volta ao formulário com o que foi preenchido
    POST acao=confirmar       → recalcula e grava

    Com erro, nada é gravado e o formulário volta com o que foi preenchido.
    """
    from core.templatetags.format_filters import moeda

    contrato = get_object_or_404(_contratos_do_usuario(request.user), pk=contrato_id)
    hoje = timezone.localdate()

    # Parcelas elegíveis: não pagas e vencidas
    parcelas_em_atraso = list(Parcela.objects.filter(
        contrato=contrato,
        pago=False,
        data_vencimento__lt=hoje,
    ).select_related('contrato').order_by('numero_parcela'))

    contexto = {
        'contrato': contrato,
        'parcelas': parcelas_em_atraso,
        'hoje': hoje,
        'amanha': hoje + timedelta(days=1),
    }

    if request.method != 'POST':
        linhas, _ = _linhas_renegociacao(parcelas_em_atraso, None, hoje)
        contexto['linhas'] = linhas
        return render(request, 'financeiro/renegociar_parcelas.html', contexto)

    acao = request.POST.get('acao', 'previa')
    linhas, erros = _linhas_renegociacao(parcelas_em_atraso, request.POST, hoje)
    contexto['linhas'] = linhas
    resumo = _resumo_renegociacao(contrato, linhas)

    if acao == 'editar':
        return render(request, 'financeiro/renegociar_parcelas.html', contexto)

    if not any(ln['selecionada'] for ln in linhas):
        erros.append('Selecione ao menos uma parcela para renegociar.')
    elif not erros and not resumo['qtd']:
        erros.append('Informe nova data ou novo valor para ao menos uma parcela selecionada.')
    if erros:
        # Nada é gravado; o formulário volta com o que foi preenchido (bug 41)
        contexto['erros'] = erros
        return render(request, 'financeiro/renegociar_parcelas.html', contexto)

    contexto['resumo'] = resumo
    if acao != 'confirmar':
        contexto['previa'] = True
        return render(request, 'financeiro/renegociar_parcelas.html', contexto)

    # Confirmar só grava o que o operador viu na prévia: sem prévia, ou se os
    # valores mudaram desde ela, mostra a prévia (de novo) em vez de gravar.
    previsto = request.POST.get('assinatura_previa', '').strip()
    if previsto != resumo['assinatura']:
        contexto['previa'] = True
        contexto['previa_mudou'] = bool(previsto)
        return render(request, 'financeiro/renegociar_parcelas.html', contexto)

    with transaction.atomic():
        alteradas = 0
        for linha in resumo['alteradas']:
            parcela = Parcela.objects.select_for_update().filter(
                pk=linha['parcela'].pk, contrato=contrato, pago=False
            ).first()
            if parcela is None:
                continue
            if linha['nova_data']:
                parcela.data_vencimento = linha['nova_data']
            if linha['novo_valor'] is not None:
                parcela.valor_atual = linha['novo_valor']
            # Zera juros/multa acumulados — novo prazo começa limpo
            parcela.valor_juros = Decimal('0.00')
            parcela.valor_multa = Decimal('0.00')
            parcela.save(update_fields=[
                'data_vencimento', 'valor_atual', 'valor_juros', 'valor_multa'
            ])
            alteradas += 1

    messages.success(
        request,
        f'{alteradas} parcela(s) renegociada(s). '
        f'{moeda(resumo["dispensado"])} em juros e multa dispensados.'
    )
    if resumo['mantem_vencimento']:
        nums = ', '.join(str(ln['parcela'].numero_parcela) for ln in resumo['mantem_vencimento'])
        messages.warning(
            request,
            f'Parcela(s) {nums} mantiveram o vencimento antigo: juros e multa voltam a ser '
            f'calculados a partir dele.'
        )
    if resumo['boletos_afetados']:
        messages.warning(
            request,
            f'{len(resumo["boletos_afetados"])} boleto(s) já emitido(s) continuam com o valor e o '
            f'vencimento anteriores.'
        )
    return redirect('contratos:detalhe', hid=_encode_id(contrato_id))


# =============================================================================
# SECTION 4 P3 — APIs Pendentes
# =============================================================================

@login_required
@require_GET
def api_contabilidade_relatorios_vencimentos(request):
    """
    4-P3-1 : GET /financeiro/api/contabilidade/relatorios/vencimentos/

    Retorna relatório de vencimentos agrupado por período
    (semanal, mensal ou trimestral).

    Parâmetros GET:
      periodo  : semanal | mensal | trimestral (default: mensal)
      meses    : quantidade de meses a projetar (default: 3)
      imobiliaria: ID da imobiliária (opcional)
    """
    from dateutil.relativedelta import relativedelta

    hoje = timezone.now().date()
    periodo = request.GET.get('periodo', 'mensal')
    imobiliaria_id = request.GET.get('imobiliaria')

    try:
        meses = max(1, min(int(request.GET.get('meses', 3)), 12))
    except (ValueError, TypeError):
        meses = 3

    qs = _parcelas_do_usuario(request.user, Parcela.objects.filter(pago=False)).select_related(
        'contrato', 'contrato__imobiliaria'
    )
    if imobiliaria_id:
        qs = qs.filter(contrato__imobiliaria_id=imobiliaria_id)

    grupos = []

    if periodo == 'semanal':
        # Próximas 4 semanas
        for i in range(4):
            inicio = hoje + timedelta(weeks=i)
            fim = inicio + timedelta(days=6)
            parcelas_periodo = qs.filter(
                data_vencimento__gte=inicio,
                data_vencimento__lte=fim,
            )
            total = parcelas_periodo.aggregate(
                valor=Sum('valor_atual'), qtd=Count('id')
            )
            grupos.append({
                'periodo': f'Semana {i + 1} ({inicio.strftime("%d/%m")}–{fim.strftime("%d/%m")})',
                'data_inicio': inicio.isoformat(),
                'data_fim': fim.isoformat(),
                'quantidade': total['qtd'] or 0,
                'valor': float(total['valor'] or 0),
            })
    elif periodo == 'trimestral':
        # Próximos trimestres
        for i in range(2):
            inicio = hoje + relativedelta(months=i * 3)
            fim = inicio + relativedelta(months=3) - timedelta(days=1)
            parcelas_periodo = qs.filter(
                data_vencimento__gte=inicio,
                data_vencimento__lte=fim,
            )
            total = parcelas_periodo.aggregate(
                valor=Sum('valor_atual'), qtd=Count('id')
            )
            grupos.append({
                'periodo': f'T{i + 1} ({inicio.strftime("%m/%Y")}–{fim.strftime("%m/%Y")})',
                'data_inicio': inicio.isoformat(),
                'data_fim': fim.isoformat(),
                'quantidade': total['qtd'] or 0,
                'valor': float(total['valor'] or 0),
            })
    else:
        # Mensal (default) — 1 TruncMonth query em vez de N queries
        inicio_mensal = hoje.replace(day=1)
        fim_mensal = inicio_mensal + relativedelta(months=meses) - timedelta(days=1)
        mensal_por_mes = {
            row['mes']: row
            for row in qs.filter(
                data_vencimento__gte=inicio_mensal,
                data_vencimento__lte=fim_mensal,
            ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
                valor=Sum('valor_atual'), qtd=Count('id'),
            ).order_by('mes')
        }
        for i in range(meses):
            inicio = inicio_mensal + relativedelta(months=i)
            fim = inicio + relativedelta(months=1) - timedelta(days=1)
            row = mensal_por_mes.get(inicio) or {}
            grupos.append({
                'periodo': inicio.strftime('%B/%Y'),
                'data_inicio': inicio.isoformat(),
                'data_fim': fim.isoformat(),
                'quantidade': row.get('qtd') or 0,
                'valor': float(row.get('valor') or 0),
            })

    vencidas = qs.filter(data_vencimento__lt=hoje).aggregate(
        valor=Sum('valor_atual'), qtd=Count('id')
    )

    return JsonResponse({
        'sucesso': True,
        'periodo': periodo,
        'grupos': grupos,
        'vencidas': {
            'quantidade': vencidas['qtd'] or 0,
            'valor': float(vencidas['valor'] or 0),
        },
    })


@login_required
@require_GET
def api_imobiliaria_pendencias(request, imobiliaria_id):
    """
    4-P3-3 : GET /financeiro/api/imobiliaria/<id>/pendencias/

    Retorna parcelas vencidas com encargos calculados para uma imobiliária.
    """
    imobiliaria = get_object_or_404(Imobiliaria, pk=imobiliaria_id)
    hoje = timezone.now().date()

    qs = Parcela.objects.filter(
        contrato__imobiliaria=imobiliaria,
        pago=False,
        data_vencimento__lt=hoje,
    ).select_related(
        'contrato', 'contrato__comprador'
    ).order_by('data_vencimento')

    pendencias = []
    for p in qs[:200]:  # limita a 200 registros
        dias_atraso = (hoje - p.data_vencimento).days

        # Calcula encargos se o contrato tiver configuração
        try:
            valor_juros = p.calcular_juros_mora()
            valor_multa = p.calcular_multa()
        except Exception:
            valor_juros = p.valor_juros or Decimal('0.00')
            valor_multa = p.valor_multa or Decimal('0.00')

        total = p.valor_atual + valor_juros + valor_multa

        pendencias.append({
            'parcela_id': p.pk,
            'contrato': p.contrato.numero_contrato,
            'comprador': p.contrato.comprador.nome,
            'numero_parcela': p.numero_parcela,
            'data_vencimento': p.data_vencimento.isoformat(),
            'dias_atraso': dias_atraso,
            'valor_original': float(p.valor_atual),
            'valor_juros': float(valor_juros),
            'valor_multa': float(valor_multa),
            'valor_total': float(total),
            'nosso_numero': p.nosso_numero or '',
        })

    totais = {
        'quantidade': len(pendencias),
        'valor_total': sum(p['valor_total'] for p in pendencias),
        'valor_original': sum(p['valor_original'] for p in pendencias),
    }

    return JsonResponse({
        'sucesso': True,
        'imobiliaria': {'id': imobiliaria.pk, 'nome': imobiliaria.nome},
        'pendencias': pendencias,
        'totais': totais,
    })


# =============================================================================
# LINK PÚBLICO DE BOLETO — sem autenticação, sem expor dados internos
# URL: /b/<uuid:token>/
# =============================================================================

def _resposta_link_boleto_indisponivel(request):
    """
    D33 — resposta única para link de boleto que não mostra o boleto: token
    inexistente, substituído, com prazo vencido ou invalidado (parcela paga,
    boleto cancelado, contrato cancelado). Sem dados da parcela, do comprador
    nem da imobiliária, para não revelar se a parcela existe ou foi paga.
    """
    response = render(request, 'financeiro/boleto_link_invalido.html', status=404)
    response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Cache-Control'] = 'private, no-store'
    return response


def _link_publico_registrado(parcela):
    """D40: o boleto da parcela é registrado no banco pelo Cobrança_API."""
    from .services.boleto_registrado import boleto_registrado_por_api
    try:
        return boleto_registrado_por_api(parcela)
    except Exception as e:  # noqa: BLE001 — sem conta identificável: segue como offline
        logger.warning('[boleto_publico] provedor da parcela pk=%s não identificado: %s',
                       parcela.pk, e)
        return False


MSG_PUBLICO_REGISTRADO_SEM_PDF = (
    'Não foi possível obter o PDF do boleto registrado no banco agora. Use a linha '
    'digitável ou o Pix desta página, ou tente de novo em alguns minutos.'
)
MSG_PUBLICO_PDF_EM_ANDAMENTO = (
    'O PDF deste boleto já está sendo preparado. Aguarde alguns instantes e tente de novo.'
)


def _pdf_registrado_link_publico(request, parcela, token, filename):
    """
    D40 — PDF do título registrado para o link público: o guardado na parcela
    ou, na falta dele, o consultado no Cobrança_API (GET /cobranca/{id}) com os
    tempos de quem responde dentro da requisição (os mesmos do portal e do
    WhatsApp) e gravado na parcela. Nunca gera 2ª via local. A consulta usa a
    mesma trava por parcela do portal (uma de cada vez).
    """
    from portal_comprador.views import (
        _chave_trava_segunda_via, _destravar_parcela, _travar_parcela)
    from .services.boleto_registrado import cliente_api_interativo, pdf_boleto_registrado

    def _sem_cache(resp):
        resp['X-Robots-Tag'] = 'noindex, nofollow'
        resp['Cache-Control'] = 'private, no-store'
        return resp

    chave = None
    if not (parcela.boleto_pdf_db or parcela.boleto_pdf):
        if not parcela.cobranca_id:
            logger.warning('[boleto_publico] registrado sem PDF nem cobranca_id: token=%s '
                           'parcela_pk=%s', token, parcela.pk)
            return _sem_cache(HttpResponse(MSG_PUBLICO_REGISTRADO_SEM_PDF, status=404))
        chave = _chave_trava_segunda_via(parcela.pk)
        if not _travar_parcela(chave, 'link_publico'):
            return _sem_cache(HttpResponse(MSG_PUBLICO_PDF_EM_ANDAMENTO, status=409))
    try:
        try:
            pdf = pdf_boleto_registrado(parcela, cliente=cliente_api_interativo())
        except Exception as e:  # noqa: BLE001
            logger.exception('[boleto_publico] erro no PDF registrado da parcela pk=%s: %s',
                             parcela.pk, e)
            pdf = None
    finally:
        if chave:
            _destravar_parcela(chave)
    if not pdf:
        logger.warning('[boleto_publico] PDF registrado indisponível: token=%s parcela_pk=%s',
                       token, parcela.pk)
        return _sem_cache(HttpResponse(MSG_PUBLICO_REGISTRADO_SEM_PDF, status=503))
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return _sem_cache(response)


def boleto_publico(request, token):
    """
    Exibe o boleto de uma parcela via token UUID público.
    Não requer autenticação. Não expõe IDs internos, CPF nem dados bancários.
    S-01: verifica expiração do token.
    S-02: rate limit 20 req/hora por IP (via rate_limit do core).
    S-03: grava AcessoBoletoPublico em cada acesso bem-sucedido.
    S-06: headers X-Robots-Tag e Cache-Control.
    """
    from core.permissions import rate_limit as _rate_limit
    from .models import AcessoBoletoPublico

    # S-02 — rate limit: 20/hora por IP (cache-based, sem dependência externa)
    ip = ip_do_cliente(request) or 'unknown'
    import time as _time
    from django.core.cache import cache as _cache
    _window = int(_time.time() // 3600)
    _rl_key = f'boleto_pub_rl:{ip}:{_window}'
    _count = _cache.get(_rl_key, 0)
    if _count >= 20:
        from django.http import HttpResponse as _HR
        return _HR('Muitos acessos. Tente novamente em até 1 hora.', status=429)
    _cache.set(_rl_key, _count + 1, timeout=3700)

    parcela = (
        Parcela.objects
        .select_related('contrato', 'contrato__comprador', 'contrato__imobiliaria',
                        'conta_bancaria')
        .filter(token_publico=token)
        .first()
    )
    # D33 — link inexistente, substituído, vencido ou invalidado (parcela paga,
    # boleto cancelado, contrato cancelado): a mesma resposta para todos. Não diz
    # de quem é, se a parcela existe nem se foi paga.
    from .services.boleto_publico import link_publico_valido
    if parcela is None or not link_publico_valido(parcela):
        return _resposta_link_boleto_indisponivel(request)

    contrato = parcela.contrato
    imobiliaria = contrato.imobiliaria

    # S-03 — log de acesso
    try:
        AcessoBoletoPublico.objects.create(
            parcela=parcela,
            ip=ip,
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:300],
        )
    except Exception:
        pass  # log nunca bloqueia a resposta

    # HU-13: a página diz se o boleto pode ser pago e, se não puder, por quê
    # (pago, cancelado, contrato encerrado, ainda não emitido).
    from .services.boleto_publico import situacao_publica
    situacao = situacao_publica(parcela)

    # D40: boleto registrado no banco (C6/Sicoob/Inter) — sem 2ª via local. A
    # página oferece o próprio título (PDF, linha digitável, Pix) e mostra o
    # valor de hoje só como informação: o banco acrescenta a multa e os juros
    # registrados no pagamento. Contas offline seguem como antes.
    registrado = situacao['pode_pagar'] and _link_publico_registrado(parcela)
    tem_pdf_guardado = bool(parcela.boleto_pdf_db) or bool(parcela.boleto_pdf)
    if registrado and not tem_pdf_guardado and parcela.cobranca_id:
        # O PDF virá da consulta ao Cobrança_API no clique: acorda o serviço
        # (Render Free) em segundo plano, como no portal e no WhatsApp.
        try:
            from .services.aquecimento_cobranca_api import aquecer_para_parcelas
            aquecer_para_parcelas([parcela])
        except Exception as e:  # noqa: BLE001 — o warm-up nunca derruba a página
            logger.warning('[boleto_publico] warm-up não disparado: %s', e)

    response = render(request, 'financeiro/boleto_publico.html', {
        'parcela': parcela,
        'contrato': contrato,
        'imobiliaria': imobiliaria,
        'comprador_nome': contrato.comprador.nome,
        'situacao': situacao,
        'valores_hoje': parcela.calcular_valores_hoje() if situacao['pode_pagar'] else None,
        'registrado': registrado,
        # Registrado sem PDF guardado nem cobrança para consultar: sem botão de PDF.
        'pdf_disponivel': not registrado or tem_pdf_guardado or bool(parcela.cobranca_id),
        'token': token,
    })

    # S-06 — headers de segurança
    response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Cache-Control'] = 'private, no-store'
    return response


def download_boleto_publico(request, token):
    """
    Download do PDF do boleto via token público. Sem autenticação.
    S-01: verifica expiração. S-06: headers de segurança.
    """
    parcela = (
        Parcela.objects.select_related('contrato__imobiliaria', 'conta_bancaria')
        .filter(token_publico=token)
        .first()
    )
    # D33 — mesma resposta da página para link inexistente, substituído,
    # vencido ou invalidado (pago, cancelado, contrato cancelado): o link
    # antigo não leva a um pagamento indevido nem revela a situação.
    from .services.boleto_publico import link_publico_valido
    if parcela is None or not link_publico_valido(parcela):
        return _resposta_link_boleto_indisponivel(request)

    if not parcela.tem_boleto:
        return HttpResponse('Boleto não disponível.', status=404)

    # Boleto protestado: a página mostra o aviso; o PDF não é entregue.
    from .services.boleto_publico import situacao_publica
    if not situacao_publica(parcela)['pode_pagar']:
        return HttpResponse('Boleto não disponível.', status=404)

    filename = f'boleto_parcela_{parcela.numero_parcela}.pdf'

    # D40: boleto registrado no banco — o PDF é o do próprio título (guardado
    # ou consultado no Cobrança_API); nunca uma 2ª via local.
    if _link_publico_registrado(parcela):
        return _pdf_registrado_link_publico(request, parcela, token, filename)

    if parcela.boleto_pdf_db:
        response = HttpResponse(bytes(parcela.boleto_pdf_db), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{filename}"'
        response['X-Robots-Tag'] = 'noindex, nofollow'
        response['Cache-Control'] = 'private, no-store'
        return response

    if parcela.boleto_pdf:
        try:
            storage = parcela.boleto_pdf.storage
            if storage.exists(parcela.boleto_pdf.name):
                response = FileResponse(
                    parcela.boleto_pdf.open('rb'),
                    as_attachment=False,
                    filename=filename,
                    content_type='application/pdf',
                )
                response['X-Robots-Tag'] = 'noindex, nofollow'
                response['Cache-Control'] = 'private, no-store'
                return response
        except Exception:
            pass

    logger.warning('[boleto_publico] PDF ausente para token=%s parcela_pk=%s', token, parcela.pk)
    return HttpResponse('PDF do boleto não disponível no momento.', status=404)


# =============================================================================
# U-05: Compat redirects — PKs inteiros → hashids (manter por 30 dias)
# =============================================================================

@login_required
def parcela_pk_compat(request, pk):
    """Redireciona URL legada /parcelas/<int:pk>/ para /parcelas/<hid>/."""
    from core.hashids_utils import encode_id
    hid = encode_id(pk)
    return redirect('financeiro:detalhe_parcela', hid=hid, permanent=True)


@login_required
def remessa_pk_compat(request, pk):
    """Redireciona URL legada /cnab/remessa/<int:pk>/ para hashid."""
    from core.hashids_utils import encode_id
    hid = encode_id(pk)
    return redirect('financeiro:detalhe_remessa', hid=hid, permanent=True)


@login_required
def retorno_pk_compat(request, pk):
    """Redireciona URL legada /cnab/retorno/<int:pk>/ para hashid."""
    from core.hashids_utils import encode_id
    hid = encode_id(pk)
    return redirect('financeiro:detalhe_retorno', hid=hid, permanent=True)


# =============================================================================
# 34.3 P2 — Webhook PIX (confirmação automática de pagamento)
# =============================================================================

import json as _json_module

from django.views.decorators.csrf import csrf_exempt
from django.conf import settings as _settings


def _processar_evento_pix(end_to_end_id, txid, valor_str, horario_str,
                           pagador, info_pagador, payload_raw):
    """Processa um evento PIX individual com deduplicação por EndToEndId."""
    from .models import EventoPIX
    from django.utils.dateparse import parse_datetime
    from django.utils import timezone as _tz
    from django.db import IntegrityError

    try:
        valor = Decimal(valor_str)
    except Exception:
        valor = Decimal('0')

    horario = parse_datetime(horario_str) if horario_str else None
    if horario is not None and horario.tzinfo is None:
        horario = _tz.make_aware(horario)
    if horario is None:
        horario = _tz.now()

    pagador_nome = pagador.get('nome', '') if isinstance(pagador, dict) else ''
    pagador_doc = (pagador.get('cpf', '') or pagador.get('cnpj', '')) if isinstance(pagador, dict) else ''

    # Localiza parcela pelo pix_txid + trava a linha (evita dupla-baixa concorrente)
    parcela = None
    if txid:
        try:
            with transaction.atomic():
                parcela = Parcela.objects.select_for_update().get(pix_txid=txid, pago=False)
        except Parcela.DoesNotExist:
            pass

    status_inicial = EventoPIX.STATUS_RECEBIDO if parcela else EventoPIX.STATUS_SEM_PARCELA

    # Deduplicação atômica por EndToEndId: create dentro de transação,
    # captura IntegrityError do constraint unique.
    try:
        with transaction.atomic():
            evento = EventoPIX.objects.create(
                end_to_end_id=end_to_end_id,
                txid=txid,
                parcela=parcela,
                valor=valor,
                horario_pix=horario,
                pagador_nome=pagador_nome,
                pagador_documento=pagador_doc,
                info_pagador=info_pagador,
                status=status_inicial,
                payload_raw=payload_raw,
            )
    except IntegrityError:
        return {'endToEndId': end_to_end_id, 'status': EventoPIX.STATUS_DUPLICADO}

    if parcela is None:
        return {
            'endToEndId': end_to_end_id,
            'txid': txid,
            'status': EventoPIX.STATUS_SEM_PARCELA,
            'mensagem': f'Nenhuma parcela não paga com txid={txid!r}',
        }

    try:
        from .models import HistoricoPagamento
        data_pagamento = horario.date()
        obs = f'PIX automático — EndToEndId: {end_to_end_id}'
        parcela.registrar_pagamento(
            valor_pago=valor,
            data_pagamento=data_pagamento,
            observacoes=obs,
            validar_minimo=False,
        )
        HistoricoPagamento.objects.create(
            parcela=parcela,
            data_pagamento=data_pagamento,
            valor_pago=valor,
            valor_parcela=parcela.valor_atual,
            valor_juros=parcela.valor_juros,
            valor_multa=parcela.valor_multa,
            forma_pagamento='PIX',
            observacoes=obs,
            origem_pagamento='PIX_WEBHOOK',
        )
        evento.status = EventoPIX.STATUS_BAIXADO
        evento.save(update_fields=['status'])
        return {
            'endToEndId': end_to_end_id,
            'txid': txid,
            'status': EventoPIX.STATUS_BAIXADO,
            'parcela_id': parcela.pk,
        }
    except Exception as exc:
        logger.exception('Erro ao baixar parcela via webhook PIX end_to_end_id=%s: %s', end_to_end_id, exc)
        evento.status = EventoPIX.STATUS_ERRO
        evento.erro = str(exc)
        evento.save(update_fields=['status', 'erro'])
        return {
            'endToEndId': end_to_end_id,
            'txid': txid,
            'status': EventoPIX.STATUS_ERRO,
            'erro': str(exc),
        }


@csrf_exempt
@require_POST
def webhook_pix(request):
    """
    34.3 P2: Recebe notificações PIX do PSP e baixa a parcela automaticamente.

    Suporta o formato padrão Banco Central (array "pix" de eventos).
    Autenticação: Authorization: Bearer <PIX_WEBHOOK_TOKEN> ou x-api-key header.
    Fail-closed em produção: token vazio ⇒ 503 (o webhook dá baixa em parcela;
    sem autenticação configurada não pode aceitar POST anônimo). Em DEBUG a
    validação é pulada (dev/staging).
    """
    from .models import EventoPIX
    import hmac as _hmac

    token_esperado = getattr(_settings, 'PIX_WEBHOOK_TOKEN', '')
    if not token_esperado and not getattr(_settings, 'DEBUG', False):
        return JsonResponse({'erro': 'Webhook PIX não configurado (PIX_WEBHOOK_TOKEN)'},
                            status=503)
    if token_esperado:
        auth = request.headers.get('Authorization', '')
        api_key = request.headers.get('x-api-key', '')
        bearer = auth[7:].strip() if auth.startswith('Bearer ') else auth.strip()
        if not (_hmac.compare_digest(bearer, token_esperado)
                or _hmac.compare_digest(api_key, token_esperado)):
            return JsonResponse({'erro': 'Não autorizado'}, status=401)

    try:
        payload = _json_module.loads(request.body)
    except (ValueError, _json_module.JSONDecodeError):
        return JsonResponse({'erro': 'Payload JSON inválido'}, status=400)

    # BCB padrão: {"pix": [...]}; alguns PSPs enviam evento único diretamente
    eventos_pix = payload.get('pix', None)
    if eventos_pix is None:
        eventos_pix = [payload]
    if not isinstance(eventos_pix, list):
        eventos_pix = [eventos_pix]

    resultados = []
    for evento in eventos_pix:
        end_to_end_id = str(evento.get('endToEndId', '')).strip()
        if not end_to_end_id:
            resultados.append({'erro': 'endToEndId ausente no evento'})
            continue
        resultado = _processar_evento_pix(
            end_to_end_id=end_to_end_id,
            txid=str(evento.get('txid', '')).strip(),
            valor_str=str(evento.get('valor', '0')).strip(),
            horario_str=str(evento.get('horario', '')).strip(),
            pagador=evento.get('pagador', {}),
            info_pagador=str(evento.get('infoPagador', '')).strip(),
            payload_raw=_json_module.dumps(evento, ensure_ascii=False),
        )
        resultados.append(resultado)

    return JsonResponse({'processados': resultados}, status=200)


# =============================================================================
# Boleto-API — webhook push de pagamento (payment.confirmed / baixado)
# =============================================================================

def _processar_evento_cobranca(
    cobranca_id: str,
    status_cobranca: str,
    event: str,
    paid_at_str: str,
    valor_str: str,
    payload_raw: str,
    event_id: str = '',
    ext_ref: str = '',
    txid: str = '',
    id_rec: str = '',
) -> dict:
    """
    Processa um evento push do Boleto-API: casa a parcela (por cobranca_id,
    ext_ref ou txid), atualiza o status normalizado (status_cobranca) e dá baixa
    quando liquidado/pago (ou no evento pix.recebido). Idempotente por event_id
    (o banco pode reenviar) e por cobranca_id+baixado.
    """
    from decimal import Decimal as _Dec, InvalidOperation
    from django.utils import timezone as _tz
    from .models import Parcela, EventoCobrancaApi, StatusCobranca

    # Mapa: status do gateway -> status normalizado da cobrança
    _MAPA = {
        'liquidado': StatusCobranca.LIQUIDADA, 'pago': StatusCobranca.LIQUIDADA,
        'registrado': StatusCobranca.REGISTRADA, 'emitido': StatusCobranca.REGISTRADA,
        'baixado': StatusCobranca.BAIXADA, 'cancelado': StatusCobranca.BAIXADA,
        'expirado': StatusCobranca.EXPIRADA, 'vencido': StatusCobranca.EXPIRADA,
        'estornado': StatusCobranca.ESTORNADA, 'devolvido': StatusCobranca.ESTORNADA,
    }
    st = (status_cobranca or '').lower()

    def _log(status, parcela=None, paid_at=None, valor=None, erro=''):
        return EventoCobrancaApi.objects.create(
            cobranca_id=cobranca_id, event_id=event_id, event=event,
            status_cobranca=status_cobranca, parcela=parcela, paid_at=paid_at,
            valor=valor, status=status, erro=erro, payload_raw=payload_raw,
        )

    # Idempotência por event_id (o banco pode reenviar o mesmo evento)
    # Só eventos que chegaram a um desfecho contam: 'sem_parcela'/'erro' são
    # falhas reprocessáveis — o reenvio do banco não pode ser descartado.
    if event_id and EventoCobrancaApi.objects.filter(
            event_id=event_id, status__in=('baixado', 'atualizado', 'ignorado', 'duplicado')).exists():
        return {'status': 'duplicado', 'evento_id': _log('duplicado').pk}

    # Pix Automático (Fase 8): recorrência atualiza o RecorrenciaPix; a cobrança
    # do ciclo segue o fluxo normal (casa por txid e baixa se liquidada).
    if event == 'pix_automatico.recorrencia':
        from .models import RecorrenciaPix, RecStatusPA
        rec = RecorrenciaPix.objects.filter(id_rec=id_rec).first() if id_rec else None
        if rec:
            _mapa_rec = {'APROVADA': RecStatusPA.APROVADA, 'REJEITADA': RecStatusPA.REJEITADA,
                         'CANCELADA': RecStatusPA.CANCELADA}
            novo = _mapa_rec.get(str(status_cobranca).upper())
            if novo:
                rec.transicionar(novo)
        return {'status': 'recorrencia', 'id_rec': id_rec, 'evento_id': _log('atualizado').pk}
    if event.startswith('pix_automatico') and event != 'pix_automatico.cobranca':
        return {'status': 'ignorado', 'evento_id': _log('ignorado').pk}

    paid_at = None
    if paid_at_str:
        try:
            from dateutil.parser import parse as _dp
            _d = _dp(paid_at_str)
            paid_at = _tz.make_aware(_d) if _d.tzinfo is None else _d
        except Exception:
            pass
    valor = None
    try:
        valor = _Dec(str(valor_str))
    except (InvalidOperation, ValueError):
        pass

    # Idempotência: se já há baixa para este cobranca_id, ignorar.
    if cobranca_id and EventoCobrancaApi.objects.filter(cobranca_id=cobranca_id, status='baixado').exists():
        return {'status': 'duplicado', 'evento_id': _log('duplicado', paid_at=paid_at, valor=valor).pk}

    # Casar com a parcela: cobranca_id -> ext_ref -> txid
    parcela = None
    if cobranca_id:
        parcela = Parcela.objects.filter(cobranca_id=cobranca_id).first()
    if not parcela and ext_ref:
        parcela = Parcela.objects.filter(ext_ref=ext_ref).first()
    if not parcela and txid:
        parcela = Parcela.objects.filter(pix_txid=txid).first()
    if not parcela:
        logger.warning('[BoletoAPI webhook] evento sem parcela (cobranca_id=%s ext_ref=%s txid=%s)',
                       cobranca_id, ext_ref, txid)
        return {'status': 'sem_parcela', 'evento_id': _log('sem_parcela', paid_at=paid_at, valor=valor).pk}

    evt = _log('recebido', parcela=parcela, paid_at=paid_at, valor=valor)

    # Evento que representa pagamento (liquidação): status ou pix.recebido.
    liquida = st in ('liquidado', 'pago') or event == 'pix.recebido'

    # Máquina de estados (Fase 5): aplica a transição só se for permitida —
    # rejeita eventos fora de ordem (ex.: 'registrado' tardio após LIQUIDADA).
    novo_status = StatusCobranca.LIQUIDADA if liquida else _MAPA.get(st)
    if novo_status and not parcela.transicionar_cobranca(novo_status):
        evt.status = 'ignorado'
        evt.save(update_fields=['status'])
        logger.info('[BoletoAPI webhook] transição ilegal (%s->%s) ignorada parcela pk=%s',
                    parcela.status_cobranca, novo_status, parcela.pk)
        return {'status': 'ignorado', 'parcela_id': parcela.pk, 'evento_id': evt.pk}

    if liquida:
        if parcela.pago:
            evt.status = 'duplicado'
            evt.save(update_fields=['status'])
            return {'status': 'duplicado', 'parcela_id': parcela.pk, 'evento_id': evt.pk}
        if not valor or valor <= 0:
            # Evento de liquidação sem valor: baixa pelo valor do título em vez
            # de gravar pagamento de R$ 0,00.
            valor = parcela.valor_boleto or parcela.valor_atual
        try:
            parcela.registrar_pagamento_boleto(
                valor_pago=float(valor or 0), data_pagamento=paid_at,
                banco_pagador='boleto-api', agencia_pagadora='', validar_minimo=False,
            )
            # HU-26: registra o recebimento com origem BOLETO_API para o painel
            # de Conciliação & Saúde (que agrega por HistoricoPagamento).
            from financeiro.services.boleto_api_conciliacao import registrar_historico_boleto_api
            registrar_historico_boleto_api(
                parcela, float(valor or 0), paid_at or timezone.now(), 'webhook')
            evt.status = 'baixado'
            evt.save(update_fields=['status'])
            logger.info('[BoletoAPI webhook] parcela pk=%s baixada cobranca_id=%s', parcela.pk, cobranca_id)
            return {'status': 'baixado', 'parcela_id': parcela.pk, 'evento_id': evt.pk}
        except Exception as exc:
            evt.status = 'erro'
            evt.erro = str(exc)
            evt.save(update_fields=['status', 'erro'])
            logger.exception('[BoletoAPI webhook] erro ao baixar parcela pk=%s: %s', parcela.pk, exc)
            return {'status': 'erro', 'parcela_id': parcela.pk, 'evento_id': evt.pk, 'erro': str(exc)}

    # Não-liquidação: só atualizou o status normalizado.
    if novo_status:
        evt.status = 'atualizado'
        evt.save(update_fields=['status'])
    return {'status': evt.status, 'parcela_id': parcela.pk, 'evento_id': evt.pk}


@csrf_exempt
@require_POST
def webhook_boleto_api(request):
    """
    Recebe eventos push do Boleto-API (payment.confirmed, baixado, etc.).

    Autenticação: X-Signature: sha256=<hmac_sha256(EVENT_WEBHOOK_SECRET, raw_body)>
    Reutiliza hmac.compare_digest (proteção timing-attack, igual ao webhook PIX).
    Fail-closed em produção: secret vazio ⇒ 503 — o webhook dá baixa em
    parcela; sem HMAC configurado não pode aceitar POST anônimo. Em DEBUG a
    validação é pulada (dev/staging).
    """
    import hashlib as _hashlib
    import hmac as _hmac
    import json as _json_mod

    raw_body = request.body
    # Segredos candidatos: o da inscrição de eventos de cada conta do tenant
    # (Cobrança_API: um tenant por conta, um segredo por tenant — a URL inscrita
    # leva ?tenant=<id>) e, como reserva, o global EVENT_WEBHOOK_SECRET.
    from core.models import ContaBancaria as _Conta
    tenant = (request.GET.get('tenant') or '').strip()
    segredos = []
    if tenant:
        for cifrado in (_Conta.objects.filter(tenant_id=tenant)
                        .exclude(evento_secret_cifrado='')
                        .values_list('evento_secret_cifrado', flat=True)):
            from core.crypto import decrypt_str
            s = decrypt_str(cifrado)
            if s:
                segredos.append(s)
    global_secret = getattr(_settings, 'EVENT_WEBHOOK_SECRET', '')
    if global_secret:
        segredos.append(global_secret)
    if not segredos and not getattr(_settings, 'DEBUG', False):
        return JsonResponse(
            {'erro': 'Webhook não configurado: inscreva os eventos na conta bancária'},
            status=503)
    if segredos:
        sig_header = request.headers.get('X-Signature', '')
        valido = False
        for s in segredos:
            expected = 'sha256=' + _hmac.new(s.encode(), raw_body, _hashlib.sha256).hexdigest()
            # sem curto-circuito: o tempo não revela qual segredo confere
            valido = _hmac.compare_digest(expected, sig_header) or valido
        if not valido:
            logger.warning('[BoletoAPI webhook] assinatura inválida — rejeitado (tenant=%s)', tenant)
            return JsonResponse({'erro': 'Assinatura inválida'}, status=401)

    try:
        payload = _json_mod.loads(raw_body)
    except (ValueError, _json_mod.JSONDecodeError):
        return JsonResponse({'erro': 'JSON inválido'}, status=400)

    # Teste da inscrição (POST /config/webhook-eventos/teste): assinatura já
    # conferida acima; não há cobrança a casar.
    if str((payload or {}).get('event', '')).strip() == 'ping':
        return JsonResponse({'status': 'ok', 'event': 'ping'}, status=200)

    cobranca_id = str(payload.get('id', '')).strip()
    event = str(payload.get('event', '')).strip()
    event_id = str(payload.get('event_id') or payload.get('evento_id') or '').strip()
    ext_ref = str(payload.get('ext_ref', '')).strip()
    txid = str(payload.get('txid', '')).strip()
    id_rec = str(payload.get('idRec') or payload.get('id_rec') or '').strip()
    # Exige ao menos um identificador de casamento (boleto/bolepix/pix). Eventos
    # de pix_automatico são casados por idRec/txid.
    if not (cobranca_id or ext_ref or txid or id_rec) and not event.startswith('pix_automatico'):
        return JsonResponse({'erro': 'Identificador ausente (id/ext_ref/txid)'}, status=400)

    resultado = _processar_evento_cobranca(
        cobranca_id=cobranca_id,
        status_cobranca=str(payload.get('status', '')).strip(),
        event=event,
        paid_at_str=str(payload.get('paid_at', '')).strip(),
        valor_str=str(payload.get('valor', '0')).strip(),
        payload_raw=_json_mod.dumps(payload, ensure_ascii=False),
        event_id=event_id,
        ext_ref=ext_ref,
        txid=txid,
        id_rec=id_rec,
    )
    return JsonResponse(resultado, status=200)


@login_required
def painel_conciliacao_boleto_api(request):
    """
    Fase 9 — Painel de conciliação da cobrança registrada (Boleto-API):
    % conciliado, distribuição por status, recebido por origem, fila
    AGUARDANDO_CIP, pendências de casamento e recorrências Pix Automático.
    """
    from django.db.models import Count
    from .models import EventoCobrancaApi, StatusCobranca, RecorrenciaPix, RecStatusPA

    imobs = list(_imobs_para_usuario(request.user).values_list('id', flat=True))
    imob_filtro = str(request.GET.get('imobiliaria') or '')

    # Escopo aplicado de forma consistente a TODOS os blocos: sempre limitado
    # às imobiliárias do usuário; se uma imobiliária válida for selecionada no
    # filtro, restringe a ela (ignora IDs fora do escopo — defesa em profundidade).
    if imob_filtro.isdigit() and int(imob_filtro) in imobs:
        imobs_escopo = [int(imob_filtro)]
    else:
        imobs_escopo = imobs
        imob_filtro = ''

    parcelas = (Parcela.objects.exclude(status_cobranca='')
                .filter(contrato__imobiliaria_id__in=imobs_escopo))

    total = parcelas.count()
    por_status = {r['status_cobranca']: r['n']
                  for r in parcelas.values('status_cobranca').annotate(n=Count('id'))}
    liquidadas = por_status.get(StatusCobranca.LIQUIDADA, 0)
    pct_conciliado = round(100 * liquidadas / total, 1) if total else 0.0

    status_rows = [(label, por_status.get(value, 0)) for value, label in StatusCobranca.choices]

    baixas = EventoCobrancaApi.objects.filter(
        status='baixado', parcela__contrato__imobiliaria_id__in=imobs_escopo)
    por_origem: dict = {}
    for r in baixas.values('event').annotate(n=Count('id')):
        origem = _origem_baixa(r['event'])
        por_origem[origem] = por_origem.get(origem, 0) + r['n']
    origem_rows = sorted(por_origem.items(), key=lambda kv: -kv[1])
    total_baixas = sum(por_origem.values())

    rec_counts = {r['status']: r['n']
                  for r in (RecorrenciaPix.objects
                            .filter(contrato__imobiliaria_id__in=imobs_escopo)
                            .values('status').annotate(n=Count('id')))}
    recorrencia_rows = [(label, rec_counts.get(value, 0)) for value, label in RecStatusPA.choices]
    total_recorrencias = sum(rec_counts.values())

    # Eventos órfãos (sem parcela) não têm vínculo com imobiliária — são
    # inatribuíveis a um tenant. Expõe a contagem global (saúde do sistema)
    # apenas a quem tem permissão total; usuário com escopo restrito vê 0.
    if usuario_tem_permissao_total(request.user):
        sem_parcela = EventoCobrancaApi.objects.filter(status='sem_parcela').count()
    else:
        sem_parcela = 0

    context = {
        'total': total,
        'pct_conciliado': pct_conciliado,
        'liquidadas': liquidadas,
        'status_rows': status_rows,
        'origem_rows': origem_rows,
        'total_baixas': total_baixas,
        'recorrencia_rows': recorrencia_rows,
        'total_recorrencias': total_recorrencias,
        'fila_cip': por_status.get(StatusCobranca.AGUARDANDO_CIP, 0),
        'sem_parcela': sem_parcela,
        'imobiliarias': _imobs_para_usuario(request.user),
        'imob_filtro': imob_filtro,
    }
    return render(request, 'financeiro/conciliacao/painel_boleto_api.html', context)


@login_required
@require_POST
def emitir_pix_parcela(request, parcela_id):
    """
    BAPI-14/15 — emite Pix avulso (2ª via / quitação) para a parcela via
    Boleto-API: POST com `modalidade` = 'cobv' (com vencimento, default) ou
    'cob' (imediato). Retorna txid + copia-e-cola.
    """
    imobs = list(_imobs_para_usuario(request.user).values_list('id', flat=True))
    parcela = get_object_or_404(
        Parcela, pk=parcela_id, contrato__imobiliaria_id__in=imobs)

    modalidade = request.POST.get('modalidade', 'cobv')
    if modalidade not in ('cobv', 'cob'):
        return JsonResponse({'sucesso': False, 'erro': 'Modalidade inválida.'}, status=400)

    r = parcela.emitir_pix_avulso(modalidade=modalidade)
    status = 200 if r.get('sucesso') else 422
    return JsonResponse(r, status=status)


@login_required
@require_POST
def gerar_link_pagamento_parcela(request, parcela_id):
    """
    Checkout V2.2 — gera um link de pagamento hospedado (cartão de crédito/
    débito parcelável, com Pix opcional no mesmo link) para a parcela e retorna
    a URL. POST: tipo ('credito'|'debito'), parcelas, pix ('1'/'0'),
    juros_por ('emissor'|'loja').
    """
    imobs = list(_imobs_para_usuario(request.user).values_list('id', flat=True))
    parcela = get_object_or_404(
        Parcela, pk=parcela_id, contrato__imobiliaria_id__in=imobs)

    try:
        parcelas = int(request.POST.get('parcelas', '1') or '1')
    except (TypeError, ValueError):
        parcelas = 1
    r = parcela.gerar_link_pagamento(
        tipo=request.POST.get('tipo', 'credito'),
        parcelas=parcelas,
        oferecer_pix=request.POST.get('pix', '1') not in ('0', 'false', 'False'),
        juros_por=request.POST.get('juros_por') or None,  # None → política da imobiliária
        redirect_url=request.POST.get('redirect_url') or None,
    )
    return JsonResponse(r, status=200 if r.get('sucesso') else 422)


@login_required
def relatorio_conciliacao_financeira(request):
    """
    BAPI-32 — relatório de conciliação financeira: cruza os recebíveis do
    gateway (GET /conciliacao) com as parcelas liquidadas no sistema no
    período, classificando conferidos / divergentes / pendências.
    """
    from datetime import datetime as _dt, timedelta as _td
    from .services.boleto_api_conciliacao import conciliacao_financeira

    imobs_qs = _imobs_para_usuario(request.user)
    imob_id = request.GET.get('imobiliaria') or ''
    imobiliaria = imobs_qs.filter(id=imob_id).first() if imob_id.isdigit() else None

    hoje = timezone.localdate()
    try:
        inicio = _dt.strptime(request.GET.get('inicio', ''), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        inicio = hoje - _td(days=30)
    try:
        fim = _dt.strptime(request.GET.get('fim', ''), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        fim = hoje

    resultado = None
    if imobiliaria:
        resultado = conciliacao_financeira(imobiliaria, inicio, fim)

    return render(request, 'financeiro/conciliacao/relatorio_financeiro.html', {
        'imobiliarias': imobs_qs,
        'imobiliaria': imobiliaria,
        'inicio': inicio,
        'fim': fim,
        'resultado': resultado,
    })


# =============================================================================
# 34.5 P3 — Relatórios Agendados e Exportação para BI
# =============================================================================

from django.views.decorators.csrf import csrf_exempt as _csrf_exempt_bi  # noqa: E402 already imported above


@require_GET
def api_relatorio_posicao_bi(request):
    """
    34.5.3 — Endpoint público autenticado para consumo por Power BI / Looker / Metabase.

    GET /financeiro/api/relatorios/posicao/
    Query params:
        formato: json (padrão) | csv
        imobiliaria_id: filtro opcional
    Auth: Authorization: Bearer <BI_API_TOKEN>  ou  x-api-key: <BI_API_TOKEN>
    """
    from .services import RelatorioService, FiltroRelatorio
    import json as _json
    import csv as _csv
    import hmac as _hmac
    from io import StringIO
    from decimal import Decimal as _Decimal

    token_esperado = getattr(_settings, 'BI_API_TOKEN', '')
    # Fail-closed em produção: token vazio ⇒ 503 (em vez de servir todos os contratos sem auth)
    if not token_esperado and not getattr(_settings, 'DEBUG', False):
        return JsonResponse({'erro': 'BI API não configurada'}, status=503)
    if token_esperado:
        auth = request.headers.get('Authorization', '')
        api_key = request.headers.get('x-api-key', '')
        bearer = auth[7:].strip() if auth.startswith('Bearer ') else auth.strip()
        if not (_hmac.compare_digest(bearer, token_esperado)
                or _hmac.compare_digest(api_key, token_esperado)):
            return JsonResponse({'erro': 'Não autorizado'}, status=401)

    imobiliaria_id_raw = request.GET.get('imobiliaria_id')
    formato = request.GET.get('formato', 'json').lower()

    imobiliaria_id = None
    if imobiliaria_id_raw:
        try:
            imobiliaria_id = int(imobiliaria_id_raw)
        except ValueError:
            return JsonResponse({'erro': 'imobiliaria_id inválido'}, status=400)

    filtro = FiltroRelatorio(imobiliaria_id=imobiliaria_id)

    service = RelatorioService()
    relatorio = service.gerar_relatorio_posicao_contratos(filtro)

    def _serializar(obj):
        if isinstance(obj, _Decimal):
            return str(obj)
        if hasattr(obj, 'isoformat'):
            return obj.isoformat()
        return str(obj)

    if formato == 'csv':
        buf = StringIO()
        campos = [
            'contrato_numero', 'comprador_nome', 'imovel',
            'data_contrato', 'valor_total', 'valor_entrada', 'valor_financiado',
            'total_parcelas', 'parcelas_pagas', 'parcelas_a_pagar', 'parcelas_vencidas',
            'total_pago', 'saldo_devedor', 'progresso_percentual',
            'proxima_parcela_vencimento', 'proxima_parcela_valor',
            'tipo_correcao', 'data_proximo_reajuste',
        ]
        writer = _csv.DictWriter(buf, fieldnames=campos, extrasaction='ignore')
        writer.writeheader()
        for item in relatorio['itens']:
            row = {k: _serializar(item.get(k)) for k in campos}
            writer.writerow(row)
        return HttpResponse(
            buf.getvalue(),
            content_type='text/csv; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename="posicao_contratos.csv"'},
        )

    payload = {
        'gerado_em': relatorio['data_geracao'].isoformat(),
        'totalizadores': {k: _serializar(v) for k, v in relatorio['totalizadores'].items()},
        'itens': [
            {k: _serializar(v) for k, v in item.items()}
            for item in relatorio['itens']
        ],
    }
    return HttpResponse(
        _json.dumps(payload, ensure_ascii=False, default=_serializar),
        content_type='application/json; charset=utf-8',
    )


@require_GET
@login_required
def api_dashboard_executivo(request):
    """
    34.5.4 — API para o dashboard executivo: receita prevista × realizada × inadimplência (12 meses).
    """
    from django.db.models import Sum, Count, Q
    from django.db.models.functions import TruncMonth

    hoje = timezone.now().date()

    # Filtra por imobiliárias acessíveis ao usuário (tenant isolation)
    if usuario_tem_permissao_total(request.user):
        imobiliarias_qs = Imobiliaria.objects.filter(ativo=True)
    else:
        imobiliarias_qs = get_imobiliarias_usuario(request.user).filter(ativo=True)

    imobiliaria_id_raw = request.GET.get('imobiliaria_id')
    if imobiliaria_id_raw:
        try:
            imobiliarias_qs = imobiliarias_qs.filter(id=int(imobiliaria_id_raw))
        except ValueError:
            return JsonResponse({'erro': 'imobiliaria_id inválido'}, status=400)
    imobiliaria_ids = imobiliarias_qs.values_list('id', flat=True)

    parcelas_qs = Parcela.objects.filter(contrato__imobiliaria__in=imobiliaria_ids)

    inicio_12m = (hoje - relativedelta(months=11)).replace(day=1)
    meses_labels = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']

    # Receita prevista × realizada por mês (12 meses anteriores incluindo atual)
    por_mes = {
        row['mes']: row
        for row in parcelas_qs.filter(
            data_vencimento__gte=inicio_12m,
            data_vencimento__lte=hoje,
        ).annotate(mes=TruncMonth('data_vencimento')).values('mes').annotate(
            realizado=Sum('valor_pago', filter=Q(pago=True)),
            previsto=Sum('valor_atual'),
            inadimplente=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
        )
    }

    receita_prevista = []
    receita_realizada = []
    inadimplencia_serie = []
    labels = []

    for i in range(11, -1, -1):
        data = hoje - relativedelta(months=i)
        chave = data.replace(day=1)
        row = por_mes.get(chave) or {}
        labels.append(f"{meses_labels[data.month - 1]}/{data.year % 100}")
        receita_prevista.append(float(row.get('previsto') or 0))
        receita_realizada.append(float(row.get('realizado') or 0))
        inadimplencia_serie.append(float(row.get('inadimplente') or 0))

    # KPIs consolidados
    agg = parcelas_qs.aggregate(
        total_previsto=Sum('valor_atual', filter=Q(pago=False)),
        total_recebido=Sum('valor_pago', filter=Q(pago=True)),
        total_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
        count_vencido=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
    )
    contratos_ativos = Contrato.objects.filter(
        imobiliaria__in=imobiliaria_ids, status=StatusContrato.ATIVO
    ).count()

    return JsonResponse({
        'labels': labels,
        'receita_prevista': receita_prevista,
        'receita_realizada': receita_realizada,
        'inadimplencia': inadimplencia_serie,
        'kpis': {
            'contratos_ativos': contratos_ativos,
            'total_previsto': float(agg['total_previsto'] or 0),
            'total_recebido': float(agg['total_recebido'] or 0),
            'total_vencido': float(agg['total_vencido'] or 0),
            'count_vencido': agg['count_vencido'] or 0,
        },
    })
