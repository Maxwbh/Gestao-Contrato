"""
Padrão de interface §5 — ícones (docs/development/PADRAO_INTERFACE.md).

- Nenhum sinônimo da coluna "Não usar" no código (um ícone por ação ou entidade).
- Carregando é o spinner padrão (spinner-border), não ícone girando (fa-spin).
- Todo ícone do Font Awesome é decorativo (aria-hidden) ou tem nome (aria-label).
- O menu e a busca usam o ícone da tabela 5.3 para cada área.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings

from core.navegacao import TELAS

RAIZ = Path(settings.BASE_DIR)

# Coluna "Não usar" das tabelas 5.1 a 5.5 → ícone padrão
NAO_USAR = {
    'fa-plus-circle': 'fa-plus', 'fa-pen': 'fa-edit', 'fa-user-edit': 'fa-edit',
    'fa-trash-alt': 'fa-trash', 'fa-xmark': 'fa-times', 'fa-circle-xmark': 'fa-times-circle',
    'fa-magnifying-glass': 'fa-search', 'fa-sync': 'fa-sync-alt', 'fa-rotate': 'fa-sync-alt',
    'fa-rotate-right': 'fa-redo', 'fa-clock-rotate-left': 'fa-history', 'fa-flask': 'fa-vial',
    'fa-cogs': 'fa-cog', 'fa-cloud-arrow-up': 'fa-upload', 'fa-cloud-upload-alt': 'fa-upload',
    'fa-file-lines': 'fa-file-alt', 'fa-house': 'fa-home', 'fa-money-bill-wave': 'fa-dollar-sign',
    'fa-coins': 'fa-dollar-sign', 'fa-percent': 'fa-percentage',
    'fa-scale-unbalanced': 'fa-balance-scale', 'fa-building-columns': 'fa-university',
    'fa-unlock-alt': 'fa-unlock', 'fa-lock-open': 'fa-unlock', 'fa-magic': 'fa-robot',
    'fa-wand-magic-sparkles': 'fa-robot', 'fa-heartbeat': 'fa-heart-pulse',
    'fa-calendar': 'fa-calendar-alt', 'fa-circle-check': 'fa-check-circle',
    'fa-triangle-exclamation': 'fa-exclamation-triangle', 'fa-circle-info': 'fa-info-circle',
    'fa-hourglass-half': 'fa-clock', 'fa-stopwatch': 'fa-clock', 'fa-map-pin': 'fa-map-marker-alt',
}
SINONIMO = re.compile(
    r'(?<![\w-])(' + '|'.join(sorted(map(re.escape, NAO_USAR), key=len, reverse=True)) + r')(?![\w-])'
)
TAG_I = re.compile(r'<i\b((?:[^>"\']|"[^"]*"|\'[^\']*\')*)>')
CLASSE = re.compile(r'''\bclass\s*=\s*\\?["']([^"'\\]*)''')
APPS = ('core', 'contratos', 'financeiro', 'notificacoes', 'portal_comprador', 'accounts')


def _telas():
    for base in ('templates', 'static/js'):
        for p in (RAIZ / base).rglob('*'):
            if p.suffix in ('.html', '.js') and '.min.' not in p.name:
                yield p


def _codigo_python():
    for app in APPS:
        for p in (RAIZ / app).rglob('*.py'):
            if 'migrations' not in p.parts:
                yield p


def _linha(texto, pos):
    return texto.count('\n', 0, pos) + 1


def test_sem_icone_da_coluna_nao_usar():
    achados = []
    for arq in [*_telas(), *_codigo_python()]:
        texto = arq.read_text(encoding='utf-8')
        for m in SINONIMO.finditer(texto):
            achados.append(
                f'{arq.relative_to(RAIZ)}:{_linha(texto, m.start())} {m.group(1)} → {NAO_USAR[m.group(1)]}'
            )
    assert not achados, 'Ícone fora do padrão (PADRAO_INTERFACE §5): ' + '; '.join(achados)


def test_carregando_usa_spinner_padrao():
    achados = [
        f'{a.relative_to(RAIZ)}:{_linha(t, m.start())}'
        for a in _telas()
        for t in [a.read_text(encoding='utf-8')]
        for m in re.finditer(r'(?<![\w-])fa-(spin|spinner)(?![\w-])', t)
    ]
    assert not achados, 'Use spinner-border spinner-border-sm: ' + ', '.join(achados)


def test_icone_decorativo_ou_com_nome():
    achados = []
    for arq in _telas():
        texto = arq.read_text(encoding='utf-8')
        for m in TAG_I.finditer(texto):
            attrs = m.group(1)
            classe = CLASSE.search(attrs)
            if not classe or not re.search(r'(^|\s)(fa[srbl]?|fa-[\w-]+)(\s|$)', classe.group(1)):
                continue
            if not re.search(r'\baria-(hidden|label|labelledby)\s*=', attrs):
                achados.append(f'{arq.relative_to(RAIZ)}:{_linha(texto, m.start())}')
    assert not achados, (
        'Ícone sem aria-hidden="true" (decorativo) ou aria-label (com significado): '
        + ', '.join(achados[:40]) + (f' … e mais {len(achados) - 40}' if len(achados) > 40 else '')
    )


# Tabela 5.3: a área usa o ícone da entidade
MENU = {
    'contratos': 'fa-file-contract', 'novo_contrato': 'fa-plus', 'parcelas': 'fa-file-invoice-dollar',
    'boletos_painel': 'fa-barcode', 'reajustes_pendentes': 'fa-percentage', 'indices': 'fa-chart-line',
    'regua': 'fa-stream', 'contabilidades': 'fa-briefcase', 'imoveis': 'fa-map-marked-alt',
    'usuarios': 'fa-users', 'acessos': 'fa-user-shield', 'perfil': 'fa-user-circle',
    'whatsapp': 'fab fa-whatsapp', 'dashboard_financeiro': 'fa-chart-pie', 'configuracoes': 'fa-cog',
}


@pytest.mark.parametrize('chave,icone', MENU.items())
def test_menu_usa_icone_da_tabela(chave, icone):
    tela = next(t for t in TELAS if t.chave == chave)
    assert tela.icone == icone
    base = (RAIZ / 'templates' / 'base.html').read_text(encoding='utf-8')
    classe = icone if icone.startswith('fab ') else f'fas {icone}'
    assert base.count(f'<i class="{classe}" aria-hidden="true"></i> {tela.titulo}') == 2, (
        f'{tela.titulo}: as duas cópias do menu em base.html devem usar {icone}'
    )


def test_inicio_tem_icone_proprio():
    """fa-home é só do Início (antes também em Imóveis)."""
    assert [t.chave for t in TELAS if t.icone == 'fa-home'] == ['inicio']
