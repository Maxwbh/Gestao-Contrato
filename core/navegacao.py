"""
HU-27 (revisão de UX): telas do menu como dados, para a busca global e os atalhos.

O menu continua escrito em `templates/base.html` (sidenav do celular e dropdowns
do computador). Este registro repete os mesmos destinos e a mesma regra de
visibilidade de cada item, para que "Cobrança do mês" encontrada pela busca leve
ao mesmo endereço, com as mesmas permissões, que o item do menu. O teste
`tests/unit/core/test_hu27_navegacao.py` compara o registro com o menu
renderizado nas duas larguras.

Visibilidade (igual às condições do base.html):
- `todos`: qualquer usuário autenticado;
- `gestor_usuarios`: `pode_gerenciar_usuarios` (perfil da HU-28);
- `permissao_total`: superusuário (seção Administração — D30);
- `atendente_whatsapp`: permissão de atendimento no WhatsApp em alguma
  imobiliária, ou superusuário (D35).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from django.urls import reverse

from core.models import pode_gerenciar_usuarios, usuario_tem_permissao_total

TODOS = 'todos'
GESTOR_USUARIOS = 'gestor_usuarios'
PERMISSAO_TOTAL = 'permissao_total'
ATENDENTE_WHATSAPP = 'atendente_whatsapp'


@dataclass(frozen=True)
class Tela:
    chave: str
    titulo: str
    rota: str
    grupo: str
    termos: str = ''
    query: str = ''
    visibilidade: str = TODOS
    icone: str = 'fa-arrow-right'

    def url(self) -> str:
        base = self.rota if self.rota.startswith('/') else reverse(self.rota)
        return f'{base}?{self.query}' if self.query else base


TELAS = (
    # Cobrança (rotina mensal)
    Tela('cobranca_hub', 'Cobrança do Mês', 'financeiro:cobranca_hub', 'Cobrança',
         'cobranca mes rotina mensal ciclo hub', icone='fa-route'),
    Tela('boletos_painel', 'Gerar Boletos do Mês', 'financeiro:boletos_painel', 'Cobrança',
         'gerar boletos lote mes geracao', icone='fa-file-invoice-dollar'),
    Tela('remessa_painel', 'Enviar Remessa ao Banco', 'financeiro:remessa_painel', 'Cobrança',
         'remessa arquivo banco enviar', icone='fa-file-export'),
    Tela('retorno_painel', 'Receber resposta do banco', 'financeiro:retorno_painel', 'Cobrança',
         'retorno resposta arquivo banco importar', icone='fa-file-import'),
    Tela('conciliacao_saude', 'Conciliação & Saúde', 'financeiro:painel_conciliacao_saude', 'Cobrança',
         'conciliacao saude carteira competencia', icone='fa-heart-pulse'),
    Tela('regua', 'Régua de Cobrança', 'notificacoes:listar_regras', 'Cobrança',
         'regua cobranca avisos lembretes', icone='fa-sliders-h'),
    # Financeiro (análise e gestão)
    Tela('dashboard_financeiro', 'Dashboard Financeiro', 'financeiro:dashboard', 'Financeiro',
         'painel financeiro indicadores vencido atraso arrecadacao', icone='fa-chart-line'),
    Tela('parcelas', 'Todas as Parcelas', 'financeiro:listar_parcelas', 'Financeiro',
         'parcelas prestacoes lista', icone='fa-list'),
    Tela('parcelas_mes', 'Parcelas do Mês', 'financeiro:parcelas_mes', 'Financeiro',
         'parcelas mes vencimento', icone='fa-calendar-alt'),
    Tela('boletos_pendentes', 'Boletos Pendentes', 'financeiro:listar_parcelas', 'Cobrança',
         'boletos pendentes nao gerados', query='status_boleto=NAO_GERADO', icone='fa-exclamation-circle'),
    Tela('boletos_gerados', 'Boletos Gerados', 'financeiro:listar_parcelas', 'Cobrança',
         'boletos gerados', query='status_boleto=GERADO', icone='fa-check-circle'),
    Tela('reajustes_pendentes', 'Reajustes Pendentes', 'financeiro:reajustes_pendentes', 'Contratos',
         'reajustes pendentes indice correcao', icone='fa-exclamation-triangle'),
    Tela('reajustes_historico', 'Histórico de Reajustes', 'financeiro:listar_reajustes', 'Contratos',
         'reajustes historico aplicados', icone='fa-history'),
    Tela('relatorios', 'Relatórios Financeiros', 'financeiro:relatorio_prestacoes_a_pagar', 'Financeiro',
         'relatorios prestacoes a pagar pagas posicao exportar', icone='fa-file-invoice'),
    Tela('conciliacao_bancaria', 'Conciliação Bancária', 'financeiro:dashboard_conciliacao', 'Financeiro',
         'conciliacao bancaria extrato ofx', icone='fa-balance-scale'),
    # Contratos
    Tela('contratos', 'Todos os Contratos', 'contratos:listar', 'Contratos',
         'contratos lista', icone='fa-list'),
    Tela('novo_contrato', 'Novo Contrato', 'contratos:criar', 'Contratos',
         'novo contrato cadastrar criar', icone='fa-plus-circle'),
    Tela('indices', 'Índices de Reajuste', 'contratos:indices_listar', 'Contratos',
         'indices reajuste ipca igpm incc', icone='fa-chart-bar'),
    # Cadastros
    Tela('contabilidades', 'Contabilidades', 'core:listar_contabilidades', 'Cadastros',
         'contabilidades', icone='fa-calculator'),
    Tela('imobiliarias', 'Imobiliárias', 'core:listar_imobiliarias', 'Cadastros',
         'imobiliarias', icone='fa-building'),
    Tela('imoveis', 'Imóveis', 'core:listar_imoveis', 'Cadastros',
         'imoveis lotes', icone='fa-home'),
    Tela('compradores', 'Compradores', 'core:listar_compradores', 'Cadastros',
         'compradores clientes', icone='fa-user-tie'),
    Tela('usuarios', 'Usuários', 'core:listar_usuarios', 'Administração',
         'usuarios equipe convite', visibilidade=GESTOR_USUARIOS, icone='fa-user-shield'),
    Tela('acessos', 'Acessos de Usuários', 'core:listar_acessos', 'Administração',
         'acessos usuarios vinculos imobiliaria revogar', visibilidade=GESTOR_USUARIOS, icone='fa-key'),
    # Comunicação (D35): só a operação do dia — Atendimentos WhatsApp, Notificações e
    # Histórico de mensagens. Régua de cobrança fica em Cobrança; templates, servidores
    # de e-mail e WhatsApp ficam em Administração › Configurações gerais.
    Tela('atendimentos_whatsapp', 'Atendimentos WhatsApp', 'notificacoes:atendimentos', 'Comunicação',
         'atendimentos whatsapp atendente conversa fila', visibilidade=ATENDENTE_WHATSAPP,
         icone='fa-headset'),
    Tela('painel_mensagens', 'Notificações', 'notificacoes:painel_mensagens', 'Comunicação',
         'painel de mensagens notificacoes envio entrega whatsapp email sms', icone='fa-comments'),
    Tela('historico_envios', 'Histórico de mensagens', 'notificacoes:listar', 'Comunicação',
         'historico envios notificacoes enviadas', icone='fa-history'),
    Tela('templates_mensagens', 'Templates de Mensagens', 'notificacoes:listar_templates', 'Administração',
         'templates modelos mensagens', icone='fa-file-alt'),
    Tela('servidores_email', 'Servidores de E-mail', 'notificacoes:listar_config_email', 'Administração',
         'email smtp servidor', icone='fa-envelope'),
    Tela('whatsapp', 'WhatsApp', 'notificacoes:listar_config_whatsapp', 'Administração',
         'whatsapp configuracao', icone='fa-comment-dots'),
    # Administração: usuários (perfil da HU-28), configurações gerais (todos) e o resto
    # só do superusuário (D30)
    Tela('configuracoes', 'Configurações do Sistema', 'core:configuracoes_sistema', 'Administração',
         'configuracoes sistema', visibilidade=PERMISSAO_TOTAL, icone='fa-sliders-h'),
    Tela('ia_custos', 'Custos de IA', 'core:ia_custos', 'Administração',
         'ia custos inteligencia artificial', visibilidade=PERMISSAO_TOTAL, icone='fa-robot'),
    Tela('ia_limites', 'Limites de IA', 'core:ia_limites', 'Administração',
         'ia limites', visibilidade=PERMISSAO_TOTAL, icone='fa-shield-alt'),
    Tela('ia_tokens', 'Configuração de Tokens', 'core:ia_tokens_config', 'Administração',
         'ia tokens', visibilidade=PERMISSAO_TOTAL, icone='fa-sliders-h'),
    Tela('ia_workflow', 'Workflow IA', 'core:ia_workflow_list', 'Administração',
         'ia workflow', visibilidade=PERMISSAO_TOTAL, icone='fa-project-diagram'),
    Tela('auditoria', 'Log de Auditoria', 'core:auditoria_log', 'Administração',
         'auditoria log historico acoes', visibilidade=PERMISSAO_TOTAL, icone='fa-clipboard-list'),
    Tela('dados_teste', 'Dados de Teste', 'core:pagina_dados_teste', 'Administração',
         'dados teste', visibilidade=PERMISSAO_TOTAL, icone='fa-database'),
    # Usuário
    Tela('perfil', 'Meu Perfil', 'accounts:perfil', 'Usuário', 'perfil conta', icone='fa-user'),
    Tela('alterar_senha', 'Alterar Senha', 'accounts:alterar_senha', 'Usuário', 'senha', icone='fa-key'),
)

# Atalhos do início da busca, por perfil. Só os perfis que já existem (HU-28):
# todos, gestor de usuários (ADMIN) e administração do sistema (superusuário).
ATALHOS_TODOS = ('cobranca_hub', 'parcelas_vencidas', 'dashboard_financeiro', 'novo_contrato')
ATALHOS_GESTOR = ('usuarios', 'acessos')
ATALHOS_ADMIN = ('configuracoes', 'auditoria')

# Atalho que não é item do menu: a lista de parcelas já filtrada.
_PARCELAS_VENCIDAS = Tela('parcelas_vencidas', 'Parcelas vencidas', 'financeiro:listar_parcelas',
                          'Financeiro', 'vencidas atraso inadimplentes', query='status=vencidas',
                          icone='fa-exclamation-triangle')


def pode_ver(user, tela: Tela) -> bool:
    if not getattr(user, 'is_authenticated', False):
        return False
    if tela.visibilidade == PERMISSAO_TOTAL:
        return usuario_tem_permissao_total(user)
    if tela.visibilidade == GESTOR_USUARIOS:
        return pode_gerenciar_usuarios(user)
    if tela.visibilidade == ATENDENTE_WHATSAPP:
        from notificacoes.atendimento_whatsapp import pode_ver_atendimentos
        return pode_ver_atendimentos(user)
    return True


def telas_do_usuario(user) -> list[Tela]:
    return [t for t in TELAS if pode_ver(user, t)]


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize('NFKD', texto or '')
    return ''.join(c for c in sem_acento if not unicodedata.combining(c)).lower()


def _como_resultado(tela: Tela) -> dict:
    return {
        'tipo': 'tela',
        'chave': tela.chave,
        'titulo': tela.titulo,
        'subtitulo': f'Menu {tela.grupo}',
        'url': tela.url(),
        'icone': tela.icone,
    }


def buscar_telas(user, q: str, limite: int = 6) -> list[dict]:
    """Telas visíveis ao usuário cujo nome ou termos contêm todas as palavras de `q`."""
    palavras = [p for p in normalizar(q).split() if len(p) >= 2 and p not in ('do', 'da', 'de')]
    if not palavras:
        return []
    achadas = []
    for tela in telas_do_usuario(user) + [_PARCELAS_VENCIDAS]:
        alvo = normalizar(f'{tela.titulo} {tela.grupo} {tela.termos}')
        if all(p in alvo for p in palavras):
            # Título que começa pela busca vem antes.
            peso = 0 if normalizar(tela.titulo).startswith(palavras[0]) else 1
            achadas.append((peso, tela))
    achadas.sort(key=lambda par: par[0])
    return [_como_resultado(t) for _, t in achadas[:limite]]


def atalhos_do_usuario(user) -> list[dict]:
    """Atalhos do início da busca conforme o perfil (HU-27: atalhos por perfil)."""
    if not getattr(user, 'is_authenticated', False):
        return []
    por_chave = {t.chave: t for t in TELAS}
    por_chave[_PARCELAS_VENCIDAS.chave] = _PARCELAS_VENCIDAS
    chaves = list(ATALHOS_TODOS)
    if pode_gerenciar_usuarios(user):
        chaves += ATALHOS_GESTOR
    if usuario_tem_permissao_total(user):
        chaves += ATALHOS_ADMIN
    return [_como_resultado(por_chave[c]) for c in chaves if pode_ver(user, por_chave[c])]


# ---------------------------------------------------------------------------
# Seção do menu da tela atual (destaque no computador e grupo aberto no celular)
# ---------------------------------------------------------------------------
COBRANCA_URLS = frozenset({
    'cobranca_hub', 'boletos_painel', 'remessa_painel', 'retorno_painel', 'painel_conciliacao_saude',
})
ADMIN_CORE = ('usuario', 'acesso', 'configuracoes', 'dados_teste', 'auditoria')
ADMIN_NOTIFICACOES = ('config', 'template', 'webhook')


def secao_do_menu(app: str | None, url_name: str | None) -> str:
    """
    Seção do menu a que a tela pertence: 'cobranca', 'financeiro', 'contratos',
    'cadastros', 'comunicacao', 'administracao', 'conta' ou '' (início/sem seção).

    A mesma regra serve ao destaque do menu do computador e ao grupo que abre
    sozinho no celular, para os dois nunca discordarem.
    """
    app, nome = app or '', url_name or ''
    if app == 'financeiro':
        if nome in COBRANCA_URLS:
            return 'cobranca'
        if 'reajuste' in nome:
            return 'contratos'
        return 'financeiro'
    if app == 'contratos':
        return 'contratos'
    if app == 'core':
        if nome in ('dashboard', 'index', ''):
            return ''
        if nome.startswith('ia_') or any(p in nome for p in ADMIN_CORE):
            return 'administracao'
        return 'cadastros'
    if app == 'notificacoes':
        if 'regra' in nome:
            return 'cobranca'
        if any(p in nome for p in ADMIN_NOTIFICACOES):
            return 'administracao'
        return 'comunicacao'
    if app == 'accounts':
        return 'conta'
    return ''


def rotulo_do_perfil(user) -> str:
    """Rótulo curto do perfil, mostrado junto do nome no menu da conta."""
    if not getattr(user, 'is_authenticated', False):
        return ''
    if usuario_tem_permissao_total(user):
        return 'Administrador do sistema'
    if pode_gerenciar_usuarios(user):
        return 'Administrador da conta'
    return 'Equipe'
