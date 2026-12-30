"""
Movimento: tokens de duração e curva (static/css/movimento.css) e redução de
movimento. Os testes impedem a volta de durações soltas e de `transition: all`.
"""
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

RAIZ = Path(settings.BASE_DIR)
MOVIMENTO = RAIZ / 'static' / 'css' / 'movimento.css'


def _arquivos_de_tela():
    yield RAIZ / 'static' / 'css' / 'custom.css'
    yield from (RAIZ / 'templates').rglob('*.html')


def _declaracoes(padrao):
    achados = []
    for arq in _arquivos_de_tela():
        for n, linha in enumerate(arq.read_text(encoding='utf-8').splitlines(), 1):
            if re.search(padrao, linha):
                achados.append(f'{arq.relative_to(RAIZ)}:{n}: {linha.strip()[:100]}')
    return achados


def test_tokens_e_reducao_de_movimento_definidos():
    css = MOVIMENTO.read_text(encoding='utf-8')
    for token in ('--mov-curta', '--mov-media', '--mov-longa',
                  '--mov-curva', '--mov-curva-entrada', '--mov-curva-saida'):
        assert f'{token}:' in css
    assert '@media (prefers-reduced-motion: reduce)' in css
    # indicadores de carregamento continuam girando
    assert '.mov-carregando' in css and '.fa-spin' in css


def test_sem_transition_all():
    assert _declaracoes(r'transition\s*:\s*all\b') == []


def test_transicoes_usam_os_tokens():
    """Transição com duração em segundos/milissegundos solta deve usar
    var(--mov-*). Laços infinitos e o destaque de 2s ficam de fora."""
    soltas = [
        a for a in _declaracoes(r'(transition|animation)(-duration)?\s*:[^;]*\d+m?s\b')
        if 'infinite' not in a and 'highlightSuccess' not in a
    ]
    assert soltas == []


@pytest.mark.django_db
def test_bases_carregam_movimento_css(client):
    from tests.fixtures.factories import SuperUserFactory
    client.force_login(SuperUserFactory())
    html = client.get(reverse('core:dashboard')).content.decode()
    assert 'css/movimento.css' in html
    portal = (RAIZ / 'templates' / 'portal_comprador' / 'portal_base.html').read_text(encoding='utf-8')
    assert 'css/movimento.css' in portal
