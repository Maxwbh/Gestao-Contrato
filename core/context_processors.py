"""
Context processors globais do sistema Gestão de Contratos.

Injeta em todos os templates:
  - system_version: versão completa (ex: "1.0.294")
  - page_id: código de 4 dígitos da página atual (ex: "1001")
"""
from django.conf import settings

from .version import get_version, get_version_info

# Mapa de view_name → page_id de 4 dígitos
# Formato: 'app:view_name' ou 'view_name' para views sem namespace
PAGE_ID_MAP: dict[str, str] = {
    # ── Core / Imóveis ─────────────────────────────────────────────────────
    'core:imovel_list':             '0101',
    'core:loteamento_detalhe':      '0102',
    'core:imovel_detalhe':          '0103',
    'core:imovel_create':           '0104',
    'core:imovel_update':           '0105',

    # ── Contratos ──────────────────────────────────────────────────────────
    'contratos:listar':             '1001',
    'contratos:criar':              '1002',
    'contratos:editar':             '1003',
    'contratos:detalhe':            '1004',
    'contratos:excluir':            '1005',
    'contratos:parcelas':           '1006',
    'contratos:wizard':             '1007',
    'contratos:intermediarias_listar': '1010',
    'contratos:intermediarias_detalhe': '1011',
    'contratos:intermediarias_criar': '1012',
    'contratos:indices_listar':     '1020',
    'contratos:indices_criar':      '1021',
    'contratos:indices_editar':     '1022',

    # ── Financeiro — Dashboard ─────────────────────────────────────────────
    'financeiro:dashboard':         '2001',
    'financeiro:dashboard_imobiliaria': '2002',
    'financeiro:dashboard_contabilidade': '2003',

    # ── Financeiro — Parcelas ─────────────────────────────────────────────
    'financeiro:listar_parcelas':   '2101',
    'financeiro:detalhe_parcela':   '2102',
    'financeiro:registrar_pagamento': '2103',
    'financeiro:parcelas_mes':      '2104',

    # ── Financeiro — Boletos ──────────────────────────────────────────────
    'financeiro:visualizar_boleto': '2201',
    'financeiro:download_boleto':   '2202',
    'financeiro:segunda_via':       '2203',
    'financeiro:boleto_publico:visualizar': '2204',

    # ── Financeiro — CNAB / Remessa ────────────────────────────────────────
    'financeiro:listar_remessas':   '2301',
    'financeiro:detalhe_remessa':   '2302',
    'financeiro:gerar_remessa':     '2303',
    'financeiro:download_remessa':  '2304',

    # ── Financeiro — CNAB / Retorno ───────────────────────────────────────
    'financeiro:listar_retornos':   '2401',
    'financeiro:detalhe_retorno':   '2402',
    'financeiro:upload_retorno':    '2403',
    'financeiro:download_retorno':  '2404',

    # ── Financeiro — Relatórios ────────────────────────────────────────────
    'financeiro:relatorio_prestacoes': '2501',
    'financeiro:conciliacao':       '2502',

    # ── Notificações ──────────────────────────────────────────────────────
    'notificacoes:listar_notificacoes': '3001',
    'notificacoes:listar_templates': '3002',
    'notificacoes:criar_template':  '3003',
    'notificacoes:editar_template': '3004',
    'notificacoes:listar_regras':   '3005',
    'notificacoes:config_email':    '3010',
    'notificacoes:config_whatsapp': '3011',

    # ── Portal do Comprador ────────────────────────────────────────────────
    'portal_comprador:dashboard':   '4001',
    'portal_comprador:parcelas':    '4002',
    'portal_comprador:boleto':      '4003',

    # ── Admin Django ──────────────────────────────────────────────────────
    'admin:index':                  '9001',
}


def system_info(request) -> dict:
    """Injeta versão do sistema, ID da página e o modo de teste em todos os templates."""
    from django.conf import settings as _s

    view_name = ''
    try:
        if request.resolver_match:
            namespace = request.resolver_match.namespace
            url_name = request.resolver_match.url_name
            view_name = f'{namespace}:{url_name}' if namespace else url_name
    except Exception:
        pass

    return {
        'system_version': get_version(),
        'system_version_info': get_version_info(),
        'page_id': PAGE_ID_MAP.get(view_name, '0000'),
        'page_view_name': view_name,
        'vapid_public_key': getattr(_s, 'VAPID_PUBLIC_KEY', ''),
        # Faixa "modo de teste" no base.html (D01)
        **_contexto_modo_teste(),
        # Menu e busca (HU-27)
        **_contexto_navegacao(request),
        # Menu Comunicação: atendimentos WhatsApp (D35)
        **_contexto_atendimento_whatsapp(request),
    }


def _contexto_atendimento_whatsapp(request) -> dict:
    """
    D35: o item "Atendimentos WhatsApp" só aparece para quem tem permissão de
    atendimento (ou superusuário), com o contador do que aguarda resposta
    (aguardando atendente + em atendimento aguardando a equipe) nas
    imobiliárias do usuário.
    """
    vazio = {'nav_atende_whatsapp': False, 'nav_atendimentos_aguardando': 0}
    user = getattr(request, 'user', None)
    if not getattr(user, 'is_authenticated', False):
        return vazio
    try:
        from notificacoes.atendimento_whatsapp import (
            contar_aguardando_resposta, pode_ver_atendimentos,
        )
        if not pode_ver_atendimentos(user):
            return vazio
        return {'nav_atende_whatsapp': True,
                'nav_atendimentos_aguardando': contar_aguardando_resposta(user)}
    except Exception:
        return vazio


def _contexto_navegacao(request) -> dict:
    """
    HU-27: a visibilidade da gestão de usuários no menu segue o perfil da HU-28
    (`pode_gerenciar_usuarios`), e os atalhos da busca seguem o perfil.
    """
    user = getattr(request, 'user', None)
    vazio = {'pode_gerenciar_usuarios': False, 'nav_atalhos': [], 'nav_secao': '', 'nav_perfil_rotulo': '',
             'nav_menu_lateral': False, 'nav_menu_recolhido': False, 'nav_favoritos': [],
             'pode_cadastrar': False}
    if not getattr(user, 'is_authenticated', False):
        return vazio
    try:
        from core.models import pode_gerenciar_usuarios
        from core.permissions import tem_imobiliaria_editavel
        from core.navegacao import atalhos_do_usuario, rotulo_do_perfil, secao_do_menu
        from core.views_navegacao import favoritos_do_usuario
        rm = getattr(request, 'resolver_match', None)
        perfil = getattr(user, 'perfil', None)
        # P4: sem escolha do usuário, vale o padrão do sistema (menu lateral)
        escolha = getattr(perfil, 'menu_lateral', None)
        lateral = bool(getattr(settings, 'MENU_LATERAL_PADRAO', True) if escolha is None else escolha)
        return {
            'pode_gerenciar_usuarios': pode_gerenciar_usuarios(user),
            # Grupo C: botões de cadastro (contrato, comprador, imóvel, importação)
            # só para quem pode editar em alguma imobiliária.
            'pode_cadastrar': tem_imobiliaria_editavel(user),
            'nav_atalhos': atalhos_do_usuario(user),
            # Seção do menu da tela atual: destaque no computador, grupo aberto no celular
            'nav_secao': secao_do_menu(getattr(rm, 'app_name', ''), getattr(rm, 'url_name', ''),
                                       getattr(request, 'GET', None)),
            'nav_perfil_rotulo': rotulo_do_perfil(user),
            # UX23: preferência do menu por usuário; favoritos no servidor
            'nav_menu_lateral': lateral,
            'nav_menu_recolhido': bool(lateral and perfil and perfil.menu_lateral_recolhido),
            'nav_favoritos': favoritos_do_usuario(user),
        }
    except Exception:
        return vazio


def _contexto_modo_teste() -> dict:
    try:
        from notificacoes.modo_teste import contexto_faixa
        return contexto_faixa()
    except Exception:
        return {'modo_teste_ativo': False}
