"""
Views do app Core

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse, Http404
from django.views.decorators.http import require_http_methods
# csrf_exempt removido por questões de segurança - endpoints agora verificam permissões
from django.core.management import call_command
from django.db import connection, transaction
from django.contrib.auth import get_user_model
from django.db.models import Count, Sum, Q
from django.views.generic import ListView, CreateView, UpdateView, DeleteView, View
from django.urls import reverse_lazy, reverse
from django.contrib import messages
from datetime import datetime, timedelta
from django.utils import timezone
from .mixins import PaginacaoMixin
from .permissions import requer_permissao_total, ExigeImobiliariaEditavelMixin
from .models import (
    Contabilidade, Imobiliaria, Imovel, Comprador,
    ContaBancaria, BancoBrasil, LayoutCNAB, AcessoUsuario, VerticePoligono, LoteamentoOverlay,
    get_contabilidades_usuario, get_imobiliarias_usuario,
    usuario_tem_acesso_imobiliaria, usuario_tem_acesso_contabilidade,
    usuario_tem_permissao_total, registrar_auditoria, LogAuditoria,
    usuario_pode_editar, usuario_pode_excluir,
    PerfilUsuario, pode_gerenciar_usuarios, ProviderBoleto, normalizar_provider,
    ConviteUsuario, usuarios_elegiveis_para_acesso,
    compradores_visiveis, compradores_alteraveis, CompradorImobiliaria, vincular_comprador_imobiliaria,
)
from .forms import (ContabilidadeForm, CompradorForm, ImovelForm, ImobiliariaForm,
                    AcessoUsuarioForm, NovoUsuarioForm, ImovelFiltroForm)
from django.core.cache import cache
import io
import json
import logging

logger = logging.getLogger(__name__)


# =============================================================================
# CONTROLE DE ACESSO - MIXIN
# =============================================================================

class AcessoMixin:
    """
    Mixin para controle de acesso baseado nos registros de AcessoUsuario.

    Cada usuário pode ter múltiplos acessos:
    - Usuário A → Contabilidade A → Imobiliária A
    - Usuário A → Contabilidade A → Imobiliária B
    - Usuário A → Contabilidade B → Imobiliária E
    """

    def get_contabilidades_permitidas(self):
        """Retorna as contabilidades que o usuário pode acessar"""
        return get_contabilidades_usuario(self.request.user)

    def get_imobiliarias_permitidas(self, contabilidade=None):
        """Retorna as imobiliárias que o usuário pode acessar"""
        return get_imobiliarias_usuario(self.request.user, contabilidade)

    def pode_acessar_contabilidade(self, contabilidade):
        """Verifica se o usuário pode acessar uma contabilidade específica"""
        return usuario_tem_acesso_contabilidade(self.request.user, contabilidade)

    def pode_acessar_imobiliaria(self, imobiliaria):
        """Verifica se o usuário pode acessar uma imobiliária específica"""
        return usuario_tem_acesso_imobiliaria(self.request.user, imobiliaria)


# =============================================================================
# HEALTH CHECK - MONITORAMENTO
# =============================================================================

def health_check(request):
    """
    Endpoint para verificação de saúde da aplicação.

    Retorna JSON com status dos serviços:
    - database: Conexão com o banco de dados
    - cache: Conexão com Redis (se configurado)

    Códigos HTTP:
    - 200: Sistema saudável
    - 503: Sistema com problemas
    """
    import time
    start_time = time.time()

    status = {
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'checks': {
            'database': {'status': 'unknown', 'latency_ms': None},
            'cache': {'status': 'unknown', 'latency_ms': None},
        }
    }

    # Verificar banco de dados
    try:
        db_start = time.time()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        db_latency = (time.time() - db_start) * 1000
        status['checks']['database'] = {
            'status': 'healthy',
            'latency_ms': round(db_latency, 2)
        }
    except Exception as e:
        logger.exception("Health check: falha no banco de dados: %s", e)
        status['status'] = 'unhealthy'
        status['checks']['database'] = {
            'status': 'unhealthy',
            'error': str(e)
        }

    # Verificar cache/Redis
    try:
        from django.core.cache import cache
        cache_start = time.time()
        cache.set('health_check_test', 'ok', 10)
        result = cache.get('health_check_test')
        cache_latency = (time.time() - cache_start) * 1000

        if result == 'ok':
            status['checks']['cache'] = {
                'status': 'healthy',
                'latency_ms': round(cache_latency, 2)
            }
        else:
            status['checks']['cache'] = {
                'status': 'degraded',
                'message': 'Cache read/write mismatch'
            }
    except Exception as e:
        # Cache não é crítico, então não marca como unhealthy
        status['checks']['cache'] = {
            'status': 'unavailable',
            'message': str(e)
        }

    # Verificar boleto_cnab_api (não crítico para o health do Django)
    try:
        from financeiro.services.boleto_service import BoletoService
        svc = BoletoService()
        if svc.verificar_api_rapido():
            info = svc.obter_versao_api()
            status['checks']['brcobranca'] = {
                'status': 'healthy',
                'versao_api': info.get('version') or info.get('api_version', ''),
                'versao_gem': info.get('brcobranca_version') or info.get('gem_version', ''),
            }
        else:
            status['checks']['brcobranca'] = {'status': 'unavailable'}
    except Exception:
        status['checks']['brcobranca'] = {'status': 'unavailable'}

    # Tempo total de verificação
    status['total_latency_ms'] = round((time.time() - start_time) * 1000, 2)

    http_status = 200 if status['status'] == 'healthy' else 503
    return JsonResponse(status, status=http_status)


def index(request):
    """Página inicial do sistema"""
    from django.contrib.auth import get_user_model
    User = get_user_model()

    # Redirecionar para setup SOMENTE se não houver nenhum superusuário cadastrado
    try:
        has_superuser = User.objects.filter(is_superuser=True).exists()
    except Exception:
        has_superuser = False

    if not has_superuser:
        return redirect('core:setup')

    try:
        context = {
            'total_contabilidades': Contabilidade.objects.filter(ativo=True).count(),
            'total_imobiliarias': Imobiliaria.objects.filter(ativo=True).count(),
            'total_imoveis': Imovel.objects.filter(ativo=True).count(),
            'total_compradores': Comprador.objects.filter(ativo=True).count(),
        }
    except Exception:
        context = {
            'total_contabilidades': 0,
            'total_imobiliarias': 0,
            'total_imoveis': 0,
            'total_compradores': 0,
        }
    return render(request, 'core/index.html', context)


@login_required
def dashboard(request):
    """Dashboard principal com estatísticas"""
    from contratos.models import Contrato, StatusContrato
    from financeiro.models import Parcela, StatusBoleto

    hoje = timezone.now().date()
    inicio_mes = hoje.replace(day=1)
    fim_mes = (inicio_mes + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    # HU-18: escopo do usuário — staff/superuser veem tudo; os demais só as
    # suas imobiliárias (contagens, listas e chave de cache).
    imobs = get_imobiliarias_usuario(request.user)
    if usuario_tem_permissao_total(request.user):
        escopo_cache = 'todas'
        parcelas_escopo = Parcela.objects.all()
        contratos_escopo = Contrato.objects.all()
        imoveis_escopo = Imovel.objects.all()
        compradores_escopo = Comprador.objects.all()
    else:
        escopo_cache = ','.join(str(i) for i in sorted(imobs.values_list('id', flat=True))) or 'nenhuma'
        parcelas_escopo = Parcela.objects.filter(contrato__imobiliaria__in=imobs)
        contratos_escopo = Contrato.objects.filter(imobiliaria__in=imobs)
        imoveis_escopo = Imovel.objects.filter(imobiliaria__in=imobs)
        compradores_escopo = compradores_visiveis(request.user)

    # -------------------------------------------------------------------------
    # Agregados com cache de 5 minutos (contagens e somas que não mudam por segundo)
    # -------------------------------------------------------------------------
    cache_key = f'dashboard:stats:{hoje.isoformat()}:{escopo_cache}'
    stats = cache.get(cache_key)

    if stats is None:
        total_contabilidades = get_contabilidades_usuario(request.user).count()
        total_imobiliarias = imobs.count()
        total_compradores = compradores_escopo.filter(ativo=True).count()
        total_contratos = contratos_escopo.filter(status=StatusContrato.ATIVO).count()

        imovel_agg = imoveis_escopo.filter(ativo=True).aggregate(
            total=Count('id'),
            disponiveis=Count('id', filter=Q(disponivel=True)),
        )
        total_imoveis = imovel_agg['total']
        imoveis_disponiveis = imovel_agg['disponiveis']

        parcela_agg = parcelas_escopo.aggregate(
            vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
            mes=Count('id', filter=Q(pago=False, data_vencimento__gte=inicio_mes, data_vencimento__lte=fim_mes)),
            valor_recebido=Sum('valor_pago', filter=Q(pago=True, data_pagamento__gte=inicio_mes, data_pagamento__lte=fim_mes)),
            boletos_pend=Count('id', filter=Q(pago=False, status_boleto=StatusBoleto.NAO_GERADO)),
            boletos_ger=Count('id', filter=Q(pago=False, status_boleto__in=[StatusBoleto.GERADO, StatusBoleto.REGISTRADO])),
            boletos_venc=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje, status_boleto__in=[StatusBoleto.GERADO, StatusBoleto.REGISTRADO, StatusBoleto.VENCIDO])),
        )
        parcelas_vencidas = parcela_agg['vencidas']
        parcelas_mes = parcela_agg['mes']
        valor_recebido = parcela_agg['valor_recebido'] or 0
        boletos_pendentes = parcela_agg['boletos_pend']
        boletos_gerados = parcela_agg['boletos_ger']
        boletos_vencidos = parcela_agg['boletos_venc']

        valor_recebido_formatado = (
            f"{valor_recebido:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        )

        stats = {
            'total_contabilidades': total_contabilidades,
            'total_imobiliarias': total_imobiliarias,
            'total_imoveis': total_imoveis,
            'imoveis_disponiveis': imoveis_disponiveis,
            'total_compradores': total_compradores,
            'total_contratos': total_contratos,
            'parcelas_vencidas': parcelas_vencidas,
            'parcelas_mes': parcelas_mes,
            'valor_recebido_mes': valor_recebido_formatado,
            'boletos_pendentes': boletos_pendentes,
            'boletos_gerados': boletos_gerados,
            'boletos_vencidos': boletos_vencidos,
            # HU-18: momento do cálculo (os números ficam em cache por 5 min)
            'calculado_em': timezone.now(),
        }
        cache.set(cache_key, stats, timeout=300)  # 5 minutos

    # -------------------------------------------------------------------------
    # Listas detalhadas — consultadas a cada request (pequenas, com .select_related)
    # -------------------------------------------------------------------------
    parcelas_vencidas_lista = list(
        parcelas_escopo.filter(pago=False, data_vencimento__lt=hoje)
        .select_related('contrato', 'contrato__comprador')
        .order_by('-data_vencimento')[:10]
    )

    proximas_parcelas = list(
        parcelas_escopo.filter(
            pago=False,
            data_vencimento__gte=hoje,
            data_vencimento__lte=hoje + timedelta(days=15),
        )
        .select_related('contrato', 'contrato__comprador')
        .order_by('data_vencimento')[:10]
    )
    for parcela in proximas_parcelas:
        parcela.dias_para_vencer = (parcela.data_vencimento - hoje).days

    context = {
        **stats,
        'parcelas_vencidas_lista': parcelas_vencidas_lista,
        'proximas_parcelas': proximas_parcelas,
        # HU-18: período explícito dos cards do mês
        'inicio_mes': inicio_mes,
        'fim_mes': fim_mes,
        'hoje': hoje,
    }
    return render(request, 'core/dashboard.html', context)


def _build_setup_context():
    """
    Monta o contexto exibido pela tela de setup/geração de dados.
    Compartilhado por `setup` (/setup/) e `pagina_dados_teste` (/dados-teste/)
    para manter uma única tela unificada com o passo-a-passo.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db_ok = True
        tables = connection.introspection.table_names()
        has_tables = len(tables) > 0
    except Exception:
        db_ok = False
        has_tables = False

    total_contabilidades = 0
    total_users = 0
    has_superuser = False
    total_contas_bancarias = 0
    total_imobiliarias = 0
    total_contratos = 0
    parcelas_nao_geradas = 0
    total_remessas = 0
    total_retornos = 0
    imobiliarias_com_logo = 0
    boleto_api_count = 0

    if has_tables:
        try:
            total_contabilidades = Contabilidade.objects.count()
            total_users = get_user_model().objects.count()
            has_superuser = get_user_model().objects.filter(is_superuser=True).exists()
            total_contas_bancarias = ContaBancaria.objects.count()
            total_imobiliarias = Imobiliaria.objects.count()
            imobiliarias_com_logo = Imobiliaria.objects.exclude(logo='').exclude(logo=None).count()
        except Exception:
            pass
        try:
            from contratos.models import Contrato as _Contrato
            from financeiro.models import Parcela as _Parcela, StatusBoleto as _StatusBoleto
            from financeiro.models import ArquivoRemessa as _AR, ArquivoRetorno as _ARet
            total_contratos = _Contrato.objects.count()
            parcelas_nao_geradas = _Parcela.objects.filter(
                pago=False, status_boleto=_StatusBoleto.NAO_GERADO
            ).count()
            total_remessas = _AR.objects.count()
            total_retornos = _ARet.objects.count()
            boleto_api_count = _Parcela.objects.filter(
                pago=False, cobranca_id__gt=''
            ).count()
        except Exception:
            pass

    tem_dados_passo3 = total_contratos > 0

    return {
        'db_ok': db_ok,
        'has_tables': has_tables,
        'total_contabilidades': total_contabilidades,
        'total_users': total_users,
        'has_superuser': has_superuser,
        'total_contas_bancarias': total_contas_bancarias,
        'total_imobiliarias': total_imobiliarias,
        'total_contratos': total_contratos,
        'parcelas_nao_geradas': parcelas_nao_geradas,
        'tem_dados_para_boletos': total_contratos > 0,
        'total_remessas': total_remessas,
        'total_retornos': total_retornos,
        'imobiliarias_com_logo': imobiliarias_com_logo,
        'tem_dados_passo3': tem_dados_passo3,
        'boleto_api_count': boleto_api_count,
    }


def setup(request):
    """
    Página de setup inicial do sistema
    Executa migrations, cria superuser e opcionalmente gera dados de teste

    Acessível via: /setup/
    NOTA: Endpoint protegido - requer superusuário para ações POST
    """
    if request.method == 'GET':
        return render(request, 'core/setup.html', _build_setup_context())

    # POST - Executar setup (requer autenticação para ações sensíveis)
    # Verificar se é primeira configuração (sem usuários) ou se usuário é superuser
    User = get_user_model()
    try:
        is_first_setup = not User.objects.exists()
    except Exception:
        # Tabelas ainda não existem (migrations não foram executadas) — permitir acesso livre
        is_first_setup = True

    if not is_first_setup:
        if not request.user.is_authenticated:
            return JsonResponse({
                'status': 'error',
                'message': 'Autenticação necessária. Faça login como admin.'
            }, status=401)
        if not request.user.is_superuser:
            return JsonResponse({
                'status': 'error',
                'message': 'Acesso negado. Apenas superusuários podem executar o setup.'
            }, status=403)

    try:
        action = request.POST.get('action', 'setup')
        out = io.StringIO()
        messages = []

        if action == 'migrations':
            # Executar migrations
            messages.append('Executando makemigrations...')
            call_command('makemigrations', stdout=out)
            messages.append('Executando migrate...')
            call_command('migrate', stdout=out)
            messages.append('✅ Migrations executadas com sucesso!')

        elif action == 'superuser':
            # Criar superuser
            User = get_user_model()
            if not User.objects.filter(username='admin').exists():
                User.objects.create_superuser('admin', 'admin@gestaocontrato.com', 'admin123')
                messages.append('✅ Superuser criado: admin / admin123')
            else:
                messages.append('⚠️ Superuser já existe')

        elif action == 'dados':
            # Gerar dados de teste
            limpar = request.POST.get('limpar') == 'true'
            messages.append('Gerando dados de teste...')
            call_command('gerar_dados_teste', limpar=limpar, stdout=out)
            messages.append('✅ Dados gerados com sucesso!')

        elif action == 'setup_completo':
            # Setup completo
            messages.append('🚀 Iniciando setup completo...')

            # 1. Migrations
            messages.append('📊 Executando migrations...')
            call_command('makemigrations', stdout=out)
            call_command('migrate', stdout=out)
            messages.append('✅ Migrations OK')

            # 2. Superuser
            User = get_user_model()
            if not User.objects.filter(username='admin').exists():
                User.objects.create_superuser('admin', 'admin@gestaocontrato.com', 'admin123')
                messages.append('✅ Superuser criado: admin / admin123')
            else:
                messages.append('✅ Superuser já existe')

            # 3. Dados de teste (opcional)
            gerar_dados = request.POST.get('gerar_dados') == 'true'
            if gerar_dados:
                messages.append('📋 Gerando dados de teste...')
                call_command('gerar_dados_teste', limpar=True, stdout=out)
                messages.append('✅ Dados de teste gerados!')

            messages.append('🎉 Setup completo finalizado!')

        output = out.getvalue()

        return JsonResponse({
            'status': 'success',
            'messages': messages,
            'output': output
        })

    except Exception as e:
        logger.exception("Setup: erro na execução: %s", e)
        return JsonResponse({
            'status': 'error',
            'message': f'Erro no setup: {str(e)}'
        }, status=500)


def _bloqueia_dados_teste(request):
    """
    Ferramentas de dados de teste: liberadas apenas em DEBUG (dev/homologação)
    ou para o superusuário autenticado (D30: staff não é administrador
    global). Bloqueia acesso anônimo em produção (evita popular/expor o banco).
    Retorna JsonResponse 403 quando bloqueia.
    """
    from django.conf import settings as _s
    if getattr(_s, 'DEBUG', False):
        return None
    if usuario_tem_permissao_total(request.user):
        return None
    return JsonResponse({
        'status': 'error',
        'message': 'Disponível apenas em ambiente de teste ou para administradores.',
    }, status=403)


@require_http_methods(["GET", "POST"])
def gerar_dados_teste(request):
    """
    Endpoint para gerar dados de teste (só DEBUG ou superuser/staff — ver
    _bloqueia_dados_teste).

    GET: Retorna status do sistema
    POST: Gera dados de teste

    Parâmetros POST (form-data ou JSON):
        limpar (bool): Se deve limpar dados antes (default: False)
    """
    _bloq = _bloqueia_dados_teste(request)
    if _bloq is not None:
        return _bloq
    # Importar modelos adicionais
    from contratos.models import Contrato, IndiceReajuste
    from financeiro.models import Parcela

    if request.method == 'GET':
        # Retornar estatísticas atuais
        try:
            return JsonResponse({
                'status': 'ok',
                'endpoint': '/api/gerar-dados-teste/',
                'metodos': ['GET', 'POST'],
                'parametros': {
                    'limpar': 'bool - Se true, limpa todos os dados antes de gerar novos',
                    'banco': 'str - Concentra 100% dos boletos no banco (001=BB, 756=Sicoob, 237=Bradesco, 336=C6)',
                },
                'geracao': _job_dados_teste_get(),
                'dados_existentes': {
                    'contabilidades': Contabilidade.objects.count(),
                    'imobiliarias': Imobiliaria.objects.count(),
                    'contas_bancarias': ContaBancaria.objects.count(),
                    'imoveis': Imovel.objects.count(),
                    'compradores': Comprador.objects.count(),
                    'contratos': Contrato.objects.count(),
                    'parcelas': Parcela.objects.count(),
                    'indices_reajuste': IndiceReajuste.objects.count(),
                }
            })
        except Exception as e:
            logger.exception("Erro ao verificar status do banco: %s", e)
            return JsonResponse({
                'status': 'error',
                'message': 'Banco de dados não configurado. Acesse /setup/ primeiro.',
                'error': str(e)
            }, status=500)

    # POST - Gerar dados (assíncrono: Render mata requests longos em ~100s;
    # a geração leva vários minutos → roda em thread e o cliente faz polling)
    try:
        # Aceitar tanto form-data quanto JSON
        banco = None
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body)
                limpar = data.get('limpar', False)
                banco = data.get('banco') or None
            except Exception:
                limpar = False
        else:
            limpar = request.POST.get('limpar', 'false').lower() == 'true'
            banco = request.POST.get('banco') or None

        if banco and banco not in ('001', '756', '237', '336', '077'):
            return JsonResponse({
                'status': 'error',
                'message': f'Banco inválido: {banco}. Use 001, 756, 237, 336 ou 077.',
            }, status=400)

        estado = _job_dados_teste_get()
        if estado.get('status') == 'running':
            return JsonResponse({
                'status': 'running',
                'message': 'Geração já em andamento. Acompanhe pelo status.',
                'geracao': estado,
            }, status=409)

        inicio_iso = timezone.now().isoformat()

        _job_dados_teste_set({
            'status': 'running',
            'iniciado': inicio_iso,
            'limpar': limpar,
            'banco': banco,
        })

        import threading

        class _SaidaComProgresso(io.StringIO):
            """Atualiza a etapa no estado do job a cada linha de progresso —
            heartbeat para o polling do front e para a detecção de job órfão.
            Também encaminha cada linha ao logger para visibilidade no Render."""
            def write(self, s):
                r = super().write(s)
                linha = s.strip()
                if linha:
                    logger.info('[SETUP P1] %s', linha)
                    if not linha.startswith(('→', '•', '✓', '⚠', '[')):
                        try:
                            _job_dados_teste_set({
                                'status': 'running',
                                'iniciado': inicio_iso,
                                'etapa': linha[:140],
                            })
                        except Exception:
                            pass
                return r

        def _executar():
            from django.db import connection
            out = _SaidaComProgresso()
            logger.info('[SETUP P1] Iniciando geração de dados — limpar=%s banco=%s', limpar, banco)
            try:
                call_command('gerar_dados_teste', limpar=limpar, banco=banco, sem_boletos=True, stdout=out)
                from contratos.models import Contrato as _Contrato
                dados = {
                    'contabilidades': Contabilidade.objects.count(),
                    'imobiliarias': Imobiliaria.objects.count(),
                    'contas_bancarias': ContaBancaria.objects.count(),
                    'imoveis': Imovel.objects.count(),
                    'compradores': Comprador.objects.count(),
                    'contratos': _Contrato.objects.count(),
                    'parcelas': Parcela.objects.count(),
                    'indices_reajuste': IndiceReajuste.objects.count(),
                }
                logger.info('[SETUP P1] Concluído com sucesso: %s', dados)
                _job_dados_teste_set({
                    'status': 'done',
                    'iniciado': inicio_iso,
                    'finalizado': timezone.now().isoformat(),
                    'output': out.getvalue()[-8000:],
                    'dados_gerados': dados,
                })
            except Exception as exc:
                logger.exception('[SETUP P1] Erro na geração de dados: %s', exc)
                _job_dados_teste_set({
                    'status': 'error',
                    'finalizado': timezone.now().isoformat(),
                    'erro': str(exc),
                    'output': out.getvalue()[-8000:],
                })
            finally:
                connection.close()

        threading.Thread(target=_executar, daemon=True).start()

        return JsonResponse({
            'status': 'started',
            'message': 'Geração iniciada em segundo plano. Faça GET neste endpoint para acompanhar.',
        }, status=202)

    except Exception as e:
        logger.exception("Erro ao gerar dados de teste: %s", e)
        import traceback
        return JsonResponse({
            'status': 'error',
            'message': 'Erro ao gerar dados',
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


_JOB_DADOS_TESTE_CHAVE = '_job_gerar_dados_teste'
# Sem heartbeat (etapa gravada a cada passo) por este tempo → job considerado
# morto. Folga para passos legitimamente longos (cold start do brcobranca-api
# + geração de PDFs reais por lote pode levar 1-3 min entre heartbeats)
_JOB_DADOS_TESTE_STALE_MIN = 12


def _job_dados_teste_get():
    """Lê o estado da geração de dados (persistido no banco — visível entre workers)."""
    from core.models import ParametroSistema
    from datetime import timedelta
    try:
        p = ParametroSistema.objects.filter(chave=_JOB_DADOS_TESTE_CHAVE).first()
        if not p or not p.valor:
            return {}
        estado = json.loads(p.valor)
        # Worker pode ter sido reciclado no meio da geração: o job grava
        # heartbeat (etapa) a cada passo — 'running' sem atualização recente
        # é tratado como falha para liberar nova execução
        if estado.get('status') == 'running' and p.atualizado_em:
            if timezone.now() - p.atualizado_em > timedelta(minutes=_JOB_DADOS_TESTE_STALE_MIN):
                estado = {
                    'status': 'error',
                    'erro': f'Geração sem progresso há {_JOB_DADOS_TESTE_STALE_MIN} min '
                            '(o worker pode ter sido reiniciado durante um deploy). '
                            'Tente novamente.',
                }
                _job_dados_teste_set(estado)
        return estado
    except Exception:
        return {}


def _job_dados_teste_set(estado):
    from core.models import ParametroSistema
    ParametroSistema.objects.update_or_create(
        chave=_JOB_DADOS_TESTE_CHAVE,
        defaults={
            'valor': json.dumps(estado, ensure_ascii=False),
            'grupo': ParametroSistema.GRUPO_TESTE,
            'tipo': ParametroSistema.TIPO_STR,
            'descricao': 'Estado interno da geração assíncrona de dados de teste',
        },
    )


_JOB_BOLETOS_CHAVE = '_job_gerar_boletos_teste'
_JOB_BOLETOS_STALE_MIN = 20


def _job_boletos_get():
    from core.models import ParametroSistema
    from datetime import timedelta
    try:
        p = ParametroSistema.objects.filter(chave=_JOB_BOLETOS_CHAVE).first()
        if not p or not p.valor:
            return {}
        estado = json.loads(p.valor)
        if estado.get('status') == 'running' and p.atualizado_em:
            if timezone.now() - p.atualizado_em > timedelta(minutes=_JOB_BOLETOS_STALE_MIN):
                estado = {
                    'status': 'error',
                    'erro': f'Geração de boletos sem progresso há {_JOB_BOLETOS_STALE_MIN} min '
                            '(worker pode ter sido reiniciado). Tente novamente.',
                }
                _job_boletos_set(estado)
        return estado
    except Exception:
        return {}


def _job_boletos_set(estado):
    from core.models import ParametroSistema
    ParametroSistema.objects.update_or_create(
        chave=_JOB_BOLETOS_CHAVE,
        defaults={
            'valor': json.dumps(estado, ensure_ascii=False),
            'grupo': ParametroSistema.GRUPO_TESTE,
            'tipo': ParametroSistema.TIPO_STR,
            'descricao': 'Estado interno da geração assíncrona de boletos de teste',
        },
    )


@require_http_methods(["GET", "POST"])
def gerar_boletos_teste(request):
    """
    Endpoint para geração de boletos (Passo 2 do setup).

    GET: Retorna status do job de boletos.
    POST: Inicia geração assíncrona de boletos para dados existentes.

    Parâmetros POST (JSON):
        banco (str): Banco para os boletos (001, 756, 237, 336, 077 ou null para round-robin).
            077 (Inter, só On-line) cria a conta Inter de teste e gera boletos fictícios.
    """
    _bloq = _bloqueia_dados_teste(request)
    if _bloq is not None:
        return _bloq
    if request.method == 'GET':
        return JsonResponse({'status': 'ok', 'geracao': _job_boletos_get()})

    try:
        banco = None
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body)
                banco = data.get('banco') or None
            except Exception:
                pass
        else:
            banco = request.POST.get('banco') or None

        if banco and banco not in ('001', '756', '237', '336', '077'):
            return JsonResponse({
                'status': 'error',
                'message': f'Banco inválido: {banco}. Use 001, 756, 237, 336 ou 077.',
            }, status=400)

        estado = _job_boletos_get()
        if estado.get('status') == 'running':
            return JsonResponse({
                'status': 'running',
                'message': 'Geração de boletos já em andamento.',
                'geracao': estado,
            }, status=409)

        inicio_iso = timezone.now().isoformat()
        _job_boletos_set({'status': 'running', 'iniciado': inicio_iso, 'banco': banco})

        import threading

        class _SaidaBoletos(io.StringIO):
            """Encaminha cada linha ao logger (visibilidade no Render) e ao job state."""
            def write(self, s):
                r = super().write(s)
                linha = s.strip()
                if linha:
                    logger.info('[SETUP P2] %s', linha)
                    if not linha.startswith(('→', '•', '✓', '⚠', '[')):
                        try:
                            _job_boletos_set({
                                'status': 'running',
                                'iniciado': inicio_iso,
                                'etapa': linha[:140],
                            })
                        except Exception:
                            pass
                return r

        def _executar():
            from django.db import connection as _conn
            out = _SaidaBoletos()
            logger.info('[SETUP P2] Iniciando geração de boletos — banco=%s', banco)
            try:
                call_command('gerar_dados_teste', so_boletos=True, banco=banco, stdout=out)
                from financeiro.models import Parcela as _P, StatusBoleto as _SB
                qtd = _P.objects.filter(status_boleto=_SB.GERADO, pago=False).count()
                logger.info('[SETUP P2] Concluído: %d boleto(s) gerado(s)', qtd)
                _job_boletos_set({
                    'status': 'done',
                    'iniciado': inicio_iso,
                    'finalizado': timezone.now().isoformat(),
                    'boletos_gerados': qtd,
                    'output': out.getvalue()[-4000:],
                })
            except Exception as exc:
                logger.exception('[SETUP P2] Erro na geração de boletos: %s', exc)
                _job_boletos_set({
                    'status': 'error',
                    'finalizado': timezone.now().isoformat(),
                    'erro': str(exc),
                    'output': out.getvalue()[-4000:],
                })
            finally:
                _conn.close()

        threading.Thread(target=_executar, daemon=True).start()

        return JsonResponse({
            'status': 'started',
            'message': 'Geração de boletos iniciada. Acompanhe pelo GET.',
        }, status=202)

    except Exception as e:
        logger.exception("Erro ao iniciar geração de boletos: %s", e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@require_http_methods(["GET", "POST", "DELETE"])
def limpar_dados_teste(request):
    """
    Endpoint para limpar dados de teste (APENAS ADMIN/SUPERUSUÁRIO)

    GET: Retorna estatísticas dos dados que serão excluídos
    POST/DELETE: Exclui todos os dados de teste

    Parâmetros POST (form-data ou JSON):
        confirmar (bool): Confirmação de exclusão (default: False)

    Exemplo de uso:
        curl -X DELETE http://localhost:8000/api/limpar-dados-teste/ -H "Content-Type: application/json" -d '{"confirmar": true}'
    """
    # Verificar se usuário é admin/superusuário para operações de exclusão
    if request.method in ['POST', 'DELETE']:
        if not request.user.is_authenticated:
            return JsonResponse({
                'status': 'error',
                'message': 'Autenticação necessária. Faça login como admin.',
            }, status=401)

        if not usuario_tem_permissao_total(request.user):  # D30: só superusuário
            return JsonResponse({
                'status': 'error',
                'message': 'Acesso negado. Apenas administradores podem excluir dados.',
            }, status=403)

    # Importar modelos adicionais
    from contratos.models import Contrato, IndiceReajuste
    from financeiro.models import Parcela

    if request.method == 'GET':
        # Retornar estatísticas dos dados que serão excluídos
        try:
            return JsonResponse({
                'status': 'ok',
                'endpoint': '/api/limpar-dados-teste/',
                'metodos': ['GET', 'POST', 'DELETE'],
                'aviso': 'Esta ação irá EXCLUIR PERMANENTEMENTE todos os dados!',
                'parametros': {
                    'confirmar': 'bool - Deve ser true para confirmar a exclusão'
                },
                'dados_a_excluir': {
                    'parcelas': Parcela.objects.count(),
                    'contratos': Contrato.objects.count(),
                    'indices_reajuste': IndiceReajuste.objects.count(),
                    'imoveis': Imovel.objects.count(),
                    'compradores': Comprador.objects.count(),
                    'imobiliarias': Imobiliaria.objects.count(),
                    'contabilidades': Contabilidade.objects.count(),
                }
            })
        except Exception as e:
            logger.exception("Erro ao verificar status do banco: %s", e)
            return JsonResponse({
                'status': 'error',
                'message': 'Banco de dados não configurado.',
                'error': str(e)
            }, status=500)

    # POST/DELETE - Limpar dados
    try:
        # Aceitar tanto form-data quanto JSON
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body)
                confirmar = data.get('confirmar', False)
            except Exception:
                confirmar = False
        else:
            confirmar = request.POST.get('confirmar', 'false').lower() == 'true'

        if not confirmar:
            return JsonResponse({
                'status': 'error',
                'message': 'Confirmação necessária. Envie {"confirmar": true} para excluir os dados.',
            }, status=400)

        # Contar dados antes de excluir
        dados_excluidos = {
            'parcelas': Parcela.objects.count(),
            'contratos': Contrato.objects.count(),
            'indices_reajuste': IndiceReajuste.objects.count(),
            'imoveis': Imovel.objects.count(),
            'compradores': Comprador.objects.count(),
            'imobiliarias': Imobiliaria.objects.count(),
            'contabilidades': Contabilidade.objects.count(),
        }

        # Excluir na ordem correta (respeitar FKs)
        Parcela.objects.all().delete()
        Contrato.objects.all().delete()
        IndiceReajuste.objects.all().delete()
        Imovel.objects.all().delete()
        Comprador.objects.all().delete()
        Imobiliaria.objects.all().delete()
        Contabilidade.objects.all().delete()

        return JsonResponse({
            'status': 'success',
            'message': 'Dados excluídos com sucesso!',
            'dados_excluidos': dados_excluidos,
            'dados_restantes': {
                'parcelas': Parcela.objects.count(),
                'contratos': Contrato.objects.count(),
                'indices_reajuste': IndiceReajuste.objects.count(),
                'imoveis': Imovel.objects.count(),
                'compradores': Comprador.objects.count(),
                'imobiliarias': Imobiliaria.objects.count(),
                'contabilidades': Contabilidade.objects.count(),
            }
        })

    except Exception as e:
        import traceback
        logger.exception("Erro ao limpar dados: %s", e)
        return JsonResponse({
            'status': 'error',
            'message': 'Erro ao limpar dados',
            'error': str(e),
            'traceback': traceback.format_exc()
        }, status=500)


# =============================================================================
# CRUD VIEWS - CONTABILIDADE
# =============================================================================
# Escopo (revisão de acesso A5): cada usuário vê só as contabilidades a que
# tem acesso; criar e excluir contabilidade é administração global
# (superusuário — D30); editar os dados de uma contabilidade cabe ao
# superusuário ou ao administrador (perfil ADMIN) com acesso a ela.

def pode_administrar_contabilidade(user, contabilidade) -> bool:
    if usuario_tem_permissao_total(user):
        return True
    return pode_gerenciar_usuarios(user) and usuario_tem_acesso_contabilidade(user, contabilidade)


def _negar(request, motivo):
    from django.core.exceptions import PermissionDenied
    logger.warning('Acesso negado: %s (usuário %s, %s %s)', motivo, request.user.pk,
                   request.method, request.path)
    raise PermissionDenied


class _ContabilidadeGlobalMixin:
    """Criar/excluir contabilidade: só a administração global."""
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not usuario_tem_permissao_total(request.user):
            _negar(request, 'contabilidade (operação global)')
        return super().dispatch(request, *args, **kwargs)


class ContabilidadeListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista as contabilidades ativas a que o usuário tem acesso"""
    model = Contabilidade
    template_name = 'core/contabilidade_list.html'
    context_object_name = 'contabilidades'
    paginate_by = 20

    def get_queryset(self):
        queryset = get_contabilidades_usuario(self.request.user).order_by('nome')

        # Filtro de busca
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(nome__icontains=search) |
                Q(cnpj__icontains=search) |
                Q(responsavel__icontains=search)
            )

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['total_contabilidades'] = get_contabilidades_usuario(user).count()
        context['search'] = self.request.GET.get('search', '')
        context['pode_criar_contabilidade'] = usuario_tem_permissao_total(user)
        for contabilidade in context.get('contabilidades') or []:
            contabilidade.pode_administrar = pode_administrar_contabilidade(user, contabilidade)
        return context


class ContabilidadeCreateView(LoginRequiredMixin, _ContabilidadeGlobalMixin, CreateView):
    """Cria uma nova contabilidade"""
    model = Contabilidade
    form_class = ContabilidadeForm
    template_name = 'core/contabilidade_form.html'
    success_url = reverse_lazy('core:listar_contabilidades')

    def form_valid(self, form):
        messages.success(self.request, f'Contabilidade {form.instance.nome} cadastrada com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        # Monta mensagem de erro detalhada
        erros = []
        for campo, lista_erros in form.errors.items():
            nome_campo = form.fields[campo].label if campo in form.fields else campo
            for erro in lista_erros:
                erros.append(f'{nome_campo}: {erro}')

        if erros:
            messages.error(self.request, f'Erro ao cadastrar: {"; ".join(erros[:3])}')
        else:
            messages.error(self.request, 'Erro ao cadastrar contabilidade. Verifique os dados.')
        return super().form_invalid(form)


class ContabilidadeUpdateView(LoginRequiredMixin, UpdateView):
    """Atualiza uma contabilidade existente"""
    model = Contabilidade
    form_class = ContabilidadeForm
    template_name = 'core/contabilidade_form.html'
    success_url = reverse_lazy('core:listar_contabilidades')

    def get_queryset(self):
        return Contabilidade.objects.filter(ativo=True)

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not pode_administrar_contabilidade(self.request.user, obj):
            _negar(self.request, f'editar contabilidade {obj.pk}')
        return obj

    def form_valid(self, form):
        messages.success(self.request, f'Contabilidade {form.instance.nome} atualizada com sucesso!')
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
            messages.error(self.request, 'Erro ao atualizar contabilidade. Verifique os dados.')
        return super().form_invalid(form)


class ContabilidadeDeleteView(LoginRequiredMixin, _ContabilidadeGlobalMixin, DeleteView):
    """Desativa uma contabilidade (soft delete)"""
    model = Contabilidade
    template_name = 'core/confirmar_exclusao.html'
    success_url = reverse_lazy('core:listar_contabilidades')

    def get_queryset(self):
        return Contabilidade.objects.filter(ativo=True)

    def form_valid(self, form):
        self.object = self.get_object()
        self.object.ativo = False
        self.object.save()
        messages.success(self.request, f'Contabilidade {self.object.nome} removida com sucesso!')
        return redirect(self.success_url)


# =============================================================================
# 3.20 — CONFIGURAÇÕES DA CONTABILIDADE
# =============================================================================

@login_required
def contabilidade_configuracoes(request, pk):
    """
    3.20 — Página de configurações da Contabilidade.

    Consolida em uma única view:
    - Dados cadastrais (editar inline)
    - Imobiliárias vinculadas
    - Usuários com acesso (via AcessoUsuario)
    """
    from .models import AcessoUsuario

    contabilidade = get_object_or_404(Contabilidade, pk=pk, ativo=True)
    if not pode_administrar_contabilidade(request.user, contabilidade):
        _negar(request, f'configurações da contabilidade {pk}')

    if request.method == 'POST':
        form = ContabilidadeForm(request.POST, instance=contabilidade)
        if form.is_valid():
            form.save()
            messages.success(request, 'Configurações da contabilidade atualizadas com sucesso!')
            return redirect('core:contabilidade_configuracoes', pk=pk)
        else:
            messages.error(request, 'Erro ao salvar. Verifique os campos.')
    else:
        form = ContabilidadeForm(instance=contabilidade)

    imobiliarias = contabilidade.imobiliarias.filter(ativo=True).order_by('nome')
    acessos = AcessoUsuario.objects.filter(
        contabilidade=contabilidade
    ).select_related('usuario', 'imobiliaria').order_by('usuario__username')

    # Estatísticas rápidas
    from contratos.models import Contrato, StatusContrato
    total_contratos = Contrato.objects.filter(
        imobiliaria__in=imobiliarias
    ).count()
    total_ativos = Contrato.objects.filter(
        imobiliaria__in=imobiliarias, status=StatusContrato.ATIVO
    ).count()

    context = {
        'contabilidade': contabilidade,
        'form': form,
        'imobiliarias': imobiliarias,
        'acessos': acessos,
        'total_imobiliarias': imobiliarias.count(),
        'total_contratos': total_contratos,
        'total_contratos_ativos': total_ativos,
    }
    return render(request, 'core/contabilidade_configuracoes.html', context)


# =============================================================================
# CRUD VIEWS - COMPRADOR
# =============================================================================

class CompradorListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista todos os compradores ativos"""
    model = Comprador
    template_name = 'core/comprador_list.html'
    context_object_name = 'compradores'
    paginate_by = 20

    def get_queryset(self):
        # D17: só compradores no escopo do usuário (vínculo ou contrato).
        queryset = compradores_visiveis(
            self.request.user, Comprador.objects.filter(ativo=True)
        ).order_by('-criado_em')

        # Filtro de busca
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(nome__icontains=search) |
                Q(cpf__icontains=search) |
                Q(email__icontains=search)
            )

        return queryset

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        from portal_comprador.vinculos import indicadores_compradores
        context = super().get_context_data(**kwargs)
        # D34: indicadores no escopo do usuário (D17); o de vínculos só para
        # quem pode tratá-los (atalho fica aqui, não no menu).
        context['indicadores'] = indicadores_compradores(self.request.user)
        context['total_compradores'] = context['indicadores']['cadastrados']
        context['search'] = self.request.GET.get('search', '')
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Cadastros'),
            bc('Compradores'),
        ]
        return context


def _negar_alteracao_comprador(request, comprador, acao):
    """Grupo C: alteração/exclusão de comprador sem pode_editar/pode_excluir."""
    logger.warning('Comprador: %s negado (usuario=%s comprador=%s)', acao, request.user.pk, comprador.pk)
    msg = ('Você não tem permissão para excluir este comprador.' if acao == 'excluir'
           else 'Você não tem permissão para alterar este comprador.')
    messages.error(request, msg)
    return redirect('core:listar_compradores')


class CompradorCreateView(LoginRequiredMixin, ExigeImobiliariaEditavelMixin, CreateView):
    """Cria um novo comprador (grupo C: só quem pode editar em alguma imobiliária)"""
    url_sem_edicao = 'core:listar_compradores'
    model = Comprador
    form_class = CompradorForm
    template_name = 'core/comprador_form.html'
    success_url = reverse_lazy('core:listar_compradores')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Compradores', 'core:listar_compradores'),
            bc('Novo'),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Comprador {form.instance.nome} cadastrado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao cadastrar comprador. Verifique os dados.')
        return super().form_invalid(form)


class CompradorUpdateView(LoginRequiredMixin, UpdateView):
    """Atualiza um comprador existente"""
    model = Comprador
    form_class = CompradorForm
    template_name = 'core/comprador_form.html'
    success_url = reverse_lazy('core:listar_compradores')

    def get_queryset(self):
        # D17: fora do escopo do usuário → 404.
        return compradores_visiveis(self.request.user, Comprador.objects.filter(ativo=True))

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        from notificacoes.models import Notificacao
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Compradores', 'core:listar_compradores'),
            bc(self.object.nome),
        ]
        # D17 (comprador compartilhado) + D18: o cadastro é visível, mas o
        # histórico só traz as notificações da organização do usuário.
        context['notificacoes_recentes'] = (
            Notificacao.objects
            .visiveis_para(self.request.user)
            .filter(parcela__contrato__comprador=self.object)
            .select_related('parcela')
            .order_by('-data_agendamento')[:10]
        )
        return context

    def post(self, request, *args, **kwargs):
        # Grupo C: alterar exige pode_editar numa imobiliária do comprador.
        obj = self.get_object()
        if not compradores_alteraveis(request.user, Comprador.objects.filter(pk=obj.pk)).exists():
            return _negar_alteracao_comprador(request, obj, 'alterar')
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        messages.success(self.request, f'Comprador {form.instance.nome} atualizado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao atualizar comprador. Verifique os dados.')
        return super().form_invalid(form)


class CompradorDeleteView(LoginRequiredMixin, DeleteView):
    """Desativa um comprador (soft delete)"""
    model = Comprador
    success_url = reverse_lazy('core:listar_compradores')

    def get_queryset(self):
        # D17: fora do escopo do usuário → 404.
        return compradores_visiveis(self.request.user, Comprador.objects.all())

    def form_valid(self, form):
        self.object = self.get_object()
        # Grupo C: desativar exige pode_excluir numa imobiliária do comprador.
        if not compradores_alteraveis(self.request.user, Comprador.objects.filter(pk=self.object.pk),
                                      acao='excluir').exists():
            return _negar_alteracao_comprador(self.request, self.object, 'excluir')
        self.object.ativo = False
        self.object.save()
        messages.success(self.request, f'Comprador {self.object.nome} removido com sucesso!')
        return redirect(self.success_url)


# =============================================================================
# CRUD VIEWS - IMOVEL
# =============================================================================

def _imoveis_do_usuario(user):
    """HU-22: imóveis ativos no escopo do usuário — todos para o superusuário,
    senão só os das imobiliárias a que ele tem acesso."""
    qs = Imovel.objects.filter(ativo=True)
    if not usuario_tem_permissao_total(user):
        qs = qs.filter(imobiliaria__in=get_imobiliarias_usuario(user))
    return qs


def _limitar_imobiliarias_form_imovel(form, user):
    """HU-22: no cadastro/edição de imóvel, o campo imobiliária só oferece (e só
    aceita) as imobiliárias do usuário — escolha fora do escopo vira erro do campo."""
    if not usuario_tem_permissao_total(user) and 'imobiliaria' in form.fields:
        # Grupo C: só imobiliárias em que o usuário pode editar.
        from core.models import get_imobiliarias_editaveis
        form.fields['imobiliaria'].queryset = get_imobiliarias_editaveis(user)
    return form


def _negar_imovel(request, imovel, acao):
    """Grupo C: alterar imóvel exige pode_editar; desativar exige pode_excluir."""
    logger.warning('Imóvel: %s negado (usuario=%s imovel=%s)', acao, request.user.pk, imovel.pk)
    messages.error(request, 'Você não tem permissão para excluir este imóvel.' if acao == 'excluir'
                   else 'Você não tem permissão para alterar este imóvel.')
    return redirect('core:listar_imoveis')


class ImovelListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista e mapa dos imóveis ativos do escopo do usuário (HU-22).

    Revisão de UX: os filtros (busca, imobiliária, loteamento, situação, quadra,
    lote, área, preço e localização) são aplicados no servidor sobre a mesma
    consulta para a lista e para o mapa; ficam na URL junto com a visão aberta
    (`visao=lista|mapa`), então trocar de visão ou de página não os perde.
    """
    model = Imovel
    template_name = 'core/imovel_list.html'
    context_object_name = 'imoveis'
    paginate_by = 20

    def get_filtro_form(self):
        if not hasattr(self, '_filtro_form'):
            escopo = _imoveis_do_usuario(self.request.user)
            loteamentos = list(
                escopo.exclude(loteamento='').exclude(loteamento__isnull=True)
                .values_list('loteamento', flat=True)
                .distinct().order_by('loteamento')
            )
            self._loteamentos = loteamentos
            self._filtro_form = ImovelFiltroForm(
                self.request.GET,
                imobiliarias=get_imobiliarias_usuario(self.request.user),
                loteamentos=loteamentos,
            )
        return self._filtro_form

    def get_filtrados(self):
        """Mesma consulta para lista e mapa: escopo do usuário + filtros."""
        if not hasattr(self, '_filtrados'):
            self._filtrados = self.get_filtro_form().filtrar(
                _imoveis_do_usuario(self.request.user))
        return self._filtrados

    def get_queryset(self):
        return (self.get_filtrados().select_related('imobiliaria')
                .prefetch_related('contratos').order_by('loteamento', 'ordem_lote', 'identificacao', 'pk'))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = self.get_filtro_form()
        filtrados = self.get_filtrados()
        com_coord = Q(latitude__isnull=False, longitude__isnull=False)
        _agg = filtrados.aggregate(
            total=Count('id'),
            disponiveis=Count('id', filter=Q(disponivel=True)),
            com_coordenadas=Count('id', filter=com_coord),
        )
        context['total_imoveis'] = _agg['total']
        context['imoveis_disponiveis'] = _agg['disponiveis']
        context['imoveis_vendidos'] = _agg['total'] - _agg['disponiveis']
        context['imoveis_sem_coordenadas'] = _agg['total'] - _agg['com_coordenadas']

        # Mesmos imóveis filtrados que têm coordenadas — passados ao mapa (não paginado)
        todos_mapa = list(
            filtrados.filter(com_coord)
            .select_related('imobiliaria').prefetch_related('vertices')
            .order_by('loteamento', 'ordem_lote', 'identificacao', 'pk')
        )
        context['todos_imoveis_mapa'] = todos_mapa
        context['imoveis_com_coordenadas'] = len(todos_mapa)
        # D28: os mesmos dados servem à carga inicial (json_script) e à
        # atualização sem recarregar a página (formato=json).
        # Grupo C: editar/excluir só aparecem onde o usuário tem pode_editar/pode_excluir.
        editaveis, excluiveis = _imob_ids_escrita(self.request.user)
        context['imob_editaveis'] = editaveis
        context['imob_excluiveis'] = excluiveis
        context['imoveis_mapa_dados'] = [_imovel_para_mapa(im, editaveis) for im in todos_mapa]

        # M-13: dados de polígonos serializados para o mapa
        poligonos = {}
        for im in todos_mapa:
            verts = [
                {'lat': float(v.latitude), 'lng': float(v.longitude)}
                for v in im.vertices.all()
            ]
            if verts:
                poligonos[im.pk] = verts
        context['poligonos_json'] = json.dumps(poligonos)

        context['loteamentos'] = self._loteamentos

        lot_sel = form.cleaned_data.get('loteamento')
        context['filtro_form'] = form
        context['filtros_ativos'] = form.filtros_ativos()
        context['loteamento_selecionado'] = lot_sel
        context['imobiliarias'] = get_imobiliarias_usuario(self.request.user)
        context['search'] = form.cleaned_data.get('search', '')
        context['visao'] = 'mapa' if self.request.GET.get('visao') == 'mapa' else 'lista'

        # Mesmos filtros, sem página e sem visão: base para os links entre visões.
        params = self.request.GET.copy()
        for chave in ('page', 'visao', 'formato'):
            params.pop(chave, None)
        context['filtros_query'] = params.urlencode()
        sem_coord = params.copy()
        sem_coord['localizacao'] = 'sem'
        context['sem_coordenadas_query'] = sem_coord.urlencode()

        from core.breadcrumbs import bc, bc_dashboard
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Cadastros'),
            bc('Imóveis'),
        ]
        # M-14 / HU-22: overlays de planta baixa por loteamento, só das
        # imobiliárias do usuário.
        context['overlays_json'] = json.dumps(
            _overlays_por_loteamento(self.request, context['loteamentos']))
        return context

    def render_to_response(self, context, **response_kwargs):
        # D28: `formato=json` devolve só os dados dos filtros (lista, resumo e
        # mapa) para a página se atualizar sem recarregar — mantendo a posição
        # e o zoom do mapa. A consulta é a mesma (escopo do usuário + filtros).
        if self.request.GET.get('formato') == 'json':
            return JsonResponse(self._dados_json(context))
        return super().render_to_response(context, **response_kwargs)

    def _dados_json(self, context):
        from django.template.loader import render_to_string
        form = context['filtro_form']
        visao = context['visao']
        query = context['filtros_query']

        def _html(nome):
            return render_to_string(f'core/{nome}.html', context, request=self.request)

        return {
            'ok': not form.errors,
            'erros': {campo: [str(m) for m in msgs] for campo, msgs in form.errors.items()},
            'total': context['total_imoveis'],
            'disponiveis': context['imoveis_disponiveis'],
            'vendidos': context['imoveis_vendidos'],
            'com_coordenadas': context['imoveis_com_coordenadas'],
            'sem_coordenadas': context['imoveis_sem_coordenadas'],
            'filtros_ativos': context['filtros_ativos'],
            'loteamento_selecionado': context['loteamento_selecionado'] or '',
            'url': '?' + (f'{query}&' if query else '') + f'visao={visao}' + (
                f'&page={page.number}' if (page := context.get('page_obj')) and page.number > 1 else ''),
            'imoveis': context['imoveis_mapa_dados'],
            'poligonos': json.loads(context['poligonos_json']),
            'html_resumo': _html('_imoveis_resumo'),
            'html_lista': _html('_imoveis_lista'),
            'html_avisos_mapa': _html('_imoveis_mapa_avisos'),
        }


def _imob_ids_escrita(user):
    """Grupo C: (ids com pode_editar, ids com pode_excluir); (None, None) = sem restrição."""
    if usuario_tem_permissao_total(user):
        return None, None
    acessos = AcessoUsuario.objects.filter(usuario=user, ativo=True)
    return (set(acessos.filter(pode_editar=True).values_list('imobiliaria_id', flat=True)),
            set(acessos.filter(pode_excluir=True).values_list('imobiliaria_id', flat=True)))


def _imovel_para_mapa(im, editaveis=None):
    """Dados de um imóvel para o marcador do mapa (HU-22/D28). `editaveis`:
    ids das imobiliárias em que o usuário edita (None = todas); fora delas o
    marcador leva `podeEditar: False` e o botão aparece desativado."""
    return {
        'id': im.pk,
        'lat': float(im.latitude),
        'lng': float(im.longitude),
        'nome': im.descricao_lote or '',
        'loteamento': im.loteamento or '',
        'tipo': im.get_tipo_display(),
        'area': format(im.area, 'f') if im.area is not None else '',
        'valor': format(im.valor, 'f') if im.valor is not None else '0',
        'disponivel': bool(im.disponivel),
        'cidade': im.cidade or '',
        'estado': im.estado or '',
        # Somente leitura: o botão aparece desativado (decisão de 30/12/2026);
        # a edição continua recusada pela ImovelUpdateView.
        'editUrl': reverse('core:editar_imovel', args=[im.pk]),
        'podeEditar': editaveis is None or im.imobiliaria_id in editaveis,
        'poligonoUrl': reverse('core:api_poligono_imovel', args=[im.pk]),
    }


class ImovelCreateView(LoginRequiredMixin, ExigeImobiliariaEditavelMixin, CreateView):
    """Cria um novo imóvel (grupo C: só quem pode editar em alguma imobiliária)"""
    url_sem_edicao = 'core:listar_imoveis'
    model = Imovel
    form_class = ImovelForm
    template_name = 'core/imovel_form.html'
    success_url = reverse_lazy('core:listar_imoveis')

    def get_form(self, form_class=None):
        return _limitar_imobiliarias_form_imovel(super().get_form(form_class), self.request.user)

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Imóveis', 'core:listar_imoveis'),
            bc('Novo'),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Imóvel {form.instance.identificacao} cadastrado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao cadastrar imóvel. Verifique os dados.')
        return super().form_invalid(form)


class ImovelUpdateView(LoginRequiredMixin, UpdateView):
    """Atualiza um imóvel existente"""
    model = Imovel
    form_class = ImovelForm
    template_name = 'core/imovel_form.html'
    success_url = reverse_lazy('core:listar_imoveis')

    def get_queryset(self):
        # HU-22: imóvel de outra imobiliária → 404.
        return _imoveis_do_usuario(self.request.user)

    def get_form(self, form_class=None):
        return _limitar_imobiliarias_form_imovel(super().get_form(form_class), self.request.user)

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        if not usuario_pode_editar(request.user, obj.imobiliaria):
            return _negar_imovel(request, obj, 'alterar')
        return super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Imóveis', 'core:listar_imoveis'),
            bc(self.object.identificacao or f'#{self.object.pk}'),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Imóvel {form.instance.identificacao} atualizado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao atualizar imóvel. Verifique os dados.')
        return super().form_invalid(form)


class ImovelDeleteView(LoginRequiredMixin, DeleteView):
    """Desativa um imóvel (soft delete)"""
    model = Imovel
    success_url = reverse_lazy('core:listar_imoveis')

    def get_queryset(self):
        # HU-22: imóvel de outra imobiliária → 404, nunca desativa.
        return _imoveis_do_usuario(self.request.user)

    def form_valid(self, form):
        self.object = self.get_object()
        if not usuario_pode_excluir(self.request.user, self.object.imobiliaria):
            return _negar_imovel(self.request, self.object, 'excluir')
        self.object.ativo = False
        self.object.save()
        messages.success(self.request, f'Imóvel {self.object.identificacao} removido com sucesso!')
        return redirect(self.success_url)


# =============================================================================
# LOTEAMENTO DEDICATED PAGE — M-11 / M-12
# =============================================================================

def _overlays_ordenados(user):
    """HU-22: plantas ativas no escopo do usuário; as ligadas a uma imobiliária
    vêm antes das sem vínculo (legado), e a mais recente primeiro."""
    from django.db.models import F
    from core.models import overlays_visiveis
    return overlays_visiveis(user, LoteamentoOverlay.objects.filter(ativo=True)).order_by(
        F('imobiliaria_id').asc(nulls_last=True), '-atualizado_em', '-pk')


def _overlay_do_loteamento(user, nome, imobiliaria_ids=None):
    """Planta do loteamento `nome` visível ao usuário. `imobiliaria_ids`
    restringe às imobiliárias indicadas (sem vínculo continua só para staff)."""
    qs = _overlays_ordenados(user).filter(nome_loteamento__iexact=nome)
    if imobiliaria_ids is not None:
        qs = qs.filter(Q(imobiliaria_id__in=imobiliaria_ids) | Q(imobiliaria__isnull=True))
    return qs.first()


def _overlays_por_loteamento(request, nomes):
    """Mapa nome → {url, bounds, opacidade} das plantas visíveis ao usuário."""
    overlays = {}
    for ov in _overlays_ordenados(request.user).filter(nome_loteamento__in=list(nomes)):
        overlays.setdefault(ov.nome_loteamento, {
            'url': request.build_absolute_uri(ov.imagem.url),
            'bounds': ov.bounds(),
            'opacidade': ov.opacidade,
        })
    return overlays


@login_required
def loteamento_detalhe(request, nome):
    """
    Página dedicada de um loteamento/empreendimento.
    M-11: mapa e lista de lotes.
    M-12: estatísticas (total, disponíveis %, valor médio).
    """
    from django.db.models import Avg, Min, Max
    import urllib.parse

    # Resolve nome (URL pode ter + ou %20 para espaços)
    nome = urllib.parse.unquote(nome)

    imoveis = (
        _imoveis_do_usuario(request.user).filter(loteamento__iexact=nome)
        .select_related('imobiliaria')
        .prefetch_related('contratos')
        .order_by('ordem_lote', 'identificacao', 'pk')
    )

    if not imoveis.exists():
        messages.error(request, f'Loteamento "{nome}" não encontrado.')
        return redirect('core:listar_imoveis')

    total = imoveis.count()
    disponiveis = imoveis.filter(disponivel=True).count()
    vendidos = total - disponiveis
    pct_disponivel = round(disponiveis / total * 100) if total else 0
    pct_vendido = 100 - pct_disponivel

    stats_valor = imoveis.filter(valor__isnull=False).aggregate(
        media=Avg('valor'),
        minimo=Min('valor'),
        maximo=Max('valor'),
    )

    # Filtro de disponibilidade — HU-22 (revisão de UX): vale para a lista E
    # para o mapa (antes o mapa mostrava todos os lotes com a lista filtrada).
    filtro_disp = request.GET.get('disponivel', '')
    lista_imoveis = imoveis
    if filtro_disp == 'true':
        lista_imoveis = imoveis.filter(disponivel=True)
    elif filtro_disp == 'false':
        lista_imoveis = imoveis.filter(disponivel=False)
    else:
        filtro_disp = ''

    imoveis_mapa = lista_imoveis.filter(
        latitude__isnull=False,
        longitude__isnull=False,
    )
    total_filtrado = lista_imoveis.count()
    sem_coordenadas = total_filtrado - imoveis_mapa.count()

    import json as _json
    overlay_obj = _overlay_do_loteamento(
        request.user, nome, imobiliaria_ids=imoveis.values('imobiliaria_id'))
    overlay_data = None
    if overlay_obj:
        overlay_data = _json.dumps({
            'url': request.build_absolute_uri(overlay_obj.imagem.url),
            'bounds': overlay_obj.bounds(),
            'opacidade': overlay_obj.opacidade,
        })

    context = {
        'nome_loteamento': nome,
        'imoveis': lista_imoveis,
        'imoveis_mapa': imoveis_mapa,
        'total': total,
        'disponiveis': disponiveis,
        'vendidos': vendidos,
        'pct_disponivel': pct_disponivel,
        'pct_vendido': pct_vendido,
        'valor_medio': stats_valor['media'],
        'valor_minimo': stats_valor['minimo'],
        'valor_maximo': stats_valor['maximo'],
        'filtro_disp': filtro_disp,
        'total_filtrado': total_filtrado,
        'sem_coordenadas': sem_coordenadas,
        'overlay_json': overlay_data,
    }
    return render(request, 'core/loteamento_detalhe.html', context)


# =============================================================================
# CRUD VIEWS - IMOBILIARIA
# =============================================================================

class ImobiliariaListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista todas as imobiliárias ativas"""
    model = Imobiliaria
    template_name = 'core/imobiliaria_list.html'
    context_object_name = 'imobiliarias'
    paginate_by = 20

    def get_queryset(self):
        # Só as imobiliárias do usuário (AcessoUsuario); superusuário vê todas (D30).
        queryset = (Imobiliaria.objects.filter(pk__in=get_imobiliarias_usuario(self.request.user).values('pk'))
                    .select_related('contabilidade').prefetch_related('contas_bancarias')
                    .order_by('-criado_em'))

        # Filtro de busca
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(nome__icontains=search) |
                Q(razao_social__icontains=search) |
                Q(cnpj__icontains=search)
            )

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total_imobiliarias'] = get_imobiliarias_usuario(self.request.user).count()
        context['search'] = self.request.GET.get('search', '')

        # Adicionar conta principal — usa o cache do prefetch_related (sem N+1)
        imobiliarias = context.get('imobiliarias', [])
        # Botões conforme o acesso (o servidor também verifica): uma consulta só.
        user = self.request.user
        total = usuario_tem_permissao_total(user)
        perms = {}
        if not total:  # mais de um acesso à mesma imobiliária: vale o que permitir
            for a in AcessoUsuario.objects.filter(
                    usuario=user, ativo=True,
                    imobiliaria_id__in=[i.pk for i in imobiliarias]).values(
                    'imobiliaria_id', 'pode_editar', 'pode_excluir'):
                p = perms.setdefault(a['imobiliaria_id'], {'pode_editar': False, 'pode_excluir': False})
                p['pode_editar'] |= a['pode_editar']
                p['pode_excluir'] |= a['pode_excluir']
        for imobiliaria in imobiliarias:
            imobiliaria.conta_principal = next(
                (c for c in imobiliaria.contas_bancarias.all() if c.principal and c.ativo),
                None
            )
            p = perms.get(imobiliaria.pk, {})
            imobiliaria.pode_editar = total or bool(p.get('pode_editar'))
            imobiliaria.pode_excluir = total or bool(p.get('pode_excluir'))

        from core.breadcrumbs import bc, bc_dashboard
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Cadastros'),
            bc('Imobiliárias'),
        ]
        return context


class ImobiliariaAcessoMixin:
    """
    Acesso às telas de imobiliária pelo AcessoUsuario (superusuário: total — D30).
      • `acesso_leitura`: regra para abrir (GET); `acesso_escrita`: para enviar (POST).
      • O campo Contabilidade só lista as contabilidades do usuário.
    """
    acesso_leitura = 'ver'
    acesso_escrita = 'editar'

    def _pode(self, acao, imob):
        from .models import usuario_pode_editar, usuario_pode_excluir
        regra = {'ver': usuario_tem_acesso_imobiliaria, 'editar': usuario_pode_editar,
                 'excluir': usuario_pode_excluir}[acao]
        return regra(self.request.user, imob)

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        acao = self.acesso_escrita if self.request.method == 'POST' else self.acesso_leitura
        if not self._pode(acao, obj):
            logger.warning('Acesso negado à imobiliária id=%s: usuario id=%s, acao=%s',
                           obj.pk, self.request.user.pk, acao)
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        return obj

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        campo = form.fields.get('contabilidade')
        if campo is not None:
            qs = get_contabilidades_usuario(self.request.user)
            atual = getattr(getattr(self, 'object', None), 'contabilidade_id', None)
            if atual:  # a contabilidade atual da imobiliária continua na lista
                qs = Contabilidade.objects.filter(Q(pk__in=qs.values('pk')) | Q(pk=atual))
            campo.queryset = qs.order_by('nome')
        return form


class ImobiliariaCreateView(LoginRequiredMixin, ImobiliariaAcessoMixin, CreateView):
    """Cria uma nova imobiliária (numa contabilidade do usuário)."""
    model = Imobiliaria
    form_class = ImobiliariaForm
    template_name = 'core/imobiliaria_form.html'
    success_url = reverse_lazy('core:listar_imobiliarias')

    def get_initial(self):
        # UX34: "Nova imobiliária" a partir de uma contabilidade já vem com ela
        # escolhida. A lista do campo continua limitada ao escopo do usuário:
        # um id fora dela simplesmente não fica selecionado.
        initial = super().get_initial()
        cid = (self.request.GET.get('contabilidade') or '').strip()
        if cid.isdigit():
            initial['contabilidade'] = int(cid)
        return initial

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Imobiliárias', 'core:listar_imobiliarias'),
            bc('Nova'),
        ]
        return context

    def form_valid(self, form):
        super().form_valid(form)

        # Criar acesso automático para o usuário que criou (se não for admin/superuser)
        user = self.request.user
        if not usuario_tem_permissao_total(user):
            AcessoUsuario.objects.get_or_create(
                usuario=user,
                contabilidade=self.object.contabilidade,
                imobiliaria=self.object,
                defaults={
                    'pode_editar': True,
                    'pode_excluir': False
                }
            )

        messages.success(self.request, f'Imobiliária {form.instance.nome} cadastrada com sucesso!')

        # Processar contas bancárias do JSON (se houver)
        contas_json = self.request.POST.get('contas_bancarias_json', '')
        if contas_json:
            import json
            try:
                contas = json.loads(contas_json)
                novas_contas = []
                for conta_data in contas:
                    agencia = conta_data.get('agencia', '')
                    agencia_dv = conta_data.get('agencia_dv', '')
                    agencia_completa = f"{agencia}-{agencia_dv}" if agencia and agencia_dv else agencia

                    conta = conta_data.get('conta', '')
                    conta_dv = conta_data.get('conta_dv', '')
                    conta_completa = f"{conta}-{conta_dv}" if conta and conta_dv else conta

                    _prov, _erro_modo = _provider_do_pedido(conta_data, conta_data.get('banco', ''))
                    from core.models import provider_online_do_banco as _online_do_banco
                    if _erro_modo or (_prov != ProviderBoleto.PYCOBRANCA
                                      and _prov != _online_do_banco(conta_data.get('banco', ''))):
                        # Banco sem cobrança on-line (ou de outro provedor): Off-line.
                        _prov = ProviderBoleto.PYCOBRANCA
                    _tenant = (conta_data.get('tenant_id') or '').strip()
                    if _prov != ProviderBoleto.PYCOBRANCA and not _tenant:
                        _tenant = f'imob{self.object.id}-{_prov}'
                    # bulk_create pula save(): sanear métodos aqui.
                    from core.models import sanitizar_metodos_conta, metodos_default_provider
                    _metodos = sanitizar_metodos_conta(_prov, conta_data.get('metodos'))
                    if not _metodos:
                        _metodos = metodos_default_provider(_prov)
                    _banco = conta_data.get('banco', '')
                    # D01: Sicredi sem série válida (ou com a 1, da cooperativa) → 2.
                    _byte_idt = (conta_data.get('byte_idt') or '').strip()
                    if _banco == SICREDI and (not _byte_idt or _erro_byte_idt(_banco, _byte_idt)):
                        _byte_idt = '2'
                    # D02: Caixa → emissão 4 (beneficiário).
                    _emissao = (conta_data.get('emissao') or '').strip()
                    if _banco == CAIXA and not _emissao:
                        _emissao = EMISSAO_CAIXA_BENEFICIARIO
                    _conta = ContaBancaria(
                        imobiliaria=self.object,
                        banco=conta_data.get('banco', ''),
                        descricao=conta_data.get('descricao', ''),
                        provider=_prov,
                        modo_cobranca='offline' if _prov == ProviderBoleto.PYCOBRANCA else 'online',
                        tenant_id=_tenant if _prov != ProviderBoleto.PYCOBRANCA else '',
                        account_config=conta_data.get('account_config'),
                        metodos_habilitados=_metodos,
                        modelo_boleto=conta_data.get('modelo_boleto') or 'simples',
                        pix_na_tela=bool(conta_data.get('pix_na_tela')),
                        pix_no_link=bool(conta_data.get('pix_no_link')),
                        card_max_parcelas=int(conta_data.get('card_max_parcelas') or 0),
                        card_juros_por=conta_data.get('card_juros_por') or '',
                        card_valor_minimo=conta_data.get('card_valor_minimo') or 0,
                        agencia=agencia_completa,
                        conta=conta_completa,
                        convenio=conta_data.get('convenio', ''),
                        carteira=conta_data.get('carteira', ''),
                        posto=(conta_data.get('posto') or '').strip(),
                        byte_idt=_byte_idt,
                        emissao=_emissao,
                        codigo_beneficiario=(conta_data.get('codigo_beneficiario') or '').strip(),
                        principal=conta_data.get('principal', False),
                    )
                    _cred = conta_data.get('credenciais')
                    if isinstance(_cred, dict) and any((v or '').strip() for v in _cred.values()):
                        _conta.credenciais = {k: v for k, v in _cred.items() if (v or '').strip()}
                    novas_contas.append(_conta)
                if novas_contas:
                    ContaBancaria.objects.bulk_create(novas_contas)
            except (json.JSONDecodeError, Exception) as e:
                logger.exception("Erro ao salvar contas bancárias na criação da imobiliária: %s", e)
                messages.warning(self.request, f'Imobiliária criada, mas houve erro ao salvar contas bancárias: {e}')

        return redirect(self.success_url)

    def form_invalid(self, form):
        # Monta mensagem de erro detalhada
        erros = []
        for campo, lista_erros in form.errors.items():
            nome_campo = form.fields[campo].label if campo in form.fields else campo
            for erro in lista_erros:
                erros.append(f'{nome_campo}: {erro}')

        if erros:
            messages.error(self.request, f'Erro ao cadastrar: {"; ".join(erros[:3])}')
        else:
            messages.error(self.request, 'Erro ao cadastrar imobiliária. Verifique os dados.')
        return super().form_invalid(form)


class ImobiliariaUpdateView(LoginRequiredMixin, ImobiliariaAcessoMixin, UpdateView):
    """Atualiza uma imobiliária: abrir exige acesso; salvar exige pode_editar."""
    model = Imobiliaria
    form_class = ImobiliariaForm
    template_name = 'core/imobiliaria_form.html'
    success_url = reverse_lazy('core:listar_imobiliarias')

    def get_queryset(self):
        return Imobiliaria.objects.filter(ativo=True)

    def get_context_data(self, **kwargs):
        from core.breadcrumbs import bc, bc_dashboard
        context = super().get_context_data(**kwargs)
        context['somente_leitura'] = not self._pode('editar', self.object)
        context['breadcrumb'] = [
            bc_dashboard(),
            bc('Imobiliárias', 'core:listar_imobiliarias'),
            bc(self.object.nome),
        ]
        return context

    def form_valid(self, form):
        messages.success(self.request, f'Imobiliária {form.instance.nome} atualizada com sucesso!')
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
            messages.error(self.request, 'Erro ao atualizar imobiliária. Verifique os dados.')
        return super().form_invalid(form)


class ImobiliariaDeleteView(LoginRequiredMixin, ImobiliariaAcessoMixin, DeleteView):
    """Desativa uma imobiliária (soft delete) — exige pode_excluir."""
    model = Imobiliaria
    success_url = reverse_lazy('core:listar_imobiliarias')
    acesso_leitura = 'excluir'
    acesso_escrita = 'excluir'

    def get_queryset(self):
        return Imobiliaria.objects.filter(ativo=True)

    def form_valid(self, form):
        self.object = self.get_object()
        self.object.ativo = False
        self.object.save()
        messages.success(self.request, f'Imobiliária {self.object.nome} removida com sucesso!')
        return redirect(self.success_url)


# =============================================================================
# API VIEWS - CONTA BANCÁRIA (para AJAX)
# =============================================================================

@login_required
@require_http_methods(["GET"])
def api_listar_contas_bancarias(request, imobiliaria_id):
    """Lista todas as contas bancárias de uma imobiliária"""
    imobiliaria = get_object_or_404(Imobiliaria, pk=imobiliaria_id, ativo=True)
    erro = _erro_acesso_contas(request, imobiliaria, 'ver')
    if erro:
        return erro
    try:
        contas = imobiliaria.contas_bancarias.filter(ativo=True).order_by('-principal', 'banco')

        data = []
        for conta in contas:
            data.append({
                'id': conta.id,
                'banco': conta.banco,
                'banco_nome': conta.get_banco_display(),
                'provider': conta.provider,
                'modo': conta.modo_cobranca,
                'metodos': conta.metodos_habilitados or [],
                'meios': _meios_da_conta(conta),
                'descricao': conta.descricao,
                'agencia': conta.agencia,
                'conta': conta.conta,
                'convenio': conta.convenio,
                'carteira': conta.carteira,
                'tipo_pix': conta.tipo_pix,
                'chave_pix': conta.chave_pix,
                'principal': conta.principal,
                'cobranca_registrada': conta.cobranca_registrada,
                'revisao_pendente': conta.revisao_pendente,
            })

        return JsonResponse({'status': 'success', 'contas': data})

    except Exception as e:
        logger.exception("Erro ao listar contas bancarias imobiliaria_id=%s: %s", imobiliaria_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(["GET"])
def api_obter_conta_bancaria(request, conta_id):
    """Obtém os dados de uma conta bancária específica"""
    conta, erro = _conta_do_usuario(request, conta_id, 'ver')
    if erro:
        return erro
    try:
        data = {
            'id': conta.id,
            'imobiliaria_id': conta.imobiliaria_id,
            'banco': conta.banco,
            'banco_nome': conta.get_banco_display(),
            'descricao': conta.descricao,
            'provider': conta.provider,
            'modo_cobranca': conta.modo_cobranca,
            'tenant_id': conta.tenant_id,
            'account_config': conta.account_config,
            'metodos': conta.metodos_habilitados or [],
            'modelo_boleto': conta.modelo_boleto,
            'pix_na_tela': conta.pix_na_tela,
            'pix_no_link': conta.pix_no_link,
            'card_max_parcelas': conta.card_max_parcelas,
            'card_juros_por': conta.card_juros_por,
            'card_valor_minimo': str(conta.card_valor_minimo),
            # Segredos nunca voltam ao cliente — só a indicação de que existem.
            'tem_credenciais': bool(conta.credenciais_cifradas),
            'tem_bapi_token': bool(conta.bapi_token_cifrado),
            'boleto_api_ambiente': conta.boleto_api_ambiente,
            'bapi_token_criado_em': (conta.bapi_token_criado_em.isoformat()
                                     if conta.bapi_token_criado_em else None),
            'tem_evento_secret': bool(conta.evento_secret_cifrado),
            'eventos_inscritos_em': (conta.eventos_inscritos_em.isoformat()
                                     if conta.eventos_inscritos_em else None),
            'agencia': conta.agencia,
            'conta': conta.conta,
            'convenio': conta.convenio,
            'carteira': conta.carteira,
            'nosso_numero_atual': conta.nosso_numero_atual,
            'modalidade': conta.modalidade,
            'posto': conta.posto,
            'byte_idt': conta.byte_idt,
            'emissao': conta.emissao,
            'codigo_beneficiario': conta.codigo_beneficiario,
            'tipo_pix': conta.tipo_pix,
            'chave_pix': conta.chave_pix,
            'principal': conta.principal,
            'cobranca_registrada': conta.cobranca_registrada,
            'prazo_baixa': conta.prazo_baixa,
            'prazo_protesto': conta.prazo_protesto,
            'layout_cnab': conta.layout_cnab,
            'numero_remessa_cnab_atual': conta.numero_remessa_cnab_atual,
            # D03: só banco/provedor/modo anteriores (sem segredos).
            'revisao_pendente': conta.revisao_pendente,
            'revisao_motivo': conta.revisao_motivo,
            'revisao_dados_anteriores': _dados_anteriores_legiveis(conta),
            'pode_conferir': _pode_conferir_conta(request.user),
        }

        return JsonResponse({'status': 'success', 'conta': data})

    except Exception as e:
        logger.exception("Erro ao obter conta bancaria conta_id=%s: %s", conta_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def _meios_da_conta(conta) -> list:
    """Resumo dos meios de pagamento da conta p/ badges na grade: boleto/pix/cartao."""
    m = set(conta.metodos_habilitados or [])
    meios = []
    if 'boleto' in m or 'bolepix' in m:
        meios.append('boleto')
    if 'bolepix' in m or getattr(conta, 'pix_na_tela', False) or getattr(conta, 'pix_no_link', False):
        meios.append('pix')
    if 'checkout' in m:
        meios.append('cartao')
    return meios


def _derivar_account_config(provider, account_config, conta):
    """Para o Sicoob, a conta corrente (numeroContaCorrente) é o próprio campo
    "conta" da conta bancária — não se repete no formulário. Preenche o
    account_config a partir dela quando ausente, mantendo o resto intacto."""
    if provider == 'sicoob' and isinstance(account_config, dict):
        cc = (conta or '').strip()
        if cc and not (account_config.get('numeroContaCorrente') or '').strip():
            return {**account_config, 'numeroContaCorrente': cc}
    return account_config


def _pode_conferir_conta(user):
    """
    D03: a conferência de conta em revisão é administrativa — superusuário ou
    perfil ADMIN (D30: staff sozinho não basta). O acesso à imobiliária da
    conta é verificado antes, por _conta_do_usuario.
    """
    from .models import pode_gerenciar_usuarios
    return pode_gerenciar_usuarios(user)


_MSG_SEM_ACESSO_CONTA = {
    'ver': 'Sem acesso às contas bancárias desta imobiliária.',
    'editar': 'Sem permissão para editar as contas bancárias desta imobiliária.',
    'excluir': 'Sem permissão para excluir contas bancárias desta imobiliária.',
}


def _erro_acesso_contas(request, imobiliaria, acao='ver'):
    """
    Contas bancárias seguem o acesso do usuário à imobiliária (AcessoUsuario):
    ver = acesso ativo; editar/excluir = pode_editar/pode_excluir. Superusuário
    sempre pode (D30). Devolve um JsonResponse 403, ou None se pode.
    """
    from .models import usuario_pode_editar, usuario_pode_excluir, usuario_tem_acesso_imobiliaria
    regra = {'ver': usuario_tem_acesso_imobiliaria, 'editar': usuario_pode_editar,
             'excluir': usuario_pode_excluir}[acao]
    if regra(request.user, imobiliaria):
        return None
    logger.warning('Acesso negado a contas bancárias: usuario id=%s, imobiliaria id=%s, acao=%s',
                   request.user.pk, imobiliaria.pk, acao)
    return JsonResponse({'status': 'error', 'message': _MSG_SEM_ACESSO_CONTA[acao]}, status=403)


def _conta_do_usuario(request, conta_id, acao='ver'):
    """Conta ativa (404 se não existir) e o erro de acesso (403) ou None."""
    conta = get_object_or_404(ContaBancaria.objects.select_related('imobiliaria'),
                              pk=conta_id, ativo=True)
    return conta, _erro_acesso_contas(request, conta.imobiliaria, acao)


def _dados_anteriores_legiveis(conta):
    """Valores anteriores à correção automática, com nomes legíveis (D03)."""
    ant = conta.revisao_dados_anteriores or {}
    if not ant:
        return {}
    from financeiro.services import bancos as _b
    from core.conta_revisao import NOME_PROVIDER
    banco = ant.get('banco') or ''
    prov = (ant.get('provider') or '').strip().lower()
    return {
        'banco': banco,
        'banco_nome': _b.nome(banco) or banco,
        'provider': prov,
        'provider_nome': NOME_PROVIDER.get(prov) or ('Off-line' if prov in ('pycobranca', 'brcobranca')
                                                     else (prov or '(vazio)')),
        'modo_cobranca': ant.get('modo_cobranca') or '',
    }


SICREDI = '748'
CAIXA = '104'
EMISSAO_CAIXA_BENEFICIARIO = '4'


def _erro_byte_idt(banco, novo, atual=None):
    """
    D01: Byte IDT do Sicredi = série de geração do Nosso Número (0 a 9).
    O 1 é exclusivo da cooperativa: não pode ser escolhido para emissão própria,
    mas o valor já gravado é preservado.
    """
    novo = (novo or '').strip()
    if banco != SICREDI or not novo:
        return ''
    if len(novo) != 1 or not novo.isdigit():
        return 'O Byte IDT deve ser um dígito de 0 a 9.'
    if novo == '1' and (atual or '').strip() != '1':
        return ('O Byte IDT 1 é de uso exclusivo da cooperativa Sicredi. '
                'Use 2 (padrão) ou outra série do beneficiário.')
    return ''


def _provider_do_pedido(data, banco):
    """
    Provider interno a partir do pedido. O cadastro manda `modo_cobranca`
    ('offline'/'online') e o banco decide qual provedor on-line; `provider`
    ('c6', 'sicoob', …) continua aceito de clientes antigos.
    Retorna (provider, erro).
    """
    from .models import ModoCobranca, provider_online_do_banco
    if 'modo_cobranca' in data:
        if data.get('modo_cobranca') != ModoCobranca.ONLINE:
            return ProviderBoleto.PYCOBRANCA, None
        online = provider_online_do_banco(banco)
        if not online:
            from financeiro.services import bancos as _b
            return None, f'{_b.nome(banco) or "Este banco"} não tem cobrança on-line: use Off-line.'
        return online, None
    # Provider vazio (ou legado 'brcobranca') = pyCobrança, motor offline/CNAB
    return normalizar_provider(data.get('provider')), None


@login_required
@require_http_methods(["POST"])
def api_criar_conta_bancaria(request):
    """Cria uma nova conta bancária"""
    try:
        data = json.loads(request.body)
    except (ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Pedido inválido.'}, status=400)
    _imob_id = str((data or {}).get('imobiliaria_id') or '') if isinstance(data, dict) else ''
    if not _imob_id.isdigit():
        return JsonResponse({'status': 'error', 'message': 'Informe a imobiliária da conta.'},
                            status=400)
    imobiliaria = Imobiliaria.objects.filter(pk=int(_imob_id), ativo=True).first()
    if not imobiliaria:
        return JsonResponse({'status': 'error', 'message': 'Imobiliária não encontrada.'}, status=404)
    erro = _erro_acesso_contas(request, imobiliaria, 'editar')
    if erro:
        return erro
    try:

        # Provedor = Off-line/On-line (modo_cobranca); o provider interno sai do banco.
        provider, _erro_modo = _provider_do_pedido(data, data.get('banco', ''))
        if _erro_modo:
            return JsonResponse({'status': 'error', 'message': _erro_modo,
                                 'erros': {'modo_cobranca': _erro_modo}}, status=400)
        # tenant_id é identificador interno (não é credencial do provedor):
        # gerado automaticamente para C6/Sicoob quando não informado.
        tenant_id = (data.get('tenant_id') or '').strip()
        if provider != ProviderBoleto.PYCOBRANCA and not tenant_id:
            tenant_id = f'imob{imobiliaria.id}-{provider}'

        # Sicoob: a conta corrente é o próprio campo "conta" (não se duplica no form).
        account_config = _derivar_account_config(provider, data.get('account_config'),
                                                  data.get('conta', ''))

        from financeiro.services import bancos as _bancos
        banco = data.get('banco', '')
        layout_cnab = data.get('layout_cnab') or _bancos.layout_padrao(banco)
        erros = _bancos.validar_conta(
            banco, provider=provider, layout_cnab=layout_cnab, agencia=data.get('agencia', ''),
            conta=data.get('conta', ''), carteira=data.get('carteira', ''))
        erro_idt = _erro_byte_idt(banco, data.get('byte_idt', ''))
        if erro_idt:
            erros['byte_idt'] = erro_idt
        if erros:
            return JsonResponse({'status': 'error', 'message': ' '.join(erros.values()),
                                 'erros': erros}, status=400)
        # D02: na Caixa, emissão própria = 4 (beneficiário), preenchido sozinho.
        emissao = (data.get('emissao') or '').strip()
        if banco == CAIXA and not emissao:
            emissao = EMISSAO_CAIXA_BENEFICIARIO

        conta = ContaBancaria.objects.create(
            imobiliaria=imobiliaria,
            banco=banco,
            descricao=data.get('descricao', ''),
            provider=provider,
            modo_cobranca='offline' if provider == ProviderBoleto.PYCOBRANCA else 'online',
            tenant_id=tenant_id,
            boleto_api_ambiente=(data.get('boleto_api_ambiente')
                                 if data.get('boleto_api_ambiente') in AMBIENTES_BOLETO_API
                                 else 'homologacao'),
            account_config=account_config,
            metodos_habilitados=data.get('metodos') or [],
            modelo_boleto=data.get('modelo_boleto') or 'simples',
            pix_na_tela=bool(data.get('pix_na_tela')),
            pix_no_link=bool(data.get('pix_no_link')),
            card_max_parcelas=int(data.get('card_max_parcelas') or 0),
            card_juros_por=data.get('card_juros_por') or '',
            card_valor_minimo=data.get('card_valor_minimo') or 0,
            agencia=data.get('agencia', ''),
            conta=data.get('conta', ''),
            convenio=data.get('convenio', ''),
            carteira=data.get('carteira', ''),
            nosso_numero_atual=data.get('nosso_numero_atual', 0),
            modalidade=data.get('modalidade', ''),
            posto=data.get('posto', ''),
            byte_idt=data.get('byte_idt', ''),
            emissao=emissao,
            codigo_beneficiario=data.get('codigo_beneficiario', ''),
            tipo_pix=data.get('tipo_pix', ''),
            chave_pix=data.get('chave_pix', ''),
            principal=data.get('principal', False),
            cobranca_registrada=data.get('cobranca_registrada', True),
            prazo_baixa=data.get('prazo_baixa', 0),
            prazo_protesto=data.get('prazo_protesto', 0),
            layout_cnab=layout_cnab,
            numero_remessa_cnab_atual=data.get('numero_remessa_cnab_atual', 0),
        )

        # Credenciais do banco (cifradas) — só para C6/Sicoob.
        _cred = data.get('credenciais')
        if isinstance(_cred, dict) and any((v or '').strip() for v in _cred.values()):
            conta.credenciais = {k: v for k, v in _cred.items() if (v or '').strip()}
            conta.save(update_fields=['credenciais_cifradas'])

        return JsonResponse({
            'status': 'success',
            'message': 'Conta bancária criada com sucesso!',
            'conta_id': conta.id
        })

    except Exception as e:
        logger.exception("Erro ao criar conta bancaria: %s", e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(["PUT", "POST"])
def api_atualizar_conta_bancaria(request, conta_id):
    """Atualiza uma conta bancária existente"""
    conta, erro = _conta_do_usuario(request, conta_id, 'editar')
    if erro:
        return erro
    try:
        data = json.loads(request.body)

        conta.banco = data.get('banco', conta.banco)
        conta.descricao = data.get('descricao', conta.descricao)
        # Provedor = Off-line/On-line (modo_cobranca); o provider interno sai do banco.
        conta.provider, _erro_modo = _provider_do_pedido(data, conta.banco)
        if _erro_modo:
            return JsonResponse({'status': 'error', 'message': _erro_modo,
                                 'erros': {'modo_cobranca': _erro_modo}}, status=400)
        conta.modo_cobranca = ('offline' if conta.provider == ProviderBoleto.PYCOBRANCA
                               else 'online')
        # tenant_id interno: gera para C6/Sicoob quando ausente (não é credencial).
        _tenant = (data.get('tenant_id', conta.tenant_id) or '').strip()
        if conta.provider != ProviderBoleto.PYCOBRANCA and not _tenant:
            _tenant = f'imob{conta.imobiliaria_id}-{conta.provider}'
        conta.tenant_id = _tenant if conta.provider != ProviderBoleto.PYCOBRANCA else ''
        if 'account_config' in data:
            # Sicoob: a conta corrente vem do campo "conta" (não se duplica no form).
            _cc = data.get('conta', conta.conta)
            conta.account_config = _derivar_account_config(
                conta.provider, data.get('account_config'), _cc)
        # Credenciais (cifradas): só grava quando enviadas e não-vazias — no
        # edit, deixar em branco preserva as credenciais já cadastradas.
        _cred = data.get('credenciais')
        _trocar_token = False
        if isinstance(_cred, dict) and any((v or '').strip() for v in _cred.values()):
            conta.credenciais = {k: v for k, v in _cred.items() if (v or '').strip()}
            _trocar_token = True
        if data.get('boleto_api_ambiente') in AMBIENTES_BOLETO_API:
            if data['boleto_api_ambiente'] != conta.boleto_api_ambiente:
                _trocar_token = True
            conta.boleto_api_ambiente = data['boleto_api_ambiente']
        if _trocar_token and conta.bapi_token_cifrado:
            # O token vale para as credenciais e o ambiente em que foi
            # cadastrado: mudou um dos dois, o próximo uso recadastra.
            conta.set_bapi_token('')
        conta.agencia = data.get('agencia', conta.agencia)
        conta.conta = data.get('conta', conta.conta)
        conta.convenio = data.get('convenio', conta.convenio)
        conta.carteira = data.get('carteira', conta.carteira)
        conta.nosso_numero_atual = data.get('nosso_numero_atual', conta.nosso_numero_atual)
        conta.modalidade = data.get('modalidade', conta.modalidade)
        conta.posto = data.get('posto', conta.posto)
        if 'byte_idt' in data:
            erro_idt = _erro_byte_idt(conta.banco, data.get('byte_idt'), atual=conta.byte_idt)
            if erro_idt:
                return JsonResponse({'status': 'error', 'message': erro_idt,
                                     'erros': {'byte_idt': erro_idt}}, status=400)
        conta.byte_idt = data.get('byte_idt', conta.byte_idt)
        # D02: valor legado diferente de 4 é preservado (fica para revisão).
        conta.emissao = data.get('emissao', conta.emissao)
        if conta.banco == CAIXA and not (conta.emissao or '').strip():
            conta.emissao = EMISSAO_CAIXA_BENEFICIARIO
        # D03: a conferência (administrativa) libera a emissão da conta.
        if data.get('revisao_conferida') and conta.revisao_pendente:
            if not _pode_conferir_conta(request.user):
                return JsonResponse({'status': 'error', 'message':
                                     'Só um administrador pode concluir a conferência da conta.'},
                                    status=403)
            conta.revisao_pendente = False
            conta.revisao_motivo = ''
            logger.info('Conta bancária id=%s conferida por usuario id=%s (D03).',
                        conta.pk, request.user.pk)
        conta.codigo_beneficiario = data.get('codigo_beneficiario', conta.codigo_beneficiario)
        conta.tipo_pix = data.get('tipo_pix', conta.tipo_pix)
        conta.chave_pix = data.get('chave_pix', conta.chave_pix)
        conta.principal = data.get('principal', conta.principal)
        conta.cobranca_registrada = data.get('cobranca_registrada', conta.cobranca_registrada)
        conta.prazo_baixa = data.get('prazo_baixa', conta.prazo_baixa)
        conta.prazo_protesto = data.get('prazo_protesto', conta.prazo_protesto)
        conta.layout_cnab = data.get('layout_cnab', conta.layout_cnab)
        conta.numero_remessa_cnab_atual = data.get('numero_remessa_cnab_atual', conta.numero_remessa_cnab_atual)
        if 'metodos' in data:
            conta.metodos_habilitados = data.get('metodos') or []
        if 'modelo_boleto' in data:
            conta.modelo_boleto = data.get('modelo_boleto') or 'simples'
        if 'pix_na_tela' in data:
            conta.pix_na_tela = bool(data.get('pix_na_tela'))
        if 'pix_no_link' in data:
            conta.pix_no_link = bool(data.get('pix_no_link'))
        if 'card_max_parcelas' in data:
            conta.card_max_parcelas = int(data.get('card_max_parcelas') or 0)
        if 'card_juros_por' in data:
            conta.card_juros_por = data.get('card_juros_por') or ''
        if 'card_valor_minimo' in data:
            conta.card_valor_minimo = data.get('card_valor_minimo') or 0

        from financeiro.services import bancos as _bancos
        erros = _bancos.validar_conta(
            conta.banco, provider=conta.provider, layout_cnab=conta.layout_cnab,
            agencia=conta.agencia, conta=conta.conta, carteira=conta.carteira)
        # Só valida o que veio no pedido: editar outro campo de uma conta antiga
        # não trava; trocar banco/layout/provedor exige combinação aceita pelo motor.
        _gatilho = {'banco': ('banco', 'provider'), 'provider': ('banco', 'provider'),
                    'layout_cnab': ('banco', 'layout_cnab', 'provider')}
        erros = {k: v for k, v in erros.items()
                 if any(c in data for c in _gatilho.get(k, (k,)))}
        if erros:
            return JsonResponse({'status': 'error', 'message': ' '.join(erros.values()),
                                 'erros': erros}, status=400)
        conta.save()

        return JsonResponse({
            'status': 'success',
            'message': 'Conta bancária atualizada com sucesso!'
        })

    except Exception as e:
        logger.exception("Erro ao atualizar conta bancaria conta_id=%s: %s", conta_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


AMBIENTES_BOLETO_API = ('homologacao', 'producao')


def _conta_registrada_do_usuario(request, conta_id):
    """Conta de cobrança registrada que o usuário pode administrar, ou um erro."""
    # Recadastrar o token e inscrever eventos alteram a conta: exige pode_editar.
    conta, erro = _conta_do_usuario(request, conta_id, 'editar')
    if erro:
        return None, erro
    if conta.provider == ProviderBoleto.PYCOBRANCA or not conta.tenant_id:
        return None, JsonResponse(
            {'status': 'error',
             'message': 'Só contas de cobrança registrada (C6, Sicoob, Inter) usam o serviço.'},
            status=400)
    return conta, None


@login_required
@require_http_methods(["POST"])
def api_conta_boleto_api_recadastrar(request, conta_id):
    """
    Recadastra no Cobrança_API as credenciais guardadas (cifradas) da conta,
    no ambiente escolhido, e troca o token. Nenhum segredo sai da resposta.
    """
    conta, erro = _conta_registrada_do_usuario(request, conta_id)
    if erro:
        return erro
    from financeiro.services.boleto_api_onboarding import onboard_conta
    r = onboard_conta(conta)
    if not r.get('sucesso'):
        return JsonResponse({'status': 'error', 'message': r.get('erro', 'Falha no recadastro.')},
                            status=502)
    rotulo = dict(ContaBancaria._meta.get_field('boleto_api_ambiente').choices).get(
        r.get('ambiente'), r.get('ambiente'))
    return JsonResponse({'status': 'success', 'ambiente': r.get('ambiente'),
                         'message': f'Credenciais recadastradas em {rotulo}. Token trocado.'})


@login_required
@require_http_methods(["POST"])
def api_conta_boleto_api_inscrever_eventos(request, conta_id):
    """
    Inscreve a URL deste sistema para os eventos do tenant da conta, guarda o
    segredo HMAC (cifrado) e devolve o resultado do `ping` de teste.
    """
    conta, erro = _conta_registrada_do_usuario(request, conta_id)
    if erro:
        return erro
    from urllib.parse import quote
    from financeiro.services.boleto_api_onboarding import inscrever_eventos_conta
    from django.conf import settings as _settings
    url = request.build_absolute_uri(reverse('financeiro:webhook_boleto_api'))
    # Atrás do proxy do Render a requisição chega em http; o serviço só
    # entrega eventos em https — fora do DEBUG, o endereço é sempre https.
    if url.startswith('http://') and not _settings.DEBUG:
        url = 'https://' + url[len('http://'):]
    url = f'{url}?tenant={quote(conta.tenant_id)}'
    r = inscrever_eventos_conta(conta, url)
    if not r.get('sucesso'):
        return JsonResponse({'status': 'error', 'message': r.get('erro', 'Falha na inscrição.')},
                            status=502)
    teste = r.get('teste') or {}
    if teste.get('sucesso'):
        msg = 'Eventos inscritos. O teste chegou e a assinatura conferiu.'
    else:
        msg = ('Eventos inscritos, mas o teste não chegou'
               + (f": {teste.get('erro')}" if teste.get('erro') else '.'))
    return JsonResponse({'status': 'success', 'teste_ok': bool(teste.get('sucesso')),
                         'url': url, 'message': msg})


@login_required
@require_http_methods(["DELETE", "POST"])
def api_excluir_conta_bancaria(request, conta_id):
    """Exclui (soft delete) uma conta bancária"""
    conta, erro = _conta_do_usuario(request, conta_id, 'excluir')
    if erro:
        return erro
    try:
        conta.ativo = False
        conta.save()

        return JsonResponse({
            'status': 'success',
            'message': 'Conta bancária removida com sucesso!'
        })

    except Exception as e:
        logger.exception("Erro ao excluir conta bancaria conta_id=%s: %s", conta_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(["GET"])
def api_listar_bancos(request):
    """
    Lista bancos e layouts CNAB suportados.

    Consulta a API BRCobrança (boleto_cnab_api) via probe dinâmico para
    detectar quais bancos e formatos de remessa estão disponíveis.
    Se o serviço estiver indisponível usa a tabela estática como fallback.
    Resultado é cacheado por 60 min para evitar probes a cada requisição.
    """
    from django.conf import settings as _s
    from financeiro.services.bancos import descobrir_bancos_fallback
    brcobranca_url = getattr(_s, 'BRCOBRANCA_URL', 'http://localhost:9292')
    bancos = list(descobrir_bancos_fallback(brcobranca_url))  # cópia: não altera o cache
    # Bancos só On-line (ex.: Inter 077) não estão no motor offline, mas a conta
    # pode ser cadastrada para cobrança registrada pelo provedor on-line.
    from .models import BANCOS_SO_ONLINE, BancoBrasil
    _cods = {b.get('codigo') for b in bancos}
    for _cod in BANCOS_SO_ONLINE:
        if _cod not in _cods:
            _nome = dict(BancoBrasil.choices).get(_cod, _cod).split(' - ', 1)[-1]
            bancos.append({'codigo': _cod, 'nome': _nome,
                           'suporta_boleto': False, 'so_online': True,
                           'layouts_cnab': [], 'layouts_retorno': []})
    layouts = [{'codigo': choice[0], 'nome': choice[1]} for choice in LayoutCNAB.choices]
    return JsonResponse({
        'status': 'success',
        'bancos': bancos,
        'layouts_cnab': layouts,
    })


# =============================================================================
# CRUD VIEWS - ACESSO USUÁRIO
# =============================================================================

class GerenciaUsuariosMixin(LoginRequiredMixin):
    """
    HU-28 RN-1: só administradores (perfil ADMIN ou superuser/staff) acessam a
    gestão de usuários e acessos. Não-admin autenticado → 403 + auditoria.
    """
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not pode_gerenciar_usuarios(request.user):
            registrar_auditoria(request, 'ACESSO_NEGADO_ESCOPO', entidade='GestaoUsuarios',
                                descricao=f'Tentativa de acessar {request.path} sem perfil admin')
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied('Apenas administradores podem gerenciar usuários.')
        return super().dispatch(request, *args, **kwargs)


def _negar_fora_do_escopo(request, descricao):
    """Registra a tentativa na auditoria e responde 403."""
    from django.core.exceptions import PermissionDenied
    registrar_auditoria(request, 'ACESSO_NEGADO_ESCOPO', entidade='GestaoUsuarios',
                        descricao=descricao)
    raise PermissionDenied(descricao)


def _usuarios_internos_do_escopo(user):
    """Usuários internos (não compradores) visíveis ao gestor — HU-28.3/28.6.

    Permissão total vê todos; os demais, só quem tem acesso ativo a alguma
    imobiliária do próprio escopo — e nunca um administrador global
    nem usuário privilegiado (superusuário ou staff), que o administrador
    local não gerencia (D30).
    """
    qs = get_user_model().objects.filter(acesso_comprador__isnull=True)
    if not usuario_tem_permissao_total(user):
        imob_ids = list(get_imobiliarias_usuario(user).values_list('id', flat=True))
        qs = qs.filter(acessos__imobiliaria_id__in=imob_ids, acessos__ativo=True,
                       is_superuser=False, is_staff=False).distinct()
    return qs


def _acessos_do_escopo(user):
    """Acessos ativos cuja imobiliária está no escopo do gestor — HU-28.3.

    D30: para o administrador local, também ficam de fora os acessos de
    usuários privilegiados (superusuário ou staff): ele não os vê, não os
    altera e não os revoga, nem por POST montado à mão (404).
    """
    qs = AcessoUsuario.objects.filter(ativo=True)
    if not usuario_tem_permissao_total(user):
        qs = qs.filter(imobiliaria__in=get_imobiliarias_usuario(user),
                       usuario__is_superuser=False, usuario__is_staff=False)
    return qs


def _imobiliarias_onde_e_ultimo_admin(usuario, imobiliaria_ids=None):
    """Imobiliárias em que `usuario` é o último administrador ativo.

    Administrador = PerfilUsuario.papel ADMIN, conta ativa e AcessoUsuario
    ativo na imobiliária. Usado para impedir que a imobiliária fique sem
    administrador (HU-28, pontos adicionais de aceite).
    """
    if not (usuario.is_active and PerfilUsuario.objects.filter(
            usuario=usuario, papel=PerfilUsuario.PAPEL_ADMIN).exists()):
        return []
    meus = AcessoUsuario.objects.filter(usuario=usuario, ativo=True)
    if imobiliaria_ids is not None:
        meus = meus.filter(imobiliaria_id__in=imobiliaria_ids)
    ultimos = []
    for ac in meus.select_related('imobiliaria'):
        outros = AcessoUsuario.objects.filter(
            imobiliaria_id=ac.imobiliaria_id, ativo=True, usuario__is_active=True,
            usuario__perfil__papel=PerfilUsuario.PAPEL_ADMIN,
        ).exclude(usuario=usuario)
        if not outros.exists():
            ultimos.append(ac.imobiliaria)
    return ultimos


def _msg_ultimo_admin(usuario, imobiliarias):
    nomes = ', '.join(i.nome for i in imobiliarias)
    return (f'{usuario.get_username()} é o último administrador ativo de {nomes}. '
            'Defina outro administrador para essa imobiliária antes de prosseguir.')


def _fmt_data_hora(dt):
    """dd/mm/aaaa às HH:MM no fuso do sistema."""
    return timezone.localtime(dt).strftime('%d/%m/%Y às %H:%M')


def _snapshot_acesso(ac):
    """Estado auditável de um AcessoUsuario (D11) — sem nenhum segredo."""
    return {
        'usuario_id': ac.usuario_id, 'contabilidade_id': ac.contabilidade_id,
        'imobiliaria_id': ac.imobiliaria_id, 'pode_editar': ac.pode_editar,
        'pode_excluir': ac.pode_excluir,
        'pode_atender_whatsapp': ac.pode_atender_whatsapp, 'ativo': ac.ativo,
    }


def _auditar_acesso(request, acao, acesso, antes, depois, descricao):
    """Mecanismo único de auditoria de acessos (D13), com antes/depois (D11)."""
    registrar_auditoria(
        request, acao, entidade='AcessoUsuario', entidade_pk=acesso.pk, descricao=descricao,
        dados={'usuario_id': acesso.usuario_id, 'imobiliaria_id': acesso.imobiliaria_id,
               'antes': antes, 'depois': depois})


def _auditar_conta(request, acao, user, antes, depois, descricao):
    """Auditoria de eventos da conta (criação, desativação, reativação) — D11/D13."""
    registrar_auditoria(
        request, acao, entidade='User', entidade_pk=user.pk, descricao=descricao,
        dados={'usuario_id': user.pk, 'imobiliaria_id': None,
               'antes': antes, 'depois': depois})


class UsuarioListView(GerenciaUsuariosMixin, PaginacaoMixin, ListView):
    """Lista os usuários internos do escopo do administrador (HU-28.6)."""
    template_name = 'core/usuario_list.html'
    context_object_name = 'usuarios'
    paginate_by = 25

    def get_queryset(self):
        # Só usuários internos (exclui compradores do portal), no escopo do gestor.
        qs = _usuarios_internos_do_escopo(self.request.user).select_related('perfil').order_by(
            'is_active', 'first_name', 'username')
        search = self.request.GET.get('search')
        if search:
            qs = qs.filter(Q(first_name__icontains=search) | Q(last_name__icontains=search) |
                           Q(email__icontains=search) | Q(username__icontains=search))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['search'] = self.request.GET.get('search', '')
        # Desativar a conta é global: só para o administrador global (HU-28.6).
        ctx['pode_desativar_conta'] = usuario_tem_permissao_total(self.request.user)
        # D10: situação e expiração do convite mais recente de cada usuário.
        usuarios = list(ctx['usuarios'])
        convites = {}
        for c in ConviteUsuario.objects.filter(
                usuario__in=[u.pk for u in usuarios]).order_by('criado_em'):
            convites[c.usuario_id] = c
        # Revisão de UX (HU-28): imobiliárias de cada usuário no escopo do gestor,
        # para ver o alcance antes de revogar um acesso ou desativar a conta.
        vinculos = {}
        for ac in _acessos_do_escopo(self.request.user).filter(
                usuario__in=[u.pk for u in usuarios]).select_related(
                'imobiliaria').order_by('imobiliaria__nome'):
            vinculos.setdefault(ac.usuario_id, []).append(ac)
        for u in usuarios:
            u.convite_atual = convites.get(u.pk)
            u.acessos_no_escopo = vinculos.get(u.pk, [])
        ctx['usuarios'] = usuarios
        return ctx


class UsuarioCreateView(GerenciaUsuariosMixin, View):
    """Cadastra um usuário interno + acessos, no escopo do administrador (HU-28.1/2/3/7)."""
    template_name = 'core/usuario_form.html'

    def get(self, request):
        form = NovoUsuarioForm(cadastrador=request.user)
        return render(request, self.template_name, {'form': form})

    def post(self, request):
        form = NovoUsuarioForm(request.POST, cadastrador=request.user)
        if form.is_valid():
            user = form.save()
            convite = bool(form.cleaned_data.get('enviar_convite'))
            _auditar_conta(
                request, 'USUARIO_CRIADO', user, antes=None,
                depois={'username': user.get_username(), 'email': user.email,
                        'first_name': user.first_name, 'last_name': user.last_name,
                        'papel': user.perfil.papel, 'is_active': user.is_active,
                        'por_convite': convite,
                        'acessos': [_snapshot_acesso(a) for a in form.acessos_criados]},
                descricao=f'{user.get_username()} · perfil={user.perfil.get_papel_display()} · '
                          f'{len(form.acessos_criados)} acesso(s)')
            for ac in form.acessos_criados:
                _auditar_acesso(request, 'ACESSO_CONCEDIDO', ac, antes=None,
                                depois=_snapshot_acesso(ac),
                                descricao=f'para {user.get_username()} · imobiliária '
                                          f'{ac.imobiliaria.nome}')
            if convite:
                conv = _enviar_convite_definir_senha(request, user)
                messages.success(request, f'Usuário criado. Convite enviado para {user.email}, '
                                          f'válido até {_fmt_data_hora(conv.expira_em)}.')
            else:
                messages.success(request, f'Usuário {user.get_full_name() or user.email} criado. '
                                          'A senha deve ser trocada no primeiro acesso.')
            return redirect('core:listar_usuarios')
        if getattr(form, 'fora_do_escopo', None):
            registrar_auditoria(request, 'ACESSO_NEGADO_ESCOPO', entidade='Imobiliaria',
                                descricao=f'Cadastro de usuário recusado: imobiliária(s) '
                                          f'{form.fora_do_escopo} fora do escopo')
        messages.error(request, 'Corrija os erros abaixo.')
        return render(request, self.template_name, {'form': form})


class UsuarioDesativarView(GerenciaUsuariosMixin, View):
    """Desativa (soft) a conta de um usuário interno — ação global (HU-28.6).

    Só o administrador global (`usuario_tem_permissao_total`) desativa contas;
    superuser só é desativado por outro superuser. O administrador local
    revoga o vínculo com a imobiliária (excluir acesso), não a conta.

    GET mostra a confirmação com o alcance (HU-28, revisão de UX): organizações,
    imobiliárias em que a pessoa perde o acesso e a consequência. POST desativa.
    """
    template_name = 'core/usuario_confirm_desativar.html'

    def _alvo(self, request, pk):
        if not usuario_tem_permissao_total(request.user):
            _negar_fora_do_escopo(
                request, f'Tentativa de desativar a conta do usuário {pk} sem ser administrador global')
        User = get_user_model()
        user = get_object_or_404(User, pk=pk, acesso_comprador__isnull=True)
        if user.is_superuser and not request.user.is_superuser:
            _negar_fora_do_escopo(
                request, f'Tentativa de desativar o superusuário {user.get_username()}')
        return user

    def get(self, request, pk):
        user = self._alvo(request, pk)
        if not user.is_active:
            messages.info(request, f'Usuário {user.get_username()} já está desativado.')
            return redirect('core:listar_usuarios')
        acessos = list(AcessoUsuario.objects.filter(usuario=user, ativo=True).select_related(
            'contabilidade', 'imobiliaria').order_by('contabilidade__nome', 'imobiliaria__nome'))
        organizacoes = []
        for ac in acessos:
            if ac.contabilidade not in organizacoes:
                organizacoes.append(ac.contabilidade)
        convite = ConviteUsuario.objects.filter(usuario=user).order_by('-criado_em').first()
        perfil = PerfilUsuario.objects.filter(usuario=user).first()
        return render(request, self.template_name, {
            'alvo': user,
            'papel': perfil.get_papel_display() if perfil else 'sem perfil',
            'acessos': acessos,
            'organizacoes': organizacoes,
            'ultimos_admin': _imobiliarias_onde_e_ultimo_admin(user),
            'e_o_proprio': user == request.user,
            'convite_pendente': bool(
                convite and convite.situacao == ConviteUsuario.SITUACAO_PENDENTE),
        })

    def post(self, request, pk):
        user = self._alvo(request, pk)
        if user == request.user:
            messages.error(request, 'Você não pode desativar a própria conta.')
            return redirect('core:listar_usuarios')
        ultimos = _imobiliarias_onde_e_ultimo_admin(user)
        if ultimos:
            messages.error(request, _msg_ultimo_admin(user, ultimos))
            return redirect('core:listar_usuarios')
        user.is_active = False
        user.save(update_fields=['is_active'])
        _auditar_conta(request, 'USUARIO_DESATIVADO', user,
                       antes={'is_active': True}, depois={'is_active': False},
                       descricao=user.get_username())
        messages.success(request, f'Usuário {user.get_username()} desativado.')
        return redirect('core:listar_usuarios')


class UsuarioReativarView(GerenciaUsuariosMixin, View):
    """Reativa a conta de um usuário interno — ação global, espelho da desativação (D13)."""
    def post(self, request, pk):
        if not usuario_tem_permissao_total(request.user):
            _negar_fora_do_escopo(
                request, f'Tentativa de reativar a conta do usuário {pk} sem ser administrador global')
        User = get_user_model()
        user = get_object_or_404(User, pk=pk, acesso_comprador__isnull=True)
        if user.is_superuser and not request.user.is_superuser:
            _negar_fora_do_escopo(
                request, f'Tentativa de reativar o superusuário {user.get_username()}')
        if user.is_active:
            messages.info(request, f'Usuário {user.get_username()} já está ativo.')
            return redirect('core:listar_usuarios')
        user.is_active = True
        user.save(update_fields=['is_active'])
        _auditar_conta(request, 'USUARIO_REATIVADO', user,
                       antes={'is_active': False}, depois={'is_active': True},
                       descricao=user.get_username())
        messages.success(request, f'Usuário {user.get_username()} reativado.')
        return redirect('core:listar_usuarios')


class UsuarioReenviarConviteView(GerenciaUsuariosMixin, View):
    """Reenvia o convite de definição de senha (HU-28.2/28.6, D10).

    O novo envio invalida o link anterior. Vale também para convite expirado.
    Só para usuário ativo que ainda não definiu senha.
    """
    def post(self, request, pk):
        user = get_object_or_404(_usuarios_internos_do_escopo(request.user), pk=pk)
        if not user.is_active or user.has_usable_password():
            messages.error(request, 'Só é possível reenviar o convite para usuário ativo '
                                    'que ainda não definiu a senha.')
            return redirect('core:listar_usuarios')
        convite = _enviar_convite_definir_senha(request, user, reenvio=True)
        messages.success(request, f'Convite reenviado para {user.email}. O link anterior deixou '
                                  f'de valer; o novo vale até {_fmt_data_hora(convite.expira_em)}.')
        return redirect('core:listar_usuarios')


def _enviar_convite_definir_senha(request, user, reenvio=False):
    """Emite um convite (D10) e envia o link por e-mail — HU-28.2.

    O convite tem validade própria (`USER_INVITATION_TIMEOUT_HOURS`), é de uso
    único e invalida os anteriores. O token só existe em claro no link do
    e-mail; a auditoria registra o convite sem ele. Retorna o ConviteUsuario.
    """
    from django.core.mail import send_mail
    from django.conf import settings as _s
    convite, token, invalidados = ConviteUsuario.emitir(user, enviado_por=request.user)
    caminho = reverse('core:convite_definir_senha', kwargs={'token': token})
    try:
        link = request.build_absolute_uri(caminho)
    except Exception:
        link = caminho
    validade = _fmt_data_hora(convite.expira_em)
    try:
        send_mail(
            subject='Bem-vindo ao Gestão de Contratos — defina sua senha',
            message=(f'Olá {user.first_name or user.get_username()},\n\n'
                     f'Uma conta foi criada para você. Defina sua senha pelo link abaixo.\n'
                     f'O link pode ser usado uma única vez e vale até {validade} '
                     f'(horário de Brasília):\n\n{link}\n\n'
                     f'Se o link expirar, peça um novo envio ao administrador do sistema.\n'),
            from_email=getattr(_s, 'DEFAULT_FROM_EMAIL', None),
            recipient_list=[user.email], fail_silently=True)
    except Exception:
        logger.exception('Falha ao enviar convite para o usuário %s', user.pk)
    registrar_auditoria(
        request, 'CONVITE_REENVIADO' if reenvio else 'CONVITE_ENVIADO',
        entidade='ConviteUsuario', entidade_pk=convite.pk,
        descricao=f'para {user.get_username()} ({user.email}) · válido até {validade}',
        dados={'usuario_id': user.pk, 'imobiliaria_id': None,
               'antes': {'convites_pendentes': invalidados} if reenvio else None,
               'depois': {'convite_id': convite.pk, 'expira_em': convite.expira_em,
                          'convites_invalidados': invalidados}})
    return convite


class ConviteDefinirSenhaView(View):
    """Página pública do convite: o usuário define a senha (D10).

    Recusa convite inexistente, já usado, substituído por um novo envio,
    expirado ou de conta desativada — com a data/hora de expiração e a
    orientação de pedir novo envio.
    """
    template_name = 'core/convite_definir_senha.html'

    def _contexto(self, convite, form=None):
        situacao = 'INVALIDO' if convite is None else convite.situacao
        if convite is not None and situacao == ConviteUsuario.SITUACAO_PENDENTE \
                and not convite.usuario.is_active:
            situacao = 'INVALIDO'
        return {'convite': convite, 'situacao': situacao, 'form': form,
                'expira_em_txt': _fmt_data_hora(convite.expira_em) if convite else ''}

    def get(self, request, token):
        from django.contrib.auth.forms import SetPasswordForm
        convite = ConviteUsuario.localizar(token)
        form = SetPasswordForm(convite.usuario) if convite and convite.esta_valido else None
        return render(request, self.template_name, self._contexto(convite, form))

    def post(self, request, token):
        from django.contrib.auth.forms import SetPasswordForm
        from django.db import transaction
        convite = ConviteUsuario.localizar(token)
        if not (convite and convite.esta_valido):
            return render(request, self.template_name, self._contexto(convite), status=400)
        form = SetPasswordForm(convite.usuario, request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self._contexto(convite, form))
        with transaction.atomic():
            # Uso único mesmo com dois envios simultâneos do formulário.
            travado = ConviteUsuario.objects.select_for_update().get(pk=convite.pk)
            if not travado.esta_valido:
                return render(request, self.template_name, self._contexto(travado), status=400)
            user = form.save()
            travado.usado_em = timezone.now()
            travado.save(update_fields=['usado_em'])
            PerfilUsuario.objects.filter(usuario=user).update(deve_trocar_senha=False)
        messages.success(request, 'Senha definida. Entre com seu e-mail e a nova senha.')
        return redirect('accounts:login')


class AcessoUsuarioListView(GerenciaUsuariosMixin, PaginacaoMixin, ListView):
    """Lista todos os acessos de usuários"""
    model = AcessoUsuario
    template_name = 'core/acesso_list.html'
    context_object_name = 'acessos'
    paginate_by = 20

    def _incluir_desativados(self):
        return self.request.GET.get('desativados') == '1'

    def _base(self):
        # D12: só acessos de usuários que a tela pode exibir para este gestor.
        elegiveis = usuarios_elegiveis_para_acesso(
            self.request.user, incluir_desativados=self._incluir_desativados())
        return _acessos_do_escopo(self.request.user).filter(
            usuario__in=elegiveis.values('pk'))

    def get_queryset(self):
        queryset = self._base().select_related(
            'usuario', 'contabilidade', 'imobiliaria'
        ).order_by('usuario__username', 'contabilidade__nome', 'imobiliaria__nome')

        # Filtros
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(usuario__username__icontains=search) |
                Q(usuario__first_name__icontains=search) |
                Q(contabilidade__nome__icontains=search) |
                Q(imobiliaria__nome__icontains=search)
            )

        usuario_id = (self.request.GET.get('usuario') or '').strip()
        if usuario_id:
            queryset = queryset.filter(usuario_id=usuario_id) if usuario_id.isdigit() \
                else queryset.none()

        contabilidade_id = (self.request.GET.get('contabilidade') or '').strip()
        if contabilidade_id:
            queryset = queryset.filter(contabilidade_id=contabilidade_id) \
                if contabilidade_id.isdigit() else queryset.none()

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['total_acessos'] = self._base().count()
        context['search'] = self.request.GET.get('search', '')
        context['incluir_desativados'] = self._incluir_desativados()
        context['usuarios'] = usuarios_elegiveis_para_acesso(
            user, incluir_desativados=self._incluir_desativados()).order_by('username')
        context['contabilidades'] = get_contabilidades_usuario(user).order_by('nome')
        return context


class AcessoUsuarioCreateView(GerenciaUsuariosMixin, CreateView):
    """Cria um novo acesso de usuário"""
    model = AcessoUsuario
    form_class = AcessoUsuarioForm
    template_name = 'core/acesso_form.html'
    success_url = reverse_lazy('core:listar_acessos')

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw['cadastrador'] = self.request.user
        return kw

    def form_valid(self, form):
        resposta = super().form_valid(form)
        _auditar_acesso(self.request, 'ACESSO_CONCEDIDO', self.object, antes=None,
                        depois=_snapshot_acesso(self.object),
                        descricao=f'para {self.object.usuario.get_username()} · imobiliária '
                                  f'{self.object.imobiliaria.nome}')
        messages.success(
            self.request,
            f'Acesso de {form.instance.usuario.username} a {form.instance.imobiliaria.nome} criado com sucesso!'
        )
        return resposta

    def form_invalid(self, form):
        _auditar_acesso_fora_do_escopo(self.request, form)
        messages.error(self.request, 'Erro ao criar acesso. Verifique os dados.')
        return super().form_invalid(form)


class AcessoUsuarioUpdateView(GerenciaUsuariosMixin, UpdateView):
    """Atualiza um acesso de usuário existente"""
    model = AcessoUsuario
    form_class = AcessoUsuarioForm
    template_name = 'core/acesso_form.html'
    success_url = reverse_lazy('core:listar_acessos')

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw['cadastrador'] = self.request.user
        return kw

    def get_queryset(self):
        return _acessos_do_escopo(self.request.user)

    def form_valid(self, form):
        # Trocar usuário/imobiliária de um acesso revoga o vínculo anterior:
        # não pode deixar a imobiliária original sem administrador.
        original = AcessoUsuario.objects.select_related('usuario').get(pk=self.object.pk)
        if (original.usuario_id, original.imobiliaria_id) != (
                form.instance.usuario_id, form.instance.imobiliaria_id):
            ultimos = _imobiliarias_onde_e_ultimo_admin(
                original.usuario, [original.imobiliaria_id])
            if ultimos:
                form.add_error(None, _msg_ultimo_admin(original.usuario, ultimos))
                return self.form_invalid(form)
        antes = _snapshot_acesso(original)
        resposta = super().form_valid(form)
        depois = _snapshot_acesso(self.object)
        if antes != depois:
            _auditar_acesso(self.request, 'ACESSO_ALTERADO', self.object, antes=antes,
                            depois=depois,
                            descricao=f'de {self.object.usuario.get_username()} · imobiliária '
                                      f'{self.object.imobiliaria.nome}')
        messages.success(self.request, 'Acesso atualizado com sucesso!')
        return resposta

    def form_invalid(self, form):
        _auditar_acesso_fora_do_escopo(self.request, form)
        messages.error(self.request, 'Erro ao atualizar acesso. Verifique os dados.')
        return super().form_invalid(form)


class AcessoUsuarioDeleteView(GerenciaUsuariosMixin, DeleteView):
    """Revoga um acesso de usuário (soft delete).

    GET mostra a confirmação (usuário, imobiliária, outros vínculos e a
    consequência); POST revoga. Antes não havia template e o GET dava 500.
    """
    model = AcessoUsuario
    template_name = 'core/acesso_confirm_delete.html'
    context_object_name = 'acesso'
    success_url = reverse_lazy('core:listar_acessos')

    def get_queryset(self):
        return _acessos_do_escopo(self.request.user).select_related(
            'usuario', 'contabilidade', 'imobiliaria')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ac = self.object
        ctx['outros_acessos'] = _acessos_do_escopo(self.request.user).filter(
            usuario_id=ac.usuario_id).exclude(pk=ac.pk).select_related(
            'contabilidade', 'imobiliaria').order_by('imobiliaria__nome')
        ctx['ultimo_admin'] = bool(
            _imobiliarias_onde_e_ultimo_admin(ac.usuario, [ac.imobiliaria_id]))
        perfil = PerfilUsuario.objects.filter(usuario=ac.usuario).first()
        ctx['papel'] = perfil.get_papel_display() if perfil else 'sem perfil'
        # Revogar é local; desativar é global e só para o administrador global.
        permissao_total = usuario_tem_permissao_total(self.request.user)
        ctx['permissao_total'] = permissao_total
        ctx['pode_desativar_conta'] = (
            permissao_total and ac.usuario.is_active and ac.usuario != self.request.user
            and (self.request.user.is_superuser or not ac.usuario.is_superuser))
        return ctx

    def form_valid(self, form):
        self.object = self.get_object()
        alvo = self.object.usuario
        ultimos = _imobiliarias_onde_e_ultimo_admin(alvo, [self.object.imobiliaria_id])
        if ultimos:
            messages.error(self.request, _msg_ultimo_admin(alvo, ultimos))
            return redirect(self.success_url)
        antes = _snapshot_acesso(self.object)
        self.object.ativo = False
        self.object.save()
        perfil = PerfilUsuario.objects.filter(usuario=alvo).first()
        papel = perfil.get_papel_display() if perfil else 'sem perfil'
        _auditar_acesso(
            self.request, 'ACESSO_REVOGADO', self.object,
            antes=antes, depois=_snapshot_acesso(self.object),
            descricao=(f'Vínculo revogado: usuário {alvo.get_username()} · imobiliária '
                       f'{self.object.imobiliaria.nome} (id {self.object.imobiliaria_id}) · '
                       f'perfil {papel} · pode_editar={self.object.pode_editar} · '
                       f'pode_excluir={self.object.pode_excluir}'))
        messages.success(
            self.request,
            f'Acesso de {self.object.usuario.username} a {self.object.imobiliaria.nome} removido!'
        )
        return redirect(self.success_url)


def _auditar_acesso_fora_do_escopo(request, form):
    """Registra em auditoria um POST de acesso recusado por escopo (RN-2)."""
    if getattr(form, 'fora_do_escopo', None):
        registrar_auditoria(request, 'ACESSO_NEGADO_ESCOPO', entidade='AcessoUsuario',
                            entidade_pk=getattr(form.instance, 'pk', None),
                            descricao='Concessão de acesso recusada fora do escopo: '
                                      + ' '.join(form.fora_do_escopo))


# =============================================================================
# API VIEWS - ACESSO USUÁRIO (para AJAX)
# =============================================================================

@login_required
@require_http_methods(["GET"])
def api_listar_imobiliarias_por_contabilidade(request, contabilidade_id):
    """Lista imobiliárias de uma contabilidade específica (para dropdown dinâmico)"""
    # D30: só contabilidades e imobiliárias do escopo de quem consulta
    # (permissão total continua vendo todas). Fora do escopo → 404.
    contabilidade = get_object_or_404(
        get_contabilidades_usuario(request.user), pk=contabilidade_id)
    try:
        imobiliarias = get_imobiliarias_usuario(request.user, contabilidade).order_by('nome')

        data = [{'id': i.id, 'nome': i.nome} for i in imobiliarias]

        return JsonResponse({'status': 'success', 'imobiliarias': data})
    except Exception as e:
        logger.exception("Erro ao listar imobiliarias contabilidade_id=%s: %s", contabilidade_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(["GET"])
def api_listar_acessos_usuario(request, usuario_id):
    """Lista todos os acessos de um usuário específico"""
    if not pode_gerenciar_usuarios(request.user):
        _negar_fora_do_escopo(request, f'Tentativa de consultar os acessos do usuário '
                                       f'{usuario_id} sem perfil admin')
    try:
        # D12: comprador do portal, superusuário (para gestor local) ou usuário
        # fora do escopo → 404.
        usuario = get_object_or_404(
            usuarios_elegiveis_para_acesso(request.user, incluir_desativados=True),
            pk=usuario_id)
        # Só os acessos a imobiliárias do escopo de quem consulta (HU-28.3);
        # usuário sem nenhum acesso no escopo → 404.
        acessos = _acessos_do_escopo(request.user).filter(
            usuario=usuario
        ).select_related('contabilidade', 'imobiliaria')
        if not usuario_tem_permissao_total(request.user) and not acessos.exists():
            raise Http404('Usuário fora do seu escopo.')

        data = []
        for acesso in acessos:
            data.append({
                'id': acesso.id,
                'contabilidade': {
                    'id': acesso.contabilidade.id,
                    'nome': acesso.contabilidade.nome
                },
                'imobiliaria': {
                    'id': acesso.imobiliaria.id,
                    'nome': acesso.imobiliaria.nome
                },
                'pode_editar': acesso.pode_editar,
                'pode_excluir': acesso.pode_excluir
            })

        return JsonResponse({'status': 'success', 'acessos': data})
    except Http404:
        raise
    except Exception as e:
        logger.exception("Erro ao listar acessos usuario_id=%s: %s", usuario_id, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# =============================================================================
# PÁGINA DE DADOS DE TESTE (Admin Only)
# =============================================================================

@login_required
def pagina_dados_teste(request):
    """
    Página HTML para gerar/limpar dados de teste.
    Apenas o superusuário (administrador global — D30) pode acessar.

    Renderiza a mesma tela de `/setup/` (passo-a-passo) para manter
    uma única UI para as duas rotas.
    """
    if not usuario_tem_permissao_total(request.user):
        messages.error(request, 'Acesso negado. Apenas administradores podem acessar esta página.')
        return redirect('core:dashboard')

    return render(request, 'core/setup.html', _build_setup_context())


# =============================================================================
# U-06: BUSCA GLOBAL (Ctrl+K)
# =============================================================================

@login_required
def api_busca_global(request):
    """
    Busca rápida global — retorna resultados agrupados por tipo.
    GET ?q=<query>  (mín. 2 chars)
    """
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': [], 'q': q})

    import re as _re
    from django.db.models import Q as _Q
    from django.urls import reverse as _reverse
    from contratos.models import Contrato as _Contrato
    from core.hashids_utils import encode_id as _encode_id
    from core.models import Comprador as _Comprador, Imovel as _Imovel
    from core.navegacao import buscar_telas
    from financeiro.models import Parcela as _Parcela

    # HU-27 (revisão de UX): telas do menu primeiro, com o mesmo destino e a
    # mesma regra de visibilidade do item do menu ("Cobrança do mês").
    resultados = list(buscar_telas(request.user, q))

    # HU-27: só o escopo do usuário (staff/superuser veem tudo). D17: comprador
    # entra pelo vínculo cadastral com a imobiliária ou por contrato nela.
    restrito = not usuario_tem_permissao_total(request.user)
    imobs = get_imobiliarias_usuario(request.user)
    contratos_qs = _Contrato.objects.all()
    compradores_qs = _Comprador.objects.all()
    imoveis_qs = _Imovel.objects.all()
    parcelas_qs = _Parcela.objects.all()
    if restrito:
        contratos_qs = contratos_qs.filter(imobiliaria__in=imobs)
        compradores_qs = compradores_visiveis(request.user, compradores_qs)
        imoveis_qs = imoveis_qs.filter(imobiliaria__in=imobs)
        parcelas_qs = parcelas_qs.filter(contrato__imobiliaria__in=imobs)

    # Contratos
    contratos = contratos_qs.filter(
        _Q(numero_contrato__icontains=q) |
        _Q(comprador__nome__icontains=q) |
        _Q(imovel__identificacao__icontains=q) |
        _Q(imovel__loteamento__icontains=q)
    ).select_related('comprador', 'imovel', 'imobiliaria').order_by('-data_contrato')[:8]

    for c in contratos:
        imovel_label = ''
        if c.imovel:
            imovel_label = c.imovel.identificacao or c.imovel.loteamento or ''
        resultados.append({
            'tipo': 'contrato',
            'icon': 'description',
            'titulo': c.numero_contrato,
            'subtitulo': f"{c.comprador.nome if c.comprador else '—'} · {imovel_label}",
            'status': c.get_status_display(),
            # Bug 50 (HU-27): a rota do contrato espera o hashid, não o pk.
            'url': _reverse('contratos:detalhe', args=[_encode_id(c.pk)]),
        })

    # Parcelas (HU-27): "<nº do contrato>/<nº da parcela>" (ou separado por
    # espaço) e nosso número / linha digitável com 6 dígitos ou mais.
    filtro_parcela = None
    m = _re.match(r'^(.+?)\s*(?:/|\s)\s*(?:parcela\s*)?(\d{1,3})$', q, _re.IGNORECASE)
    if m:
        filtro_parcela = _Q(contrato__numero_contrato__icontains=m.group(1).strip(),
                            numero_parcela=int(m.group(2)))
    digitos = _re.sub(r'\D', '', q)
    if len(digitos) >= 6 and len(digitos) == len(_re.sub(r'[\s.\-/]', '', q)):
        por_numero = _Q(nosso_numero__icontains=digitos) | _Q(linha_digitavel__icontains=digitos)
        filtro_parcela = por_numero if filtro_parcela is None else (filtro_parcela | por_numero)
    if filtro_parcela is not None:
        parcelas = parcelas_qs.filter(filtro_parcela).select_related(
            'contrato').order_by('contrato__numero_contrato', 'numero_parcela')[:6]
        for p in parcelas:
            valor = f'{p.valor_atual:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
            resultados.append({
                'tipo': 'parcela',
                'icon': 'receipt',
                'titulo': f'Parcela {p.numero_parcela}/{p.contrato.numero_parcelas} · {p.contrato.numero_contrato}',
                'subtitulo': f'Vence em {p.data_vencimento:%d/%m/%Y} · R$ {valor}',
                'status': 'Paga' if p.pago else (
                    'Vencida' if p.data_vencimento < timezone.localdate() else 'Em aberto'),
                'url': _reverse('financeiro:detalhe_parcela', args=[_encode_id(p.pk)]),
            })

    # Compradores
    compradores = compradores_qs.filter(
        _Q(nome__icontains=q) |
        _Q(cpf__icontains=q) |
        _Q(cnpj__icontains=q) |
        _Q(email__icontains=q)
    ).order_by('nome')[:6]

    for cp in compradores:
        doc = cp.cpf or cp.cnpj or ''
        resultados.append({
            'tipo': 'comprador',
            'icon': 'person',
            'titulo': cp.nome,
            'subtitulo': doc,
            'status': cp.get_tipo_pessoa_display() if hasattr(cp, 'get_tipo_pessoa_display') else '',
            'url': _reverse('core:editar_comprador', args=[cp.pk]),
        })

    # Imóveis
    imoveis = imoveis_qs.filter(
        _Q(identificacao__icontains=q) |
        _Q(loteamento__icontains=q) |
        _Q(cidade__icontains=q)
    ).order_by('identificacao')[:6]

    for im in imoveis:
        resultados.append({
            'tipo': 'imovel',
            'icon': 'home',
            'titulo': im.identificacao or im.loteamento or f'Imóvel #{im.pk}',
            'subtitulo': f"{im.cidade or ''}{'/' + im.estado if im.estado else ''}" if (im.cidade or im.estado) else '',
            'status': 'Disponível' if im.disponivel else 'Vendido',
            'url': _reverse('core:editar_imovel', args=[im.pk]),
        })

    return JsonResponse({'results': resultados, 'q': q, 'total': len(resultados)})


# =============================================================================
# API - BRASILAPI (CEP e CNPJ)
# =============================================================================

@login_required
def api_buscar_cep(request, cep):
    """
    Busca endereco pelo CEP usando BrasilAPI.

    URL: /api/cep/<cep>/
    Metodo: GET

    Retorna:
    {
        "sucesso": true,
        "cep": "01310-100",
        "logradouro": "Avenida Paulista",
        "complemento": "",
        "bairro": "Bela Vista",
        "cidade": "Sao Paulo",
        "estado": "SP",
        "fonte": "BrasilAPI"
    }
    """
    from .services.brasilapi_service import buscar_cep

    resultado = buscar_cep(cep)

    if resultado and resultado.get('sucesso'):
        return JsonResponse(resultado)
    else:
        return JsonResponse(
            resultado or {'sucesso': False, 'erro': 'Erro ao buscar CEP'},
            status=404 if resultado and 'nao encontrado' in resultado.get('erro', '') else 500
        )


@login_required
def api_buscar_cnpj(request, cnpj):
    """
    Busca dados da empresa pelo CNPJ usando BrasilAPI.

    URL: /api/cnpj/<cnpj>/
    Metodo: GET

    Retorna:
    {
        "sucesso": true,
        "cnpj": "00.000.000/0001-91",
        "razao_social": "EMPRESA LTDA",
        "nome_fantasia": "EMPRESA",
        "situacao_cadastral": "ATIVA",
        "email": "contato@empresa.com",
        "telefone": "1199999999",
        "cep": "01310-100",
        "logradouro": "Avenida Paulista",
        "numero": "1000",
        "complemento": "Sala 100",
        "bairro": "Bela Vista",
        "cidade": "Sao Paulo",
        "estado": "SP",
        "fonte": "BrasilAPI"
    }
    """
    from .services.brasilapi_service import buscar_cnpj

    resultado = buscar_cnpj(cnpj)

    if resultado and resultado.get('sucesso'):
        return JsonResponse(resultado)
    else:
        erro = resultado.get('erro', '') if resultado else ''
        if 'nao encontrado' in erro.lower():
            status_code = 404
        elif 'invalido' in erro.lower():
            status_code = 400
        else:
            status_code = 500

        return JsonResponse(
            resultado or {'sucesso': False, 'erro': 'Erro ao buscar CNPJ'},
            status=status_code
        )


# ==============================================================================
# M-13: API de Polígonos de Lote
# ==============================================================================

@login_required
@require_http_methods(['GET', 'POST'])
def api_poligono_imovel(request, pk):
    """
    GET  → retorna lista de vértices [{ordem, lat, lng}]
    POST → salva/substitui todos os vértices (JSON body: {vertices: [{lat, lng}, ...]})
    """
    # HU-22: imóvel de outra imobiliária → 404 (staff/superuser veem todos).
    imoveis = Imovel.objects.all()
    if not usuario_tem_permissao_total(request.user):
        imoveis = imoveis.filter(imobiliaria__in=get_imobiliarias_usuario(request.user))
    imovel = get_object_or_404(imoveis, pk=pk)

    if request.method == 'GET':
        vertices = imovel.vertices.values('ordem', 'latitude', 'longitude')
        data = [
            {'ordem': v['ordem'], 'lat': float(v['latitude']), 'lng': float(v['longitude'])}
            for v in vertices
        ]
        return JsonResponse({'imovel_id': pk, 'vertices': data})

    # POST — substitui vértices. D30: exige a permissão de alterar imóvel
    # (superusuário tem todas); o imóvel já está restrito ao escopo acima.
    # Grupo C: além da permissão do modelo, pode_editar na imobiliária do imóvel.
    if not request.user.has_perm('core.change_imovel') or \
            not usuario_pode_editar(request.user, imovel.imobiliaria):
        return JsonResponse({'erro': 'Sem permissão para editar polígonos.'}, status=403)

    try:
        body = json.loads(request.body)
        vertices = body.get('vertices', [])
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'erro': 'JSON inválido.'}, status=400)

    if not isinstance(vertices, list):
        return JsonResponse({'erro': 'Campo "vertices" deve ser uma lista.'}, status=400)

    # Valida e salva
    VerticePoligono.objects.filter(imovel=imovel).delete()
    novos = []
    for i, v in enumerate(vertices):
        try:
            lat = float(v['lat'])
            lng = float(v['lng'])
        except (KeyError, TypeError, ValueError):
            return JsonResponse({'erro': f'Vértice {i} inválido — precisa de lat e lng numéricos.'}, status=400)
        novos.append(VerticePoligono(imovel=imovel, ordem=i, latitude=lat, longitude=lng))

    VerticePoligono.objects.bulk_create(novos)
    return JsonResponse({'ok': True, 'salvos': len(novos)})


@login_required
def api_overlay_loteamento(request, nome):
    """
    GET  → JSON com dados do overlay ativo para o loteamento.
    POST → cria/atualiza overlay (superusuário — D30; multipart com campos + arquivo).
    M-14: Planta baixa como overlay no mapa.

    HU-22: a planta é da imobiliária + loteamento. GET só entrega plantas das
    imobiliárias do usuário (`?imobiliaria=<id>` escolhe entre elas). POST
    grava na imobiliária do campo `imobiliaria`; sem ele, só quando o nome do
    loteamento existe numa única imobiliária.
    """
    import urllib.parse
    nome = urllib.parse.unquote(nome)

    imob_param = request.POST.get('imobiliaria') if request.method == 'POST' else request.GET.get('imobiliaria')
    imob_id = None
    if imob_param:
        try:
            imob_id = int(imob_param)
        except (TypeError, ValueError):
            return JsonResponse({'erro': 'Imobiliária inválida.'}, status=400)

    if request.method == 'GET':
        overlay = _overlay_do_loteamento(
            request.user, nome, imobiliaria_ids=[imob_id] if imob_id else None)
        if not overlay:
            return JsonResponse({'overlay': None})
        return JsonResponse({
            'overlay': {
                'url': request.build_absolute_uri(overlay.imagem.url),
                'bounds': overlay.bounds(),
                'opacidade': overlay.opacidade,
            }
        })

    if not usuario_tem_permissao_total(request.user):
        return JsonResponse({'erro': 'Sem permissão.'}, status=403)

    if request.method == 'POST':
        try:
            lat_sw = float(request.POST.get('lat_sw', ''))
            lng_sw = float(request.POST.get('lng_sw', ''))
            lat_ne = float(request.POST.get('lat_ne', ''))
            lng_ne = float(request.POST.get('lng_ne', ''))
            opacidade = float(request.POST.get('opacidade', '0.7'))
        except (TypeError, ValueError):
            return JsonResponse({'erro': 'Parâmetros inválidos.'}, status=400)

        if imob_id:
            imobiliaria = get_object_or_404(Imobiliaria, pk=imob_id)
        else:
            donas = list(
                Imovel.objects.filter(loteamento__iexact=nome)
                .values_list('imobiliaria_id', flat=True).order_by().distinct()[:2]
            )
            if len(donas) != 1:
                return JsonResponse(
                    {'erro': 'Informe a imobiliária do loteamento (campo "imobiliaria").'}, status=400)
            imobiliaria = get_object_or_404(Imobiliaria, pk=donas[0])

        imagem = request.FILES.get('imagem')
        overlay, created = LoteamentoOverlay.objects.get_or_create(
            imobiliaria=imobiliaria,
            nome_loteamento=nome,
            defaults={'lat_sw': lat_sw, 'lng_sw': lng_sw, 'lat_ne': lat_ne, 'lng_ne': lng_ne,
                      'opacidade': opacidade, 'ativo': True},
        )
        overlay.lat_sw = lat_sw
        overlay.lng_sw = lng_sw
        overlay.lat_ne = lat_ne
        overlay.lng_ne = lng_ne
        overlay.opacidade = opacidade
        overlay.ativo = True
        if imagem:
            overlay.imagem = imagem
        overlay.save()
        return JsonResponse({'ok': True, 'created': created, 'id': overlay.pk})

    return JsonResponse({'erro': 'Método não suportado.'}, status=405)


# =============================================================================
# CONFIGURAÇÕES DO SISTEMA — HUB CENTRALIZADO
# =============================================================================

@login_required
def configuracoes_sistema(request):
    """Hub centralizado de configurações globais da plataforma. Só superusuário (D30)."""
    if not usuario_tem_permissao_total(request.user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    from django.conf import settings as django_settings
    from .models import ParametroSistema
    from notificacoes.models import ConfiguracaoEmail, ConfiguracaoWhatsApp, RegraNotificacao
    from collections import defaultdict

    from core.parametros import get_param

    from core.parametros import CHAVES_SOMENTE_AMBIENTE
    # Modo de teste (D01) vem só do ambiente: não aparece para edição.
    todos = list(ParametroSistema.objects.exclude(chave__in=CHAVES_SOMENTE_AMBIENTE)
                 .order_by('grupo', 'chave'))
    _ordem_grupo = {g: i for i, (g, _) in enumerate(ParametroSistema.GRUPO_CHOICES)}
    por_grupo = defaultdict(list)
    for p in todos:
        por_grupo[p.grupo].append(p)

    twilio_configurado = all(get_param(c, '') for c in (
        'TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_PHONE_NUMBER'))
    brcobranca_url = get_param('BRCOBRANCA_URL', '') or getattr(
        django_settings, 'BRCOBRANCA_URL', 'http://localhost:9292')

    context = {
        'config_email': ConfiguracaoEmail.objects.first(),
        'config_whatsapp': ConfiguracaoWhatsApp.objects.first(),
        'twilio_configurado': twilio_configurado,
        'status_pycobranca': bool(get_param('BRCOBRANCA_URL', '')),
        # Tabela única: ordem dos grupos do cadastro (GRUPO_CHOICES), depois nome.
        'todos_parametros': sorted(todos, key=lambda p: (_ordem_grupo.get(p.grupo, 99), p.grupo, p.chave)),
        'params_twilio': por_grupo.get(ParametroSistema.GRUPO_TWILIO, []),
        'params_pycobranca': por_grupo.get(ParametroSistema.GRUPO_PYCOBRANCA, []),
        'params_portal': por_grupo.get(ParametroSistema.GRUPO_PORTAL, []),
        'params_notif': por_grupo.get(ParametroSistema.GRUPO_NOTIFICACAO, []),
        'params_tarefa': por_grupo.get(ParametroSistema.GRUPO_TAREFA, []),
        'jobs_agendados': _jobs_para_tela(),
        'regras_notificacao': RegraNotificacao.objects.filter(ativo=True).order_by('nome')[:10],
        'brcobranca_url': brcobranca_url,
        'brcobranca_ok': False,
    }
    return render(request, 'core/configuracoes_sistema.html', context)


def _jobs_para_tela():
    """Lista de jobs do sistema (core/agendamento.py) para o painel Agendamento."""
    from core import agendamento
    return [{'codigo': j.codigo, 'nome': j.nome, 'descricao': j.descricao, 'metodo': j.metodo,
             'caminho': j.caminho, 'agenda': agendamento.descrever_agenda(j.agenda),
             'exige': ', '.join(j.exige)} for j in agendamento.JOBS]


def _sem_permissao_parametros(request):
    """
    Parâmetros do sistema (SITE_URL, motor de boletos, SMTP, tokens) só para o
    superusuário (D30), como a tela de configurações: quem troca o SITE_URL
    desvia os links de senha e de confirmação enviados aos compradores.
    """
    if usuario_tem_permissao_total(request.user):
        return None
    return JsonResponse({'sucesso': False, 'erro': 'Sem permissão.'}, status=403)


# Palavras que marcam um parâmetro como segredo, além do tipo "Senha / Token".
_PALAVRAS_SEGREDO = ('PASSWORD', 'SENHA', 'SECRET', 'TOKEN', 'API_KEY', 'PRIVATE')
MASCARA_SEGREDO = '********'


def _parametro_e_segredo(chave, tipo):
    from .models import ParametroSistema
    chave = (chave or '').upper()
    return tipo == ParametroSistema.TIPO_SECRET or any(p in chave for p in _PALAVRAS_SEGREDO)


def _gravar_parametro(param, valor, apagar=False):
    """Valida pelo domínio, grava e já aplica no processo atual (o cache dos
    outros processos expira em até 5 min). Levanta ValidationError."""
    from core.parametros import invalidar_cache, _aplicar_parametros
    param.definir_valor(valor, apagar=apagar)
    param.modificado_manualmente = True
    param.save()
    invalidar_cache()
    _aplicar_parametros({param.chave: param})


def _resposta_parametro(param, mensagem):
    """Nunca devolve o valor de um segredo: só se está definido."""
    dados = {'sucesso': True, 'mensagem': mensagem, 'definido': param.definido}
    if param.tipo != param.TIPO_SECRET:
        dados['valor'] = param.valor
    return JsonResponse(dados)


@login_required
@require_http_methods(['POST'])
def api_parametros_salvar_grupo(request):
    """
    POST /core/api/parametros/ — altera o valor de vários parâmetros que já
    existem. Não cria parâmetros nem muda grupo ou domínio (são do sistema);
    segredo vazio mantém o valor atual.
    """
    from django.core.exceptions import ValidationError
    from .models import ParametroSistema
    negado = _sem_permissao_parametros(request)
    if negado:
        return negado
    try:
        data = json.loads(request.body)
    except ValueError:
        return JsonResponse({'sucesso': False, 'erro': 'Formato inválido.'}, status=400)
    parametros = data.get('parametros', {})
    if not isinstance(parametros, dict):
        return JsonResponse({'sucesso': False, 'erro': 'Formato inválido.'}, status=400)
    from core.parametros import CHAVES_SOMENTE_AMBIENTE
    existentes = {p.chave: p for p in ParametroSistema.objects.filter(chave__in=list(parametros))
                  .exclude(chave__in=CHAVES_SOMENTE_AMBIENTE)}
    desconhecidos = sorted(set(parametros) - set(existentes))
    if desconhecidos:
        return JsonResponse({'sucesso': False,
                             'erro': 'Parâmetro inexistente: ' + ', '.join(desconhecidos)}, status=400)
    erros = {}
    salvos = 0
    for chave, valor in parametros.items():
        param = existentes[chave]
        if param.tipo == param.TIPO_SECRET and not str(valor or '').strip():
            continue
        try:
            _gravar_parametro(param, valor)
            salvos += 1
        except ValidationError as e:
            erros[chave] = ' '.join(e.messages)
    if erros:
        return JsonResponse({'sucesso': False, 'erro': 'Valor inválido.', 'erros': erros}, status=400)
    return JsonResponse({'sucesso': True, 'mensagem': f'{salvos} parâmetro(s) salvos.'})


@login_required
@require_http_methods(['PATCH'])
def api_parametro_atualizar(request, parametro_id):
    """
    PATCH /core/api/parametros/<id>/ — altera só o valor, validado pelo
    domínio. ``{"valor": "..."}``; segredo: ``{"apagar": true}`` apaga.
    """
    from django.core.exceptions import ValidationError
    from .models import ParametroSistema
    negado = _sem_permissao_parametros(request)
    if negado:
        return negado
    from core.parametros import CHAVES_SOMENTE_AMBIENTE
    param = get_object_or_404(ParametroSistema.objects.exclude(chave__in=CHAVES_SOMENTE_AMBIENTE),
                              pk=parametro_id)
    try:
        data = json.loads(request.body)
    except ValueError:
        return JsonResponse({'sucesso': False, 'erro': 'Formato inválido.'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'sucesso': False, 'erro': 'Formato inválido.'}, status=400)
    apagar = data.get('apagar') is True
    try:
        _gravar_parametro(param, data.get('valor', ''), apagar=apagar)
    except ValidationError as e:
        return JsonResponse({'sucesso': False, 'erro': ' '.join(e.messages)}, status=400)
    acao = 'apagado' if apagar else 'salvo'
    return _resposta_parametro(param, f'{param.chave} {acao}.')


@login_required
@require_http_methods(['POST'])
def api_testar_twilio(request):
    """
    POST /core/api/parametros/testar-twilio/ — confere as credenciais Twilio
    consultando a própria conta (não envia SMS nem gera custo).
    """
    from core.parametros import get_param
    negado = _sem_permissao_parametros(request)
    if negado:
        return negado
    sid = get_param('TWILIO_ACCOUNT_SID', '')
    token = get_param('TWILIO_AUTH_TOKEN', '')
    if not sid or not token:
        return JsonResponse({'sucesso': False,
                             'erro': 'Preencha TWILIO_ACCOUNT_SID e TWILIO_AUTH_TOKEN.'}, status=400)
    try:
        from twilio.rest import Client
        from twilio.base.exceptions import TwilioRestException
    except ImportError:
        return JsonResponse({'sucesso': False, 'erro': 'Biblioteca Twilio não instalada.'}, status=500)
    try:
        conta = Client(sid, token).api.v2010.accounts(sid).fetch()
    except TwilioRestException as e:
        if e.status == 401:
            return JsonResponse({'sucesso': False,
                                 'erro': 'O Twilio recusou as credenciais: confira o Account SID e o Auth Token.'})
        return JsonResponse({'sucesso': False, 'erro': f'Twilio respondeu {e.status} (código {e.code}).'})
    except Exception as e:  # rede, DNS, tempo esgotado
        logger.warning('Teste Twilio sem resposta: %s', e.__class__.__name__)
        return JsonResponse({'sucesso': False, 'erro': 'Sem resposta do Twilio. Tente de novo em instantes.'})
    ativa = getattr(conta, 'status', '') == 'active'
    mensagem = 'Conexão OK: a conta Twilio está ativa.' if ativa else \
        f'Credenciais aceitas, mas a conta está "{getattr(conta, "status", "?")}".'
    return JsonResponse({'sucesso': ativa, 'mensagem': mensagem, 'erro': None if ativa else mensagem})


@login_required
@require_http_methods(['GET'])
def api_parametros_exportar(request):
    """
    GET /core/api/parametros/exportar/ — exporta os ParametroSistema como JSON.
    Senhas e tokens saem mascarados: o arquivo baixado não carrega segredos.
    """
    from .models import ParametroSistema
    from django.http import HttpResponse
    import datetime
    negado = _sem_permissao_parametros(request)
    if negado:
        return negado
    params = list(
        ParametroSistema.objects.values('chave', 'valor', 'tipo', 'grupo', 'descricao', 'modificado_manualmente')
    )
    for p in params:
        if p['valor'] and _parametro_e_segredo(p['chave'], p['tipo']):
            p['valor'] = MASCARA_SEGREDO
    payload = {
        'exportado_em': datetime.datetime.now(datetime.UTC).isoformat().replace('+00:00', 'Z'),
        'total': len(params),
        'parametros': params,
    }
    response = HttpResponse(
        json.dumps(payload, indent=2, ensure_ascii=False),
        content_type='application/json',
    )
    response['Content-Disposition'] = 'attachment; filename="config_sistema.json"'
    return response


# ─── Painel de Custos de IA ────────────────────────────────────────────────

@login_required
@requer_permissao_total
def ia_custos(request):
    """Painel de controle de uso e custo das APIs de IA."""
    from .models import RegistroUsoIA
    from django.db.models import Sum, Count
    from django.db.models.functions import TruncDate
    from datetime import date, timedelta
    from decimal import Decimal

    periodo = int(request.GET.get('periodo', 30))
    data_inicio = date.today() - timedelta(days=periodo - 1)
    qs = RegistroUsoIA.objects.filter(criado_em__date__gte=data_inicio)

    # Cards de resumo
    totais = qs.aggregate(
        total_custo=Sum('custo_usd'),
        total_chamadas=Count('id'),
        total_tokens_input=Sum('tokens_input'),
        total_tokens_output=Sum('tokens_output'),
    )
    total_custo = totais['total_custo'] or Decimal('0')
    total_chamadas = totais['total_chamadas'] or 0
    total_tokens = (totais['total_tokens_input'] or 0) + (totais['total_tokens_output'] or 0)

    # Distribuição por modelo
    por_modelo = list(
        qs.values('modelo')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('-custo')
    )

    # Distribuição por operação
    por_operacao = list(
        qs.values('operacao')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('-custo')
    )

    # Tendência diária
    tendencia = list(
        qs.annotate(dia=TruncDate('criado_em'))
        .values('dia')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('dia')
    )

    # Últimas 20 operações
    recentes = qs.select_related('usuario').order_by('-criado_em')[:20]

    context = {
        'periodo': periodo,
        'data_inicio': data_inicio,
        'total_custo': total_custo,
        'total_chamadas': total_chamadas,
        'total_tokens': total_tokens,
        'por_modelo': por_modelo,
        'por_operacao': por_operacao,
        'tendencia': tendencia,
        'recentes': recentes,
    }
    return render(request, 'core/ia_custos.html', context)


@login_required
@require_http_methods(['GET'])
@requer_permissao_total
def api_ia_custos_dados(request):
    """GET /core/ia/custos/dados/ — JSON para os gráficos do painel IA."""
    from .models import RegistroUsoIA
    from django.db.models import Sum, Count
    from django.db.models.functions import TruncDate
    from datetime import date, timedelta

    periodo = int(request.GET.get('periodo', 30))
    data_inicio = date.today() - timedelta(days=periodo - 1)
    qs = RegistroUsoIA.objects.filter(criado_em__date__gte=data_inicio)

    por_modelo = list(
        qs.values('modelo')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('-custo')
    )
    por_operacao = list(
        qs.values('operacao')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('-custo')
    )
    tendencia = list(
        qs.annotate(dia=TruncDate('criado_em'))
        .values('dia')
        .annotate(custo=Sum('custo_usd'), chamadas=Count('id'))
        .order_by('dia')
    )

    payload = {
        'por_modelo': [
            {'modelo': r['modelo'], 'custo': float(r['custo'] or 0), 'chamadas': r['chamadas']}
            for r in por_modelo
        ],
        'por_operacao': [
            {'operacao': r['operacao'], 'custo': float(r['custo'] or 0), 'chamadas': r['chamadas']}
            for r in por_operacao
        ],
        'tendencia': [
            {'dia': r['dia'].isoformat(), 'custo': float(r['custo'] or 0), 'chamadas': r['chamadas']}
            for r in tendencia
        ],
    }
    return JsonResponse(payload)


# ─── Configuração Gráfica de Tokens ────────────────────────────────────────

@login_required
@requer_permissao_total
def ia_tokens_config(request):
    """Tela gráfica de configuração de cotas de tokens por modelo."""
    from .models import LimiteUsoIA, RegistroUsoIA
    from core.services.ia_monitor import consumo_periodo, get_cotacao_usd_brl
    from django.db.models import Sum
    from datetime import date

    try:
        cotacao = get_cotacao_usd_brl()
    except Exception:
        cotacao = 5.80

    # Tabela de preços: (input USD/MTok, output USD/MTok)
    precos_map = {
        'gemini-2.0-flash':          (0.0,    0.0),
        'claude-haiku-4-5-20251001': (1.00,   5.00),
        'claude-sonnet-5':           (3.00,  15.00),
        'claude-sonnet-4-6':         (3.00,  15.00),  # legado
        'claude-opus-4-8':           (5.00,  25.00),
    }

    # Estilo visual por modelo (card, badge, rótulo e ícone do tier)
    estilo_map = {
        'gemini-2.0-flash':          ('card-gemini', 'badge-free',  'GRATUITO',      'fas fa-leaf'),
        'claude-haiku-4-5-20251001': ('card-haiku',  'badge-cheap', 'ECONÔMICO',     'fas fa-bolt'),
        'claude-sonnet-5':           ('card-sonnet', 'badge-mid',   'INTERMEDIÁRIO', 'fas fa-star'),
        'claude-sonnet-4-6':         ('card-sonnet', 'badge-mid',   'INTERMEDIÁRIO', 'fas fa-star'),
        'claude-opus-4-8':           ('card-opus',   'badge-prem',  'PREMIUM',       'fas fa-crown'),
    }
    _estilo_default = ('card-opus', 'badge-prem', 'PREMIUM', 'fas fa-crown')

    inicio = date.today().replace(day=1)
    modelos_data = []
    for modelo in _MODELOS_IA:
        preco_in, preco_out = precos_map.get(modelo, (0.0, 0.0))
        consumo_tokens = consumo_periodo('MENSAL', modelo=modelo, tipo_limite='TOKENS')

        # Custo real do mês para este modelo
        agg = RegistroUsoIA.objects.filter(
            criado_em__date__gte=inicio, modelo=modelo,
        ).aggregate(custo=Sum('custo_usd'))
        custo_usd = float(agg['custo'] or 0)

        # Limites configurados (mensal tokens e mensal R$)
        lim_token = LimiteUsoIA.objects.filter(
            tipo_escopo='MODELO', escopo_valor=modelo,
            tipo_limite='TOKENS', periodo='MENSAL', ativo=True,
        ).first()
        lim_reais = LimiteUsoIA.objects.filter(
            tipo_escopo='MODELO', escopo_valor=modelo,
            tipo_limite='REAIS', periodo='MENSAL', ativo=True,
        ).first()

        limite_tokens = float(lim_token.valor_limite) if lim_token else None
        limite_reais_val = float(lim_reais.valor_limite) if lim_reais else None
        pct_tokens = min(100, int(consumo_tokens / limite_tokens * 100)) if limite_tokens else 0

        card_class, badge_class, badge_lbl, tier_icon = estilo_map.get(modelo, _estilo_default)

        modelos_data.append({
            'modelo': modelo,
            'card_class': card_class,
            'badge_class': badge_class,
            'badge_lbl': badge_lbl,
            'tier_icon': tier_icon,
            'preco_in': preco_in,
            'preco_out': preco_out,
            'preco_in_brl': round(preco_in * cotacao, 4),
            'preco_out_brl': round(preco_out * cotacao, 4),
            'gratuito': preco_in == 0 and preco_out == 0,
            'consumo_tokens': int(consumo_tokens),
            'custo_usd': round(custo_usd, 4),
            'custo_brl': round(custo_usd * cotacao, 2),
            'limite_tokens': limite_tokens,
            'limite_reais': limite_reais_val,
            'pct_tokens': pct_tokens,
            'lim_token_pk': lim_token.pk if lim_token else '',
            'lim_reais_pk': lim_reais.pk if lim_reais else '',
        })

    return render(request, 'core/ia_tokens_config.html', {
        'modelos_data': modelos_data,
        'cotacao_usd_brl': cotacao,
        'periodo_choices': LimiteUsoIA.PERIODO_CHOICES,
    })


# ─── Configuração de Limites de Uso de IA ──────────────────────────────────

_MODELOS_IA = [
    'claude-haiku-4-5-20251001',
    'claude-sonnet-4-6',
    'claude-opus-4-8',
    'gemini-2.0-flash',
]
_OPERACOES_IA = ['IMPORTACAO_PDF', 'CHATBOT_INTENT', 'CHATBOT_HUMANIZE']

# Preços de referência USD/MTok para exibição na tela — (input, output)
_PRECOS_REFERENCIA = [
    {'modelo': 'gemini-2.0-flash',          'input': 0.00,  'output': 0.00,  'obs': 'Gratuito (cota diária)'},
    {'modelo': 'claude-haiku-4-5-20251001', 'input': 1.00,  'output': 5.00,  'obs': ''},
    {'modelo': 'claude-sonnet-4-6',         'input': 3.00,  'output': 15.00, 'obs': ''},
    {'modelo': 'claude-opus-4-8',           'input': 5.00,  'output': 25.00, 'obs': 'Máximo custo'},
]


@login_required
@requer_permissao_total
def ia_limites(request):
    """Tela de configuração de limites de uso de IA com período configurável."""
    from .models import LimiteUsoIA
    from core.services.ia_monitor import consumo_periodo, get_cotacao_usd_brl

    try:
        cotacao = get_cotacao_usd_brl()
    except Exception:
        cotacao = 5.80

    limites_raw = LimiteUsoIA.objects.all()
    limites_com_consumo = []
    for lim in limites_raw:
        if lim.tipo_escopo == LimiteUsoIA.ESCOPO_MODELO:
            atual = consumo_periodo(lim.periodo, modelo=lim.escopo_valor, tipo_limite=lim.tipo_limite)
        else:
            atual = consumo_periodo(lim.periodo, operacao=lim.escopo_valor, tipo_limite=lim.tipo_limite)
        pct = min(100, int(atual / float(lim.valor_limite) * 100)) if lim.valor_limite else 0
        limites_com_consumo.append({
            'limite': lim,
            'consumido': atual,
            'percentual': pct,
        })

    # Enriquecer preços de referência com valor em R$
    precos_ref = []
    for p in _PRECOS_REFERENCIA:
        precos_ref.append({
            **p,
            'input_brl':  round(p['input']  * cotacao, 4),
            'output_brl': round(p['output'] * cotacao, 4),
        })

    return render(request, 'core/ia_limites.html', {
        'limites_com_consumo': limites_com_consumo,
        'modelos': _MODELOS_IA,
        'operacoes': _OPERACOES_IA,
        'periodo_choices': LimiteUsoIA.PERIODO_CHOICES,
        'cotacao_usd_brl': cotacao,
        'precos_ref': precos_ref,
    })


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_limite_salvar(request):
    """Cria ou atualiza um LimiteUsoIA."""
    from .models import LimiteUsoIA
    from decimal import Decimal as _Decimal, InvalidOperation

    pk = request.POST.get('pk', '').strip()
    tipo_escopo = request.POST.get('tipo_escopo', '').strip()
    escopo_valor = request.POST.get('escopo_valor', '').strip()
    tipo_limite = request.POST.get('tipo_limite', '').strip()
    periodo = request.POST.get('periodo', LimiteUsoIA.PERIODO_MENSAL).strip()
    valor_str = request.POST.get('valor_limite', '').replace(',', '.').strip()
    ativo = request.POST.get('ativo', 'true') != 'false'

    if not all([tipo_escopo, escopo_valor, tipo_limite, periodo, valor_str]):
        messages.error(request, 'Preencha todos os campos.')
        return redirect('core:ia_limites')

    try:
        valor = _Decimal(valor_str)
        if valor <= 0:
            raise ValueError('Valor deve ser positivo.')
    except (InvalidOperation, ValueError) as exc:
        messages.error(request, f'Valor inválido: {exc}')
        return redirect('core:ia_limites')

    try:
        if pk:
            updated = LimiteUsoIA.objects.filter(pk=pk).update(
                tipo_escopo=tipo_escopo, escopo_valor=escopo_valor,
                tipo_limite=tipo_limite, periodo=periodo,
                valor_limite=valor, ativo=ativo,
            )
            if updated:
                messages.success(request, 'Limite atualizado com sucesso.')
            else:
                messages.warning(request, 'Limite não encontrado.')
        else:
            _, created = LimiteUsoIA.objects.update_or_create(
                tipo_escopo=tipo_escopo,
                escopo_valor=escopo_valor,
                tipo_limite=tipo_limite,
                periodo=periodo,
                defaults={'valor_limite': valor, 'ativo': ativo},
            )
            messages.success(request, 'Limite criado.' if created else 'Limite atualizado.')
    except Exception as exc:
        messages.error(request, f'Erro ao salvar limite: {exc}')

    return redirect('core:ia_limites')


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_limite_excluir(request, pk):
    """Remove um LimiteUsoIA."""
    from .models import LimiteUsoIA
    LimiteUsoIA.objects.filter(pk=pk).delete()
    messages.success(request, 'Limite removido.')
    return redirect('core:ia_limites')


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_limite_toggle(request, pk):
    """Ativa/desativa um LimiteUsoIA sem excluir."""
    from .models import LimiteUsoIA
    lim = LimiteUsoIA.objects.filter(pk=pk).first()
    if lim:
        lim.ativo = not lim.ativo
        lim.save(update_fields=['ativo'])
        estado = 'ativado' if lim.ativo else 'desativado'
        messages.success(request, f'Limite {estado}.')
    return redirect('core:ia_limites')


@login_required
def auditoria_log(request):
    """GET /auditoria/ — lista os últimos 200 eventos de auditoria.

    D30: superusuário ou quem recebeu a permissão Django de ver o log
    (`core.view_logauditoria`) — base para um perfil de auditoria.
    """
    if not request.user.has_perm('core.view_logauditoria'):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied

    acao_filter = request.GET.get('acao', '')
    logs = LogAuditoria.objects.select_related('usuario').order_by('-timestamp')
    if acao_filter:
        logs = logs.filter(acao=acao_filter)
    logs = logs[:200]

    return render(request, 'core/auditoria_log.html', {
        'logs': logs,
        'acao_filter': acao_filter,
        'acoes': LogAuditoria.ACOES,
    })


@login_required
def api_cotacao_usd_brl(request):
    """GET /core/ia/cotacao/ — retorna cotação USD→BRL atual."""
    from core.services.ia_monitor import get_cotacao_usd_brl
    try:
        cotacao = get_cotacao_usd_brl()
        return JsonResponse({'cotacao': cotacao, 'status': 'ok'})
    except Exception as exc:
        return JsonResponse({'cotacao': 5.80, 'status': 'fallback', 'erro': str(exc)})


# =============================================================================
# 35.2 — Desbloqueio Manual de Crédito
# =============================================================================

@login_required
def comprador_desbloquear(request, pk):
    """Desbloqueio manual de crédito (somente superuser)."""
    from django.core.exceptions import PermissionDenied
    from core.models import registrar_auditoria
    if not request.user.is_superuser:
        raise PermissionDenied
    comprador = get_object_or_404(Comprador, pk=pk)
    comprador.bloqueio_credito = False
    comprador.bloqueio_credito_motivo = ''
    comprador.bloqueio_credito_em = None
    comprador.save(update_fields=['bloqueio_credito', 'bloqueio_credito_motivo', 'bloqueio_credito_em'])
    registrar_auditoria(
        request, 'DESBLOQUEIO_CREDITO', 'Comprador', pk,
        f'Desbloqueio manual de {comprador.nome}'
    )
    messages.success(request, f'{comprador.nome} desbloqueado com sucesso.')
    return redirect('core:editar_comprador', pk=pk)


@login_required
def api_comprador_status(request, pk):
    """GET /core/api/compradores/<pk>/status/ — retorna bloqueio_credito para o wizard."""
    comprador = get_object_or_404(compradores_visiveis(request.user), pk=pk)
    return JsonResponse({
        'bloqueio_credito': comprador.bloqueio_credito,
        'motivo': comprador.bloqueio_credito_motivo or '',
        'bloqueio_em': comprador.bloqueio_credito_em.strftime('%d/%m/%Y') if comprador.bloqueio_credito_em else '',
        'nome': comprador.nome,
    })


# =============================================================================
# 35.6 — Widget de IA no Dashboard
# =============================================================================

@login_required
@requer_permissao_total
def api_ia_status_widget(request):
    """GET /core/ia/status-widget/ — custo mês atual, limites, alertas ≥ 80%."""
    from datetime import date
    from .models import RegistroUsoIA, LimiteUsoIA
    from django.db.models import Sum as DbSum

    hoje = date.today()
    inicio_mes = hoje.replace(day=1)

    custo_mes = RegistroUsoIA.objects.filter(
        criado_em__date__gte=inicio_mes
    ).aggregate(total=DbSum('custo_usd'))['total'] or 0

    alertas = []
    for lim in LimiteUsoIA.objects.filter(ativo=True):
        try:
            from datetime import timedelta
            if lim.periodo == 'MENSAL':
                data_inicio = inicio_mes
            elif lim.periodo == 'SEMANAL':
                data_inicio = hoje - timedelta(days=hoje.weekday())
            else:
                data_inicio = hoje

            qs = RegistroUsoIA.objects.filter(criado_em__date__gte=data_inicio)
            if lim.tipo_escopo == 'MODELO' and lim.escopo_valor:
                qs = qs.filter(modelo=lim.escopo_valor)
            elif lim.tipo_escopo == 'OPERACAO' and lim.escopo_valor:
                qs = qs.filter(operacao=lim.escopo_valor)

            if lim.tipo_limite == 'TOKENS':
                agg = qs.aggregate(ti=DbSum('tokens_input'), to=DbSum('tokens_output'))
                consumo = (agg['ti'] or 0) + (agg['to'] or 0)
            else:
                consumo = float(qs.aggregate(t=DbSum('custo_usd'))['t'] or 0)

            limite_val = float(lim.valor_limite)
            pct = round(consumo / limite_val * 100, 1) if limite_val > 0 else 0
            if pct >= 80:
                alertas.append({'descricao': str(lim), 'pct': pct})
        except Exception:
            pass

    return JsonResponse({
        'custo_mes_usd': round(float(custo_mes), 4),
        'alertas_ativos': alertas,
        'alertas_count': len(alertas),
    })


# =============================================================================
# WORKFLOW DE IA (CASCADE DE MODELOS CONFIGURÁVEL)
# =============================================================================

_DEFAULT_WORKFLOW_TIERS = [
    ('claude-haiku-4-5-20251001', 1),
    ('claude-sonnet-4-6',         2),
    ('claude-opus-4-8',           3),
]

_MODELOS_WORKFLOW = [
    ('claude-haiku-4-5-20251001', 'Claude Haiku 4.5',   1.00,  5.00),
    ('claude-sonnet-4-6',         'Claude Sonnet 4.6',  3.00, 15.00),
    ('claude-opus-4-8',           'Claude Opus 4.8',    5.00, 25.00),
]


@login_required
@requer_permissao_total
def ia_workflow_list(request):
    from .models import WorkflowIA
    workflows = WorkflowIA.objects.prefetch_related('tiers').order_by('-ativo', 'nome')
    return render(request, 'core/ia_workflow_list.html', {'workflows': workflows})


@login_required
@require_http_methods(['GET', 'POST'])
@requer_permissao_total
def ia_workflow_novo(request):
    from .models import WorkflowIA, WorkflowIATier
    if request.method == 'POST':
        nome = request.POST.get('nome', '').strip() or 'Novo Workflow'
        wf = WorkflowIA.objects.create(nome=nome, descricao='')
        for modelo, ordem in _DEFAULT_WORKFLOW_TIERS:
            WorkflowIATier.objects.create(workflow=wf, modelo=modelo, ordem=ordem)
        messages.success(request, f'Workflow "{wf.nome}" criado.')
        return redirect('core:ia_workflow_editar', pk=wf.pk)
    return render(request, 'core/ia_workflow_list.html', {
        'workflows': WorkflowIA.objects.prefetch_related('tiers').order_by('-ativo', 'nome'),
        'show_novo_form': True,
    })


@login_required
@requer_permissao_total
def ia_workflow_editar(request, pk):
    from .models import WorkflowIA
    wf = get_object_or_404(WorkflowIA, pk=pk)
    if request.method == 'POST':
        wf.nome = request.POST.get('nome', wf.nome).strip() or wf.nome
        wf.descricao = request.POST.get('descricao', wf.descricao).strip()
        wf.save(update_fields=['nome', 'descricao'])
        messages.success(request, 'Workflow atualizado.')
        return redirect('core:ia_workflow_editar', pk=wf.pk)
    tiers = list(wf.tiers.order_by('ordem'))
    return render(request, 'core/ia_workflow_editar.html', {
        'wf': wf,
        'tiers': tiers,
        'modelos_workflow': _MODELOS_WORKFLOW,
    })


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_workflow_ativar(request, pk):
    from .models import WorkflowIA
    wf = get_object_or_404(WorkflowIA, pk=pk)
    wf.ativar()
    return JsonResponse({'status': 'ok', 'nome': wf.nome})


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_workflow_excluir(request, pk):
    from .models import WorkflowIA
    wf = get_object_or_404(WorkflowIA, pk=pk)
    if wf.ativo:
        return JsonResponse(
            {'status': 'erro', 'msg': 'Desative o workflow antes de excluí-lo.'}, status=400
        )
    wf.delete()
    return JsonResponse({'status': 'ok'})


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_workflow_desativar(request, pk):
    from .models import WorkflowIA
    wf = get_object_or_404(WorkflowIA, pk=pk)
    wf.desativar()
    return JsonResponse({'status': 'ok'})


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_workflow_tiers_salvar(request, pk):
    import json as _json
    from django.db import transaction
    from .models import WorkflowIA, WorkflowIATier
    wf = get_object_or_404(WorkflowIA, pk=pk)
    try:
        payload = _json.loads(request.body)
        tiers_data = payload.get('tiers', [])
    except (ValueError, AttributeError):
        return JsonResponse({'status': 'erro', 'msg': 'Payload inválido.'}, status=400)
    valid_models = {m[0] for m in WorkflowIATier.MODELO_CHOICES}
    with transaction.atomic():
        wf.tiers.all().delete()
        for idx, t in enumerate(tiers_data, start=1):
            modelo = str(t.get('modelo', '')).strip()
            if modelo and modelo in valid_models:
                WorkflowIATier.objects.create(
                    workflow=wf,
                    modelo=modelo,
                    ordem=idx,
                    habilitado=bool(t.get('habilitado', True)),
                )
    return JsonResponse({'status': 'ok', 'count': wf.tiers.count()})


@login_required
@require_http_methods(['POST'])
@requer_permissao_total
def ia_workflow_tiers_reordenar(request, pk):
    import json as _json
    from django.db import transaction
    from .models import WorkflowIA, WorkflowIATier
    wf = get_object_or_404(WorkflowIA, pk=pk)
    try:
        ids = _json.loads(request.body).get('ids', [])
        ids = [int(i) for i in ids]
    except (ValueError, AttributeError, TypeError):
        return JsonResponse({'status': 'erro', 'msg': 'IDs inválidos.'}, status=400)
    with transaction.atomic():
        # Offset temporário para evitar violação unique_together ao reordenar
        offset = 10000
        from django.db.models import F
        for tier_id in ids:
            WorkflowIATier.objects.filter(pk=tier_id, workflow=wf).update(ordem=F('ordem') + offset)
        for idx, tier_id in enumerate(ids, start=1):
            WorkflowIATier.objects.filter(pk=tier_id, workflow=wf).update(ordem=idx)
    return JsonResponse({'status': 'ok'})


# =============================================================================
# API — Comprador (CRUD)
# =============================================================================

def _serializar_comprador(c):
    return {
        'id': c.id,
        'tipo_pessoa': c.tipo_pessoa,
        'nome': c.nome,
        # PF
        'cpf': c.cpf or '',
        'rg': c.rg,
        'data_nascimento': c.data_nascimento.isoformat() if c.data_nascimento else None,
        'estado_civil': c.estado_civil,
        'profissao': c.profissao,
        # PJ
        'cnpj': c.cnpj or '',
        'nome_fantasia': c.nome_fantasia,
        'inscricao_estadual': c.inscricao_estadual,
        'inscricao_municipal': c.inscricao_municipal,
        'responsavel_legal': c.responsavel_legal,
        'responsavel_cpf': c.responsavel_cpf,
        # Endereço
        'cep': c.cep,
        'logradouro': c.logradouro,
        'numero': c.numero,
        'complemento': c.complemento,
        'bairro': c.bairro,
        'cidade': c.cidade,
        'estado': c.estado,
        # Contato
        'telefone': c.telefone,
        'celular': c.celular,
        'email': c.email,
        'notificar_email': c.notificar_email,
        'notificar_sms': c.notificar_sms,
        'notificar_whatsapp': c.notificar_whatsapp,
        # Cônjuge
        'conjuge_nome': c.conjuge_nome,
        'conjuge_cpf': c.conjuge_cpf,
        'conjuge_rg': c.conjuge_rg,
        # Outros
        'observacoes': c.observacoes,
        'bloqueio_credito': c.bloqueio_credito,
        'ativo': c.ativo,
        'criado_em': c.criado_em.isoformat() if c.criado_em else None,
        'atualizado_em': c.atualizado_em.isoformat() if c.atualizado_em else None,
    }


@login_required
@require_http_methods(['GET', 'POST'])
def api_compradores(request):
    """Lista ou cria compradores. GET aceita ?q= para busca por nome/CPF/CNPJ/email."""
    if request.method == 'GET':
        try:
            qs = compradores_visiveis(
                request.user, Comprador.objects.filter(ativo=True)
            ).order_by('nome')
            q = request.GET.get('q', '').strip()
            if q:
                from django.db.models import Q as _Q
                qs = qs.filter(
                    _Q(nome__icontains=q) |
                    _Q(cpf__icontains=q) |
                    _Q(cnpj__icontains=q) |
                    _Q(email__icontains=q) |
                    _Q(celular__icontains=q)
                )
            total = qs.count()
            page = max(1, int(request.GET.get('page', 1)))
            page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
            start = (page - 1) * page_size
            compradores = [_serializar_comprador(c) for c in qs[start:start + page_size]]
            return JsonResponse({
                'status': 'success',
                'total': total,
                'page': page,
                'page_size': page_size,
                'compradores': compradores,
            })
        except Exception as e:
            logger.exception('api_compradores GET: %s', e)
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

    # POST — criar
    try:
        data = json.loads(request.body)
        imobs_vinculo, erro = _imobiliarias_vinculo_api(request.user, data)
        if erro:
            return JsonResponse({'status': 'error', 'message': erro}, status=400)
        with transaction.atomic():
            comprador = _criar_comprador_api(data)
            for imob in imobs_vinculo:
                vincular_comprador_imobiliaria(comprador, imob, origem=CompradorImobiliaria.ORIGEM_CADASTRO)
        return JsonResponse({'status': 'success', 'comprador': _serializar_comprador(comprador)}, status=201)
    except Exception as e:
        logger.exception('api_compradores POST: %s', e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


def _imobiliarias_vinculo_api(user, data):
    """D17: imobiliárias a vincular no cadastro via API → (lista, erro).

    `imobiliarias` (lista de ids) ou `imobiliaria_id`, sempre dentro do escopo
    do usuário. Sem informar: automático se o usuário tem uma só; obrigatório
    se tem várias. Só o superusuário pode cadastrar sem vínculo (D30).
    """
    # Grupo C: o vínculo (e o cadastro) só em imobiliária com pode_editar.
    from core.models import get_imobiliarias_editaveis
    escopo = get_imobiliarias_editaveis(user)
    ids = data.get('imobiliarias')
    if ids is None and data.get('imobiliaria_id') not in (None, ''):
        ids = [data.get('imobiliaria_id')]
    if ids:
        if not isinstance(ids, (list, tuple)):
            ids = [ids]
        try:
            ids = {int(i) for i in ids}
        except (TypeError, ValueError):
            return [], 'Imobiliária inválida.'
        imobs = list(escopo.filter(pk__in=ids))
        if len(imobs) != len(ids):
            return [], 'Imobiliária não encontrada ou fora do seu acesso.'
        return imobs, None
    if usuario_tem_permissao_total(user):
        return [], None
    imobs = list(escopo[:2])
    if len(imobs) == 1:
        return imobs, None
    if not imobs:
        return [], ('Seu usuário não pode cadastrar em nenhuma imobiliária (sem acesso '
                    'ou só leitura). Peça ao administrador permissão de edição antes de '
                    'cadastrar compradores.')
    return [], 'Informe a imobiliária do comprador (campo "imobiliarias").'


def _negar_comprador_json(request, comprador):
    logger.warning('API comprador: escrita negada (usuario=%s comprador=%s %s)',
                   request.user.pk, comprador.pk, request.method)
    return JsonResponse({'status': 'error',
                         'message': 'Você não tem permissão para alterar este comprador.'}, status=403)


def _criar_comprador_api(data):
    comprador = Comprador.objects.create(
        tipo_pessoa=data.get('tipo_pessoa', 'PF'),
        nome=data.get('nome', ''),
        cpf=data.get('cpf') or None,
        rg=data.get('rg', ''),
        data_nascimento=data.get('data_nascimento') or None,
        estado_civil=data.get('estado_civil', ''),
        profissao=data.get('profissao', ''),
        cnpj=data.get('cnpj') or None,
        nome_fantasia=data.get('nome_fantasia', ''),
        inscricao_estadual=data.get('inscricao_estadual', ''),
        inscricao_municipal=data.get('inscricao_municipal', ''),
        responsavel_legal=data.get('responsavel_legal', ''),
        responsavel_cpf=data.get('responsavel_cpf', ''),
        cep=data.get('cep', ''),
        logradouro=data.get('logradouro', ''),
        numero=data.get('numero', ''),
        complemento=data.get('complemento', ''),
        bairro=data.get('bairro', ''),
        cidade=data.get('cidade', ''),
        estado=data.get('estado', ''),
        telefone=data.get('telefone', ''),
        celular=data.get('celular', ''),
        email=data.get('email', ''),
        notificar_email=data.get('notificar_email', True),
        notificar_sms=data.get('notificar_sms', False),
        notificar_whatsapp=data.get('notificar_whatsapp', False),
        conjuge_nome=data.get('conjuge_nome', ''),
        conjuge_cpf=data.get('conjuge_cpf', ''),
        conjuge_rg=data.get('conjuge_rg', ''),
        observacoes=data.get('observacoes', ''),
    )
    return comprador


@login_required
@require_http_methods(['GET'])
def api_comprador_detalhe(request, pk):
    """Retorna os dados completos de um comprador."""
    comprador = get_object_or_404(compradores_visiveis(request.user), pk=pk)
    try:
        return JsonResponse({'status': 'success', 'comprador': _serializar_comprador(comprador)})
    except Exception as e:
        logger.exception('api_comprador_detalhe pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(['PUT', 'PATCH'])
def api_comprador_atualizar(request, pk):
    """Atualiza os dados de um comprador (PUT ou PATCH)."""
    comprador = get_object_or_404(compradores_visiveis(request.user), pk=pk)
    try:
        data = json.loads(request.body)
        # Grupo C: alterar exige pode_editar; desativar (ativo=false) exige pode_excluir.
        mesmo = Comprador.objects.filter(pk=comprador.pk)
        if not compradores_alteraveis(request.user, mesmo).exists() or (
                'ativo' in data and not data['ativo']
                and not compradores_alteraveis(request.user, mesmo, acao='excluir').exists()):
            return _negar_comprador_json(request, comprador)
        campos = [
            'tipo_pessoa', 'nome', 'rg', 'data_nascimento', 'estado_civil', 'profissao',
            'nome_fantasia', 'inscricao_estadual', 'inscricao_municipal',
            'responsavel_legal', 'responsavel_cpf',
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            'telefone', 'celular', 'email',
            'notificar_email', 'notificar_sms', 'notificar_whatsapp',
            'conjuge_nome', 'conjuge_cpf', 'conjuge_rg',
            'observacoes', 'ativo',
        ]
        for campo in campos:
            if campo in data:
                setattr(comprador, campo, data[campo])
        # Nullable fields
        if 'cpf' in data:
            comprador.cpf = data['cpf'] or None
        if 'cnpj' in data:
            comprador.cnpj = data['cnpj'] or None
        comprador.save()
        return JsonResponse({'status': 'success', 'comprador': _serializar_comprador(comprador)})
    except Exception as e:
        logger.exception('api_comprador_atualizar pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@login_required
@require_http_methods(['DELETE'])
def api_comprador_excluir(request, pk):
    """Desativa (soft delete) um comprador."""
    comprador = get_object_or_404(compradores_visiveis(request.user), pk=pk)
    if not compradores_alteraveis(request.user, Comprador.objects.filter(pk=comprador.pk),
                                  acao='excluir').exists():
        return _negar_comprador_json(request, comprador)
    try:
        comprador.ativo = False
        comprador.save(update_fields=['ativo'])
        return JsonResponse({'status': 'success', 'message': 'Comprador desativado.'})
    except Exception as e:
        logger.exception('api_comprador_excluir pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# =============================================================================
# API — Imobiliária (CRUD)
# =============================================================================

def _serializar_imobiliaria(imob, request=None):
    logo_url = ''
    if imob.logo:
        try:
            logo_url = request.build_absolute_uri(imob.logo.url) if request else imob.logo.url
        except Exception:
            pass
    return {
        'id': imob.id,
        'tipo_pessoa': imob.tipo_pessoa,
        'nome': imob.nome,
        'razao_social': imob.razao_social,
        'cnpj': imob.cnpj or '',
        'cpf': imob.cpf or '',
        'documento': imob.documento or '',
        # Endereço
        'cep': imob.cep,
        'logradouro': imob.logradouro,
        'numero': imob.numero,
        'complemento': imob.complemento,
        'bairro': imob.bairro,
        'cidade': imob.cidade,
        'estado': imob.estado,
        # Contato
        'telefone': imob.telefone,
        'email': imob.email,
        'responsavel_financeiro': imob.responsavel_financeiro,
        # Identidade visual
        'logo_url': logo_url,
        'cor_marca': imob.cor_marca,
        'rodape_contato': imob.rodape_contato,
        'marca_dagua': imob.marca_dagua,
        'ativo': imob.ativo,
        'criado_em': imob.criado_em.isoformat() if imob.criado_em else None,
        'atualizado_em': imob.atualizado_em.isoformat() if imob.atualizado_em else None,
    }


_MSG_SEM_ACESSO_IMOBILIARIA = {
    'ver': 'Sem acesso a esta imobiliária.',
    'criar': 'Sem acesso a esta contabilidade.',
    'editar': 'Sem permissão para editar esta imobiliária.',
    'excluir': 'Sem permissão para desativar esta imobiliária.',
}


def _sem_acesso_imobiliaria(request, imob, acao):
    """403 em JSON para as APIs de imobiliária, com registro no log (só ids)."""
    logger.warning('Acesso negado à imobiliária id=%s: usuario id=%s, acao=%s',
                   getattr(imob, 'pk', None), request.user.pk, acao)
    return JsonResponse({'status': 'error', 'message': _MSG_SEM_ACESSO_IMOBILIARIA[acao]},
                        status=403)


@login_required
@require_http_methods(['GET', 'POST'])
def api_imobiliarias(request):
    """
    Lista ou cria imobiliárias. GET aceita ?q= para busca por nome/CNPJ.
    GET: só as imobiliárias com AcessoUsuario ativo do usuário (superusuário: todas).
    POST: só numa contabilidade do usuário.
    """
    if request.method == 'GET':
        try:
            qs = Imobiliaria.objects.all().order_by('nome')
            if not usuario_tem_permissao_total(request.user):
                qs = qs.filter(acessos_usuarios__usuario=request.user,
                               acessos_usuarios__ativo=True).distinct()
            q = request.GET.get('q', '').strip()
            if q:
                from django.db.models import Q as _Q
                qs = qs.filter(
                    _Q(nome__icontains=q) |
                    _Q(razao_social__icontains=q) |
                    _Q(cnpj__icontains=q) |
                    _Q(email__icontains=q)
                )
            ativo = request.GET.get('ativo')
            if ativo is not None:
                qs = qs.filter(ativo=(ativo.lower() in ('1', 'true', 'sim')))
            total = qs.count()
            page = max(1, int(request.GET.get('page', 1)))
            page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
            start = (page - 1) * page_size
            imobiliarias = [_serializar_imobiliaria(i, request) for i in qs[start:start + page_size]]
            return JsonResponse({
                'status': 'success',
                'total': total,
                'page': page,
                'page_size': page_size,
                'imobiliarias': imobiliarias,
            })
        except Exception as e:
            logger.exception('api_imobiliarias GET: %s', e)
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

    # POST — criar
    try:
        data = json.loads(request.body)
        contabilidade_id = data.get('contabilidade_id')
        if not contabilidade_id:
            return JsonResponse({'status': 'error', 'message': 'contabilidade_id é obrigatório.'}, status=400)
        contabilidade = get_object_or_404(Contabilidade, pk=contabilidade_id)
        if not get_contabilidades_usuario(request.user).filter(pk=contabilidade.pk).exists():
            return _sem_acesso_imobiliaria(request, None, 'criar')
        imob = Imobiliaria.objects.create(
            contabilidade=contabilidade,
            tipo_pessoa=data.get('tipo_pessoa', 'PJ'),
            nome=data.get('nome', ''),
            razao_social=data.get('razao_social', ''),
            cnpj=data.get('cnpj') or None,
            cpf=data.get('cpf') or None,
            cep=data.get('cep', ''),
            logradouro=data.get('logradouro', ''),
            numero=data.get('numero', ''),
            complemento=data.get('complemento', ''),
            bairro=data.get('bairro', ''),
            cidade=data.get('cidade', ''),
            estado=data.get('estado', ''),
            telefone=data.get('telefone', ''),
            email=data.get('email', ''),
            responsavel_financeiro=data.get('responsavel_financeiro', ''),
            cor_marca=data.get('cor_marca', ''),
            rodape_contato=data.get('rodape_contato', ''),
            marca_dagua=data.get('marca_dagua', ''),
        )
        # Igual à tela: quem cria (sem ser superusuário) ganha acesso de edição.
        if not usuario_tem_permissao_total(request.user):
            AcessoUsuario.objects.get_or_create(
                usuario=request.user, contabilidade=contabilidade, imobiliaria=imob,
                defaults={'pode_editar': True, 'pode_excluir': False})
        return JsonResponse({'status': 'success', 'imobiliaria': _serializar_imobiliaria(imob, request)}, status=201)
    except Exception as e:
        logger.exception('api_imobiliarias POST: %s', e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@login_required
@require_http_methods(['GET'])
def api_imobiliaria_detalhe(request, pk):
    """Retorna os dados completos de uma imobiliária (exige acesso a ela)."""
    imob = get_object_or_404(Imobiliaria, pk=pk)
    if not usuario_tem_acesso_imobiliaria(request.user, imob):
        return _sem_acesso_imobiliaria(request, imob, 'ver')
    try:
        return JsonResponse({'status': 'success', 'imobiliaria': _serializar_imobiliaria(imob, request)})
    except Exception as e:
        logger.exception('api_imobiliaria_detalhe pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(['PUT', 'PATCH'])
def api_imobiliaria_atualizar(request, pk):
    """
    Atualiza os dados de uma imobiliária (PUT ou PATCH). Exige pode_editar;
    mudar `ativo` (desativar/reativar) exige também pode_excluir.
    """
    from .models import usuario_pode_editar, usuario_pode_excluir
    imob = get_object_or_404(Imobiliaria, pk=pk)
    if not usuario_pode_editar(request.user, imob):
        return _sem_acesso_imobiliaria(request, imob, 'editar')
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError('Pedido inválido.')
        if 'ativo' in data and bool(data['ativo']) != imob.ativo \
                and not usuario_pode_excluir(request.user, imob):
            return _sem_acesso_imobiliaria(request, imob, 'excluir')
        campos = [
            'tipo_pessoa', 'nome', 'razao_social',
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            'telefone', 'email', 'responsavel_financeiro',
            'cor_marca', 'rodape_contato', 'marca_dagua',
            'ativo',
        ]
        for campo in campos:
            if campo in data:
                setattr(imob, campo, data[campo])
        if 'cnpj' in data:
            imob.cnpj = data['cnpj'] or None
        if 'cpf' in data:
            imob.cpf = data['cpf'] or None
        imob.save()
        return JsonResponse({'status': 'success', 'imobiliaria': _serializar_imobiliaria(imob, request)})
    except Exception as e:
        logger.exception('api_imobiliaria_atualizar pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@login_required
@require_http_methods(['DELETE'])
def api_imobiliaria_excluir(request, pk):
    """Desativa (soft delete) uma imobiliária — exige pode_excluir."""
    from .models import usuario_pode_excluir
    imob = get_object_or_404(Imobiliaria, pk=pk)
    if not usuario_pode_excluir(request.user, imob):
        return _sem_acesso_imobiliaria(request, imob, 'excluir')
    try:
        imob.ativo = False
        imob.save(update_fields=['ativo'])
        return JsonResponse({'status': 'success', 'message': 'Imobiliária desativada.'})
    except Exception as e:
        logger.exception('api_imobiliaria_excluir pk=%s: %s', pk, e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# ---------------------------------------------------------------------------
# Passo 3 — Setup: remessa CNAB, retorno e logos para imobiliárias
# ---------------------------------------------------------------------------

@login_required
@require_http_methods(['POST'])
def api_simular_remessa_teste(request):
    """Gera arquivos de remessa CNAB simulados para todas as imobiliárias/meses."""
    bloqueio = _bloqueia_dados_teste(request)
    if bloqueio:
        return bloqueio
    try:
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('gerar_dados_teste', so_remessa=True, stdout=out)
        saida = out.getvalue()
        from financeiro.models import ArquivoRemessa
        total = ArquivoRemessa.objects.count()
        return JsonResponse({'status': 'success', 'output': saida, 'total_remessas': total})
    except Exception as e:
        logger.exception('api_simular_remessa_teste: %s', e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(['POST'])
def api_simular_retorno_teste(request):
    """Gera arquivos de retorno CNAB simulados (70% pago)."""
    bloqueio = _bloqueia_dados_teste(request)
    if bloqueio:
        return bloqueio
    try:
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('gerar_dados_teste', so_retorno=True, stdout=out)
        saida = out.getvalue()
        from financeiro.models import ArquivoRetorno
        total = ArquivoRetorno.objects.count()
        return JsonResponse({'status': 'success', 'output': saida, 'total_retornos': total})
    except Exception as e:
        logger.exception('api_simular_retorno_teste: %s', e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
@require_http_methods(['POST'])
def api_gerar_logos_teste(request):
    """Gera logotipos PNG para as imobiliárias de teste usando Pillow."""
    bloqueio = _bloqueia_dados_teste(request)
    if bloqueio:
        return bloqueio
    try:
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('gerar_dados_teste', so_logos=True, stdout=out)
        saida = out.getvalue()
        com_logo = Imobiliaria.objects.exclude(logo='').exclude(logo=None).count()
        return JsonResponse({'status': 'success', 'output': saida, 'imobiliarias_com_logo': com_logo})
    except Exception as e:
        logger.exception('api_gerar_logos_teste: %s', e)
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# =============================================================================
# AGENDAMENTO — jobs do cron-job.org (core/agendamento.py)
# =============================================================================

def _agendamento(request, operacao):
    negado = _sem_permissao_parametros(request)
    if negado:
        return negado
    from core import agendamento
    try:
        return JsonResponse({'sucesso': True, 'itens': operacao(agendamento)})
    except agendamento.ErroAgendamento as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    except Exception as e:  # pragma: no cover - rede/terceiros
        logger.exception('Agendamento: falha inesperada: %s', e)
        return JsonResponse({'sucesso': False, 'erro': 'Falha inesperada ao falar com o cron-job.org.',
                             'tecnico': str(e)}, status=500)


@login_required
@require_http_methods(['GET'])
def api_agendamento_validar(request):
    """Compara os jobs da conta do cron-job.org com a lista do sistema (só lê)."""
    return _agendamento(request, lambda a: a.validar())


@login_required
@require_http_methods(['POST'])
def api_agendamento_aplicar(request):
    """Cria o que falta, corrige o que diverge e habilita; devolve o que foi feito."""
    return _agendamento(request, lambda a: a.aplicar())


@login_required
@require_http_methods(['POST'])
def api_agendamento_testar(request):
    """Verifica os endpoints sem executar as tarefas e traz a última execução."""
    return _agendamento(request, lambda a: a.testar())
